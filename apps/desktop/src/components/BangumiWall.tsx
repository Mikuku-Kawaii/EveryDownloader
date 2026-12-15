import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { loadBangumiWeek } from '@/api/client';
import { CoverImage } from '@/components/CoverImage';
import { useAppStore } from '@/store/useAppStore';
import { BangumiGridSkeleton } from '@/components/Skeleton';
import type { BangumiCard, BangumiListResponse } from '@/types/api';
import { viewKey } from '@/utils/viewCache';
import { useViewQuery } from '@/utils/useViewQuery';

const BATCH_SIZE = 18;
const DAY_ORDER = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun', 'movie', 'ova'];
const DAY_TITLES: Record<string, string> = {
  mon: '星期一',
  tue: '星期二',
  wed: '星期三',
  thu: '星期四',
  fri: '星期五',
  sat: '星期六',
  sun: '星期日',
  movie: '剧场版',
  ova: 'OVA / 特别篇',
};

interface WallProps {
  day: string;
  query: string;
  active: boolean;
  refreshTick: number;
  onSelect: (card: BangumiCard) => void;
}

/** 滚动接近末尾时只接续一批，隐藏的页面暂停触发。 */
function WallEnd({ active, onReach }: { active: boolean; onReach: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const target = ref.current;
    if (!active || !target) return;
    const root = target.closest('.ed-scroll');
    if (!('IntersectionObserver' in window)) {
      const scroll = root ?? document;
      const check = () => {
        if (target.getBoundingClientRect().top <= (root?.getBoundingClientRect().bottom ?? document.documentElement.clientHeight) + 180) {
          scroll.removeEventListener('scroll', check);
          onReach();
        }
      };
      scroll.addEventListener('scroll', check, { passive: true });
      check();
      return () => scroll.removeEventListener('scroll', check);
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        observer.disconnect();
        onReach();
      }
    }, { root, rootMargin: '0px 0px 180px' });
    observer.observe(target);
    return () => observer.disconnect();
  }, [active, onReach]);
  return <div ref={ref} aria-hidden="true" style={{ height: 1 }} />;
}

/** 接近上一季时读取完整周表，各星期共用缓存。 */
function ArchiveWall({ seasons, seen, ...props }: WallProps & { seasons: string[]; seen: ReadonlySet<string> }) {
  const season = seasons[0];
  const [requested, setRequested] = useState(false);
  const load = useCallback((refresh: boolean, showSnapshot: (week: BangumiListResponse) => void) =>
    loadBangumiWeek({ season }, refresh, showSnapshot), [season]);
  const archive = useViewQuery(requested ? viewKey('anime:wall:season', season) : null, load, {
    enabled: props.active, maxAgeMs: 10 * 60_000,
  });
  if (!requested) return <WallEnd active={props.active} onReach={() => setRequested(true)} />;
  const warning = (archive.error || archive.data?.is_fallback) && (
    <div role="status">{archive.data?.message || '该季度暂时无法加载'} <button type="button" className="ml-button sm" onClick={archive.refresh}>重试</button></div>
  );
  if (!archive.data || (archive.data.is_fallback && archive.data.season !== season)) {
    return warning || <BangumiGridSkeleton count={3} />;
  }
  return <>{warning}<SeasonWall {...props} week={archive.data}
    older={warning ? [] : seasons.slice(1)} seen={seen} archiveSeason={season} /></>;
}

/** 保留已展示的封面，跨季度追加时按番剧编号去重。 */
function SeasonWall({ week, older, seen, archiveSeason, day, query, active, refreshTick, onSelect }: WallProps & {
  week: BangumiListResponse; older: string[]; seen: ReadonlySet<string>; archiveSeason?: string;
}) {
  const [limit, setLimit] = useState(BATCH_SIZE);
  const filters = useAppStore((s) => s.stageFilters.wall);
  const grouped = day === 'all' && !query.trim() && filters.sort === '播出顺序';
  const cards = useMemo(() => {
    const matching = week.items.filter((card) => (day === 'all' || card.day_of_week === day) &&
      (filters.updates === '全部番剧' || card.updated_today) && !seen.has(card.bangumi_id));
    if (filters.sort !== '播出顺序') {
      const direction = filters.sort === '标题降序' ? -1 : 1;
      return matching.sort((a, b) => direction * a.title.localeCompare(b.title, 'zh-CN', { numeric: true }));
    }
    return grouped ? matching.sort((a, b) => DAY_ORDER.indexOf(a.day_of_week) - DAY_ORDER.indexOf(b.day_of_week)) : matching;
  }, [week, day, grouped, seen, filters]);
  const shown = cards.slice(0, limit);
  const firstCovers = archiveSeason ? [] : shown.slice(0, 5);
  const label = archiveSeason && `${archiveSeason.slice(0, 4)} 年${'冬春夏秋'[Number(archiveSeason.slice(-1)) - 1]}季`;
  const buckets = new Map<string, BangumiCard[]>();
  for (const card of shown) {
    const key = grouped ? card.day_of_week : '';
    const bucket = buckets.get(key);
    if (bucket) bucket.push(card);
    else buckets.set(key, [card]);
  }

  const grid = (cards: BangumiCard[]) => (
    <div className="bangumi-grid">
      {cards.map((card) => (
        <button
          key={card.bangumi_id}
          type="button"
          className="bangumi-card"
          onClick={() => onSelect(card)}
        >
          <div className={`bangumi-poster art-${card.cover_theme || 'slate'}`}>
            <CoverImage key={refreshTick} src={card.cover_url} alt={card.title}
              priority={firstCovers[0] === card ? 'high' : firstCovers.includes(card) ? 'eager' : undefined} />
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 4 }}>
              {card.updated_today ? (
                <span className="badge dot success" style={{ fontSize: 10.5, padding: '1px 6px' }}>
                  今日更新
                </span>
              ) : (
                <span />
              )}
              <span className="cover-pill" style={{ fontSize: 10 }}>
                {card.day_label}
              </span>
            </div>
            <div className="cover-word">{card.title.slice(0, 2)}</div>
            {card.update_text && (
              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <span className="cover-pill" style={{ fontSize: 10 }}>
                  {card.update_text}
                </span>
              </div>
            )}
          </div>
          <div className="bangumi-card-body">
            <span className="bangumi-card-title" title={card.title}>
              {card.title}
            </span>
            <span className="bangumi-card-meta">点击查看字幕组与种子</span>
          </div>
        </button>
      ))}
    </div>
  );

  return <>
    {label && shown.length > 0 && <div className="bangumi-day-header"><h3>{label}</h3><div className="bangumi-day-line" /></div>}
    {!archiveSeason && !cards.length && <div className="ed-card empty-state">
      <span>{week.message || '未找到匹配的番剧，请更换搜索词或切换至「种子列表」查找其他来源'}</span>
    </div>}
    {Array.from(buckets, ([key, group]) => (
      <div key={key} className="bangumi-day-section">
        {grouped && <div className="bangumi-day-header">
          <h3>{DAY_TITLES[key] || group[0].day_label}</h3>
          <span className="badge mono">{cards.filter((card) => card.day_of_week === key).length} 部</span>
          <div className="bangumi-day-line" />
        </div>}
        {grid(group)}
      </div>
    ))}
    {shown.length < cards.length
      ? <WallEnd active={active} onReach={() => setLimit(limit + BATCH_SIZE)} />
      : older.length > 0 && <ArchiveWall key={older[0]} seasons={older} seen={new Set([...seen, ...cards.map((card) => card.bangumi_id)])}
          day={day} query={query} active={active} refreshTick={refreshTick} onSelect={onSelect} />}
  </>;
}

const EMPTY = new Set<string>();

export function BangumiWall({ week, ...props }: WallProps & { week: BangumiListResponse }) {
  const current = week.season;
  const filters = useAppStore((s) => s.stageFilters.wall);
  const older = props.query.trim() || !current || filters.updates === '今日有更新' ? [] : (week.seasons ?? []).filter((season) => season < current);
  return <SeasonWall key={viewKey(props.query, props.day, filters.sort, filters.updates)} {...props} week={week} older={older} seen={EMPTY} />;
}
