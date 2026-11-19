import { useEffect, useRef } from 'react';
import { Search, X } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { SniffResponse } from '@/types/api';

function quickLocalSniff(raw: string): SniffResponse | null {
  const s = raw.trim();
  if (!s) return null;

  if (s.includes('bilibili.com') || s.includes('b23.tv')) {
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
  if (s.includes('youtube.com') || s.includes('youtu.be') || s.includes('bandcamp.com')) {
    const isBandcamp = s.includes('bandcamp.com');
    return {
      matched: true,
      kind: 'stream',
      provider: isBandcamp ? 'bandcamp' : 'youtube',
      engine: 'ytdlp',
      engine_badge: isBandcamp ? 'yt-dlp · Bandcamp' : 'yt-dlp · 流媒体',
      title: isBandcamp
        ? '已嗅探 Bandcamp 专辑链接，支持高码率音频提取'
        : '已嗅探 YouTube 链接，支持原画混流或仅音频提取',
      action: 'ytb',
      normalized_url: s,
      code: null,
    };
  }
  return null;
}

const PLACEHOLDERS = {
  anime: '搜索番剧名称 / 字幕组，或直接粘贴 B站 · YouTube · RJ号 · Magnet 即粘即下…',
  movie: '搜索中英文电影名 / IMDb ID（如 Oppenheimer、Interstellar、tt15398776），或粘贴磁力链…',
  audio: '搜索无损专辑 / 游戏 OST / 歌手 / RJ 号，或直接粘贴 Bandcamp · asmr.one 链接…',
} as const;

const QUICK_EXAMPLES = [
  { label: 'B站 4K 链接', value: 'https://www.bilibili.com/video/BV1xx411c7mD' },
  { label: 'asmr.one RJ号', value: 'RJ01184290' },
  { label: 'Magnet 磁力链', value: 'magnet:?xt=urn:btih:8A92F4C1E0B791204A5B3C2D1E0F9A8B7C6D5E4F' },
  { label: 'YouTube 链接', value: 'https://www.youtube.com/watch?v=asmr_3dio_rain' },
];

export function OmniBar() {
  const inputRef = useRef<HTMLInputElement>(null);
  const activeStage = useAppStore((s) => s.activeStage);
  const stageInputs = useAppStore((s) => s.stageInputs);
  const setStageInput = useAppStore((s) => s.setStageInput);
  const submitStageSearch = useAppStore((s) => s.submitStageSearch);
  const sniffResult = useAppStore((s) => s.sniffResult);
  const setSniffResult = useAppStore((s) => s.setSniffResult);
  const setActiveStage = useAppStore((s) => s.setActiveStage);
  const setPendingStreamUrl = useAppStore((s) => s.setPendingStreamUrl);
  const openAsmrDialog = useAppStore((s) => s.openAsmrDialog);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const settings = useAppStore((s) => s.settings);
  const showToast = useAppStore((s) => s.showToast);

  const searchableStage = activeStage === 'streaming' ? null : activeStage;
  const currentQuery = searchableStage ? stageInputs[searchableStage] : '';

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'k' || e.key.toLowerCase() === 'f')) {
        if (activeStage !== 'streaming') {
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
    if (!trimmed) return;

    const timer = window.setTimeout(async () => {
      try {
        const res = await api.sniff(trimmed);
        if (res.matched) {
          setSniffResult(res);
        }
      } catch {
        // 保持本地嗅探结果
      }
    }, 260);

    return () => window.clearTimeout(timer);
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
    if (sniffResult?.matched) {
      void handleQuickDownload();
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
    setStageInput(searchableStage, val);
    inputRef.current?.focus();
  };

  return (
    <section className="omni-wrap" aria-label="万能检索与链接嗅探">
      <form className="omni-card" onSubmit={handleSubmit}>
        <Search aria-hidden="true" />
        <input
          ref={inputRef}
          type="text"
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
          检索 / 嗅探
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
          <span>即粘即下示例：</span>
          {QUICK_EXAMPLES.map((ex) => (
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
