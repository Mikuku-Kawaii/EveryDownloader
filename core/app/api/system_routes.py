"""提供自动配置、系统打开、原生选择器和引擎导入接口。"""

from fastapi import APIRouter, Depends

from app.api.router import ApiError, Services, require_token
from app.core.system_setup import (
    AutoConfigureRequest,
    AutoConfigureResponse,
    EngineImportRequest,
    EngineImportResponse,
    SystemOpenRequest,
    SystemOpenResponse,
    SystemPickRequest,
    SystemPickResponse,
    auto_configure,
    import_engine,
    open_target,
    pick_path,
)
from app.engines.base import EngineError

system_router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


@system_router.post("/settings/auto-configure")
async def auto_configure_settings(body: AutoConfigureRequest, services: Services) -> AutoConfigureResponse:
    """探测并保存自动配置，返回逐项回执。"""
    return await auto_configure(body, services.db, services.engine_manager, services.engines)


@system_router.post("/system/open")
async def system_open(body: SystemOpenRequest, services: Services) -> SystemOpenResponse:
    """请求 Windows 或系统浏览器打开指定目标。"""
    return await open_target(body, services.db, services.engine_manager)


@system_router.post("/system/pick")
async def system_pick(body: SystemPickRequest) -> SystemPickResponse:
    """调用原生路径选择器。"""
    return await pick_path(body)


@system_router.post("/engines/{engine_name}/import")
async def import_local_engine(engine_name: str, body: EngineImportRequest, services: Services) -> EngineImportResponse:
    """校验并导入用户指定的本地引擎程序。"""
    if services.engine_manager is None:
        raise ApiError(503, "ENGINE_UNAVAILABLE", "核心引擎池尚未接入")
    try:
        return await import_engine(engine_name, body, services.db, services.engine_manager)
    except EngineError as exc:
        raise ApiError(404, "ENGINE_NOT_FOUND", str(exc)) from exc
    except FileNotFoundError as exc:
        raise ApiError(404, "FILE_NOT_FOUND", "所选程序文件不存在") from exc
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise ApiError(409, "ENGINE_IMPORT_FAILED", "无法导入程序，请检查文件权限或关闭正在运行的引擎后重试") from exc
