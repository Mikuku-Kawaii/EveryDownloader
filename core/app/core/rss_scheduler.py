"""定时同步 Mikan RSS，按订阅过滤并通过持久化队列派发新剧集。"""

import asyncio
import logging
import re
from datetime import UTC, datetime
from hashlib import sha256
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import ParseError

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.core.models import AppSettings, CreateTaskRequest, RssSubscription, RssSyncResponse
from app.core.orchestrator import TaskOrchestrator
from app.core.organizer import parse_anime
from app.db import Database
from app.providers.base import build_http_client

logger = logging.getLogger(__name__)


def _entries(xml: bytes, base_url: str, sub: RssSubscription):
    """按订阅正则筛选条目，解析种子附件或磁力链接。"""
    include = re.compile(sub.include_regex, re.I) if sub.include_regex else None
    exclude = re.compile(sub.exclude_regex, re.I) if sub.exclude_regex else None
    channel = ElementTree.fromstring(xml, forbid_dtd=True).find("{*}channel")
    if channel is None:
        raise ValueError("订阅地址没有返回有效的 RSS 频道")
    for item in channel.findall("{*}item"):
        title = (item.findtext("{*}title") or "").strip()
        if not title or (include and not include.search(title)) or (exclude and exclude.search(title)):
            continue
        enclosure = item.find("{*}enclosure")
        url = enclosure.get("url") if enclosure is not None else None
        if not url:
            url = (item.findtext("{*}link") or "").strip()
            if not (url.startswith("magnet:?") or urlsplit(url).path.lower().endswith(".torrent")):
                continue
        url = urljoin(base_url, url.strip())
        scheme = urlsplit(url).scheme
        if scheme not in {"http", "https", "magnet"}:
            continue
        payload = {"magnet" if scheme == "magnet" else "torrent_url": url}
        identity = (item.findtext("{*}guid") or "").strip() or url
        key = "mikan:rss:" + sha256(identity.encode()).hexdigest()
        yield title, payload, key


class RssScheduler:
    """共用手动及定时同步入口，可从数据库加载定时任务的最新设置。"""

    def __init__(self, db: Database | None = None, orchestrator: TaskOrchestrator | None = None) -> None:
        self.db = db
        self.orchestrator = orchestrator
        self._scheduler: AsyncIOScheduler | None = None
        self._lock = asyncio.Lock()
        self._interval = 30

    async def start(self) -> None:
        """读取已保存的同步周期，并在当前事件循环启动定时调度。"""
        if self.db is None or self.orchestrator is None:
            raise ValueError("启动定时同步需要数据库和任务调度器")
        settings = await self.db.get_settings()
        self.set_interval(settings.rss_interval_minutes)
        if self._scheduler is None:
            self._scheduler = AsyncIOScheduler(timezone=UTC)
            self._scheduler.add_job(self._tick, "interval", minutes=self._interval, id="mikan-rss",
                                    coalesce=True, max_instances=1)
            self._scheduler.start()

    def set_interval(self, minutes: int) -> None:
        """立即重排下次定时同步，无需重启服务。"""
        if minutes < 1:
            raise ValueError("RSS 同步周期至少为 1 分钟")
        if minutes != self._interval and self._scheduler is not None:
            self._scheduler.reschedule_job("mikan-rss", trigger="interval", minutes=minutes)
        self._interval = minutes

    async def stop(self) -> None:
        """停止定时调度，并等待正在使用数据库的同步退出。"""
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
            await asyncio.sleep(0)
            async with self._lock:
                pass

    async def _tick(self) -> None:
        """按当次保存的代理、BT 引擎和同步周期运行。"""
        await self.sync_all(await self.db.get_settings())

    async def sync_all(self, settings: AppSettings) -> RssSyncResponse:
        """立即同步构造时绑定的数据库中所有启用订阅。"""
        if self.db is None or self.orchestrator is None:
            raise ValueError("立即同步需要数据库和任务调度器")
        return await self.sync_now(settings, self.db, self.orchestrator)

    async def sync_now(
        self, settings: AppSettings, db: Database, orchestrator: TaskOrchestrator
    ) -> RssSyncResponse:
        """ApiServices.rss_sync 回调，串行化并发的定时和手动同步。"""
        async with self._lock, build_http_client(settings) as client:
            self.set_interval(settings.rss_interval_minutes)
            synced = created = failed = 0
            for sub in await db.list_subscriptions():
                if not sub.enabled:
                    continue
                latest = sub.latest_episode
                last_synced = sub.last_synced_at
                matched = False
                try:
                    response = await client.get(sub.feed_url)
                    if response.status_code in {401, 403, 429}:
                        raise ValueError("订阅源限制访问，请检查验证状态或代理设置")
                    response.raise_for_status()
                    entries = list(_entries(response.content, str(response.url), sub))
                    first_sync_trim = sub.last_synced_at is None and len(entries) > 3
                    trimmed_count = 0
                    for idx, (title, payload, key) in enumerate(entries):
                        matched = True
                        state = await db.get_cache(key)
                        if state is not True:
                            if first_sync_trim and idx >= 1:
                                # 首次同步命中大量历史旧集时，仅将最新一集入队，其余历史条目记入去重缓存防轰炸
                                await db.set_cache(key, True, ttl_seconds=float("inf"))
                                trimmed_count += 1
                            else:
                                # 只在派发中断后检查历史队列；已完成的记录可跨重启和删单去重。
                                queued = state == "pending" and await self._already_queued(db, key)
                                if not queued:
                                    await db.set_cache(key, "pending", ttl_seconds=float("inf"))
                                    await orchestrator.create_task(CreateTaskRequest(
                                        title=title, category="anime", provider="mikan", engine=settings.bt_engine,
                                        engine_badge="qBittorrent · BT" if settings.bt_engine == "qbit" else "aria2c · BT",
                                        payload=payload, options={"rss_entry_key": key, "subgroup": sub.subgroup},
                                    ))
                                    created += 1
                                await db.set_cache(key, True, ttl_seconds=float("inf"))
                        _, _, episode = parse_anime(title)
                        previous = re.fullmatch(r"EP(\d+)", latest or "")
                        if episode is not None and (not previous or episode > int(previous[1])):
                            latest = f"EP{episode:02d}"
                    synced += 1
                    last_synced = datetime.now(UTC)
                    status = "同步完成" if matched else "同步完成，暂无匹配剧集"
                    if latest:
                        status = f"已拉取至 {latest}"
                    if trimmed_count:
                        status += f"（已跳过 {trimmed_count} 条旧集）"
                    if sub.schedule_hint:
                        status += f" · {sub.schedule_hint}"
                except Exception as exc:
                    failed += 1
                    if isinstance(exc, re.error):
                        reason = "过滤正则无效，请检查订阅规则"
                    elif isinstance(exc, (DefusedXmlException, ParseError)):
                        reason = "订阅 XML 格式无效或包含禁止的声明"
                    elif isinstance(exc, httpx.HTTPError):
                        reason = "无法读取订阅，请检查地址、网络或代理设置"
                    else:
                        reason = str(exc)
                    status = f"同步失败：{reason}"
                    logger.warning("订阅 %s 同步失败：%s", sub.id, reason)
                await db.update_subscription(sub.id, {
                    "latest_episode": latest, "status_text": status, "last_synced_at": last_synced,
                })
            message = f"已同步 {synced} 条 Mikan RSS 订阅"
            if failed:
                message += f"，{failed} 条失败"
            return RssSyncResponse(synced_count=synced, new_tasks=created, message=message)

    @staticmethod
    async def _already_queued(db: Database, key: str) -> bool:
        """检查上次中断的条目是否已经由编排器持久化。"""
        for task in await db.list_tasks():
            if task.provider == "mikan":
                try:
                    _, options = await db.get_task_inputs(task.id)
                except KeyError:
                    continue
                if options.get("rss_entry_key") == key:
                    return True
        return False
