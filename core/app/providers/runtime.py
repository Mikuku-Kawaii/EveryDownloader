"""数据源治理运行时：三态熔断器、并发信号量、独立超时预算、6 态健康快照与统一注册。"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from weakref import WeakKeyDictionary

import httpx
from pydantic import BaseModel

from app.core.cache import ApiResponseCache
from app.core.models import AppSettings, MediaCategory, ProviderHealth

ProviderStatus = Literal[
    "healthy",
    "degraded",
    "proxy_required",
    "auth_required",
    "blocked",
    "offline",
    "circuit_open",
]
CircuitState = Literal["closed", "open", "half_open"]

_DEFAULT_COOLDOWN_SECONDS = 90.0
_RICH_HEALTH_FIELDS = frozenset(ProviderHealth.model_fields)


def build_health(
    *,
    ok: bool,
    count: int = 0,
    status: ProviderStatus | None = None,
    error_code: str | None = None,
    message: str | None = None,
    latency_ms: int | None = None,
    cached: bool = False,
    is_fallback: bool = False,
    cooldown_until: datetime | None = None,
) -> ProviderHealth:
    """构造兼容基线与扩展契约的 ProviderHealth 对象。"""
    resolved_status = status or ("healthy" if ok else "offline")
    payload: dict[str, Any] = {
        "ok": ok,
        "count": count,
        "message": message,
    }
    optional_fields = {
        "status": resolved_status,
        "error_code": error_code,
        "latency_ms": latency_ms,
        "cached": cached,
        "is_fallback": is_fallback,
        "cooldown_until": cooldown_until,
    }
    for key, value in optional_fields.items():
        if key in _RICH_HEALTH_FIELDS:
            payload[key] = value
    return ProviderHealth(**payload)


def health_status_of(health: ProviderHealth) -> ProviderStatus:
    """从 ProviderHealth 安全读取 6 态诊断值，兼容基线模型。"""
    value = getattr(health, "status", None)
    if isinstance(value, str) and value:
        return value  # type: ignore[return-value]
    return "healthy" if health.ok else "offline"


def classify_error(exc: Exception, settings: AppSettings | None = None) -> tuple[ProviderStatus, str, str]:
    """将常见网络、代理、鉴权与反爬异常分类为统一诊断状态。"""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        cf_mitigated = exc.response.headers.get("cf-mitigated", "").lower()
        body_snippet = ""
        try:
            body_snippet = exc.response.text[:600].lower()
        except Exception:
            body_snippet = ""
        if code in (401, 403) and (
            cf_mitigated == "challenge"
            or "cloudflare" in body_snippet
            or "making sure you're not a bot" in body_snippet
            or "anubis" in body_snippet
            or "captcha" in body_snippet
        ):
            return "blocked", "ANTI_BOT_BLOCKED", f"站点开启访问验证或反爬拦截（HTTP {code}），请切换备用源"
        if code == 404 and ("防火墙" in body_snippet or "waf" in body_snippet):
            return "blocked", "ANTI_BOT_BLOCKED", "站点防火墙拦截（HTTP 404 WAF），请切换备用源"
        if code in (401, 403):
            return "auth_required", f"HTTP_{code}", f"站点要求认证或拒绝访问（HTTP {code}），请检查凭据或代理"
        if code == 429:
            return "degraded", "RATE_LIMITED", "站点请求频率受限（HTTP 429），请稍后重试"
        return "offline", f"HTTP_{code}", f"远端返回 HTTP {code}，请稍后重试"
    if isinstance(exc, (httpx.ProxyError, httpx.ConnectTimeout, httpx.ConnectError)):
        if settings is not None and not settings.active_proxy_url:
            return "proxy_required", "PROXY_REQUIRED", "直连无法访问该站点，请开启代理或检查网络后重试"
        return "offline", "CONNECT_FAILED", "无法连接到数据源，请检查网络或代理设置"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        if settings is not None and not settings.active_proxy_url:
            return "proxy_required", "TIMEOUT_PROXY_HINT", "请求超时，若处于受限网络请尝试开启代理"
        return "offline", "TIMEOUT", "请求数据源超时，请稍后重试"
    message = str(exc).strip() or "数据源响应无效"
    if any(word in message for word in ("人机验证", "验证码", "防火墙", "拦截", "blocked")):
        return "blocked", "ANTI_BOT_BLOCKED", message
    if any(word in message for word in ("密钥", "登录", "Cookie", "Token", "API Key", "slskd")):
        return "auth_required", "AUTH_REQUIRED", message
    return "offline", "UPSTREAM_ERROR", message


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    """描述单个数据源的分类、并发限额、超时预算与替代源。"""

    id: str
    name: str
    category: str
    access_mode: str = "direct"
    channel: str = "proxy_or_direct"
    fallback_alternatives: tuple[str, ...] = ()
    timeout_seconds: float = 12.0
    max_concurrency: int = 3
    failure_threshold: int = 2
    cooldown_seconds: float = _DEFAULT_COOLDOWN_SECONDS
    default_blocked: bool = False
    blocked_message: str | None = None


@dataclass(slots=True)
class ProviderCircuit:
    """维护单源三态熔断状态与最近一次观测回执。"""

    state: CircuitState = "closed"
    failure_count: int = 0
    opened_at_monotonic: float | None = None
    cooldown_seconds: float = _DEFAULT_COOLDOWN_SECONDS
    cooldown_until: datetime | None = None
    last_status: ProviderStatus = "healthy"
    last_ok: bool = True
    last_count: int = 0
    last_error_code: str | None = None
    last_message: str | None = None
    last_latency_ms: int | None = None
    last_cached: bool = False
    last_is_fallback: bool = False
    half_open_in_flight: bool = False


def _default_specs() -> dict[str, ProviderSpec]:
    """构建全量已审计数据源的默认治理元数据。"""
    specs = [
        # 动漫与番剧
        ProviderSpec("nyaa", "Nyaa", "anime", "direct", "proxy_or_direct", ("dmhy", "acgrip", "subsplease"), 12.0, 3),
        ProviderSpec("mikan", "Mikan", "anime", "direct", "proxy_or_direct", ("bangumi", "dmhy", "acgnx"), 10.0, 2),
        ProviderSpec("bangumi", "Bangumi.tv", "anime", "direct", "direct", ("anilist", "mikan"), 8.0, 3),
        ProviderSpec("subsplease", "SubsPlease", "anime", "direct", "proxy_or_direct", ("nyaa", "tokyotosho"), 10.0, 3),
        ProviderSpec("anilist", "AniList", "anime", "direct", "proxy_or_direct", ("bangumi",), 8.0, 3),
        ProviderSpec("dmhy", "动漫花园", "anime", "direct", "proxy_or_direct", ("acgnx", "kisssub", "acgrip"), 12.0, 2),
        ProviderSpec("bangumi_moe", "萌番组", "anime", "direct", "proxy_or_direct", ("dmhy", "acgrip"), 10.0, 2),
        ProviderSpec("acgrip", "ACG.RIP", "anime", "direct", "proxy_or_direct", ("dmhy", "nyaa"), 10.0, 2),
        ProviderSpec("tokyotosho", "Tokyo Toshokan", "anime", "direct", "proxy_or_direct", ("nyaa", "subsplease"), 10.0, 2),
        ProviderSpec("acgnx", "末日动漫 AcgnX", "anime", "direct", "proxy_or_direct", ("dmhy", "kisssub"), 10.0, 2),
        ProviderSpec("kisssub", "爱恋动漫", "anime", "direct", "proxy_or_direct", ("comicat", "dmhy"), 10.0, 2),
        ProviderSpec("comicat", "漫猫动漫", "anime", "direct", "proxy_or_direct", ("kisssub", "dmhy"), 10.0, 2),
        ProviderSpec("knaben_anime", "Knaben Anime", "anime", "direct", "proxy_or_direct", ("nyaa", "tokyotosho"), 10.0, 2),
        # 影视与剧集
        ProviderSpec("tpb", "The Pirate Bay", "movie", "direct", "proxy_or_direct", ("yts", "torrents_csv", "knaben"), 10.0, 3),
        ProviderSpec("yts", "YTS", "movie", "direct", "proxy_or_direct", ("tpb", "knaben", "torrents_csv"), 10.0, 3),
        ProviderSpec("knaben", "Knaben", "movie", "direct", "proxy_or_direct", ("tpb", "torrents_csv"), 10.0, 3),
        ProviderSpec("eztv", "EZTV", "movie", "direct", "proxy_or_direct", ("knaben_tv", "torrents_csv"), 10.0, 3),
        ProviderSpec("torrents_csv", "Torrents-CSV", "movie", "direct", "proxy_or_direct", ("tpb", "knaben"), 10.0, 3),
        ProviderSpec("knaben_tv", "Knaben TV", "movie", "direct", "proxy_or_direct", ("eztv", "torrents_csv"), 10.0, 3),
        ProviderSpec("archive_movies", "Internet Archive 影视", "movie", "direct", "proxy_or_direct", ("blender", "nasa"), 12.0, 2),
        ProviderSpec("blender", "Blender Open Movies", "movie", "direct", "proxy_or_direct", ("archive_movies",), 10.0, 2),
        ProviderSpec("nyaa_live", "Nyaa 真人影视", "movie", "direct", "proxy_or_direct", ("tpb", "knaben"), 10.0, 2),
        ProviderSpec("nasa", "NASA 影像库", "movie", "direct", "direct", ("archive_movies",), 10.0, 3),
        ProviderSpec("tmdb", "TMDB / Cinemeta / TVMaze", "movie", "auth_optional", "proxy_or_direct", (), 8.0, 3),
        # 字幕
        ProviderSpec("opensubtitles_v3", "OpenSubtitles v3", "subtitle", "direct", "proxy_or_direct", ("yifysubtitles", "xunlei_sub"), 6.0, 3),
        ProviderSpec("xunlei_sub", "迅雷公开字幕", "subtitle", "direct", "direct", ("opensubtitles_v3", "yifysubtitles"), 6.0, 3),
        ProviderSpec("yifysubtitles", "YIFY Subtitles", "subtitle", "direct", "proxy_or_direct", ("opensubtitles_v3", "xunlei_sub"), 6.0, 2),
        ProviderSpec("subhd", "SubHD", "subtitle", "discover_only", "direct", ("xunlei_sub", "opensubtitles_v3"), 6.0, 2),
        ProviderSpec(
            "zimuku", "Zimuku", "subtitle", "blocked", "direct", ("xunlei_sub", "opensubtitles_v3", "yifysubtitles"),
            6.0, 1, 1, _DEFAULT_COOLDOWN_SECONDS, True,
            "Zimuku 站点防火墙拦截（HTTP 404 WAF），已熔断降级。请使用 迅雷公开字幕 或 OpenSubtitles v3",
        ),
        ProviderSpec(
            "opensubtitles", "OpenSubtitles", "subtitle", "auth_optional", "proxy_or_direct",
            ("opensubtitles_v3", "yifysubtitles"), 6.0, 2, 1, _DEFAULT_COOLDOWN_SECONDS, False,
            "OpenSubtitles 网页版启用 Anubis 人机验证（HTTP 401），未配置 API Key 时已熔断；请使用 OpenSubtitles v3 或配置 OPENSUBTITLES_API_KEY",
        ),
        # 音乐 / OST / ASMR / 播客 / 有声书
        ProviderSpec("bilibili_music", "B站音乐", "audio", "direct", "direct", ("youtube_music", "nyaa_audio"), 10.0, 3),
        ProviderSpec("nyaa_audio", "Nyaa Audio", "audio", "direct", "proxy_or_direct", ("dmhy_music", "knaben_audio"), 12.0, 3),
        ProviderSpec(
            "khinsider", "KHInsider", "audio", "blocked", "proxy_or_direct", ("zophar", "ocremix", "nyaa_audio"),
            8.0, 1, 1, _DEFAULT_COOLDOWN_SECONDS, True,
            "KHInsider 已启用 Cloudflare 人机挑战（HTTP 403），已熔断。请改用 Zophar、OC ReMix 或 Nyaa Audio",
        ),
        ProviderSpec("bandcamp", "Bandcamp", "audio", "discover_only", "proxy_or_direct", ("openverse_audio", "hearthis"), 12.0, 2),
        ProviderSpec("slskd", "Soulseek · slskd", "audio", "auth_required", "local_service", ("nyaa_audio", "knaben_audio"), 10.0, 2),
        ProviderSpec("asmr_one", "asmr.one", "audio", "direct", "proxy_or_direct", ("japanese_asmr", "asmr_jp", "youtube"), 8.0, 3),
        ProviderSpec("japanese_asmr", "Japanese ASMR", "audio", "direct", "proxy_or_direct", ("asmr_one", "asmr_jp"), 12.0, 2),
        ProviderSpec("ximalaya_asmr", "喜马拉雅 ASMR", "audio", "direct", "direct", ("firstory_asmr",), 10.0, 3),
        ProviderSpec("firstory_asmr", "Firstory ASMR", "audio", "direct", "proxy_or_direct", ("ximalaya_asmr",), 10.0, 3),
        ProviderSpec("asmr_jp", "日语 ASMR", "audio", "direct", "proxy_or_direct", ("japanese_asmr", "asmr_one"), 10.0, 3),
        ProviderSpec("asmr_en", "英语 ASMR", "audio", "direct", "proxy_or_direct", ("youtube_channels", "podcasts"), 10.0, 3),
        ProviderSpec("youtube", "YouTube ASMR", "audio", "direct", "proxy_or_direct", ("youtube_channels", "asmr_one"), 22.0, 2),
        ProviderSpec("dmhy_music", "动漫花园音乐", "audio", "direct", "proxy_or_direct", ("nyaa_audio",), 12.0, 2),
        ProviderSpec("zophar", "Zophar's Domain", "audio", "direct", "proxy_or_direct", ("ocremix", "nyaa_audio"), 12.0, 2),
        ProviderSpec("ocremix", "OC ReMix", "audio", "direct", "proxy_or_direct", ("zophar", "nyaa_audio"), 10.0, 2),
        ProviderSpec("archive_audio", "Netlabels", "audio", "direct", "proxy_or_direct", ("openverse_audio", "knaben_audio"), 12.0, 2),
        ProviderSpec("netease", "网易云音乐", "audio", "auth_optional", "direct", ("youtube_music", "deezer"), 10.0, 3),
        ProviderSpec("qqmusic", "QQ 音乐", "audio", "discover_only", "direct", ("netease", "youtube_music"), 10.0, 2),
        ProviderSpec("youtube_music", "YouTube Music", "audio", "direct", "proxy_or_direct", ("deezer", "netease"), 10.0, 3),
        ProviderSpec("youtube_channels", "YouTube ASMR 频道", "audio", "direct", "proxy_or_direct", ("asmr_one", "podcasts"), 10.0, 3),
        ProviderSpec("podcasts", "播客发现", "audio", "direct", "direct", ("librivox", "youtube_channels"), 12.0, 3),
        ProviderSpec("librivox", "LibriVox 有声书", "audio", "direct", "proxy_or_direct", ("podcasts",), 10.0, 3),
        ProviderSpec("deezer", "Deezer", "audio", "discover_only", "proxy_or_direct", ("youtube_music", "openverse_audio"), 8.0, 3),
        ProviderSpec("openverse_audio", "Openverse CC Audio", "audio", "direct", "proxy_or_direct", ("hearthis", "archive_audio"), 10.0, 3),
        ProviderSpec("hearthis", "Hearthis.at", "audio", "direct", "proxy_or_direct", ("openverse_audio", "bandcamp"), 10.0, 3),
        ProviderSpec("knaben_audio", "Knaben FLAC", "audio", "direct", "proxy_or_direct", ("nyaa_audio", "archive_audio"), 10.0, 2),
        # 流媒体发现
        ProviderSpec("bilibili_discover", "Bilibili 发现", "streaming", "direct", "direct", ("niconico_discover", "peertube_discover"), 8.0, 3),
        ProviderSpec("niconico_discover", "NicoNico 发现", "streaming", "direct", "proxy_or_direct", ("bilibili_discover", "peertube_discover"), 10.0, 2),
        ProviderSpec("peertube_discover", "PeerTube 发现", "streaming", "direct", "proxy_or_direct", ("bilibili_discover",), 10.0, 2),
    ]
    return {spec.id: spec for spec in specs}


class ProviderRuntime:
    """统一管理所有数据源的三态熔断器、信号量、超时预算与诊断快照。"""

    def __init__(self) -> None:
        """初始化默认源规格表与每事件循环并发原语。"""
        self._specs: dict[str, ProviderSpec] = _default_specs()
        self._circuits: dict[str, ProviderCircuit] = {}
        self._semaphores: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]] = WeakKeyDictionary()
        for spec in self._specs.values():
            circuit = ProviderCircuit(cooldown_seconds=spec.cooldown_seconds)
            if spec.default_blocked:
                circuit.state = "open"
                circuit.last_ok = False
                circuit.last_status = "blocked"
                circuit.last_error_code = "ANTI_BOT_BLOCKED"
                circuit.last_message = spec.blocked_message
            self._circuits[spec.id] = circuit

    def register_spec(self, spec: ProviderSpec) -> None:
        """登记或更新单个数据源的治理元数据。"""
        key = spec.id.casefold()
        self._specs[key] = spec
        if key not in self._circuits:
            circuit = ProviderCircuit(cooldown_seconds=spec.cooldown_seconds)
            if spec.default_blocked:
                circuit.state = "open"
                circuit.last_ok = False
                circuit.last_status = "blocked"
                circuit.last_error_code = "ANTI_BOT_BLOCKED"
                circuit.last_message = spec.blocked_message
            self._circuits[key] = circuit

    def get_spec(self, provider_id: str) -> ProviderSpec:
        """读取数据源规格，未预设时返回安全的默认规格。"""
        key = provider_id.casefold()
        if key in self._specs:
            return self._specs[key]
        return ProviderSpec(id=key, name=provider_id, category="other")

    def _circuit(self, provider_id: str) -> ProviderCircuit:
        """取得或初始化源状态记录。"""
        key = provider_id.casefold()
        if key not in self._circuits:
            spec = self.get_spec(key)
            self._circuits[key] = ProviderCircuit(cooldown_seconds=spec.cooldown_seconds)
        return self._circuits[key]

    def semaphore(self, provider_id: str) -> asyncio.Semaphore:
        """为当前事件循环返回数据源独占并发信号量。"""
        loop = asyncio.get_running_loop()
        bucket = self._semaphores.setdefault(loop, {})
        key = provider_id.casefold()
        if key not in bucket:
            bucket[key] = asyncio.Semaphore(max(1, self.get_spec(key).max_concurrency))
        return bucket[key]

    def timeout_budget(self, provider_id: str) -> float:
        """返回单个数据源的独立超时预算（秒）。"""
        return self.get_spec(provider_id).timeout_seconds

    def circuit_state(self, provider_id: str) -> CircuitState:
        """读取当前熔断状态；冷却到期时自动进入半开（half_open）状态。"""
        circuit = self._circuit(provider_id)
        spec = self.get_spec(provider_id)
        if spec.default_blocked and circuit.opened_at_monotonic is None and circuit.last_status == "blocked":
            return "open"
        if circuit.state == "open" and circuit.opened_at_monotonic is not None:
            if time.monotonic() >= circuit.opened_at_monotonic + circuit.cooldown_seconds:
                circuit.state = "half_open"
                circuit.half_open_in_flight = False
        return circuit.state

    def can_execute(self, provider_id: str, *, is_probe: bool = False) -> tuple[bool, ProviderHealth | None]:
        """检查熔断器是否放行本次请求，半开态仅允许单个探针通过。"""
        key = provider_id.casefold()
        spec = self.get_spec(key)
        circuit = self._circuit(key)
        if is_probe:
            return True, None
        if spec.default_blocked and circuit.last_status == "blocked":
            return False, build_health(
                ok=False,
                count=0,
                status="blocked",
                error_code="ANTI_BOT_BLOCKED",
                message=circuit.last_message or spec.blocked_message or f"{spec.name} 已被反爬拦截",
                cooldown_until=circuit.cooldown_until,
            )
        state = self.circuit_state(key)
        if state == "open":
            if circuit.last_status == "blocked":
                return False, build_health(
                    ok=False,
                    count=0,
                    status="blocked",
                    error_code="ANTI_BOT_BLOCKED",
                    message=circuit.last_message or f"{spec.name} 遇到反爬拦截，请切换备用源",
                    cooldown_until=circuit.cooldown_until,
                )
            return False, build_health(
                ok=False,
                count=0,
                status="circuit_open",
                error_code="CIRCUIT_OPEN",
                message=f"{spec.name} 熔断冷却中，请稍后重试或切换备用源",
                cooldown_until=circuit.cooldown_until,
            )
        if state == "half_open":
            if circuit.half_open_in_flight:
                return False, build_health(
                    ok=False,
                    count=0,
                    status="circuit_open",
                    error_code="CIRCUIT_HALF_OPEN_BUSY",
                    message=f"{spec.name} 正在执行恢复探测，请稍候",
                    cooldown_until=circuit.cooldown_until,
                )
            circuit.half_open_in_flight = True
        return True, None

    def record_result(
        self,
        provider_id: str,
        *,
        ok: bool,
        count: int = 0,
        status: ProviderStatus | None = None,
        error_code: str | None = None,
        message: str | None = None,
        latency_ms: int | None = None,
        cached: bool = False,
        is_fallback: bool = False,
    ) -> ProviderHealth:
        """更新数据源状态并推进三态熔断器迁移。"""
        key = provider_id.casefold()
        spec = self.get_spec(key)
        circuit = self._circuit(key)
        circuit.half_open_in_flight = False
        resolved_status: ProviderStatus = status or ("healthy" if ok else "offline")
        if ok and resolved_status == "healthy" and message and ("降级" in message or "仅" in message or "部分" in message):
            resolved_status = "degraded"

        circuit.last_ok = ok
        circuit.last_count = count
        circuit.last_status = resolved_status
        circuit.last_error_code = error_code
        circuit.last_message = message
        circuit.last_latency_ms = latency_ms
        circuit.last_cached = cached
        circuit.last_is_fallback = is_fallback

        if ok and resolved_status in ("healthy", "degraded"):
            circuit.state = "closed"
            circuit.failure_count = 0
            circuit.opened_at_monotonic = None
            circuit.cooldown_until = None
        elif resolved_status == "auth_required":
            # 未配置本地账号/Key 属于待配置状态，不触发故障熔断
            circuit.state = "closed"
            circuit.failure_count = 0
            circuit.opened_at_monotonic = None
            circuit.cooldown_until = None
        else:
            circuit.failure_count += 1
            threshold = 1 if resolved_status == "blocked" else max(1, spec.failure_threshold)
            if circuit.state == "half_open" or circuit.failure_count >= threshold:
                circuit.state = "open"
                circuit.opened_at_monotonic = time.monotonic()
                circuit.cooldown_until = datetime.now(UTC) + timedelta(seconds=circuit.cooldown_seconds)

        return build_health(
            ok=ok,
            count=count,
            status=resolved_status,
            error_code=error_code,
            message=message,
            latency_ms=latency_ms,
            cached=cached,
            is_fallback=is_fallback,
            cooldown_until=circuit.cooldown_until,
        )

    def reset(self, provider_id: str) -> None:
        """重置指定数据源的熔断器，用于手动探测恢复。"""
        key = provider_id.casefold()
        spec = self.get_spec(key)
        self._circuits[key] = ProviderCircuit(cooldown_seconds=spec.cooldown_seconds)

    async def run_guarded(
        self,
        provider_id: str,
        call: Callable[[], Awaitable[tuple[Any, ProviderHealth]]],
        *,
        settings: AppSettings | None = None,
        timeout: float | None = None,
        is_probe: bool = False,
    ) -> tuple[Any, ProviderHealth]:
        """在并发信号量、独立超时预算与熔断器保护下执行数据源调用。"""
        allowed, blocked_health = self.can_execute(provider_id, is_probe=is_probe)
        if not allowed and blocked_health is not None:
            return [], blocked_health

        budget = timeout if timeout is not None else self.timeout_budget(provider_id)
        started = time.monotonic()
        try:
            async with self.semaphore(provider_id), asyncio.timeout(budget):
                items, raw_health = await call()
        except Exception as exc:
            elapsed = max(0, round((time.monotonic() - started) * 1000))
            status, error_code, msg = classify_error(exc, settings)
            health = self.record_result(
                provider_id,
                ok=False,
                count=0,
                status=status,
                error_code=error_code,
                message=msg,
                latency_ms=elapsed,
                is_fallback=False,
            )
            return [], health

        elapsed = max(0, round((time.monotonic() - started) * 1000))
        status = health_status_of(raw_health)
        if not raw_health.ok and status == "offline" and raw_health.message:
            if "验证" in raw_health.message or "403" in raw_health.message or "401" in raw_health.message or "WAF" in raw_health.message:
                status = "blocked"
            elif "slskd" in raw_health.message or "密钥" in raw_health.message or "登录" in raw_health.message:
                status = "auth_required"
            elif "代理" in raw_health.message and settings is not None and not settings.active_proxy_url:
                status = "proxy_required"
        health = self.record_result(
            provider_id,
            ok=raw_health.ok,
            count=raw_health.count,
            status=status,
            error_code=getattr(raw_health, "error_code", None),
            message=raw_health.message,
            latency_ms=getattr(raw_health, "latency_ms", None) or elapsed,
            cached=bool(getattr(raw_health, "cached", False)),
            is_fallback=bool(getattr(raw_health, "is_fallback", False)),
        )
        return items, health

    def _effective_status(self, spec: ProviderSpec, circuit: ProviderCircuit, settings: AppSettings) -> dict[str, Any]:
        """结合当前配置与熔断状态计算单源诊断字典。"""
        state = self.circuit_state(spec.id)
        status = circuit.last_status
        ok = circuit.last_ok
        error_code = circuit.last_error_code
        message = circuit.last_message

        # 动态判断需账号/本地配置/可选 Key 的来源
        if spec.id == "slskd" and (not settings.slskd_url.strip() or not settings.slskd_api_key.strip()):
            status, ok, error_code = "auth_required", False, "SLSKD_NOT_CONFIGURED"
            message = "未配置 slskd 服务地址或 API 密钥，请在设置中填写后启用"
        elif spec.id == "opensubtitles" and not os.environ.get("OPENSUBTITLES_API_KEY", "").strip():
            status, ok, error_code = "blocked", False, "ANTI_BOT_BLOCKED"
            message = spec.blocked_message
        elif spec.id == "opensubtitles" and os.environ.get("OPENSUBTITLES_API_KEY", "").strip() and status == "blocked":
            status, ok, error_code, message = "healthy", True, None, "已配置 OpenSubtitles 官方 API Key"
        elif spec.id == "tmdb" and not settings.tmdb_api_key.strip() and status == "healthy" and message is None:
            status = "degraded"
            message = "未配置 TMDB Key，当前使用 Cinemeta + TVMaze + IMDb 免密钥元数据链"
        elif state == "open" and status not in ("blocked", "auth_required"):
            status = "circuit_open"
            ok = False
            error_code = error_code or "CIRCUIT_OPEN"

        return {
            "id": spec.id,
            "name": spec.name,
            "category": spec.category,
            "access_mode": spec.access_mode,
            "channel": spec.channel,
            "fallback_alternatives": list(spec.fallback_alternatives),
            "ok": ok,
            "count": circuit.last_count,
            "status": status,
            "error_code": error_code,
            "message": message,
            "latency_ms": circuit.last_latency_ms,
            "cached": circuit.last_cached,
            "is_fallback": circuit.last_is_fallback,
            "cooldown_until": circuit.cooldown_until.isoformat() if circuit.cooldown_until else None,
        }

    def health_snapshot(self, registry: Any, settings: AppSettings) -> dict[str, Any]:
        """输出与契约 GET /api/providers/health 一致的当前已注册数据源健康快照与汇总。"""
        known_ids: list[str] = []
        seen: set[str] = set()

        def _add(pid: str) -> None:
            k = pid.casefold()
            if k not in seen:
                seen.add(k)
                known_ids.append(k)

        for registered in getattr(registry, "_providers", {}).keys():
            _add(registered)
        for registered in getattr(registry, "subtitle_providers", {}).keys():
            _add(registered)
        if getattr(registry, "movie_meta_provider", None) is not None:
            _add("tmdb")
        if getattr(registry, "bangumi_provider", None) is not None:
            _add("bangumi")
        if getattr(registry, "anilist_provider", None) is not None:
            _add("anilist")
        if getattr(registry, "bangumi_provider", None) is not None and getattr(registry, "stream_sniffer", None) is not None:
            for pid in ("bilibili_discover", "niconico_discover", "peertube_discover"):
                _add(pid)

        providers: list[dict[str, Any]] = []
        summary = {
            "online": 0,
            "degraded": 0,
            "proxy_required": 0,
            "auth_required": 0,
            "blocked": 0,
            "offline": 0,
            "total": 0,
        }
        for pid in known_ids:
            spec = self.get_spec(pid)
            circuit = self._circuit(pid)
            row = self._effective_status(spec, circuit, settings)
            providers.append(row)
            st = row["status"]
            if st == "healthy":
                summary["online"] += 1
            elif st == "degraded":
                summary["degraded"] += 1
            elif st == "proxy_required":
                summary["proxy_required"] += 1
            elif st == "auth_required":
                summary["auth_required"] += 1
            elif st == "blocked":
                summary["blocked"] += 1
            else:
                summary["offline"] += 1
        summary["total"] = len(providers)
        return {"ok": True, "summary": summary, "providers": providers}

    async def probe_provider(self, registry: Any, provider_id: str, settings: AppSettings) -> dict[str, Any]:
        """重置对应数据源熔断状态并执行单源实时探测。"""
        key = provider_id.casefold()
        self.reset(key)
        spec = self.get_spec(key)
        started = time.monotonic()

        provider = registry.get(key)
        subtitle = getattr(registry, "subtitle_providers", {}).get(key)
        discover_registered = (
            key in ("bilibili_discover", "niconico_discover", "peertube_discover")
            and getattr(registry, "bangumi_provider", None) is not None
            and getattr(registry, "stream_sniffer", None) is not None
        )
        has_special = (
            (key == "tmdb" and getattr(registry, "movie_meta_provider", None) is not None)
            or (key == "bangumi" and getattr(registry, "bangumi_provider", None) is not None)
            or (key == "anilist" and getattr(registry, "anilist_provider", None) is not None)
            or discover_registered
        )
        if provider is None and subtitle is None and not has_special:
            raise KeyError(provider_id)
        probe_fn = getattr(provider or subtitle, "probe", None)

        if callable(probe_fn):
            _, health = await self.run_guarded(key, lambda: probe_fn(settings), settings=settings, is_probe=True)
        elif provider is not None:
            filters: dict[str, Any] = {"refresh": True}
            if key in ("asmr_one", "youtube", "youtube_channels", "podcasts", "librivox"):
                from app.core.models import AudioSubtype
                filters["subtype"] = AudioSubtype.ASMR
            elif MediaCategory.AUDIO in getattr(provider, "supported_categories", []):
                from app.core.models import AudioSubtype
                subtypes = getattr(provider, "audio_subtypes", ())
                if subtypes:
                    filters["subtype"] = subtypes[0]
            _, health = await self.run_guarded(
                key,
                lambda: provider.search("Dune" if MediaCategory.MOVIE in provider.supported_categories else "", filters, 1, settings),
                settings=settings,
                is_probe=True,
            )
        elif subtitle is not None:
            _, health = await self.run_guarded(
                key,
                lambda: subtitle.search("Dune", "tt15239678", None, settings),
                settings=settings,
                is_probe=True,
            )
        elif key == "tmdb" and getattr(registry, "movie_meta_provider", None) is not None:
            async def _probe_meta() -> tuple[list[Any], ProviderHealth]:
                meta = await registry.movie_meta_provider.get_meta("Dune: Part Two", settings)
                return [meta], build_health(
                    ok=not meta.is_fallback,
                    count=1,
                    status="degraded" if meta.is_fallback else "healthy",
                    is_fallback=meta.is_fallback,
                    message="使用免 Key/离线元数据链" if meta.is_fallback or not settings.tmdb_api_key else None,
                )

            _, health = await self.run_guarded(key, _probe_meta, settings=settings, is_probe=True)
        elif key == "bangumi":
            from app.providers.anime.bangumi import BangumiProvider
            bgm = getattr(registry, "bangumi_provider", None) or BangumiProvider()

            async def _probe_bgm() -> tuple[list[Any], ProviderHealth]:
                wall = await bgm.list_bangumi("all", "", settings)
                return wall.items, build_health(
                    ok=not wall.is_fallback,
                    count=wall.total,
                    status="degraded" if wall.is_fallback else "healthy",
                    is_fallback=wall.is_fallback,
                    message=wall.message,
                )

            _, health = await self.run_guarded(key, _probe_bgm, settings=settings, is_probe=True)
        elif key == "anilist":
            from app.providers.anime.anilist import AniListProvider
            al = AniListProvider()

            async def _probe_al() -> tuple[list[Any], ProviderHealth]:
                rows = await al.search_anime("Frieren", settings, per_page=3)
                return rows, build_health(ok=bool(rows), count=len(rows), status="healthy" if rows else "degraded")

            _, health = await self.run_guarded(key, _probe_al, settings=settings, is_probe=True)
        elif key in ("bilibili_discover", "niconico_discover", "peertube_discover"):
            from app.providers.streaming.discover import discover_streaming
            src = key.removesuffix("_discover")

            async def _probe_stream() -> tuple[list[Any], ProviderHealth]:
                res = await discover_streaming(src, q="ASMR" if src != "peertube" else "blender", page=1, settings=settings)
                items = res.get("items", [])
                st = (res.get("provider_status") or {}).get(src)
                if isinstance(st, ProviderHealth):
                    return items, st
                return items, build_health(ok=bool(items), count=len(items), status="healthy" if items else "offline")

            _, health = await self.run_guarded(key, _probe_stream, settings=settings, is_probe=True)
        else:
            elapsed = max(0, round((time.monotonic() - started) * 1000))
            health = self.record_result(key, ok=False, count=0, status="offline", error_code="NOT_REGISTERED", message=f"数据源 {provider_id} 尚未注册", latency_ms=elapsed)

        row = self._effective_status(spec, self._circuit(key), settings)
        if not row["latency_ms"]:
            row["latency_ms"] = max(0, round((time.monotonic() - started) * 1000))
        return {"ok": bool(health.ok), "provider": row}


def register_all_providers(
    registry: Any,
    *,
    bin_dir: Path | None = None,
    cache: ApiResponseCache[BaseModel] | None = None,
) -> Any:
    """将全部现有源与 2026 已验证新源统一注册到 ProviderRegistry。"""
    from app.providers.anime import AniListProvider, BangumiProvider, MikanProvider, NyaaProvider, SubsPleaseProvider
    from app.providers.archive import ArchiveProvider
    from app.providers.audio import register_audio_providers
    from app.providers.movie import (
        OpenSubtitlesProvider,
        OpenSubtitlesV3Provider,
        SubHdProvider,
        TmdbProvider,
        TpbProvider,
        XunleiSubtitleProvider,
        YifySubtitlesProvider,
        ZimukuProvider,
    )
    from app.providers.movie.catalogs import (
        BlenderProvider,
        EztvProvider,
        KnabenAnimeProvider,
        KnabenProvider,
        KnabenTvProvider,
        NasaProvider,
        NyaaLiveProvider,
        TorrentsCsvProvider,
        YtsProvider,
    )
    from app.providers.streaming import StreamSniffer
    from app.providers.torrent_feeds import AnimeFeedProvider

    shared_cache = cache if cache is not None else ApiResponseCache[BaseModel]()
    for source in (
        NyaaProvider(),
        MikanProvider(),
        SubsPleaseProvider(shared_cache),
        AnimeFeedProvider(
            "dmhy",
            "动漫花园",
            (
                "https://share.dmhy.org/topics/rss/sort_id/2/rss.xml",
                "https://dmhy.anoneko.com/topics/rss/sort_id/2/rss.xml",
                "https://dmhy.anoneko.com/topics/rss/rss.xml",
            ),
            MediaCategory.ANIME,
            shared_cache,
        ),
        AnimeFeedProvider("bangumi_moe", "萌番组", "https://bangumi.moe/rss/latest", MediaCategory.ANIME, shared_cache),
        AnimeFeedProvider("acgrip", "ACG.RIP", "https://acg.rip/.xml", MediaCategory.ANIME, shared_cache),
        AnimeFeedProvider("tokyotosho", "Tokyo Toshokan", "https://www.tokyotosho.info/rss.php?filter=1", MediaCategory.ANIME, shared_cache),
        AnimeFeedProvider(
            "acgnx",
            "末日动漫 AcgnX",
            ("https://share.acgnx.se/rss.xml", "https://www.acgnx.se/rss.xml"),
            MediaCategory.ANIME,
            shared_cache,
        ),
        AnimeFeedProvider("kisssub", "爱恋动漫", "https://kisssub.org/rss.xml", MediaCategory.ANIME, shared_cache),
        AnimeFeedProvider("comicat", "漫猫动漫", "https://comicat.org/rss.xml", MediaCategory.ANIME, shared_cache),
        KnabenAnimeProvider(shared_cache),
        # 影视 / 剧集 / 公开影片
        TpbProvider(shared_cache),
        YtsProvider(shared_cache),
        KnabenProvider(shared_cache),
        EztvProvider(shared_cache),
        TorrentsCsvProvider(shared_cache),
        KnabenTvProvider(shared_cache),
        ArchiveProvider(MediaCategory.MOVIE, shared_cache),
        BlenderProvider(shared_cache),
        NyaaLiveProvider(shared_cache),
        NasaProvider(shared_cache),
    ):
        registry.register(source)

    registry.bangumi_provider = BangumiProvider(shared_cache)
    registry.anilist_provider = AniListProvider(shared_cache)
    registry.movie_meta_provider = TmdbProvider()

    for sub in (
        OpenSubtitlesV3Provider(),
        XunleiSubtitleProvider(),
        YifySubtitlesProvider(),
        SubHdProvider(),
        ZimukuProvider(),
        OpenSubtitlesProvider(),
    ):
        registry.register_subtitle(sub)

    register_audio_providers(registry, bin_dir=bin_dir, cache=shared_cache)
    registry.stream_sniffer = StreamSniffer(bin_dir=bin_dir)
    return registry
