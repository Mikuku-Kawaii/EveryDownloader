import { useEffect, useRef, useState } from 'react';
import { ExternalLink, Eye, EyeOff, KeyRound, LogIn } from 'lucide-react';
import { api } from '@/api/client';
import type { CloudPlatformInfo } from '@/types/api';
import { Select } from './ui/Select';
import sites from '../../src-tauri/cloud-login-sites.json';


const loginSites: Record<string, { url: string; session?: unknown }> = sites;

interface CloudAccountFormProps {
  platform: CloudPlatformInfo;
  platforms: CloudPlatformInfo[];
  onPlatformChange: (key: string) => void;
  onCancel: () => void;
  onSaved: (name: string, verified: boolean) => void;
}

/** 在用户选定的平台完成网页登录，手动凭证沿用独立的保存入口。 */
export function CloudAccountForm({ platform, platforms, onPlatformChange, onCancel, onSaved }: CloudAccountFormProps) {
  const [name, setName] = useState('');
  const [credential, setCredential] = useState('');
  const [visible, setVisible] = useState(false);
  const [isDefault, setDefault] = useState(true);
  const [busy, setBusy] = useState<'opening' | 'login' | 'saving' | null>(null);
  const [opened, setOpened] = useState(false);
  const [error, setError] = useState('');
  const [loginId] = useState(() => crypto.randomUUID());
  const active = useRef(false);
  const ownsWindow = useRef(false);
  const site = loginSites[platform.key];
  const native = Boolean(site?.session && window.__TAURI_INTERNALS__?.invoke);

  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      if (ownsWindow.current) void api.cancelCloudLogin(platform.key, loginId).catch(() => {});
    };
  }, [platform.key, loginId]);

  async function openLogin() {
    setBusy('opening');
    setError('');
    try {
      if (native) {
        await api.openCloudLogin(platform.key, loginId);
        if (!active.current) {
          await api.cancelCloudLogin(platform.key, loginId);
          return;
        }
        ownsWindow.current = true;
      } else {
        const result = await api.systemOpen('url', site.url);
        if (!result.ok) throw new Error(result.message || '无法打开官网登录页。');
      }
      if (active.current) setOpened(true);
    } catch (cause) {
      if (active.current) setError(cause instanceof Error ? cause.message : '打开登录页失败，请重试。');
    } finally {
      if (active.current) setBusy(null);
    }
  }

  async function save(mode: 'window' | 'verify' | 'manual') {
    setBusy(mode === 'manual' ? 'saving' : 'login');
    setError('');
    try {
      const body = { platform: platform.key, name: name.trim(), credential: credential.trim(), is_default: isDefault };
      let savedName: string;
      if (mode === 'window') {
        savedName = await api.finishCloudLogin(platform.key, loginId, body.name, isDefault);
        ownsWindow.current = false;
      } else if (mode === 'verify') {
        savedName = (await api.loginCloudAccount({ ...body, login_id: loginId })).name;
      } else {
        savedName = (await api.createCloudAccount({ ...body, name: body.name || `${platform.label}账号` })).name;
      }
      if (active.current) onSaved(savedName, mode !== 'manual');
      if (active.current) onCancel();
    } catch (cause) {
      if (active.current) setError(cause instanceof Error ? cause.message : '登录失败，请重试。');
    } finally {
      if (active.current) setBusy(null);
    }
  }

  return (
    <div className="engine-config-box cloud-account-form">
      <div className="engine-config-grid">
        <div className="ml-field">
          <label htmlFor="cloud-platform">网盘平台</label>
          <Select
            id="cloud-platform" ariaLabel="网盘平台" value={platform.key} onChange={onPlatformChange} disabled={!!busy}
            options={platforms.filter((item) => item.supports_accounts !== false)
              .map((item) => ({ value: item.key, label: item.label }))}
          />
        </div>
        <label className="ml-field">
          <span>账号别名（可选）</span>
          <input value={name} onChange={(event) => setName(event.target.value)} placeholder="例如：工作账号" disabled={!!busy} />
        </label>
      </div>
      <label className="settings-checkbox">
        <input type="checkbox" checked={isDefault} onChange={(event) => setDefault(event.target.checked)} disabled={!!busy} />
        设为该平台默认账号
      </label>
      <p className="settings-hint">{native
        ? '在官网登录后关闭登录窗口，回到这里点「一键登录」，验证并将本次网盘会话保存在本机。'
        : site?.session ? '浏览器预览支持手动填写凭证。桌面端可在网页登录后直接一键登录。'
        : '在官网登录后，填写该平台的访问凭证，验证通过即可登录。'}</p>
      <div className="settings-actions">
        {site && <button type="button" className="ml-button sm" disabled={!!busy} onClick={() => void openLogin()}>
          <ExternalLink /><span>{busy === 'opening' ? '打开中…' : opened ? '重新打开登录页' : '打开登录页'}</span>
        </button>}
        {native && <button type="button" className="ml-button primary sm" disabled={!!busy || !opened} onClick={() => void save('window')}>
          <LogIn /><span>{busy === 'login' ? '正在验证…' : '一键登录'}</span>
        </button>}
      </div>
      <div className="stack-sm"><strong>{native ? '手动填写凭证' : '登录凭证'}</strong>
        <p className="settings-hint">{platform.auth_hint}</p>
        <div className="ml-field">
          <label htmlFor="cloud-login-credential">Cookie / Token 凭证</label>
          <div className="settings-credential">
            <input id="cloud-login-credential" type={visible ? 'text' : 'password'} value={credential}
              onChange={(event) => setCredential(event.target.value)} autoComplete="off" spellCheck={false} disabled={!!busy} />
            <button type="button" className="ml-button ghost sm" aria-label={visible ? '隐藏凭证' : '显示凭证'} aria-pressed={visible}
              onClick={() => setVisible(!visible)}>{visible ? <EyeOff /> : <Eye />}</button>
          </div>
        </div>
        <div className="settings-actions">
          <button type="button" className="ml-button primary sm" disabled={!!busy || !credential.trim()} onClick={() => void save('verify')}>
            <LogIn /><span>{busy === 'login' ? '正在验证…' : '验证并登录'}</span>
          </button>
          <button type="button" className="ml-button sm" disabled={!!busy || !credential.trim()} onClick={() => void save('manual')}>
            <KeyRound /><span>{busy === 'saving' ? '保存中…' : '仅保存凭证'}</span>
          </button>
        </div>
      </div>
      {error && <p className="settings-error" role="alert">{error}</p>}
      <div className="settings-actions">
        <button type="button" className="ml-button ghost sm" onClick={onCancel} disabled={!!busy}>取消添加</button>
      </div>
    </div>
  );
}
