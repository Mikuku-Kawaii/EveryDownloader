import { useState } from 'react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { AppSettings } from '@/types/api';
import { InlineAlert } from '@/components/ui/InlineAlert';

export interface FormState {
  draft: AppSettings;
  update: (patch: Partial<AppSettings>) => void;
}

type Secret =
  | 'tmdb_api_key'
  | 'subhd_cookie'
  | 'bilibili_cookie'
  | 'qbit_password'
  | 'slskd_api_key'
  | 'aria2_rpc_secret';

export function SecretField({ name, label, form }: { name: Secret; label: string; form: FormState }) {
  const saved = useAppStore((s) => s.settings[`has_${name}`]);
  const [confirm, setConfirm] = useState(false);
  async function clear() {
    setConfirm(false);
    try {
      const result = await api.patchSettings({ [name]: null });
      useAppStore.setState((s) => ({
        settings: { ...s.settings, [name]: '', ['has_' + name]: result[`has_${name}`] },
      }));
      form.update({ [name]: '' });
      useAppStore.getState().showToast('已清除 ' + label, 'success');
    } catch (e) {
      useAppStore.getState().showToast(e instanceof Error ? e.message : '清除密钥失败', 'error');
    }
  }
  return (
    <div className="stack-sm">
      <div className="line">
        <strong>{label}</strong>
        {saved && <span className="badge success">已加密保存（DPAPI）</span>}
      </div>
      <div className="line">
        <input
          type="password"
          className="grow"
          autoComplete="new-password"
          aria-label={label}
          value={form.draft[name] || ''}
          placeholder={saved ? '留空保留原密钥' : '尚未配置'}
          onChange={(e) => form.update({ [name]: e.target.value })}
        />
        {saved && (
          <button className="ml-button sm danger-ghost" onClick={() => setConfirm(true)}>
            清除密钥
          </button>
        )}
      </div>
      {confirm && (
        <InlineAlert
          level="warn"
          actions={[
            { label: '取消', onClick: () => setConfirm(false) },
            { label: '确认清除', onClick: clear },
          ]}
        >
          将立即清除已保存的 {label}。
        </InlineAlert>
      )}
    </div>
  );
}

export function TextField({ name, label, form }: { name: keyof AppSettings; label: string; form: FormState }) {
  return (
    <label className="ml-field">
      <span>{label}</span>
      <input value={String(form.draft[name] ?? '')} onChange={(e) => form.update({ [name]: e.target.value })} />
    </label>
  );
}
