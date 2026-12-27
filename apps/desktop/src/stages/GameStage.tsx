import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { Bookmark, CalendarDays, ChevronLeft, ChevronRight, Grid2X2, Grid3X3, KeyRound, List, Plus, Sparkles, Star } from 'lucide-react';
import { api } from '@/api/client';
import { CoverImage } from '@/components/CoverImage';
import { CoverSize } from '@/components/BrowseTools';
import { FilterTrigger } from '@/components/FilterPopover';
import { FilterChips, type ActiveFilter } from '@/components/FilterSummary';
import { GameCover, GameDetails } from '@/components/GameDetails';
import { GameAccessDialog, GameDialog, GameField, GameFilterDialog, gameError } from '@/components/GameDialogs';
import { Refresh, SourcePicker } from '@/components/MediaTools';
import { ResultField, ResultTable } from '@/components/ResultTable';
import { ResultToolbar, SortControl } from '@/components/ResultToolbar';
import { RowsSkeleton } from '@/components/Skeleton';
import { EmptyState } from '@/components/ui/EmptyState';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { StageToolbar } from '@/components/StageToolbar';
import { useAppStore } from '@/store/useAppStore';
import type { Game, GameRecord, GameSave } from '@/types/games';
import {
  changeMonth, elapsed, gameDefaults, gameOrigins, gamePrefs, gameScore, gameSections, gameSorts, gameSources, localGame,
  matchesGame, optionNames, orderGames, type GameFilters, type GamePrefs, type GameSection,
} from '@/utils/games';
import { useViewQuery } from '@/utils/useViewQuery';
import '@/styles/games.css';

const layoutOptions = [['grid', '大封面网格', Grid2X2], ['compact', '紧凑网格', Grid3X3], ['list', '详细列表', List]] as const;
const platforms: Record<string, string> = { Windows: 'win', Android: 'and', iOS: 'ios', macOS: 'mac', Linux: 'lin' };
const categories = (Object.keys(gameSections) as GameSection[]).map(value => ({ value, label: gameSections[value] }));

function summary(values: string[]) {
  return values.length > 1 ? values[0] + ' +' + (values.length - 1) : values[0] || '';
}

function GameSpotlight({ items, current, change, open }: {
  items: Game[]; current: Game; change: (key: string) => void; open: (game: Game) => void;
}) {
  const origins = gameOrigins(current);
  const title = current.title;
  const intro = current.intro.replace(/^#+\s*/gm, '').replace(/\s+/g, ' ').trim();
  return <section className="game-spotlight" aria-label="近期精选">
    <div className="game-backdrop" aria-hidden="true">
      <CoverImage src={current.banner} alt="" priority="high" withScrim={false} />
    </div>
    <div className="game-feature-copy">
      <div className="game-feature-meta"><Sparkles size={14} />近期精选
        {current.date && <time>{current.date}</time>}
      </div>
      <h2 title={title}>{title}</h2>
      <p>{intro || [current.company, current.original, ...current.tags.slice(0, 3)].filter(Boolean).join(' · ')}</p>
      <div className="line game-feature-actions">
        <button type="button" className="ml-button sm" onClick={() => open(current)}>查看详情 <ChevronRight /></button>
        {!!origins.length && <small className="ellipsis" title={origins.map(s => gameSources[s]).join(' · ')}>
          {origins.length === 1 ? gameSources[origins[0]] : origins.length + ' 个来源'}
        </small>}
      </div>
    </div>
    <div className="game-features" role="group" aria-label="切换精选作品">
      {items.map(game => <button key={game.key} title={game.title} aria-label={'推荐 ' + game.title}
        aria-pressed={game.key === current.key} onClick={() => change(game.key)}>
        <GameCover game={game} />
      </button>)}
    </div>
  </section>;
}

function MonthPicker({ month, change, today }: { month: string; change: (month: string) => void; today: string }) {
  return <div className="game-month line" role="group" aria-label="发售月份">
    <button className="icon-btn-30" aria-label="上个月" onClick={() => change(changeMonth(month, -1))}><ChevronLeft /></button>
    <button className="game-month-current" title="返回本月" onClick={() => change(today)}>
      <CalendarDays size={15} />{month.slice(0, 4)} 年 {Number(month.slice(5))} 月</button>
    <button className="icon-btn-30" aria-label="下个月" disabled={month >= today}
      onClick={() => change(changeMonth(month, 1))}><ChevronRight /></button>
  </div>;
}

function GameTile({ work, row, rating, list, local, show, toggle, preview }: {
  work: Game; row?: GameRecord; rating: string; list: boolean; local: boolean;
  show: () => void; toggle: () => void; preview: (game?: Game) => void;
}) {
  const hover = { onMouseEnter: () => preview(work), onMouseLeave: () => preview() };
  const score = gameScore(work, rating);
  const origins = gameOrigins(work).map(src => gameSources[src]);
  const originLabel = origins.length > 1 ? origins.length + ' 个来源' : origins[0];
  const language = work.languages.some(l => /中文|汉化/.test(l)) ? '中文' : work.languages[0];
  const count = origins.length === 1 ? work.links.find(l => l.count)?.count : null;
  const version = work.links.some(l => l.action === 'direct') ? '可直下' :
    work.links.find(l => /补丁|存档/.test(l.kind))?.kind;
  const info = local ? '' : version || (count ? count + ' 项资源' : '');
  const platforms = work.platforms.join(' · ');
  const primary = [work.company, info, work.original !== work.title && work.original].filter(Boolean).join(' · ');
  const flag = row?.running ? '运行中' : local && row?.executable ? '可启动' : work.links.some(x => x.kind === '试玩版') ? '试玩版' :
    work.free ? '免费' : work.adult ? '成人' : '';
  const sub = local ? (row?.running ? '运行中' : elapsed(row?.seconds || 0)) :
    [work.date, work.company || work.tags.slice(0, 2).join(' · ')].filter(Boolean).join(' · ');
  const favorite = <button className="icon-btn-30 game-bookmark" title={row?.favorite ? '取消收藏' : '收藏游戏'}
    aria-label={'收藏 ' + work.title} aria-pressed={!!row?.favorite} onClick={toggle}>
    <Bookmark fill={row?.favorite ? 'currentColor' : 'none'} /></button>;
  const scoreTag = score == null ? null : <span className="game-score" title={rating || Object.keys(work.ratings).find(k => work.ratings[k] === score)}>
    <Star size={12} fill="currentColor" />{score.toFixed(1)}</span>;
  if (list) return <article role="row" className="media-row game-result" {...hover}>
    <div className="result-summary" role="cell">
      <span className="row-cover"><GameCover game={work} /></span>
      <button className="result-caption game-open" onClick={show} title={work.title}>
        <strong className="ellipsis">{work.title}</strong><small className="ellipsis" title={primary}>{primary || sub}</small>
      </button>
    </div>
    <ResultField field="source" title={local ? platforms : origins.join(' · ') || platforms}>
      {local ? summary(work.platforms) : originLabel || summary(work.platforms)}</ResultField>
    <ResultField title={local ? undefined : work.languages.join(' · ')}>
      {local ? elapsed(row?.seconds || 0) : summary(work.languages)}</ResultField>
    <ResultField>{scoreTag}</ResultField>
    <ResultField>{work.date}</ResultField>
    <div role="cell" className="actions">{favorite}
      <button className="ml-button sm" onClick={show}>{local ? '管理' : '资源'}<ChevronRight /></button></div>
  </article>;
  return <article className="game-tile" {...hover}>
    <button className="game-open" onClick={show} title={work.title} aria-label={'查看 ' + work.title}>
      <GameCover game={work} />
      {flag && <span className="game-flag">{flag}</span>}
      <div className="line"><strong className="ellipsis grow">{work.title}</strong>{scoreTag}</div>
      <small className="ellipsis" title={sub}>{sub}</small>
      {!local && <span className="game-tile-meta">
        <span className="ellipsis" title={origins.length ? origins.join(' · ') : platforms}>
          {originLabel || work.platforms[0] || language || ''}</span>
        {(info || (language && (originLabel || work.platforms.length > 0))) && <span className="ellipsis">
          {info || language}</span>}
      </span>}
    </button>
    {favorite}
  </article>;
}

function gameFilterEntries(filters: GameFilters, update: (f: GameFilters) => void): ActiveFilter[] {
  const chips: ActiveFilter[] = Object.entries({ ...optionNames, company: '会社' }).flatMap(([key, label]) => {
    const value = filters[key as keyof typeof optionNames | 'company'];
    return value ? [{ key, label, value, remove: () => update({ ...filters, [key]: '' }) }] : [];
  });
  for (const key of ['include', 'exclude'] as const) {
    for (const tag of filters[key]) chips.push({
      key: key + ':' + tag, label: key === 'exclude' ? '排除' : '包含', value: tag,
      remove: () => update({ ...filters, [key]: filters[key].filter(t => t !== tag) }),
    });
  }
  return chips;
}

export function GameStage({ active = true }: { active?: boolean }) {
  const q = useAppStore(s => s.stageSubmittedQueries.games);
  const nonce = useAppStore(s => s.stageSearchNonces.games);
  const completed = useAppStore(s => s.tasks.filter(t => t.category === 'cloud' && t.status === 'completed').length);
  const [prefs, setPrefs] = useState(gamePrefs);
  const [section, setSection] = useState<GameSection>('all');
  const [source, setSource] = useState('all');
  const [filters, updateFilters] = useState(gameDefaults);
  const [modal, setModal] = useState<'filters' | 'access' | 'add'>();
  const [selected, select] = useState<Game>();
  const [newName, setName] = useState('');
  const [revision, refresh] = useState(0);
  const [records, setRecords] = useState<GameRecord[]>([]);
  const [libraryError, setError] = useState('');
  const [trail, setTrail] = useState<string[]>([]);
  const [paging, setPaging] = useState('');
  const body = useRef<HTMLDivElement>(null);
  const local = section === 'local';
  const fromSite = /^(?:https?:\/\/)?(?:www\.)?(?:touchgal\.pro|galgames\.vip)\//i.test(q);
  useEffect(() => {
    if (fromSite) {
      setSection('all');
      setSource('all');
      updateFilters(gameDefaults);
    }
  }, [fromSite, nonce]);
  const adult = filters.age.includes('成人');
  const changePrefs = (p: Partial<GamePrefs>) => setPrefs(prev => ({ ...prev, ...p }));
  const close = () => setModal(undefined);
  const seq = useRef(0);
  const reload = useCallback(async () => {
    const ticket = ++seq.current;
    try {
      const res = await api.gameLibrary();
      if (seq.current === ticket) { setRecords(res.items); setError(''); }
    } catch (e) {
      if (seq.current === ticket) setError(e instanceof Error ? e.message : '无法读取本地游戏');
    }
  }, []);
  const running = records.some(r => r.running);
  useEffect(() => {
    if (!active) return;
    void reload();
    if (running) {
      const timer = setInterval(() => void reload(), 4000);
      return () => clearInterval(timer);
    }
  }, [active, completed, running, reload]);
  useEffect(() => {
    try { localStorage.setItem('games:view', JSON.stringify(prefs)); } catch { /* 只保留本次显示设置。 */ }
  }, [prefs]);
  const recordMap = useMemo(() => new Map(records.map(r => [r.game.key, r])), [records]);
  async function save(input: GameSave) {
    const row = await api.saveGame(input);
    ++seq.current;
    setRecords(prev => [row, ...prev.filter(r => r.game.key !== row.game.key)]);
    return row;
  }
  const sort = prefs.sort === '评分优先' ? 'rating_' + (filters.rating || 'Bangumi').toLowerCase() : '';
  const today = changeMonth(new Date().getFullYear() + '-' + (new Date().getMonth() + 1), 0);
  const [month, setMonth] = useState(today);
  const [feed, setFeed] = useState<'all' | 'demo' | 'translated'>('all');
  const calendar = section === 'new' && !q;
  const requestedMonth = calendar ? month : '';
  const sectionKey = feed === 'demo' && section === 'free' ? 'demo' :
    feed === 'translated' && section === 'patches' ? 'translated' : section;
  const scope = JSON.stringify({ sectionKey, q, adult, platform: platforms[filters.platform] || '', sort,
    revision, nonce, requestedMonth });
  const history = paging === scope ? trail : [];
  const cursor = history.at(-1) || '';
  const load = useCallback(() => api.games({ section: sectionKey, source: 'all', q, cursor, adult, sort,
    month: requestedMonth, platform: platforms[filters.platform] || '' }),
    [sectionKey, q, cursor, adult, sort, requestedMonth, filters.platform]);
  const remote = useViewQuery(local ? null : 'games:' + scope + cursor, load, { enabled: active && !local });
  const page = remote.data;
  // 把已查到的版本带回对应的列表，切页、重新检索或刷新时释放旧详情。
  const [resolved, setResolved] = useState<Map<string, Game>>(() => new Map());
  const [hovered, preview] = useState<Game>();
  const requests = useRef(new Map<string, { job: ReturnType<typeof api.gameDetail>; controller: AbortController }>());
  useEffect(() => {
    const pending = requests.current;
    setResolved(new Map());
    preview(undefined);
    return () => {
      pending.forEach(entry => entry.controller.abort());
      pending.clear();
    };
  }, [page, local, adult, revision]);
  const readDetails = useCallback((game: Game) => {
    const cached = requests.current.get(game.key);
    if (cached) return cached.job;
    const controller = new AbortController();
    const job = api.gameDetail(game, adult, controller.signal);
    requests.current.set(game.key, { controller, job });
    void job.then(data => {
      if (!controller.signal.aborted) {
        setResolved(prev => new Map(prev).set(game.key, data.game));
        if (data.notices.length) requests.current.delete(game.key);
      }
    }, () => { if (!controller.signal.aborted) requests.current.delete(game.key); });
    return job;
  }, [adult]);
  useEffect(() => { if (body.current) body.current.scrollTop = 0; }, [scope, cursor, source]);
  const rows = (local ? records.map(r => r.game).filter(g =>
    !q || [g.title, g.original, g.company, ...g.tags].join(' ').toLowerCase().includes(q.toLowerCase())) : page?.items || [])
    .map(game => resolved.get(game.key) || game);
  const sourceOptions = Array.from(new Set(rows.flatMap(gameOrigins)));
  const selectedSource = sourceOptions.includes(source) ? source : 'all';
  const results = orderGames(rows.filter(g => (selectedSource === 'all' || gameOrigins(g).includes(selectedSource))
    && matchesGame(g, filters, recordMap.get(g.key))), prefs, filters.rating, recordMap);
  const list = prefs.layout === 'list';
  const featured = section === 'all' && !q && !cursor && prefs.layout === 'grid' &&
    prefs.sort === '综合推荐' && !prefs.reverse && selectedSource === 'all' && results.length === rows.length
    ? results.filter(g => g.banner && g.cover && !g.adult).slice(0, 4) : [];
  const [spotlight, setSpotlight] = useState('');
  const current = featured.length >= 2 ? featured.find(g => g.key === spotlight) || featured[0] : undefined;
  // 仅核对当前精选、检索首项或鼠标停留的作品，避免为整页游戏逐站请求详情。
  const candidate = hovered || current || (section === 'all' && selectedSource === 'all' ? results[0] : undefined);
  useEffect(() => {
    if (!active || local || selected || modal || !candidate?.refs.nextmoe || resolved.has(candidate.key)) return;
    const timer = window.setTimeout(() => { void readDetails(candidate); }, 650);
    return () => window.clearTimeout(timer);
  }, [active, local, selected, modal, candidate, resolved, readDetails]);
  const heading = q && !local ? '搜索结果' : section === 'all' ? '游戏资源库' : gameSections[section];
  const tiles = results.map(work => {
    const row = recordMap.get(work.key);
    return <GameTile key={work.key} work={work} row={row} rating={filters.rating} list={list} local={local} preview={preview}
      show={() => select(fromSite && row ? row.game : work)} toggle={() => void save({ game: row?.game || work, favorite: !row?.favorite }).catch(gameError)} />;
  });
  const error = local ? libraryError : remote.error?.message;
  const entries = gameFilterEntries(filters, updateFilters);
  if (!local && selectedSource !== 'all') entries.unshift({
    key: 'source', label: '游戏来源', value: gameSources[selectedSource], remove: () => setSource('all'),
  });
  function addGame() {
    setName(fromSite ? '' : q);
    setModal('add');
  }
  function choose(section: GameSection) {
    setSection(section);
    setSource('all');
    setFeed('all');
    if (q) useAppStore.getState().submitStageSearch('games', '');
    setTrail([]);
    updateFilters(f => ({ ...f, local: '' }));
  }
  return <section className="workbench game-stage">
    <StageToolbar label="游戏库分类" value={section} tabs={categories} onChange={value => choose(value)}>
      {!local && sourceOptions.length > 0 && <SourcePicker ariaLabel="游戏来源" value={selectedSource}
        sources={sourceOptions} names={gameSources} change={setSource} showStatus={false} />}
      <FilterTrigger count={entries.length} open={modal === 'filters'} onClick={() => setModal('filters')} />
      <Refresh busy={!local && remote.loading} onClick={() => local ? void reload() : remote.refresh()} />
    </StageToolbar>
    <ResultToolbar main heading={<><h2>{heading}</h2>
      <small className="browse-count">{results.length === rows.length ? rows.length : results.length + ' / ' + rows.length} 部</small></>}
      actions={<>
        <SortControl ariaLabel="游戏排序" name="游戏" value={prefs.sort} asc={prefs.sort === '标题' ? !prefs.reverse : prefs.reverse}
          options={gameSorts.map(value => ({ value, label: value }))}
          onChange={sort => changePrefs({ sort, reverse: false })} onReverse={() => changePrefs({ reverse: !prefs.reverse })} />
        <div className="browse-modes" role="group" aria-label="结果布局">
          {layoutOptions.map(([layout, label, Icon]) => <button key={layout} aria-pressed={layout === prefs.layout} title={label}
            className="icon-btn-30" aria-label={label} onClick={() => changePrefs({ layout, size: layout === 'compact' ? 142 : 196 })}><Icon /></button>)}
        </div>
        {!list && <CoverSize value={prefs.size} change={size => changePrefs({ size })} />}
      </>}>
      {calendar && <MonthPicker month={month} change={setMonth} today={today} />}
      {(section === 'patches' || section === 'free') && <div className="chips game-feed">
        <button aria-pressed={feed === 'all'} onClick={() => setFeed('all')}>全部</button>
        {section === 'free' ? <button aria-pressed={feed === 'demo'} onClick={() => setFeed('demo')}>试玩版</button>
          : <button aria-pressed={feed === 'translated'} onClick={() => setFeed('translated')}>汉化更新</button>}
      </div>}
      <div className="browse-quick">
        {(['platform', 'language', local ? 'local' : 'genre'] as const).map(name =>
          <GameField quick key={name} name={name} filters={filters} change={updateFilters} />)}
      </div>
      <div className="browse-presets">
        <button className="ml-button sm ghost" onClick={addGame}><Plus />添加游戏</button>
        <button className="icon-btn-30" aria-label="游戏来源设置" title="游戏来源设置"
          onClick={() => setModal('access')}><KeyRound /></button>
      </div>
    </ResultToolbar>
    <FilterChips entries={entries} reset={() => { setSource('all'); updateFilters(gameDefaults); }} />
    <div className="work-body stack" ref={body}>
      {error && <InlineAlert level="warn" actions={[{ label: '重试', onClick: () => local ? void reload() : remote.refresh() }]}>{error}</InlineAlert>}
      {!local && !!page?.notices.length && <small className="game-notice">{page.notices.join('　')}</small>}
      {current && <GameSpotlight items={featured} current={current} change={setSpotlight} open={select} />}
      {!local && remote.loading && !page ? <RowsSkeleton /> : !results.length ?
        <EmptyState title={local && !records.length ? '还没有本地游戏' : '当前条件下没有匹配的游戏'}
          description={local ? '可收藏作品或添加本地游戏，下载后也会在这里显示。' :
            rows.length ? '试试移除筛选条件，或查看下一页。' : '可在顶部输入中日文作品名，或切换到其他来源。'} /> :
        list ? <ResultTable name="游戏列表" title="作品与会社"
          fields={[[ local ? '平台' : '来源 / 平台', 112 ], [local ? '已游玩' : '语言', 100], ['评分', 66], ['发行日期', 96]]} actions={116}>
          {tiles}</ResultTable> :
          <div className={'browse-grid game-grid layout-' + prefs.layout} style={{ '--browse-width': prefs.size + 'px' } as CSSProperties}>
            {tiles}
          </div>}
      {!local && (!!history.length || page?.next_cursor) && <div className="line game-pages">
        <button className="ml-button sm" disabled={!history.length} onClick={() => setTrail(history.slice(0, -1))}>上一页</button>
        <small>第 {history.length + 1} 页</small>
        <button className="ml-button sm" disabled={!page?.next_cursor} onClick={() => {
          setPaging(scope); setTrail([...history, page!.next_cursor]);
        }}>下一页</button>
      </div>}
    </div>
    {active && modal === 'filters' && <GameFilterDialog current={filters} local={local} items={rows} close={close}
      apply={f => { updateFilters(f); close(); }} />}
    {active && modal === 'access' && <GameAccessDialog close={close} changed={() => refresh(n => n + 1)} />}
    {active && modal === 'add' && <GameDialog title="添加游戏" close={close}>
      <form className="game-dialog-body stack" onSubmit={async e => {
        e.preventDefault();
        if (!newName.trim()) return;
        try {
          const row = await save({ game: localGame(newName.trim()) });
          close(); choose('local'); useAppStore.getState().submitStageSearch('games', ''); select(row.game);
        } catch (e) { gameError(e); }
      }}>
        <input autoFocus required aria-label="游戏名称" placeholder="输入游戏名称" maxLength={120}
          value={newName} onChange={e => setName(e.target.value)} />
        <small>添加后可以绑定本地游戏程序，或导入网盘分享和压缩包地址。</small>
        <button className="ml-button primary" disabled={!newName.trim()}>添加并打开</button>
      </form>
    </GameDialog>}
    {active && selected && <GameDetails key={selected.key} game={selected} record={recordMap.get(selected.key)}
      adult={adult} readDetails={readDetails} close={() => select(undefined)} reload={reload} save={save} search={name => {
        select(undefined); choose('all'); updateFilters(gameDefaults); useAppStore.getState().submitStageSearch('games', name);
      }} />}
  </section>;
}
