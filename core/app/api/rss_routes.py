"""Mikan RSS 追番订阅增删改查与同步触发路由。"""

from uuid import uuid4

from fastapi import APIRouter, Depends

from app.api.deps import ApiError, Services, require_token
from app.core.models import (
    CreateRssRequest,
    RssListResponse,
    RssSubscription,
    RssSyncResponse,
    UpdateRssRequest,
)

rss_router = APIRouter(prefix="/api/rss", tags=["rss"], dependencies=[Depends(require_token)])


@rss_router.get("/subscriptions")
async def list_subscriptions(services: Services) -> RssListResponse:
    """返回 RSS 订阅及自动同步间隔。"""
    settings = await services.db.get_settings()
    return RssListResponse(
        items=await services.db.list_subscriptions(), interval_minutes=settings.rss_interval_minutes
    )


@rss_router.post("/subscriptions", status_code=201)
async def create_subscription(body: CreateRssRequest, services: Services) -> RssSubscription:
    """在锁保护下原子新增 RSS 订阅，消除并发检查-写入竞态（TOCTOU）。"""
    subscription = RssSubscription(id=f"rss-{uuid4().hex}", **body.model_dump())
    return await services.db.create_or_get_subscription(subscription)


@rss_router.patch("/subscriptions/{sub_id}")
async def update_subscription(sub_id: str, body: UpdateRssRequest, services: Services) -> RssSubscription:
    """修改 RSS 订阅表单字段。"""
    subscription = await services.db.update_subscription(
        sub_id, body.model_dump(exclude_unset=True, exclude_none=True)
    )
    if subscription is None:
        raise ApiError(404, "RSS_NOT_FOUND", "RSS 订阅不存在")
    return subscription


@rss_router.delete("/subscriptions/{sub_id}")
async def delete_subscription(sub_id: str, services: Services) -> dict[str, bool]:
    """删除一条 RSS 订阅。"""
    if not await services.db.delete_subscription(sub_id):
        raise ApiError(404, "RSS_NOT_FOUND", "RSS 订阅不存在")
    return {"ok": True}


@rss_router.post("/sync")
async def rss_sync(services: Services) -> RssSyncResponse:
    """触发 RSS 插件同步并返回本次统计。"""
    if services.rss_sync is None:
        return RssSyncResponse(synced_count=0, new_tasks=0, message="RSS 同步模块尚未接入")
    settings = await services.db.get_settings()
    return await services.rss_sync(settings, services.db, services.orchestrator)
