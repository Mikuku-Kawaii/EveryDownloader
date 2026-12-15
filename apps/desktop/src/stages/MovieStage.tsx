import { useCallback, useMemo, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api } from '@/api/client';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { MovieTableRowsSkeleton } from '@/components/Skeleton';
import { SearchPages } from '@/components/SearchPages';
import { minimumSeeders, MOVIE_SOURCES, SOURCE_NAMES, sourceFailure, useMediaSearch } from '@/utils/useMediaSearch';
import { DEFAULT_STAGE_FILTERS, useAppStore } from '@/store/useAppStore';
import { viewKey } from '@/utils/viewCache';
import { useViewQuery } from '@/utils/useViewQuery';

const QUALITY_PILLS = ['全部画质', '4K REMUX', '4K WEB-DL', '1080P BluRay'];
const DIRECT_SOURCES = ['archive_movies', 'blender', 'nasa'];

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
  const setFilter = useAppStore((s) => s.setStageFilter);
  const openSettings = useAppStore((s) => s.openSettingsDialog);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const settings = useAppStore((s) => s.settings);

  const online = useAppStore((s) => s.backendOnline);

  const [selectedSeedId, setSelectedSeedId] = useState<string | null>(null);
  const [selectedSubId, setSelectedSubId] = useState<string | null>(null);
  const quality = filters.quality === '全部画质' ? undefined : filters.quality;
  const minimum = minimumSeeders(filters.minSeeders);
  const sources = filters.source === 'all' ? MOVIE_SOURCES : filters.source === 'http' ? DIRECT_SOURCES :
    filters.source === 'bt' ? MOVIE_SOURCES.filter((name) => !DIRECT_SOURCES.includes(name)) : [filters.source];
  const searchParams = useMemo(() => ({
    category: 'movie', q: submittedQuery, quality, min_seeders: minimum, sort: filters.sort,
  }), [submittedQuery, quality, minimum, filters.sort]);
  const seedsQuery = useMediaSearch(searchParams, sources.join(','), {
    enabled: active && online, retryKey: searchNonce,
  });
  const seeds = seedsQuery.data?.items ?? [];
  const sourceIssue = sourceFailure(seedsQuery.data);
  const allSourcesFailed = sourceIssue && Object.values(seedsQuery.data?.provider_status ?? {}).every((status) => !status.ok);
  const hasResourceFilters = Boolean(quality || minimum || filters.source !== 'all');
  const loadingSeeds = seedsQuery.loading;
  const selectedSeed = seeds.find((item) => item.id === selectedSeedId) ?? null;
  const pairMovieName = selectedSeed ? extractMovieQueryFromSeed(selectedSeed.title) : submittedQuery.trim();
  const selectedImdb = typeof selectedSeed?.metadata.imdb_id === 'string' ? selectedSeed.metadata.imdb_id : null;
  const metaTitle = selectedImdb || pairMovieName;

  // 字幕来源和语言不会改变影片资料，各自按实际查询参数复用。
  const loadMeta = useCallback(() => api.movieMeta(metaTitle), [metaTitle]);
  const metaQuery = useViewQuery(metaTitle ? viewKey('movie-meta', metaTitle) : null, loadMeta, {
    enabled: active && online, maxAgeMs: 15 * 60_000,
  });
  const meta = metaQuery.data;
  const subtitleTitle = meta?.original_title || pairMovieName;
  const imdbId = selectedImdb || meta?.imdb_id;
  const loadSubtitles = useCallback(() => api.subtitles({
    q: subtitleTitle, imdb_id: imdbId, source: filters.subSource, lang: filters.subLang,
  }), [subtitleTitle, imdbId, filters.subLang, filters.subSource]);
  const subtitleQuery = useViewQuery(
    pairMovieName && (meta || metaQuery.error) ? viewKey('subtitles', subtitleTitle, imdbId, filters.subSource, filters.subLang) : null,
    loadSubtitles, { enabled: active && online },
  );
  const subtitles = subtitleQuery.data?.items ?? [];
  const loadingSub = !subtitleQuery.data && (metaQuery.loading || subtitleQuery.loading);
  const primarySubSource = subtitleQuery.data?.primary_source || 'SubHD';
  const downloadableSubs = subtitles.filter((item) => item.download_url && !item.requires_manual_verify);
  const selectedSub = downloadableSubs.find((item) => item.id === selectedSubId) ?? downloadableSubs[0] ?? null;

  const handlePairedDownload = async () => {
    if (!selectedSeed) return;
    const engine = selectedSeed.preferred_engine === 'http_tree' ? 'http_tree' : settings.bt_engine;
    const engineName = engine === 'http_tree' ? 'HTTP' : engine === 'qbit' ? 'qBittorrent' : 'aria2c';
    const subTag = selectedSub ? ` + ${selectedSub.provider.toUpperCase()} ${selectedSub.language}` : '';

    await enqueueTask({
      title: `${selectedSeed.title}${subTag}`,
      category: 'movie',
      provider: selectedSeed.provider,
      engine,
      engine_badge: selectedSub ? `${engineName} + ${selectedSub.provider}` : engineName,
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
        imdb_id: imdbId,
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
              aria-pressed={filters.quality === label}
              onClick={() => setFilter('movie', { ...filters, quality: label })}
            >
              {label}
            </button>
          ))}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="ml-button sm"
            disabled={loadingSeeds}
            title="穿透缓存重新拉取电影列表与海报"
            onClick={seedsQuery.refresh}
          >
            <RefreshCw className={loadingSeeds ? 'spin' : ''} />
            <span>{loadingSeeds ? '刷新中' : '刷新'}</span>
          </button>
          <FilterPopoverButton stage="movie" />
        </div>
      </div>

      {/* 仅在搜索片名或点选某部电影后动态显示 TMDB 信息卡，彻底去除默认硬编码 */}
      {pairMovieName && meta && (meta.original_title || meta.imdb_id || meta.overview || meta.poster_url) && (
        <div key={meta.imdb_id || meta.title} className="ed-card view-swap-enter" style={{ padding: '14px 18px', display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
          <div
            className="movie-row-poster art-sand"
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
            <span className="poster-fallback-word">{meta.poster_code || 'MOVIE'}</span>
            <CoverImage src={meta.poster_url || selectedSeed?.cover_url} alt={meta.title} withScrim={false} />
          </div>
          <div style={{ flex: 1, minWidth: 240 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <h2 style={{ fontSize: 15.5 }}>{meta.title}</h2>
              {meta.imdb_id && <span className="badge mono">IMDb {meta.imdb_id}</span>}
              {meta.tmdb_rating != null && <span className="badge">TMDB ★ {meta.tmdb_rating.toFixed(1)}</span>}
              {subtitles.length > 0 && <span className="badge dot success">{primarySubSource} · {subtitles.length} 份字幕</span>}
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
                    ? `电影检索结果「${submittedQuery}」`
                    : '电影资源（选择影片可匹配字幕）'}
                </th>
                <th style={{ width: 88 }}>体积</th>
                <th style={{ width: 78 }}>做种</th>
              </tr>
            </thead>
            <tbody>
              {loadingSeeds && seeds.length === 0 ? (
                <MovieTableRowsSkeleton rows={7} />
              ) : seeds.length === 0 ? (
                <tr>
                  <td colSpan={3} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                    {seedsQuery.error?.message || (!online ? '本地服务尚未连接' : allSourcesFailed ? sourceIssue :
                      seedsQuery.page > 1 ? '本页没有更多匹配影片' : '没有匹配当前片名与筛选条件的电影资源。')}
                    {(hasResourceFilters || sourceIssue) && <div className="search-recovery">
                      {hasResourceFilters && <button type="button" className="ml-button sm" onClick={() => setFilter('movie', {
                        ...filters, source: DEFAULT_STAGE_FILTERS.movie.source, quality: DEFAULT_STAGE_FILTERS.movie.quality,
                        minSeeders: DEFAULT_STAGE_FILTERS.movie.minSeeders,
                      })}>清除电影资源筛选</button>}
                      {sourceIssue && <button type="button" className="ml-button sm" onClick={() => openSettings('general')}>网络设置</button>}
                    </div>}
                  </td>
                </tr>
              ) : (
                seeds.map((seed) => {
                  const isSelected = selectedSeed?.id === seed.id;
                  const themeClass = `art-${seed.cover_theme || 'slate'}`;
                  const fallbackWord = (seed.cover_word || extractMovieQueryFromSeed(seed.title)).slice(0, 4).toUpperCase();
                  return (
                    <tr
                      key={seed.id}
                      className={isSelected ? 'selected' : ''}
                      onClick={() => setSelectedSeedId(seed.id)}
                    >
                      <td>
                        <div className="movie-row-cell">
                          <div className={`movie-row-poster ${themeClass}`}>
                            <span className="movie-row-poster-word">{fallbackWord}</span>
                            <CoverImage src={seed.cover_url} alt={seed.title} withScrim={false} />
                          </div>
                          <div style={{ minWidth: 0, flex: 1 }}>
                            <div className="row-title">{seed.title}</div>
                            <div className="row-meta">
                              <span className="badge">{SOURCE_NAMES[seed.provider] || seed.provider}</span>
                              {seed.metadata.is_fallback === true && <span className="badge">离线条目</span>}
                              {typeof seed.metadata?.imdb_id === 'string' && seed.metadata.imdb_id && (
                                <span className="badge mono">{seed.metadata.imdb_id}</span>
                              )}
                              {seed.quality_tags.map((tag) => (
                                <span key={tag} className="badge">
                                  {tag}
                                </span>
                              ))}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="mono">{seed.size_text}</td>
                      <td>
                        <span className="badge">{seed.seeders?.toLocaleString() ?? (seed.preferred_engine === 'http_tree' ? '直链' : '—')}</span>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
          <SearchPages {...seedsQuery} count={seeds.length} />
          {!loadingSeeds && sourceIssue && (seeds.length > 0 || !allSourcesFailed) && <details className="search-source-status">
            <summary>查看来源状态</summary>
            <p>{sourceIssue}</p>
          </details>}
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
                点选左侧热门电影，或在顶部搜索框输入片名 / IMDb ID，即可自动检索 SubHD / YIFY 配套字幕。
              </div>
            ) : loadingSub ? (
              <div style={{ fontSize: 12.5, color: 'var(--ed-text-muted)', padding: '20px 6px', textAlign: 'center' }}>
                正在为「{pairMovieName}」检索配套字幕…
              </div>
            ) : subtitles.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--ed-text-muted)', padding: '16px 4px' }}>
                暂未找到配套字幕，可以直接下载正片。
              </div>
            ) : (
              subtitles.map((sub) => (
                <label key={sub.id} className="sub-card">
                  <input
                    type="radio"
                    name="pairSub"
                    checked={selectedSub?.id === sub.id}
                    disabled={!sub.download_url || sub.requires_manual_verify}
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
                      {!sub.requires_manual_verify && !sub.download_url && <span className="badge">暂无下载地址</span>}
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
              disabled={!selectedSeed || !(selectedSeed.download_payload.url || selectedSeed.download_payload.magnet || selectedSeed.download_payload.torrent_url)}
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
