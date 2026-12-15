"""应用设置查询、系统代理读取及脱敏全量/局部更新路由。"""

from contextlib import nullcontext
from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import ApiError, Services, require_token
from app.config import validate_qbit_path
from app.core import proxy
from app.core.models import (
    CREDENTIAL_URL_FIELDS,
    SENSITIVE_SETTING_FIELDS,
    AppSettings,
    AppSettingsPatch,
)

settings_router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_token)])

_HAS_SECRET_FIELDS = frozenset(f"has_{name}" for name in SENSITIVE_SETTING_FIELDS) | {"has_proxy_credentials"}


async def _apply_settings_patch(body: AppSettingsPatch, services: Services) -> AppSettings:
    """合并配置更新：空串保留既有密钥，null 或 clear_secrets 显式清空密钥，并同步调度器。"""
    manager = services.engine_manager
    async with manager.settings_write_lock if manager is not None else nullcontext():
        current = await services.db.get_settings()
        raw_patch = body.model_dump(exclude_unset=True)
        clear_list = raw_patch.pop("clear_secrets", None) or []
        patch: dict[str, Any] = {}

        for key, value in raw_patch.items():
            if key in _HAS_SECRET_FIELDS:
                continue
            if key in SENSITIVE_SETTING_FIELDS:
                if value is None:
                    patch[key] = ""
                elif isinstance(value, str) and value == "":
                    # 前端从 GET /api/settings 拿到的脱敏空串回传时不覆盖已保存密钥
                    continue
                else:
                    patch[key] = value
            elif key in CREDENTIAL_URL_FIELDS:
                if value is None:
                    patch[key] = ""
                elif (
                    isinstance(value, str)
                    and proxy.has_credentials(getattr(current, key))
                    and value == proxy.mask_url(getattr(current, key))
                ):
                    # 前端从 GET /api/settings 拿到的掩码地址回传时不覆盖已保存账密
                    continue
                else:
                    patch[key] = value
            elif key == "qbit_path":
                if value is None:
                    patch[key] = ""
                elif isinstance(value, str) and not value.strip():
                    # 已保存的 qbit_path 在提交空字符串时保留
                    continue
                else:
                    try:
                        patch[key] = str(validate_qbit_path(str(value), require_exists=False))
                    except (OSError, ValueError) as exc:
                        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc
            elif value is not None:
                patch[key] = value

        for secret_name in clear_list:
            if secret_name in SENSITIVE_SETTING_FIELDS:
                patch[secret_name] = ""

        merged = current.model_dump()
        merged.update(patch)
        for field_name in SENSITIVE_SETTING_FIELDS:
            merged[f"has_{field_name}"] = bool(merged.get(field_name))
        merged["has_proxy_credentials"] = proxy.has_credentials(str(merged.get("proxy_url") or ""))
        updated = AppSettings.model_validate(merged)
        await services.orchestrator.save_settings(updated)
        if services.rss_scheduler is not None:
            services.rss_scheduler.set_interval(updated.rss_interval_minutes)
    return updated.redacted()


@settings_router.get("")
async def get_settings(services: Services) -> AppSettings:
    """读取已保存的应用设置（敏感凭证返回空串与 has_* 配置标志）。"""
    return (await services.db.get_settings()).redacted()


@settings_router.get("/system-proxy")
def get_system_proxy() -> dict[str, str]:
    """返回当前系统代理的可展示地址，供桌面端同步联网状态。"""
    return {"address": proxy.display_address(proxy.system_proxy_url())}


@settings_router.put("")
async def put_settings(body: AppSettingsPatch, services: Services) -> AppSettings:
    """全量/局部兼容保存设置（移除误吞 qBittorrent 重置的猜测逻辑）。"""
    return await _apply_settings_patch(body, services)


@settings_router.patch("")
async def patch_settings(body: AppSettingsPatch, services: Services) -> AppSettings:
    """显式局部更新配置字段，支持单字段更新与传 null 清空密钥。"""
    return await _apply_settings_patch(body, services)
