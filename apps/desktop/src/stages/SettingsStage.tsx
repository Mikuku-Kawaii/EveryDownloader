import '@/styles/settings.css';
import { useEffect, useState } from 'react';
import { Cpu, FolderOpen, Globe, KeyRound, Palette, Radar, Users } from 'lucide-react';
import { api } from '@/api/client';
import { DiskSummary } from '@/components/DiskSummary';
import { AccountCenter } from '@/components/settings/AccountCenter';
import { EnginePool } from '@/components/settings/EnginePool';
import { SecretField, TextField, type FormState } from '@/components/settings/Fields';
import { UpdateCard } from '@/components/settings/UpdateCard';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { Segments } from '@/components/ui/Segments';
import { useAppStore, type SettingsSectionKey } from '@/store/useAppStore';
import type { AccentName, AppSettings, AutoConfigAction, ThemePreference } from '@/types/api';
import { ACCENTS, getSystemTheme } from '@/utils/theme';
import { clearAllViewCache } from '@/utils/viewCache';
import { useViewQuery } from '@/utils/useViewQuery';

const sections = {
  general: ['外观与常规', Palette],
  network: ['网络与代理', Globe],
  engines: ['核心引擎池与源健康', Cpu],
  integrations: ['站点凭证与 RSS', KeyRound],
  cloud: ['账号中心（音乐 & 网盘）', Users],
} as const;
const swatches: Record<AccentName, string> = {
  sakura: 'var(--swatch-sakura)',
  mono: 'var(--swatch-mono)',
  cobalt: 'var(--swatch-cobalt)',
  emerald: 'var(--swatch-emerald)',
  amber: 'var(--swatch-amber)',
  violet: 'var(--swatch-violet)',
  slate: 'var(--swatch-slate)',
};
const themes: Record<ThemePreference, string> = { dark: '深色', light: '浅色', system: '跟随系统' };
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

function General({ form }: { form: FormState }) {
  const pref = useAppStore((s) => s.themePref);
  const accent = useAppStore((s) => s.accent);
  const { setThemePref, setAccent, systemPick, showToast, toggleClipboardSniff } = useAppStore.getState();
  const [system, setSystem] = useState(getSystemTheme);
  const cache = useViewQuery('settings:cache', api.cacheStats, { maxAgeMs: 0 });
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const sync = () => setSystem(getSystemTheme());
    mq.addEventListener('change', sync);
    return () => mq.removeEventListener('change', sync);
  }, []);
  async function choose() {
    const path = await systemPick({
      mode: 'directory',
      title: '选择下载根目录',
      initialDir: form.draft.download_dir,
    });
    if (path) form.update({ download_dir: path });
  }
  async function clear() {
    setBusy(true);
    try {
      const res = await api.clearCache();
      if (res.ok) clearAllViewCache();
      showToast(res.message, res.ok ? 'success' : 'warn');
    } catch (e) {
      showToast(e instanceof Error ? e.message : '缓存清理失败', 'error');
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <section className="ed-card pref-group stack">
        <div className="line wrap">
          <h3>主题模式</h3>
          <Segments variant="pills" ariaLabel="主题模式">
            {(Object.keys(themes) as ThemePreference[]).map((key) => (
              <button key={key} aria-pressed={key === pref} onClick={() => setThemePref(key)}>
                {themes[key]}
              </button>
            ))}
          </Segments>
          <small className="push">当前系统为{themes[system]}</small>
        </div>
        <div className="line wrap">
          <h3>强调色</h3>
          <div className="swatches line">
            {(Object.keys(ACCENTS) as AccentName[]).map((name) => (
              <button
                className="swatch"
                key={name}
                title={ACCENTS[name]}
                aria-label={ACCENTS[name]}
                aria-pressed={accent === name}
                style={{ background: swatches[name] }}
                onClick={() => setAccent(name)}
              />
            ))}
          </div>
          <small className="push">{ACCENTS[accent]}</small>
        </div>
      </section>
      <section className="ed-card pref-group stack">
        <div className="line">
          <label className="grow ml-field">
            <span>下载根目录</span>
            <input
              value={form.draft.download_dir}
              onChange={(e) => form.update({ download_dir: e.target.value })}
            />
          </label>
          <button className="ml-button align-end" onClick={choose}>
            <FolderOpen />
            选择目录
          </button>
        </div>
        <label className="line">
          <strong className="grow">最大并发数</strong>
          <input
            type="number"
            min={1}
            max={12}
            value={form.draft.max_concurrent_tasks || ''}
            onChange={(e) => form.update({ max_concurrent_tasks: Number(e.target.value) })}
          />
        </label>
        <label className="switch-line">
          自动嗅探剪贴板
          <input
            type="checkbox"
            role="switch"
            checked={form.draft.clipboard_sniff_enabled}
            onChange={toggleClipboardSniff}
          />
        </label>
      </section>
      <section className="ed-card pref-group stack-sm">
        <div className="line">
          <h3 className="grow">本地缓存</h3>
          <button className="ml-button sm" disabled={busy} onClick={clear}>
            清理缓存
          </button>
        </div>
        {cache.data && (
          <small>
            {cache.data.total_text} · {cache.data.image_count} 张图片 · {cache.data.api_entries} 条接口记录
          </small>
        )}
        {cache.error && (
          <InlineAlert level="warn" actions={[{ label: '重试', onClick: cache.refresh }]}>
            {cache.error.message}
          </InlineAlert>
        )}
      </section>
      <UpdateCard />
    </>
  );
}

function Network({ form }: { form: FormState }) {
  const address = useAppStore((s) => s.systemProxyAddress);
  const { systemOpen } = useAppStore.getState();
  const mode = !form.draft.proxy_enabled ? '直连' : form.draft.proxy_follow_system ? '跟随系统代理' : '手动代理';
  return (
    <>
      <section className="ed-card pref-group stack">
        <h3>代理模式</h3>
        <Segments variant="pills" ariaLabel="代理模式">
          {['直连', '跟随系统代理', '手动代理'].map((value) => (
            <button
              key={value}
              aria-pressed={mode === value}
              onClick={() =>
                form.update({
                  proxy_enabled: value !== '直连',
                  proxy_follow_system: value === '跟随系统代理',
                })
              }
            >
              {value}
            </button>
          ))}
        </Segments>
        <small>当前系统代理　{address === null ? '正在检测' : address || '直连'}</small>
        {mode === '手动代理' && <TextField form={form} label="手动代理地址" name="proxy_url" />}
      </section>
      <section className="ed-card pref-group stack">
        <h3>本机目录与配置文件</h3>
        <div className="line wrap">
          {(
            [
              ['download_dir', '下载目录'],
              ['bin_dir', '引擎目录'],
              ['data_dir', '数据目录'],
              ['config_file', '配置文件'],
            ] as const
          ).map(([key, label]) => (
            <button key={key} className="ml-button" onClick={() => void systemOpen(key)}>
              <FolderOpen />
              {label}
            </button>
          ))}
        </div>
      </section>
    </>
  );
}

function Integrations({ form }: { form: FormState }) {
  return (
    <>
      <section className="ed-card pref-group stack">
        <SecretField form={form} name="tmdb_api_key" label="TMDB API Key" />
        <SecretField form={form} name="subhd_cookie" label="SubHD Cookie" />
        <SecretField form={form} name="bilibili_cookie" label="B站 Cookie" />
      </section>
      <section className="ed-card pref-group stack">
        <label className="line">
          <strong className="grow">RSS 自动同步间隔（分钟）</strong>
          <input
            type="number"
            min={5}
            max={720}
            value={form.draft.rss_interval_minutes || ''}
            onChange={(e) => form.update({ rss_interval_minutes: Number(e.target.value) })}
          />
        </label>
        <TextField form={form} name="cloud_github_mirror" label="GitHub 公开文件加速镜像" />
        <div className="chips">
          {GITHUB_MIRROR_PRESETS.map(({ label, value }) => (
            <button
              key={label}
              aria-pressed={form.draft.cloud_github_mirror === value}
              onClick={() => form.update({ cloud_github_mirror: value })}
            >
              {label}
            </button>
          ))}
        </div>
        <TextField form={form} name="cloud_search_endpoint" label="公开网盘搜索服务地址" />
        <label className="switch-line">
          自动识别网盘分享文案
          <input
            type="checkbox"
            role="switch"
            checked={form.draft.cloud_auto_sniff}
            onChange={() => {
              const state = useAppStore.getState();
              void state.saveSettings({ ...state.settings, cloud_auto_sniff: !state.settings.cloud_auto_sniff });
            }}
          />
        </label>
      </section>
    </>
  );
}

export function SettingsStage({ active = true }: { active?: boolean }) {
  const online = useAppStore((s) => s.backendOnline);
  const page = useAppStore((s) => s.settingsSection);
  const settings = useAppStore((s) => s.settings);
  const { setSettingsSection, saveSettings, autoConfigure } = useAppStore.getState();
  const [changes, setChanges] = useState<Partial<AppSettings>>({});
  const [busy, setBusy] = useState(false);
  const [actions, setActions] = useState<AutoConfigAction[]>([]);
  const draft = { ...settings, ...changes };
  const form = {
    draft,
    update: (patch: Partial<AppSettings>) =>
      setChanges((prev) => {
        const next = { ...prev, ...patch };
        const current = useAppStore.getState().settings;
        for (const key of Object.keys(next) as (keyof AppSettings)[])
          if (next[key] === current[key]) delete next[key];
        return next;
      }),
  };
  const invalid =
    !Number.isInteger(draft.max_concurrent_tasks) ||
    draft.max_concurrent_tasks < 1 ||
    draft.max_concurrent_tasks > 12
      ? '最大并发数应为 1 到 12 的整数'
      : !Number.isInteger(draft.rss_interval_minutes) ||
          draft.rss_interval_minutes < 5 ||
          draft.rss_interval_minutes > 720
        ? 'RSS 同步间隔应为 5 到 720 分钟的整数'
        : !draft.download_dir.trim()
          ? '请填写下载根目录'
          : draft.proxy_enabled && !draft.proxy_follow_system && !draft.proxy_url.trim()
            ? '请填写手动代理地址'
            : '';
  async function detect() {
    setBusy(true);
    const res = await autoConfigure();
    setActions(res?.actions || []);
    setBusy(false);
  }
  const detectButton = (
    <button className="ml-button sm" disabled={busy} onClick={detect}>
      <Radar />
      {page === 'network' ? '探测环境并自动配置' : '一键环境探测'}
    </button>
  );
  async function save() {
    setBusy(true);
    if (await saveSettings(draft))
      setChanges((prev) => {
        const rest = { ...prev };
        for (const key of Object.keys(changes) as (keyof AppSettings)[])
          if (prev[key] === changes[key]) delete rest[key];
        return rest;
      });
    setBusy(false);
  }
  const dirty = Object.keys(changes).length > 0;
  return (
    <div className="settings-layout">
      <aside className="settings-nav">
        <h2>系统设置</h2>
        <nav aria-label="设置分区">
          {(Object.keys(sections) as SettingsSectionKey[]).map((key) => {
            const [label, Icon] = sections[key];
            return (
              <button
                className="line"
                key={key}
                aria-current={page === key ? 'page' : undefined}
                onClick={() => setSettingsSection(key)}
              >
                <Icon size={16} />
                {label}
              </button>
            );
          })}
        </nav>
        <div className="stack">
          <h3>下载磁盘</h3>
          <DiskSummary />
          <small className={dirty ? 'warning-text' : 'success-text'}>
            {!online ? '正在连接本地服务' : busy ? '正在同步' : dirty ? '有未保存的改动' : '当前设置已载入'}
          </small>
          <small>开关与外观即时生效，表单改动后在底部保存。</small>
        </div>
      </aside>
      <div className="settings-main">
        <div className="work-body stack view-swap-enter" key={page}>
          <div className="line">
            <h2 className="grow">{sections[page][0]}</h2>
            {page === 'network' && detectButton}
          </div>
          {['network', 'engines'].includes(page) && actions.length > 0 && (
            <div className="ed-card pref-group stack-sm">
              {actions.map((a) => (
                <div className="line" key={a.key}>
                  <span className={'badge ' + STATUS_BADGE_MAP[a.status].cls}>
                    {STATUS_BADGE_MAP[a.status].text}
                  </span>
                  <strong>{a.label}</strong>
                  <small className="grow">{a.detail}</small>
                </div>
              ))}
            </div>
          )}
          {page === 'general' && <General form={form} />}
          {page === 'network' && <Network form={form} />}
          {page === 'engines' && active && <EnginePool form={form} detect={detectButton} />}
          {page === 'integrations' && <Integrations form={form} />}
          {page === 'cloud' && active && <AccountCenter />}
        </div>
        {dirty && (
          <footer className="settings-footer line">
            <span className="grow">{invalid || '表单有未保存的改动'}</span>
            <button className="ml-button" onClick={() => setChanges({})}>
              放弃改动
            </button>
            <button className="ml-button primary" disabled={busy || !!invalid} onClick={save}>
              保存设置
            </button>
          </footer>
        )}
      </div>
    </div>
  );
}
