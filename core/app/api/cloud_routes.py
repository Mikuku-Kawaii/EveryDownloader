"""网盘分享、文析资源和本地账号的 REST 路由。"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import TypeVar
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.api.router import ApiError, Services, _proxied_cover, require_token
from app.config import sanitize_filename
from app.core.cache import api_cache_key
from app.core.models import (
    AppSettings, CloudAccountCreateRequest, CloudAccountLoginRequest, CloudAccountsResponse, CloudAccountTestResponse,
    CloudAccountUpdateRequest, CloudAccountView, CloudBreadcrumb, CloudCatalogResponse, CloudExtractRequest,
    CloudExtractResponse, CloudFavorite, CloudFavoriteCreateRequest, CloudFavoritesResponse, CloudHistoryEntry,
    CloudHistoryResponse, CloudParseRequest, CloudParseResponse, CloudPlatformInfo, CloudPlatformsResponse,
    CloudResolveRequest, CloudResolveResponse, CloudResourceCategory, CloudResourceHit, CloudSearchResponse, ExtractedCloudLink,
)
from app.db import CloudAccountRecord, Database
from app.providers import build_http_client
from app.providers.cloud.accounts import verify_account
from app.providers.cloud.drivers import AliyunDriver, BaiduDriver, Pan123Driver, QuarkUcDriver, TianyiDriver
from app.providers.cloud.github import GitHubDriver, github_download_url
from app.providers.cloud.lanzou import LanzouDriver
from app.providers.cloud.link_parser import extract_links
from app.providers.cloud.platforms import PLATFORMS, CloudPlatform, platform_key
from app.providers.cloud.public_libraries import LIBRARIES, PublicLibraryDriver, search_library
from app.providers.cloud.resource_search import load_catalog, search_resources
from app.providers.cloud.transport import (
    NETWORK_MESSAGE, CloudDriver, CloudError, CloudListing, clean_credential, download_result,
)

cloud_router = APIRouter(prefix="/api/cloud", tags=["cloud"], dependencies=[Depends(require_token)])
_DriverFactory = Callable[[httpx.AsyncClient, str], CloudDriver]
_DRIVERS: dict[str, _DriverFactory] = {
    "quark": partial(QuarkUcDriver, platform="quark"),
    "uc": partial(QuarkUcDriver, platform="uc"),
    "baidu": BaiduDriver,
    "aliyun": AliyunDriver,
    "pan123": Pan123Driver,
    "tianyi": TianyiDriver,
    "lanzou": LanzouDriver,
    "github": GitHubDriver,
    **dict.fromkeys(LIBRARIES, PublicLibraryDriver),
}
_ResourceResponse = TypeVar("_ResourceResponse", CloudCatalogResponse, CloudSearchResponse)


class _FolderTrail(BaseModel):
    """短期保存同一分享已浏览的目录名称和父级编号。"""

    root_title: str = ""
    parents: dict[str, tuple[str, str]] = Field(default_factory=dict)


def _platform(key: str) -> CloudPlatform:
    """读取契约中的平台 key，拒绝未知账号类型。"""
    if platform := PLATFORMS.get(key):
        return platform
    raise ApiError(422, "INVALID_CLOUD_PLATFORM", "请选择支持的网盘平台。")


async def _account_for(db: Database, platform: str, account_id: str | None) -> CloudAccountRecord | None:
    """选择指定账号或平台默认账号，避免使用其他平台的凭证。"""
    if account_id is None:
        return await db.get_default_cloud_account(platform)
    account = await db.get_cloud_account(account_id)
    if not account:
        raise CloudError("指定的网盘账号不存在，请重新选择账号。", requires_account=True)
    if account.platform != platform:
        raise CloudError("所选账号与分享平台不匹配，请重新选择账号。", requires_account=True)
    return account


def _link(text: str, passcode: str) -> ExtractedCloudLink | None:
    """选择首个分享链接，并优先使用显式提交的提取码。"""
    result = next(iter(extract_links(text)), None)
    if result and passcode.strip():
        result.passcode = passcode.strip()
    return result


def _breadcrumbs(
    services: Services, link: ExtractedCloudLink, account: CloudAccountRecord | None, page: CloudListing,
) -> list[CloudBreadcrumb]:
    """保留上游面包屑，或用浏览过的父级补全目录路径。"""
    if page.breadcrumbs:
        return page.breadcrumbs
    key = (link.platform, link.share_id, link.url, link.passcode, account.id if account else None)
    cached = services.api_cache.get("cloud-folders", key)
    trail = cached if isinstance(cached, _FolderTrail) else _FolderTrail()
    if page.folder == page.root:
        trail.root_title = page.title
    for item in page.items:
        if item.is_dir and item.id not in {page.root, page.folder}:
            trail.parents[item.id] = (page.folder, item.name)
    services.api_cache.set("cloud-folders", key, trail, ttl_seconds=1800)

    crumbs = []
    current = page.folder
    seen = set()
    while current != page.root and current not in seen:
        seen.add(current)
        parent, name = trail.parents.get(current, (page.root, page.folder_name or current))
        crumbs.append(CloudBreadcrumb(id=current, name=name))
        current = parent
    return [CloudBreadcrumb(id=page.root, name=trail.root_title or page.title), *reversed(crumbs)]


@cloud_router.get("/platforms")
async def list_platforms(services: Services) -> CloudPlatformsResponse:
    """列出网盘能力、账号提示和已保存账号数量。"""
    counts = await services.db.cloud_account_counts()
    return CloudPlatformsResponse(platforms=[
        CloudPlatformInfo(
            key=platform.key, label=platform.label, short_name=platform.short_name, auth_hint=platform.auth_hint,
            supports_share_parse=platform.supports_share_parse, requires_account=platform.requires_account,
            supports_accounts=platform.key not in LIBRARIES,
            account_count=counts.get(platform.key, 0),
        ) for platform in PLATFORMS.values()
    ])


@cloud_router.post("/extract")
async def extract_cloud_links(body: CloudExtractRequest) -> CloudExtractResponse:
    """从分享文案中提取网盘链接和对应的提取码。"""
    return CloudExtractResponse(links=extract_links(body.text))


@cloud_router.post("/parse")
async def parse_cloud_share(body: CloudParseRequest, services: Services) -> CloudParseResponse:
    """解析网盘分享，返回指定目录并按请求保存解析历史。"""
    link = _link(body.url, body.passcode)
    if link is None:
        return CloudParseResponse(
            ok=False, platform="", platform_label="", share_url=body.url.strip(), passcode=body.passcode.strip(),
            folder_id=body.folder_id, message="未识别到网盘分享链接，请检查分享文案或链接。",
        )
    result = CloudParseResponse(
        ok=False, platform=link.platform, platform_label=link.platform_label, share_url=link.url,
        passcode=link.passcode or "", folder_id=body.folder_id,
    )
    try:
        account = await _account_for(services.db, link.platform, body.account_id)
        platform = PLATFORMS[link.platform]
        factory = _DRIVERS.get(link.platform)
        if factory is None:
            raise CloudError(
                f"{platform.label}暂未接入分享解析，请在官方网盘打开此链接。{platform.auth_hint}",
                requires_account=platform.requires_account and account is None,
            )
        settings = await services.db.get_settings()
        async with build_http_client(settings) as client:
            page = await factory(client, account.credential if account else "").parse(link, body.folder_id)
    except CloudError as error:
        return result.model_copy(update={"message": str(error), "requires_account": error.requires_account})
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return result.model_copy(update={"message": NETWORK_MESSAGE})

    if body.save_history:
        await services.db.insert_cloud_history(CloudHistoryEntry(
            id=uuid4().hex, title=page.title, platform=link.platform, url=link.url,
            passcode=link.passcode or "", parsed_at=datetime.now(UTC),
        ))
    return result.model_copy(update={
        "ok": True, "share_title": page.title, "folder_id": page.folder,
        "breadcrumbs": _breadcrumbs(services, link, account, page), "items": page.items,
    })


@cloud_router.post("/resolve-download")
async def resolve_cloud_download(body: CloudResolveRequest, services: Services) -> CloudResolveResponse:
    """返回可用于现有下载任务接口的原文件地址、名称和请求头。"""
    item = body.item
    failed = CloudResolveResponse(ok=False, filename=sanitize_filename(item.name), size_bytes=item.size_bytes)
    link = _link(body.share_url, body.passcode)
    if link is None or link.platform != body.platform:
        return failed.model_copy(update={"message": "分享地址与网盘平台不匹配，请重新解析链接。"})
    if item.is_dir:
        return failed.model_copy(update={"message": "请选择文件夹中的具体文件下载。"})
    try:
        settings = await services.db.get_settings()
        account = await _account_for(services.db, link.platform, body.account_id)
        if item.download_url and link.platform not in LIBRARIES:
            result = download_result(item, item.download_url, item.headers)
        else:
            factory = _DRIVERS.get(link.platform)
            if factory is None:
                raise CloudError(f"{link.platform_label}暂未接入下载解析，请在官方网盘打开分享。")
            async with build_http_client(settings) as client:
                result = await factory(client, account.credential if account else "").resolve(link, item)
        if link.platform == "github" and result.download_url:
            result.download_url = github_download_url(result.download_url, settings.cloud_github_mirror, result.headers)
        return result
    except CloudError as error:
        return failed.model_copy(update={"message": str(error)})
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return failed.model_copy(update={"message": NETWORK_MESSAGE})


async def _resources(
    services: Services, settings: AppSettings, refresh: bool, cache_parameters: tuple[str, ...],
    empty: _ResourceResponse, load: Callable[[], Awaitable[_ResourceResponse]],
    *, timeout: float | None = None, timeout_message: str = "请求超时，已跳过慢源",
) -> _ResourceResponse:
    """复用新鲜资源查询结果，上游失败或超时时回退同一服务的最近成功结果。"""
    upstream = () if cache_parameters[0] == "library" else (settings.cloud_search_endpoint,)
    key = api_cache_key(settings, *cache_parameters, provider_settings=upstream)
    response_type = type(empty)
    fresh = None if refresh else services.api_cache.get("cloud-resources", key)
    if isinstance(fresh, response_type):
        return fresh

    async def fetch():
        """同一来源、查询及网络设置的并发读取共用一次上游请求。"""
        try:
            response = await load()
        except (CloudError, httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
            message = str(error) if isinstance(error, CloudError) else NETWORK_MESSAGE
            cached = services.api_cache.get("cloud-resource-fallback", key)
            if isinstance(cached, response_type):
                return cached.model_copy(update={"is_fallback": True, "message": message + "已显示最近获取的结果。"}), 15
            return empty.model_copy(update={"is_fallback": True, "message": message}), 15
        if not response.is_fallback:
            services.api_cache.set("cloud-resource-fallback", key, response, ttl_seconds=86400)
        return response, 15 if response.is_fallback else 300

    task = services.api_cache.refresh("cloud-resources", key, fetch)
    if timeout is None:
        return await asyncio.shield(task)
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
    except TimeoutError:
        cached = services.api_cache.get("cloud-resource-fallback", key)
        if isinstance(cached, response_type):
            return cached.model_copy(update={"is_fallback": True, "message": timeout_message + "，已显示最近获取的结果。"})
        return empty.model_copy(update={"is_fallback": True, "message": timeout_message})


def _covers(request: Request, services: Services, items: list[CloudResourceHit]) -> list[CloudResourceHit]:
    """按本次请求的 Sidecar 地址包装外链封面。"""
    return [
        item.model_copy(update={"cover_url": _proxied_cover(request, services, item.cover_url)})
        if item.cover_url else item for item in items
    ]


async def _library(
    services, settings, refresh, platform, keyword="", *, timeout: float | None = 6.0,
) -> CloudSearchResponse:
    """同一公开来源在资源广场和单独筛选时共用缓存，并为聚合目录提供限时与旧缓存兜底。"""
    return await _resources(
        services, settings, refresh, ("library", platform, keyword), CloudSearchResponse(),
        lambda: search_library(settings, platform, keyword),
        timeout=timeout,
    )


async def _bounded_catalog(services, settings, refresh: bool, *, timeout: float = 6.0) -> CloudCatalogResponse:
    """为聚合推荐目录提供独立限时并支持回退历史快照。"""
    return await _resources(
        services, settings, refresh, ("catalog",), CloudCatalogResponse(),
        lambda: load_catalog(settings, refresh=refresh),
        timeout=timeout,
        timeout_message="推荐服务响应较慢，已先行展示其余公开目录",
    )


@cloud_router.get("/resources/catalog")
async def resource_catalog(request: Request, services: Services, refresh: bool = False) -> CloudCatalogResponse:
    """并行读取推荐目录和公开文件库，各自保留最近成功目录。"""
    settings = await services.db.get_settings()
    response, *libraries = await asyncio.gather(
        _bounded_catalog(services, settings, refresh),
        *(_library(services, settings, refresh, platform, timeout=6.0) for platform in LIBRARIES),
    )
    popular = list(response.popular)
    categories = list(response.categories)
    messages = [response.message] if response.message else []
    for platform, library in zip(LIBRARIES, libraries, strict=True):
        label = PLATFORMS[platform].label
        if library.items:
            categories.append(CloudResourceCategory(id=platform, name=label, items=library.items))
            popular.extend(library.items[:3])
        if library.message:
            messages.append(label + " · " + library.message)
    return CloudCatalogResponse(popular=_covers(request, services, popular), categories=[
        section.model_copy(update={"items": _covers(request, services, section.items)}) for section in categories
    ], is_fallback=response.is_fallback or any(lib.is_fallback for lib in libraries), message=" ".join(messages) or None)


async def _bounded_resource_search(
    services, settings, refresh, keyword: str, selected: str, *, timeout: float | None = 6.0,
) -> CloudSearchResponse:
    """为聚合网盘关键词搜索增加限时并复用最近成功结果。"""
    return await _resources(
        services, settings, refresh, ("search", keyword, selected), CloudSearchResponse(),
        lambda: search_resources(settings, keyword, selected, refresh=refresh),
        timeout=timeout,
        timeout_message="公开网盘服务响应较慢，已先展示其余资源库结果",
    )


@cloud_router.get("/resources/search")
async def resource_search(
    request: Request, services: Services, q: str = Query(min_length=1), platform: str = "all", refresh: bool = False,
) -> CloudSearchResponse:
    """按关键字搜索文析公开资源，可指定网盘平台。"""
    keyword = q.strip()
    if not keyword:
        raise ApiError(422, "INVALID_CLOUD_QUERY", "请输入要搜索的关键词。")
    selected = "all" if platform == "all" else platform_key(platform)
    if selected == "other" and platform != "other":
        raise ApiError(422, "INVALID_CLOUD_PLATFORM", "请选择有效的资源平台。")
    settings = await services.db.get_settings()
    if selected in LIBRARIES:
        library = await _library(services, settings, refresh, selected, keyword, timeout=None)
        return library.model_copy(update={"items": _covers(request, services, library.items)})
    primary = _bounded_resource_search(
        services, settings, refresh, keyword, selected, timeout=6.0 if selected == "all" else None,
    )
    extras = [_library(services, settings, refresh, p, keyword, timeout=6.0) for p in LIBRARIES] if selected == "all" else []
    results = await asyncio.gather(primary, *extras)
    items = {item.url: item for group in results for item in group.items}
    messages = [group.message for group in results if group.message]
    return CloudSearchResponse(items=_covers(request, services, list(items.values())), total=len(items),
                               message=" ".join(messages) or None, is_fallback=any(group.is_fallback for group in results))


def _account_view(account: CloudAccountRecord) -> CloudAccountView:
    """只返回脱敏预览及公开账号元数据。"""
    return CloudAccountView(
        id=account.id, platform=account.platform, platform_label=PLATFORMS[account.platform].label,
        name=account.name, is_default=account.is_default,
        created_at=account.created_at, updated_at=account.updated_at,
        credential_preview="••••••••",
    )


def _credential(value: str) -> str:
    """校验账号凭证格式并转换请求参数错误。"""
    try:
        return clean_credential(value)
    except CloudError as error:
        raise ApiError(422, "INVALID_CLOUD_CREDENTIAL", str(error)) from None


@cloud_router.get("/accounts")
async def list_accounts(services: Services) -> CloudAccountsResponse:
    """列出已保存账号的脱敏信息。"""
    return CloudAccountsResponse(items=[_account_view(row) for row in await services.db.list_cloud_accounts()])


def _new_account(body: CloudAccountCreateRequest, account_id: str) -> CloudAccountRecord:
    """检查平台和凭证格式，准备本机账号记录。"""
    platform = _platform(body.platform)
    if platform.key in LIBRARIES:
        raise ApiError(422, "INVALID_CLOUD_ACCOUNT", "此文件库使用公开访问，无需配置账号。")
    credential = _credential(body.credential.get_secret_value())
    if not credential:
        raise ApiError(422, "INVALID_CLOUD_ACCOUNT", "请填写该网盘的 Cookie 或 Token。")
    now = datetime.now(UTC).isoformat()
    return CloudAccountRecord(account_id, platform.key, body.name.strip(), credential, body.is_default, now, now)


@cloud_router.post("/accounts")
async def create_account(body: CloudAccountCreateRequest, services: Services) -> CloudAccountView:
    """保存用户填写的凭证，并可将其设为该平台的默认账号。"""
    account = _new_account(body, uuid4().hex)
    if not account.name:
        raise ApiError(422, "INVALID_CLOUD_ACCOUNT", "请填写账号名称。")
    await services.db.insert_cloud_account(account)
    return _account_view(account)


@cloud_router.post("/accounts/login")
async def login_account(body: CloudAccountLoginRequest, services: Services) -> CloudAccountView:
    """验证后才写入账号，重复确认同一次登录时返回已保存的结果。"""
    account = _new_account(body, "login-" + body.login_id.hex)
    previous = await services.db.get_cloud_account(account.id)
    if previous is None:
        try:
            async with build_http_client(await services.db.get_settings()) as client:
                identity = await verify_account(client, account.platform, account.credential)
        except CloudError as error:
            raise ApiError(422, "CLOUD_LOGIN_FAILED", str(error)) from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            raise ApiError(502, "CLOUD_LOGIN_UNAVAILABLE", NETWORK_MESSAGE) from None
        if not identity:
            raise ApiError(422, "CLOUD_LOGIN_FAILED", "网盘未确认账号身份，请完成网页登录后重试。")
        if not account.name:
            name = identity if account.credential not in identity else PLATFORMS[account.platform].label + "账号"
            account = replace(account, name=name)
        if await services.db.insert_cloud_account(account):
            return _account_view(account)
        previous = await services.db.get_cloud_account(account.id)
    if previous is None or previous.platform != account.platform:
        raise ApiError(409, "CLOUD_LOGIN_CONFLICT", "本次登录已变更，请重新打开登录页。")
    return _account_view(previous)


@cloud_router.patch("/accounts/{account_id}")
async def update_account(account_id: str, body: CloudAccountUpdateRequest, services: Services) -> CloudAccountView:
    """更新账号名称、凭证和默认标记，留空的凭证继续沿用。"""
    name = body.name.strip() if body.name is not None else None
    if name == "":
        raise ApiError(422, "INVALID_CLOUD_ACCOUNT", "账号名称不能为空。")
    credential = _credential(body.credential.get_secret_value()) if body.credential is not None else None
    account = await services.db.update_cloud_account(
        account_id, name=name, credential=credential or None, is_default=body.is_default,
    )
    if account is None:
        raise ApiError(404, "CLOUD_ACCOUNT_NOT_FOUND", "网盘账号不存在。")
    return _account_view(account)


@cloud_router.delete("/accounts/{account_id}")
async def delete_account(account_id: str, services: Services) -> dict[str, bool]:
    """删除指定网盘账号及其本地凭证。"""
    return {"ok": await services.db.delete_cloud_account(account_id)}


@cloud_router.post("/accounts/{account_id}/test")
async def test_account(account_id: str, services: Services) -> CloudAccountTestResponse:
    """用保存的凭证查询网盘用户信息。"""
    account = await services.db.get_cloud_account(account_id)
    if account is None:
        raise ApiError(404, "CLOUD_ACCOUNT_NOT_FOUND", "网盘账号不存在。")
    try:
        async with build_http_client(await services.db.get_settings()) as client:
            info = await verify_account(client, account.platform, account.credential)
        if account.credential in info:
            info = account.name
        return CloudAccountTestResponse(ok=True, connected=True, account_info=info, message="网盘账号连接成功。")
    except CloudError as error:
        return CloudAccountTestResponse(ok=False, connected=False, message=str(error))
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return CloudAccountTestResponse(ok=False, connected=False, message=NETWORK_MESSAGE)


@cloud_router.get("/favorites")
async def list_favorites(services: Services) -> CloudFavoritesResponse:
    """列出保存的网盘收藏。"""
    return CloudFavoritesResponse(items=[
        item.model_copy(update={"platform_label": PLATFORMS[item.platform].label})
        for item in await services.db.list_cloud_favorites()
    ])


@cloud_router.post("/favorites")
async def create_favorite(body: CloudFavoriteCreateRequest, services: Services) -> CloudFavorite:
    """保存一条识别过的网盘分享链接和提取码。"""
    _platform(body.platform)
    link = _link(body.url, body.passcode)
    title = body.title.strip()
    if not title or link is None or link.platform != body.platform:
        raise ApiError(422, "INVALID_CLOUD_FAVORITE", "请填写收藏名称和匹配网盘平台的分享链接。")
    favorite = CloudFavorite(
        id=uuid4().hex, title=title, platform=link.platform, platform_label=link.platform_label,
        url=link.url, passcode=link.passcode or "",
        created_at=datetime.now(UTC),
    )
    await services.db.insert_cloud_favorite(favorite)
    return favorite


@cloud_router.delete("/favorites/{fav_id}")
async def delete_favorite(fav_id: str, services: Services) -> dict[str, bool]:
    """移除一条网盘收藏。"""
    return {"ok": await services.db.delete_cloud_favorite(fav_id)}


@cloud_router.get("/history")
async def list_history(services: Services) -> CloudHistoryResponse:
    """返回最近 50 次已保存的网盘解析。"""
    return CloudHistoryResponse(items=[
        item.model_copy(update={"platform_label": PLATFORMS[item.platform].label})
        for item in await services.db.list_cloud_history()
    ])


@cloud_router.delete("/history")
async def clear_history(services: Services) -> dict[str, bool]:
    """清空网盘解析历史。"""
    await services.db.clear_cloud_history()
    return {"ok": True}
