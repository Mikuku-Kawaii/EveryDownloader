import { useEffect, useState } from 'react';
import { api } from '@/api/client';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { useAppStore } from '@/store/useAppStore';
import type { MediaItem } from '@/types/api';

const ALBUM_SOURCES = [
  { key: 'all', label: '全部' },
  { key: 'nyaa_audio', label: 'Nyaa Audio' },
  { key: 'khinsider', label: 'KHInsider' },
  { key: 'bandcamp', label: 'Bandcamp' },
  { key: 'slskd', label: 'Soulseek' },
];

const ASMR_SOURCES = [
  { key: 'all', label: '全部' },
  { key: 'asmr_one', label: 'asmr.one' },
  { key: 'lrc_only', label: '仅带 LRC' },
  { key: 'youtube', label: 'YouTube' },
];

function providerDisplay(provider: string): string {
  switch (provider) {
    case 'nyaa_audio':
      return 'Nyaa Audio';
    case 'khinsider':
      return 'KHInsider';
    case 'slskd':
      return 'Soulseek';
    case 'bandcamp':
      return 'Bandcamp';
    case 'asmr_one':
      return 'asmr.one';
    case 'youtube':
      return 'YouTube ASMR';
    default:
      return provider;
  }
}

function actionLabel(item: MediaItem): string {
  if (item.subtype === 'asmr') {
    return item.provider === 'asmr_one' ? '过滤文件树' : '提取音频';
  }
  switch (item.preferred_engine) {
    case 'http_tree':
      return '直链批量下';
    case 'slskd':
      return 'P2P 拉取';
    case 'ytdlp':
      return '提取专辑';
    default:
      return '下载并打标签';
  }
}

function engineBadgeFor(item: MediaItem): string {
  switch (item.preferred_engine) {
    case 'http_tree':
      return 'HTTP · 文件树';
    case 'slskd':
      return 'slskd · P2P';
    case 'ytdlp':
      return 'yt-dlp · Audio';
    case 'qbit':
      return 'qBittorrent · Audio';
    default:
      return 'aria2c · Audio';
  }
}

export function AudioStage({ active }: { active: boolean }) {
  const audioBranch = useAppStore((s) => s.audioBranch);
  const setAudioBranch = useAppStore((s) => s.setAudioBranch);
  const submittedQuery = useAppStore((s) => s.stageSubmittedQueries.audio);
  const searchNonce = useAppStore((s) => s.stageSearchNonces.audio);
  const audioFilters = useAppStore((s) => s.stageFilters.audio);
  const asmrFilters = useAppStore((s) => s.stageFilters.asmr);
  const openAsmrDialog = useAppStore((s) => s.openAsmrDialog);
  const enqueueTask = useAppStore((s) => s.enqueueTask);

  const [activatedOnce, setActivatedOnce] = useState(active);
  const [sourceFilter, setSourceFilter] = useState('all');
  const [items, setItems] = useState<MediaItem[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (active && !activatedOnce) setActivatedOnce(true);
  }, [active, activatedOnce]);

  useEffect(() => {
    setSourceFilter('all');
  }, [audioBranch]);

  useEffect(() => {
    if (!activatedOnce) return;
    let alive = true;
    setLoading(true);
    const isAsmr = audioBranch === 'asmr';
    const effectiveProvider = sourceFilter === 'lrc_only' ? 'asmr_one' : sourceFilter;
    const hasLrcOnly =
      isAsmr &&
      (sourceFilter === 'lrc_only' || asmrFilters.lrcOnly === '仅看带 LRC / VTT 字幕');

    api
      .search({
        category: 'audio',
        subtype: isAsmr ? 'asmr' : 'album',
        provider: effectiveProvider,
        q: submittedQuery,
        quality: !isAsmr && audioFilters.audioQuality !== '全部音质' ? audioFilters.audioQuality : undefined,
        has_lrc_only: hasLrcOnly || undefined,
        sort: isAsmr ? asmrFilters.sort : undefined,
      })
      .then((res) => {
        if (!alive) return;
        setItems(res.items);
      })
      .catch(() => {
        if (!alive) return;
        setItems([]);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });

    return () => {
      alive = false;
    };
  }, [activatedOnce, audioBranch, sourceFilter, submittedQuery, searchNonce, audioFilters, asmrFilters]);

  const handleDownloadAction = async (item: MediaItem) => {
    if (item.subtype === 'asmr' && item.provider === 'asmr_one') {
      const workId = String(item.metadata.rj_code || item.download_payload.work_id || item.id);
      openAsmrDialog(workId, item.title);
      return;
    }

    await enqueueTask({
      title: item.title,
      category: 'audio',
      subtype: item.subtype ?? 'album',
      provider: item.provider,
      engine: item.preferred_engine,
      engine_badge: engineBadgeFor(item),
      payload: item.download_payload,
      options: {
        audio_only: true,
        auto_tag: true,
        artist: item.metadata.artist,
      },
    });
  };

  const isAsmr = audioBranch === 'asmr';
  const pills = isAsmr ? ASMR_SOURCES : ALBUM_SOURCES;

  return (
    <section className="stage-view" aria-label="专辑音频与下属 ASMR 舞台">
      <div className="section-bar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <div className="segmented-group" role="group" aria-label="音频子频道">
            <button
              type="button"
              className="pill-btn"
              aria-pressed={!isAsmr}
              onClick={() => setAudioBranch('albums')}
            >
              无损专辑 / OST
            </button>
            <button
              type="button"
              className="pill-btn"
              aria-pressed={isAsmr}
              onClick={() => setAudioBranch('asmr')}
            >
              下属 · ASMR 音声
            </button>
          </div>
          <span style={{ fontSize: 12.5, color: 'var(--ed-text-muted)' }}>
            {isAsmr
              ? '对接 asmr.one (Kikoeru API) 文件树与 YouTube ASMR'
              : '聚合 Nyaa Audio · KHInsider · Bandcamp · Soulseek (slskd)'}
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <div className="inline-switch" role="group" aria-label="音频来源筛选">
            {pills.map((p) => (
              <button
                key={p.key}
                type="button"
                className="pill-btn"
                aria-pressed={sourceFilter === p.key}
                onClick={() => setSourceFilter(p.key)}
              >
                {p.label}
              </button>
            ))}
          </div>
          <FilterPopoverButton stage={isAsmr ? 'asmr' : 'audio'} />
        </div>
      </div>

      {loading ? (
        <div className="ed-card empty-state">
          <span style={{ fontSize: 13 }}>
            {isAsmr ? '正在从 asmr.one 与 YouTube 加载音声目录…' : '正在聚合检索无损专辑与游戏原声 OST…'}
          </span>
        </div>
      ) : items.length === 0 ? (
        <div className="ed-card empty-state">
          <span style={{ fontSize: 13 }}>未找到匹配的音频作品，请尝试更换搜索词</span>
        </div>
      ) : !isAsmr ? (
        <div className="album-grid">
          {items.map((item) => {
            const themeClass = `art-${item.cover_theme || 'stone'}`;
            const topBadge = item.quality_tags[0] || 'FLAC';
            return (
              /* 专辑卡取消整卡误触下单，仅通过下方显式按钮触发下载 */
              <article key={item.id} className="ed-card card-item stack">
                <div className={`art-cover ${themeClass}`}>
                  {item.cover_url && (
                    <>
                      <img
                        className="art-cover-img"
                        src={item.cover_url}
                        alt={item.title}
                        loading="lazy"
                        referrerPolicy="no-referrer"
                      />
                      <div className="art-cover-scrim" aria-hidden="true" />
                    </>
                  )}
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}>
                    <span className="cover-pill">{providerDisplay(item.provider)}</span>
                    <span className="cover-pill">{topBadge}</span>
                  </div>
                  {!item.cover_url && <div className="cover-word">{item.cover_word || 'AUDIO'}</div>}
                </div>
                <div className="card-content">
                  <strong className="card-title-clamp" title={item.title}>
                    {item.title}
                  </strong>
                  <span className="card-sub-clamp" title={item.subtitle || ''}>
                    {item.subtitle || item.metadata.artist || '自动补全 ID3/Vorbis 标签与封面'}
                  </span>
                  <div className="card-foot">
                    <span className="mono">{item.size_text || '待解析'}</span>
                    <button
                      type="button"
                      className="ml-button soft sm"
                      onClick={() => void handleDownloadAction(item)}
                    >
                      {actionLabel(item)}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <div className="asmr-grid">
          {items.map((item) => {
            const themeClass = `art-${item.cover_theme || 'plum'}`;
            const rj = item.metadata.rj_code || providerDisplay(item.provider);
            const formatsText =
              item.metadata.formats && item.metadata.formats.length > 0
                ? item.metadata.formats.join(' · ')
                : item.size_text || '多轨道';
            const isTreeWork = item.provider === 'asmr_one';
            return (
              <article
                key={item.id}
                className={`ed-card ${isTreeWork ? 'selectable' : 'card-item'}`}
                onClick={isTreeWork ? () => void handleDownloadAction(item) : undefined}
              >
                <div className={`art-cover wide ${themeClass}`}>
                  {item.cover_url && (
                    <>
                      <img
                        className="art-cover-img"
                        src={item.cover_url}
                        alt={item.title}
                        loading="lazy"
                        referrerPolicy="no-referrer"
                      />
                      <div className="art-cover-scrim" aria-hidden="true" />
                    </>
                  )}
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                    <span className="cover-pill">{rj}</span>
                    {item.metadata.has_lrc ? (
                      <span className="badge dot success">含 LRC 字幕</span>
                    ) : (
                      <span className="cover-pill">仅提取音频</span>
                    )}
                  </div>
                  {!item.cover_url && <div className="cover-word">{item.cover_word || 'ASMR'}</div>}
                </div>
                <div className="card-content">
                  <strong className="card-title-clamp" title={item.title}>
                    {item.title}
                  </strong>
                  <span className="card-sub-clamp">
                    {item.subtitle ||
                      `${item.metadata.circle || ''}${item.metadata.cv_list?.length ? ` · CV: ${item.metadata.cv_list.join(' / ')}` : ''}${item.metadata.duration_text ? ` · ${item.metadata.duration_text}` : ''}`}
                  </span>
                  <div className="card-foot">
                    <span className="mono">{formatsText}</span>
                    <button
                      type="button"
                      className="ml-button soft sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleDownloadAction(item);
                      }}
                    >
                      {actionLabel(item)}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
