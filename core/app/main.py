"""FastAPI 应用装配与 Tauri Sidecar 启动入口。"""

import argparse
import importlib
import logging
import os
import re
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Thread
from time import monotonic

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from app import __version__
from app.api.anime_routes import anime_router, preload_bangumi
from app.api.convert_routes import convert_router
from app.api.music_routes import music_router
from app.api.cache_routes import cache_router
from app.api.cloud_routes import cloud_router
from app.api.game_routes import game_router
from app.api.router import ApiError, ApiServices, RssSync, router
from app.api.system_routes import system_router
from app.config import Settings
from app.core.cache import ApiResponseCache
from app.core.events import EventBroadcaster
from app.core.models import EngineType, MediaCategory
from app.core.orchestrator import Postprocessor, TaskNotFound, TaskOrchestrator, TaskStateError
from app.core.postprocessor import PostProcessorPipeline
from app.core.rss_scheduler import RssScheduler
from app.db import Database
from app.engines.base import EngineRegistry
from app.engines.http_tree_engine import HttpTreeEngine
from app.engines.manager import EngineManager, register_default_engines
from app.providers import ProviderRegistry
from app.providers.anime import MikanProvider, NyaaProvider
from app.providers.archive import ArchiveProvider
from app.providers.audio import register_audio_providers
from app.providers.movie.catalogs import BlenderProvider, KnabenProvider, NasaProvider, NyaaLiveProvider, YtsProvider
from app.providers.torrent_feeds import AnimeFeedProvider
from app.providers.movie import (
    OpenSubtitlesProvider, SubHdProvider, TmdbProvider, TpbProvider, YifySubtitlesProvider, ZimukuProvider,
)
from app.providers.streaming import StreamSniffer

logger = logging.getLogger(__name__)

_CACHE_LIMITS = {
    "search": 256,
    "unified_search": 64,
    "movie_meta": 128,
    "bangumi_list": 64,
    "bangumi_detail": 128,
    "cloud-folders": 128,
    "cloud-resources": 128,
    "cloud-resource-fallback": 128,
    "streaming_parse": 64,
    "streaming_discover": 64,
}


_QUERY_SECRET_RE = re.compile(
    r"([?&](?:api_key|apikey|token|access_token|secret|password|passwd|passcode|sig|signature|auth|auth_key|cookie|session|stoken|fid_token|bduss|sign|x-amz-signature|x-amz-credential|x-amz-security-token|x-goog-signature)=)[^&\s\"']+",
    re.IGNORECASE,
)
_URL_CREDENTIAL_RE = re.compile(
    r"((?:https?|socks5h?)://|[\s=])([^/\s:@?#='\"]+):([^/\s@?#]+)@",
    re.IGNORECASE,
)


def _redact_log_text(text: str) -> str:
    """脱敏日志与异常堆栈文本中的 URL 查询密钥和代理/账号账密信息。"""
    redacted = _QUERY_SECRET_RE.sub(r"\1***", text)
    return _URL_CREDENTIAL_RE.sub(r"\1\2:***@", redacted)


class _RedactingFormatter(logging.Formatter):
    """格式化日志正文、异常类型及完整堆栈后统一执行凭证脱敏。"""

    def format(self, record: logging.LogRecord) -> str:
        return _redact_log_text(super().format(record))


class _SecretRedactingFilter(logging.Filter):
    """在日志记录传递给处理器前提前脱敏主体消息，兼容外部自定义 Formatter。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            return True
        sanitized = _redact_log_text(rendered)
        if sanitized != rendered:
            record.msg = sanitized
            record.args = ()
        return True


def _configure_logging(data_dir: Path) -> RotatingFileHandler | None:
    """初始化滚动文件日志至 <data_dir>/logs/sidecar.log（保留 5×5 MiB），并收敛第三方 HTTP 明文日志。"""
    log_dir = data_dir / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = (log_dir / "sidecar.log").resolve()
    except OSError:
        return None
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    root_logger = logging.getLogger()
    for existing in root_logger.handlers:
        if isinstance(existing, RotatingFileHandler) and Path(existing.baseFilename).resolve() == log_file:
            return None
    handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8", delay=True,
    )
    handler.setFormatter(_RedactingFormatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    handler.addFilter(_SecretRedactingFilter())
    root_logger.addHandler(handler)
    if root_logger.level == logging.NOTSET or root_logger.level > logging.INFO:
        root_logger.setLevel(logging.INFO)
    return handler


def _close_log_handler(handler: RotatingFileHandler | None) -> None:
    """移除并关闭滚动日志句柄，避免 Windows 下临时目录占用。"""
    if handler is None:
        return
    root_logger = logging.getLogger()
    if handler in root_logger.handlers:
        root_logger.removeHandler(handler)
    handler.close()


def _error(status_code: int, code: str, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    """生成统一错误响应。"""
    return JSONResponse(status_code=status_code, content={"detail": detail, "code": code}, headers=headers)


def _default_providers(config: Settings, cache: ApiResponseCache[BaseModel]) -> ProviderRegistry:
    """注册默认的媒体搜索、字幕和解析数据源（自动兼容扩展注册入口）。"""
    registry = ProviderRegistry()
    try:
        providers_pkg = importlib.import_module("app.providers")
        register_all = getattr(providers_pkg, "register_all_providers", None)
        if callable(register_all):
            register_all(registry, bin_dir=config.bin_dir, cache=cache)
            return registry
    except Exception:
        logger.debug("跳过扩展数据源总装入口，回退默认装配", exc_info=True)

    for source in (
        NyaaProvider(), MikanProvider(),
        AnimeFeedProvider("dmhy", "动漫花园", "https://share.dmhy.org/topics/rss/sort_id/2/rss.xml", MediaCategory.ANIME, cache),
        AnimeFeedProvider("bangumi_moe", "萌番组", "https://bangumi.moe/rss/latest", MediaCategory.ANIME, cache),
        AnimeFeedProvider("acgrip", "ACG.RIP", "https://acg.rip/.xml", MediaCategory.ANIME, cache),
        AnimeFeedProvider("tokyotosho", "Tokyo Toshokan", "https://www.tokyotosho.info/rss.php?filter=1", MediaCategory.ANIME, cache),
        TpbProvider(cache), YtsProvider(cache), KnabenProvider(cache), ArchiveProvider(MediaCategory.MOVIE, cache), BlenderProvider(cache),
        NyaaLiveProvider(cache), NasaProvider(cache),
    ):
        registry.register(source)
    registry.movie_meta_provider = TmdbProvider()
    for source in (SubHdProvider(), ZimukuProvider(), OpenSubtitlesProvider(), YifySubtitlesProvider()):
        registry.register_subtitle(source)
    register_audio_providers(registry, bin_dir=config.bin_dir, cache=cache)
    registry.stream_sniffer = StreamSniffer(bin_dir=config.bin_dir)
    return registry


def create_app(
    config: Settings | None = None,
    *,
    providers: ProviderRegistry | None = None,
    engines: EngineRegistry | None = None,
    postprocessor: Postprocessor | None = None,
    rss_sync: RssSync | None = None,
    on_shutdown: Callable[[], None] | None = None,
    warm_bangumi: bool = False,
) -> FastAPI:
    """装配本地控制面，可注入数据源、下载引擎和处理钩子。"""
    config = config if config is not None else Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """初始化并在服务退出时依次释放调度器和数据库。"""
        log_handler = _configure_logging(config.data_dir)
        cache = ApiResponseCache[BaseModel](namespace_limits=_CACHE_LIMITS)
        provider_registry = providers if providers is not None else _default_providers(config, cache)
        db = Database(config.db_path)
        engine_manager = None
        engine_registry = engines if engines is not None else EngineRegistry()
        if engines is None:
            engine_manager = EngineManager(bin_dir=config.bin_dir, settings_loader=db.get_settings)
            register_default_engines(engine_registry, engine_manager, db=db)
        elif engine_registry.get(EngineType.HTTP_TREE) is None:
            engine_registry.register(HttpTreeEngine(db=db))

        processor = (
            postprocessor
            if postprocessor is not None
            else PostProcessorPipeline(db, engine_manager=engine_manager).run
        )
        orchestrator = TaskOrchestrator(db, engine_registry, EventBroadcaster(), postprocessor=processor)
        scheduler = RssScheduler(db, orchestrator) if rss_sync is None else None
        app.state.services = ApiServices(
            db=db, orchestrator=orchestrator, providers=provider_registry, engines=engine_registry, api_cache=cache,
            session_token=config.session_token, started_at=monotonic(),
            rss_sync=scheduler.sync_now if scheduler is not None else rss_sync, on_shutdown=on_shutdown,
            engine_manager=engine_manager, rss_scheduler=scheduler, use_default_subtitles=providers is None,
        )
        await db.open()
        async with AsyncExitStack() as cleanup:
            cleanup.callback(_close_log_handler, log_handler)
            cleanup.push_async_callback(db.close)
            cleanup.push_async_callback(orchestrator.shutdown)
            await orchestrator.start()
            if scheduler is not None:
                cleanup.push_async_callback(scheduler.stop)
                await scheduler.start()
            cleanup.push_async_callback(app.state.services.api_cache.stop_refreshes)
            cleanup.push_async_callback(app.state.services.stop_image_loads)
            cleanup.push_async_callback(app.state.services.stop_updater)
            if warm_bangumi:
                await preload_bangumi(app.state.services)
            yield

    app = FastAPI(title="Every Downloader 控制面", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["tauri://localhost", "http://tauri.localhost"],
        allow_origin_regex=r"http://(?:localhost|127\.0\.0\.1)(?::[0-9]+)?",
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        """将显式 HTTP 错误转换为契约格式。"""
        if isinstance(exc, ApiError):
            return _error(exc.status_code, exc.code, exc.detail, exc.headers)
        defaults = {404: ("NOT_FOUND", "接口或资源不存在"), 405: ("METHOD_NOT_ALLOWED", "接口不支持此请求方法")}
        code, detail = defaults.get(exc.status_code, ("HTTP_ERROR", "请求处理失败"))
        return _error(exc.status_code, code, detail, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        """报告无效字段的位置。"""
        location = ".".join(str(part) for part in exc.errors()[0]["loc"])
        return _error(422, "VALIDATION_ERROR", f"请求参数无效（{location}）")

    @app.exception_handler(TaskNotFound)
    async def task_not_found(request: Request, exc: TaskNotFound) -> JSONResponse:
        """报告任务不存在。"""
        return _error(404, "TASK_NOT_FOUND", str(exc))

    @app.exception_handler(TaskStateError)
    async def task_conflict(request: Request, exc: TaskStateError) -> JSONResponse:
        """报告任务状态冲突。"""
        return _error(409, "TASK_STATE_CONFLICT", str(exc))

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception) -> JSONResponse:
        """记录内部异常并返回可读错误。"""
        logger.error("接口处理失败：%s %s", request.method, request.url.path, exc_info=exc)
        return _error(500, "INTERNAL_ERROR", "服务处理请求失败，请查看 Sidecar 日志")

    app.include_router(router)
    app.include_router(anime_router)
    app.include_router(convert_router)
    app.include_router(music_router)
    app.include_router(cache_router)
    app.include_router(cloud_router)
    app.include_router(game_router)
    app.include_router(system_router)
    return app


class _SidecarServer(uvicorn.Server):
    """在应用启动且监听端口绑定后向 Tauri 报告就绪。"""

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        """等待应用和监听套接字就绪，输出实际监听端口。"""
        await super().startup(sockets=sockets)
        if self.started:
            port = self.servers[0].sockets[0].getsockname()[1]
            print(f"READY:{port}", flush=True)


def main() -> None:
    """运行 FastAPI Sidecar，优先读取 ED_SESSION_TOKEN 环境变量，也兼容命令行参数注入。"""
    parser = argparse.ArgumentParser(description="启动 Every Downloader 本地控制面")
    parser.add_argument("--port", type=int, help="HTTP 监听端口")
    parser.add_argument("--token", help="本次会话使用的 Token（优先使用 ED_SESSION_TOKEN 环境变量）")
    parser.add_argument("--exit-with-parent", action="store_true", help="桌面进程关闭输入管道时退出")
    args = parser.parse_args()
    overrides: dict[str, object] = {}
    if args.port is not None:
        overrides["port"] = args.port
    env_token = os.environ.get("ED_SESSION_TOKEN")
    if env_token is not None:
        overrides["session_token"] = env_token
    elif args.token is not None:
        overrides["session_token"] = args.token
    settings = Settings(**overrides)
    _configure_logging(settings.data_dir)

    def stop_server() -> None:
        """触发 Uvicorn 正常关闭。"""
        server.should_exit = True

    sidecar = create_app(settings, on_shutdown=stop_server, warm_bangumi=True)
    # stdout 只用于就绪信号，连接日志也无需记录 WebSocket 查询参数。
    server = _SidecarServer(uvicorn.Config(
        sidecar, host=settings.host, port=settings.port, access_log=False, log_level="warning",
    ))
    if args.exit_with_parent:
        def watch_parent() -> None:
            """桌面进程退出后，沿正常关闭流程暂停任务并释放数据库。"""
            try:
                while os.read(0, 256):
                    pass
            except OSError:
                pass
            stop_server()

        Thread(target=watch_parent, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
else:
    app = create_app(warm_bangumi=True)
