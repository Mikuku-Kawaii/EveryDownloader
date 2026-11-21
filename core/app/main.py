"""FastAPI 应用装配与 Tauri Sidecar 启动入口。"""

import argparse
import logging
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from time import monotonic

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app import __version__
from app.api.anime_routes import anime_router
from app.api.cache_routes import cache_router
from app.api.router import ApiError, ApiServices, RssSync, router
from app.api.system_routes import system_router
from app.config import Settings
from app.core.events import EventBroadcaster
from app.core.models import EngineType
from app.core.orchestrator import Postprocessor, TaskNotFound, TaskOrchestrator, TaskStateError
from app.core.postprocessor import PostProcessorPipeline
from app.core.rss_scheduler import RssScheduler
from app.db import Database
from app.engines.base import EngineRegistry, HttpTreeEngine
from app.engines.manager import EngineManager, register_default_engines
from app.providers import ProviderRegistry
from app.providers.anime import MikanProvider, NyaaProvider
from app.providers.audio import register_audio_providers
from app.providers.movie import OpenSubtitlesProvider, SubHdProvider, TmdbProvider, TpbProvider, ZimukuProvider
from app.providers.streaming import StreamSniffer

logger = logging.getLogger(__name__)


def _error(status_code: int, code: str, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    """生成统一错误响应。"""
    return JSONResponse(status_code=status_code, content={"detail": detail, "code": code}, headers=headers)


def _default_providers() -> ProviderRegistry:
    """注册默认的媒体搜索、字幕和解析数据源。"""
    registry = ProviderRegistry()
    for source in (NyaaProvider(), MikanProvider(), TpbProvider()):
        registry.register(source)
    registry.movie_meta_provider = TmdbProvider()
    for source in (SubHdProvider(), ZimukuProvider(), OpenSubtitlesProvider()):
        registry.register_subtitle(source)
    register_audio_providers(registry)
    registry.stream_sniffer = StreamSniffer()
    return registry


def create_app(
    config: Settings | None = None,
    *,
    providers: ProviderRegistry | None = None,
    engines: EngineRegistry | None = None,
    postprocessor: Postprocessor | None = None,
    rss_sync: RssSync | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    """装配本地控制面，可注入数据源、下载引擎和处理钩子。"""
    config = config if config is not None else Settings()
    provider_registry = providers if providers is not None else _default_providers()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """初始化并在服务退出时依次释放调度器和数据库。"""
        db = Database(config.db_path)
        engine_manager = None
        engine_registry = engines if engines is not None else EngineRegistry()
        if engines is None:
            engine_manager = EngineManager(bin_dir=config.bin_dir, settings_loader=db.get_settings)
            register_default_engines(engine_registry, engine_manager)
        elif engine_registry.get(EngineType.HTTP_TREE) is None:
            engine_registry.register(HttpTreeEngine())

        processor = postprocessor if postprocessor is not None else PostProcessorPipeline(db).run
        orchestrator = TaskOrchestrator(db, engine_registry, EventBroadcaster(), postprocessor=processor)
        scheduler = RssScheduler(db, orchestrator) if rss_sync is None else None
        app.state.services = ApiServices(
            db=db, orchestrator=orchestrator, providers=provider_registry, engines=engine_registry,
            session_token=config.session_token, started_at=monotonic(),
            rss_sync=scheduler.sync_now if scheduler is not None else rss_sync, on_shutdown=on_shutdown,
            engine_manager=engine_manager, rss_scheduler=scheduler, use_default_subtitles=providers is None,
        )
        await db.open()
        async with AsyncExitStack() as cleanup:
            cleanup.push_async_callback(db.close)
            cleanup.push_async_callback(orchestrator.shutdown)
            await orchestrator.start()
            if scheduler is not None:
                cleanup.push_async_callback(scheduler.stop)
                await scheduler.start()
            yield

    app = FastAPI(title="EveryDownloader 控制面", version=__version__, lifespan=lifespan)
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
    app.include_router(cache_router)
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
    """运行 FastAPI Sidecar，可由 Tauri 注入监听端口和会话 Token。"""
    parser = argparse.ArgumentParser(description="启动 EveryDownloader 本地控制面")
    parser.add_argument("--port", type=int, help="HTTP 监听端口")
    parser.add_argument("--token", help="本次会话使用的 Token")
    args = parser.parse_args()
    settings = Settings(**{
        key: value for key, value in {"port": args.port, "session_token": args.token}.items() if value is not None
    })

    def stop_server() -> None:
        """触发 Uvicorn 正常关闭。"""
        server.should_exit = True

    sidecar = create_app(settings, on_shutdown=stop_server)
    # stdout 只用于就绪信号，连接日志也无需记录 WebSocket 查询参数。
    server = _SidecarServer(uvicorn.Config(
        sidecar, host=settings.host, port=settings.port, access_log=False, log_level="warning",
    ))
    server.run()


if __name__ == "__main__":
    main()
else:
    app = create_app()
