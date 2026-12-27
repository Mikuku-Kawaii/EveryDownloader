import { create } from 'zustand';
import { api, ApiError, installUpdateMsi } from '@/api/client';
import { clearAllViewCache, viewGeneration } from '@/utils/viewCache';
import type {
  AccentName,
  AppSettings,
  AppUpdateCheckResponse,
  AppUpdateDownloadState,
  AutoConfigureResponse,
  BangumiCard,
  CreateTaskRequest,
  DownloadTask,
  EngineStatus,
  NavStageKey,
  ProvidersHealthResponse,
  ProviderHealth,
  RssSubscription,
  SniffResponse,
  SystemOpenTargetType,
  TaskSummary,
  ThemePreference,
} from '@/types/api';
import {
  applyAccentPreference,
  applyThemePreference,
  computeQuickTogglePreference,
  readStoredAccentPreference,
  readStoredThemePreference,
  resolveTheme,
  normalizeAccent,
} from '@/utils/theme';

import { DEFAULT_STAGE_FILTERS, type FilterStageKey, type StageFilterValues } from './stageFilters';
import { initialStageFilters } from './explorer';
export {
  DEFAULT_STAGE_FILTERS,
  countActiveStageFilters,
  type FilterStageKey,
  type StageFilterValues,
} from './stageFilters';

export const DEFAULT_SETTINGS: AppSettings = {
  theme: readStoredThemePreference(),
  accent: readStoredAccentPreference(),
  proxy_enabled: false,
  proxy_url: '',
  proxy_follow_system: false,
  download_dir: 'Downloads',
  max_concurrent_tasks: 3,
  clipboard_sniff_enabled: true,
  bt_engine: 'aria2',
  aria2_rpc_url: 'http://127.0.0.1:6800/jsonrpc',
  aria2_rpc_secret: '',
  qbit_url: 'http://127.0.0.1:8080',
  qbit_username: '',
  qbit_password: '',
  qbit_path: '',
  slskd_url: 'http://127.0.0.1:5030',
  slskd_api_key: '',
  tmdb_api_key: '',
  bilibili_cookie: '',
  subhd_cookie: '',
  rss_interval_minutes: 30,
  cloud_search_endpoint: '',
  cloud_github_mirror: '',
  cloud_auto_sniff: true,
  auto_check_updates: true,
  has_aria2_rpc_secret: false,
  has_qbit_password: false,
  has_slskd_api_key: false,
  has_tmdb_api_key: false,
  has_bilibili_cookie: false,
  has_subhd_cookie: false,
};

export interface UiAction {
  label: string;
  onClick: () => void;
}

export interface ContextMenuState {
  x: number;
  y: number;
  items: (UiAction & { disabled?: boolean; danger?: boolean })[];
}

export interface ToastOptions {
  key?: string;
  action?: UiAction;
  actions?: UiAction[];
  durationMs?: number;
}

export interface ToastState {
  id: number;
  key?: string;
  message: string;
  level: 'info' | 'success' | 'warn' | 'error';
  action?: UiAction;
  actions?: UiAction[];
  durationMs?: number;
}

export type SettingsSectionKey = 'general' | 'network' | 'engines' | 'integrations' | 'cloud';
export type SearchableStage = 'home' | 'anime' | 'movie' | 'audio' | 'asmr' | 'podcasts' | 'archives' | 'games';
export type AudioBranch = 'albums' | 'asmr' | 'podcasts';

interface AppState {
  backendOnline: boolean;
  wsConnected: boolean;

  activeStage: NavStageKey;
  sidebarCollapsed: boolean;
  audioBranch: AudioBranch;
  animeMode: 'wall' | 'seeds' | 'rss';
  settingsSection: SettingsSectionKey;
  providerHealthSnapshot: ProvidersHealthResponse | null;
  sourceReports: Record<string, ProviderHealth>;
  recordSources: (statuses: Record<string, ProviderHealth>) => void;
  speedHistory: number[];
  contextMenu: ContextMenuState | null;

  /** 保留各页面的输入和最近一次提交的搜索词。 */
  stageInputs: Record<SearchableStage, string>;
  stageSubmittedQueries: Record<SearchableStage, string>;
  stageSearchNonces: Record<SearchableStage, number>;
  sniffResult: SniffResponse | null;
  pendingStreamUrl: string | null;
  pendingCloudShare: { url: string; passcode?: string } | null;
  pendingBangumi: { card: BangumiCard; source?: string } | null;
  pendingConvertPaths: string[];

  themePref: ThemePreference;
  resolvedTheme: 'light' | 'dark';
  accent: AccentName;

  stageFilters: StageFilterValues;

  tasks: DownloadTask[];
  taskSummary: TaskSummary;

  rssList: RssSubscription[];

  settings: AppSettings;
  appVersion: string;
  updateInfo: AppUpdateCheckResponse | null;
  updateDownload: AppUpdateDownloadState | null;
  updateDialogOpen: boolean;
  updateChecking: boolean;
  updateInstalling: boolean;
  dismissedUpdateVersion: string | null;
  systemProxyAddress: string | null;
  setSystemProxyAddress: (address: string) => void;
  setUpdateInfo: (info: AppUpdateCheckResponse | null) => void;
  setUpdateDownload: (state: AppUpdateDownloadState | null) => void;
  openUpdateDialog: () => void;
  closeUpdateDialog: () => void;
  dismissUpdateVersion: (version: string) => void;
  checkAppUpdate: (opts?: {
    refresh?: boolean;
    silent?: boolean;
    openModalOnAvailable?: boolean;
  }) => Promise<AppUpdateCheckResponse | null>;
  startAppUpdateDownload: () => Promise<void>;
  installAppUpdateNow: () => Promise<void>;
  engines: EngineStatus[];

  asmrWorkId: string | null;
  rssAddDialogOpen: boolean;
  torrentDialogOpen: boolean;
  pickTorrentFile: boolean;
  torrentDialogInitialInput: string;
  clipboardGrabNonce: number;

  toasts: ToastState[];

  setWsConnected: (connected: boolean) => void;
  setActiveStage: (stage: NavStageKey) => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setAudioBranch: (branch: AudioBranch) => void;
  setSettingsSection: (section: SettingsSectionKey) => void;
  openSettings: (section?: SettingsSectionKey) => void;
  setContextMenu: (menu: ContextMenuState | null) => void;
  refreshProviders: () => Promise<void>;
  syncOfflineTasks: () => Promise<void>;
  setStageInput: (stage: SearchableStage, q: string) => void;
  submitStageSearch: (stage: SearchableStage, q: string) => void;
  setSniffResult: (res: SniffResponse | null) => void;
  setPendingStreamUrl: (url: string | null) => void;
  setPendingCloudShare: (share: { url: string; passcode?: string } | null) => void;
  openConverterWithPaths: (paths: string[]) => void;
  consumePendingConvertPaths: () => string[];
  openBangumiDetail: (card: BangumiCard, source?: string) => void;
  clearPendingBangumi: () => void;

  setThemePref: (pref: ThemePreference, persist?: boolean) => void;
  quickToggleTheme: () => void;
  setAccent: (accent: AccentName, persist?: boolean) => void;
  syncSystemTheme: () => void;

  setStageFilter: <K extends FilterStageKey>(stage: K, values: StageFilterValues[K]) => void;
  resetStageFilter: (stage: FilterStageKey) => void;

  applyTasksSnapshot: (tasks: DownloadTask[], summary: TaskSummary) => void;
  upsertTask: (task: DownloadTask, summary: TaskSummary) => void;
  removeTaskFromState: (taskId: string, summary: TaskSummary) => void;
  enqueueTask: (req: CreateTaskRequest) => Promise<DownloadTask | null>;
  pauseTask: (id: string) => Promise<void>;
  resumeTask: (id: string) => Promise<void>;
  retryTask: (id: string) => Promise<void>;
  deleteTask: (id: string, deleteFiles?: boolean) => Promise<void>;
  pauseAllTasks: () => Promise<void>;
  resumeAllTasks: () => Promise<void>;
  clearCompletedTasks: () => Promise<void>;
  clearFailedTasks: () => Promise<void>;
  clearInactiveTasks: (deleteFiles: boolean) => Promise<void>;

  loadInitialData: (signal: AbortSignal) => Promise<void>;
  refreshRss: () => Promise<void>;
  toggleRssEnabled: (id: string, enabled: boolean) => Promise<void>;
  deleteRss: (id: string) => Promise<void>;
  syncRssNow: () => Promise<void>;

  saveSettings: (next: AppSettings) => Promise<boolean>;
  toggleProxyQuick: () => Promise<void>;
  refreshEngines: () => Promise<void>;
  checkEngineUpdates: () => Promise<void>;
  updateEngine: (name: string) => Promise<void>;
  installAllEngines: () => Promise<void>;
  configureEngine: (
    name: string,
    patch: Partial<AppSettings>,
    opts?: { setAsDefaultBt?: boolean; testConnection?: boolean },
  ) => Promise<{ ok: boolean; connected: boolean; message: string }>;
  autoConfigure: (opts?: {
    detectProxy?: boolean;
    startLocalServices?: boolean;
    installMissingEngines?: boolean;
  }) => Promise<AutoConfigureResponse | null>;
  systemOpen: (targetType: SystemOpenTargetType, target?: string) => Promise<boolean>;
  systemPick: (opts: {
    mode: 'directory' | 'executable' | 'file';
    title?: string;
    initialDir?: string | null;
  }) => Promise<string | null>;
  systemPickFiles: (opts: {
    title?: string;
    initialDir?: string | null;
  }) => Promise<string[]>;
  importEngineBinary: (
    name: string,
    executablePath: string,
    launchAfterImport?: boolean,
  ) => Promise<{ ok: boolean; message: string }>;

  openAsmrDrawer: (workId: string) => void;
  closeAsmrDrawer: () => void;
  setRssAddDialogOpen: (open: boolean) => void;
  openTorrentDialog: (initialInput?: string, pickFile?: boolean) => void;
  closeTorrentDialog: () => void;
  triggerClipboardGrab: () => void;
  toggleClipboardSniff: () => Promise<void>;
  toggleAutoCheckUpdates: () => Promise<void>;

  showToast: (
    message: string,
    level?: ToastState['level'],
    actionOrOpts?: UiAction | ToastOptions,
  ) => void;
  hideToast: (id: number) => void;
}

let toastSeq = 0;
let providerRequest = 0;
const DELETED_TOMBSTONE_MS = 15_000;
const deletedTaskTombstones = new Map<string, number>();
const DISMISSED_UPDATE_KEY = 'ed-dismissed-update-version';

function readDismissedUpdateVersion(): string | null {
  try {
    return window.localStorage.getItem(DISMISSED_UPDATE_KEY) || null;
  } catch {
    return null;
  }
}

function writeDismissedUpdateVersion(version: string | null): void {
  try {
    if (version) {
      window.localStorage.setItem(DISMISSED_UPDATE_KEY, version);
    } else {
      window.localStorage.removeItem(DISMISSED_UPDATE_KEY);
    }
  } catch {
    // 隐私模式或受限环境忽略本地持久化异常。
  }
}

function markTasksDeleted(ids: string[]) {
  const expiresAt = Date.now() + DELETED_TOMBSTONE_MS;
  for (const id of ids) deletedTaskTombstones.set(id, expiresAt);
}

function isTaskRecentlyDeleted(id: string): boolean {
  const now = Date.now();
  for (const [key, exp] of deletedTaskTombstones) {
    if (exp <= now) deletedTaskTombstones.delete(key);
  }
  return deletedTaskTombstones.has(id);
}

/** 客户端记录完整设置时可能已清过缓存，避免同一次代理切换重复拉取。 */
function refreshProxyViews(generation: number) {
  if (viewGeneration() === generation) clearAllViewCache();
  useAppStore.setState({ providerHealthSnapshot: null, sourceReports: {} });
  void useAppStore.getState().refreshProviders();
}

/** 仅在旧版服务缺少 PATCH 端点时降级，保留校验失败的错误码。 */
async function patchPreferences(patch: Partial<AppSettings>) {
  try {
    return await api.patchSettings(patch);
  } catch (error) {
    if (error instanceof ApiError && [404, 405, 501].includes(error.status)) return api.saveSettings(patch);
    throw error;
  }
}

type Appearance = Pick<AppSettings, 'theme' | 'accent'>;
let pendingAppearance: Partial<Appearance> = {};
let appearanceQueue = Promise.resolve();

function saveAppearance(patch: Partial<Appearance>) {
  Object.assign(pendingAppearance, patch);
  appearanceQueue = appearanceQueue.then(async () => {
    const state = useAppStore.getState();
    if (!state.backendOnline || !Object.keys(pendingAppearance).length) return;
    const update = pendingAppearance;
    pendingAppearance = {};
    try {
      await patchPreferences(update);
    } catch {
      pendingAppearance = { ...update, ...pendingAppearance };
      state.showToast('外观已在本机生效，尚未同步到本地服务', 'warn', {
        label: '重试',
        onClick: () => saveAppearance({}),
      });
    }
  });
}

export const useAppStore = create<AppState>((set, get) => ({
  backendOnline: false,
  wsConnected: false,

  activeStage: 'home',
  sidebarCollapsed: false,
  settingsSection: 'general',
  providerHealthSnapshot: null,
  sourceReports: {},
  recordSources: (reports) => set((s) => ({ sourceReports: { ...s.sourceReports, ...reports } })),
  speedHistory: [],
  contextMenu: null,
  audioBranch: 'albums',
  animeMode: 'wall',

  stageInputs: { home: '', anime: '', movie: '', audio: '', asmr: '', podcasts: '', archives: '', games: '' },
  stageSubmittedQueries: { home: '', anime: '', movie: '', audio: '', asmr: '', podcasts: '', archives: '', games: '' },
  stageSearchNonces: { home: 0, anime: 0, movie: 0, audio: 0, asmr: 0, podcasts: 0, archives: 0, games: 0 },
  sniffResult: null,
  pendingStreamUrl: null,
  pendingCloudShare: null,
  pendingBangumi: null,
  pendingConvertPaths: [],

  themePref: DEFAULT_SETTINGS.theme,
  resolvedTheme: resolveTheme(DEFAULT_SETTINGS.theme),
  accent: DEFAULT_SETTINGS.accent,

  stageFilters: initialStageFilters(),

  tasks: [],
  taskSummary: {
    active_count: 0,
    total_speed_bps: 0,
    total_speed_text: '0 B/s',
    free_disk_bytes: 0,
    free_disk_text: '--',
  },

  rssList: [],

  settings: DEFAULT_SETTINGS,
  appVersion: '1.1.6',
  updateInfo: null,
  updateDownload: null,
  updateDialogOpen: false,
  updateChecking: false,
  updateInstalling: false,
  dismissedUpdateVersion: readDismissedUpdateVersion(),
  systemProxyAddress: null,
  setSystemProxyAddress: (address) => {
    const { systemProxyAddress, settings } = get();
    if (systemProxyAddress === address) return;
    set({ systemProxyAddress: address });
    if (systemProxyAddress !== null && settings.proxy_enabled && settings.proxy_follow_system)
      refreshProxyViews(viewGeneration());
  },
  setUpdateInfo: (updateInfo) => set({ updateInfo }),
  setUpdateDownload: (updateDownload) => set({ updateDownload }),
  openUpdateDialog: () => set({ updateDialogOpen: true }),
  closeUpdateDialog: () => set({ updateDialogOpen: false }),
  dismissUpdateVersion: (version) => {
    writeDismissedUpdateVersion(version);
    set({ dismissedUpdateVersion: version, updateDialogOpen: false });
    get().showToast(`已跳过 v${version} 的自动弹窗提醒，仍可在设置页随时检查更新`);
  },
  checkAppUpdate: async (opts) => {
    const refresh = opts?.refresh ?? false;
    const silent = opts?.silent ?? false;
    const openModalOnAvailable = opts?.openModalOnAvailable ?? false;
    set({ updateChecking: true });
    try {
      const res = await api.checkAppUpdate(refresh);
      set({ updateInfo: res });
      const prevDownload = get().updateDownload;
      if (res.downloaded_path && (!prevDownload || prevDownload.state === 'idle')) {
        set({
          updateDownload: {
            state: 'ready',
            version: res.latest_version,
            asset_name: res.asset_name,
            downloaded_bytes: res.asset_size ?? 0,
            total_bytes: res.asset_size ?? 0,
            progress: 100,
            speed_bps: 0,
            file_path: res.downloaded_path,
            sha256_verified: Boolean(res.sha256),
            message: '安装包已就绪，点击「立即安装并重启」即可完成更新',
          },
        });
      }
      if (res.ok && res.update_available && res.latest_version) {
        const dismissed = get().dismissedUpdateVersion ?? readDismissedUpdateVersion();
        const shouldOpenModal = openModalOnAvailable && (!silent || dismissed !== res.latest_version);
        if (shouldOpenModal) {
          set({ updateDialogOpen: true });
        } else if (!silent) {
          get().showToast(`发现新版本 v${res.latest_version}`, 'info', {
            label: '查看更新',
            onClick: () => get().openUpdateDialog(),
          });
        }
      } else if (!silent) {
        if (!res.ok) {
          get().showToast(res.message, 'warn');
        } else {
          get().showToast(res.message, 'success');
        }
      }
      return res;
    } catch (err) {
      if (!silent) {
        get().showToast(err instanceof Error ? err.message : '检查更新失败', 'error');
      }
      return null;
    } finally {
      set({ updateChecking: false });
    }
  },
  startAppUpdateDownload: async () => {
    try {
      const state = await api.downloadAppUpdate();
      set({ updateDownload: state });
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '启动更新下载失败', 'error');
    }
  },
  installAppUpdateNow: async () => {
    const msiPath = get().updateDownload?.file_path || get().updateInfo?.downloaded_path;
    if (!msiPath) return;
    set({ updateInstalling: true });
    try {
      const handledByTauri = await installUpdateMsi(msiPath);
      if (handledByTauri) {
        get().showToast('正在启动安装向导，应用将自动退出以完成更新…', 'success');
        return;
      }
      const res = await api.installAppUpdate();
      get().showToast(res.message, res.ok ? 'success' : 'warn');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '启动安装程序失败', 'error');
    } finally {
      set({ updateInstalling: false });
    }
  },
  engines: [],

  asmrWorkId: null,
  rssAddDialogOpen: false,
  torrentDialogOpen: false,
  pickTorrentFile: false,
  torrentDialogInitialInput: '',
  clipboardGrabNonce: 0,

  toasts: [],

  setWsConnected: (connected) => set({ wsConnected: connected }),
  setActiveStage: (stage) => set({ activeStage: stage, sniffResult: null, contextMenu: null }),
  setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),
  setSettingsSection: (settingsSection) => set({ settingsSection }),
  openSettings: (settingsSection = 'general') =>
    set({ activeStage: 'settings', settingsSection, sniffResult: null, contextMenu: null }),
  setContextMenu: (contextMenu) => set({ contextMenu }),
  refreshProviders: async () => {
    const request = ++providerRequest;
    try {
      const snapshot = await api.providersHealth();
      if (request === providerRequest) set({ providerHealthSnapshot: snapshot });
    } catch {
      // 兼容旧版服务，使用各检索接口返回的逐源回执。
      if (request === providerRequest && !get().providerHealthSnapshot) {
        await Promise.allSettled(
          ['anime', 'movie', 'audio'].map(async (category) => {
            const response = await api.search({
              category,
              q: '',
              refresh: !!Object.keys(get().sourceReports).length,
            });
            if (request === providerRequest) get().recordSources(response.provider_status);
          }),
        );
      }
    }
  },
  setAudioBranch: (branch) => set({ audioBranch: branch }),

  setStageInput: (stage, q) =>
    set((s) => ({
      stageInputs: { ...s.stageInputs, [stage]: q },
      sniffResult: null,
    })),

  submitStageSearch: (stage, q) =>
    set((s) => ({
      animeMode: stage === 'anime' && s.animeMode === 'rss' ? 'wall' : s.animeMode,
      stageInputs: { ...s.stageInputs, [stage]: q },
      stageSubmittedQueries: { ...s.stageSubmittedQueries, [stage]: q.trim() },
      stageSearchNonces: { ...s.stageSearchNonces, [stage]: s.stageSearchNonces[stage] + 1 },
    })),

  setSniffResult: (res) => set({ sniffResult: res }),
  setPendingStreamUrl: (url) => set({ pendingStreamUrl: url, ...(url && { pendingCloudShare: null }) }),
  setPendingCloudShare: (share) => set({ pendingCloudShare: share, ...(share && { pendingStreamUrl: null }) }),
  openConverterWithPaths: (paths) =>
    set((s) => {
      const merged = Array.from(new Set([...s.pendingConvertPaths, ...paths.filter(Boolean)]));
      return { activeStage: 'converter', pendingConvertPaths: merged, sniffResult: null, contextMenu: null };
    }),
  consumePendingConvertPaths: () => {
    const items = get().pendingConvertPaths;
    if (items.length) set({ pendingConvertPaths: [] });
    return items;
  },
  openBangumiDetail: (card, source) =>
    set({ pendingBangumi: { card, source }, animeMode: 'wall', activeStage: 'anime', sniffResult: null, contextMenu: null }),
  clearPendingBangumi: () => set({ pendingBangumi: null }),

  setThemePref: (pref, persist = true) => {
    const resolved = applyThemePreference(pref);
    const nextSettings = { ...get().settings, theme: pref };
    set({ themePref: pref, resolvedTheme: resolved, settings: nextSettings });
    if (persist) saveAppearance({ theme: pref });
  },

  quickToggleTheme: () => {
    const nextPref = computeQuickTogglePreference(get().themePref);
    get().setThemePref(nextPref, true);
  },

  setAccent: (accent, persist = true) => {
    applyAccentPreference(accent);
    const nextSettings = { ...get().settings, accent };
    set({ accent, settings: nextSettings });
    if (persist) saveAppearance({ accent });
  },

  syncSystemTheme: () => {
    const pref = get().themePref;
    if (pref === 'system') {
      const resolved = applyThemePreference('system');
      set({ resolvedTheme: resolved });
    }
  },

  setStageFilter: (stage, values) =>
    set((s) => ({
      stageFilters: {
        ...s.stageFilters,
        [stage]: values,
      },
    })),

  resetStageFilter: (stage) =>
    set((s) => ({
      stageFilters: {
        ...s.stageFilters,
        [stage]: structuredClone(DEFAULT_STAGE_FILTERS[stage]),
      },
    })),

  applyTasksSnapshot: (tasks, summary) => {
    const filtered = tasks.filter((t) => !isTaskRecentlyDeleted(t.id));
    set({ tasks: filtered, taskSummary: summary });
  },

  upsertTask: (task, summary) => {
    if (isTaskRecentlyDeleted(task.id)) return;
    set((s) => {
      const idx = s.tasks.findIndex((t) => t.id === task.id);
      const next = idx >= 0 ? s.tasks.map((t) => (t.id === task.id ? task : t)) : [task, ...s.tasks];
      return { tasks: next, taskSummary: summary };
    });
  },

  removeTaskFromState: (taskId, summary) => {
    markTasksDeleted([taskId]);
    set((s) => ({
      tasks: s.tasks.filter((t) => t.id !== taskId),
      taskSummary: summary,
    }));
  },

  syncOfflineTasks: async () => {
    const { wsConnected, tasks } = get();
    if (wsConnected) return;
    try {
      const snapshot = await api.listTasks();
      if (!get().wsConnected && get().tasks === tasks) get().applyTasksSnapshot(snapshot.tasks, snapshot.summary);
    } catch {
      get().showToast('无法同步最新队列', 'warn', { label: '重试', onClick: get().syncOfflineTasks });
    }
  },

  enqueueTask: async (req) => {
    try {
      const created = await api.createTask(req);
      deletedTaskTombstones.delete(created.id);
      set((s) => ({
        tasks: [created, ...s.tasks.filter((t) => t.id !== created.id)],
      }));
      get().showToast(`已加入传输中心 · ${created.title}`, 'success', {
        label: '查看队列',
        onClick: () => get().setActiveStage('transfers'),
      });
      void get().syncOfflineTasks();
      return created;
    } catch (err) {
      const msg = err instanceof Error ? err.message : '任务入队失败';
      get().showToast(msg, 'error');
      return null;
    }
  },

  pauseTask: async (id) => {
    try {
      const updated = await api.pauseTask(id);
      set((s) => ({ tasks: s.tasks.map((t) => (t.id === id ? updated : t)) }));
      get().showToast(`已暂停：${updated.title}`);
      void get().syncOfflineTasks();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '暂停失败', 'error');
    }
  },

  resumeTask: async (id) => {
    try {
      const updated = await api.resumeTask(id);
      set((s) => ({ tasks: s.tasks.map((t) => (t.id === id ? updated : t)) }));
      get().showToast(`已恢复：${updated.title}`);
      void get().syncOfflineTasks();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '恢复失败', 'error');
    }
  },

  retryTask: async (id) => {
    try {
      const updated = await api.retryTask(id);
      set((s) => ({ tasks: s.tasks.map((t) => (t.id === id ? updated : t)) }));
      get().showToast(`已重新入队：${updated.title}`);
      void get().syncOfflineTasks();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '重试失败', 'error');
    }
  },

  deleteTask: async (id, deleteFiles = false) => {
    try {
      await api.deleteTask(id, deleteFiles);
      markTasksDeleted([id]);
      set((s) => ({ tasks: s.tasks.filter((t) => t.id !== id) }));
      get().showToast(deleteFiles ? '已移除任务并清理临时文件' : '已移除下载任务');
      void get().syncOfflineTasks();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '删除失败', 'error');
    }
  },

  pauseAllTasks: async () => {
    try {
      const res = await api.pauseAllTasks();
      await get().syncOfflineTasks();
      get().showToast(res.affected > 0 ? `已暂停 ${res.affected} 项活动传输` : '当前没有进行中的传输任务');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '全部暂停失败', 'error');
    }
  },

  resumeAllTasks: async () => {
    try {
      const res = await api.resumeAllTasks();
      await get().syncOfflineTasks();
      get().showToast(res.affected > 0 ? `已恢复 ${res.affected} 项已暂停任务` : '当前没有已暂停的任务');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '全部恢复失败', 'error');
    }
  },

  clearCompletedTasks: async () => {
    try {
      const removedIds = get()
        .tasks.filter((t) => t.status === 'completed' || t.status === 'cancelled')
        .map((t) => t.id);
      const res = await api.clearCompletedTasks();
      markTasksDeleted(removedIds);
      set((s) => ({
        tasks: s.tasks.filter((t) => t.status !== 'completed' && t.status !== 'cancelled'),
      }));
      get().showToast(res.removed > 0 ? `已清理 ${res.removed} 条已完成记录` : '没有可清理的已完成任务');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '清理已完成任务失败', 'error');
    }
  },

  clearFailedTasks: async () => {
    const targets = get().tasks.filter((t) => t.status === 'failed' || t.status === 'cancelled');
    if (!targets.length) {
      get().showToast('没有可清理的失败或取消记录');
      return;
    }
    try {
      const results = await Promise.allSettled(targets.map((t) => api.deleteTask(t.id, true).then(() => t.id)));
      const deletedIds = results
        .filter((r): r is PromiseFulfilledResult<string> => r.status === 'fulfilled')
        .map((r) => r.value);
      if (!deletedIds.length) {
        get().showToast('清理失败记录时出现异常，请重试', 'error');
        return;
      }
      const deletedSet = new Set(deletedIds);
      markTasksDeleted(deletedIds);
      set((s) => ({ tasks: s.tasks.filter((t) => !deletedSet.has(t.id)) }));
      get().showToast(`已清理 ${deletedIds.length} 条失败或未完成任务`, 'success');
      void get().syncOfflineTasks();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '清理失败任务时出错', 'error');
    }
  },

  clearInactiveTasks: async (deleteFiles) => {
    try {
      const activeSet = new Set(['downloading', 'resolving', 'postprocessing']);
      const removedIds = get()
        .tasks.filter((t) => !activeSet.has(t.status))
        .map((t) => t.id);
      const res = await api.clearInactiveTasks(deleteFiles);
      markTasksDeleted(removedIds);
      set((s) => ({
        tasks: s.tasks.filter((t) => activeSet.has(t.status)),
      }));
      if (res.removed === 0) {
        get().showToast('没有可删除的非下载中任务');
      } else {
        const fileHint = deleteFiles && res.deleted_files > 0 ? `，已删除 ${res.deleted_files} 处源文件` : '';
        const keepHint = res.skipped_active > 0 ? `（保留 ${res.skipped_active} 项下载中）` : '';
        get().showToast(`已删除 ${res.removed} 项任务${fileHint}${keepHint}`, 'success');
      }
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '清空队列失败', 'error');
    }
  },

  loadInitialData: async (signal) => {
    if (!get().backendOnline) {
      const health = await api.health(signal);
      if (health.status !== 'ok') throw new Error('本地服务正在启动');
      const received = await api.getSettings(signal);
      const settings = {
        ...DEFAULT_SETTINGS,
        ...received,
        accent: normalizeAccent(received.accent),
        ...pendingAppearance,
      };
      signal.throwIfAborted();
      const resolved = applyThemePreference(settings.theme);
      applyAccentPreference(settings.accent);
      set({
        backendOnline: true,
        appVersion: health.version || '1.1.6',
        settings,
        themePref: settings.theme,
        resolvedTheme: resolved,
        accent: settings.accent,
      });
      saveAppearance({});
      void get().refreshProviders();
      void get().refreshRss();
      void get().refreshEngines();
    }

    // 首页已经可以加载。若实时快照或用户操作先更新了队列，以更新后的队列为准。
    const previousTasks = get().tasks;
    const tasksRes = await api.listTasks(signal);
    signal.throwIfAborted();
    if (get().tasks === previousTasks) get().applyTasksSnapshot(tasksRes.tasks, tasksRes.summary);
  },

  refreshRss: async () => {
    try {
      const rssRes = await api.listRss();
      set({ rssList: rssRes.items });
    } catch {
      // 静默
    }
  },

  toggleRssEnabled: async (id, enabled) => {
    set((s) => ({
      rssList: s.rssList.map((item) => (item.id === id ? { ...item, enabled } : item)),
    }));
    try {
      const updated = await api.updateRss(id, { enabled });
      set((s) => ({
        rssList: s.rssList.map((item) => (item.id === id ? updated : item)),
      }));
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '更新订阅状态失败', 'error');
      await get().refreshRss();
    }
  },

  deleteRss: async (id) => {
    try {
      await api.deleteRss(id);
      set((s) => ({ rssList: s.rssList.filter((item) => item.id !== id) }));
      get().showToast('已删除该 RSS 追番订阅', 'info');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '删除订阅失败', 'error');
    }
  },

  syncRssNow: async () => {
    try {
      const res = await api.syncRss();
      await get().refreshRss();
      get().showToast(res.message || `已同步 ${res.synced_count} 条 RSS 订阅`, 'success');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : 'RSS 同步失败', 'error');
    }
  },

  saveSettings: async (next) => {
    try {
      const patch = Object.fromEntries(
        Object.entries(next).filter(
          ([key, value]) =>
            !key.startsWith('has_') &&
            key !== 'theme' &&
            key !== 'accent' &&
            value !== get().settings[key as keyof AppSettings],
        ),
      );
      const generation = viewGeneration();
      const saved = await patchPreferences(patch);
      set((s) => ({ settings: { ...saved, theme: s.themePref, accent: s.accent } }));
      if ('proxy_enabled' in patch || 'proxy_follow_system' in patch || 'proxy_url' in patch)
        refreshProxyViews(generation);
      get().showToast('设置已保存至本地数据库', 'success');
      return true;
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '保存设置失败', 'error');
      return false;
    }
  },

  toggleProxyQuick: async () => {
    const { backendOnline, settings } = get();
    if (!backendOnline) return;
    const generation = viewGeneration();
    try {
      const saved = await patchPreferences({
        proxy_enabled: !settings.proxy_enabled,
        proxy_follow_system: settings.proxy_follow_system || !settings.proxy_url.trim(),
      });
      set((s) => ({
        settings: {
          ...s.settings,
          proxy_enabled: saved.proxy_enabled,
          proxy_follow_system: saved.proxy_follow_system,
        },
      }));
      refreshProxyViews(generation);
      get().showToast(
        saved.proxy_enabled
          ? saved.proxy_follow_system
            ? '已切换为跟随系统代理'
            : '已启用手动代理'
          : '已切换为直连模式',
        'info',
      );
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '切换代理失败', 'error');
    }
  },

  refreshEngines: async () => {
    try {
      const previous = get().engines;
      const res = await api.listEngines();
      if (get().engines === previous) set({ engines: res.engines });
    } catch {
      // 静默
    }
  },

  checkEngineUpdates: async () => {
    try {
      const res = await api.checkEngineUpdates();
      set({ engines: res.engines });
      get().showToast(res.message || `已校验 ${res.engines.length} 个核心引擎状态`, 'success');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '检测核心引擎失败', 'error');
    }
  },

  updateEngine: async (name) => {
    try {
      const res = await api.updateEngine(name);
      set((s) => ({
        engines: s.engines.map((e) => (e.name === name ? res.engine : e)),
      }));
      get().showToast(res.message, res.ok ? 'success' : 'warn');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : `更新 ${name} 失败`, 'error');
    }
  },

  installAllEngines: async () => {
    try {
      const res = await api.installAllEngines();
      set({ engines: res.engines });
      get().showToast(res.message, res.ok ? 'success' : 'warn');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '批量安装核心引擎失败', 'error');
    }
  },

  configureEngine: async (name, patch, opts) => {
    try {
      const res = await api.configureEngine(name, {
        settings_patch: patch,
        set_as_default_bt: opts?.setAsDefaultBt ?? false,
        test_connection: opts?.testConnection ?? true,
      });
      set((s) => ({
        settings: res.settings,
        engines: s.engines.map((e) => (e.name === res.engine.name ? res.engine : e)),
      }));
      get().showToast(res.message, res.connected ? 'success' : 'warn');
      return { ok: res.ok, connected: res.connected, message: res.message };
    } catch (err) {
      const message = err instanceof Error ? err.message : `配置 ${name} 失败`;
      get().showToast(message, 'error');
      return { ok: false, connected: false, message };
    }
  },

  autoConfigure: async (opts) => {
    try {
      const res = await api.autoConfigure({
        detect_proxy: opts?.detectProxy ?? true,
        start_local_services: opts?.startLocalServices ?? true,
        install_missing_engines: opts?.installMissingEngines ?? false,
      });
      set({ settings: res.settings, engines: res.engines });
      get().showToast(res.message, res.ok ? 'success' : 'warn');
      return res;
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '一键自动配置失败', 'error');
      return null;
    }
  },

  systemOpen: async (targetType, target = '') => {
    try {
      const res = await api.systemOpen(targetType, target);
      get().showToast(res.message, res.ok ? 'success' : 'warn');
      if (res.ok && targetType === 'app') {
        void get().refreshEngines();
      }
      return res.ok;
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '请求打开系统目标失败', 'error');
      return false;
    }
  },

  systemPick: async (opts) => {
    try {
      const res = await api.systemPick({
        mode: opts.mode,
        title: opts.title,
        initial_dir: opts.initialDir ?? null,
      });
      if (res.cancelled || !res.path) {
        return null;
      }
      return res.path;
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '呼起文件选择框失败', 'error');
      return null;
    }
  },

  systemPickFiles: async (opts) => {
    try {
      const res = await api.systemPick({
        mode: 'media_files',
        title: opts.title,
        initial_dir: opts.initialDir ?? null,
      });
      if (res.cancelled) return [];
      const list = res.paths?.length ? res.paths : res.path ? [res.path] : [];
      return list.filter(Boolean);
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '呼起文件选择框失败', 'error');
      return [];
    }
  },

  importEngineBinary: async (name, executablePath, launchAfterImport = true) => {
    try {
      const res = await api.importEngineBinary(name, {
        executable_path: executablePath,
        launch_after_import: launchAfterImport,
      });
      set((s) => ({
        engines: s.engines.map((e) => (e.name === res.engine.name ? res.engine : e)),
        settings:
          res.ok && res.engine.name === 'qBittorrent'
            ? { ...s.settings, qbit_path: res.engine.path || executablePath }
            : s.settings,
      }));
      get().showToast(res.message, res.ok ? 'success' : 'warn');
      return { ok: res.ok, message: res.message };
    } catch (err) {
      const message = err instanceof Error ? err.message : `导入 ${name} 失败`;
      get().showToast(message, 'error');
      return { ok: false, message };
    }
  },

  openAsmrDrawer: (workId) =>
    set({ activeStage: 'audio', audioBranch: 'asmr', sniffResult: null, asmrWorkId: workId }),

  closeAsmrDrawer: () => set({ asmrWorkId: null }),

  setRssAddDialogOpen: (open) => set({ rssAddDialogOpen: open }),

  openTorrentDialog: (initialInput = '', pickTorrentFile = false) =>
    set({ torrentDialogOpen: true, pickTorrentFile, torrentDialogInitialInput: initialInput }),

  closeTorrentDialog: () => set({ torrentDialogOpen: false, torrentDialogInitialInput: '' }),

  triggerClipboardGrab: () => set((s) => ({ clipboardGrabNonce: s.clipboardGrabNonce + 1 })),

  toggleClipboardSniff: async () => {
    try {
      const { clipboard_sniff_enabled } = await patchPreferences({
        clipboard_sniff_enabled: !get().settings.clipboard_sniff_enabled,
      });
      set((s) => ({ settings: { ...s.settings, clipboard_sniff_enabled } }));
      get().showToast(clipboard_sniff_enabled ? '已开启剪贴板监听' : '已关闭剪贴板监听');
    } catch {
      get().showToast('无法保存剪贴板监听偏好', 'error');
    }
  },

  toggleAutoCheckUpdates: async () => {
    const nextValue = get().settings.auto_check_updates === false;
    try {
      const { auto_check_updates } = await patchPreferences({ auto_check_updates: nextValue });
      const resolved = auto_check_updates ?? nextValue;
      set((s) => ({ settings: { ...s.settings, auto_check_updates: resolved } }));
      get().showToast(resolved ? '已开启启动时自动检查更新' : '已关闭启动时自动检查更新');
    } catch {
      get().showToast('无法保存自动检查更新偏好', 'error');
    }
  },

  showToast: (message, level = 'info', actionOrOpts) => {
    const clean = message.trim();
    if (!clean) return;
    const opts: ToastOptions =
      actionOrOpts && 'label' in actionOrOpts && 'onClick' in actionOrOpts
        ? { action: actionOrOpts, actions: [actionOrOpts] }
        : (actionOrOpts ?? {});
    const actions = opts.actions?.length ? opts.actions : opts.action ? [opts.action] : undefined;
    const dedupeKey = opts.key || `${level}:${clean}`;
    const toast: ToastState = {
      id: ++toastSeq,
      key: dedupeKey,
      message: clean,
      level,
      action: actions?.[0],
      actions,
      durationMs: opts.durationMs,
    };
    set((s) => ({
      toasts: [...s.toasts.filter((item) => (item.key || `${item.level}:${item.message}`) !== dedupeKey), toast].slice(-4),
    }));
  },
  hideToast: (id) => set((s) => ({ toasts: s.toasts.filter((item) => item.id !== id) })),
}));
