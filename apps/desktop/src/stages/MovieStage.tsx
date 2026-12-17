import { useCallback, useState } from 'react';
import { Download, ExternalLink } from 'lucide-react';
import { api } from '@/api/client';
import type { MediaItem } from '@/types/api';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { RowsSkeleton } from '@/components/Skeleton';
import { SearchPages } from '@/components/SearchPages';
import { InspectorPanel } from '@/components/ui/InspectorPanel';
import { Select } from '@/components/ui/Select';
import { Segments } from '@/components/ui/Segments';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { QueryNotice, Refresh, SourcePicker, TorrentList } from '@/components/MediaTools';
import { minimumSeeders, MOVIE_SOURCES, SOURCE_NAMES, useMediaSearch } from '@/utils/useMediaSearch';
import { useAppStore } from '@/store/useAppStore';
import { canAttach, downloadMedia } from '@/utils/media';
import { viewKey } from '@/utils/viewCache';
import { useViewQuery } from '@/utils/useViewQuery';

const MOVIE_PAGE_SIZE = 20;
const QUALITY_PILLS = ['全部画质', '4K', '4K REMUX', '4K WEB-DL', '1080P BluRay', '剧集合集'];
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
    .replace(
      /\b(2160p|1080p|720p|4k|uhd|bluray|remux|web-dl|webrip|h265|x265|x264|hevc|hdr|dv|atmos|ddp5\.1)\b.*$/i,
      '',
    )
    .trim();
  return trimmed || title.slice(0, 40).trim();
}

function Pairing({ item, active, close }: { item: MediaItem; active: boolean; close: () => void }) {
  const { subSource, subLang } = useAppStore((s) => s.stageFilters.movie);
  const open = useAppStore((s) => s.systemOpen);
  const [selectedSubId, setSelectedSubId] = useState<string | null>(null);
  const title = extractMovieQueryFromSeed(item.title);
  const imdb = typeof item.metadata.imdb_id === 'string' ? item.metadata.imdb_id : undefined;
  const lookup = imdb || title;
  const meta = useViewQuery(
    viewKey('movie-meta', lookup),
    useCallback((refresh) => api.movieMeta(lookup, refresh), [lookup]),
    { enabled: active },
  );
  const film = meta.data;
  const q = film?.original_title || title;
  const imdbId = imdb || film?.imdb_id;
  const subs = useViewQuery(
    film || meta.error ? viewKey('subtitles', q, imdbId, subSource, subLang) : null,
    useCallback(
      () => api.subtitles({ q, imdb_id: imdbId, source: subSource, lang: subLang }),
      [q, imdbId, subSource, subLang],
    ),
    { enabled: active },
  );
  const all = subs.data?.items || [];
  const direct = all.filter(canAttach);
  const external = all.filter((s) => !direct.includes(s));
  const selected = direct.find((s) => s.id === selectedSubId);
  return (
    <InspectorPanel
      title="影片详情与字幕"
      onClose={close}
      footer={
        <div className="stack">
          {selected && <small>自动解压并转为 UTF-8，与正片同名归档</small>}
          <button className="ml-button primary" onClick={() => downloadMedia(item, selected, film, title)}>
            <Download />
            {selected ? '正片 + 字幕合并下载' : '仅下载正片'}
          </button>
        </div>
      }
    >
      <div className="stack">
        <div className="meta-block">
          <span className="detail-art">
            <CoverImage src={film?.poster_url || item.cover_url} alt={title} kind="movie" withScrim={false} />
          </span>
          <div className="stack">
            <h2>{film?.title || title}</h2>
            <small>{[film?.original_title, film?.year].filter(Boolean).join(' · ')}</small>
            {imdbId && <small>IMDb {imdbId}</small>}
            {film?.tmdb_rating != null && <span className="warning-text">TMDB ★ {film.tmdb_rating}</span>}
          </div>
        </div>
        {film?.overview && <p className="synopsis">{film.overview}</p>}
        {meta.error && (
          <InlineAlert level="warn" actions={[{ label: '重试', onClick: meta.refresh }]}>
            影片资料暂不可用，已按片名查找字幕。
          </InlineAlert>
        )}
        <div className="panel-heading">
          <h3>配套字幕</h3>
          <small>
            {direct.length} 条匹配 · {external.length} 条外链
          </small>
        </div>
        <div className="stack-sm" role="radiogroup" aria-label="配套字幕">
          <label className="choice">
            <input type="radio" name="subtitle" checked={!selected} onChange={() => setSelectedSubId(null)} />
            不挂载字幕（仅下载正片）
          </label>
          {direct.map((s) => (
            <label key={s.id} className="choice" title={s.title}>
              <input
                type="radio"
                name="subtitle"
                checked={s.id === selected?.id}
                onChange={() => setSelectedSubId(s.id)}
              />
              <span className="grow stack-xs">
                <strong>
                  {s.language} <span className="mini-tag">{s.format}</span>
                </strong>
                <small>{SOURCE_NAMES[s.provider] || s.provider}</small>
              </span>
              <strong className="success-text numeric">{s.match_score}%</strong>
            </label>
          ))}
        </div>
        {(meta.loading || subs.loading) && !all.length && <RowsSkeleton count={2} />}
        {subs.error && (
          <InlineAlert level="warn" actions={[{ label: '重试', onClick: subs.refresh }]}>
            {subs.error.message}
          </InlineAlert>
        )}
        {external.map((s) => (
          <div className="line" key={s.id} title={s.title}>
            <span className="warning-text grow">{SOURCE_NAMES[s.provider] || s.provider} · 仅网页外链</span>
            {s.external_url ? (
              <button className="ml-button sm ghost" onClick={() => void open('url', s.external_url!)}>
                <ExternalLink />
                前往原页
              </button>
            ) : (
              <small>暂无原页地址</small>
            )}
          </div>
        ))}
      </div>
    </InspectorPanel>
  );
}

export function MovieStage({ active = true }: { active?: boolean }) {
  const q = useAppStore((s) => s.stageSubmittedQueries.movie);
  const nonce = useAppStore((s) => s.stageSearchNonces.movie);
  const filters = useAppStore((s) => s.stageFilters.movie);
  const setFilter = useAppStore((s) => s.setStageFilter);
  const online = useAppStore((s) => s.backendOnline);
  const [selected, select] = useState('');
  const { quality, source, minSeeders, sort } = filters;
  const sources =
    source === 'all'
      ? MOVIE_SOURCES
      : source === 'http'
        ? DIRECT_SOURCES
        : source === 'bt'
          ? MOVIE_SOURCES.filter((name) => !DIRECT_SOURCES.includes(name))
          : [source];
  const series = quality === '剧集合集';
  const query = useMediaSearch(
    {
      category: 'movie',
      q,
      sort,
      min_seeders: minimumSeeders(minSeeders),
      quality: quality === '全部画质' ? undefined : quality,
    },
    sources.join(','),
    { enabled: active && online, retryKey: nonce, pageSize: MOVIE_PAGE_SIZE },
  );
  const rows = query.data?.items || [];
  const items = series
    ? rows.filter((i) => /合集|全集|剧集|complete|season|S\d{1,2}\b/i.test([i.title, ...i.quality_tags].join(' ')))
    : rows;
  const totalCount = query.poolTotal ?? query.data?.total ?? items.length;
  const item = items.find((i) => i.id === selected);
  return (
    <section className="workbench">
      <div className="stage-toolbar">
        <Segments variant="tabs" ariaLabel="影视画质筛选">
          {QUALITY_PILLS.map((name) => (
            <button
              key={name}
              aria-pressed={quality === name}
              onClick={() => setFilter('movie', { ...filters, quality: name })}
            >
              {name}
            </button>
          ))}
        </Segments>
        <SourcePicker
          sources={MOVIE_SOURCES}
          value={source}
          statuses={query.data?.provider_status}
          change={(source) => setFilter('movie', { ...filters, source })}
        />
        <FilterPopoverButton stage="movie" />
        <Refresh onClick={query.refresh} busy={query.loading} />
      </div>
      <div className="split-view">
        <div className="work-body stack">
          <div className="line">
            <h2>影视资源</h2>
            <small className="grow">
              {totalCount > items.length ? `本页 ${items.length} 条 · 已聚合 ${totalCount} 条` : `${items.length} 条结果`}
            </small>
            {!item && !!items.length && <small className="muted push-hint">点击任意影片查看介绍与字幕</small>}
            <Select
              size="sm" ariaLabel="电影排序" align="end"
              value={sort}
              onChange={(sort) => setFilter('movie', { ...filters, sort })}
              options={['相关度', '做种数优先', '最新发布', '体积升序', '标题升序'].map((value) => ({ value, label: value }))}
            />
          </div>
          <QueryNotice query={query} empty={!items.length} />
          {!items.length && query.loading && <RowsSkeleton />}
          {!!items.length && <TorrentList items={items} selected={selected} select={select} />}
          <SearchPages
            {...query}
            count={items.length}
            total={totalCount}
            pageSize={MOVIE_PAGE_SIZE}
            hasNext={query.hasNext}
          />
        </div>
        {item && <Pairing key={item.id} active={active} item={item} close={() => select('')} />}
      </div>
    </section>
  );
}
