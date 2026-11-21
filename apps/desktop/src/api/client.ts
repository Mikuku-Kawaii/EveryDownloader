import type {
  AppSettings,
  AsmrWorkDetail,
  AutoConfigureResponse,
  BangumiDetailResponse,
  BangumiListResponse,
  CacheClearResponse,
  CacheStatsResponse,
  CreateTaskRequest,
  DownloadTask,
  EngineConfigureResponse,
  EngineImportResponse,
  EngineInstallAllResponse,
  EngineListResponse,
  EngineStatus,
  HealthResponse,
  MovieMeta,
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
    try {
      const info = (await window.__TAURI_INTERNALS__.invoke('get_sidecar_info')) as SidecarRuntime;
      if (info?.port) {
        cachedBaseUrl = `http://127.0.0.1:${info.port}`;
        cachedToken = info.token ?? '';
        return;
      }
    } catch {
      // 回退到默认端口
    }
  }

  cachedBaseUrl = import.meta.env.VITE_API_BASE_URL ?? '';
  cachedToken = import.meta.env.VITE_ED_TOKEN ?? '';
}

/**
 * 将外部封面 URL 包装为走后端安全代理与软件内置代理的本地图片地址，
 * 彻底解决 WebView2 不走应用内代理及 B站/外站图床防盗链 403 问题。
 */
export function buildCoverProxyUrl(rawUrl: string | null | undefined): string | null {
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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${cachedBaseUrl}${path}`;
  const resp = await fetch(url, {
    ...init,
    headers: buildHeaders(init?.headers),
  });
  if (!resp.ok) {
    let detail = `请求失败 (${resp.status})`;
    try {
      const errJson = (await resp.json()) as { detail?: string };
      if (errJson.detail) detail = errJson.detail;
    } catch {
      // 忽略非 JSON 错误体
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export const api = {
  health: () => request<HealthResponse>('/api/health'),

  sniff: (text: string) =>
    request<SniffResponse>('/api/sniff', {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),

  search: (params: Record<string, string | number | boolean | undefined | null>) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') {
        qs.set(k, String(v));
      }
    }
    return request<SearchResponse>(`/api/search?${qs.toString()}`);
  },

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

  asmrTracks: (workId: string) =>
    request<AsmrWorkDetail>(`/api/asmr/${encodeURIComponent(workId)}/tracks`),

  parseStreaming: (payload: {
    url: string;
    prefer_codec?: string;
    prefer_audio?: string;
    proxy_policy?: string;
  }) =>
    request<StreamParseResult>('/api/streaming/parse', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listTasks: () => request<TasksResponse>('/api/tasks'),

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

  deleteTask: (id: string) =>
    request<{ ok: boolean; id: string }>(`/api/tasks/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),

  pauseAllTasks: () => request<{ affected: number }>('/api/tasks/pause-all', { method: 'POST' }),

  resumeAllTasks: () => request<{ affected: number }>('/api/tasks/resume-all', { method: 'POST' }),

  clearCompletedTasks: () => request<{ removed: number }>('/api/tasks/clear-completed', { method: 'POST' }),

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

  getSettings: () => request<AppSettings>('/api/settings'),

  saveSettings: (settings: AppSettings) =>
    request<AppSettings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    }),

  listBangumi: (params: { day?: string; q?: string; refresh?: boolean }) => {
    const qs = new URLSearchParams();
    if (params.day) qs.set('day', params.day);
    if (params.q) qs.set('q', params.q);
    if (params.refresh) qs.set('refresh', 'true');
    return request<BangumiListResponse>(`/api/anime/bangumi?${qs.toString()}`);
  },

  bangumiDetail: (bangumiId: string, refresh = false) => {
    const qs = refresh ? '?refresh=true' : '';
    return request<BangumiDetailResponse>(`/api/anime/bangumi/${encodeURIComponent(bangumiId)}${qs}`);
  },

  listEngines: () => request<EngineListResponse>('/api/engines'),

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
    }),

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
    }),

  systemOpen: (target_type: SystemOpenTargetType, target = '') =>
    request<SystemOpenResponse>('/api/system/open', {
      method: 'POST',
      body: JSON.stringify({ target_type, target }),
    }),

  systemPick: (body: {
    mode: 'directory' | 'executable' | 'file';
    title?: string;
    initial_dir?: string | null;
  }) =>
    request<SystemPickResponse>('/api/system/pick', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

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

export async function openPathInExplorer(path: string): Promise<boolean> {
  if (!window.__TAURI_INTERNALS__?.invoke) return false;
  try {
    return Boolean(await window.__TAURI_INTERNALS__.invoke('open_path_in_explorer', { path }));
  } catch {
    return false;
  }
}
