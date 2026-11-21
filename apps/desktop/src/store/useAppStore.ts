import { create } from 'zustand';
import { api } from '@/api/client';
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
export type FilterStageKey = 'anime' | 'movie' | 'audio' | 'asmr' | 'streaming';

export interface StageFilterValues {
  anime: { resolution: string; subtitle: string; sort: string };
  movie: { quality: string; subLang: string; minSeeders: string };
  audio: { audioQuality: string; genre: string; extra: string };
  asmr: { lrcOnly: string; treePreset: string; sort: string };
  streaming: { codec: string; audio: string; proxyPolicy: string };
}

export const DEFAULT_STAGE_FILTERS: StageFilterValues = {
  anime: { resolution: '全部规格', subtitle: '全部字幕', sort: '做种数优先' },
  movie: { quality: '全部画质', subLang: '简英双语优先', minSeeders: '不限' },
  audio: { audioQuality: '全部音质', genre: '全部类别', extra: '不限' },
  asmr: { lrcOnly: '全部作品', treePreset: '仅 FLAC + LRC（跳过 WAV）', sort: '销量 / 热度优先' },
  streaming: { codec: 'HEVC (H.265) 优先', audio: '杜比全景声 / Hi-Res 优先', proxyPolicy: '按站点规则自动分流' },
};

export const DEFAULT_SETTINGS: AppSettings = {
  theme: readStoredThemePreference(),
  accent: readStoredAccentPreference(),
  proxy_enabled: true,
  proxy_url: 'http://127.0.0.1:7897',
  download_dir: 'Downloads',
  max_concurrent_tasks: 3,
  clipboard_sniff_enabled: true,
  bt_engine: 'aria2',
  aria2_rpc_url: 'http://127.0.0.1:6800/jsonrpc',
  aria2_rpc_secret: '',
  qbit_url: 'http://127.0.0.1:8080',
  qbit_username: '',
  qbit_password: '',
  slskd_url: 'http://127.0.0.1:5030',
  slskd_api_key: '',
  tmdb_api_key: '',
  bilibili_cookie: '',
  subhd_cookie: '',
  rss_interval_minutes: 30,
};

interface ToastState {
  id: number;
  message: string;
  level: 'info' | 'success' | 'warn' | 'error';
  visible: boolean;
}

type SearchableStage = 'anime' | 'movie' | 'audio';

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
  engines: EngineStatus[];

  settingsDialogOpen: boolean;
  settingsInitialTab: 'general' | 'engines' | 'integrations';
  asmrDialogWorkId: string | null;
  asmrDialogFallbackTitle: string | null;
  rssAddDialogOpen: boolean;

  toast: ToastState;

  setBackendOnline: (online: boolean) => void;
  setWsConnected: (connected: boolean) => void;
  setActiveStage: (stage: StageKey) => void;
  setAudioBranch: (branch: 'albums' | 'asmr') => void;
  setStageInput: (stage: SearchableStage, q: string) => void;
  submitStageSearch: (stage: SearchableStage, q: string) => void;
  setSniffResult: (res: SniffResponse | null) => void;
  setPendingStreamUrl: (url: string | null) => void;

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

  loadInitialData: () => Promise<void>;
  refreshRss: () => Promise<void>;
  toggleRssCollapsed: () => void;
  toggleRssEnabled: (id: string, enabled: boolean) => Promise<void>;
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

  openSettingsDialog: (tab?: 'general' | 'engines' | 'integrations') => void;
  setSettingsDialogOpen: (open: boolean) => void;
  openAsmrDialog: (workId: string, fallbackTitle?: string) => void;
  closeAsmrDialog: () => void;
  setRssAddDialogOpen: (open: boolean) => void;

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

  stageInputs: { anime: '', movie: '', audio: '' },
  stageSubmittedQueries: { anime: '', movie: '', audio: '' },
  stageSearchNonces: { anime: 0, movie: 0, audio: 0 },
  sniffResult: null,
  pendingStreamUrl: null,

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
  engines: [],

  settingsDialogOpen: false,
  settingsInitialTab: 'general',
  asmrDialogWorkId: null,
  asmrDialogFallbackTitle: null,
  rssAddDialogOpen: false,

  toast: { id: 0, message: '', level: 'info', visible: false },

  setBackendOnline: (online) => set({ backendOnline: online }),
  setWsConnected: (connected) => set({ wsConnected: connected }),
  setActiveStage: (stage) => set({ activeStage: stage, sniffResult: null }),
  setAudioBranch: (branch) => set({ audioBranch: branch }),

  setStageInput: (stage, q) =>
    set((s) => ({
      stageInputs: { ...s.stageInputs, [stage]: q },
    })),

  submitStageSearch: (stage, q) =>
    set((s) => ({
      stageInputs: { ...s.stageInputs, [stage]: q },
      stageSubmittedQueries: { ...s.stageSubmittedQueries, [stage]: q.trim() },
      stageSearchNonces: { ...s.stageSearchNonces, [stage]: s.stageSearchNonces[stage] + 1 },
    })),

  setSniffResult: (res) => set({ sniffResult: res }),
  setPendingStreamUrl: (url) => set({ pendingStreamUrl: url }),

  setThemePref: (pref, persist = true) => {
    const resolved = applyThemePreference(pref);
    const nextSettings = { ...get().settings, theme: pref };
    set({ themePref: pref, resolvedTheme: resolved, settings: nextSettings });
    if (persist && get().backendOnline) {
      api.saveSettings(nextSettings).catch(() => {});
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
      api.saveSettings(nextSettings).catch(() => {});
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

  loadInitialData: async () => {
    try {
      const [health, settings, tasksRes, rssRes, enginesRes] = await Promise.all([
        api.health(),
        api.getSettings(),
        api.listTasks(),
        api.listRss(),
        api.listEngines(),
      ]);

      const resolved = applyThemePreference(settings.theme);
      applyAccentPreference(settings.accent);

      set({
        backendOnline: health.status === 'ok',
        settings,
        themePref: settings.theme,
        resolvedTheme: resolved,
        accent: settings.accent,
        tasks: tasksRes.tasks,
        taskSummary: tasksRes.summary,
        rssList: rssRes.items,
        rssIntervalMinutes: rssRes.interval_minutes,
        engines: enginesRes.engines,
      });
    } catch {
      set({ backendOnline: false });
    }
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
    const resolved = applyThemePreference(next.theme);
    applyAccentPreference(next.accent);
    set({ settings: next, themePref: next.theme, resolvedTheme: resolved, accent: next.accent });
    try {
      const saved = await api.saveSettings(next);
      set({ settings: saved });
      get().showToast('设置已保存至本地数据库', 'success');
      return true;
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '保存设置失败', 'error');
      return false;
    }
  },

  toggleProxyQuick: async () => {
    const cur = get().settings;
    const next: AppSettings = { ...cur, proxy_enabled: !cur.proxy_enabled };
    set({ settings: next });
    try {
      await api.saveSettings(next);
      get().showToast(
        next.proxy_enabled ? `已开启本地代理 (${next.proxy_url})` : '已切换为直连模式',
        'info',
      );
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : '切换代理失败', 'error');
    }
  },

  refreshEngines: async () => {
    try {
      const res = await api.listEngines();
      set({ engines: res.engines });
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
