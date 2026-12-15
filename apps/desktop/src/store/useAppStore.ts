import { create } from 'zustand';
import { api } from '@/api/client';
import { clearAllViewCache } from '@/utils/viewCache';
import type {
  AccentName,
  AppSettings,
  AutoConfigureResponse,
  CreateTaskRequest,
  DownloadTask,
  EngineStatus,
  MediaCategory,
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
} from '@/utils/theme';

export type StageKey = MediaCategory;
export type FilterStageKey = keyof StageFilterValues;

export interface StageFilterValues {
  wall: { updates: string; sort: string };
  anime: { resolution: string; subtitle: string; minSeeders: string; sort: string };
  movie: { source: string; quality: string; subSource: string; subLang: string; minSeeders: string; sort: string };
  audio: { source: string; kind: string; audioQuality: string; genre: string; sort: string };
  asmr: { lrcOnly: string; duration: string; sort: string; treePreset: string };
  streaming: { tracks: string; codec: string; audio: string; proxyPolicy: string };
  cloud: { validity: string; passcode: string; sort: string };
}

export const DEFAULT_STAGE_FILTERS: StageFilterValues = {
  wall: { updates: '全部番剧', sort: '播出顺序' },
  anime: { resolution: '全部规格', subtitle: '全部字幕', minSeeders: '不限', sort: '做种数优先' },
  movie: { source: 'all', quality: '全部画质', subSource: 'all', subLang: '简英双语优先', minSeeders: '不限', sort: '相关度' },
  audio: { source: 'all', kind: 'album', audioQuality: '全部音质', genre: '全部风格', sort: '来源推荐' },
  asmr: { lrcOnly: '全部作品', duration: '不限时长', sort: '销量 / 热度优先', treePreset: 'FLAC + LRC' },
  streaming: { tracks: '全部轨道', codec: 'HEVC (H.265)', audio: '最高音质 (Opus / Hi-Res)', proxyPolicy: '跟随全局代理' },
  cloud: { validity: '全部状态', passcode: '不限提取码', sort: '来源推荐' },
};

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
  cloud_search_endpoint: 'https://pan.dr7786.top',
  cloud_github_mirror: '',
  cloud_auto_sniff: true,
};

interface ToastState {
  id: number;
  message: string;
  level: 'info' | 'success' | 'warn' | 'error';
  visible: boolean;
}

type SearchableStage = 'anime' | 'movie' | 'audio' | 'asmr';

interface AppState {
  backendOnline: boolean;
  wsConnected: boolean;

  activeStage: StageKey;
  audioBranch: 'albums' | 'asmr';

  /** 按便签页独立记忆搜索词，彻底避免跨页串味 */
  stageInputs: Record<SearchableStage, string>;
  stageSubmittedQueries: Record<SearchableStage, string>;
  stageSearchNonces: Record<SearchableStage, number>;
  sniffResult: SniffResponse | null;
  pendingStreamUrl: string | null;
  pendingCloudShare: { url: string; passcode?: string } | null;

  themePref: ThemePreference;
  resolvedTheme: 'light' | 'dark';
  accent: AccentName;

  stageFilters: StageFilterValues;

  tasks: DownloadTask[];
  taskSummary: TaskSummary;
  dockExpanded: boolean;

  rssList: RssSubscription[];
  rssIntervalMinutes: number;
  rssCollapsed: boolean;

  settings: AppSettings;
  systemProxyAddress: string | null;
  setSystemProxyAddress: (address: string) => void;
  engines: EngineStatus[];

  settingsDialogOpen: boolean;
  settingsInitialTab: 'general' | 'engines' | 'integrations' | 'cloud';
  asmrDialogWorkId: string | null;
  asmrDialogFallbackTitle: string | null;
  rssAddDialogOpen: boolean;
  torrentDialogOpen: boolean;
  torrentDialogInitialInput: string;
  clipboardGrabNonce: number;

  toast: ToastState;

  setWsConnected: (connected: boolean) => void;
  setActiveStage: (stage: StageKey) => void;
  setAudioBranch: (branch: 'albums' | 'asmr') => void;
  setStageInput: (stage: SearchableStage, q: string) => void;
  submitStageSearch: (stage: SearchableStage, q: string) => void;
  setSniffResult: (res: SniffResponse | null) => void;
  setPendingStreamUrl: (url: string | null) => void;
  setPendingCloudShare: (share: { url: string; passcode?: string } | null) => void;

  setThemePref: (pref: ThemePreference, persist?: boolean) => void;
  quickToggleTheme: () => void;
  setAccent: (accent: AccentName, persist?: boolean) => void;
  syncSystemTheme: () => void;

  setStageFilter: <K extends FilterStageKey>(stage: K, values: StageFilterValues[K]) => void;
  resetStageFilter: (stage: FilterStageKey) => void;

  applyTasksSnapshot: (tasks: DownloadTask[], summary: TaskSummary) => void;
  upsertTask: (task: DownloadTask, summary: TaskSummary) => void;
  removeTaskFromState: (taskId: string, summary: TaskSummary) => void;
  setDockExpanded: (expanded: boolean) => void;
  enqueueTask: (req: CreateTaskRequest) => Promise<DownloadTask | null>;
  pauseTask: (id: string) => Promise<void>;
  resumeTask: (id: string) => Promise<void>;
  retryTask: (id: string) => Promise<void>;
  deleteTask: (id: string) => Promise<void>;
  pauseAllTasks: () => Promise<void>;
  resumeAllTasks: () => Promise<void>;
  clearCompletedTasks: () => Promise<void>;
  clearInactiveTasks: (deleteFiles: boolean) => Promise<void>;

  loadInitialData: (signal: AbortSignal) => Promise<void>;
  refreshRss: () => Promise<void>;
  toggleRssCollapsed: () => void;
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
  importEngineBinary: (
    name: string,
    executablePath: string,
    launchAfterImport?: boolean,
  ) => Promise<{ ok: boolean; message: string }>;

  openSettingsDialog: (tab?: 'general' | 'engines' | 'integrations' | 'cloud') => void;
  setSettingsDialogOpen: (open: boolean) => void;
  openAsmrDialog: (workId: string, fallbackTitle?: string) => void;
  closeAsmrDialog: () => void;
  setRssAddDialogOpen: (open: boolean) => void;
  openTorrentDialog: (initialInput?: string) => void;
  closeTorrentDialog: () => void;
  triggerClipboardGrab: () => void;
  toggleClipboardSniff: () => Promise<void>;

  showToast: (message: string, level?: ToastState['level']) => void;
  hideToast: () => void;
}

let toastTimer: number | undefined;
let toastSeq = 0;

export const useAppStore = create<AppState>((set, get) => ({
  backendOnline: false,
  wsConnected: false,

  activeStage: 'anime',
  audioBranch: 'albums',

  stageInputs: { anime: '', movie: '', audio: '', asmr: '' },
  stageSubmittedQueries: { anime: '', movie: '', audio: '', asmr: '' },
  stageSearchNonces: { anime: 0, movie: 0, audio: 0, asmr: 0 },
  sniffResult: null,
  pendingStreamUrl: null,
  pendingCloudShare: null,

  themePref: DEFAULT_SETTINGS.theme,
  resolvedTheme: resolveTheme(DEFAULT_SETTINGS.theme),
  accent: DEFAULT_SETTINGS.accent,

  stageFilters: structuredClone(DEFAULT_STAGE_FILTERS),

  tasks: [],
  taskSummary: {
    active_count: 0,
    total_speed_bps: 0,
    total_speed_text: '0 B/s',
    free_disk_bytes: 0,
    free_disk_text: '--',
  },
  dockExpanded: false,

  rssList: [],
  rssIntervalMinutes: 30,
  rssCollapsed: false,

  settings: DEFAULT_SETTINGS,
  systemProxyAddress: null,
  setSystemProxyAddress: (address) => {
    const { systemProxyAddress, settings } = get();
    if (systemProxyAddress === address) return;
    set({ systemProxyAddress: address });
    if (systemProxyAddress !== null && settings.proxy_enabled && settings.proxy_follow_system) clearAllViewCache();
  },
  engines: [],

  settingsDialogOpen: false,
  settingsInitialTab: 'general',
  asmrDialogWorkId: null,
  asmrDialogFallbackTitle: null,
  rssAddDialogOpen: false,
  torrentDialogOpen: false,
  torrentDialogInitialInput: '',
  clipboardGrabNonce: 0,

  toast: { id: 0, message: '', level: 'info', visible: false },

  setWsConnected: (connected) => set({ wsConnected: connected }),
  setActiveStage: (stage) => set({ activeStage: stage, sniffResult: null }),
  setAudioBranch: (branch) => set({ audioBranch: branch }),

  setStageInput: (stage, q) =>
    set((s) => ({
      stageInputs: { ...s.stageInputs, [stage]: q },
      sniffResult: null,
    })),

  submitStageSearch: (stage, q) =>
    set((s) => ({
      stageInputs: { ...s.stageInputs, [stage]: q },
      stageSubmittedQueries: { ...s.stageSubmittedQueries, [stage]: q.trim() },
      stageSearchNonces: { ...s.stageSearchNonces, [stage]: s.stageSearchNonces[stage] + 1 },
    })),

  setSniffResult: (res) => set({ sniffResult: res }),
  setPendingStreamUrl: (url) => set({ pendingStreamUrl: url }),
  setPendingCloudShare: (share) => set({ pendingCloudShare: share }),

  setThemePref: (pref, persist = true) => {
    const resolved = applyThemePreference(pref);
    const nextSettings = { ...get().settings, theme: pref };
    set({ themePref: pref, resolvedTheme: resolved, settings: nextSettings });
    if (persist && get().backendOnline) {
      api.saveSettings({ theme: pref }).catch(() => {});
    }
  },

  quickToggleTheme: () => {
    const nextPref = computeQuickTogglePreference(get().themePref);
    get().setThemePref(nextPref, true);
  },

  setAccent: (accent, persist = true) => {
    applyAccentPreference(accent);
    const nextSettings = { ...get().settings, accent };
    set({ accent, settings: nextSettings });
    if (persist && get().backendOnline) {
      api.saveSettings({ accent }).catch(() => {});
    }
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

  applyTasksSnapshot: (tasks, summary) => set({ tasks, taskSummary: summary }),

  upsertTask: (task, summary) =>
    set((s) => {
      const idx = s.tasks.findIndex((t) => t.id === task.id);
      const next = idx >= 0 ? s.tasks.map((t) => (t.id === task.id ? task : t)) : [task, ...s.tasks];
      return { tasks: next, taskSummary: summary };
    }),

  removeTaskFromState: (taskId, summary) =>
    set((s) => ({
      tasks: s.tasks.filter((t) => t.id !== taskId),
      taskSummary: summary,
    })),

  setDockExpanded: (expanded) => set({ dockExpanded: expanded }),

  enqueueTask: async (req) => {
    try {
      const created = await api.createTask(req);
      set((s) => ({
        tasks: [created, ...s.tasks.filter((t) => t.id !== created.id)],
      }));
      get().showToast(`已加入底部传输坞：${created.title}`, 'success');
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
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '暂停失败', 'error');
    }
  },

  resumeTask: async (id) => {
    try {
      const updated = await api.resumeTask(id);
      set((s) => ({ tasks: s.tasks.map((t) => (t.id === id ? updated : t)) }));
      get().showToast(`已恢复：${updated.title}`);
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '恢复失败', 'error');
    }
  },

  retryTask: async (id) => {
    try {
      const updated = await api.retryTask(id);
      set((s) => ({ tasks: s.tasks.map((t) => (t.id === id ? updated : t)) }));
      get().showToast(`已重新入队：${updated.title}`);
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '重试失败', 'error');
    }
  },

  deleteTask: async (id) => {
    try {
      await api.deleteTask(id);
      set((s) => ({ tasks: s.tasks.filter((t) => t.id !== id) }));
      get().showToast('已移除下载任务');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '删除失败', 'error');
    }
  },

  pauseAllTasks: async () => {
    try {
      const res = await api.pauseAllTasks();
      get().showToast(res.affected > 0 ? `已暂停 ${res.affected} 项活动传输` : '当前没有进行中的传输任务');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '全部暂停失败', 'error');
    }
  },

  resumeAllTasks: async () => {
    try {
      const res = await api.resumeAllTasks();
      get().showToast(res.affected > 0 ? `已恢复 ${res.affected} 项已暂停任务` : '当前没有已暂停的任务');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '全部恢复失败', 'error');
    }
  },

  clearCompletedTasks: async () => {
    try {
      const res = await api.clearCompletedTasks();
      set((s) => ({
        tasks: s.tasks.filter((t) => t.status !== 'completed' && t.status !== 'cancelled'),
      }));
      get().showToast(res.removed > 0 ? `已清理 ${res.removed} 条已完成记录` : '没有可清理的已完成任务');
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '清理已完成任务失败', 'error');
    }
  },

  clearInactiveTasks: async (deleteFiles) => {
    try {
      const res = await api.clearInactiveTasks(deleteFiles);
      const activeSet = new Set(['downloading', 'resolving', 'postprocessing']);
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
      const settings = await api.getSettings(signal);
      signal.throwIfAborted();
      const resolved = applyThemePreference(settings.theme);
      applyAccentPreference(settings.accent);
      set({
        backendOnline: true, settings, themePref: settings.theme, resolvedTheme: resolved, accent: settings.accent,
      });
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
      set({ rssList: rssRes.items, rssIntervalMinutes: rssRes.interval_minutes });
    } catch {
      // 静默
    }
  },

  toggleRssCollapsed: () => set((s) => ({ rssCollapsed: !s.rssCollapsed })),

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
      const saved = await api.saveSettings(next);
      const resolved = applyThemePreference(saved.theme);
      applyAccentPreference(saved.accent);
      set({ settings: saved, themePref: saved.theme, resolvedTheme: resolved, accent: saved.accent });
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
    try {
      const saved = await api.saveSettings({
        proxy_enabled: !settings.proxy_enabled,
        proxy_follow_system: settings.proxy_follow_system || !settings.proxy_url.trim(),
      });
      set((s) => ({ settings: { ...s.settings, proxy_enabled: saved.proxy_enabled, proxy_follow_system: saved.proxy_follow_system } }));
      get().showToast(
        saved.proxy_enabled ? (saved.proxy_follow_system ? '已切换为跟随系统代理' : '已启用手动代理') : '已切换为直连模式',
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

  openSettingsDialog: (tab = 'general') => set({ settingsDialogOpen: true, settingsInitialTab: tab }),
  setSettingsDialogOpen: (open) => set({ settingsDialogOpen: open }),

  openAsmrDialog: (workId, fallbackTitle) =>
    set({ asmrDialogWorkId: workId, asmrDialogFallbackTitle: fallbackTitle ?? null }),

  closeAsmrDialog: () => set({ asmrDialogWorkId: null, asmrDialogFallbackTitle: null }),

  setRssAddDialogOpen: (open) => set({ rssAddDialogOpen: open }),

  openTorrentDialog: (initialInput = '') =>
    set({ torrentDialogOpen: true, torrentDialogInitialInput: initialInput }),

  closeTorrentDialog: () => set({ torrentDialogOpen: false, torrentDialogInitialInput: '' }),

  triggerClipboardGrab: () => set((s) => ({ clipboardGrabNonce: s.clipboardGrabNonce + 1 })),

  toggleClipboardSniff: async () => {
    const cur = get().settings;
    const next = { ...cur, clipboard_sniff_enabled: !cur.clipboard_sniff_enabled };
    set({ settings: next });
    const ok = await get().saveSettings(next);
    if (ok) {
      get().showToast(
        next.clipboard_sniff_enabled ? '已开启剪贴板自动抓取' : '已关闭剪贴板自动抓取',
        'info',
      );
    }
  },

  showToast: (message, level = 'info') => {
    const id = ++toastSeq;
    set({ toast: { id, message, level, visible: true } });
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      set((s) => (s.toast.id === id ? { toast: { ...s.toast, visible: false } } : s));
    }, 2800);
  },

  hideToast: () => set((s) => ({ toast: { ...s.toast, visible: false } })),
}));

/** 计算某页面当前激活的非默认筛选数量 */
export function countActiveStageFilters(stage: FilterStageKey, values: StageFilterValues): number {
  const cur = values[stage] as Record<string, string>;
  const def = DEFAULT_STAGE_FILTERS[stage] as Record<string, string>;
  return Object.keys(def).filter((k) => cur[k] !== def[k]).length;
}
