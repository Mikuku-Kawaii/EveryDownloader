"""下载引擎池状态、更新检查、批量安装与配置路由。"""

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import ApiError, Services, require_token
from app.core.models import (
    AppSettings,
    EngineCheckUpdatesResponse,
    EngineListResponse,
    EngineStatus,
    EngineType,
    EngineUpdateResponse,
)
from app.engines.base import EngineError

engine_router = APIRouter(prefix="/api/engines", tags=["engines"], dependencies=[Depends(require_token)])


class EngineInstallAllResponse(EngineListResponse):
    """基础引擎的批量安装回执。"""

    ok: bool
    installed: list[str]
    failed: dict[str, str]
    message: str


class EngineConfigureRequest(BaseModel):
    """引擎局部设置及本次操作选项。"""

    settings_patch: dict[str, Any]
    set_as_default_bt: bool = False
    test_connection: bool = True


class EngineConfigureResponse(BaseModel):
    """返回保存后的设置、引擎状态和连通性结果。"""

    ok: bool
    connected: bool
    engine: EngineStatus
    settings: AppSettings
    message: str


@engine_router.get("")
async def list_engines(services: Services) -> EngineListResponse:
    """查询下载引擎状态。"""
    if services.engine_manager is not None:
        settings = await services.db.get_settings()
        return EngineListResponse(engines=await services.engine_manager.list_statuses(settings))
    return EngineListResponse(engines=await services.engines.list_statuses())


@engine_router.post("/check-updates")
async def check_engine_updates(services: Services) -> EngineCheckUpdatesResponse:
    """重新检查各引擎更新状态。"""
    if services.engine_manager is not None:
        settings = await services.db.get_settings()
        engines, message = await services.engine_manager.check_updates(settings)
        return EngineCheckUpdatesResponse(engines=engines, message=message)
    return EngineCheckUpdatesResponse(
        engines=await services.engines.list_statuses(check_updates=True),
        message="已检查下载引擎更新状态",
    )


@engine_router.post("/install-all")
async def install_all_engines(services: Services) -> EngineInstallAllResponse:
    """依次安装缺失的基础引擎，返回每个引擎的安装结果。"""
    if services.engine_manager is None:
        raise ApiError(503, "ENGINE_UNAVAILABLE", "核心引擎池尚未接入")
    settings = await services.db.get_settings()
    ok, installed, failed, engines, message = await services.engine_manager.install_all_core(settings)
    return EngineInstallAllResponse(ok=ok, installed=installed, failed=failed, engines=engines, message=message)


@engine_router.post("/{engine_name}/configure")
async def configure_engine(
    engine_name: str, body: EngineConfigureRequest, services: Services,
) -> EngineConfigureResponse:
    """保存引擎的局部设置并按请求测试连通性。"""
    if services.engine_manager is None:
        raise ApiError(503, "ENGINE_UNAVAILABLE", "核心引擎池尚未接入")
    try:
        ok, connected, engine, settings, message = await services.engine_manager.configure_engine(
            engine_name, body.settings_patch, body.set_as_default_bt, body.test_connection, services.db,
        )
    except EngineError as exc:
        raise ApiError(404, "ENGINE_NOT_FOUND", str(exc)) from exc
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc
    return EngineConfigureResponse(ok=ok, connected=connected, engine=engine, settings=settings, message=message)


@engine_router.post("/{engine_name}/update")
async def update_engine(engine_name: str, services: Services) -> EngineUpdateResponse:
    """调用已注册引擎的更新入口。"""
    engine = services.engines.get_by_name(engine_name)
    if services.engine_manager is not None and (engine is None or engine.engine_type != EngineType.HTTP_TREE):
        settings = await services.db.get_settings()
        try:
            ok, updated, message = await services.engine_manager.update_engine(engine_name, settings)
        except EngineError as exc:
            raise ApiError(404, "ENGINE_NOT_FOUND", str(exc)) from exc
        if not ok:
            raise ApiError(502, "ENGINE_UPDATE_FAILED", message)
        return EngineUpdateResponse(engine=updated, message=message)

    if engine is None:
        if services.engines.known_name(engine_name):
            raise ApiError(503, "ENGINE_UNAVAILABLE", "下载引擎尚未接入")
        raise ApiError(404, "ENGINE_NOT_FOUND", "下载引擎不存在")
    try:
        updated = await engine.update()
    except NotImplementedError as exc:
        raise ApiError(409, "UPDATE_UNSUPPORTED", "此下载引擎暂不支持应用内更新") from exc
    except EngineError as exc:
        raise ApiError(502, "ENGINE_UPDATE_FAILED", str(exc)) from exc
    return EngineUpdateResponse(engine=updated, message="下载引擎已更新")
