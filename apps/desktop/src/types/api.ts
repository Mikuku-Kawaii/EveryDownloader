/**
 * EveryDownloader 前端统一接口类型定义
 * 严格与 docs/api-contract.md 保持 1:1 契约一致
 */

export type NavStageKey = 'home' | 'anime' | 'movie' | 'audio' | 'games' | 'sniffer' | 'converter' | 'archives' | 'transfers' | 'settings';
export type MediaCategory = 'anime' | 'movie' | 'audio' | 'streaming' | 'cloud' | 'convert';
export type AudioSubtype = 'album' | 'ost' | 'single' | 'asmr';
export type EngineType = 'aria2' | 'qbit' | 'http_tree' | 'ytdlp' | 'bbdown' | 'slskd' | 'ffmpeg';
export type TaskStatus =
  | 'queued'
  | 'resolving'
  | 'downloading'
  | 'paused'
  | 'postprocessing'
  | 'completed'
  | 'failed'
  | 'cancelled';
export type AsmrNodeKind = 'wav' | 'flac' | 'mp3' | 'lrc' | 'img' | 'other';
export type ThemePreference = 'system' | 'light' | 'dark';
export type AccentName = 'sakura' | 'mono' | 'cobalt' | 'emerald' | 'amber' | 'violet' | 'slate';

export interface MediaItemMetadata {
  work_tags?: Pick<AsmrTag, 'name' | 'label'>[];
  subtitle_known?: boolean;
  rating?: number | null;
  rating_count?: number | null;
  sales?: number | null;
  release_date?: string | null;
  release_year?: number | null;
  language?: string | null;
  episode?: number | null;
  source_url?: string;
  access_mode?: 'download' | 'account_download' | 'preview' | 'platform' | 'discover_only';
  subgroup?: string | null;
  rj_code?: string | null;
  circle?: string | null;
  cv_list?: string[];
  duration_text?: string | null;
  has_lrc?: boolean;
  artist?: string | null;
  disc_info?: string | null;
  formats?: string[];
  [key: string]: unknown;
}

export interface MediaItem {
  id: string;
  provider: string;
  category: MediaCategory;
  subtype: AudioSubtype | null;
  title: string;
  subtitle: string | null;
  cover_url: string | null;
  cover_theme: 'stone' | 'slate' | 'sage' | 'sand' | 'plum' | string;
  cover_word: string | null;
  size_bytes: number | null;
  size_text: string;
  seeders: number | null;
  quality_tags: string[];
  day_of_week: string | null;
  published_at: string | null;
  preferred_engine: EngineType;
  metadata: MediaItemMetadata;
  download_payload: Record<string, unknown>;
}

export interface ProviderHealth {
  ok: boolean;
  count: number;
  message: string | null;
  status: 'healthy' | 'degraded' | 'proxy_required' | 'auth_required' | 'blocked' | 'offline' | 'circuit_open';
  error_code: string | null;
  latency_ms: number | null;
  cached: boolean;
  is_fallback: boolean;
  cooldown_until: string | null;
}

export interface ProviderDiagnosticItem extends ProviderHealth {
  id: string;
  name: string;
  category: string;
  access_mode: string;
  channel: string;
  fallback_alternatives: string[];
}

export interface ProvidersHealthResponse {
  ok: boolean;
  summary: Record<'online' | 'degraded' | 'proxy_required' | 'auth_required' | 'blocked' | 'offline' | 'total', number>;
  providers: ProviderDiagnosticItem[];
}

export interface ProviderProbeResponse {
  ok: boolean;
  provider: ProviderDiagnosticItem;
}

export interface UnifiedSearchResponse {
  query: string;
  elapsed_ms: number;
  total_count: number;
  groups: {
    anime: MediaItem[];
    movie: MediaItem[];
    audio: MediaItem[];
    public_library: Array<MediaItem | CloudResourceHit>;
  };
  provider_status: Record<string, ProviderHealth>;
}

export interface StreamingDiscoverResponse {
  source: 'bilibili' | 'niconico' | 'peertube';
  items: MediaItem[];
  total: number;
  provider_status: Record<string, ProviderHealth>;
}

export interface SearchResponse {
  items: MediaItem[];
  total: number;
  page: number;
  is_fallback: boolean;
  provider_status: Record<string, ProviderHealth>;
}

export interface MovieMeta {
  title: string;
  original_title: string | null;
  year: number | null;
  imdb_id: string | null;
  tmdb_rating: number | null;
  poster_code: string;
  poster_url: string | null;
  overview: string;
  is_fallback: boolean;
}

export interface SubtitleItem {
  id: string;
  provider: string;
  title: string;
  language: string;
  format: string;
  match_score: number;
  download_url: string | null;
  direct_download: boolean;
  external_url: string | null;
  requires_manual_verify: boolean;
}

export interface SubtitleSearchResponse {
  items: SubtitleItem[];
  total: number;
  primary_source: string | null;
  is_fallback: boolean;
  provider_status: Record<string, ProviderHealth>;
}

export interface AsmrFileItem {
  path: string;
  url: string;
  size_bytes: number;
  kind: AsmrNodeKind;
}

export interface AsmrTrackGroup {
  id: string;
  kind: AsmrNodeKind;
  label: string;
  file_count: number;
  size_bytes: number;
  size_text: string;
  default_selected: boolean;
  files: AsmrFileItem[];
}

export interface AsmrTag {
  id: string;
  name: string;
  label: string;
  aliases: string[];
  count: number;
}

export interface AsmrWorkDetail {
  work_id: string;
  title: string;
  circle: string;
  cv_list: string[];
  duration_text: string;
  has_lrc: boolean;
  cover_url: string | null;
  archive_target: string;
  is_fallback: boolean;
  message: string | null;
  groups: AsmrTrackGroup[];
}

export interface StreamEpisode {
  id: string;
  index_label: string;
  title: string;
  duration_text: string;
  default_selected: boolean;
}

export interface StreamQualityOption {
  id: string;
  label: string;
  tag: string;
  desc: string;
  est_size_text: string;
  est_size_bytes: number;
  audio_only: boolean;
}

export interface StreamParseRequest {
  url: string;
  prefer_codec?: 'auto' | 'av1' | 'hevc' | 'h264' | 'vp9';
  prefer_audio?: 'auto' | 'flac' | 'opus' | 'aac' | 'dolby';
  proxy_policy?: 'auto' | 'proxy' | 'direct';
  refresh?: boolean;
}

export interface StreamParseResult {
  url: string;
  provider: string;
  engine: EngineType;
  engine_label: string;
  platform_tag: string;
  duration_text: string;
  title: string;
  author: string;
  publish_date: string;
  archive_dir: string;
  cover_url: string | null;
  cover_theme: string;
  codec_badge: string;
  audio_badge: string;
  cookie_hint: string;
  is_asmr_hint: boolean;
  episodes: StreamEpisode[];
  quality_options: StreamQualityOption[];
}

export interface SniffResponse {
  matched: boolean;
  kind: 'stream' | 'asmr' | 'magnet' | 'torrent' | 'cloud' | 'search';
  provider: string | null;
  engine: EngineType | null;
  engine_badge: string;
  title: string;
  action: 'bili' | 'ytb' | 'asmr' | 'download' | 'cloud' | 'search';
  normalized_url: string;
  code: string | null;
}

export interface DownloadTask {
  id: string;
  title: string;
  category: MediaCategory;
  subtype: AudioSubtype | null;
  provider: string;
  engine: EngineType;
  engine_badge: string;
  status: TaskStatus;
  progress: number;
  speed_bps: number;
  speed_text: string;
  total_bytes: number | null;
  downloaded_bytes: number;
  files_done: number;
  files_total: number | null;
  eta_seconds: number | null;
  detail_text: string;
  save_path: string | null;
  error_message: string | null;
  error_code: string | null;
  recovery_action: 'retry' | 'open_settings:engines' | 'open_settings:proxy' | 'relogin:bilibili'
    | 'relogin:cloud' | 'relogin:music' | 'manual_verify' | null;
  sub_files: {
    name: string;
    total_bytes: number | null;
    downloaded_bytes: number;
    progress: number;
    status: TaskStatus;
  }[];
  created_at: string;
  updated_at: string;
}

export interface TaskSummary {
  active_count: number;
  total_speed_bps: number;
  total_speed_text: string;
  free_disk_bytes: number;
  free_disk_text: string;
}

export interface TasksResponse {
  tasks: DownloadTask[];
  summary: TaskSummary;
}

export interface CreateTaskRequest {
  title: string;
  category: MediaCategory;
  subtype?: AudioSubtype | null;
  provider: string;
  engine: EngineType;
  engine_badge: string;
  payload?: Record<string, unknown>;
  options?: {
    subtitle_url?: string | null;
    selected_files?: string[];
    selected_groups?: string[];
    [key: string]: unknown;
  };
}

export interface RssSubscription {
  id: string;
  title: string;
  subgroup: string;
  feed_url: string;
  include_regex: string;
  exclude_regex: string;
  latest_episode: string | null;
  schedule_hint: string;
  status_text: string;
  enabled: boolean;
  last_synced_at: string | null;
}

export interface RssListResponse {
  items: RssSubscription[];
  interval_minutes: number;
}

export interface AppSettings {
  theme: ThemePreference;
  accent: AccentName;
  proxy_enabled: boolean;
  proxy_url: string;
  proxy_follow_system: boolean;
  download_dir: string;
  max_concurrent_tasks: number;
  clipboard_sniff_enabled: boolean;
  bt_engine: 'aria2' | 'qbit';
  aria2_rpc_url: string;
  aria2_rpc_secret: string;
  qbit_url: string;
  qbit_username: string;
  qbit_password: string;
  qbit_path: string;
  slskd_url: string;
  slskd_api_key: string;
  tmdb_api_key: string;
  bilibili_cookie: string;
  subhd_cookie: string;
  rss_interval_minutes: number;
  cloud_search_endpoint: string;
  cloud_github_mirror: string;
  cloud_auto_sniff: boolean;
  auto_check_updates?: boolean;
  has_aria2_rpc_secret: boolean;
  has_qbit_password: boolean;
  has_slskd_api_key: boolean;
  has_tmdb_api_key: boolean;
  has_bilibili_cookie: boolean;
  has_subhd_cookie: boolean;
  has_proxy_credentials?: boolean;
}

type SecretKey = 'aria2_rpc_secret' | 'qbit_password' | 'slskd_api_key' | 'tmdb_api_key' | 'bilibili_cookie' | 'subhd_cookie';
export type SettingsPatch = Partial<Omit<AppSettings, SecretKey | `has_${SecretKey}`> & Record<SecretKey, string | null>>;

export interface EngineStatus {
  name: string;
  display_name: string;
  role: string;
  installed: boolean;
  version: string | null;
  path: string | null;
  latest_version: string | null;
  update_available: boolean;
  hot_updatable: boolean;
  status_text: string;
}

export interface EngineListResponse {
  engines: EngineStatus[];
  message?: string;
}

export interface EngineInstallAllResponse {
  ok: boolean;
  installed: string[];
  failed: Record<string, string>;
  engines: EngineStatus[];
  message: string;
}

export interface EngineConfigureResponse {
  ok: boolean;
  connected: boolean;
  engine: EngineStatus;
  settings: AppSettings;
  message: string;
}

export interface AutoConfigAction {
  key: string;
  label: string;
  status: 'applied' | 'ok' | 'skipped' | 'warn';
  detail: string;
}

export interface AutoConfigureResponse {
  ok: boolean;
  actions: AutoConfigAction[];
  settings: AppSettings;
  engines: EngineStatus[];
  message: string;
}

export type SystemOpenTargetType =
  | 'download_dir'
  | 'bin_dir'
  | 'data_dir'
  | 'config_file'
  | 'engine_dir'
  | 'engine_file'
  | 'app'
  | 'url'
  | 'path';

export interface AppUpdateCheckResponse {
  ok: boolean;
  status: 'up_to_date' | 'available' | 'error';
  current_version: string;
  latest_version: string | null;
  update_available: boolean;
  repo: string;
  release_name: string | null;
  release_notes: string;
  published_at: string | null;
  release_url: string;
  asset_name: string | null;
  asset_size: number | null;
  download_url: string | null;
  sha256: string | null;
  downloaded_path: string | null;
  checked_at: string;
  message: string;
}

export interface AppUpdateDownloadState {
  state: 'idle' | 'downloading' | 'verifying' | 'ready' | 'error';
  version: string | null;
  asset_name: string | null;
  downloaded_bytes: number;
  total_bytes: number;
  progress: number;
  speed_bps: number;
  file_path: string | null;
  sha256_verified: boolean;
  message: string;
}

export interface AppUpdateInstallResponse {
  ok: boolean;
  msi_path: string | null;
  message: string;
}

export interface SystemOpenResponse {
  ok: boolean;
  opened_path: string | null;
  message: string;
}

export interface SystemPickResponse {
  ok: boolean;
  cancelled: boolean;
  path: string | null;
  paths?: string[];
  message: string;
}

export interface MusicPlatformStatus {
  status: 'signed_out' | 'connected' | 'expired';
  nickname: string;
  persistent: boolean;
  auth_mode?: string;
  detail?: string;
}

export interface MusicAccountsSnapshot {
  netease: MusicPlatformStatus;
  qqmusic: MusicPlatformStatus;
  youtube_music: MusicPlatformStatus;
}

export interface MediaProbeResult {
  path: string;
  filename: string;
  container: string;
  size_bytes: number;
  duration_seconds: number | null;
  duration_text: string;
  has_video: boolean;
  has_audio: boolean;
  video_codec: string;
  width: number | null;
  height: number | null;
  fps: number | null;
  fps_text: string;
  is_vfr: boolean;
  pixel_format: string;
  audio_codec: string;
  audio_sample_rate: number | null;
  audio_channels: number | null;
  ae_compatible: boolean;
  ae_issues: string[];
  recommended_preset: string;
}

export interface ConvertPreset {
  id: string;
  name: string;
  subtitle: string;
  container: string;
  video_codec: string;
  audio_codec: string;
  audio_only: boolean;
  recommended: boolean;
  suffix: string;
}

export interface ConvertPresetsResponse {
  ffmpeg_available: boolean;
  ffprobe_available: boolean;
  hw_encoders: string[];
  presets: ConvertPreset[];
}

export interface CreateConvertTasksRequest {
  items: Array<{ source_path: string; title?: string }>;
  preset: string;
  hw_accel?: 'auto' | 'cpu' | 'h264_nvenc' | 'h264_qsv' | 'h264_amf';
  fps?: 24 | 30 | 60 | null;
  quality?: 'high' | 'balanced' | 'compact';
  resolution?: 'original' | '1080p' | '720p';
  audio_format?: 'wav' | 'flac' | 'mp3' | 'm4a' | 'opus' | null;
  output_dir?: string | null;
  same_dir?: boolean;
}

export interface CreateConvertTasksResponse {
  tasks: DownloadTask[];
  count: number;
}

export interface EngineImportResponse {
  ok: boolean;
  engine: EngineStatus;
  message: string;
}

export interface CacheStatsResponse {
  image_count: number;
  image_bytes: number;
  api_entries: number;
  total_bytes: number;
  total_text: string;
  cache_dir: string;
}

export interface CacheClearResponse {
  ok: boolean;
  cleared_files: number;
  freed_bytes: number;
  message: string;
}

export interface BangumiCard {
  bangumi_id: string;
  title: string;
  cover_url: string | null;
  day_of_week: string;
  day_label: string;
  update_text: string;
  updated_today: boolean;
  rss_url: string;
  cover_theme: string;
}

export interface BangumiListResponse {
  source?: 'mikan' | 'bangumi' | string;
  season?: string | null;
  seasons?: string[];
  items: BangumiCard[];
  total: number;
  is_fallback: boolean;
  refresh_pending?: boolean;
  message: string | null;
}

export interface BangumiSubgroup {
  id: string;
  name: string;
  rss_url: string;
  count: number;
}

export interface BangumiDetailResponse {
  bangumi_id: string;
  source?: 'mikan' | 'bangumi' | string;
  title: string;
  cover_url: string | null;
  day_of_week: string;
  day_label: string;
  rss_url: string;
  subgroups: BangumiSubgroup[];
  torrents: MediaItem[];
  is_fallback: boolean;
  message: string | null;
}

export interface HealthResponse {
  status: string;
  version: string;
  uptime_sec: number;
  free_disk_bytes: number;
  free_disk_text: string;
}

export type WsMessage =
  | { type: 'snapshot'; tasks: DownloadTask[]; summary: TaskSummary }
  | { type: 'task_update'; task: DownloadTask; summary: TaskSummary }
  | { type: 'task_deleted'; task_id: string; summary: TaskSummary }
  | { type: 'toast'; level: 'info' | 'success' | 'warn' | 'error'; message: string }
  | { type: 'ping'; ts?: number };

/* =========================================================================
   网盘解析、公开资源搜索与多账号管理契约
   ========================================================================= */

export interface CloudPlatformInfo {
  key: string;
  label: string;
  short_name: string;
  supports_share_parse: boolean;
  requires_account: boolean;
  supports_accounts?: boolean;
  auth_hint: string;
  account_count: number;
}

export interface ExtractedCloudLink {
  platform: string;
  platform_label: string;
  url: string;
  passcode: string | null;
  share_id: string | null;
  supports_parse: boolean;
}

export interface CloudBreadcrumb {
  id: string;
  name: string;
}

export interface CloudFileEntry {
  id: string;
  name: string;
  is_dir: boolean;
  size_bytes: number | null;
  size_text: string;
  updated_at: string | null;
  file_type: 'folder' | 'video' | 'audio' | 'image' | 'archive' | 'document' | 'other' | string;
  download_url: string | null;
  headers: Record<string, string>;
  extra: Record<string, unknown>;
}

export interface CloudParseResponse {
  ok: boolean;
  platform: string;
  platform_label: string;
  share_url: string;
  passcode: string;
  share_title: string;
  folder_id: string;
  breadcrumbs: CloudBreadcrumb[];
  items: CloudFileEntry[];
  requires_account: boolean;
  message: string | null;
}

export interface CloudResolveDownloadResponse {
  ok: boolean;
  download_url: string | null;
  filename: string;
  headers: Record<string, string>;
  size_bytes: number | null;
  message: string | null;
}

export interface CloudResourceHit {
  id: string;
  title: string;
  platform: string;
  platform_label: string;
  url: string;
  passcode: string;
  category: string;
  cover_url: string | null;
  updated_at: string | null;
  validity: 'valid' | 'unknown' | 'invalid';
}

export interface CloudResourceCategory {
  id: string;
  name: string;
  items: CloudResourceHit[];
}

export interface CloudCatalogResponse {
  categories: CloudResourceCategory[];
  popular: CloudResourceHit[];
  is_fallback: boolean;
  message: string | null;
}

export interface CloudResourceSearchResponse {
  items: CloudResourceHit[];
  total: number;
  is_fallback: boolean;
  message: string | null;
}

export interface CloudAccountView {
  id: string;
  platform: string;
  platform_label?: string;
  name: string;
  credential_preview: string;
  is_default: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface CloudAccountTestResponse {
  ok: boolean;
  connected: boolean;
  account_info: string | null;
  message: string;
}

export interface CloudFavorite {
  id: string;
  title: string;
  platform: string;
  platform_label?: string;
  url: string;
  passcode: string;
  created_at?: string;
}

export interface CloudHistoryEntry {
  id: string;
  title: string;
  platform: string;
  platform_label?: string;
  url: string;
  passcode: string;
  parsed_at?: string;
}
