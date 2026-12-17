"""API 路由共用的服务容器、鉴权依赖与稳定错误类型。"""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass, field
from hmac import compare_digest
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from pydantic import BaseModel

from app.core.cache import ApiResponseCache, DiskImageCache
from app.core.models import AppSettings, ProviderHealth, RssSyncResponse
from app.core.orchestrator import TaskOrchestrator
from app.core.rss_scheduler import RssScheduler
from app.core.updater import AppUpdater
from app.db import Database
from app.engines.base import EngineRegistry
from app.engines.manager import EngineManager
from app.providers import ProviderRegistry

RssSync = Callable[[AppSettings, Database, TaskOrchestrator], Awaitable[RssSyncResponse]]


class ApiError(HTTPException):
    """附有稳定错误代码的 REST 错误。"""

    def __init__(self, status_code: int, code: str, detail: str) -> None:
        super().__init__(status_code, detail)
        self.code = code


@dataclass(slots=True)
class ApiServices:
    """REST 与 WebSocket 共用的服务依赖。"""

    db: Database
    orchestrator: TaskOrchestrator
    providers: ProviderRegistry
    engines: EngineRegistry
    session_token: str
    started_at: float
    rss_sync: RssSync | None = None
    on_shutdown: Callable[[], None] | None = None
    engine_manager: EngineManager | None = None
    rss_scheduler: RssScheduler | None = None
    use_default_subtitles: bool = False
    image_cache: OrderedDict[str, tuple[float, bytes, str]] = field(default_factory=OrderedDict)
    image_disk_cache: DiskImageCache = field(init=False)
    image_loads: dict[tuple, asyncio.Task] = field(default_factory=dict)
    music_login_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    music_challenge: tuple[str, str, float, int] | None = field(default=None, repr=False)
    api_cache: ApiResponseCache[BaseModel] = field(default_factory=ApiResponseCache)
    provider_health: dict[str, ProviderHealth] = field(default_factory=dict)
    startup_bangumi_key: tuple[Hashable, ...] | None = field(default=None, init=False)
    updater: AppUpdater = field(init=False)

    def __post_init__(self) -> None:
        """将图片缓存与更新安装包目录放在当前数据库旁，共用应用生命周期。"""
        self.image_disk_cache = DiskImageCache(self.db.path.parent / "cache" / "images", memory=self.image_cache)
        self.updater = AppUpdater(updates_dir=self.db.path.parent / "updates")

    def token_matches(self, token: str | None) -> bool:
        """空 Token 对应开发模式，其余模式校验会话 Token。"""
        return not self.session_token or (
            token is not None and compare_digest(token.encode("utf-8"), self.session_token.encode("utf-8"))
        )

    async def stop_image_loads(self) -> None:
        """退出时收回脱离页面后仍在共用的封面下载，等待已开始的缓存写入结束。"""
        tasks = list(self.image_loads.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def stop_updater(self) -> None:
        """退出时停止后台更新包下载，避免临时分片文件滞留占用。"""
        await self.updater.stop()

    async def shutdown(self) -> None:
        """停止下载并通知 Sidecar 退出。"""
        try:
            await self.orchestrator.shutdown()
        finally:
            if self.on_shutdown is not None:
                self.on_shutdown()


def get_services(request: Request) -> ApiServices:
    """获取应用生命周期内的服务依赖。"""
    return request.app.state.services


Services = Annotated[ApiServices, Depends(get_services)]


async def require_token(
    services: Services, token: Annotated[str | None, Header(alias="X-ED-Token")] = None
) -> None:
    """拒绝会话 Token 缺失或校验失败的 REST 请求。"""
    if not services.token_matches(token):
        raise ApiError(401, "UNAUTHORIZED", "会话 Token 无效或缺失")
