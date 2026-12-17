import { useCallback, useEffect, useRef, useState } from 'react';
import { loadBangumiWeek } from '@/api/client';
import { CoverImage } from '@/components/CoverImage';
import { AnimeDetails, RssList, prefetchBangumiDetail } from '@/components/AnimeDetails';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { QueryNotice, Refresh, SourcePicker, TorrentList } from '@/components/MediaTools';
import { SearchPages } from '@/components/SearchPages';
import { GridSkeleton, RowsSkeleton } from '@/components/Skeleton';
import { EmptyState } from '@/components/ui/EmptyState';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { openContextMenu } from '@/components/ui/ContextMenu';
import { Select } from '@/components/ui/Select';
import { Segments } from '@/components/ui/Segments';
import { useAppStore } from '@/store/useAppStore';
import type { BangumiCard, BangumiListResponse } from '@/types/api';
import { copyText } from '@/utils/media';
import { useViewQuery } from '@/utils/useViewQuery';
import { ANIME_SOURCES as sources, minimumSeeders, useMediaSearch } from '@/utils/useMediaSearch';

const days = {
  all: '全部',
  mon: '周一',
  tue: '周二',
  wed: '周三',
  thu: '周四',
  fri: '周五',
  sat: '周六',
  sun: '周日',
  movie: '剧场版',
  ova: 'OVA',
};

export function AnimeStage({ active = true }: { active?: boolean }) {
  const q = useAppStore((s) => s.stageSubmittedQueries.anime);
  const nonce = useAppStore((s) => s.stageSearchNonces.anime);
  const enabled = useAppStore((s) => s.backendOnline) && active;
  const rssCount = useAppStore((s) => s.rssList.length);
  const { wall, anime } = useAppStore((s) => s.stageFilters);
  const mode = useAppStore((s) => s.animeMode);
  const pendingBangumi = useAppStore((s) => s.pendingBangumi);
  const clearPendingBangumi = useAppStore((s) => s.clearPendingBangumi);
  const setMode = (animeMode: typeof mode) => useAppStore.setState({ animeMode });
  const [day, setDay] = useState('all');
  const [source, setSource] = useState('all');
  const [season, setSeason] = useState('');
  const [seasons, setSeasons] = useState<string[]>([]);
  const [selected, select] = useState('');
  const [selectedCard, setSelectedCard] = useState<BangumiCard | null>(null);
  const [selectedSource, setSelectedSource] = useState<string | undefined>(undefined);
  const hoverTimer = useRef<number | undefined>(undefined);
  const today = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'][new Date().getDay()];

  useEffect(() => () => window.clearTimeout(hoverTimer.current), []);

  const openDetail = useCallback((card: BangumiCard, detailSource?: string) => {
    select(card.bangumi_id);
    setSelectedCard(card);
    setSelectedSource(detailSource);
  }, []);

  const closeDetail = useCallback(() => {
    select('');
    setSelectedCard(null);
    setSelectedSource(undefined);
  }, []);

  const searchSeedsFor = useCallback((title: string) => {
    closeDetail();
    useAppStore.getState().submitStageSearch('anime', title);
    useAppStore.setState({ animeMode: 'seeds' });
  }, [closeDetail]);

  useEffect(() => {
    if (pendingBangumi) {
      openDetail(pendingBangumi.card, pendingBangumi.source);
      clearPendingBangumi();
    }
  }, [pendingBangumi, openDetail, clearPendingBangumi]);

  useEffect(() => {
    if (nonce) {
      closeDetail();
      setDay('all');
      setSeason('');
    }
  }, [nonce, closeDetail]);
  const load = useCallback(
    (refresh: boolean, publish: (week: BangumiListResponse) => void) =>
      loadBangumiWeek(q ? { q } : { season: season || undefined }, refresh, publish),
    [season, q],
  );
  const week = useViewQuery('anime:wall:' + (season || 'all') + ':' + q, load, {
    enabled: enabled && mode === 'wall',
    retryKey: nonce,
  });
  useEffect(() => {
    if (week.data?.seasons?.length && !season && !q) setSeasons(week.data.seasons);
  }, [week.data, season, q]);
  const cards = (week.data?.items || []).filter(
    (item) => (day === 'all' || item.day_of_week === day) && (wall.updates === '全部番剧' || item.updated_today),
  );
  if (wall.sort !== '播出顺序')
    cards.sort((a, b) => (wall.sort === '标题升序' ? 1 : -1) * a.title.localeCompare(b.title, 'zh-CN'));
  const seeds = useMediaSearch(
    {
      category: 'anime',
      q,
      sort: anime.sort,
      min_seeders: minimumSeeders(anime.minSeeders),
      quality: anime.resolution === '全部规格' ? undefined : anime.resolution,
      subtitle_lang: anime.subtitle === '全部字幕' ? undefined : anime.subtitle,
    },
    source === 'all' ? sources.join(',') : source,
    { enabled: enabled && mode === 'seeds', retryKey: nonce },
  );
  const items = seeds.data?.items || [];
  const picked = cards.find((card) => card.bangumi_id === selected);
  const inDetail = mode === 'wall' && Boolean(selected);
  if (inDetail) {
    const detailCard = picked || selectedCard || undefined;
    const detailSource = selectedSource || week.data?.source;
    return (
      <section className="workbench">
        <AnimeDetails
          id={selected}
          key={`${detailSource || 'auto'}:${selected}`}
          card={detailCard}
          source={detailSource}
          active={enabled}
          close={closeDetail}
          onSearchSeeds={searchSeedsFor}
        />
      </section>
    );
  }
  return (
    <section className="workbench">
      <div className="stage-toolbar anime-tools">
        <Segments variant="tabs" ariaLabel="动画视图模式">
          <button aria-pressed={mode === 'wall'} onClick={() => setMode('wall')}>
            番剧放送墙
          </button>
          <button aria-pressed={mode === 'seeds'} onClick={() => setMode('seeds')}>
            聚合种子表
          </button>
          <button aria-pressed={mode === 'rss'} onClick={() => setMode('rss')}>
            RSS 自动追番 ({rssCount})
          </button>
        </Segments>
        {mode === 'wall' ? (
          <>
            <Segments variant="pills" className="days" ariaLabel="放送星期">
              {Object.entries(days).map(([key, label]) => (
                <button key={key} aria-pressed={day === key} onClick={() => setDay(key)}>
                  {label}
                  {today === key && (
                    <>
                      {' '}
                      · 今日 <i />
                    </>
                  )}
                </button>
              ))}
            </Segments>
            <Select
              size="sm" className="day-select" ariaLabel="放送日" value={day} onChange={setDay}
              options={Object.entries(days).map(([value, label]) => ({
                value, label, badge: today === value ? '今日' : undefined,
              }))}
            />
            <Select
              size="sm" ariaLabel="季度"
              disabled={!!q}
              value={season}
              onChange={(value) => {
                setSeason(value);
                closeDetail();
              }}
              options={[
                { value: '', label: q ? '搜索结果' : '本季' },
                ...seasons.map((value) => ({
                  value, label: value.replace(/-Q([1-4])/, (_, n) => ' ' + '冬春夏秋'[Number(n) - 1] + '季'),
                })),
              ]}
            />
            <FilterPopoverButton stage="wall" />
            <Refresh busy={week.loading} onClick={week.refresh} />
          </>
        ) : mode === 'seeds' ? (
          <>
            <SourcePicker
              sources={sources}
              value={source}
              change={setSource}
              statuses={seeds.data?.provider_status}
            />
            <FilterPopoverButton stage="anime" />
            <Refresh onClick={seeds.refresh} busy={seeds.loading} />
          </>
        ) : (
          <Refresh onClick={useAppStore.getState().refreshRss} />
        )}
      </div>
      {mode === 'wall' && (
        <div className="work-body stack view-swap-enter">
          <div className="line">
            <h2>{day === today ? '今日放送' : day === 'all' ? '番剧放送' : days[day as keyof typeof days]}</h2>
            <small>
              {cards.length} 部 · {cards.filter((c) => c.updated_today).length} 部今日更新
            </small>
            {!!cards.length && <small className="muted push-hint">点击任意番剧进入详情页查看字幕组与分集</small>}
          </div>
          {(week.error || week.data?.is_fallback) && (
            <InlineAlert level="warn" actions={[{ label: '刷新', onClick: week.refresh }]}>
              {week.error?.message || week.data?.message || '当前为离线快照'}
            </InlineAlert>
          )}
          {week.loading && !week.data ? (
            <GridSkeleton anime />
          ) : !cards.length ? (
            <EmptyState title="暂无匹配的番剧" action={{ label: '搜索种子', onClick: () => setMode('seeds') }} />
          ) : (
            <div className="poster-grid">
              {cards.map((card) => (
                <button
                  className="ed-card media-tile"
                  key={card.bangumi_id}
                  aria-pressed={card.bangumi_id === selected}
                  onMouseEnter={() => {
                    window.clearTimeout(hoverTimer.current);
                    hoverTimer.current = window.setTimeout(
                      () => prefetchBangumiDetail(card.bangumi_id, week.data?.source),
                      120,
                    );
                  }}
                  onMouseLeave={() => window.clearTimeout(hoverTimer.current)}
                  onPointerDown={() => {
                    window.clearTimeout(hoverTimer.current);
                    prefetchBangumiDetail(card.bangumi_id, week.data?.source);
                  }}
                  onClick={() => openDetail(card, week.data?.source)}
                  onContextMenu={(e) =>
                    openContextMenu(e, [
                      { label: '查看字幕组与分集', onClick: () => openDetail(card, week.data?.source) },
                      { label: '复制番剧标题', onClick: () => void copyText(card.title) },
                    ])
                  }
                >
                  <span className="tile-art">
                    <CoverImage alt={card.title} src={card.cover_url} kind="anime" withScrim={false} />
                    <span className="overlay-label">{week.data?.source === 'bangumi' ? 'Bangumi' : 'Mikan'}</span>
                    {card.updated_today && <span className="overlay-label bottom">今日更新</span>}
                  </span>
                  <span className="tile-caption">
                    <strong className="ellipsis" title={card.title}>
                      {card.title}
                    </strong>
                    <small className="ellipsis">
                      {card.day_label} · {card.update_text}
                    </small>
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
      {mode === 'seeds' && (
        <div className="work-body stack view-swap-enter">
          <h2>聚合种子表</h2>
          <QueryNotice query={seeds} empty={!items.length} />
          {seeds.loading && !items.length ? <RowsSkeleton /> : !!items.length && <TorrentList items={items} />}
          <SearchPages {...seeds} count={items.length} />
        </div>
      )}
      {mode === 'rss' && <RssList />}
    </section>
  );
}
