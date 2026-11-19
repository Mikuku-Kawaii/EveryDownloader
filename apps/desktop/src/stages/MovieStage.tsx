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

export function MovieStage() {
  const submittedQuery = useAppStore((s) => s.submittedSearchQuery);
  const searchNonce = useAppStore((s) => s.searchNonce);
  const filters = useAppStore((s) => s.stageFilters.movie);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const settings = useAppStore((s) => s.settings);

  const [qualityPill, setQualityPill] = useState('全部画质');
  const [subSource, setSubSource] = useState('all');

  const [meta, setMeta] = useState<MovieMeta | null>(null);
  const [seeds, setSeeds] = useState<MediaItem[]>([]);
  const [selectedSeedId, setSelectedSeedId] = useState<string | null>(null);

  const [subtitles, setSubtitles] = useState<SubtitleItem[]>([]);
  const [selectedSubId, setSelectedSubId] = useState<string | null>(null);
  const [primarySubSource, setPrimarySubSource] = useState('SubHD');

  const [loading, setLoading] = useState(true);

  const queryTerm = submittedQuery || 'Dune Part Two';

  useEffect(() => {
    let active = true;
    setLoading(true);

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

    Promise.all([
      api.movieMeta(queryTerm).catch(() => null),
      api
        .search({
          category: 'movie',
          provider: 'tpb',
          q: queryTerm,
          quality: effectiveQuality,
          min_seeders: minSeeders,
        })
        .catch(() => ({ items: [], total: 0, page: 1, is_fallback: true, provider_status: {} })),
    ])
      .then(([metaRes, searchRes]) => {
        if (!active) return;
        setMeta(metaRes);
        setSeeds(searchRes.items);
        setSelectedSeedId((prev) =>
          prev && searchRes.items.some((s) => s.id === prev) ? prev : searchRes.items[0]?.id ?? null,
        );

        return api
          .subtitles({
            q: metaRes?.original_title || queryTerm,
            imdb_id: metaRes?.imdb_id,
            source: subSource,
            lang: filters.subLang,
          })
          .then((subRes) => {
            if (!active) return;
            setSubtitles(subRes.items);
            setPrimarySubSource(subRes.primary_source || 'SubHD');
            setSelectedSubId((prev) =>
              prev && subRes.items.some((s) => s.id === prev) ? prev : subRes.items[0]?.id ?? null,
            );
          })
          .catch(() => {
            if (!active) return;
            setSubtitles([]);
          });
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [queryTerm, searchNonce, qualityPill, subSource, filters]);

  const selectedSeed = seeds.find((s) => s.id === selectedSeedId) ?? seeds[0] ?? null;
  const selectedSub = subtitles.find((s) => s.id === selectedSubId) ?? subtitles[0] ?? null;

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
        movie_title: meta?.original_title || queryTerm,
        year: meta?.year,
        imdb_id: meta?.imdb_id,
        auto_bind_subtitle: Boolean(selectedSub),
      },
    });
  };

  return (
    <section className="stage-view" aria-label="电影与配套字幕黄金双栏">
      <div className="section-bar">
        <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }} role="group" aria-label="电影清晰度快筛">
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

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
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

      {/* 顶部 TMDB 信息卡 */}
      <div className="ed-card" style={{ padding: '15px 18px', display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
        <div
          className="art-sand"
          style={{
            width: 60,
            height: 86,
            borderRadius: 8,
            border: '1px solid var(--ed-border-card)',
            display: 'grid',
            placeItems: 'center',
            fontWeight: 700,
            fontSize: 12,
            flexShrink: 0,
            backgroundImage: meta?.poster_url ? `url(${meta.poster_url})` : undefined,
            backgroundSize: 'cover',
            backgroundPosition: 'center',
          }}
        >
          {!meta?.poster_url && (meta?.poster_code || 'MOVIE')}
        </div>
        <div style={{ flex: 1, minWidth: 240 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <h2 style={{ fontSize: 16 }}>{meta?.title || `${queryTerm} — 电影检索结果`}</h2>
            {meta?.imdb_id && <span className="badge mono">IMDb {meta.imdb_id}</span>}
            {meta?.tmdb_rating != null && <span className="badge">TMDB ★ {meta.tmdb_rating.toFixed(1)}</span>}
            <span className="badge dot success">
              {primarySubSource} 命中 {subtitles.length} 份字幕
            </span>
          </div>
          <p style={{ fontSize: 12.5, color: 'var(--ed-text-secondary)', marginTop: 5 }}>
            {meta?.overview ||
              '左侧点选 The Pirate Bay 电影发行版，右侧同步配对 SubHD / Zimuku 字幕，一键合并下单并自动解压同名绑定。'}
          </p>
        </div>
      </div>

      {/* 62% / 38% 黄金双栏配对台 */}
      <div className="movie-pair-grid">
        <div className="ed-card" style={{ overflow: 'hidden' }}>
          <table className="compact-table">
            <thead>
              <tr>
                <th>The Pirate Bay (apibay) 发行版本</th>
                <th style={{ width: 88 }}>体积</th>
                <th style={{ width: 78 }}>做种</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={3} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                    正在检索 The Pirate Bay (apibay) 与字幕源…
                  </td>
                </tr>
              ) : seeds.length === 0 ? (
                <tr>
                  <td colSpan={3} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                    未命中电影种子，请更换片名或放宽最低做种数筛选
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
              {selectedSeed ? `${selectedSeed.title} (${selectedSeed.size_text})` : '请在左侧选择电影版本'}
            </strong>
          </div>

          <div style={{ display: 'grid', gap: 8 }}>
            {subtitles.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--ed-text-muted)', padding: '12px 0' }}>
                暂未命中配套字幕，可切换 Zimuku / OpenSubtitles 备用源或仅下载正片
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
        </aside>
      </div>
    </section>
  );
}
