import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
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
  PlugZap,
  Plus,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Star,
  Terminal,
  Trash2,
  Upload,
  Wand2,
  X,
} from 'lucide-react';
import { api } from '@/api/client';
import { CloudAccountForm } from './CloudAccountForm';
import { SettingsSection } from './SettingsSection';
import { MusicAccounts } from '@/components/MusicAccounts';
import { useAppStore } from '@/store/useAppStore';
import type {
  AccentName,
  AppSettings,
  AutoConfigAction,
  CacheStatsResponse,
  CloudAccountView,
  CloudPlatformInfo,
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

type SettingsTab = 'general' | 'engines' | 'integrations' | 'cloud';

const DEFAULT_CLOUD_SEARCH_ENDPOINT = 'https://pan.dr7786.top';

const GITHUB_MIRROR_PRESETS: Array<{ label: string; value: string }> = [
  { label: '直连', value: '' },
  { label: 'gh-proxy.com', value: 'https://gh-proxy.com' },
  { label: 'ghfast.top', value: 'https://ghfast.top' },
];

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
  const systemProxyAddress = useAppStore((s) => s.systemProxyAddress);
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

  const [tab, setTab] = useState<SettingsTab>('general');
  const [draft, setDraft] = useState<AppSettings>(settings);
  const proxyMode = !draft.proxy_enabled ? 'direct' : draft.proxy_follow_system ? 'system' : 'manual';
  const [checking, setChecking] = useState(false);
  const [installingAll, setInstallingAll] = useState(false);
  const [autoConfiguring, setAutoConfiguring] = useState<'environment' | 'proxy' | null>(null);
  const [autoReport, setAutoReport] = useState<AutoConfigAction[]>([]);
  const [cacheStats, setCacheStats] = useState<CacheStatsResponse | null>(null);
  const [clearingCache, setClearingCache] = useState(false);
  const [updatingName, setUpdatingName] = useState<string | null>(null);
  const [importingName, setImportingName] = useState<string | null>(null);
  const [expandedEngine, setExpandedEngine] = useState<string | null>(null);
  const [configuringName, setConfiguringName] = useState<string | null>(null);
  const [engineFeedback, setEngineFeedback] = useState<Record<string, { ok: boolean; text: string }>>({});

  // 网盘与文析（Wenxi）平台目录与多账号管理状态
  const [cloudPlatforms, setCloudPlatforms] = useState<CloudPlatformInfo[]>([]);
  const [cloudAccounts, setCloudAccounts] = useState<CloudAccountView[]>([]);
  const [cloudLoading, setCloudLoading] = useState(false);
  const [cloudError, setCloudError] = useState('');
  const [accountNotice, setAccountNotice] = useState('');
  const [addAccountOpen, setAddAccountOpen] = useState(false);
  const [newAccPlatform, setNewAccPlatform] = useState('quark');
  const [formRevision, setFormRevision] = useState(0);
  const accountsSectionRef = useRef<HTMLDetailsElement>(null);
  const networkSectionRef = useRef<HTMLDetailsElement>(null);
  const accountFormRef = useRef<HTMLDivElement>(null);
  const addAccountRef = useRef<HTMLButtonElement>(null);
  const [testingAccountId, setTestingAccountId] = useState<string | null>(null);
  const [mutatingAccountId, setMutatingAccountId] = useState<string | null>(null);
  const [accountFeedback, setAccountFeedback] = useState<Record<string, { ok: boolean; text: string }>>({});

  const cloudLoadSequence = useRef(0);
  /** 刷新网盘平台与账号摘要，旧请求不能覆盖修改后的账号列表。 */
  const refreshCloudData = useCallback(async (refresh = false) => {
    const sequence = ++cloudLoadSequence.current;
    setCloudLoading(true);
    setCloudError('');
    try {
      const [platRes, accRes] = await Promise.all([
        api.listCloudPlatforms(refresh),
        api.listCloudAccounts(refresh),
      ]);
      if (sequence !== cloudLoadSequence.current) return;
      const nextPlatforms = platRes.platforms ?? [];
      setCloudPlatforms(nextPlatforms);
      setCloudAccounts(accRes.items ?? []);
      setNewAccPlatform((prev) => {
        const accounts = nextPlatforms.filter((p) => p.supports_accounts !== false);
        return accounts.some((p) => p.key === prev) ? prev : accounts[0]?.key ?? 'quark';
      });
    } catch (err) {
      if (sequence === cloudLoadSequence.current) setCloudError(err instanceof Error ? err.message : '加载网盘平台与账号失败');
    } finally {
      if (sequence === cloudLoadSequence.current) setCloudLoading(false);
    }
  }, []);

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
      setAccountFeedback({});
      setAccountNotice('');
      setAddAccountOpen(false);
      if (!dlg.open) {
        dlg.showModal();
        dlg.focus({ preventScroll: true });
      }
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open, initialTab]);

  useEffect(() => {
    if (!open) return;
    if (tab === 'engines') void refreshEngines();
    if (tab === 'cloud') void refreshCloudData();
    if (tab === 'general') void api.cacheStats().then(setCacheStats).catch(() => {});
  }, [open, tab, refreshCloudData, refreshEngines]);

  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (open && !wasOpenRef.current) {
      setDraft(settings);
    }
    wasOpenRef.current = open;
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
    if (proxyMode === 'manual' && !draft.proxy_url.trim()) {
      setTab('general');
      if (networkSectionRef.current) networkSectionRef.current.open = true;
      requestAnimationFrame(() => dialogRef.current?.querySelector<HTMLInputElement>('#manual-proxy-address')?.focus());
      showToast('请填写手动代理地址，或选择跟随系统', 'warn');
      return;
    }
    const normalizedEndpoint = (draft.cloud_search_endpoint ?? '').trim() || DEFAULT_CLOUD_SEARCH_ENDPOINT;
    const normalizedMirror = (draft.cloud_github_mirror ?? '').trim();
    const ok = await saveSettings({
      ...draft,
      cloud_search_endpoint: normalizedEndpoint,
      cloud_github_mirror: normalizedMirror,
      cloud_auto_sniff: draft.cloud_auto_sniff ?? true,
    });
    if (ok) setOpen(false);
  };

  const handleClearCache = async () => {
    setClearingCache(true);
    try {
      const res = await api.clearCache();
      clearAllViewCache();
      showToast(res.message || '本地封面与列表缓存已清理', 'success');
      const nextStats = await api.cacheStats().catch(() => null);
      setCacheStats(nextStats);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '清理缓存失败', 'error');
    } finally {
      setClearingCache(false);
    }
  };

  const handleAutoConfigure = async (mode: 'environment' | 'proxy') => {
    setAutoConfiguring(mode);
    try {
      const res = await autoConfigure({ detectProxy: true, startLocalServices: mode === 'environment' });
      if (res) {
        // 仅同步自动配置时仍未编辑的偏好，保留其他分类的草稿。
        setDraft((current) => ({
          ...res.settings,
          ...Object.fromEntries(Object.entries(current).filter(([key, value]) => value !== settings[key as keyof AppSettings])),
        }));
        setAutoReport(res.actions);
      }
    } finally {
      setAutoConfiguring(null);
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
      if (res.ok && eng.name === 'qBittorrent') {
        setDraft((p) => ({ ...p, qbit_path: picked }));
      }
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
          ...(draft.qbit_path ? { qbit_path: draft.qbit_path } : {}),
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
      if (res.ok) {
        setDraft((p) => ({
          ...p,
          ...patch,
          ...(setAsDefaultBt ? { bt_engine: eng.name === 'qBittorrent' ? 'qbit' : 'aria2' } : {}),
        }));
      }
    } finally {
      setConfiguringName(null);
    }
  };

  const platformMap = useMemo(
    () => new Map(cloudPlatforms.map((p) => [p.key, p])),
    [cloudPlatforms],
  );

  const selectedPlatform = platformMap.get(newAccPlatform) ?? null;

  /** 按平台顺序分组展示已保存账号，同平台内默认账号置顶 */
  const groupedCloudAccounts = useMemo(() => {
    const orderMap = new Map(cloudPlatforms.map((p, idx) => [p.key, idx]));
    const bucket = new Map<string, CloudAccountView[]>();
    for (const acc of cloudAccounts) {
      const list = bucket.get(acc.platform) ?? [];
      list.push(acc);
      bucket.set(acc.platform, list);
    }
    return Array.from(bucket.entries())
      .sort(([keyA], [keyB]) => (orderMap.get(keyA) ?? 999) - (orderMap.get(keyB) ?? 999))
      .map(([platformKey, items]) => ({
        platformKey,
        platformInfo: platformMap.get(platformKey) ?? null,
        items: [...items].sort((a, b) => Number(b.is_default) - Number(a.is_default)),
      }));
  }, [cloudAccounts, cloudPlatforms, platformMap]);

  function openAccountForm(platform?: string) {
    setAccountNotice('');
    if (platform) setNewAccPlatform(platform);
    if (accountsSectionRef.current) accountsSectionRef.current.open = true;
    setAddAccountOpen(true);
    requestAnimationFrame(() => accountFormRef.current?.querySelector('select')?.focus());
  }

  function closeAccountForm() {
    setAddAccountOpen(false);
    setFormRevision((value) => value + 1);
    addAccountRef.current?.focus();
  }

  /** 测试指定网盘账号的凭证连通性 */
  const handleTestCloudAccount = async (acc: CloudAccountView) => {
    setTestingAccountId(acc.id);
    try {
      const res = await api.testCloudAccount(acc.id);
      const ok = Boolean(res.ok && res.connected);
      const infoSuffix =
        res.account_info && !res.message.includes(res.account_info)
          ? `（${res.account_info}）`
          : '';
      const text = `${res.message || (ok ? '连通成功' : '校验未通过')}${infoSuffix}`;
      setAccountFeedback((prev) => ({ ...prev, [acc.id]: { ok, text } }));
      showToast(text, ok ? 'success' : 'warn');
    } catch (err) {
      const text = err instanceof Error ? err.message : '连通性测试失败';
      setAccountFeedback((prev) => ({ ...prev, [acc.id]: { ok: false, text } }));
      showToast(text, 'error');
    } finally {
      setTestingAccountId(null);
    }
  };

  /** 将指定网盘账号设为对应平台默认账号 */
  const handleSetDefaultCloudAccount = async (acc: CloudAccountView) => {
    setMutatingAccountId(acc.id);
    try {
      await api.updateCloudAccount(acc.id, { is_default: true });
      showToast(`已将「${acc.name}」设为默认账号`, 'success');
      await refreshCloudData();
    } catch (err) {
      showToast(err instanceof Error ? err.message : '设置默认账号失败', 'error');
    } finally {
      setMutatingAccountId(null);
    }
  };

  /** 删除指定网盘账号凭证 */
  const handleDeleteCloudAccount = async (acc: CloudAccountView) => {
    setMutatingAccountId(acc.id);
    try {
      await api.deleteCloudAccount(acc.id);
      setAccountFeedback((prev) => {
        const next = { ...prev };
        delete next[acc.id];
        return next;
      });
      showToast(`已删除账号「${acc.name}」`, 'info');
      await refreshCloudData();
    } catch (err) {
      showToast(err instanceof Error ? err.message : '删除网盘账号失败', 'error');
    } finally {
      setMutatingAccountId(null);
    }
  };

  const cloudSearchEndpoint = draft.cloud_search_endpoint ?? DEFAULT_CLOUD_SEARCH_ENDPOINT;
  const cloudGithubMirror = draft.cloud_github_mirror ?? '';
  const normalizedGithubMirror = cloudGithubMirror.trim().replace(/\/+$/, '');
  const isDefaultSearchEndpoint =
    cloudSearchEndpoint.trim().replace(/\/+$/, '') === DEFAULT_CLOUD_SEARCH_ENDPOINT;

  const themeLabel = { system: '跟随系统', light: '亮色', dark: '暗色' }[draft.theme];
  const proxyLabel = { direct: '直连', system: '跟随系统', manual: '手动指定' }[proxyMode];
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
      onClose={(event) => {
        if (open && !event.currentTarget.open) setOpen(false);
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

      <div className="settings-tabs" role="tablist" aria-label="设置分类">
        {([
          ['general', '外观与网络'],
          ['engines', `核心引擎池 (${installedCount}/${engines.length})`],
          ['integrations', '元数据与站点凭证'],
          ['cloud', '网盘与文析'],
        ] as const).map(([id, label]) => (
          <button key={id} id={`settings-tab-${id}`} type="button" role="tab" className="pill-btn"
            aria-selected={tab === id} aria-controls={`settings-panel-${id}`}
            tabIndex={tab === id ? 0 : -1} onClick={() => setTab(id)}
            onKeyDown={(event) => {
              const buttons = Array.from(event.currentTarget.parentElement!.querySelectorAll<HTMLButtonElement>('[role="tab"]'));
              const index = buttons.indexOf(event.currentTarget);
              const next = { ArrowLeft: (index + buttons.length - 1) % buttons.length, ArrowRight: (index + 1) % buttons.length,
                Home: 0, End: buttons.length - 1 }[event.key];
              if (next === undefined) return;
              event.preventDefault();
              buttons[next].focus();
              buttons[next].click();
            }}
          >{label}</button>
        ))}
      </div>

      <div className="ml-dialog-body">
        <div className="settings-panel" role="tabpanel" id="settings-panel-general" aria-labelledby="settings-tab-general" hidden={tab !== 'general'}>
          <SettingsSection title="界面外观" summary={`${themeLabel} · ${ACCENT_SWATCHES.find((item) => item.key === draft.accent)?.title ?? '自定义强调色'}`} initiallyOpen>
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
          </SettingsSection>
          <SettingsSection title="网络代理" summary={proxyLabel} ref={networkSectionRef}>
            <div className="flat-row">
              <div className="flat-row-info">
                <strong><label htmlFor="network-proxy-mode">网络代理（HTTP / SOCKS5）</label></strong>
                <small>跟随系统时自动读取 Windows 代理地址，系统关闭代理时直连</small>
              </div>
              <div className="settings-actions">
                <select
                  id="network-proxy-mode"
                  value={proxyMode}
                  onChange={(e) => {
                    const mode = e.target.value;
                    setDraft((prev) => ({
                      ...prev,
                      proxy_enabled: mode !== 'direct',
                      proxy_follow_system: mode === 'direct' ? prev.proxy_follow_system : mode === 'system',
                    }));
                  }}
                >
                  <option value="system">跟随系统</option>
                  <option value="manual">手动指定</option>
                  <option value="direct">直连</option>
                </select>
                {proxyMode === 'system' ? (
                  <input
                    readOnly
                    value={systemProxyAddress === null ? '正在读取系统代理…' : systemProxyAddress || '系统当前为直连'}
                    aria-label="当前系统代理地址"
                    style={{ width: 158 }}
                  />
                ) : (
                  <input
                    type="text"
                    id="manual-proxy-address"
                    value={draft.proxy_url}
                    onChange={(e) => setDraft((p) => ({ ...p, proxy_url: e.target.value }))}
                    style={{ width: 158 }}
                    aria-label="手动代理地址"
                    placeholder="http://主机:端口"
                  />
                )}
              </div>
            </div>
          </SettingsSection>
          <SettingsSection title="下载与缓存" summary={`同时下载 ${draft.max_concurrent_tasks} 个任务`}>
            <div className="flat-row">
              <div className="flat-row-info">
                <strong>下载归档根目录</strong>
                <small>自动按 Anime / Movies / Audio / Streaming 分类整理</small>
              </div>
              <div className="settings-actions">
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
          </SettingsSection>
        </div>

        <div className="settings-panel" role="tabpanel" id="settings-panel-engines" aria-labelledby="settings-tab-engines" hidden={tab !== 'engines'}>
          <SettingsSection title="一键环境配置与本机快捷打开"
            summary={autoConfiguring ? '配置中…' : autoReport.length ? `已检测 ${autoReport.length} 项` : '代理、引擎和本机目录'}>
            <p className="settings-hint">自动探测本机代理、校验下载目录，并启动已安装的本地下载服务。</p>
            <div className="settings-actions">
              <button type="button" className="ml-button primary sm" disabled={!!autoConfiguring || installingAll} onClick={() => void handleAutoConfigure('environment')}>
                <Wand2 className={autoConfiguring === 'environment' ? 'spin' : ''} /><span>{autoConfiguring === 'environment' ? '一键配置中…' : '一键自动配置'}</span>
              </button>
              {proxyMode !== 'system' && !(settings.proxy_enabled && settings.proxy_follow_system) && (
                <button type="button" className="ml-button sm" disabled={!!autoConfiguring || installingAll} onClick={() => void handleAutoConfigure('proxy')}>
                  <PlugZap /><span>{autoConfiguring === 'proxy' ? '探测中…' : '探测本机代理'}</span>
                </button>
              )}
              {([
                ['download_dir', '下载目录'], ['bin_dir', '引擎目录'], ['data_dir', '数据目录'], ['config_file', '配置文件'],
              ] as const).map(([target, label]) => (
                <button key={target} type="button" className="ml-button sm" onClick={() => void systemOpen(target)}>
                  {target === 'config_file' ? <FileCode2 /> : <FolderOpen />}<span>{label}</span>
                </button>
              ))}
            </div>
            {autoReport.length > 0 && (
              <SettingsSection title="本次配置明细" summary={`${autoReport.length} 项`} initiallyOpen>
                {autoReport.map((item) => {
                  const badge = STATUS_BADGE_MAP[item.status] ?? STATUS_BADGE_MAP.ok;
                  return (
                    <div key={item.key} className="auto-config-row">
                      <span className={`badge ${badge.cls}`}>{badge.text}</span>
                      <strong>{item.label}</strong><span>{item.detail}</span>
                    </div>
                  );
                })}
              </SettingsSection>
            )}
          </SettingsSection>
          <SettingsSection title="下载引擎" summary={engines.length ? `${installedCount} / ${engines.length} 已就绪` : '正在获取引擎状态'} initiallyOpen>
            <div className="settings-actions">
              <button type="button" className="ml-button sm" disabled={checking || installingAll} onClick={() => void handleCheckUpdates()}>
                <RefreshCw className={checking ? 'spin' : ''} /><span>{checking ? '检测中…' : '检测更新'}</span>
              </button>
              <button type="button" className="ml-button primary sm" disabled={installingAll || updatingName !== null} onClick={() => void handleInstallAll()}>
                <Download /><span>{installingAll ? '安装中…' : missingCoreCount > 0 ? `一键下载缺失 (${missingCoreCount})` : '一键校验引擎'}</span>
              </button>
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
                          aria-expanded={isExpanded}
                          aria-label={`${isExpanded ? '收起' : '展开'}${eng.display_name} 配置`}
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
                        <p className="settings-hint">{eng.role} · {eng.status_text}</p>
                        {eng.path && <p className="settings-hint mono">{eng.path}</p>}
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
          </SettingsSection>
        </div>

        <div className="settings-panel" role="tabpanel" id="settings-panel-integrations" aria-labelledby="settings-tab-integrations" hidden={tab !== 'integrations'}>
          <SettingsSection title="音乐平台账号" summary="网易云音乐、QQ 音乐、YouTube Music">
            {open && tab === 'integrations' && <MusicAccounts />}
          </SettingsSection>
          <SettingsSection title="元数据与字幕凭证" summary={`${Number(!!draft.tmdb_api_key) + Number(!!draft.subhd_cookie)} / 2 已填写`}>
            <div className="flat-row">
              <div className="flat-row-info">
                <strong>TMDB API Key（可选）</strong>
                <small>未填时默认使用免 Key IMDb 公开海报；填写后获得中文简介与评分</small>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                <input
                  type="password"
                  aria-label="TMDB API Key"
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
                  aria-label="SubHD Cookie"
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
          </SettingsSection>
            <div className="flat-row">
              <div className="flat-row-info">
                <strong>Mikan RSS 自动追番间隔（分钟）</strong>
                <small>后台定时拉取已启用的追番订阅并自动入队新话</small>
              </div>
              <input
                type="number"
                aria-label="Mikan RSS 自动追番间隔（分钟）"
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
        </div>

        <div className="settings-panel" role="tabpanel" id="settings-panel-cloud" aria-labelledby="settings-tab-cloud" hidden={tab !== 'cloud'}>
          <SettingsSection title="网盘账号" initiallyOpen ref={accountsSectionRef}
            summary={cloudLoading ? '正在读取…' : cloudError ? '读取失败' : `已保存 ${cloudAccounts.length} 个账号`}>
            <div className="settings-actions">
              <button ref={addAccountRef} type="button" className="ml-button primary sm" disabled={!selectedPlatform}
                aria-controls="cloud-account-form" aria-expanded={addAccountOpen}
                onClick={() => addAccountOpen ? setAddAccountOpen(false) : openAccountForm()}>
                {addAccountOpen ? <ChevronUp /> : <Plus />}<span>{addAccountOpen ? '收起表单' : '添加网盘账号'}</span>
              </button>
              <button type="button" className="ml-button sm" disabled={cloudLoading} onClick={() => void refreshCloudData(true)}>
                <RefreshCw className={cloudLoading ? 'spin' : ''} /><span>{cloudLoading ? '刷新中…' : '刷新账号'}</span>
              </button>
              <span className="settings-hint" role="status">{accountNotice}</span>
            </div>
            {cloudError && <p className="settings-error" role="alert">{cloudError}，可点击「刷新账号」重试。</p>}
            <div id="cloud-account-form" ref={accountFormRef} hidden={!addAccountOpen}>
              {open && selectedPlatform && <CloudAccountForm key={`${selectedPlatform.key}-${formRevision}`}
                platform={selectedPlatform} platforms={cloudPlatforms} onPlatformChange={setNewAccPlatform}
                onCancel={closeAccountForm} onSaved={(name, verified) => {
                  setAccountNotice(`${verified ? '已登录' : '已保存凭证'} · ${name}`);
                  void refreshCloudData(true);
                }} />}
            </div>
            {groupedCloudAccounts.length === 0 && !cloudError && (
              <p className="settings-hint">
                {cloudLoading ? '正在读取账号…' : '还没有网盘账号。添加后可用于解析和下载需要登录的分享。'}
              </p>
            )}
            {groupedCloudAccounts.map((group) => {
              const label = group.platformInfo?.label || group.items[0].platform_label || group.platformKey;
              const defaultAccount = group.items.find((account) => account.is_default);
              const summary = [`${group.items.length} 个账号`, defaultAccount && `默认 · ${defaultAccount.name}`].filter(Boolean).join(' / ');
              return (
                <SettingsSection key={group.platformKey} title={label} summary={summary}>
                  <div className="flat-list">
                    {group.items.map((account) => {
                      const testing = testingAccountId === account.id;
                      const busy = testing || mutatingAccountId === account.id;
                      const feedback = accountFeedback[account.id];
                      return (
                        <div key={account.id} className="flat-row settings-account-row">
                          <div className="flat-row-info">
                            <div className="settings-actions">
                              <strong>{account.name}</strong>
                              {account.is_default && <span className="badge success">默认</span>}
                            </div>
                            {feedback && <small className={feedback.ok ? 'account-connected' : 'account-warning'} role="status">
                              {feedback.text}
                            </small>}
                          </div>
                          <div className="settings-actions">
                            <button type="button" className="ml-button sm" disabled={busy} onClick={() => void handleTestCloudAccount(account)}>
                              <PlugZap /><span>{testing ? '测试中…' : '测试连通'}</span>
                            </button>
                            {!account.is_default && (
                              <button type="button" className="ml-button sm" disabled={busy} onClick={() => void handleSetDefaultCloudAccount(account)}>
                                <Star /><span>设为默认</span>
                              </button>
                            )}
                            <button type="button" className="ml-button danger-ghost sm" disabled={busy}
                              aria-label={`删除账号 ${account.name}`} onClick={() => void handleDeleteCloudAccount(account)}>
                              <Trash2 /><span>删除</span>
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </SettingsSection>
              );
            })}
          </SettingsSection>

          <SettingsSection title="支持的平台" summary={cloudLoading ? '正在读取…' : cloudError ? '读取失败' : `${cloudPlatforms.length} 个平台`}>
            <p className="settings-hint">选择网盘即可添加账号。公开文件库可直接浏览。</p>
            <div className="settings-actions">
              {cloudPlatforms.map((plat) => {
                const hasAccounts = plat.account_count > 0;
                const badgeCls = hasAccounts
                  ? 'badge dot success'
                  : !plat.requires_account
                    ? 'badge dot info'
                    : 'badge';
                const statusLabel = hasAccounts
                  ? `${plat.account_count} 账号`
                  : !plat.requires_account
                    ? '免登录'
                    : '未配置';
                return (
                  <button
                    key={plat.key}
                    type="button"
                    className={badgeCls}
                    disabled={plat.supports_accounts === false}
                    title={`${plat.label}（${plat.requires_account ? '需配置账号' : '支持免登录解析'}，已配 ${plat.account_count} 个账号）\n${plat.auth_hint}`}
                    onClick={() => openAccountForm(plat.key)}
                  >
                    <span>{plat.short_name}</span>
                    <span style={{ opacity: 0.8 }}>· {statusLabel}</span>
                  </button>
                );
              })}
            </div>
          </SettingsSection>

          <SettingsSection title="文析服务与下载偏好" summary={isDefaultSearchEndpoint ? '默认搜索服务' : '自定义搜索服务'}>
            <div className="flat-list">
              <div className="flat-row">
                <div className="flat-row-info">
                  <strong>文析公开资源搜索服务地址</strong>
                  <small>用于检索全网公开网盘分享目录，默认 {DEFAULT_CLOUD_SEARCH_ENDPOINT}</small>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                  <input
                    type="text"
                    value={cloudSearchEndpoint}
                    onChange={(e) =>
                      setDraft((p) => ({ ...p, cloud_search_endpoint: e.target.value }))
                    }
                    style={{ width: 204 }}
                    aria-label="文析公开资源搜索服务地址"
                    placeholder={DEFAULT_CLOUD_SEARCH_ENDPOINT}
                  />
                  <button
                    type="button"
                    className="ml-button sm"
                    disabled={isDefaultSearchEndpoint}
                    title="恢复为默认文析公开搜索服务地址"
                    onClick={() =>
                      setDraft((p) => ({
                        ...p,
                        cloud_search_endpoint: DEFAULT_CLOUD_SEARCH_ENDPOINT,
                      }))
                    }
                  >
                    <RotateCcw />
                    <span>恢复默认</span>
                  </button>
                </div>
              </div>

              <div
                className="flat-row"
                style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                  <div className="flat-row-info">
                    <strong>GitHub 文件源加速镜像</strong>
                    <small>仅作用于无鉴权公开 GitHub 文件与 Release 附件，留空表示直连</small>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    {GITHUB_MIRROR_PRESETS.map((preset) => {
                      const active = normalizedGithubMirror === preset.value;
                      return (
                        <button
                          key={preset.label}
                          type="button"
                          className="filter-chip"
                          aria-pressed={active}
                          onClick={() =>
                            setDraft((p) => ({ ...p, cloud_github_mirror: preset.value }))
                          }
                        >
                          {preset.label}
                        </button>
                      );
                    })}
                  </div>
                </div>
                <input
                  type="text"
                  value={cloudGithubMirror}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, cloud_github_mirror: e.target.value }))
                  }
                  style={{ width: '100%' }}
                  aria-label="GitHub 文件源加速镜像地址"
                  placeholder="留空表示直连，或填入自定义镜像前缀（如 https://gh-proxy.com）"
                />
              </div>

              <div className="flat-row">
                <div className="flat-row-info">
                  <strong>剪贴板自动嗅探网盘分享链接</strong>
                  <small>复制夸克、百度、阿里、123、蓝奏、GitHub 等网盘分享口令时自动识别并引导解析</small>
                </div>
                <input
                  type="checkbox"
                  checked={draft.cloud_auto_sniff ?? true}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, cloud_auto_sniff: e.target.checked }))
                  }
                  aria-label="启用剪贴板自动嗅探网盘分享链接"
                />
              </div>
            </div>
          </SettingsSection>
        </div>
      </div>

      <div className="ml-dialog-footer">
        <span style={{ fontSize: 12, color: 'var(--ed-text-muted)' }}>
          {tab === 'cloud' ? '账号操作立即生效，文析偏好需保存。' : '偏好保存在本机。'}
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
