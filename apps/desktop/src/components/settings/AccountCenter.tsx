import { useState } from 'react';
import { Plus } from 'lucide-react';
import { api } from '@/api/client';
import { CloudAccountForm } from '@/components/CloudAccountForm';
import { MusicAccounts } from '@/components/MusicAccounts';
import { Refresh } from '@/components/MediaTools';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { useAppStore } from '@/store/useAppStore';
import { deleteViewCache } from '@/utils/viewCache';
import { useViewQuery } from '@/utils/useViewQuery';

export function AccountCenter() {
  const [platform, setPlatform] = useState('');
  const [adding, setAdding] = useState(false);
  const [confirm, setConfirm] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const sites = useViewQuery('settings:platforms', api.listCloudPlatforms, { maxAgeMs: 0 });
  const accounts = useViewQuery('settings:accounts', api.listCloudAccounts, { maxAgeMs: 0 });
  const platforms = sites.data?.platforms.filter((p) => p.supports_accounts !== false) || [];
  const selected = platforms.find((p) => p.key === platform) || platforms[0];
  const items = accounts.data?.items || [];
  const keys = Array.from(new Set(items.map((a) => a.platform)));
  const confirmAccount = items.find((a) => a.id === confirm) ?? null;
  function refresh() {
    sites.refresh();
    accounts.refresh();
    deleteViewCache('directory:accounts');
  }
  async function manage(id: string, mode: 'test' | 'default' | 'delete') {
    setBusy(true);
    setMessage('');
    try {
      if (mode === 'test') {
        const res = await api.testCloudAccount(id);
        if (!res.ok || !res.connected) throw new Error(res.message || '账号连接失败');
        useAppStore.getState().showToast(res.account_info || res.message || '连接成功', 'success');
      } else {
        if (mode === 'delete') await api.deleteCloudAccount(id);
        else await api.updateCloudAccount(id, { is_default: true });
        refresh();
      }
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '账号操作失败');
    } finally {
      setBusy(false);
      setConfirm('');
    }
  }
  return (
    <>
      <section className="ed-card pref-group">
        <h3>音乐账号</h3>
        <MusicAccounts />
      </section>
      <section className="ed-card pref-group stack">
        <div className="line">
          <h3 className="grow">网盘账号 · {items.length}</h3>
          <button
            className="ml-button sm primary"
            aria-expanded={adding}
            aria-controls="cloud-account-form"
            disabled={!selected}
            onClick={() => setAdding(!adding)}
          >
            <Plus />
            {adding ? '收起表单' : '添加网盘账号'}
          </button>
          <Refresh busy={sites.loading || accounts.loading} onClick={refresh} />
        </div>
        {(message || sites.error || accounts.error) && (
          <InlineAlert level="danger" actions={[{ label: '重试', onClick: refresh }]}>
            {message || sites.error?.message || accounts.error?.message}
          </InlineAlert>
        )}
        <div className="chips">
          {platforms.map((p) => (
            <button
              key={p.key}
              aria-pressed={adding && selected?.key === p.key}
              onClick={() => {
                setPlatform(p.key);
                setAdding(true);
              }}
            >
              {p.label} · {p.account_count}
            </button>
          ))}
        </div>
        {adding && selected && (
          <div id="cloud-account-form">
            <CloudAccountForm
              key={selected.key}
              platform={selected}
              platforms={platforms}
              onPlatformChange={setPlatform}
              onCancel={() => setAdding(false)}
              onSaved={(name, verified) => {
                useAppStore.getState().showToast((verified ? '已登录 ' : '凭证已保存 ') + name, 'success');
                refresh();
              }}
            />
          </div>
        )}
        {!items.length && <small>添加网盘账号后，可在分享目录解析时切换账号。</small>}
        {keys.map((key) => (
          <div key={key}>
            <h3>
              {platforms.find((p) => p.key === key)?.label ||
                items.find((a) => a.platform === key)?.platform_label ||
                key}
            </h3>
            {items
              .filter((a) => a.platform === key)
              .map((a) => (
                <div key={a.id}>
                  <div className="flat-row cloud-account-row">
                    <div className="flat-row-info grow">
                      <strong className="ellipsis" title={a.name}>{a.name}</strong>
                      <small className="ellipsis">{a.credential_preview}</small>
                    </div>
                    <button disabled={busy} className="ml-button sm" onClick={() => void manage(a.id, 'test')}>
                      测试连通
                    </button>
                    {a.is_default ? (
                      <span className="badge success">默认账号</span>
                    ) : (
                      <button disabled={busy} className="ml-button sm" onClick={() => void manage(a.id, 'default')}>
                        设为默认
                      </button>
                    )}
                    <button disabled={busy} className="ml-button sm danger-ghost" onClick={() => setConfirm(a.id)}>
                      删除
                    </button>
                  </div>
                </div>
              ))}
          </div>
        ))}
      </section>
      <ConfirmDialog
        open={Boolean(confirmAccount)}
        title="删除网盘凭证"
        description={confirmAccount ? `从本机移除「${confirmAccount.name}」的凭证？` : ''}
        confirmLabel="确认删除"
        tone="danger"
        busy={busy}
        onCancel={() => setConfirm('')}
        onConfirm={() => {
          if (confirmAccount) void manage(confirmAccount.id, 'delete');
        }}
      />
    </>
  );
}
