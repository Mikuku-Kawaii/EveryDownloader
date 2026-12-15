"""控制面 API 统一装配入口，聚合各模块路由并保留基础健康与剪贴板端点。"""

import asyncio
from time import monotonic

from fastapi import APIRouter, BackgroundTasks, Depends

from app import __version__
from app.api.deps import ApiError, ApiServices, RssSync, Services, get_services, require_token
from app.api.engine_routes import (
    EngineConfigureRequest,
    EngineConfigureResponse,
    EngineInstallAllResponse,
    engine_router,
)
from app.api.proxy_routes import _fetch_image, _proxied_cover, _public_image_address, image_proxy, proxy_router
from app.api.rss_routes import rss_router
from app.api.search_routes import search_router
from app.api.settings_routes import settings_router
from app.api.task_routes import ClearInactiveRequest, task_router
from app.api.ws_routes import ws_router
from app.core.models import HealthResponse

router = APIRouter()
api = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


@api.get("/health")
async def health(services: Services) -> HealthResponse:
    """查询 Sidecar 运行状态和磁盘空间。"""
    summary = await services.orchestrator.get_summary()
    return HealthResponse(
        version=__version__,
        uptime_sec=round(monotonic() - services.started_at, 3),
        free_disk_bytes=summary.free_disk_bytes,
        free_disk_text=summary.free_disk_text,
    )


@api.post("/system/shutdown")
async def shutdown(services: Services, background: BackgroundTasks) -> dict[str, bool]:
    """先返回关闭回执，再停止任务和 Sidecar。"""
    background.add_task(services.shutdown)
    return {"ok": True}


def _read_windows_clipboard_text() -> str:
    """使用 Win32 API 零开销读取当前系统剪贴板的纯文本内容。"""
    import ctypes
    import sys

    if sys.platform != "win32":
        return ""
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
    user32.IsClipboardFormatAvailable.restype = ctypes.c_int
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int

    if not user32.OpenClipboard(None):
        return ""
    try:
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            text = ctypes.wstring_at(ptr)
            # 限制单次返回长度防止剪贴板超大文本拖慢嗅探
            return text[:8192] if text else ""
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        user32.CloseClipboard()


@api.get("/system/clipboard")
async def read_system_clipboard() -> dict[str, str]:
    """读取本机剪贴板纯文本，供桌面端自动/手动抓取链接。"""
    text = await asyncio.to_thread(_read_windows_clipboard_text)
    return {"text": text}


router.include_router(api)
router.include_router(proxy_router)
router.include_router(search_router)
router.include_router(task_router)
router.include_router(rss_router)
router.include_router(settings_router)
router.include_router(engine_router)
router.include_router(ws_router)

__all__ = [
    "ApiError",
    "ApiServices",
    "ClearInactiveRequest",
    "EngineConfigureRequest",
    "EngineConfigureResponse",
    "EngineInstallAllResponse",
    "RssSync",
    "Services",
    "_fetch_image",
    "_proxied_cover",
    "_public_image_address",
    "get_services",
    "image_proxy",
    "require_token",
    "router",
]
