import { useEffect, useRef, useState } from 'react';
import { api, type MusicAccount, type MusicLoginCode } from '@/api/client';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { useAppStore } from '@/store/useAppStore';
import { invalidateMusicSource } from '@/utils/viewCache';

const sites = [
  { name: 'QQ 音乐', url: 'https://y.qq.com/', hint: '在官网登录 QQ 或微信，会员歌曲可在原页查看客户端下载权限。' },
  { name: 'YouTube Music', url: 'https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fmusic.youtube.com%2F',
    hint: '在官网登录 Google 账号，Premium 歌曲可在支持离线的官方客户端保存。' },
];

/** 网易云扫码绑定本机下载，其他平台在自己的官网管理账号。 */
export function MusicAccounts() {
  const open = useAppStore((s) => s.systemOpen);
  const [account, setAccount] = useState<MusicAccount>();
  const [code, setCode] = useState<MusicLoginCode | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [confirmDisconnect, setConfirmDisconnect] = useState(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    let current = true;
    api.musicAccount().then((result) => { if (current) setAccount(result); })
      .catch((e: Error) => { if (current) setFeedback(e.message); });
    return () => { current = false; mounted.current = false; };
  }, []);

  useEffect(() => {
    if (!code) return;
    let current = true;
    let timer: number;
    const expires = window.setTimeout(() => {
      setFeedback('二维码已过期，请重新扫码');
      setCode(null);
    }, code.expires_in * 1000);
    async function check() {
      try {
        const { status } = await api.pollMusicLogin(code!.id);
        if (status === 'connected') {
          invalidateMusicSource('netease');
          if (current) {
            const result = await api.musicAccount();
            if (current) { setAccount(result); setFeedback('已连接，歌曲下载权限已更新'); setCode(null); }
          }
          return;
        }
        if (!current) return;
        if (status === 'expired') {
          setFeedback('二维码已过期，请重新扫码');
          setCode(null);
          return;
        }
        setFeedback(status === 'scanned' ? '已扫码，请在手机上确认登录' : '请使用网易云音乐 App 扫码');
      } catch (error) {
        if (current) setFeedback(error instanceof Error ? error.message : '无法查询扫码状态，正在重试');
      }
      if (current) timer = window.setTimeout(check, 2500);
    }
    timer = window.setTimeout(check, 1500);
    return () => {
      current = false;
      window.clearTimeout(expires);
      window.clearTimeout(timer);
      void api.cancelMusicLogin(code.id).catch(() => {});
    };
  }, [code]);

  async function act(action: 'login' | 'disconnect' | 'verify') {
    setBusy(true);
    setFeedback('');
    try {
      if (action === 'login') {
        const result = await api.startMusicLogin();
        if (mounted.current) { setCode(result); setFeedback('请使用网易云音乐 App 扫码'); }
        else await api.cancelMusicLogin(result.id);
      } else {
        const result = action === 'disconnect' ? await api.disconnectMusic() : await api.verifyMusicAccount();
        invalidateMusicSource('netease');
        if (mounted.current) {
          setAccount(result);
          setFeedback(action === 'disconnect' ? '已退出本机账号' : result.status === 'connected' ? '账号验证通过' : '请重新扫码登录');
        }
      }
    } catch (error) {
      if (mounted.current) setFeedback(error instanceof Error ? error.message : '操作失败，请重试');
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  return <>
    <div className="flat-row">
      <div className="flat-row-info">
        <strong>网易云音乐</strong>
        <small>{account?.status === 'connected' ? `已连接 · ${account.nickname}` : account?.status === 'expired' ? '登录已失效' :
          account ? '未登录 · 扫码后可下载账号有权限保存的歌曲' : '读取账号状态…'}</small>
        {account && !account.persistent && <small>登录仅在本次运行期间有效</small>}
        <small role="status">{feedback}</small>
      </div>
      {code && <img alt="网易云音乐登录二维码" src={code.qr_image} width={152} height={152} style={{ background: 'white' }} />}
      <div style={{ display: 'flex', gap: 6 }}>
        {code ? <button type="button" className="ml-button sm" onClick={() => { setCode(null); setFeedback('已取消扫码'); }}>取消扫码</button> :
          account?.status === 'connected' ? <>
            <button type="button" className="ml-button sm" disabled={busy} onClick={() => void act('verify')}>验证登录</button>
            <button type="button" className="ml-button sm" disabled={busy} onClick={() => setConfirmDisconnect(true)}>退出账号</button>
          </> : <button type="button" className="ml-button sm" disabled={busy} onClick={() => void act('login')}>{busy ? '正在获取…' : '扫码登录'}</button>}
      </div>
    </div>
    {sites.map((site) => <div className="flat-row" key={site.name}>
      <div className="flat-row-info"><strong>{site.name}</strong><small>{site.hint}</small></div>
      <button type="button" className="ml-button sm" aria-label={`登录 ${site.name} 官网`} onClick={() => void open('url', site.url)}>官网登录</button>
    </div>)}
    <ConfirmDialog
      open={confirmDisconnect}
      title="退出网易云音乐账号"
      description="退出后将无法下载仅会员或已购权限的歌曲，已下载文件不受影响。"
      confirmLabel="确认退出"
      tone="danger"
      busy={busy}
      onCancel={() => setConfirmDisconnect(false)}
      onConfirm={() => {
        setConfirmDisconnect(false);
        void act('disconnect');
      }}
    />
  </>;
}
