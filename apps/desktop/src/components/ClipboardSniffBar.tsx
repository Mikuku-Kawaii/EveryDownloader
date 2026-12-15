import { useCallback, useEffect, useRef, useState } from 'react';
import { ClipboardCheck, Cloud, Download, Magnet, Play, X } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { SniffResponse } from '@/types/api';
import { deriveTorrentTitle, readClipboardSafe } from '@/utils/clipboard';

interface CapturedClip {
  rawText: string;
  sniff: SniffResponse;
}

/**
 * 全局剪贴板抓取与智能识别浮条：
 * - 开启 clipboard_sniff_enabled 时，在窗口聚焦/可见与定时轮询中自动检测剪贴板变化；
 * - 响应顶部 + 菜单的手动「抓取剪贴板链接」触发（clipboardGrabNonce）。
 */
export function ClipboardSniffBar() {
  const backendOnline = useAppStore((s) => s.backendOnline);
  const enabled = useAppStore((s) => s.settings.clipboard_sniff_enabled);
  const btEngine = useAppStore((s) => s.settings.bt_engine);
  const grabNonce = useAppStore((s) => s.clipboardGrabNonce);
  const setActiveStage = useAppStore((s) => s.setActiveStage);
  const setPendingStreamUrl = useAppStore((s) => s.setPendingStreamUrl);
  const setPendingCloudShare = useAppStore((s) => s.setPendingCloudShare);
  const openAsmrDialog = useAppStore((s) => s.openAsmrDialog);
  const openTorrentDialog = useAppStore((s) => s.openTorrentDialog);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const showToast = useAppStore((s) => s.showToast);

  const [captured, setCaptured] = useState<CapturedClip | null>(null);
  const lastSeenRef = useRef<string>('');
  const checkingRef = useRef<boolean>(false);

  const inspectClipboard = useCallback(
    async (manual: boolean) => {
      if (checkingRef.current) return;
      checkingRef.current = true;
      try {
        const text = await readClipboardSafe();
        if (!text) {
          if (manual) showToast('剪贴板为空或暂无可读文本', 'warn');
          return;
        }
        if (!manual && text === lastSeenRef.current) {
          return;
        }
        lastSeenRef.current = text;
        const sniff = await api.sniff(text);
        if (sniff.matched && sniff.normalized_url) {
          setCaptured({ rawText: text, sniff });
          if (manual) {
            showToast(`已抓取：${sniff.title || sniff.engine_badge || '媒体链接'}`, 'success');
          }
        } else if (manual) {
          showToast('剪贴板未检测到磁力、种子、流媒体或网盘链接', 'info');
        }
      } catch {
        if (manual) showToast('读取或识别剪贴板失败', 'error');
      } finally {
        checkingRef.current = false;
      }
    },
    [showToast],
  );

  // 手动点击「抓取剪贴板链接」立即执行
  useEffect(() => {
    if (grabNonce === 0) return;
    void inspectClipboard(true);
  }, [grabNonce, inspectClipboard]);

  // 自动监听剪贴板：窗口聚焦、可见变化与低频轮询
  useEffect(() => {
    if (!backendOnline || !enabled) return;
    let alive = true;

    // 首次启动先静默记录当前剪贴板内容，避免每次一打开软件就弹旧内容
    void readClipboardSafe().then((initial) => {
      if (alive && initial && !lastSeenRef.current) {
        lastSeenRef.current = initial;
      }
    });

    const onFocus = () => {
      if (document.visibilityState === 'visible') {
        void inspectClipboard(false);
      }
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onFocus);
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void inspectClipboard(false);
      }
    }, 2600);

    return () => {
      alive = false;
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onFocus);
      window.clearInterval(timer);
    };
  }, [backendOnline, enabled, inspectClipboard]);

  if (!captured) return null;

  const { sniff } = captured;
  const url = sniff.normalized_url || captured.rawText;
  const isTorrent = sniff.kind === 'magnet' || sniff.kind === 'torrent';

  const handlePrimaryAction = async () => {
    if (isTorrent) {
      openTorrentDialog(url);
      setCaptured(null);
      return;
    }
    if (sniff.kind === 'stream') {
      setPendingStreamUrl(url);
      setActiveStage('streaming');
      setCaptured(null);
      return;
    }
    if (sniff.kind === 'cloud') {
      setPendingCloudShare({ url, passcode: sniff.code || undefined });
      setActiveStage('cloud');
      setCaptured(null);
      return;
    }
    if (sniff.kind === 'asmr' && sniff.code) {
      openAsmrDialog(sniff.code, sniff.title || sniff.code);
      setCaptured(null);
      return;
    }
    openTorrentDialog(url);
    setCaptured(null);
  };

  const handleDirectTorrentDownload = async () => {
    const isMagnet = /^magnet:\?/i.test(url);
    const engine = btEngine === 'qbit' ? 'qbit' : 'aria2';
    await enqueueTask({
      title: sniff.title && !sniff.title.startsWith('已识别') ? sniff.title : deriveTorrentTitle(url),
      category: 'anime',
      provider: isMagnet ? 'magnet' : 'torrent',
      engine,
      engine_badge: sniff.engine_badge || (engine === 'qbit' ? 'qBittorrent · Torrent' : 'aria2c · Torrent'),
      payload: isMagnet ? { magnet: url } : { torrent_url: url },
      options: { source: 'clipboard_auto' },
    });
    setCaptured(null);
  };

  const primaryLabel = isTorrent
    ? 'Torrent 下载'
    : sniff.kind === 'stream'
      ? '解析流媒体'
      : sniff.kind === 'cloud'
        ? '网盘解析'
        : sniff.kind === 'asmr'
          ? '查看文件树'
          : '打开处理';

  const PrimaryIcon = isTorrent ? Magnet : sniff.kind === 'cloud' ? Cloud : Play;

  return (
    <div className="clipboard-sniff-bar view-swap-enter" role="region" aria-label="剪贴板链接捕获提示">
      <div className="clipboard-sniff-meta">
        <span className="badge dot info">
          <ClipboardCheck style={{ width: 12, height: 12 }} />
          剪贴板捕获
        </span>
        {sniff.engine_badge && <span className="badge">{sniff.engine_badge}</span>}
        <strong className="clipboard-sniff-title" title={url}>
          {sniff.title || url}
        </strong>
        <span className="clipboard-sniff-url mono" title={url}>
          {url}
        </span>
      </div>

      <div className="clipboard-sniff-actions">
        {isTorrent && (
          <button
            type="button"
            className="ml-button sm"
            onClick={() => void handleDirectTorrentDownload()}
          >
            <Download />
            <span>直接下载</span>
          </button>
        )}
        <button type="button" className="ml-button sm primary" onClick={() => void handlePrimaryAction()}>
          <PrimaryIcon />
          <span>{primaryLabel}</span>
        </button>
        <button
          type="button"
          className="icon-btn-30"
          title="忽略本次剪贴板内容"
          aria-label="忽略"
          onClick={() => setCaptured(null)}
        >
          <X />
        </button>
      </div>
    </div>
  );
}
