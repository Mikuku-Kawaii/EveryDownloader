import { useEffect, useRef, useState } from 'react';
import { ExternalLink, Eye, EyeOff, KeyRound, LogIn, QrCode, Upload } from 'lucide-react';
import { api, type MusicLoginCode } from '@/api/client';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { Select } from '@/components/ui/Select';
import { Segments } from '@/components/ui/Segments';
import type { MusicAccountsSnapshot, MusicPlatformStatus } from '@/types/api';
import { invalidateMusicSource } from '@/utils/viewCache';

type PlatformKey = 'netease' | 'qqmusic' | 'youtube_music';
type PanelMode =
  | { platform: 'netease'; mode: 'web' | 'qr' | 'cookie' }
  | { platform: 'qqmusic'; mode: 'web' | 'cookie' }
  | { platform: 'youtube_music'; mode: 'config' }
  | null;

const emptyPlatform: MusicPlatformStatus = { status: 'signed_out', nickname: '', persistent: true };

const browserOptions = [
  { value: 'edge', label: 'Microsoft Edge' },
  { value: 'chrome', label: 'Google Chrome' },
  { value: 'firefox', label: 'Mozilla Firefox' },
  { value: 'brave', label: 'Brave' },
  { value: 'opera', label: 'Opera' },
];

function StatusBadge({ account }: { account?: MusicPlatformStatus }) {
  if (!account) return <span className="badge neutral">读取中</span>;
  if (account.status === 'connected') return <span className="badge success">已连接</span>;
  if (account.status === 'expired') return <span className="badge warn">登录已失效</span>;
  return <span className="badge neutral">未登录</span>;
}

/** 网易云音乐 / QQ 音乐 / YouTube Music 三平台统一账号绑定与验证中心。 */
export function MusicAccounts() {
  const native = Boolean(window.__TAURI_INTERNALS__?.invoke);
  const [accounts, setAccounts] = useState<MusicAccountsSnapshot>();
  const [panel, setPanel] = useState<PanelMode>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<Partial<Record<PlatformKey, { text: string; isError?: boolean }>>>({});
  const [confirmTarget, setConfirmTarget] = useState<PlatformKey | null>(null);

  // 网易云扫码 & Cookie 状态
  const [code, setCode] = useState<MusicLoginCode | null>(null);
  const [neteaseCookie, setNeteaseCookie] = useState('');
  const [showNeteaseCookie, setShowNeteaseCookie] = useState(false);

  // QQ 音乐 Cookie 状态
  const [qqCookie, setQqCookie] = useState('');
  const [showQqCookie, setShowQqCookie] = useState(false);

  // 原生无痕网页登录窗口跟踪
  const webWindowsRef = useRef<Record<'netease' | 'qqmusic', string | null>>({
    netease: null,
    qqmusic: null,
  });

  // YouTube Music 配置状态
  const [ytMode, setYtMode] = useState<'browser' | 'cookies_txt'>('browser');
  const [ytBrowser, setYtBrowser] = useState('edge');
  const [ytCookiesTxt, setYtCookiesTxt] = useState('');
  const cookiesFileInput = useRef<HTMLInputElement>(null);
  const mounted = useRef(false);

  const setPlatformNote = (platform: PlatformKey, text: string, isError = false) => {
    if (!mounted.current) return;
    setFeedback((prev) => ({ ...prev, [platform]: text ? { text, isError } : undefined }));
  };

  const loadAccounts = async () => {
    try {
      const res = await api.musicAccounts();
      if (mounted.current) setAccounts(res);
    } catch {
      try {
        const netease = await api.musicAccount();
        if (mounted.current) {
          setAccounts({
            netease,
            qqmusic: { ...emptyPlatform },
            youtube_music: { ...emptyPlatform },
          });
        }
      } catch (e) {
        if (mounted.current) {
          setPlatformNote('netease', e instanceof Error ? e.message : '无法读取音乐账号状态', true);
        }
      }
    }
  };

  useEffect(() => {
    mounted.current = true;
    void loadAccounts();
    return () => {
      mounted.current = false;
      for (const platform of ['netease', 'qqmusic'] as const) {
        const id = webWindowsRef.current[platform];
        if (id) void api.cancelMusicLoginCmd(platform, id).catch(() => {});
      }
    };
  }, []);

  // 网易云二维码轮询
  useEffect(() => {
    if (!code) return;
    let current = true;
    let timer: number;
    const expires = window.setTimeout(() => {
      setPlatformNote('netease', '二维码已过期，可重新扫码或改用「网页一键登录」', true);
      setCode(null);
    }, code.expires_in * 1000);

    async function check() {
      try {
        const { status } = await api.pollMusicLogin(code!.id);
        if (status === 'connected') {
          invalidateMusicSource('netease');
          if (current) {
            setCode(null);
            setPanel(null);
            setPlatformNote('netease', '已连接，歌曲下载权限已更新');
            await loadAccounts();
          }
          return;
        }
        if (!current) return;
        if (status === 'expired') {
          setPlatformNote('netease', '二维码已过期，请重新扫码或切换登录方式', true);
          setCode(null);
          return;
        }
        setPlatformNote('netease', status === 'scanned' ? '已扫码，请在手机网易云 App 确认登录' : '请使用网易云音乐 App 扫码');
      } catch (error) {
        if (current) {
          const msg = error instanceof Error ? error.message : '无法查询扫码状态';
          setPlatformNote('netease', msg, true);
          if (msg.includes('风控')) {
            setCode(null);
            return;
          }
        }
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

  async function startQrLogin() {
    setBusy('netease:qr');
    setPlatformNote('netease', '');
    try {
      const result = await api.startMusicLogin();
      if (mounted.current) {
        setCode(result);
        setPanel({ platform: 'netease', mode: 'qr' });
        setPlatformNote('netease', '请使用网易云音乐 App 扫码');
      } else {
        await api.cancelMusicLogin(result.id);
      }
    } catch (error) {
      setPlatformNote('netease', error instanceof Error ? error.message : '获取二维码失败，请尝试网页一键登录', true);
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  async function openWebLogin(platform: 'netease' | 'qqmusic') {
    const prevId = webWindowsRef.current[platform];
    if (prevId) {
      await api.cancelMusicLoginCmd(platform, prevId).catch(() => {});
      webWindowsRef.current[platform] = null;
    }
    const id = crypto.randomUUID();
    setBusy(`${platform}:web-open`);
    setPlatformNote(platform, '');
    try {
      await api.openMusicLogin(platform, id);
      if (!mounted.current) {
        await api.cancelMusicLoginCmd(platform, id).catch(() => {});
        return;
      }
      webWindowsRef.current[platform] = id;
      setPanel({ platform, mode: 'web' });
      setPlatformNote(platform, '请在弹出的登录窗口完成登录，保持窗口打开并点击下方「完成登录」');
    } catch (error) {
      setPlatformNote(platform, error instanceof Error ? error.message : '无法打开登录窗口', true);
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  async function finishWebLogin(platform: 'netease' | 'qqmusic') {
    const id = webWindowsRef.current[platform];
    if (!id) {
      await openWebLogin(platform);
      return;
    }
    setBusy(`${platform}:web-finish`);
    setPlatformNote(platform, '');
    try {
      const nickname = await api.finishMusicLogin(platform, id);
      webWindowsRef.current[platform] = null;
      if (mounted.current) {
        setPanel(null);
        invalidateMusicSource(platform);
        setPlatformNote(platform, `已连接 · ${nickname}`);
        await loadAccounts();
      }
    } catch (error) {
      setPlatformNote(platform, error instanceof Error ? error.message : '登录验证失败，请确认已在窗口内登录', true);
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  async function cancelWebLogin(platform: 'netease' | 'qqmusic') {
    const id = webWindowsRef.current[platform];
    webWindowsRef.current[platform] = null;
    if (panel?.platform === platform && panel.mode === 'web') setPanel(null);
    if (id) await api.cancelMusicLoginCmd(platform, id).catch(() => {});
  }

  async function submitCookie(platform: 'netease' | 'qqmusic') {
    const raw = platform === 'netease' ? neteaseCookie.trim() : qqCookie.trim();
    if (!raw) return;
    setBusy(`${platform}:cookie`);
    setPlatformNote(platform, '');
    try {
      const updated =
        platform === 'netease' ? await api.loginNeteaseCookie(raw) : await api.loginQqmusicCookie(raw);
      invalidateMusicSource(platform);
      if (mounted.current) {
        if (platform === 'netease') setNeteaseCookie('');
        else setQqCookie('');
        setPanel(null);
        setPlatformNote(platform, `已连接 · ${updated.nickname}`);
        await loadAccounts();
      }
    } catch (error) {
      setPlatformNote(platform, error instanceof Error ? error.message : 'Cookie 验证失败，请检查内容', true);
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  async function saveYoutube(verify: boolean) {
    setBusy(`youtube_music:${verify ? 'verify' : 'save'}`);
    setPlatformNote('youtube_music', '');
    try {
      const res = await api.saveYoutubeMusicConfig({
        mode: ytMode,
        browser: ytBrowser,
        cookies_txt: ytCookiesTxt,
        verify,
      });
      invalidateMusicSource('youtube_channels');
      if (mounted.current) {
        setPanel(null);
        setPlatformNote('youtube_music', res.detail || `已连接 · ${res.nickname}`);
        await loadAccounts();
      }
    } catch (error) {
      setPlatformNote('youtube_music', error instanceof Error ? error.message : 'YouTube Music 配置验证失败', true);
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  async function verifyPlatform(platform: PlatformKey) {
    setBusy(`${platform}:verify`);
    setPlatformNote(platform, '');
    try {
      if (platform === 'netease') {
        const res = await api.verifyMusicAccount();
        invalidateMusicSource('netease');
        setPlatformNote('netease', res.status === 'connected' ? '账号验证通过' : '登录已失效，请重新登录', res.status !== 'connected');
      } else if (platform === 'qqmusic') {
        const res = await api.verifyQqmusicAccount();
        invalidateMusicSource('qqmusic');
        setPlatformNote('qqmusic', res.status === 'connected' ? '账号验证通过' : '登录已失效，请重新登录', res.status !== 'connected');
      } else {
        const res = await api.verifyYoutubeMusic();
        setPlatformNote('youtube_music', res.detail || 'YouTube Music 会话验证通过');
      }
      await loadAccounts();
    } catch (error) {
      setPlatformNote(platform, error instanceof Error ? error.message : '验证失败，请重试', true);
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  async function disconnectPlatform(platform: PlatformKey) {
    setBusy(`${platform}:disconnect`);
    setPlatformNote(platform, '');
    try {
      if (platform === 'netease') await api.disconnectMusic();
      else if (platform === 'qqmusic') await api.disconnectQqmusic();
      else await api.disconnectYoutubeMusic();
      invalidateMusicSource(platform === 'youtube_music' ? 'youtube_channels' : platform);
      if (panel?.platform === platform) setPanel(null);
      setCode(null);
      setPlatformNote(platform, '已退出本机账号');
      await loadAccounts();
    } catch (error) {
      setPlatformNote(platform, error instanceof Error ? error.message : '退出失败，请重试', true);
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  const netease = accounts?.netease;
  const qqmusic = accounts?.qqmusic;
  const ytMusic = accounts?.youtube_music;
  const disconnectNames: Record<PlatformKey, string> = {
    netease: '网易云音乐账号',
    qqmusic: 'QQ 音乐账号',
    youtube_music: 'YouTube Music 会话配置',
  };

  return (
    <>
      {/* 1. 网易云音乐 */}
      <div className="flat-row">
        <div className="flat-row-info grow">
          <div className="line wrap">
            <strong>网易云音乐</strong>
            <StatusBadge account={netease} />
            {netease?.status === 'connected' && netease.nickname && <small>{netease.nickname}</small>}
          </div>
          <small>
            {netease?.status === 'connected'
              ? '直连优先校验，支持下载账号权限内的无损与会员歌曲。'
              : '支持内置网页一键登录、扫码登录（已适配新版接口）或导入 MUSIC_U Cookie。'}
          </small>
          {feedback.netease && (
            <small role="status" className={feedback.netease.isError ? 'settings-error' : ''}>
              {feedback.netease.text}
            </small>
          )}
        </div>
        <div className="actions">
          {netease?.status === 'connected' ? (
            <>
              <button type="button" className="ml-button sm" disabled={!!busy} onClick={() => void verifyPlatform('netease')}>
                {busy === 'netease:verify' ? '验证中…' : '验证登录'}
              </button>
              <button type="button" className="ml-button sm danger-ghost" disabled={!!busy} onClick={() => setConfirmTarget('netease')}>
                退出账号
              </button>
            </>
          ) : (
            <>
              {native && (
                <button
                  type="button"
                  className="ml-button sm primary"
                  disabled={!!busy}
                  onClick={() => void openWebLogin('netease')}
                >
                  <LogIn />
                  {busy === 'netease:web-open' ? '打开中…' : '网页一键登录'}
                </button>
              )}
              <button type="button" className="ml-button sm" disabled={!!busy} onClick={() => void startQrLogin()}>
                <QrCode />
                {busy === 'netease:qr' ? '获取中…' : '扫码登录'}
              </button>
              <button
                type="button"
                className="ml-button sm"
                disabled={!!busy}
                onClick={() => {
                  setCode(null);
                  setPanel(panel?.platform === 'netease' && panel.mode === 'cookie' ? null : { platform: 'netease', mode: 'cookie' });
                }}
              >
                <KeyRound />
                导入 Cookie
              </button>
            </>
          )}
        </div>
      </div>

      {panel?.platform === 'netease' && panel.mode === 'qr' && (
        <div className="engine-config-box cloud-account-form">
          <div className="line wrap" style={{ alignItems: 'center', gap: 16 }}>
            {code && (
              <img
                alt="网易云音乐登录二维码"
                src={code.qr_image}
                width={136}
                height={136}
                style={{ background: 'white', borderRadius: 8, padding: 6 }}
              />
            )}
            <div className="stack-sm grow">
              <strong>使用网易云音乐 App 扫码确认</strong>
              <p className="settings-hint">若提示风控校验或长时间无反应，建议改用「网页一键登录」或直接导入 MUSIC_U。</p>
              <div className="settings-actions">
                {native && (
                  <button type="button" className="ml-button sm primary" onClick={() => { setCode(null); void openWebLogin('netease'); }}>
                    切换网页一键登录
                  </button>
                )}
                <button
                  type="button"
                  className="ml-button sm"
                  onClick={() => { setCode(null); setPanel({ platform: 'netease', mode: 'cookie' }); }}
                >
                  改为导入 Cookie
                </button>
                <button type="button" className="ml-button ghost sm" onClick={() => { setCode(null); setPanel(null); }}>
                  取消扫码
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {panel?.platform === 'netease' && panel.mode === 'web' && (
        <div className="engine-config-box cloud-account-form">
          <strong>网易云音乐内置网页登录</strong>
          <p className="settings-hint">在弹出的官方页面完成登录后，请保持该窗口不要关闭，回到这里点击「完成登录」。</p>
          <div className="settings-actions">
            <button type="button" className="ml-button sm primary" disabled={!!busy} onClick={() => void finishWebLogin('netease')}>
              <LogIn />
              {busy === 'netease:web-finish' ? '正在验证…' : '完成登录'}
            </button>
            <button type="button" className="ml-button sm" disabled={!!busy} onClick={() => void openWebLogin('netease')}>
              <ExternalLink />
              重新打开登录窗
            </button>
            <button type="button" className="ml-button ghost sm" disabled={!!busy} onClick={() => void cancelWebLogin('netease')}>
              取消
            </button>
          </div>
        </div>
      )}

      {panel?.platform === 'netease' && panel.mode === 'cookie' && (
        <div className="engine-config-box cloud-account-form">
          <div className="ml-field">
            <label htmlFor="netease-cookie-input">网易云 MUSIC_U 或完整 Cookie 串</label>
            <div className="settings-credential">
              <input
                id="netease-cookie-input"
                type={showNeteaseCookie ? 'text' : 'password'}
                value={neteaseCookie}
                placeholder="粘贴 MUSIC_U=... 或纯 token 值"
                onChange={(e) => setNeteaseCookie(e.target.value)}
                autoComplete="off"
                spellCheck={false}
                disabled={!!busy}
              />
              <button
                type="button"
                className="ml-button ghost sm"
                aria-label={showNeteaseCookie ? '隐藏凭据' : '显示凭据'}
                onClick={() => setShowNeteaseCookie(!showNeteaseCookie)}
              >
                {showNeteaseCookie ? <EyeOff /> : <Eye />}
              </button>
            </div>
          </div>
          <div className="settings-actions">
            <button
              type="button"
              className="ml-button sm primary"
              disabled={!!busy || !neteaseCookie.trim()}
              onClick={() => void submitCookie('netease')}
            >
              <LogIn />
              {busy === 'netease:cookie' ? '验证中…' : '验证并登录'}
            </button>
            <button type="button" className="ml-button ghost sm" disabled={!!busy} onClick={() => setPanel(null)}>
              取消
            </button>
          </div>
        </div>
      )}

      {/* 2. QQ 音乐 */}
      <div className="flat-row">
        <div className="flat-row-info grow">
          <div className="line wrap">
            <strong>QQ 音乐</strong>
            <StatusBadge account={qqmusic} />
            {qqmusic?.status === 'connected' && qqmusic.nickname && <small>{qqmusic.nickname}</small>}
          </div>
          <small>
            {qqmusic?.status === 'connected'
              ? '已绑定本机加密会话，可在搜索与下载中携带当前账号权限。'
              : '支持内置官网一键登录（QQ / 微信扫码）或导入 y.qq.com 登录 Cookie。'}
          </small>
          {feedback.qqmusic && (
            <small role="status" className={feedback.qqmusic.isError ? 'settings-error' : ''}>
              {feedback.qqmusic.text}
            </small>
          )}
        </div>
        <div className="actions">
          {qqmusic?.status === 'connected' ? (
            <>
              <button type="button" className="ml-button sm" disabled={!!busy} onClick={() => void verifyPlatform('qqmusic')}>
                {busy === 'qqmusic:verify' ? '验证中…' : '验证登录'}
              </button>
              <button type="button" className="ml-button sm danger-ghost" disabled={!!busy} onClick={() => setConfirmTarget('qqmusic')}>
                退出账号
              </button>
            </>
          ) : (
            <>
              {native && (
                <button
                  type="button"
                  className="ml-button sm primary"
                  disabled={!!busy}
                  onClick={() => void openWebLogin('qqmusic')}
                >
                  <LogIn />
                  {busy === 'qqmusic:web-open' ? '打开中…' : '网页一键登录'}
                </button>
              )}
              <button
                type="button"
                className="ml-button sm"
                disabled={!!busy}
                onClick={() =>
                  setPanel(panel?.platform === 'qqmusic' && panel.mode === 'cookie' ? null : { platform: 'qqmusic', mode: 'cookie' })
                }
              >
                <KeyRound />
                导入 Cookie
              </button>
            </>
          )}
        </div>
      </div>

      {panel?.platform === 'qqmusic' && panel.mode === 'web' && (
        <div className="engine-config-box cloud-account-form">
          <strong>QQ 音乐内置网页登录</strong>
          <p className="settings-hint">请在打开的 QQ 音乐网页中用 QQ 或微信扫码登录，保持窗口打开并点击「完成登录」。</p>
          <div className="settings-actions">
            <button type="button" className="ml-button sm primary" disabled={!!busy} onClick={() => void finishWebLogin('qqmusic')}>
              <LogIn />
              {busy === 'qqmusic:web-finish' ? '正在验证…' : '完成登录'}
            </button>
            <button type="button" className="ml-button sm" disabled={!!busy} onClick={() => void openWebLogin('qqmusic')}>
              <ExternalLink />
              重新打开登录窗
            </button>
            <button type="button" className="ml-button ghost sm" disabled={!!busy} onClick={() => void cancelWebLogin('qqmusic')}>
              取消
            </button>
          </div>
        </div>
      )}

      {panel?.platform === 'qqmusic' && panel.mode === 'cookie' && (
        <div className="engine-config-box cloud-account-form">
          <div className="ml-field">
            <label htmlFor="qqmusic-cookie-input">QQ 音乐登录 Cookie（需包含 uin 与 qqmusic_key / qm_keyst）</label>
            <div className="settings-credential">
              <input
                id="qqmusic-cookie-input"
                type={showQqCookie ? 'text' : 'password'}
                value={qqCookie}
                placeholder="粘贴浏览器中 y.qq.com 的完整 Cookie"
                onChange={(e) => setQqCookie(e.target.value)}
                autoComplete="off"
                spellCheck={false}
                disabled={!!busy}
              />
              <button
                type="button"
                className="ml-button ghost sm"
                aria-label={showQqCookie ? '隐藏凭据' : '显示凭据'}
                onClick={() => setShowQqCookie(!showQqCookie)}
              >
                {showQqCookie ? <EyeOff /> : <Eye />}
              </button>
            </div>
          </div>
          <div className="settings-actions">
            <button
              type="button"
              className="ml-button sm primary"
              disabled={!!busy || !qqCookie.trim()}
              onClick={() => void submitCookie('qqmusic')}
            >
              <LogIn />
              {busy === 'qqmusic:cookie' ? '验证中…' : '验证并登录'}
            </button>
            <button type="button" className="ml-button ghost sm" disabled={!!busy} onClick={() => setPanel(null)}>
              取消
            </button>
          </div>
        </div>
      )}

      {/* 3. YouTube Music */}
      <div className="flat-row">
        <div className="flat-row-info grow">
          <div className="line wrap">
            <strong>YouTube Music</strong>
            <StatusBadge account={ytMusic} />
            {ytMusic?.status === 'connected' && ytMusic.nickname && <small>{ytMusic.nickname}</small>}
          </div>
          <small>
            {ytMusic?.status === 'connected'
              ? ytMusic.detail || '已接入 yt-dlp 认证会话，可用于需登录音轨与会员音频解析下载。'
              : 'Google 会拦截内嵌网页登录，推荐复用本机已登录浏览器会话或导入 cookies.txt。'}
          </small>
          {feedback.youtube_music && (
            <small role="status" className={feedback.youtube_music.isError ? 'settings-error' : ''}>
              {feedback.youtube_music.text}
            </small>
          )}
        </div>
        <div className="actions">
          {ytMusic?.status === 'connected' && (
            <>
              <button type="button" className="ml-button sm" disabled={!!busy} onClick={() => void verifyPlatform('youtube_music')}>
                {busy === 'youtube_music:verify' ? '验证中…' : '验证登录'}
              </button>
              <button type="button" className="ml-button sm danger-ghost" disabled={!!busy} onClick={() => setConfirmTarget('youtube_music')}>
                退出账号
              </button>
            </>
          )}
          <button
            type="button"
            className={ytMusic?.status === 'connected' ? 'ml-button sm' : 'ml-button sm primary'}
            disabled={!!busy}
            onClick={() =>
              setPanel(panel?.platform === 'youtube_music' ? null : { platform: 'youtube_music', mode: 'config' })
            }
          >
            {panel?.platform === 'youtube_music' ? '收起配置' : '配置认证'}
          </button>
        </div>
      </div>

      {panel?.platform === 'youtube_music' && (
        <div className="engine-config-box cloud-account-form">
          <div className="line wrap">
            <strong className="grow">YouTube Music 会话接入方式</strong>
            <Segments variant="pills" ariaLabel="YouTube Music 接入方式">
              <button type="button" aria-pressed={ytMode === 'browser'} onClick={() => setYtMode('browser')}>
                读取本机浏览器
              </button>
              <button type="button" aria-pressed={ytMode === 'cookies_txt'} onClick={() => setYtMode('cookies_txt')}>
                导入 cookies.txt
              </button>
            </Segments>
          </div>

          {ytMode === 'browser' ? (
            <>
              <div className="ml-field">
                <label htmlFor="yt-browser-select">选择已登录 Google / YouTube 的本机浏览器</label>
                <Select
                  id="yt-browser-select"
                  ariaLabel="选择本机浏览器"
                  value={ytBrowser}
                  onChange={setYtBrowser}
                  disabled={!!busy}
                  options={browserOptions}
                />
              </div>
              <p className="settings-hint">
                若验证提示 Cookie 数据库被占用，请先完全关闭该浏览器窗口再验证，或改用 Netscape 格式的 cookies.txt。
              </p>
            </>
          ) : (
            <div className="stack-sm">
              <div className="line">
                <label htmlFor="yt-cookies-txt" className="grow">
                  Netscape 格式 cookies.txt 内容（支持粘贴或选择文件）
                </label>
                <input
                  ref={cookiesFileInput}
                  type="file"
                  accept=".txt,text/plain"
                  hidden
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (!file) return;
                    void file.text().then((text) => setYtCookiesTxt(text));
                    e.target.value = '';
                  }}
                />
                <button
                  type="button"
                  className="ml-button sm"
                  disabled={!!busy}
                  onClick={() => cookiesFileInput.current?.click()}
                >
                  <Upload />
                  选择文件
                </button>
              </div>
              <textarea
                id="yt-cookies-txt"
                value={ytCookiesTxt}
                onChange={(e) => setYtCookiesTxt(e.target.value)}
                placeholder={'# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t...'}
                spellCheck={false}
                disabled={!!busy}
              />
            </div>
          )}

          <div className="settings-actions">
            <button
              type="button"
              className="ml-button sm primary"
              disabled={!!busy || (ytMode === 'cookies_txt' && !ytCookiesTxt.trim())}
              onClick={() => void saveYoutube(true)}
            >
              <LogIn />
              {busy === 'youtube_music:verify' ? '正在验证…' : '验证并保存'}
            </button>
            <button
              type="button"
              className="ml-button sm"
              disabled={!!busy || (ytMode === 'cookies_txt' && !ytCookiesTxt.trim())}
              onClick={() => void saveYoutube(false)}
            >
              {busy === 'youtube_music:save' ? '保存中…' : '仅保存配置'}
            </button>
            <button type="button" className="ml-button ghost sm" disabled={!!busy} onClick={() => setPanel(null)}>
              取消
            </button>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={confirmTarget !== null}
        title={confirmTarget ? `退出${disconnectNames[confirmTarget]}` : ''}
        description="退出后将清除本机保存的加密登录凭证，已下载的文件不受影响。"
        confirmLabel="确认退出"
        tone="danger"
        busy={!!busy}
        onCancel={() => setConfirmTarget(null)}
        onConfirm={() => {
          const target = confirmTarget;
          setConfirmTarget(null);
          if (target) void disconnectPlatform(target);
        }}
      />
    </>
  );
}
