"""前后端契约使用的数据模型。"""

from datetime import datetime
from enum import StrEnum
from functools import cached_property
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, SecretStr, field_validator, model_validator

from app.core import proxy

SENSITIVE_SETTING_FIELDS: tuple[str, ...] = (
    "aria2_rpc_secret",
    "qbit_password",
    "slskd_api_key",
    "tmdb_api_key",
    "bilibili_cookie",
    "subhd_cookie",
)
CREDENTIAL_URL_FIELDS: tuple[str, ...] = (
    "proxy_url",
    "aria2_rpc_url",
    "qbit_url",
    "slskd_url",
)

RecoveryAction = Literal[
    "retry",
    "open_settings:engines",
    "open_settings:proxy",
    "relogin:bilibili",
    "relogin:cloud",
    "relogin:music",
    "manual_verify",
]

ProviderStatusKind = Literal[
    "healthy",
    "degraded",
    "proxy_required",
    "auth_required",
    "blocked",
    "offline",
    "circuit_open",
]


def normalize_prefer_codec(value: str | None) -> str | None:
    """将界面或历史中文视频编码偏好归一化为契约英文枚举。"""
    if value is None:
        return None
    low = str(value).strip().casefold()
    if not low or low in {"auto", "default", "自动", "默认", "自动选择"}:
        return "auto"
    if "av1" in low:
        return "av1"
    if "hevc" in low or "h.265" in low or "h265" in low or "265" in low:
        return "hevc"
    if "vp9" in low:
        return "vp9"
    if "h264" in low or "h.264" in low or "avc" in low or "264" in low:
        return "h264"
    return low


def normalize_prefer_audio(value: str | None) -> str | None:
    """将界面或历史中文音频偏好归一化为契约英文枚举。"""
    if value is None:
        return None
    low = str(value).strip().casefold()
    if not low or low in {"auto", "default", "自动", "默认", "自动选择"}:
        return "auto"
    if "dolby" in low or "eac3" in low or "杜比" in low:
        return "dolby"
    if "flac" in low or "无损" in low:
        return "flac"
    if "opus" in low or "hi-res" in low or "最高音质" in low:
        return "opus"
    if "aac" in low or "标准" in low:
        return "aac"
    return low


def normalize_proxy_policy(value: str | None) -> str:
    """将流媒体代理策略归一化为 auto | proxy | direct。"""
    if value is None:
        return "auto"
    low = str(value).strip().casefold()
    if low in {"direct", "off", "强制直连", "直连"} or "直连" in low:
        return "direct"
    if low in {"proxy", "force", "强制代理", "强制走本地代理", "走代理", "代理"} or "代理" in low:
        return "proxy"
    return "auto"


class MediaCategory(StrEnum):
    ANIME = "anime"
    MOVIE = "movie"
    AUDIO = "audio"
    STREAMING = "streaming"
    CLOUD = "cloud"
    CONVERT = "convert"


class AudioSubtype(StrEnum):
    ALBUM = "album"
    OST = "ost"
    SINGLE = "single"
    ASMR = "asmr"


class EngineType(StrEnum):
    ARIA2 = "aria2"
    QBIT = "qbit"
    HTTP_TREE = "http_tree"
    YTDLP = "ytdlp"
    BBDOWN = "bbdown"
    SLSKD = "slskd"
    FFMPEG = "ffmpeg"


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RESOLVING = "resolving"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    POSTPROCESSING = "postprocessing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AsmrNodeKind(StrEnum):
    WAV = "wav"
    FLAC = "flac"
    MP3 = "mp3"
    LRC = "lrc"
    IMG = "img"
    OTHER = "other"


class MediaMetadata(BaseModel):
    """通用媒体元数据，允许插件保留自身扩展字段。"""

    model_config = ConfigDict(extra="allow")

    subgroup: str | None = None
    rj_code: str | None = None
    circle: str | None = None
    cv_list: list[str] = Field(default_factory=list)
    duration_text: str | None = None
    has_lrc: bool = False
    artist: str | None = None
    disc_info: str | None = None
    formats: list[str] = Field(default_factory=list)


class MediaDownloadPayload(BaseModel):
    """通用下载参数，允许插件附带引擎所需的扩展字段。"""

    model_config = ConfigDict(extra="allow")

    magnet: str | None = None
    torrent_url: str | None = None
    url: str | None = None
    work_id: str | None = None


class MediaItem(BaseModel):
    id: str
    provider: str
    category: MediaCategory
    subtype: AudioSubtype | None = None
    title: str
    subtitle: str = ""
    cover_url: str | None = None
    cover_theme: str = ""
    cover_word: str = ""
    size_bytes: int | None = None
    size_text: str = ""
    seeders: int | None = None
    quality_tags: list[str] = Field(default_factory=list)
    day_of_week: str | None = None
    published_at: datetime | None = None
    preferred_engine: EngineType
    metadata: MediaMetadata = Field(default_factory=MediaMetadata)
    download_payload: MediaDownloadPayload = Field(default_factory=MediaDownloadPayload)


class SubtitleItem(BaseModel):
    id: str
    provider: str
    title: str
    language: str
    format: str
    match_score: int
    download_url: str | None = None
    direct_download: bool = True
    external_url: str | None = None
    requires_manual_verify: bool = False


class MovieMeta(BaseModel):
    title: str
    original_title: str | None = None
    year: int | None = None
    imdb_id: str | None = None
    tmdb_rating: float | None = None
    poster_code: str = ""
    poster_url: str | None = None
    overview: str = ""
    is_fallback: bool = False


class AsmrFileItem(BaseModel):
    path: str
    url: str
    size_bytes: int | None = None
    kind: AsmrNodeKind


class AsmrTrackGroup(BaseModel):
    id: str
    kind: AsmrNodeKind
    label: str
    file_count: int
    size_bytes: int | None = None
    size_text: str = ""
    default_selected: bool = False
    files: list[AsmrFileItem] = Field(default_factory=list)


class AsmrTag(BaseModel):
    """保留站点检索原名与本地化名称，数量为该标签的全站作品数。"""

    id: str
    name: str
    label: str
    aliases: list[str] = Field(default_factory=list)
    count: int = Field(ge=0)


class AsmrWorkDetail(BaseModel):
    work_id: str
    title: str
    circle: str | None = None
    cv_list: list[str] = Field(default_factory=list)
    duration_text: str | None = None
    has_lrc: bool = False
    cover_url: str | None = None
    archive_target: str = "Audio/ASMR/"
    is_fallback: bool = False
    message: str | None = None
    groups: list[AsmrTrackGroup] = Field(default_factory=list)


class StreamEpisode(BaseModel):
    id: str
    index_label: str
    title: str
    duration_text: str | None = None
    default_selected: bool = False


class StreamQualityOption(BaseModel):
    id: str
    label: str
    tag: str = ""
    desc: str = ""
    est_size_text: str = ""
    est_size_bytes: int | None = None
    audio_only: bool = False


class StreamParseResult(BaseModel):
    url: str
    provider: str
    engine: EngineType
    engine_label: str
    platform_tag: str = ""
    duration_text: str | None = None
    title: str
    author: str | None = None
    publish_date: str | None = None
    archive_dir: str
    cover_url: str | None = None
    cover_theme: str = ""
    codec_badge: str = ""
    audio_badge: str = ""
    cookie_hint: str = ""
    is_asmr_hint: bool = False
    episodes: list[StreamEpisode] = Field(default_factory=list)
    quality_options: list[StreamQualityOption] = Field(default_factory=list)


class StreamParseRequest(BaseModel):
    url: str = Field(min_length=1)
    prefer_codec: str | None = None
    prefer_audio: str | None = None
    proxy_policy: str = "auto"
    refresh: bool = False

    @field_validator("prefer_codec", mode="before")
    @classmethod
    def _norm_codec(cls, value: str | None) -> str | None:
        return normalize_prefer_codec(value)

    @field_validator("prefer_audio", mode="before")
    @classmethod
    def _norm_audio(cls, value: str | None) -> str | None:
        return normalize_prefer_audio(value)

    @field_validator("proxy_policy", mode="before")
    @classmethod
    def _norm_proxy_policy(cls, value: str | None) -> str:
        return normalize_proxy_policy(value)


class TaskSubFile(BaseModel):
    name: str
    total_bytes: int | None = None
    downloaded_bytes: int = 0
    progress: float = Field(default=0, ge=0, le=100)
    status: str = "queued"


class DownloadTask(BaseModel):
    id: str
    title: str
    category: MediaCategory
    subtype: AudioSubtype | None = None
    provider: str
    engine: EngineType
    engine_badge: str = ""
    status: TaskStatus = TaskStatus.QUEUED
    progress: float = Field(default=0, ge=0, le=100)
    speed_bps: float = Field(default=0, ge=0, allow_inf_nan=False)
    speed_text: str = "0 B/s"
    total_bytes: int | None = None
    downloaded_bytes: int = 0
    files_done: int = 0
    files_total: int | None = None
    eta_seconds: int | None = None
    detail_text: str = ""
    save_path: str | None = None
    error_message: str | None = None
    error_code: str | None = None
    recovery_action: RecoveryAction | None = None
    sub_files: list[TaskSubFile] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class CreateTaskRequest(BaseModel):
    title: str = Field(min_length=1)
    category: MediaCategory
    subtype: AudioSubtype | None = None
    provider: str
    engine: EngineType
    engine_badge: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    options: dict[str, Any] = Field(default_factory=dict)


class TaskSummary(BaseModel):
    active_count: int
    total_speed_bps: float
    total_speed_text: str
    free_disk_bytes: int
    free_disk_text: str


class TasksResponse(BaseModel):
    tasks: list[DownloadTask]
    summary: TaskSummary


class SniffRequest(BaseModel):
    text: str


class SniffResponse(BaseModel):
    matched: bool
    kind: str | None = None
    provider: str | None = None
    engine: EngineType | None = None
    engine_badge: str | None = None
    title: str | None = None
    action: str | None = None
    normalized_url: str | None = None
    code: str | None = None


class ProviderHealth(BaseModel):
    ok: bool
    count: int = 0
    status: ProviderStatusKind = "healthy"
    error_code: str | None = None
    message: str | None = None
    latency_ms: int | None = None
    cached: bool = False
    is_fallback: bool = False
    cooldown_until: datetime | None = None

    @model_validator(mode="after")
    def _sync_default_status(self) -> "ProviderHealth":
        """当调用方仅传 ok=False 时自动补齐降级状态。"""
        if "status" not in self.model_fields_set and not self.ok:
            self.status = "degraded"
        return self


class ProviderHealthItem(ProviderHealth):
    id: str
    name: str
    category: str
    access_mode: str = "direct"
    channel: str = "proxy_or_direct"
    fallback_alternatives: list[str] = Field(default_factory=list)


class ProviderHealthSummary(BaseModel):
    online: int = 0
    degraded: int = 0
    proxy_required: int = 0
    auth_required: int = 0
    blocked: int = 0
    offline: int = 0
    total: int = 0


class ProviderHealthListResponse(BaseModel):
    ok: bool = True
    summary: ProviderHealthSummary
    providers: list[ProviderHealthItem] = Field(default_factory=list)


class ProviderProbeResponse(BaseModel):
    ok: bool = True
    provider: ProviderHealthItem


class UnifiedSearchResponse(BaseModel):
    query: str
    elapsed_ms: int = 0
    total_count: int = 0
    groups: dict[str, list[MediaItem]] = Field(default_factory=dict)
    provider_status: dict[str, ProviderHealth] = Field(default_factory=dict)


class StreamingDiscoverResponse(BaseModel):
    source: str
    items: list[MediaItem] = Field(default_factory=list)
    total: int = 0
    provider_status: dict[str, ProviderHealth] = Field(default_factory=dict)


class SearchResponse(BaseModel):
    items: list[MediaItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    is_fallback: bool = False
    provider_status: dict[str, ProviderHealth] = Field(default_factory=dict)


class SubtitleSearchResponse(BaseModel):
    items: list[SubtitleItem] = Field(default_factory=list)
    total: int = 0
    primary_source: str | None = None
    is_fallback: bool = False
    provider_status: dict[str, ProviderHealth] = Field(default_factory=dict)


class CreateRssRequest(BaseModel):
    title: str = Field(min_length=1)
    subgroup: str = ""
    feed_url: str = Field(min_length=1)
    include_regex: str = ""
    exclude_regex: str = ""
    schedule_hint: str = ""
    enabled: bool = True


class UpdateRssRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1)
    subgroup: str | None = None
    feed_url: str | None = Field(default=None, min_length=1)
    include_regex: str | None = None
    exclude_regex: str | None = None
    schedule_hint: str | None = None
    enabled: bool | None = None


class RssSubscription(CreateRssRequest):
    id: str
    latest_episode: str | None = None
    status_text: str = "尚未同步"
    last_synced_at: datetime | None = None


class RssListResponse(BaseModel):
    items: list[RssSubscription]
    interval_minutes: int


class RssSyncResponse(BaseModel):
    synced_count: int
    new_tasks: int
    message: str


class AppSettings(BaseModel):
    _netease_session: SecretStr | None = PrivateAttr(default=None)
    _qqmusic_session: SecretStr | None = PrivateAttr(default=None)
    _youtube_music_session: SecretStr | None = PrivateAttr(default=None)
    _music_revision: str = PrivateAttr(default="")
    theme: str = "dark"
    accent: str = "sakura"
    proxy_enabled: bool = False
    proxy_url: str = ""
    proxy_follow_system: bool = False
    download_dir: str = Field(default="Downloads", min_length=1)
    max_concurrent_tasks: int = Field(default=3, ge=1, le=16)
    clipboard_sniff_enabled: bool = True
    bt_engine: Literal[EngineType.ARIA2, EngineType.QBIT] = EngineType.ARIA2
    aria2_rpc_url: str = "http://127.0.0.1:6800/jsonrpc"
    aria2_rpc_secret: str = ""
    qbit_url: str = "http://127.0.0.1:8080"
    qbit_username: str = ""
    qbit_password: str = ""
    qbit_path: str = ""
    slskd_url: str = "http://127.0.0.1:5030"
    slskd_api_key: str = ""
    tmdb_api_key: str = ""
    bilibili_cookie: str = ""
    subhd_cookie: str = ""
    rss_interval_minutes: int = Field(default=30, ge=1, le=1440)
    cloud_search_endpoint: str = "https://pan.dr7786.top"
    cloud_github_mirror: str = ""
    cloud_auto_sniff: bool = True
    auto_check_updates: bool = True
    has_aria2_rpc_secret: bool = False
    has_qbit_password: bool = False
    has_slskd_api_key: bool = False
    has_tmdb_api_key: bool = False
    has_bilibili_cookie: bool = False
    has_subhd_cookie: bool = False
    has_proxy_credentials: bool = False

    @model_validator(mode="after")
    def _sync_has_flags(self) -> "AppSettings":
        """当存在明文凭证时同步更新对应的 has_* 布尔状态。"""
        for field_name in SENSITIVE_SETTING_FIELDS:
            if getattr(self, field_name):
                setattr(self, f"has_{field_name}", True)
        if proxy.has_credentials(self.proxy_url):
            self.has_proxy_credentials = True
        return self

    def redacted(self) -> "AppSettings":
        """返回敏感字段脱敏为空串（含凭证的 URL 密码掩码）且保留真实 has_* 状态的对外模型。"""
        updates: dict[str, Any] = {}
        for field_name in SENSITIVE_SETTING_FIELDS:
            value = getattr(self, field_name)
            updates[f"has_{field_name}"] = bool(value) or bool(getattr(self, f"has_{field_name}"))
            updates[field_name] = ""
        has_proxy_creds = proxy.has_credentials(self.proxy_url) or self.has_proxy_credentials
        updates["has_proxy_credentials"] = has_proxy_creds
        for url_field in CREDENTIAL_URL_FIELDS:
            url_value = getattr(self, url_field)
            if proxy.has_credentials(url_value):
                updates[url_field] = proxy.mask_url(url_value)
        return self.model_copy(update=updates)

    @cached_property
    def _system_proxy(self) -> str:
        """同一次查询或下载共用系统地址，下一次读取设置时重新解析。"""
        return proxy.system_proxy_url()

    @property
    def active_proxy_url(self) -> str:
        """返回本次请求应使用的代理，空字符串表示直连。"""
        if not self.proxy_enabled:
            return ""
        return self._system_proxy if self.proxy_follow_system else self.proxy_url.strip()


class AppSettingsPatch(BaseModel):
    """支持局部更新设置，并允许显式传入 null 清空敏感密钥。"""

    theme: str | None = None
    accent: str | None = None
    proxy_enabled: bool | None = None
    proxy_url: str | None = None
    proxy_follow_system: bool | None = None
    download_dir: str | None = Field(default=None, min_length=1)
    max_concurrent_tasks: int | None = Field(default=None, ge=1, le=16)
    clipboard_sniff_enabled: bool | None = None
    bt_engine: Literal[EngineType.ARIA2, EngineType.QBIT] | None = None
    aria2_rpc_url: str | None = None
    aria2_rpc_secret: str | None = None
    qbit_url: str | None = None
    qbit_username: str | None = None
    qbit_password: str | None = None
    qbit_path: str | None = None
    slskd_url: str | None = None
    slskd_api_key: str | None = None
    tmdb_api_key: str | None = None
    bilibili_cookie: str | None = None
    subhd_cookie: str | None = None
    rss_interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    cloud_search_endpoint: str | None = None
    cloud_github_mirror: str | None = None
    cloud_auto_sniff: bool | None = None
    auto_check_updates: bool | None = None
    clear_secrets: list[str] | None = None
    has_aria2_rpc_secret: bool | None = None
    has_qbit_password: bool | None = None
    has_slskd_api_key: bool | None = None
    has_tmdb_api_key: bool | None = None
    has_bilibili_cookie: bool | None = None
    has_subhd_cookie: bool | None = None
    has_proxy_credentials: bool | None = None


class CloudPlatformInfo(BaseModel):
    key: str
    label: str
    short_name: str
    supports_share_parse: bool
    requires_account: bool
    supports_accounts: bool = True
    auth_hint: str
    account_count: int = 0


class CloudPlatformsResponse(BaseModel):
    platforms: list[CloudPlatformInfo]


class ExtractedCloudLink(BaseModel):
    platform: str
    platform_label: str
    url: str
    passcode: str | None = None
    share_id: str | None = None
    supports_parse: bool


class CloudExtractRequest(BaseModel):
    text: str


class CloudExtractResponse(BaseModel):
    links: list[ExtractedCloudLink]


class CloudParseRequest(BaseModel):
    url: str = Field(min_length=1)
    passcode: str = ""
    folder_id: str = ""
    account_id: str | None = None
    save_history: bool = True


class CloudBreadcrumb(BaseModel):
    id: str
    name: str


class CloudFileEntry(BaseModel):
    id: str
    name: str
    is_dir: bool
    size_bytes: int | None = Field(default=None, ge=0)
    size_text: str = ""
    updated_at: str | None = None
    file_type: Literal["folder", "video", "audio", "image", "archive", "document", "other"] = "other"
    download_url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    extra: dict[str, Any] = Field(default_factory=dict)


class CloudParseResponse(BaseModel):
    ok: bool
    platform: str
    platform_label: str
    share_url: str
    passcode: str
    share_title: str = ""
    folder_id: str = ""
    breadcrumbs: list[CloudBreadcrumb] = Field(default_factory=list)
    items: list[CloudFileEntry] = Field(default_factory=list)
    requires_account: bool = False
    message: str | None = None


class CloudResolveRequest(BaseModel):
    platform: str
    share_url: str
    passcode: str = ""
    account_id: str | None = None
    item: CloudFileEntry


class CloudResolveResponse(BaseModel):
    ok: bool
    download_url: str | None = None
    filename: str
    headers: dict[str, str] = Field(default_factory=dict)
    size_bytes: int | None = None
    message: str | None = None


class CloudResourceHit(BaseModel):
    id: str
    title: str
    platform: str
    platform_label: str
    url: str
    passcode: str = ""
    category: str = ""
    cover_url: str | None = None
    updated_at: str | None = None
    validity: Literal["valid", "unknown", "invalid"] = "unknown"


class CloudResourceCategory(BaseModel):
    id: str
    name: str
    items: list[CloudResourceHit] = Field(default_factory=list)


class CloudCatalogResponse(BaseModel):
    categories: list[CloudResourceCategory] = Field(default_factory=list)
    popular: list[CloudResourceHit] = Field(default_factory=list)
    is_fallback: bool = False
    message: str | None = None


class CloudSearchResponse(BaseModel):
    items: list[CloudResourceHit] = Field(default_factory=list)
    total: int = 0
    is_fallback: bool = False
    message: str | None = None


class CloudAccountCreateRequest(BaseModel):
    platform: str
    name: str = Field(min_length=1)
    credential: SecretStr = Field(min_length=1)
    is_default: bool = False


class CloudAccountLoginRequest(CloudAccountCreateRequest):
    """验证并保存一次由用户确认的网盘登录。"""

    login_id: UUID
    name: str = ""


class CloudAccountUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    credential: SecretStr | None = None
    is_default: bool | None = None


class CloudAccountView(BaseModel):
    id: str
    platform: str
    platform_label: str
    name: str
    is_default: bool
    credential_preview: str
    created_at: datetime
    updated_at: datetime


class CloudAccountsResponse(BaseModel):
    items: list[CloudAccountView]


class CloudAccountTestResponse(BaseModel):
    ok: bool
    connected: bool
    account_info: str | None = None
    message: str


class CloudFavoriteCreateRequest(BaseModel):
    title: str = Field(min_length=1)
    platform: str
    url: str = Field(min_length=1)
    passcode: str = ""


class CloudFavorite(CloudFavoriteCreateRequest):
    id: str
    platform_label: str = ""
    created_at: datetime


class CloudFavoritesResponse(BaseModel):
    items: list[CloudFavorite]


class CloudHistoryEntry(CloudFavoriteCreateRequest):
    id: str
    platform_label: str = ""
    parsed_at: datetime


class CloudHistoryResponse(BaseModel):
    items: list[CloudHistoryEntry]


class EngineStatus(BaseModel):
    name: str
    display_name: str
    role: str
    installed: bool
    version: str | None = None
    path: str | None = None
    latest_version: str | None = None
    update_available: bool = False
    hot_updatable: bool = False
    status_text: str


class EngineListResponse(BaseModel):
    engines: list[EngineStatus]


class EngineCheckUpdatesResponse(EngineListResponse):
    message: str


class EngineUpdateResponse(BaseModel):
    ok: Literal[True] = True
    engine: EngineStatus
    message: str


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    uptime_sec: float
    free_disk_bytes: int
    free_disk_text: str


def format_bytes(n: int) -> str:
    """将字节数格式化为以 1024 为进位的容量。"""
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if abs(value) < 1024 or unit == "PiB":
            break
        value /= 1024
    number = f"{value:.2f}".rstrip("0").rstrip(".")
    return f"{number} {unit}"


def format_speed(bps: float) -> str:
    """按界面契约的惯用速率单位格式化每秒字节数。"""
    value = format_bytes(round(bps)).replace("iB", "B")
    return f"{value}/s"


BangumiDay = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun", "movie", "ova"]


class BangumiCard(BaseModel):
    bangumi_id: str
    title: str
    cover_url: str | None = None
    day_of_week: BangumiDay
    day_label: str
    update_text: str = ""
    updated_today: bool = False
    rss_url: str
    cover_theme: str = "slate"


class BangumiListResponse(BaseModel):
    source: str = "mikan"
    items: list[BangumiCard] = Field(default_factory=list)
    total: int = 0
    is_fallback: bool = False
    refresh_pending: bool = False
    season: str | None = None
    seasons: list[str] = Field(default_factory=list)
    message: str | None = None

    def for_day(self, day: str) -> "BangumiListResponse":
        """从同一份周表取出当天或周末的卡片，保留来源状态和顺序。"""
        if day == "all":
            return self
        days = ("sat", "sun") if day == "weekend" else (day,)
        items = [card for card in self.items if card.day_of_week in days]
        return self.model_copy(update={"items": items, "total": len(items)})


class BangumiSubgroup(BaseModel):
    id: str
    name: str
    rss_url: str
    count: int = 0


class BangumiDetailResponse(BaseModel):
    bangumi_id: str
    source: str = "mikan"
    title: str
    cover_url: str | None = None
    day_of_week: str = "all"
    day_label: str = ""
    rss_url: str
    subgroups: list[BangumiSubgroup] = Field(default_factory=list)
    torrents: list[MediaItem] = Field(default_factory=list)
    is_fallback: bool = False
    message: str | None = None


class AppUpdateCheckResponse(BaseModel):
    """GitHub Releases 应用更新检查回执。"""

    ok: bool = True
    status: Literal["up_to_date", "available", "error"] = "up_to_date"
    current_version: str
    latest_version: str | None = None
    update_available: bool = False
    repo: str
    release_name: str | None = None
    release_notes: str = ""
    published_at: str | None = None
    release_url: str = ""
    asset_name: str | None = None
    asset_size: int | None = None
    download_url: str | None = None
    sha256: str | None = None
    downloaded_path: str | None = None
    checked_at: str = ""
    message: str = ""


class AppUpdateDownloadState(BaseModel):
    """应用更新安装包下载与校验状态。"""

    state: Literal["idle", "downloading", "verifying", "ready", "error"] = "idle"
    version: str | None = None
    asset_name: str | None = None
    downloaded_bytes: int = 0
    total_bytes: int = 0
    progress: float = 0.0
    speed_bps: int = 0
    file_path: str | None = None
    sha256_verified: bool = False
    message: str = ""


class AppUpdateInstallResponse(BaseModel):
    """触发安装程序启动的回执。"""

    ok: bool = True
    msi_path: str | None = None
    message: str = ""


class MediaProbeRequest(BaseModel):
    """本地媒体文件探测请求。"""

    path: str = Field(min_length=1)


class MediaProbeResponse(BaseModel):
    """本地媒体文件编码探测与 AE/PR 兼容性体检结果。"""

    path: str
    filename: str
    container: str = ""
    size_bytes: int = 0
    duration_seconds: float | None = None
    duration_text: str = ""
    has_video: bool = False
    has_audio: bool = False
    video_codec: str = ""
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    fps_text: str = ""
    is_vfr: bool = False
    pixel_format: str = ""
    audio_codec: str = ""
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    ae_compatible: bool = True
    ae_issues: list[str] = Field(default_factory=list)
    recommended_preset: str = "ae_mp4"


class ConvertPreset(BaseModel):
    """内置格式转换预设描述。"""

    id: str
    name: str
    subtitle: str
    container: str
    video_codec: str
    audio_codec: str
    audio_only: bool = False
    recommended: bool = False
    suffix: str = ""


class ConvertPresetsResponse(BaseModel):
    """可用转换预设及本机 FFmpeg / 硬件加速能力。"""

    ffmpeg_available: bool
    ffprobe_available: bool
    hw_encoders: list[str] = Field(default_factory=list)
    presets: list[ConvertPreset] = Field(default_factory=list)


class CreateConvertTaskItem(BaseModel):
    """单条待创建格式转换任务的源文件。"""

    source_path: str = Field(min_length=1)
    title: str = ""


class CreateConvertTasksRequest(BaseModel):
    """批量提交格式转换任务的参数。"""

    items: list[CreateConvertTaskItem] = Field(min_length=1, max_length=50)
    preset: str = "ae_mp4"
    hw_accel: Literal["auto", "cpu", "h264_nvenc", "h264_qsv", "h264_amf"] = "auto"
    fps: Literal[24, 30, 60] | None = None
    quality: Literal["high", "balanced", "compact"] = "high"
    resolution: Literal["original", "1080p", "720p"] = "original"
    audio_format: Literal["wav", "flac", "mp3", "m4a", "opus"] | None = None
    output_dir: str | None = None
    same_dir: bool = True


class CreateConvertTasksResponse(BaseModel):
    """批量入队格式转换任务的回执。"""

    tasks: list[DownloadTask] = Field(default_factory=list)
    count: int = 0
