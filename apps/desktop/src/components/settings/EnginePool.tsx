import { useEffect, useState, type ReactNode } from 'react';
import { Download, RefreshCw, Settings2 } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { ProviderList } from '@/components/ProviderList';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { EmptyState } from '@/components/ui/EmptyState';
import { SecretField, TextField, type FormState } from './Fields';

export function EnginePool({ form, detect }: { form: FormState; detect: ReactNode }) {
  const engines = useAppStore((s) => s.engines);
  const {
    systemOpen,
    systemPick,
    configureEngine,
    refreshEngines,
    refreshProviders,
    installAllEngines,
    checkEngineUpdates,
    updateEngine,
    importEngineBinary,
  } = useAppStore.getState();
  const [name, edit] = useState('');
  const [busy, setBusy] = useState('');
  const [feedback, setFeedback] = useState<{ connected: boolean; message: string }>();
  const current = engines.find((e) => e.name === name);
  useEffect(() => {
    void refreshEngines();
    void refreshProviders();
  }, [refreshEngines, refreshProviders]);
  async function run(id: string, fn: () => Promise<unknown>) {
    if (busy) return;
    setBusy(id);
    try {
      await fn();
    } finally {
      setBusy('');
    }
  }
  async function importExe() {
    const path = await systemPick({ mode: 'executable', title: '选择 ' + name + ' 可执行文件' });
    if (path) await importEngineBinary(name, path, false);
  }
  async function test() {
    const d = form.draft;
    const rawPatch: Record<string, string | undefined> =
      name === 'aria2c'
        ? { aria2_rpc_url: d.aria2_rpc_url, aria2_rpc_secret: d.aria2_rpc_secret }
        : name === 'qBittorrent'
          ? {
              qbit_url: d.qbit_url,
              qbit_username: d.qbit_username,
              qbit_password: d.qbit_password,
              qbit_path: d.qbit_path,
            }
          : name === 'slskd'
            ? { slskd_url: d.slskd_url, slskd_api_key: d.slskd_api_key }
            : name === 'BBDown'
              ? { bilibili_cookie: d.bilibili_cookie }
              : {};
    const secretKeys = new Set(['aria2_rpc_secret', 'qbit_password', 'slskd_api_key', 'bilibili_cookie']);
    // 脱敏空串不覆盖后端已保存的密钥；显式清除由 SecretField 的清空按钮完成
    const patch = Object.fromEntries(
      Object.entries(rawPatch).filter(([key, val]) => val !== undefined && !(secretKeys.has(key) && val === '')),
    );
    const res = await configureEngine(name, patch, { testConnection: true });
    if (res.ok)
      form.update(
        Object.fromEntries(
          Object.keys(patch).map((k) => [k, useAppStore.getState().settings[k as keyof typeof d]]),
        ),
      );
    setFeedback(res);
  }
  return (
    <>
      <div className="line wrap">
        <h2 className="grow">核心下载引擎</h2>
        {detect}
        <button disabled={!!busy} className="ml-button sm" onClick={() => void run('check', checkEngineUpdates)}>
          <RefreshCw />
          检查全部更新
        </button>
        <button
          disabled={!!busy}
          className="ml-button primary sm"
          onClick={() => void run('install', installAllEngines)}
        >
          <Download />
          一键安装缺失
        </button>
      </div>
      <div className="engine-grid">
        {engines.map((e) => {
          const bt = form.draft.bt_engine === 'aria2' ? 'aria2c' : 'qBittorrent';
          return (
            <article className="ed-card stack" key={e.name}>
              <div className="line wrap">
                <h3>{e.name.toLowerCase() === 'ffmpeg' ? 'FFmpeg' : e.display_name || e.name}</h3>
                {bt === e.name && <span className="mini-tag">默认 BT</span>}
                <small className={'push ' + (e.installed ? 'success-text' : 'warning-text')}>{e.status_text}</small>
              </div>
              <div className="line wrap">
                <small className="numeric">
                  {e.version || '未检测到版本'}
                  {e.update_available && ' → ' + e.latest_version}
                </small>
                {e.hot_updatable && <span className="mini-tag">可热更新</span>}
              </div>
              <div className="line wrap">
                <small className="grow ellipsis" title={e.role}>
                  {e.role}
                </small>
                {e.hot_updatable && (
                  <button
                    className="ml-button sm"
                    disabled={!!busy}
                    onClick={() => void run(e.name, () => updateEngine(e.name))}
                  >
                    {busy === e.name ? '处理中' : e.installed ? '更新' : '安装'}
                  </button>
                )}
                <button
                  aria-expanded={name === e.name}
                  className="ml-button sm"
                  onClick={() => {
                    setFeedback(undefined);
                    edit(name === e.name ? '' : e.name);
                  }}
                >
                  <Settings2 />
                  配置
                </button>
              </div>
            </article>
          );
        })}
      </div>
      {!engines.length && (
        <EmptyState title="尚未读取引擎信息" action={{ label: '重新检测', onClick: refreshEngines }} />
      )}
      {current && (
        <section className="ed-card pref-group stack">
          <div className="line">
            <h3 className="grow">{name} 配置</h3>
            <button className="ml-button sm" onClick={() => edit('')}>
              收起
            </button>
          </div>
          <small>{current.path || '尚未定位可执行文件'}</small>
          {name === 'aria2c' && (
            <>
              <TextField form={form} name="aria2_rpc_url" label="RPC 地址" />
              <SecretField name="aria2_rpc_secret" form={form} label="RPC 密钥" />
            </>
          )}
          {name === 'qBittorrent' && (
            <>
              <TextField form={form} name="qbit_url" label="WebUI 地址" />
              <TextField form={form} name="qbit_username" label="用户名" />
              <TextField form={form} name="qbit_path" label="程序路径" />
              <SecretField name="qbit_password" form={form} label="WebUI 密码" />
            </>
          )}
          {name === 'slskd' && (
            <>
              <TextField form={form} name="slskd_url" label="slskd 地址" />
              <SecretField name="slskd_api_key" form={form} label="slskd API Key" />
            </>
          )}
          {name === 'BBDown' && <SecretField name="bilibili_cookie" form={form} label="B站 Cookie" />}
          <div className="line wrap">
            {['aria2c', 'qBittorrent'].includes(name) && (
              <button
                className="ml-button sm"
                onClick={() => form.update({ bt_engine: name === 'aria2c' ? 'aria2' : 'qbit' })}
              >
                设为默认 BT
              </button>
            )}
            <button className="ml-button sm" disabled={!!busy} onClick={() => void run('import', importExe)}>
              导入本地 exe
            </button>
            <button
              className="ml-button sm"
              onClick={() => void systemOpen(current.path ? 'engine_file' : 'bin_dir', name)}
            >
              查看路径
            </button>
            {['BBDown', 'aria2c', 'qBittorrent', 'slskd'].includes(name) && (
              <button
                className="ml-button sm"
                onClick={() => void systemOpen('app', name === 'BBDown' ? 'bbdown_login' : name.toLowerCase())}
              >
                {name === 'BBDown' ? '扫码登录' : '启动'}
              </button>
            )}
            <button className="ml-button sm" disabled={!!busy} onClick={() => void run('test', test)}>
              保存并测试连通
            </button>
          </div>
          {feedback && (
            <InlineAlert level={feedback.connected ? 'success' : 'warn'}>{feedback.message}</InlineAlert>
          )}
        </section>
      )}
      <ProviderList />
    </>
  );
}
