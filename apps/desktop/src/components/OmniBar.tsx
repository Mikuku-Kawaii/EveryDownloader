import { useEffect, useRef } from 'react';
import { Search, X } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { SniffResponse } from '@/types/api';

const STREAM_HOSTS: [string, string, string][] = [
  ['music.youtube.com', 'youtube_music', 'YouTube Music'], ['youtube.com', 'youtube', 'YouTube'],
  ['youtu.be', 'youtube', 'YouTube'], ['bandcamp.com', 'bandcamp', 'Bandcamp'], ['vimeo.com', 'vimeo', 'Vimeo'],
  ['dailymotion.com', 'dailymotion', 'Dailymotion'], ['dai.ly', 'dailymotion', 'Dailymotion'],
];

function quickLocalSniff(raw: string): SniffResponse | null {
  const s = raw.trim();
  if (!s) return null;

  let host = '';
  try {
    const url = new URL(s.includes('://') ? s : 'https://' + s);
    if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password) host = url.hostname;
  } catch { /* 普通检索词及混合分享文案继续交给后端判断。 */ }
  const onHost = (domain: string) => host === domain || host.endsWith('.' + domain);
  if (onHost('bilibili.com') || onHost('b23.tv')) {
    const bv = s.match(/BV[0-9A-Za-z]+/i)?.[0] ?? 'B站视频';
    return {
      matched: true,
      kind: 'stream',
      provider: 'bilibili',
      engine: 'bbdown',
      engine_badge: 'BBDown · B站专精',
      title: `已嗅探 B站链接：${bv}（支持 4K / 杜比 / 弹幕）`,
      action: 'bili',
      normalized_url: s,
      code: bv,
    };
  }
  const rjMatch = s.match(/RJ\d{5,10}/i);
  if (rjMatch || s.includes('asmr.one')) {
    const code = rjMatch ? rjMatch[0].toUpperCase() : 'RJ01184290';
    return {
      matched: true,
      kind: 'asmr',
      provider: 'asmr_one',
      engine: 'http_tree',
      engine_badge: 'asmr.one · Kikoeru API',
      title: `已识别音声作品 ${code}（支持过滤 FLAC + LRC）`,
      action: 'asmr',
      normalized_url: s,
      code,
    };
  }
  if (s.startsWith('magnet:?')) {
    return {
      matched: true,
      kind: 'magnet',
      provider: 'magnet',
      engine: 'aria2',
      engine_badge: 'aria2c · Magnet',
      title: '已识别磁力链接，可立即推送至 BT 引擎下载',
      action: 'download',
      normalized_url: s,
      code: null,
    };
  }
  const stream = STREAM_HOSTS.find(([domain]) => onHost(domain));
  if (stream) {
    const [, provider, label] = stream;
    return {
      matched: true,
      kind: 'stream',
      provider,
      engine: 'ytdlp',
      engine_badge: 'yt-dlp · ' + label,
      title: '已识别 ' + label + ' 链接',
      action: 'ytb',
      normalized_url: s,
      code: null,
    };
  }
  if (
    (onHost('archive.org') && /\/details\/[\w.-]+/.test(s)) ||
    (onHost('huggingface.co') && /\/datasets\/[\w-]+\/[\w.-]+/.test(s)) ||
    /pan\.quark\.cn|drive\.uc\.cn|pan\.baidu\.com|alipan\.com|aliyundrive\.com|123pan\.(?:com|cn)|123\d+\.(?:com|cn)|cloud\.189\.cn|lanzou[a-z0-9-]*\.(?:com|cn|net)|pan\.xunlei\.com|115\.com|mypikpak\.com|feijipan\.com|ctfile\.(?:com|cn)|yun\.139\.com|pan\.wo\.cn/i.test(
      s,
    )
  ) {
    const codeMatch = s.match(/(?:提取码|访问码|密码|pwd)\s*[:：=]?\s*([A-Za-z0-9]{4,8})/i);
    return {
      matched: true,
      kind: 'cloud',
      provider: 'cloud',
      engine: 'http_tree',
      engine_badge: '文析 · 网盘解析',
      title: '已识别网盘分享链接，点击前往「网盘解析」浏览目录并下载',
      action: 'cloud',
      normalized_url: s,
      code: codeMatch?.[1] ?? null,
    };
  }
  return null;
}

const PLACEHOLDERS = {
  anime: '搜索番剧名称 / 字幕组，或直接粘贴 B站 · YouTube · RJ号 · Magnet 即粘即下…',
  movie: '输入中英文片名或 IMDb 编号，也可用括号指定年份，如 泰坦尼克号（1997）',
  audio: '搜索曲名、歌手、专辑或 RJ 号，或粘贴 YouTube Music、Bandcamp 链接…',
  asmr: '搜索耳语、耳かき、频道名，或粘贴 YouTube 视频链接…',
} as const;

const QUICK_EXAMPLES = [
  { label: 'B站 4K 链接', value: 'https://www.bilibili.com/video/BV1xx411c7mD' },
  { label: 'asmr.one RJ号', value: 'RJ01184290' },
  { label: 'Magnet 磁力链', value: 'magnet:?xt=urn:btih:8A92F4C1E0B791204A5B3C2D1E0F9A8B7C6D5E4F' },
  { label: 'YouTube ASMR', value: 'https://www.youtube.com/watch?v=RVpfHgC3ye0' },
];
const MOVIE_EXAMPLES = ['星际穿越', 'Inception', 'tt0245429'].map((value) => ({ label: value, value }));

export function OmniBar() {
  const inputRef = useRef<HTMLInputElement>(null);
  const composing = useRef(false);
  const activeStage = useAppStore((s) => s.activeStage);
  const audioBranch = useAppStore((s) => s.audioBranch);
  const asmrSearch = activeStage === 'audio' && audioBranch === 'asmr';
  const stageInputs = useAppStore((s) => s.stageInputs);
  const setStageInput = useAppStore((s) => s.setStageInput);
  const submitStageSearch = useAppStore((s) => s.submitStageSearch);
  const sniffResult = useAppStore((s) => s.sniffResult);
  const setSniffResult = useAppStore((s) => s.setSniffResult);
  const setActiveStage = useAppStore((s) => s.setActiveStage);
  const setPendingStreamUrl = useAppStore((s) => s.setPendingStreamUrl);
  const setPendingCloudShare = useAppStore((s) => s.setPendingCloudShare);
  const openAsmrDialog = useAppStore((s) => s.openAsmrDialog);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const settings = useAppStore((s) => s.settings);
  const showToast = useAppStore((s) => s.showToast);

  const searchableStage =
    activeStage === 'streaming' || activeStage === 'cloud' ? null : asmrSearch ? 'asmr' : activeStage;
  const currentQuery = searchableStage ? stageInputs[searchableStage] : '';

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'k' || e.key.toLowerCase() === 'f')) {
        if (activeStage !== 'streaming' && activeStage !== 'cloud') {
          e.preventDefault();
          inputRef.current?.focus();
          inputRef.current?.select();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeStage]);

  useEffect(() => {
    const local = quickLocalSniff(currentQuery);
    setSniffResult(local);

    const trimmed = currentQuery.trim();
    if (!trimmed || (!local && !/(?:https?:\/\/|magnet:|[\w-]+\.[a-z]{2,}\/|\bBV[\w]{10}\b|\bRJ\d{5,10}\b)/i.test(trimmed))) return;

    let current = true;
    const timer = window.setTimeout(async () => {
      try {
        const res = await api.sniff(trimmed);
        if (current && res.matched) {
          setSniffResult(res);
        }
      } catch {
        // 保持本地嗅探结果
      }
    }, 260);

    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [currentQuery, setSniffResult]);

  if (!searchableStage) {
    return null;
  }

  const handleOpenDetail = () => {
    if (!sniffResult) return;
    if (sniffResult.action === 'asmr') {
      openAsmrDialog(sniffResult.code || 'RJ01184290');
    } else if (sniffResult.action === 'bili' || sniffResult.action === 'ytb') {
      setPendingStreamUrl(sniffResult.normalized_url);
      setActiveStage('streaming');
    } else if (sniffResult.action === 'cloud') {
      setPendingCloudShare({ url: sniffResult.normalized_url, passcode: sniffResult.code || '' });
      setActiveStage('cloud');
    } else {
      void handleQuickDownload();
    }
    setSniffResult(null);
  };

  const handleQuickDownload = async () => {
    if (!sniffResult) return;
    if (sniffResult.action === 'asmr') {
      openAsmrDialog(sniffResult.code || 'RJ01184290');
      setSniffResult(null);
      return;
    }
    if (sniffResult.action === 'cloud') {
      setPendingCloudShare({ url: sniffResult.normalized_url, passcode: sniffResult.code || '' });
      setActiveStage('cloud');
      setStageInput(searchableStage, '');
      setSniffResult(null);
      return;
    }

    await enqueueTask({
      title: sniffResult.title,
      category: sniffResult.kind === 'stream' ? 'streaming' : 'anime',
      provider: sniffResult.provider || 'direct',
      engine: sniffResult.engine || 'aria2',
      engine_badge: sniffResult.engine_badge,
      payload: {
        url: sniffResult.normalized_url,
        magnet: sniffResult.kind === 'magnet' ? sniffResult.normalized_url : undefined,
      },
    });
    setStageInput(searchableStage, '');
    setSniffResult(null);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (composing.current) return;
    if (sniffResult?.matched) {
      const liveShare = /(?:^|[./])youtube\.com\/live\/[\w-]{11}(?:[/?#\s]|$)/i.test(currentQuery);
      if (sniffResult.provider === 'youtube' && (asmrSearch || liveShare)) handleOpenDetail();
      else void handleQuickDownload();
      return;
    }
    submitStageSearch(searchableStage, currentQuery);
    showToast(`正在检索：${currentQuery.trim() || '最新热门资源'}`);
  };

  const handleClear = () => {
    setStageInput(searchableStage, '');
    submitStageSearch(searchableStage, '');
    setSniffResult(null);
    inputRef.current?.focus();
  };

  const handleExampleClick = (val: string) => {
    if (searchableStage === 'movie') submitStageSearch('movie', val);
    else setStageInput(searchableStage, val);
    inputRef.current?.focus();
  };

  return (
    <section className="omni-wrap" aria-label="万能检索与链接嗅探">
      <form className="omni-card" onSubmit={handleSubmit}>
        <Search aria-hidden="true" />
        <input
          ref={inputRef}
          type="text"
          enterKeyHint="search"
          spellCheck={false}
          onCompositionStart={() => { composing.current = true; }}
          onCompositionEnd={() => { composing.current = false; }}
          value={currentQuery}
          onChange={(e) => setStageInput(searchableStage, e.target.value)}
          placeholder={PLACEHOLDERS[searchableStage]}
          aria-label="当前频道检索或粘贴链接"
        />
        {currentQuery && (
          <button
            type="button"
            className="icon-btn-30"
            style={{ width: 26, height: 26 }}
            title="清空搜索"
            aria-label="清空搜索"
            onClick={handleClear}
          >
            <X />
          </button>
        )}
        <span className="omni-kbd">Ctrl K</span>
        <button type="submit" className="ml-button primary sm">
          {sniffResult?.matched ? '处理已识别链接' : '搜索'}
        </button>
      </form>

      {sniffResult?.matched && (
        <div className="sniff-ribbon" role="region" aria-label="链接嗅探结果">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
            <span className="badge dot info">{sniffResult.engine_badge}</span>
            <strong style={{ fontSize: 13 }}>{sniffResult.title}</strong>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" className="ml-button sm" onClick={handleOpenDetail}>
              {sniffResult.action === 'asmr' ? '过滤文件树' : '进入解析台'}
            </button>
            <button
              type="button"
              className="ml-button primary sm"
              onClick={() => void handleQuickDownload()}
            >
              立即入队
            </button>
          </div>
        </div>
      )}

      <div className="omni-hints">
        <div className="hint-chips">
          <span>{searchableStage === 'movie' ? '试搜影片' : '即粘即下示例'}</span>
          {(searchableStage === 'movie' ? MOVIE_EXAMPLES : QUICK_EXAMPLES).map((ex) => (
            <button
              key={ex.label}
              type="button"
              className="hint-chip"
              onClick={() => handleExampleClick(ex.value)}
            >
              {ex.label}
            </button>
          ))}
        </div>
        <span>{settings.clipboard_sniff_enabled ? '剪贴板自动嗅探已开启' : '剪贴板自动嗅探已暂停'}</span>
      </div>
    </section>
  );
}
