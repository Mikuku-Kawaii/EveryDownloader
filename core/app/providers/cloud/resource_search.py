"""读取聚合公开网盘广场、推荐和搜索结果。"""

import json
import re
from hashlib import sha256
from urllib.parse import urlsplit

import httpx

from app.core.models import AppSettings, CloudCatalogResponse, CloudResourceCategory, CloudResourceHit, CloudSearchResponse
from app.providers import build_http_client
from app.providers.cloud.link_parser import extract_links, http_url
from app.providers.cloud.platforms import PLATFORMS, platform_from_host, platform_key
from app.providers.cloud.transport import (
    NETWORK_MESSAGE, CloudError, JsonObject, check_http, flag, json_object, obj, provider_failure, string,
)

_ENDPOINT_UNAVAILABLE = {404, 405, 406}


def _endpoint(settings: AppSettings) -> str:
    """验证自定义资源服务的 HTTP 根地址。"""
    address = http_url(settings.cloud_search_endpoint.strip())
    if not address or urlsplit(address).query or urlsplit(address).fragment:
        raise CloudError("公开资源服务地址无效，请在设置中填写 HTTP 或 HTTPS 服务地址。")
    return address.rstrip("/") + "/api/v1"


def _resource_payload(value: JsonObject) -> JsonObject:
    """展开服务响应，保留拒绝或限流的中文提示。"""
    if value.get("type") == "error" or value.get("success") is False:
        raise provider_failure(value, default="聚合公开网盘服务暂不可用，请稍后重试。")
    data = value.get("data")
    if isinstance(data, list):
        return {"results": data}
    return {**value, **data} if isinstance(data, dict) else value


async def _get(client: httpx.AsyncClient, url: str, params: dict[str, str]) -> JsonObject:
    """请求公开资源聚合 JSON 接口，报告实际的响应状态。"""
    response = await client.get(url, params=params, follow_redirects=False)
    value = json_object(response)
    if response.status_code == 403:
        raise CloudError("聚合公开网盘服务暂不可访问，请检查服务地址或稍后重试。", status=403)
    check_http(response)
    return _resource_payload(value)


def _raw_hits(value: JsonObject) -> list:
    """读取公开资源数组，区分空结果和无效响应。"""
    raw = value.get("results", value.get("items", value.get("resources")))
    if not isinstance(raw, list):
        raise CloudError("聚合公开网盘服务返回了无效的结果列表。")
    return raw


def _normalize_hits(raw: list, category: str = "") -> list[CloudResourceHit]:
    """归一化对象、旧版数组和一个资源中的多网盘链接。"""
    result: dict[tuple[str, str], CloudResourceHit] = {}
    for value in raw:
        if isinstance(value, list) and len(value) >= 4:
            value = dict(zip(("source", "title", "url", "cloud_name", "datetime"), value))
        if not isinstance(value, dict):
            continue
        links = [link for link in value.get("links", []) if isinstance(link, dict)] if isinstance(
            value.get("links"), list,
        ) else []
        if not links:
            links = [value]
        for entry in links:
            raw_url = string(entry, "share_link", "url")
            share = next(iter(extract_links(raw_url)), None)
            url = share.url if share else http_url(raw_url)
            if not url and re.match(r"^(?:magnet:\?xt=urn:btih:|ed2k://\|file\|)", raw_url, re.I):
                url = raw_url
            if not url:
                continue
            detected = platform_from_host(urlsplit(url).hostname or "") if url.startswith(("http://", "https://")) else None
            hint = string(entry, "platform", "cloud_name") or string(value, "platform", "cloud_name")
            platform = share.platform if share else detected.key if detected else platform_key(hint)
            declared_id = string(value, "id", "recommendation_id")
            digest = sha256(url.encode()).hexdigest()[:20]
            resource_id = declared_id if declared_id and len(links) == 1 else digest
            status = string(entry, "validity") or string(value, "validity")
            if status not in {"valid", "invalid", "unknown"}:
                status = "unknown"
            key = (platform, share.share_id or url if share else url)
            passcode = string(entry, "passcode", "password") or string(value, "passcode", "password") or (
                share.passcode or "" if share else ""
            )
            if key in result and (result[key].passcode or not passcode):
                continue
            result[key] = CloudResourceHit(
                id=resource_id, title=string(value, "title", "name") or "未命名资源",
                platform=platform, platform_label=PLATFORMS[platform].label if platform in PLATFORMS else "其他",
                url=url, passcode=passcode, category=string(value, "category") or category,
                cover_url=http_url(string(value, "cover_url", "coverUrl")),
                updated_at=string(value, "updated_at", "datetime", "date") or None, validity=status,
            )
    return list(result.values())


async def load_catalog(settings: AppSettings, *, refresh: bool) -> CloudCatalogResponse:
    """读取分类目录，必要时改用推荐接口补全热门资源。"""
    endpoint = _endpoint(settings)
    async with build_http_client(settings) as client:
        fallback = False
        try:
            data = await _get(
                client, endpoint + "/resources/catalog", {"refresh_section": "popular"} if refresh else {},
            )
        except CloudError as error:
            if error.status not in _ENDPOINT_UNAVAILABLE and not (error.status and error.status >= 500):
                raise
            data, fallback = {}, True
        categories = []
        raw_categories = data.get("categories", [])
        if not isinstance(raw_categories, list):
            raise CloudError("聚合公开网盘服务返回了无效的分类列表。")
        for raw in raw_categories:
            entry = obj(raw)
            category_id, name = string(entry, "id"), string(entry, "name")
            if category_id and name:
                entries = entry.get("resources", entry.get("items", []))
                categories.append(CloudResourceCategory(
                    id=category_id, name=name, items=_normalize_hits(entries, name) if isinstance(entries, list) else [],
                ))
        raw_popular = data.get("popular")
        popular = _normalize_hits(raw_popular) if isinstance(raw_popular, list) else []
        message = "聚合分类目录暂不可用，已显示推荐内容。" if fallback else None
        if not popular:
            try:
                recommendations = await _get(
                    client, endpoint + "/resources/recommendations", {"refresh": "1"} if refresh else {},
                )
                popular = _normalize_hits(_raw_hits(recommendations))
            except (CloudError, httpx.HTTPError) as error:
                if not categories:
                    raise
                detail = str(error) if isinstance(error, CloudError) else NETWORK_MESSAGE
                fallback, message = True, detail + "已显示聚合分类目录。"
    return CloudCatalogResponse(categories=categories, popular=popular, is_fallback=fallback, message=message)


async def _search_stream(
    client: httpx.AsyncClient, url: str, params: dict[str, str],
) -> tuple[list[CloudResourceHit], bool]:
    """接收公开资源聚合事件流，在断开时保留已收到的结果。"""
    items: dict[str, CloudResourceHit] = {}
    try:
        async with client.stream(
            "GET", url, params=params, headers={"Accept": "text/event-stream"}, follow_redirects=False,
        ) as response:
            if not response.is_success:
                await response.aread()
                json_object(response)
                check_http(response)
            if "text/event-stream" not in response.headers.get("content-type", ""):
                raise CloudError("聚合公开网盘搜索服务返回了无效的事件流。")
            payload: list[str] = []
            async for line in response.aiter_lines():
                if line.startswith("data:"):
                    payload.append(line[5:].lstrip(" "))
                elif not line and payload:
                    data = _resource_payload(obj(json.loads("\n".join(payload))))
                    payload.clear()
                    if data.get("type") not in {"initial", "update", "complete"}:
                        continue
                    batch = _normalize_hits(_raw_hits(data))
                    if data.get("type") == "complete" or flag(data.get("success")):
                        return batch, True
                    items.update((hit.id, hit) for hit in batch)
    except (ValueError, httpx.HTTPError):
        if not items:
            raise CloudError("聚合公开网盘搜索事件流已中断，请检查网络后重试。") from None
    if not items:
        raise CloudError("聚合公开网盘搜索事件流提前关闭，请稍后重试。")
    return list(items.values()), False


async def search_resources(settings: AppSettings, q: str, platform: str, *, refresh: bool) -> CloudSearchResponse:
    """请求公开搜索接口并按 EveryDownloader 平台标识筛选。"""
    endpoint = _endpoint(settings)
    params = {"keyword": q, "scope": "all", "limit": "0", "format": "object"}
    if refresh:
        params["refresh"] = "1"
    async with build_http_client(settings) as client:
        complete = True
        try:
            data = await _get(client, endpoint + "/search", params)
            items = _normalize_hits(_raw_hits(data))
        except CloudError as error:
            if error.status not in _ENDPOINT_UNAVAILABLE:
                raise
            items, complete = await _search_stream(client, endpoint + "/search/stream", params)
    if platform != "all":
        items = [item for item in items if item.platform == platform]
    return CloudSearchResponse(
        items=items, total=len(items), is_fallback=not complete,
        message=None if complete else "聚合公开网盘搜索连接已中断，已显示收到的结果。",
    )
