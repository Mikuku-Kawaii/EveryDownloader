import { useEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  FileCode2,
  FolderOpen,
  FolderSearch,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Terminal,
  Trash2,
  Upload,
  Wand2,
  X,
} from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type {
  AccentName,
  AppSettings,
  AutoConfigAction,
  CacheStatsResponse,
  EngineStatus,
  ThemePreference,
} from '@/types/api';
import { attachDialogLightDismissFallback } from '@/utils/dialogFallback';
import { getSystemTheme } from '@/utils/theme';
import { clearAllViewCache } from '@/utils/viewCache';

const ACCENT_SWATCHES: Array<{ key: AccentName; title: string; color: string }> = [
  { key: 'mono', title: 'Mono 极简中性', color: '#18181b' },
  { key: 'cobalt', title: 'Cobalt 钴蓝', color: '#2158c5' },
  { key: 'emerald', title: 'Emerald 祖母绿', color: '#146c4b' },
  { key: 'amber', title: 'Amber 琥珀', color: '#d99b26' },
  { key: 'violet', title: 'Violet 紫罗兰', color: '#6d3ca6' },
  { key: 'crimson', title: 'Crimson 绯红', color: '#a62b49' },
  { key: 'slate', title: 'Slate 石板灰', color: '#465a70' },
];

const CORE_ENGINE_NAMES = ['aria2c', 'yt-dlp', 'BBDown', 'ffmpeg'];

const STATUS_BADGE_MAP: Record<AutoConfigAction['status'], { cls: string; text: string }> = {
  applied: { cls: 'info', text: '已应用' },
  ok: { cls: 'success', text: '正常' },
  skipped: { cls: '', text: '跳过' },
  warn: { cls: 'warn', text: '需处理' },
};

export function SettingsDialog() {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const open = useAppStore((s) => s.settingsDialogOpen);
  const initialTab = useAppStore((s) => s.settingsInitialTab);
  const setOpen = useAppStore((s) => s.setSettingsDialogOpen);
  const settings = useAppStore((s) => s.settings);
  const saveSettings = useAppStore((s) => s.saveSettings);
  const setThemePref = useAppStore((s) => s.setThemePref);
  const setAccent = useAppStore((s) => s.setAccent);
  const engines = useAppStore((s) => s.engines);
  const refreshEngines = useAppStore((s) => s.refreshEngines);
  const checkEngineUpdates = useAppStore((s) => s.checkEngineUpdates);
  const updateEngine = useAppStore((s) => s.updateEngine);
  const installAllEngines = useAppStore((s) => s.installAllEngines);
  const configureEngine = useAppStore((s) => s.configureEngine);
  const autoConfigure = useAppStore((s) => s.autoConfigure);
  const systemOpen = useAppStore((s) => s.systemOpen);
  const systemPick = useAppStore((s) => s.systemPick);
  const importEngineBinary = useAppStore((s) => s.importEngineBinary);
  const showToast = useAppStore((s) => s.showToast);

  const [tab, setTab] = useState<'general' | 'engines' | 'integrations'>('general');
  const [draft, setDraft] = useState<AppSettings>(settings);
  const [checking, setChecking] = useState(false);
  const [installingAll, setInstallingAll] = useState(false);
  const [autoConfiguring, setAutoConfiguring] = useState(false);
  const [autoReport, setAutoReport] = useState<AutoConfigAction[]>([]);
  const [cacheStats, setCacheStats] = useState<CacheStatsResponse | null>(null);
  const [clearingCache, setClearingCache] = useState(false);
  const [updatingName, setUpdatingName] = useState<string | null>(null);
  const [importingName, setImportingName] = useState<string | null>(null);
  const [expandedEngine, setExpandedEngine] = useState<string | null>(null);
  const [configuringName, setConfiguringName] = useState<string | null>(null);
  const [engineFeedback, setEngineFeedback] = useState<Record<string, { ok: boolean; text: string }>>({});

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    return attachDialogLightDismissFallback(dlg);
  }, []);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open) {
      setTab(initialTab);
      setExpandedEngine(null);
      setEngineFeedback({});
      setAutoReport([]);
      void refreshEngines();
      void api
        .cacheStats()
        .then(setCacheStats)
        .catch(() => setCacheStats(null));
      if (!dlg.open) {
        dlg.showModal();
        dlg.focus({ preventScroll: true });
      }
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open, initialTab, refreshEngines]);

  useEffect(() => {
    if (open) {
      setDraft(settings);
    }
  }, [open, settings]);

  const sysThemeLabel = getSystemTheme() === 'dark' ? '暗色' : '亮色';

  const handleThemeSelect = (pref: ThemePreference) => {
    setDraft((prev) => ({ ...prev, theme: pref }));
    setThemePref(pref, false);
  };

  const handleAccentSelect = (accent: AccentName) => {
    setDraft((prev) => ({ ...prev, accent }));
    setAccent(accent, false);
  };

  const handleSave = async () => {
    const ok = await saveSettings(draft);
    if (ok) setOpen(false);
  };

  const handleClearCache = async () => {
    setClearingCache(true);
    try {
      clearAllViewCache();
      const res = await api.clearCache();
      showToast(res.message || '本地封面与列表缓存已清理', 'success');
      const nextStats = await api.cacheStats().catch(() => null);
      setCacheStats(nextStats);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '清理缓存失败', 'error');
    } finally {
      setClearingCache(false);
    }
  };

  const handleAutoConfigure = async (opts?: {
    detectProxy?: boolean;
    startLocalServices?: boolean;
    installMissingEngines?: boolean;
  }) => {
    setAutoConfiguring(true);
    try {
      const res = await autoConfigure(opts);
      if (res) {
        setDraft(res.settings);
        setAutoReport(res.actions);
      }
    } finally {
      setAutoConfiguring(false);
    }
  };

  const handlePickDownloadDir = async () => {
    const picked = await systemPick({
      mode: 'directory',
      title: '选择下载归档根目录',
      initialDir: draft.download_dir || null,
    });
    if (picked) {
      setDraft((prev) => ({ ...prev, download_dir: picked }));
    }
  };

  const handlePickAndImportEngine = async (eng: EngineStatus) => {
    setImportingName(eng.name);
    try {
      const picked = await systemPick({
        mode: 'executable',
        title: `选择本机 ${eng.display_name} 可执行文件 (.exe)`,
      });
      if (!picked) return;
      const res = await importEngineBinary(eng.name, picked, true);
      setEngineFeedback((prev) => ({
        ...prev,
        [eng.name]: { ok: res.ok, text: res.message },
      }));
    } finally {
      setImportingName(null);
    }
  };

  const handleCheckUpdates = async () => {
    setChecking(true);
    try {
      await checkEngineUpdates();
    } finally {
      setChecking(false);
    }
  };

  const handleInstallAll = async () => {
    setInstallingAll(true);
    try {
      await installAllEngines();
    } finally {
      setInstallingAll(false);
    }
  };

  const handleUpdateOne = async (name: string) => {
    setUpdatingName(name);
    try {
      await updateEngine(name);
    } finally {
      setUpdatingName(null);
    }
  };

  const handleConfigureOne = async (eng: EngineStatus, setAsDefaultBt = false) => {
    setConfiguringName(eng.name);
    try {
      let patch: Partial<AppSettings> = {};
      if (eng.name === 'aria2c') {
        patch = {
          aria2_rpc_url: draft.aria2_rpc_url,
          aria2_rpc_secret: draft.aria2_rpc_secret,
        };
      } else if (eng.name === 'qBittorrent') {
        patch = {
          qbit_url: draft.qbit_url,
          qbit_username: draft.qbit_username,
          qbit_password: draft.qbit_password,
        };
      } else if (eng.name === 'slskd') {
        patch = {
          slskd_url: draft.slskd_url,
          slskd_api_key: draft.slskd_api_key,
        };
      } else if (eng.name === 'BBDown') {
        patch = {
          bilibili_cookie: draft.bilibili_cookie,
        };
      }

      const res = await configureEngine(eng.name, patch, {
        setAsDefaultBt,
        testConnection: true,
      });
      setEngineFeedback((prev) => ({
        ...prev,
        [eng.name]: { ok: res.connected, text: res.message },
      }));
      if (setAsDefaultBt && res.ok) {
        setDraft((p) => ({ ...p, bt_engine: eng.name === 'qBittorrent' ? 'qbit' : 'aria2' }));
      }
    } finally {
      setConfiguringName(null);
    }
  };

  const installedCount = engines.filter((e) => e.installed).length;
  const missingCoreCount = engines.filter(
    (e) => CORE_ENGINE_NAMES.includes(e.name) && !e.installed,
  ).length;

  return (
    <dialog
      ref={dialogRef}
      tabIndex={-1}
      className="ml-dialog"
      {...({ closedby: 'any' } as Record<string, unknown>)}
      aria-labelledby="settingsDialogTitle"
      onClose={() => {
        if (open) setOpen(false);
      }}
    >
      <div className="ml-dialog-head">
        <strong id="settingsDialogTitle" style={{ fontSize: 15 }}>
          设置与核心引擎中心
        </strong>
        <button
          type="button"
          className="icon-btn-30"
          aria-label="关闭设置弹窗"
          onClick={() => setOpen(false)}
        >
          <X />
        </button>
      </div>

      <div className="ml-dialog-body">
        <div className="settings-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'general'}
            className="pill-btn"
            aria-pressed={tab === 'general'}
            onClick={() => setTab('general')}
          >
            外观与网络
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'engines'}
            className="pill-btn"
            aria-pressed={tab === 'engines'}
            onClick={() => setTab('engines')}
          >
            核心引擎池 ({installedCount}/{engines.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'integrations'}
            className="pill-btn"
            aria-pressed={tab === 'integrations'}
            onClick={() => setTab('integrations')}
          >
            元数据与站点凭证
          </button>
        </div>

        {/* 跨页签常驻：一键自动配置 + 快速打开本地文件/目录 */}
        <div className="quick-setup-bar">
          <div className="quick-setup-top">
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2, flex: '1 1 220px', minWidth: 0 }}>
              <strong style={{ fontSize: 13 }}>一键环境配置与本机快捷打开</strong>
              <span style={{ fontSize: 11.5, color: 'var(--ed-text-muted)' }}>
                自动探测本机代理、校验下载目录、扫描并拉起本地下载内核
              </span>
            </div>
            <div className="quick-setup-actions">
              <button
                type="button"
                className="ml-button primary sm"
                disabled={autoConfiguring || installingAll}
                onClick={() => void handleAutoConfigure({ detectProxy: true, startLocalServices: true })}
              >
                <Wand2 className={autoConfiguring ? 'spin' : ''} />
                <span>{autoConfiguring ? '一键配置中…' : '一键自动配置'}</span>
              </button>
              <button
                type="button"
                className="ml-button sm"
                title="在资源管理器中打开下载目录"
                onClick={() => void systemOpen('download_dir')}
              >
                <FolderOpen />
                <span>下载目录</span>
              </button>
              <button
                type="button"
                className="ml-button sm"
                title="在资源管理器中打开核心引擎目录"
                onClick={() => void systemOpen('bin_dir')}
              >
                <FolderOpen />
                <span>引擎目录</span>
              </button>
              <button
                type="button"
                className="ml-button sm"
                title="导出并请求系统默认程序打开本地 settings.json 配置文件"
                onClick={() => void systemOpen('config_file')}
              >
                <FileCode2 />
                <span>配置文件</span>
              </button>
            </div>
          </div>

          {autoReport.length > 0 && (
            <div className="auto-config-report">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--ed-text-secondary)' }}>
                  本次一键配置检测明细
                </span>
                <button
                  type="button"
                  className="ml-button ghost sm"
                  style={{ height: 22, padding: '0 6px', fontSize: 11 }}
                  onClick={() => setAutoReport([])}
                >
                  收起
                </button>
              </div>
              {autoReport.map((item) => {
                const badge = STATUS_BADGE_MAP[item.status] ?? STATUS_BADGE_MAP.ok;
                return (
                  <div key={`${item.key}-${item.label}`} className="auto-config-row">
                    <span className={`badge ${badge.cls}`}>{badge.text}</span>
                    <strong>{item.label}</strong>
                    <span>{item.detail}</span>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {tab === 'general' && (
          <div className="flat-list">
            <div className="flat-row">
              <div className="flat-row-info">
                <strong>主题外观</strong>
                <small>默认跟随操作系统（当前系统：{sysThemeLabel}），切换即时生效</small>
              </div>
              <div className="segmented-group" role="group" aria-label="主题模式">
                {(
                  [
                    ['system', '跟随系统'],
                    ['light', '亮色'],
                    ['dark', '暗色'],
                  ] as const
                ).map(([val, label]) => (
                  <button
                    key={val}
                    type="button"
                    className="pill-btn"
                    aria-pressed={draft.theme === val}
                    onClick={() => handleThemeSelect(val)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>克制强调色（Accent）</strong>
                <small>仅作用于主操作、进度条与高亮选中态，界面主体保持纯净中性灰</small>
              </div>
              <div className="accent-swatches">
                {ACCENT_SWATCHES.map((s) => (
                  <button
                    key={s.key}
                    type="button"
                    className="swatch"
                    title={s.title}
                    aria-label={s.title}
                    aria-pressed={draft.accent === s.key}
                    style={{ background: s.color }}
                    onClick={() => handleAccentSelect(s.key)}
                  />
                ))}
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>网络代理（HTTP / SOCKS5）</strong>
                <small>抓取 Nyaa / Mikan / YouTube / Bandcamp 与海报封面时自动走代理</small>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 12.5, cursor: 'pointer', whiteSpace: 'nowrap' }}>
                  <input
                    type="checkbox"
                    checked={draft.proxy_enabled}
                    onChange={(e) => setDraft((p) => ({ ...p, proxy_enabled: e.target.checked }))}
                  />
                  启用
                </label>
                <input
                  type="text"
                  value={draft.proxy_url}
                  onChange={(e) => setDraft((p) => ({ ...p, proxy_url: e.target.value }))}
                  style={{ width: 158 }}
                  aria-label="代理地址"
                  placeholder="http://127.0.0.1:7897"
                />
                <button
                  type="button"
                  className="ml-button sm"
                  disabled={autoConfiguring}
                  title="自动扫描本机系统代理及 Clash / v2rayN 常用端口"
                  onClick={() => void handleAutoConfigure({ detectProxy: true, startLocalServices: false })}
                >
                  <Wand2 />
                  <span>探测</span>
                </button>
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>下载归档根目录</strong>
                <small>自动按 Anime / Movies / Audio / Streaming 分类整理</small>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                <input
                  type="text"
                  value={draft.download_dir}
                  onChange={(e) => setDraft((p) => ({ ...p, download_dir: e.target.value }))}
                  style={{ width: 150 }}
                  aria-label="下载归档根目录"
                />
                <button
                  type="button"
                  className="ml-button sm"
                  title="呼起系统文件夹选择对话框"
                  onClick={() => void handlePickDownloadDir()}
                >
                  <FolderSearch />
                  <span>浏览</span>
                </button>
                <button
                  type="button"
                  className="ml-button sm"
                  title="在资源管理器中打开该目录"
                  onClick={() => void systemOpen('download_dir')}
                >
                  <FolderOpen />
                  <span>打开</span>
                </button>
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>并发下载任务数</strong>
                <small>避免 BT 与流媒体并发 IO 争抢磁盘</small>
              </div>
              <input
                type="number"
                min={1}
                max={12}
                value={draft.max_concurrent_tasks}
                onChange={(e) =>
                  setDraft((p) => ({
                    ...p,
                    max_concurrent_tasks: Math.max(1, Math.min(12, Number(e.target.value) || 3)),
                  }))
                }
                style={{ width: 84 }}
                aria-label="最大并发任务数"
              />
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>剪贴板 URL 自动嗅探</strong>
                <small>复制 B站、YouTube、Magnet 或 RJ 号时快速识别</small>
              </div>
              <input
                type="checkbox"
                checked={draft.clipboard_sniff_enabled}
                onChange={(e) => setDraft((p) => ({ ...p, clipboard_sniff_enabled: e.target.checked }))}
                aria-label="启用剪贴板嗅探"
              />
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>本地封面与列表缓存</strong>
                <small>
                  {cacheStats
                    ? `已缓存 ${cacheStats.image_count} 张高清封面（${cacheStats.total_text}）· ${cacheStats.api_entries} 条列表快照，重启软件秒开`
                    : '自动持久化高清封面与搜索结果，减少重复拉取与闪烁'}
                </small>
              </div>
              <button
                type="button"
                className="ml-button sm"
                disabled={clearingCache}
                onClick={() => void handleClearCache()}
              >
                <Trash2 />
                <span>{clearingCache ? '清理中…' : '清理缓存'}</span>
              </button>
            </div>
          </div>
        )}

        {tab === 'engines' && (
          <div style={{ display: 'grid', gap: 12, minWidth: 0 }}>
            <div className="engine-summary-bar">
              <div style={{ display: 'flex', flexDirection: 'column', gap: 2, flex: '1 1 240px', minWidth: 0 }}>
                <strong style={{ fontSize: 13 }}>
                  核心下载引擎池（已就绪 {installedCount} / {engines.length}）
                </strong>
                <span style={{ fontSize: 12, color: 'var(--ed-text-muted)' }}>
                  {missingCoreCount > 0
                    ? `还缺 ${missingCoreCount} 个基础引擎（aria2c / yt-dlp / BBDown / ffmpeg），可一键下载或导入本机程序`
                    : '四大基础下载与混流引擎均已就绪，点击「配置」可启动软件、定位文件或测试连通'}
                </span>
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', flexShrink: 0 }}>
                <button
                  type="button"
                  className="ml-button sm"
                  disabled={checking || installingAll}
                  onClick={() => void handleCheckUpdates()}
                >
                  <RefreshCw className={checking ? 'spin' : ''} />
                  <span>{checking ? '检测中…' : '检测更新'}</span>
                </button>
                <button
                  type="button"
                  className="ml-button primary sm"
                  disabled={installingAll || updatingName !== null}
                  onClick={() => void handleInstallAll()}
                >
                  <Download />
                  <span>
                    {installingAll
                      ? '安装中…'
                      : missingCoreCount > 0
                        ? `一键下载缺失 (${missingCoreCount})`
                        : '一键校验引擎'}
                  </span>
                </button>
              </div>
            </div>

            <div style={{ minWidth: 0 }}>
              {engines.map((eng) => {
                const isExpanded = expandedEngine === eng.name;
                const isBusy = updatingName === eng.name || installingAll || importingName === eng.name;
                const isConfiguring = configuringName === eng.name;
                const feedback = engineFeedback[eng.name];
                const isDefaultBt =
                  (eng.name === 'aria2c' && draft.bt_engine === 'aria2') ||
                  (eng.name === 'qBittorrent' && draft.bt_engine === 'qbit');

                return (
                  <div key={eng.name} className="engine-item">
                    <div className="engine-item-head">
                      <div className="flat-row-info" style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
                          <strong>{eng.display_name}</strong>
                          <span className={`badge dot ${eng.installed ? 'success' : 'warn'}`}>
                            {eng.installed ? eng.version || '已就绪' : '未安装'}
                          </span>
                          {eng.update_available && eng.latest_version && (
                            <span className="badge info">新版本 {eng.latest_version}</span>
                          )}
                          {isDefaultBt && <span className="badge info">默认 BT</span>}
                        </div>
                        <small style={{ overflowWrap: 'anywhere' }}>
                          {eng.role} · {eng.status_text}
                        </small>
                        {eng.path && (
                          <small className="mono engine-path" title={eng.path}>
                            {eng.path}
                          </small>
                        )}
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                        {eng.hot_updatable && (
                          <button
                            type="button"
                            className={`ml-button sm ${!eng.installed || eng.update_available ? 'primary' : 'soft'}`}
                            disabled={isBusy}
                            onClick={() => void handleUpdateOne(eng.name)}
                          >
                            <Download />
                            <span>
                              {updatingName === eng.name
                                ? '安装中…'
                                : !eng.installed
                                  ? '一键下载'
                                  : eng.update_available
                                    ? '更新'
                                    : '重装/校验'}
                            </span>
                          </button>
                        )}

                        <button
                          type="button"
                          className="ml-button sm"
                          onClick={() => setExpandedEngine(isExpanded ? null : eng.name)}
                        >
                          <SlidersHorizontal />
                          <span>配置</span>
                          {isExpanded ? <ChevronUp /> : <ChevronDown />}
                        </button>
                      </div>
                    </div>

                    {isExpanded && (
                      <div className="engine-config-box">
                        {eng.name === 'aria2c' && (
                          <>
                            <div className="engine-config-grid">
                              <label className="ml-field">
                                <span>aria2 JSON-RPC 地址</span>
                                <input
                                  type="text"
                                  value={draft.aria2_rpc_url}
                                  onChange={(e) => setDraft((p) => ({ ...p, aria2_rpc_url: e.target.value }))}
                                  placeholder="http://127.0.0.1:6800/jsonrpc"
                                />
                              </label>
                              <label className="ml-field">
                                <span>RPC 密钥（可选）</span>
                                <input
                                  type="password"
                                  value={draft.aria2_rpc_secret}
                                  onChange={(e) => setDraft((p) => ({ ...p, aria2_rpc_secret: e.target.value }))}
                                  placeholder="留空则无密码"
                                />
                              </label>
                            </div>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                              <div className="engine-quick-ops">
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  title="拉起本地 aria2c 后台 RPC 服务"
                                  onClick={() => void systemOpen('app', 'aria2c')}
                                >
                                  <Play />
                                  <span>启动 RPC</span>
                                </button>
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  disabled={importingName === eng.name}
                                  title="从磁盘选择本机已有 aria2c.exe 并导入"
                                  onClick={() => void handlePickAndImportEngine(eng)}
                                >
                                  <Upload />
                                  <span>选本地 exe</span>
                                </button>
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  title="在资源管理器中定位 aria2c 程序文件"
                                  onClick={() => void systemOpen(eng.installed ? 'engine_file' : 'bin_dir', 'aria2c')}
                                >
                                  <FolderOpen />
                                  <span>定位文件</span>
                                </button>
                              </div>
                              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                                {!isDefaultBt && (
                                  <button
                                    type="button"
                                    className="ml-button sm"
                                    disabled={isConfiguring}
                                    onClick={() => void handleConfigureOne(eng, true)}
                                  >
                                    设为默认 BT
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="ml-button primary sm"
                                  disabled={isConfiguring}
                                  onClick={() => void handleConfigureOne(eng, false)}
                                >
                                  <Check />
                                  <span>{isConfiguring ? '测试中…' : '保存并测试连通'}</span>
                                </button>
                              </div>
                            </div>
                          </>
                        )}

                        {eng.name === 'qBittorrent' && (
                          <>
                            <div className="engine-config-grid">
                              <label className="ml-field">
                                <span>WebUI 地址</span>
                                <input
                                  type="text"
                                  value={draft.qbit_url}
                                  onChange={(e) => setDraft((p) => ({ ...p, qbit_url: e.target.value }))}
                                  placeholder="http://127.0.0.1:8080"
                                />
                              </label>
                              <label className="ml-field">
                                <span>用户名</span>
                                <input
                                  type="text"
                                  value={draft.qbit_username}
                                  onChange={(e) => setDraft((p) => ({ ...p, qbit_username: e.target.value }))}
                                  placeholder="admin"
                                />
                              </label>
                              <label className="ml-field">
                                <span>密码</span>
                                <input
                                  type="password"
                                  value={draft.qbit_password}
                                  onChange={(e) => setDraft((p) => ({ ...p, qbit_password: e.target.value }))}
                                  placeholder="WebUI 密码"
                                />
                              </label>
                            </div>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                              <div className="engine-quick-ops">
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  title="请求系统打开本机已安装的 qBittorrent 客户端"
                                  onClick={() => void systemOpen('app', 'qbittorrent')}
                                >
                                  <Play />
                                  <span>打开软件</span>
                                </button>
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  title="在浏览器中打开 qBittorrent WebUI"
                                  onClick={() => void systemOpen('url', draft.qbit_url || 'http://127.0.0.1:8080')}
                                >
                                  <ExternalLink />
                                  <span>WebUI</span>
                                </button>
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  disabled={importingName === eng.name}
                                  title="手动选择 qbittorrent.exe 并直接启动"
                                  onClick={() => void handlePickAndImportEngine(eng)}
                                >
                                  <Upload />
                                  <span>选择程序</span>
                                </button>
                              </div>
                              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                                {!isDefaultBt && (
                                  <button
                                    type="button"
                                    className="ml-button sm"
                                    disabled={isConfiguring}
                                    onClick={() => void handleConfigureOne(eng, true)}
                                  >
                                    设为默认 BT
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="ml-button primary sm"
                                  disabled={isConfiguring}
                                  onClick={() => void handleConfigureOne(eng, false)}
                                >
                                  <Check />
                                  <span>{isConfiguring ? '测试连接中…' : '保存并测试登录'}</span>
                                </button>
                              </div>
                            </div>
                          </>
                        )}

                        {eng.name === 'slskd' && (
                          <>
                            <div className="engine-config-grid">
                              <label className="ml-field">
                                <span>slskd REST API 地址</span>
                                <input
                                  type="text"
                                  value={draft.slskd_url}
                                  onChange={(e) => setDraft((p) => ({ ...p, slskd_url: e.target.value }))}
                                  placeholder="http://127.0.0.1:5030"
                                />
                              </label>
                              <label className="ml-field">
                                <span>X-API-Key</span>
                                <input
                                  type="password"
                                  value={draft.slskd_api_key}
                                  onChange={(e) => setDraft((p) => ({ ...p, slskd_api_key: e.target.value }))}
                                  placeholder="slskd API Key"
                                />
                              </label>
                            </div>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                              <div className="engine-quick-ops">
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  onClick={() => void systemOpen('app', 'slskd')}
                                >
                                  <Play />
                                  <span>启动 slskd</span>
                                </button>
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  onClick={() => void systemOpen('url', draft.slskd_url || 'http://127.0.0.1:5030')}
                                >
                                  <ExternalLink />
                                  <span>打开 WebUI</span>
                                </button>
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  disabled={importingName === eng.name}
                                  onClick={() => void handlePickAndImportEngine(eng)}
                                >
                                  <Upload />
                                  <span>选本地 exe</span>
                                </button>
                              </div>
                              <button
                                type="button"
                                className="ml-button primary sm"
                                disabled={isConfiguring}
                                onClick={() => void handleConfigureOne(eng, false)}
                              >
                                <Check />
                                <span>{isConfiguring ? '测试中…' : '保存并测试连通'}</span>
                              </button>
                            </div>
                          </>
                        )}

                        {eng.name === 'BBDown' && (
                          <>
                            <label className="ml-field">
                              <span>Bilibili Cookie (SESSDATA) — 解锁 4K / 杜比 / 无水印</span>
                              <input
                                type="password"
                                value={draft.bilibili_cookie}
                                onChange={(e) => setDraft((p) => ({ ...p, bilibili_cookie: e.target.value }))}
                                placeholder="SESSDATA=..."
                              />
                            </label>
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                              <div className="engine-quick-ops">
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  title="打开独立终端运行 BBDown login 扫码登录 B站"
                                  onClick={() => void systemOpen('app', 'bbdown_login')}
                                >
                                  <Terminal />
                                  <span>终端扫码登录</span>
                                </button>
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  disabled={importingName === eng.name}
                                  onClick={() => void handlePickAndImportEngine(eng)}
                                >
                                  <Upload />
                                  <span>选本地 exe</span>
                                </button>
                                <button
                                  type="button"
                                  className="ml-button sm"
                                  onClick={() => void systemOpen(eng.installed ? 'engine_file' : 'bin_dir', 'BBDown')}
                                >
                                  <FolderOpen />
                                  <span>定位文件</span>
                                </button>
                              </div>
                              <button
                                type="button"
                                className="ml-button primary sm"
                                disabled={isConfiguring}
                                onClick={() => void handleConfigureOne(eng, false)}
                              >
                                <Check />
                                <span>{isConfiguring ? '检测中…' : '保存并检测内核'}</span>
                              </button>
                            </div>
                          </>
                        )}

                        {(eng.name === 'yt-dlp' || eng.name === 'ffmpeg') && (
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                            <div className="engine-quick-ops">
                              <button
                                type="button"
                                className="ml-button sm"
                                disabled={importingName === eng.name}
                                onClick={() => void handlePickAndImportEngine(eng)}
                              >
                                <Upload />
                                <span>选本地 exe 导入</span>
                              </button>
                              <button
                                type="button"
                                className="ml-button sm"
                                onClick={() => void systemOpen(eng.installed ? 'engine_file' : 'bin_dir', eng.name)}
                              >
                                <FolderOpen />
                                <span>{eng.installed ? '定位文件' : '打开引擎目录'}</span>
                              </button>
                            </div>
                            <button
                              type="button"
                              className="ml-button sm"
                              disabled={isConfiguring}
                              onClick={() => void handleConfigureOne(eng, false)}
                            >
                              <RefreshCw />
                              <span>{isConfiguring ? '检测中…' : '立即检测可用性'}</span>
                            </button>
                          </div>
                        )}

                        {feedback && (
                          <div
                            style={{
                              fontSize: 12,
                              color: feedback.ok ? 'var(--ed-status-success)' : 'var(--ed-status-warning)',
                            }}
                          >
                            {feedback.text}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {tab === 'integrations' && (
          <div className="flat-list">
            <div className="flat-row">
              <div className="flat-row-info">
                <strong>TMDB API Key（可选）</strong>
                <small>未填时默认使用免 Key IMDb 公开海报；填写后获得中文简介与评分</small>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                <input
                  type="password"
                  value={draft.tmdb_api_key}
                  onChange={(e) => setDraft((p) => ({ ...p, tmdb_api_key: e.target.value }))}
                  style={{ width: 170 }}
                  placeholder="可选填"
                />
                <button
                  type="button"
                  className="ml-button sm"
                  title="打开 TMDB 官方 API 申请页"
                  onClick={() => void systemOpen('url', 'https://www.themoviedb.org/settings/api')}
                >
                  <ExternalLink />
                  <span>去申请</span>
                </button>
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>SubHD Cookie（可选）</strong>
                <small>如遇字幕站限流可粘贴 Cookie，默认自动降级至 Zimuku / OpenSubtitles</small>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                <input
                  type="password"
                  value={draft.subhd_cookie}
                  onChange={(e) => setDraft((p) => ({ ...p, subhd_cookie: e.target.value }))}
                  style={{ width: 170 }}
                  placeholder="可选填"
                />
                <button
                  type="button"
                  className="ml-button sm"
                  title="在浏览器中打开 SubHD 网站"
                  onClick={() => void systemOpen('url', 'https://subhd.tv/')}
                >
                  <ExternalLink />
                  <span>打开站点</span>
                </button>
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>Mikan RSS 自动追番间隔（分钟）</strong>
                <small>后台定时拉取已启用的追番订阅并自动入队新话</small>
              </div>
              <input
                type="number"
                min={5}
                max={720}
                value={draft.rss_interval_minutes}
                onChange={(e) =>
                  setDraft((p) => ({
                    ...p,
                    rss_interval_minutes: Math.max(5, Math.min(720, Number(e.target.value) || 30)),
                  }))
                }
                style={{ width: 96 }}
              />
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>本地配置与数据文件</strong>
                <small>直接请求系统打开配置文件、SQLite 数据目录或引擎目录</small>
              </div>
              <div className="engine-quick-ops">
                <button
                  type="button"
                  className="ml-button sm"
                  onClick={() => void systemOpen('config_file')}
                >
                  <FileCode2 />
                  <span>打开 settings.json</span>
                </button>
                <button
                  type="button"
                  className="ml-button sm"
                  onClick={() => void systemOpen('data_dir')}
                >
                  <FolderOpen />
                  <span>数据目录</span>
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="ml-dialog-footer">
        <span style={{ fontSize: 12, color: 'var(--ed-text-muted)' }}>
          所有偏好与引擎配置仅保存在本地 SQLite
        </span>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="ml-button" onClick={() => setOpen(false)}>
            关闭
          </button>
          <button type="button" className="ml-button primary" onClick={() => void handleSave()}>
            保存偏好
          </button>
        </div>
      </div>
    </dialog>
  );
}
