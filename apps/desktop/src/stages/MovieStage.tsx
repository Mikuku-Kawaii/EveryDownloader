import { useEffect, useState } from 'react';
import { api } from '@/api/client';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { useAppStore } from '@/store/useAppStore';
import type { MediaItem, MovieMeta, SubtitleItem } from '@/types/api';

const QUALITY_PILLS = ['全部画质', '4K REMUX', '4K WEB-DL', '1080P BluRay'];
const SUB_SOURCES = [
  { key: 'all', label: 'SubHD 主源' },
  { key: 'zimuku', label: 'Zimuku' },
  { key: 'opensubtitles', label: 'OpenSubtitles' },
];

/** 从电影种子发行标题中提取干净片名（用于动态联动 TMDB 与字幕检索） */
function extractMovieQueryFromSeed(title: string): string {
  const cleaned = title
    .replace(/\[[^\]]*\]/g, ' ')
    .replace(/\([^)]*\)/g, ' ')
    .replace(/[._]+/g, ' ');
  const yearMatch = cleaned.match(/\b(19\d{2}|20\d{2})\b/);
  const head = yearMatch && yearMatch.index ? cleaned.slice(0, yearMatch.index) : cleaned;
  const trimmed = head
    .replace(/\b(2160p|1080p|720p|4k|uhd|bluray|remux|web-dl|webrip|h265|x265|x264|hevc|hdr|dv|atmos|ddp5\.1)\b.*$/i, '')
    .trim();
  return trimmed || title.slice(0, 40).trim();
}

export function MovieStage({ active }: { active: boolean }) {
  const submittedQuery = useAppStore((s) => s.stageSubmittedQueries.movie);
  const searchNonce = useAppStore((s) => s.stageSearchNonces.movie);
  const filters = useAppStore((s) => s.stageFilters.movie);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const settings = useAppStore((s) => s.settings);

  const [activatedOnce, setActivatedOnce] = useState(active);
  const [qualityPill, setQualityPill] = useState('全部画质');
  const [subSource, setSubSource] = useState('all');

  const [seeds, setSeeds] = useState<MediaItem[]>([]);
  const [selectedSeedId, setSelectedSeedId] = useState<string | null>(null);
  const [loadingSeeds, setLoadingSeeds] = useState(false);

  const [meta, setMeta] = useState<MovieMeta | null>(null);
  const [subtitles, setSubtitles] = useState<SubtitleItem[]>([]);
  const [selectedSubId, setSelectedSubId] = useState<string | null>(null);
  const [primarySubSource, setPrimarySubSource] = useState('SubHD');
  const [loadingSub, setLoadingSub] = useState(false);

  useEffect(() => {
    if (active && !activatedOnce) setActivatedOnce(true);
  }, [active, activatedOnce]);

  // 1. 拉取电影种子列表（空搜索词直接拉取 TPB 热门高清电影榜，彻底告别硬编码沙丘）
  useEffect(() => {
    if (!activatedOnce) return;
    let alive = true;
    setLoadingSeeds(true);

    const effectiveQuality =
      qualityPill !== '全部画质'
        ? qualityPill
        : filters.quality !== '全部画质'
          ? filters.quality
          : undefined;
    const minSeeders =
      filters.minSeeders === '≥ 200 高速做种'
        ? 200
        : filters.minSeeders === '≥ 50 做种'
          ? 50
          : undefined;

    api
      .search({
        category: 'movie',
        provider: 'tpb',
        q: submittedQuery,
        quality: effectiveQuality,
        min_seeders: minSeeders,
      })
      .then((res) => {
        if (!alive) return;
        setSeeds(res.items);
        setSelectedSeedId((prev) =>
          prev && res.items.some((s) => s.id === prev) ? prev : null,
        );
      })
      .catch(() => {
        if (!alive) return;
        setSeeds([]);
      })
      .finally(() => {
        if (alive) setLoadingSeeds(false);
      });

    return () => {
      alive = false;
    };
  }, [activatedOnce, submittedQuery, searchNonce, qualityPill, filters.quality, filters.minSeeders]);

  const selectedSeed = seeds.find((s) => s.id === selectedSeedId) ?? null;

  // 决定用于联动 TMDB 与字幕查询的片名：优先用户搜索词，其次点击选中的种子片名
  const pairMovieName = selectedSeed
    ? extractMovieQueryFromSeed(selectedSeed.title)
    : submittedQuery.trim();

  // 2. 联动查询 TMDB 信息卡与右侧字幕配对板（未选电影且未搜索时不硬塞假电影）
  useEffect(() => {
    if (!activatedOnce || !pairMovieName) {
      setMeta(null);
      setSubtitles([]);
      setSelectedSubId(null);
      return;
    }

    let alive = true;
    setLoadingSub(true);

    api
      .movieMeta(pairMovieName)
      .catch(() => null)
      .then((metaRes) => {
        if (!alive) return;
        setMeta(metaRes);
        return api
          .subtitles({
            q: metaRes?.original_title || pairMovieName,
            imdb_id: metaRes?.imdb_id,
            source: subSource,
            lang: filters.subLang,
          })
          .then((subRes) => {
            if (!alive) return;
            setSubtitles(subRes.items);
            setPrimarySubSource(subRes.primary_source || 'SubHD');
            setSelectedSubId(subRes.items[0]?.id ?? null);
          })
          .catch(() => {
            if (!alive) return;
            setSubtitles([]);
            setSelectedSubId(null);
          });
      })
      .finally(() => {
        if (alive) setLoadingSub(false);
      });

    return () => {
      alive = false;
    };
  }, [activatedOnce, pairMovieName, subSource, filters.subLang]);

  const selectedSub = subtitles.find((s) => s.id === selectedSubId) ?? null;

  const handlePairedDownload = async () => {
    if (!selectedSeed) return;
    const btEngine = settings.bt_engine === 'qbit' ? 'qbit' : 'aria2';
    const subTag = selectedSub ? ` + ${selectedSub.provider.toUpperCase()} ${selectedSub.language}` : '';

    await enqueueTask({
      title: `${selectedSeed.title}${subTag}`,
      category: 'movie',
      provider: 'tpb',
      engine: btEngine,
      engine_badge: selectedSub ? `${btEngine === 'qbit' ? 'qBit' : 'aria2c'} + ${primarySubSource}` : 'aria2c · BT',
      payload: {
        ...selectedSeed.download_payload,
        subtitle: selectedSub
          ? {
              id: selectedSub.id,
              provider: selectedSub.provider,
              title: selectedSub.title,
              download_url: selectedSub.download_url,
              format: selectedSub.format,
              language: selectedSub.language,
            }
          : null,
      },
      options: {
        movie_title: meta?.original_title || pairMovieName || selectedSeed.title,
        year: meta?.year,
        imdb_id: meta?.imdb_id,
        auto_bind_subtitle: Boolean(selectedSub),
      },
    });
  };

  return (
    <section className="stage-view" aria-label="电影与配套字幕黄金双栏">
      <div className="section-bar">
        <div className="segmented-group" role="group" aria-label="电影清晰度快筛">
          {QUALITY_PILLS.map((label) => (
            <button
              key={label}
              type="button"
              className="pill-btn"
              aria-pressed={qualityPill === label}
              onClick={() => setQualityPill(label)}
            >
              {label}
            </button>
          ))}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <div className="inline-switch" role="group" aria-label="字幕源站">
            {SUB_SOURCES.map((s) => (
              <button
                key={s.key}
                type="button"
                className="pill-btn"
                aria-pressed={subSource === s.key}
                onClick={() => setSubSource(s.key)}
              >
                {s.label}
              </button>
            ))}
          </div>
          <FilterPopoverButton stage="movie" />
        </div>
      </div>

      {/* 仅在搜索片名或点选某部电影后动态显示 TMDB 信息卡，彻底去除默认硬编码 */}
      {pairMovieName && meta && (
        <div className="ed-card" style={{ padding: '14px 18px', display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
          <div
            className="art-sand"
            style={{
              width: 56,
              height: 80,
              borderRadius: 8,
              border: '1px solid var(--ed-border-card)',
              display: 'grid',
              placeItems: 'center',
              fontWeight: 700,
              fontSize: 11,
              flexShrink: 0,
              overflow: 'hidden',
              position: 'relative',
            }}
          >
            {meta.poster_url ? (
              <img
                src={meta.poster_url}
                alt={meta.title}
                referrerPolicy="no-referrer"
                style={{ width: '100%', height: '100%', objectFit: 'cover' }}
              />
            ) : (
              <span>{meta.poster_code || 'MOVIE'}</span>
            )}
          </div>
          <div style={{ flex: 1, minWidth: 240 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <h2 style={{ fontSize: 15.5 }}>{meta.title}</h2>
              {meta.imdb_id && <span className="badge mono">IMDb {meta.imdb_id}</span>}
              {meta.tmdb_rating != null && <span className="badge">TMDB ★ {meta.tmdb_rating.toFixed(1)}</span>}
              <span className="badge dot success">
                {primarySubSource} 命中 {subtitles.length} 份字幕
              </span>
            </div>
            {meta.overview && (
              <p style={{ fontSize: 12.5, color: 'var(--ed-text-secondary)', marginTop: 4 }}>
                {meta.overview}
              </p>
            )}
          </div>
        </div>
      )}

      {/* 62% / 38% 黄金双栏配对台 */}
      <div className="movie-pair-grid">
        <div className="ed-card" style={{ overflow: 'hidden' }}>
          <table className="compact-table">
            <thead>
              <tr>
                <th>
                  {submittedQuery
                    ? `The Pirate Bay 检索结果：「${submittedQuery}」`
                    : 'The Pirate Bay 热门高清电影榜（点击任意行自动匹配字幕）'}
                </th>
                <th style={{ width: 88 }}>体积</th>
                <th style={{ width: 78 }}>做种</th>
              </tr>
            </thead>
            <tbody>
              {loadingSeeds ? (
                <tr>
                  <td colSpan={3} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                    正在拉取 The Pirate Bay 高清电影列表…
                  </td>
                </tr>
              ) : seeds.length === 0 ? (
                <tr>
                  <td colSpan={3} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                    未命中电影种子，请尝试在上方输入英文片名或放宽最低做种数筛选
                  </td>
                </tr>
              ) : (
                seeds.map((seed) => {
                  const isSelected = selectedSeed?.id === seed.id;
                  return (
                    <tr
                      key={seed.id}
                      className={isSelected ? 'selected' : ''}
                      onClick={() => setSelectedSeedId(seed.id)}
                    >
                      <td>
                        <div className="row-title">{seed.title}</div>
                        <div className="row-meta">
                          {seed.quality_tags.map((tag) => (
                            <span key={tag} className="badge">
                              {tag}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="mono">{seed.size_text}</td>
                      <td>
                        <span className="badge dot success">{(seed.seeders ?? 0).toLocaleString()}</span>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        <aside className="ed-card sub-pair-panel" aria-label="配套字幕配对板">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ fontSize: 14 }}>配套字幕配对板</strong>
            <span className="badge dot info">主源 {primarySubSource}</span>
          </div>

          <div style={{ fontSize: 12, color: 'var(--ed-text-secondary)' }}>
            配对目标：
            <strong style={{ color: 'var(--ed-text-primary)', wordBreak: 'break-all' }}>
              {selectedSeed
                ? `${selectedSeed.title} (${selectedSeed.size_text})`
                : '请点选左侧任意电影版本'}
            </strong>
          </div>

          <div className="sub-scroll-list">
            {!pairMovieName ? (
              <div style={{ fontSize: 12.5, color: 'var(--ed-text-muted)', padding: '24px 6px', textAlign: 'center' }}>
                点选左侧热门电影，或在顶部搜索框输入片名 / IMDb ID，即可自动检索 SubHD / Zimuku 配套字幕。
              </div>
            ) : loadingSub ? (
              <div style={{ fontSize: 12.5, color: 'var(--ed-text-muted)', padding: '20px 6px', textAlign: 'center' }}>
                正在为「{pairMovieName}」检索配套字幕…
              </div>
            ) : subtitles.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--ed-text-muted)', padding: '16px 4px' }}>
                暂未命中配套字幕，可切换 Zimuku / OpenSubtitles 备用源或直接下载正片。
              </div>
            ) : (
              subtitles.map((sub) => (
                <label key={sub.id} className="sub-card">
                  <input
                    type="radio"
                    name="pairSub"
                    checked={selectedSub?.id === sub.id}
                    onChange={() => setSelectedSubId(sub.id)}
                  />
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: 12.5, fontWeight: 600, wordBreak: 'break-word' }}>{sub.title}</div>
                    <div className="row-meta">
                      <span className="badge">{sub.provider}</span>
                      <span className={`badge ${sub.match_score >= 95 ? 'dot success' : ''}`}>
                        匹配 {sub.match_score}%
                      </span>
                      <span className="badge">{sub.format}</span>
                      {sub.requires_manual_verify && <span className="badge warn">需手动验证</span>}
                    </div>
                  </div>
                </label>
              ))
            )}
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, paddingTop: 4, borderTop: '1px solid var(--ed-border-subtle)' }}>
            <button
              type="button"
              className="ml-button primary"
              style={{ width: '100%' }}
              disabled={!selectedSeed}
              onClick={() => void handlePairedDownload()}
            >
              {selectedSub ? '视频 + 所选字幕合并下载' : '仅下载所选电影版本'}
            </button>
            <small style={{ fontSize: 11.5, color: 'var(--ed-text-muted)' }}>
              自动解压、转 UTF-8 编码并按主视频文件名同目录绑定。
            </small>
          </div>
        </aside>
      </div>
    </section>
  );
}
