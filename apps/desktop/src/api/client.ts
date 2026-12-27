import { clearAllViewCache, deleteViewCache, loadView } from '@/utils/viewCache';
import type { Game, GameAccess, GameMirror, GamePage, GameRecord, GameSave } from '@/types/games';
import type {
  AppSettings,
  AppUpdateCheckResponse,
  AppUpdateDownloadState,
  AppUpdateInstallResponse,
  AsmrTag,
  AsmrWorkDetail,
  AutoConfigureResponse,
  BangumiDetailResponse,
  BangumiListResponse,
  CacheClearResponse,
  CacheStatsResponse,
  CloudAccountTestResponse,
  CloudAccountView,
  CloudCatalogResponse,
  CloudFavorite,
  CloudFileEntry,
  CloudHistoryEntry,
  CloudParseResponse,
  CloudPlatformInfo,
  CloudResolveDownloadResponse,
  CloudResourceSearchResponse,
  ConvertPresetsResponse,
  CreateConvertTasksRequest,
  CreateConvertTasksResponse,
  CreateTaskRequest,
  DownloadTask,
  EngineConfigureResponse,
  EngineImportResponse,
  EngineInstallAllResponse,
  EngineListResponse,
  EngineStatus,
  ExtractedCloudLink,
  HealthResponse,
  MediaProbeResult,
  MovieMeta,
  MusicAccountsSnapshot,
  MusicPlatformStatus,
  ProviderProbeResponse,
  ProvidersHealthResponse,
  SettingsPatch,
  StreamingDiscoverResponse,
  StreamParseRequest,
  UnifiedSearchResponse,
  RssListResponse,
  RssSubscription,
  SearchResponse,
  SniffResponse,
  StreamParseResult,
  SubtitleSearchResponse,
  SystemOpenResponse,
  SystemOpenTargetType,
  SystemPickResponse,
  TasksResponse,
  WsMessage,
} from '@/types/api';

/** Tauri 注入的运行时 Sidecar 配置（可选） */
interface SidecarRuntime {
  port?: number;
  token?: string;
}

declare global {
  interface Window {
    __ED_SIDECAR__?: SidecarRuntime;
    __TAURI_INTERNALS__?: {
      transformCallback?: (handler: (event: { payload: unknown }) => void) => number;
      unregisterCallback?: (id: number) => void;
      invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
    };
  }
}

let cachedBaseUrl = '';
let cachedToken = '';

/**
 * 解析当前后端 API 基址：
 * - 在 Tauri 桌面环境中向 Rust 壳请求动态端口和会话 Token；
 * - 在 Vite 开发环境下默认走相对路径（由 Vite proxy 转发至 127.0.0.1:18765）。
 */
export async function initApiConnection(): Promise<void> {
  if (window.__ED_SIDECAR__?.port) {
    cachedBaseUrl = `http://127.0.0.1:${window.__ED_SIDECAR__.port}`;
    cachedToken = window.__ED_SIDECAR__.token ?? '';
    return;
  }

  if (window.__TAURI_INTERNALS__?.invoke) {
    const info = (await window.__TAURI_INTERNALS__.invoke('get_sidecar_info')) as SidecarRuntime;
    if (!info?.port) throw new Error('本地服务尚未分配端口');
    cachedBaseUrl = `http://127.0.0.1:${info.port}`;
    cachedToken = info.token ?? '';
    return;
  }
  if (window.location.protocol === 'tauri:' || window.location.hostname === 'tauri.localhost') {
    throw new Error('桌面服务连接尚未就绪');
  }

  cachedBaseUrl = import.meta.env.VITE_API_BASE_URL ?? '';
  cachedToken = import.meta.env.VITE_ED_TOKEN ?? '';
}

/**
 * 将外部封面 URL 包装为走后端安全代理与软件内置代理的本地图片地址，
 * 彻底解决 WebView2 不走应用内代理及 B站/外站图床防盗链 403 问题。
 */
export function buildCoverProxyUrl(rawUrl: string | null | undefined, retry = 0): string | null {
  if (!rawUrl) return null;
  let target = rawUrl.trim();
  if (!target) return null;
  if (!/^https?:\/\//i.test(target) && !target.startsWith('/api/proxy/image')) {
    return target;
  }
  // 若后端已预包裹为 /api/proxy/image?url=...，先解包取出真实外链，彻底杜绝双层代理嵌套 403
  try {
    const parsed = new URL(target, window.location.origin);
    if (parsed.pathname === '/api/proxy/image') {
      const inner = parsed.searchParams.get('url');
      if (inner && /^https?:\/\//i.test(inner)) {
        target = inner;
      }
    }
  } catch {
    // 忽略非标准地址解析
  }
  const qs = new URLSearchParams({ url: target });
  if (retry) qs.set('retry', String(retry));
  if (cachedToken) {
    qs.set('token', cachedToken);
  }
  return `${cachedBaseUrl}/api/proxy/image?${qs.toString()}`;
}

function buildHeaders(extra?: HeadersInit): HeadersInit {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  if (cachedToken) {
    headers['X-ED-Token'] = cachedToken;
  }
  if (extra) {
    Object.assign(headers, extra);
  }
  return headers;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string | null = null) {
    super(message);
    this.name = 'ApiError';
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${cachedBaseUrl}${path}`;
  const resp = await fetch(url, {
    ...init,
    headers: buildHeaders(init?.headers),
  });
  if (!resp.ok) {
    let detail = `请求失败 (${resp.status})`;
    let code: string | null = null;
    try {
      const errJson = (await resp.json()) as { detail?: string; code?: string };
      if (typeof errJson.detail === 'string' && errJson.detail) detail = errJson.detail;
      if (typeof errJson.code === 'string') code = errJson.code;
    } catch {
      // 忽略非 JSON 错误体
    }
    throw new ApiError(detail, resp.status, code);
  }
  return (await resp.json()) as T;
}

const sourceSettings = [
  'proxy_enabled', 'proxy_url', 'proxy_follow_system', 'slskd_url', 'slskd_api_key', 'tmdb_api_key',
  'bilibili_cookie', 'subhd_cookie', 'cloud_search_endpoint',
  'has_bilibili_cookie', 'has_subhd_cookie', 'has_slskd_api_key', 'has_tmdb_api_key',
] as const;
let lastSettings: AppSettings | undefined;

function rememberSettings(settings: AppSettings): AppSettings {
  const previous = lastSettings;
  if (previous && sourceSettings.some((key) => previous[key] !== settings[key])) clearAllViewCache();
  lastSettings = settings;
  return settings;
}

function rememberConfiguredSettings<T extends { settings: AppSettings }>(result: T): T {
  rememberSettings(result.settings);
  return result;
}

function accountsChanged<T>(result: T): T {
  deleteViewCache('cloud:accounts');
  deleteViewCache('cloud:platforms');
  return result;
}

/** 原生登录窗口只向主界面返回操作回执或脱敏账号。 */
async function cloudLoginCommand<T>(command: string, args: Record<string, unknown>): Promise<T> {
  const invoke = window.__TAURI_INTERNALS__?.invoke;
  if (!invoke) throw new Error('请在桌面端打开网盘登录窗口。');
  try {
    return await invoke(command, args) as T;
  } catch (error) {
    throw error instanceof Error ? error : new Error(String(error));
  }
}

async function musicLoginCommand<T>(command: string, args: Record<string, unknown>): Promise<T> {
  const invoke = window.__TAURI_INTERNALS__?.invoke;
  if (!invoke) throw new Error('请在桌面端打开音乐登录窗口。');
  try {
    return await invoke(command, args) as T;
  } catch (error) {
    throw error instanceof Error ? error : new Error(String(error));
  }
}

export interface MusicAccount {
  status: 'signed_out' | 'connected' | 'expired';
  nickname: string;
  persistent: boolean;
}
export interface MusicLoginCode { id: string; qr_image: string; expires_in: number }
const neteaseAccount = '/api/music/accounts/netease';
const qqmusicAccount = '/api/music/accounts/qqmusic';
const youtubeMusicAccount = '/api/music/accounts/youtube_music';

function query(params: Record<string, string | number | boolean | string[] | undefined | null>) {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (Array.isArray(value)) value.forEach((item) => qs.append(key, item));
    else if (value !== undefined && value !== null && value !== '') qs.set(key, String(value));
  }
  return qs.size ? '?' + qs.toString() : '';
}

export const api = {
  games: (params: Record<string, string | boolean>, signal?: AbortSignal) =>
    request<GamePage>('/api/games' + query(params), { signal }),
  gameDetail: (game: Game, adult: boolean, signal?: AbortSignal) =>
    request<{ game: Game; notices: string[] }>('/api/games/detail', {
      method: 'POST', body: JSON.stringify({ game, adult }), signal,
    }),
  gameMirrors: (resource_id: string, adult: boolean) =>
    request<{ mirrors: GameMirror[] }>('/api/games/resolve', {
      method: 'POST', body: JSON.stringify({ resource_id, adult }), cache: 'no-store',
    }),
  gameAccess: () => request<GameAccess>('/api/games/access', { cache: 'no-store' }),
  saveGameAccess: (body: Partial<Record<keyof GameAccess, string>>) =>
    request<GameAccess>('/api/games/access', { method: 'PATCH', body: JSON.stringify(body) }),
  gameLibrary: () => request<{ items: GameRecord[] }>('/api/games/library'),
  saveGame: (body: GameSave) => request<GameRecord>('/api/games/library', { method: 'POST', body: JSON.stringify(body) }),
  gameAction: (key: string, action: 'pick' | 'launch') =>
    request<GameRecord>('/api/games/library/' + encodeURIComponent(key) + '/' + action, { method: 'POST' }),
  gamePassword: (key: string) => request<{ password: string }>(
    '/api/games/library/' + encodeURIComponent(key) + '/password', { method: 'POST', cache: 'no-store' }),
  forgetGame: (key: string) =>
    request<{ ok: boolean }>('/api/games/library/' + encodeURIComponent(key), { method: 'DELETE' }),
  shutdown: () => request<{ ok: boolean }>('/api/system/shutdown', { method: 'POST' }),
  providersHealth: () => request<ProvidersHealthResponse>('/api/providers/health'),
  probeProvider: (providerId: string) =>
    request<ProviderProbeResponse>(`/api/providers/${encodeURIComponent(providerId)}/probe`, { method: 'POST' }),
  unifiedSearch: (params: { q: string; limit_per_category?: number; refresh?: boolean }) =>
    request<UnifiedSearchResponse>('/api/search/unified' + query(params)),
  discoverStreaming: (params: { source?: StreamingDiscoverResponse['source']; q?: string; page?: number; refresh?: boolean } = {}) =>
    request<StreamingDiscoverResponse>('/api/streaming/discover' + query(params)),
  musicAccounts: () => request<MusicAccountsSnapshot>('/api/music/accounts'),
  musicAccount: () => request<MusicAccount>(neteaseAccount),
  verifyMusicAccount: () => request<MusicAccount>(neteaseAccount + '/verify', { method: 'POST' }),
  disconnectMusic: () => request<MusicAccount>(neteaseAccount, { method: 'DELETE' }),
  loginNeteaseCookie: (credential: string) =>
    request<MusicAccount>(neteaseAccount + '/cookie', {
      method: 'POST',
      body: JSON.stringify({ credential }),
    }),
  startMusicLogin: () => request<MusicLoginCode>(neteaseAccount + '/login', { method: 'POST' }),
  pollMusicLogin: (id: string) => request<{ status: 'waiting' | 'scanned' | 'connected' | 'expired' }>(
    neteaseAccount + '/login/' + encodeURIComponent(id)),
  cancelMusicLogin: (id: string) => request<{ ok: boolean }>(neteaseAccount + '/login/' + encodeURIComponent(id), { method: 'DELETE' }),
  qqmusicAccount: () => request<MusicPlatformStatus>(qqmusicAccount),
  loginQqmusicCookie: (credential: string) =>
    request<MusicPlatformStatus>(qqmusicAccount + '/cookie', {
      method: 'POST',
      body: JSON.stringify({ credential }),
    }),
  verifyQqmusicAccount: () => request<MusicPlatformStatus>(qqmusicAccount + '/verify', { method: 'POST' }),
  disconnectQqmusic: () => request<MusicPlatformStatus>(qqmusicAccount, { method: 'DELETE' }),
  youtubeMusicAccount: () => request<MusicPlatformStatus>(youtubeMusicAccount),
  saveYoutubeMusicConfig: (body: {
    mode: 'browser' | 'cookies_txt';
    browser?: string;
    cookies_txt?: string;
    verify?: boolean;
  }) =>
    request<MusicPlatformStatus>(youtubeMusicAccount + '/config', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  verifyYoutubeMusic: () => request<MusicPlatformStatus>(youtubeMusicAccount + '/verify', { method: 'POST' }),
  disconnectYoutubeMusic: () => request<MusicPlatformStatus>(youtubeMusicAccount, { method: 'DELETE' }),
  openMusicLogin: (platform: 'netease' | 'qqmusic', loginId: string) =>
    musicLoginCommand<void>('open_music_login', { platform, loginId }),
  finishMusicLogin: (platform: 'netease' | 'qqmusic', loginId: string) =>
    musicLoginCommand<string>('finish_music_login', { platform, loginId }),
  cancelMusicLoginCmd: (platform: 'netease' | 'qqmusic', loginId: string) =>
    musicLoginCommand<void>('cancel_music_login', { platform, loginId }),
  convertPresets: () => request<ConvertPresetsResponse>('/api/convert/presets'),
  probeMedia: (path: string) =>
    request<MediaProbeResult>('/api/convert/probe', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),
  createConvertTasks: (body: CreateConvertTasksRequest) =>
    request<CreateConvertTasksResponse>('/api/convert/tasks', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  health: (signal?: AbortSignal) => request<HealthResponse>('/api/health', { signal }),

  sniff: (text: string) =>
    request<SniffResponse>('/api/sniff', {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),

  search: (params: Parameters<typeof query>[0]) => request<SearchResponse>('/api/search' + query(params)),

  movieMeta: (q: string, refresh = false) => {
    const qs = new URLSearchParams({ q });
    if (refresh) qs.set('refresh', 'true');
    return request<MovieMeta>(`/api/movies/meta?${qs.toString()}`);
  },

  subtitles: (params: { q: string; imdb_id?: string | null; source?: string; lang?: string }) => {
    const qs = new URLSearchParams();
    qs.set('q', params.q);
    if (params.imdb_id) qs.set('imdb_id', params.imdb_id);
    if (params.source) qs.set('source', params.source);
    if (params.lang) qs.set('lang', params.lang);
    return request<SubtitleSearchResponse>(`/api/subtitles/search?${qs.toString()}`);
  },

  asmrTags: (refresh = false) => request<AsmrTag[]>('/api/asmr/tags' + query({ refresh: refresh || undefined })),
  asmrTracks: (workId: string) =>
    request<AsmrWorkDetail>(`/api/asmr/${encodeURIComponent(workId)}/tracks`),

  parseStreaming: (payload: StreamParseRequest) =>
    request<StreamParseResult>('/api/streaming/parse', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listTasks: (signal?: AbortSignal) => request<TasksResponse>('/api/tasks', { signal }),

  createTask: (body: CreateTaskRequest) =>
    request<DownloadTask>('/api/tasks', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  pauseTask: (id: string) =>
    request<DownloadTask>(`/api/tasks/${encodeURIComponent(id)}/pause`, { method: 'POST' }),

  resumeTask: (id: string) =>
    request<DownloadTask>(`/api/tasks/${encodeURIComponent(id)}/resume`, { method: 'POST' }),

  retryTask: (id: string) =>
    request<DownloadTask>(`/api/tasks/${encodeURIComponent(id)}/retry`, { method: 'POST' }),

  deleteTask: (id: string, deleteFiles = false) =>
    request<{ ok: boolean; id: string }>(
      `/api/tasks/${encodeURIComponent(id)}${deleteFiles ? '?delete_files=true' : ''}`,
      { method: 'DELETE' },
    ),

  pauseAllTasks: () => request<{ affected: number }>('/api/tasks/pause-all', { method: 'POST' }),

  resumeAllTasks: () => request<{ affected: number }>('/api/tasks/resume-all', { method: 'POST' }),

  clearCompletedTasks: () => request<{ removed: number }>('/api/tasks/clear-completed', { method: 'POST' }),

  clearInactiveTasks: (deleteFiles = false) =>
    request<{ removed: number; deleted_files: number; skipped_active: number }>(
      '/api/tasks/clear-inactive',
      {
        method: 'POST',
        body: JSON.stringify({ delete_files: deleteFiles }),
      },
    ),

  listRss: () => request<RssListResponse>('/api/rss/subscriptions'),

  createRss: (payload: {
    title: string;
    subgroup: string;
    feed_url: string;
    include_regex?: string;
    exclude_regex?: string;
    schedule_hint?: string;
  }) =>
    request<RssSubscription>('/api/rss/subscriptions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateRss: (id: string, payload: Partial<RssSubscription>) =>
    request<RssSubscription>(`/api/rss/subscriptions/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteRss: (id: string) =>
    request<{ ok: boolean }>(`/api/rss/subscriptions/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),

  syncRss: () =>
    request<{ synced_count: number; new_tasks: number; message: string }>('/api/rss/sync', {
      method: 'POST',
    }),

  getSettings: (signal?: AbortSignal) => request<AppSettings>('/api/settings', { signal }).then(rememberSettings),

  systemProxy: (signal: AbortSignal) => request<{ address: string }>('/api/settings/system-proxy', { signal }),

  patchSettings: (patch: SettingsPatch) =>
    request<AppSettings>('/api/settings', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }).then(rememberSettings),

  saveSettings: (settings: Partial<AppSettings>) =>
    request<AppSettings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    }).then(rememberSettings),

  listBangumi: (params: { day?: string; q?: string; season?: string; refresh?: boolean; wait_for_refresh?: boolean }) => {
    const qs = new URLSearchParams();
    if (params.day) qs.set('day', params.day);
    if (params.season) qs.set('season', params.season);
    if (params.q) qs.set('q', params.q);
    if (params.refresh) qs.set('refresh', 'true');
    if (params.wait_for_refresh) qs.set('wait_for_refresh', 'true');
    return request<BangumiListResponse>(`/api/anime/bangumi?${qs.toString()}`);
  },

  bangumiDetail: (bangumiId: string, refresh = false, source?: string) => {
    const qs = new URLSearchParams();
    if (refresh) qs.set('refresh', 'true');
    if (source) qs.set('source', source);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<BangumiDetailResponse>(`/api/anime/bangumi/${encodeURIComponent(bangumiId)}${suffix}`);
  },

  listEngines: () => loadView('engines', () => request<EngineListResponse>('/api/engines'), false, 0),

  checkEngineUpdates: () =>
    request<EngineListResponse>('/api/engines/check-updates', { method: 'POST' }),

  updateEngine: (name: string) =>
    request<{ ok: boolean; engine: EngineStatus; message: string }>(
      `/api/engines/${encodeURIComponent(name)}/update`,
      { method: 'POST' },
    ),

  installAllEngines: () =>
    request<EngineInstallAllResponse>('/api/engines/install-all', { method: 'POST' }),

  configureEngine: (
    name: string,
    body: {
      settings_patch: Partial<AppSettings>;
      set_as_default_bt?: boolean;
      test_connection?: boolean;
    },
  ) =>
    request<EngineConfigureResponse>(`/api/engines/${encodeURIComponent(name)}/configure`, {
      method: 'POST',
      body: JSON.stringify(body),
    }).then(rememberConfiguredSettings),

  autoConfigure: (body?: {
    detect_proxy?: boolean;
    start_local_services?: boolean;
    install_missing_engines?: boolean;
  }) =>
    request<AutoConfigureResponse>('/api/settings/auto-configure', {
      method: 'POST',
      body: JSON.stringify({
        detect_proxy: body?.detect_proxy ?? true,
        start_local_services: body?.start_local_services ?? true,
        install_missing_engines: body?.install_missing_engines ?? false,
      }),
    }).then(rememberConfiguredSettings),

  systemOpen: (target_type: SystemOpenTargetType, target = '') =>
    request<SystemOpenResponse>('/api/system/open', {
      method: 'POST',
      body: JSON.stringify({ target_type, target }),
    }),

  systemPick: (body: {
    mode: 'directory' | 'executable' | 'file' | 'media_files';
    title?: string;
    initial_dir?: string | null;
  }) =>
    request<SystemPickResponse>('/api/system/pick', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  readSystemClipboard: () => request<{ text: string }>('/api/system/clipboard'),

  checkAppUpdate: (refresh = false) =>
    request<AppUpdateCheckResponse>(`/api/system/update/check${refresh ? '?refresh=true' : ''}`),

  appUpdateStatus: () => request<AppUpdateDownloadState>('/api/system/update/status'),

  downloadAppUpdate: () => request<AppUpdateDownloadState>('/api/system/update/download', { method: 'POST' }),

  installAppUpdate: () => request<AppUpdateInstallResponse>('/api/system/update/install', { method: 'POST' }),

  importEngineBinary: (
    name: string,
    body: { executable_path: string; launch_after_import?: boolean },
  ) =>
    request<EngineImportResponse>(`/api/engines/${encodeURIComponent(name)}/import`, {
      method: 'POST',
      body: JSON.stringify({
        executable_path: body.executable_path,
        launch_after_import: body.launch_after_import ?? true,
      }),
    }),

  cacheStats: () => request<CacheStatsResponse>('/api/cache/stats'),

  clearCache: () => request<CacheClearResponse>('/api/cache/clear', { method: 'POST' }),

  /* ===== 网盘网盘解析、资源搜索与多账号管理 ===== */
  listCloudPlatforms: (refresh = false) => loadView('cloud:platforms',
    () => request<{ platforms: CloudPlatformInfo[] }>('/api/cloud/platforms'), refresh, 60_000),

  extractCloudLinks: (text: string) =>
    request<{ links: ExtractedCloudLink[] }>('/api/cloud/extract', {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),

  parseCloudShare: (body: {
    url: string;
    passcode?: string;
    folder_id?: string;
    account_id?: string | null;
    save_history?: boolean;
  }, signal?: AbortSignal) =>
    request<CloudParseResponse>('/api/cloud/parse', {
      method: 'POST',
      body: JSON.stringify(body),
      signal,
    }),

  resolveCloudDownload: (body: {
    platform: string;
    share_url: string;
    passcode?: string;
    account_id?: string | null;
    item: CloudFileEntry;
  }, signal?: AbortSignal) =>
    request<CloudResolveDownloadResponse>('/api/cloud/resolve-download', {
      method: 'POST',
      body: JSON.stringify(body),
      signal,
    }),

  cloudCatalog: (refresh = false) => {
    const qs = refresh ? '?refresh=true' : '';
    return request<CloudCatalogResponse>(`/api/cloud/resources/catalog${qs}`);
  },

  searchCloudResources: (params: { q: string; platform?: string; refresh?: boolean }) => {
    const qs = new URLSearchParams({ q: params.q });
    if (params.platform && params.platform !== 'all') qs.set('platform', params.platform);
    if (params.refresh) qs.set('refresh', 'true');
    return request<CloudResourceSearchResponse>(`/api/cloud/resources/search?${qs.toString()}`);
  },

  listCloudAccounts: (refresh = false) => loadView('cloud:accounts',
    () => request<{ items: CloudAccountView[] }>('/api/cloud/accounts'), refresh, 60_000),

  createCloudAccount: (body: {
    platform: string;
    name: string;
    credential: string;
    is_default?: boolean;
  }) =>
    request<CloudAccountView>('/api/cloud/accounts', {
      method: 'POST',
      body: JSON.stringify(body),
    }).then(accountsChanged),

  openCloudLogin: (platform: string, loginId: string) =>
    cloudLoginCommand<void>('open_cloud_login', { platform, loginId }),

  cancelCloudLogin: (platform: string, loginId: string) =>
    cloudLoginCommand<void>('cancel_cloud_login', { platform, loginId }),

  finishCloudLogin: (platform: string, loginId: string, name: string, isDefault: boolean) =>
    cloudLoginCommand<string>('finish_cloud_login', { platform, loginId, name, isDefault }).then(accountsChanged),

  loginCloudAccount: (body: { login_id: string; platform: string; name: string; credential: string; is_default: boolean }) =>
    request<CloudAccountView>('/api/cloud/accounts/login', {
      method: 'POST',
      body: JSON.stringify(body),
    }).then(accountsChanged),

  updateCloudAccount: (
    accountId: string,
    body: { name?: string; credential?: string; is_default?: boolean },
  ) =>
    request<CloudAccountView>(`/api/cloud/accounts/${encodeURIComponent(accountId)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }).then(accountsChanged),

  deleteCloudAccount: (accountId: string) =>
    request<{ ok: boolean }>(`/api/cloud/accounts/${encodeURIComponent(accountId)}`, {
      method: 'DELETE',
    }).then(accountsChanged),

  testCloudAccount: (accountId: string) =>
    request<CloudAccountTestResponse>(`/api/cloud/accounts/${encodeURIComponent(accountId)}/test`, {
      method: 'POST',
    }),

  listCloudFavorites: () => request<{ items: CloudFavorite[] }>('/api/cloud/favorites'),

  addCloudFavorite: (body: { title: string; platform: string; url: string; passcode?: string }) =>
    request<CloudFavorite>('/api/cloud/favorites', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  deleteCloudFavorite: (favId: string) =>
    request<{ ok: boolean }>(`/api/cloud/favorites/${encodeURIComponent(favId)}`, {
      method: 'DELETE',
    }),

  listCloudHistory: () => request<{ items: CloudHistoryEntry[] }>('/api/cloud/history'),

  clearCloudHistory: () => request<{ ok: boolean }>('/api/cloud/history', { method: 'DELETE' }),
};

/**
 * 创建带自动指数退避重连的 WebSocket 实时任务流连接
 */
export function connectTaskWebSocket(
  onMessage: (msg: WsMessage) => void,
  onStatusChange?: (connected: boolean) => void,
): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let retryMs = 1000;
  let timer: number | undefined;

  const buildWsUrl = () => {
    const tokenQuery = cachedToken ? `?token=${encodeURIComponent(cachedToken)}` : '';
    if (cachedBaseUrl) {
      return `${cachedBaseUrl.replace(/^http/, 'ws')}/ws/tasks${tokenQuery}`;
    }
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${proto}//${window.location.host}/ws/tasks${tokenQuery}`;
  };

  const connect = () => {
    if (closed) return;
    try {
      ws = new WebSocket(buildWsUrl());
      ws.onopen = () => {
        retryMs = 1000;
        onStatusChange?.(true);
      };
      ws.onmessage = (ev) => {
        try {
          const parsed = JSON.parse(ev.data) as WsMessage;
          if (parsed.type === 'ping') {
            if (ws && ws.readyState === WebSocket.OPEN) {
              ws.send(JSON.stringify({ type: 'pong', ts: Date.now() }));
            }
            return;
          }
          onMessage(parsed);
        } catch {
          // 忽略格式异常帧
        }
      };
      ws.onclose = () => {
        onStatusChange?.(false);
        if (!closed) {
          timer = window.setTimeout(connect, retryMs);
          retryMs = Math.min(retryMs * 1.6, 8000);
        }
      };
      ws.onerror = () => {
        ws?.close();
      };
    } catch {
      onStatusChange?.(false);
      timer = window.setTimeout(connect, retryMs);
    }
  };

  connect();

  return () => {
    closed = true;
    if (timer) window.clearTimeout(timer);
    ws?.close();
  };
}

/** 桌面事件桥。取消订阅可能早于原生监听注册完成。 */
export function listenDesktopEvent(event: string, handler: (payload: unknown) => void): () => void {
  const bridge = typeof window !== 'undefined' ? window.__TAURI_INTERNALS__ : undefined;
  if (!bridge?.invoke || !bridge.transformCallback) return () => {};
  let disposed = false;
  const invoke = bridge.invoke;
  const callback = bridge.transformCallback((message) => { if (!disposed) handler(message?.payload); });
  const listening = Promise.resolve()
    .then(() => invoke('plugin:event|listen', { event, target: { kind: 'Any' }, handler: callback }))
    .catch(() => { bridge.unregisterCallback?.(callback); });
  return () => {
    if (disposed) return;
    disposed = true;
    void listening.then(async (eventId) => {
      if (typeof eventId !== 'number') return;
      bridge.unregisterCallback?.(callback);
      await invoke('plugin:event|unlisten', { event, eventId });
    }).catch(() => {});
  };
}

export async function updateTrayTooltip(tooltip: string): Promise<boolean> {
  try {
    const invoke = window.__TAURI_INTERNALS__?.invoke;
    if (!invoke) return false;
    await invoke('update_tray_tooltip', { tooltip });
    return true;
  } catch {
    return false;
  }
}

/** Tauri 原生窗口控制封装（浏览器模式下提供静默反馈） */
export async function windowAction(
  action: 'minimize' | 'toggleMaximize' | 'hideToTray' | 'startDragging',
): Promise<boolean> {
  if (!window.__TAURI_INTERNALS__?.invoke) return false;
  const cmdMap = {
    minimize: 'window_minimize',
    toggleMaximize: 'window_toggle_maximize',
    hideToTray: 'window_hide_to_tray',
    startDragging: 'window_start_dragging',
  } as const;
  try {
    const res = await window.__TAURI_INTERNALS__.invoke(cmdMap[action]);
    return typeof res === 'boolean' ? res : true;
  } catch {
    return false;
  }
}

export async function isWindowMaximized(): Promise<boolean> {
  if (!window.__TAURI_INTERNALS__?.invoke) return false;
  try {
    return Boolean(await window.__TAURI_INTERNALS__.invoke('window_is_maximized'));
  } catch {
    return false;
  }
}

/** 优先由 Tauri 原生壳拉起 MSI 安装向导并退出进程以释放文件锁。 */
export async function installUpdateMsi(msiPath: string): Promise<boolean> {
  const invoke = window.__TAURI_INTERNALS__?.invoke;
  if (!invoke) return false;
  return Boolean(await invoke('install_update_msi', { msiPath }));
}

/** 先交付已存周表，再在同一请求中等待后台刷新。 */
export async function loadBangumiWeek(
  filter: { q?: string; season?: string }, refresh: boolean, showSnapshot: (week: BangumiListResponse) => void,
): Promise<BangumiListResponse> {
  const params = { day: 'all', ...filter };
  const first = await api.listBangumi({ ...params, refresh: refresh || undefined });
  if (!first.refresh_pending) return first;
  showSnapshot(first);
  return api.listBangumi({ ...params, wait_for_refresh: true });
}
