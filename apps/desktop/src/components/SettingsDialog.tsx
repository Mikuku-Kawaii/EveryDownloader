import { useEffect, useRef, useState } from 'react';
import { RefreshCw, X } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import type { AccentName, AppSettings, ThemePreference } from '@/types/api';
import { attachDialogLightDismissFallback } from '@/utils/dialogFallback';
import { getSystemTheme } from '@/utils/theme';

const ACCENT_SWATCHES: Array<{ key: AccentName; title: string; color: string }> = [
  { key: 'mono', title: 'Mono 极简中性', color: '#18181b' },
  { key: 'cobalt', title: 'Cobalt 钴蓝', color: '#2158c5' },
  { key: 'emerald', title: 'Emerald 祖母绿', color: '#146c4b' },
  { key: 'amber', title: 'Amber 琥珀', color: '#d99b26' },
  { key: 'violet', title: 'Violet 紫罗兰', color: '#6d3ca6' },
  { key: 'crimson', title: 'Crimson 绯红', color: '#a62b49' },
  { key: 'slate', title: 'Slate 石板灰', color: '#465a70' },
];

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

  const [tab, setTab] = useState<'general' | 'engines' | 'integrations'>('general');
  const [draft, setDraft] = useState<AppSettings>(settings);
  const [checking, setChecking] = useState(false);
  const [updatingName, setUpdatingName] = useState<string | null>(null);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    return attachDialogLightDismissFallback(dlg);
  }, []);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open) {
      setDraft(settings);
      setTab(initialTab);
      void refreshEngines();
      if (!dlg.open) dlg.showModal();
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open, initialTab, settings, refreshEngines]);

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

  const handleCheckUpdates = async () => {
    setChecking(true);
    try {
      await checkEngineUpdates();
    } finally {
      setChecking(false);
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

  return (
    <dialog
      ref={dialogRef}
      className="ml-dialog"
      {...({ closedby: 'any' } as Record<string, unknown>)}
      aria-labelledby="settingsDialogTitle"
      onClose={() => setOpen(false)}
    >
      <div className="ml-dialog-head">
        <h2 id="settingsDialogTitle" style={{ fontSize: 15 }}>
          设置与核心引擎中心
        </h2>
        <button
          type="button"
          className="icon-btn-30"
          aria-label="关闭设置"
          onClick={() => setOpen(false)}
        >
          <X />
        </button>
      </div>

      <div className="ml-dialog-body">
        <div className="settings-tabs" role="tablist" aria-label="设置分组">
          <button
            type="button"
            className="pill-btn"
            aria-pressed={tab === 'general'}
            onClick={() => setTab('general')}
          >
            外观与网络
          </button>
          <button
            type="button"
            className="pill-btn"
            aria-pressed={tab === 'engines'}
            onClick={() => setTab('engines')}
          >
            核心引擎池 ({engines.length})
          </button>
          <button
            type="button"
            className="pill-btn"
            aria-pressed={tab === 'integrations'}
            onClick={() => setTab('integrations')}
          >
            外接服务与凭证
          </button>
        </div>

        {tab === 'general' && (
          <div className="flat-list">
            <div className="flat-row">
              <div className="flat-row-info">
                <strong>外观模式</strong>
                <small>亮色与暗色均独立遵循 L0–L4 五级表面阶梯</small>
              </div>
              <div className="inline-switch">
                <button
                  type="button"
                  className="pill-btn"
                  aria-pressed={draft.theme === 'system'}
                  onClick={() => handleThemeSelect('system')}
                >
                  跟随系统 ({sysThemeLabel})
                </button>
                <button
                  type="button"
                  className="pill-btn"
                  aria-pressed={draft.theme === 'light'}
                  onClick={() => handleThemeSelect('light')}
                >
                  亮色
                </button>
                <button
                  type="button"
                  className="pill-btn"
                  aria-pressed={draft.theme === 'dark'}
                  onClick={() => handleThemeSelect('dark')}
                >
                  暗色
                </button>
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>主题强调色</strong>
                <small>默认 Mono 极简中性色；支持六套克制强调色</small>
              </div>
              <div className="accent-swatches">
                {ACCENT_SWATCHES.map((sw) => (
                  <button
                    key={sw.key}
                    type="button"
                    className="swatch"
                    aria-pressed={draft.accent === sw.key}
                    title={sw.title}
                    aria-label={sw.title}
                    style={{ background: sw.color }}
                    onClick={() => handleAccentSelect(sw.key)}
                  />
                ))}
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>网络代理 (HTTP / SOCKS5)</strong>
                <small>用于 Nyaa、The Pirate Bay、YouTube 与 asmr.one</small>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5 }}>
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
                  style={{ width: 210 }}
                  aria-label="代理地址"
                  placeholder="http://127.0.0.1:7897"
                />
              </div>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>下载归档根目录</strong>
                <small>自动按 Anime / Movies / Audio / Streaming 分类整理</small>
              </div>
              <input
                type="text"
                value={draft.download_dir}
                onChange={(e) => setDraft((p) => ({ ...p, download_dir: e.target.value }))}
                style={{ width: 240 }}
                aria-label="下载归档根目录"
              />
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
                  setDraft((p) => ({ ...p, max_concurrent_tasks: Math.max(1, Math.min(12, Number(e.target.value) || 3)) }))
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
          </div>
        )}

        {tab === 'engines' && (
          <div style={{ display: 'grid', gap: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span style={{ fontSize: 12.5, color: 'var(--ed-text-secondary)' }}>
                核心引擎存放于本地 bin 目录或系统 PATH，支持独立检查与热更新
              </span>
              <button
                type="button"
                className="ml-button sm"
                disabled={checking}
                onClick={() => void handleCheckUpdates()}
              >
                <RefreshCw className={checking ? 'spin' : ''} />
                <span>{checking ? '检测中…' : '一键检测引擎'}</span>
              </button>
            </div>

            <div className="flat-list">
              {engines.map((eng) => (
                <div key={eng.name} className="flat-row">
                  <div className="flat-row-info">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <strong>{eng.display_name}</strong>
                      <span className={`badge dot ${eng.installed ? 'success' : 'warn'}`}>
                        {eng.installed ? eng.version || '已就绪' : '未安装'}
                      </span>
                    </div>
                    <small>
                      {eng.role} · {eng.status_text}
                    </small>
                  </div>

                  {eng.hot_updatable && (
                    <button
                      type="button"
                      className="ml-button sm"
                      disabled={updatingName === eng.name}
                      onClick={() => void handleUpdateOne(eng.name)}
                    >
                      {updatingName === eng.name
                        ? '同步中…'
                        : eng.installed
                          ? '检查更新'
                          : '拉取 / 校验'}
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {tab === 'integrations' && (
          <div className="flat-list">
            <div className="flat-row">
              <div className="flat-row-info">
                <strong>默认 BT 下载引擎</strong>
                <small>内置 aria2c 开箱即用，也可切换外接 qBittorrent</small>
              </div>
              <select
                value={draft.bt_engine}
                onChange={(e) => setDraft((p) => ({ ...p, bt_engine: e.target.value as 'aria2' | 'qbit' }))}
                style={{ width: 180 }}
                aria-label="默认 BT 引擎"
              >
                <option value="aria2">aria2c (内置 RPC)</option>
                <option value="qbit">qBittorrent WebUI</option>
              </select>
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>qBittorrent WebUI 地址</strong>
                <small>重度做种玩家可选外接</small>
              </div>
              <input
                type="text"
                value={draft.qbit_url}
                onChange={(e) => setDraft((p) => ({ ...p, qbit_url: e.target.value }))}
                style={{ width: 220 }}
                placeholder="http://127.0.0.1:8080"
              />
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>Soulseek (`slskd`) API</strong>
                <small>用于检索并拉取无损绝版音乐专辑</small>
              </div>
              <input
                type="text"
                value={draft.slskd_url}
                onChange={(e) => setDraft((p) => ({ ...p, slskd_url: e.target.value }))}
                style={{ width: 220 }}
                placeholder="http://127.0.0.1:5030"
              />
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>TMDB API Key</strong>
                <small>用于电影海报、年份与 IMDb ID 精确刮削</small>
              </div>
              <input
                type="password"
                value={draft.tmdb_api_key}
                onChange={(e) => setDraft((p) => ({ ...p, tmdb_api_key: e.target.value }))}
                style={{ width: 220 }}
                placeholder="可选填"
              />
            </div>

            <div className="flat-row">
              <div className="flat-row-info">
                <strong>Bilibili Cookie (SESSDATA)</strong>
                <small>解锁 BBDown 4K / HDR / 杜比视界与大会员音轨</small>
              </div>
              <input
                type="password"
                value={draft.bilibili_cookie}
                onChange={(e) => setDraft((p) => ({ ...p, bilibili_cookie: e.target.value }))}
                style={{ width: 220 }}
                placeholder="SESSDATA=..."
              />
            </div>
          </div>
        )}
      </div>

      <div className="ml-dialog-footer">
        <span style={{ fontSize: 12, color: 'var(--ed-text-muted)' }}>
          所有偏好仅保存在本地 SQLite，不上传云端
        </span>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="ml-button" onClick={() => setOpen(false)}>
            取消
          </button>
          <button type="button" className="ml-button primary" onClick={() => void handleSave()}>
            保存偏好
          </button>
        </div>
      </div>
    </dialog>
  );
}
