import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ChevronRight, Copy, Grid2x2, List, PanelRight, Plus, RefreshCw, Rss, Trash2 } from 'lucide-react';
import { api, loadBangumiWeek } from '@/api/client';
import { BangumiWall } from '@/components/BangumiWall';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { BangumiGridSkeleton, CompactTableRowsSkeleton } from '@/components/Skeleton';
import { SearchPages } from '@/components/SearchPages';
import { useAppStore } from '@/store/useAppStore';
import type { BangumiCard, BangumiListResponse, MediaItem } from '@/types/api';
import { loadView, viewKey } from '@/utils/viewCache';
import { useViewQuery } from '@/utils/useViewQuery';
import { minimumSeeders, SOURCE_NAMES, sourceFailure, useMediaSearch } from '@/utils/useMediaSearch';

const DAY_PILLS = [
  { key: 'all', label: '全部' },
  { key: 'mon', label: '周一' },
  { key: 'tue', label: '周二' },
  { key: 'wed', label: '周三' },
  { key: 'thu', label: '周四' },
  { key: 'fri', label: '周五' },
  { key: 'sat', label: '周六' },
  { key: 'sun', label: '周日' },
  { key: 'movie', label: '剧场版' },
  { key: 'ova', label: 'OVA / 特别篇' },
];

const SOURCE_PILLS = [
  { key: 'all', label: '全部源' },
  { key: 'nyaa', label: 'Nyaa' },
  { key: 'mikan', label: 'Mikan' },
  { key: 'dmhy', label: '动漫花园' },
  { key: 'bangumi_moe', label: '萌番组' },
  { key: 'acgrip', label: 'ACG.RIP' },
  { key: 'tokyotosho', label: 'Tokyo Toshokan' },
];
const ALL_TORRENT_SOURCES = SOURCE_PILLS.slice(1).map((source) => source.key).join(',');

const JS_DAY_TO_KEY = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'] as const;

/** 获取本机当前日期对应的星期键值（mon ~ sun） */
function getTodayDayKey(): string {
  return JS_DAY_TO_KEY[new Date().getDay()] ?? 'mon';
}

/** 将后端返回的 ISO 发布时间格式化为紧凑本地时间 YYYY-MM-DD HH:mm */
function formatTorrentDate(publishedAt?: string | null): string {
  if (!publishedAt) return '--';
  const dt = new Date(publishedAt);
  if (Number.isNaN(dt.getTime())) return '--';
  const y = dt.getFullYear();
  const m = String(dt.getMonth() + 1).padStart(2, '0');
  const d = String(dt.getDate()).padStart(2, '0');
  const hh = String(dt.getHours()).padStart(2, '0');
  const mm = String(dt.getMinutes()).padStart(2, '0');
  return `${y}-${m}-${d} ${hh}:${mm}`;
}

export function AnimeStage({ active = true }: { active?: boolean }) {
  const online = useAppStore((s) => s.backendOnline);
  const submittedQuery = useAppStore((s) => s.stageSubmittedQueries.anime);
  const searchNonce = useAppStore((s) => s.stageSearchNonces.anime);
  const filters = useAppStore((s) => s.stageFilters.anime);
  const rssList = useAppStore((s) => s.rssList);
  const rssInterval = useAppStore((s) => s.rssIntervalMinutes);
  const rssCollapsed = useAppStore((s) => s.rssCollapsed);
  const toggleRssCollapsed = useAppStore((s) => s.toggleRssCollapsed);
  const toggleRssEnabled = useAppStore((s) => s.toggleRssEnabled);
  const deleteRss = useAppStore((s) => s.deleteRss);
  const syncRssNow = useAppStore((s) => s.syncRssNow);
  const refreshRss = useAppStore((s) => s.refreshRss);
  const setRssAddDialogOpen = useAppStore((s) => s.setRssAddDialogOpen);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const settings = useAppStore((s) => s.settings);
  const showToast = useAppStore((s) => s.showToast);

  /** 默认 Mikan 风格「番剧封面墙」视图，支持一键切「种子列表」 */
  const [viewMode, setViewMode] = useState<'wall' | 'torrents'>('wall');
  const [todayKey, setTodayKey] = useState<string>(() => getTodayDayKey());
  const [day, setDay] = useState('all');
  const [provider, setProvider] = useState('all');

  // 点击番剧进入的详情子视图
  const [selectedBangumi, setSelectedBangumi] = useState<BangumiCard | null>(null);
  const wallRef = useRef<HTMLElement>(null);
  const returnTo = useRef<{ top: number; focus: HTMLElement | null } | null>(null);
  const [activeSubgroupId, setActiveSubgroupId] = useState<string>('all');
  const [subscribing, setSubscribing] = useState(false);

  // 种子直搜列表数据
  const [selectedRowId, setSelectedRowId] = useState<string | null>(null);
  const [syncingRss, setSyncingRss] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const wasActiveRef = useRef(false);
  const lastOpenDay = useRef<string | null>(null);

  function openBangumi(card: BangumiCard) {
    returnTo.current = {
      top: wallRef.current?.closest('.ed-scroll')?.scrollTop ?? 0,
      focus: document.activeElement instanceof HTMLElement ? document.activeElement : null,
    };
    setSelectedBangumi(card);
  }

  useLayoutEffect(() => {
    const scroller = wallRef.current?.closest('.ed-scroll');
    const saved = returnTo.current;
    if (!scroller || !saved) return;
    scroller.scrollTop = selectedBangumi ? 0 : saved.top;
    if (!selectedBangumi) {
      saved.focus?.focus({ preventScroll: true });
      returnTo.current = null;
    }
  }, [selectedBangumi]);

  // 首次启动和跨日返回时更新周表，同日返回保留正在浏览的星期与番剧。
  useEffect(() => {
    if (active && online && !wasActiveRef.current) {
      const today = getTodayDayKey();
      if (lastOpenDay.current !== today) {
        setTodayKey(today);
        if (lastOpenDay.current !== null) setRefreshTick((t) => t + 1);
      }
      if (lastOpenDay.current !== null) void refreshRss();
      lastOpenDay.current = today;
    }
    wasActiveRef.current = active && online;
  }, [active, online, refreshRss]);

  // 同一搜索词只缓存完整周表，星期筛选与按钮选中态在同一次渲染生效。
  const weekKey = `anime:wall:all:${submittedQuery}`;
  const loadWeek = useCallback((refresh: boolean, showSnapshot: (week: BangumiListResponse) => void) =>
    loadBangumiWeek({ q: submittedQuery }, refresh, showSnapshot), [submittedQuery]);
  const { data: week, loading: wallLoading, error: wallError } = useViewQuery(
    viewMode === 'wall' ? weekKey : null,
    loadWeek, { enabled: active && online, maxAgeMs: 10 * 60_000, refreshKey: refreshTick, retryKey: searchNonce },
  );
  const wallRetryDelay = useRef(1000);
  useEffect(() => {
    if (!wallError) {
      if (week && !week.refresh_pending) wallRetryDelay.current = 1000;
      return;
    }
    if (!active || !online || viewMode !== 'wall' || (week && !week.refresh_pending)) return;
    const timer = window.setTimeout(() => {
      wallRetryDelay.current = Math.min(wallRetryDelay.current * 2, 30_000);
      void loadView(weekKey, loadWeek).catch(() => {});
    }, wallRetryDelay.current);
    return () => window.clearTimeout(timer);
  }, [active, online, viewMode, week, weekKey, loadWeek, wallError]);
  const retriedOfflineHome = useRef(false);
  useEffect(() => {
    if (!active || !online || viewMode !== 'wall' || submittedQuery || wallLoading ||
        !week?.is_fallback || retriedOfflineHome.current) return;
    // 数据源在启动时暂时离线，等服务端的降级缓存到期后再核对一次。
    const timer = window.setTimeout(() => {
      retriedOfflineHome.current = true;
      void loadView(weekKey, loadWeek, true).catch(() => {});
    }, 30_000);
    return () => window.clearTimeout(timer);
  }, [active, online, viewMode, submittedQuery, wallLoading, week, weekKey, loadWeek]);
  useEffect(() => {
    if (viewMode !== 'wall') return;
    setSelectedBangumi(null);
  }, [viewMode, day, submittedQuery, searchNonce, refreshTick]);

  const bangumiId = selectedBangumi?.bangumi_id;
  const loadDetail = useCallback(() => api.bangumiDetail(bangumiId!), [bangumiId]);
  const detailQuery = useViewQuery(bangumiId ? viewKey('anime-detail', bangumiId) : null, loadDetail, { enabled: active && online });
  const detail = detailQuery.data;
  const detailLoading = detailQuery.loading && !detail;
  useEffect(() => { setActiveSubgroupId('all'); }, [bangumiId]);
  useEffect(() => {
    if (detailQuery.error && active) showToast('加载番剧详情失败，请检查网络或代理设置', 'error');
  }, [detailQuery.error, active, showToast]);

  // 种子搜索返回分页结果，必须按接口实际使用的星期和筛选条件分别缓存。
  const searchDay = ['movie', 'ova'].includes(day) ? 'all' : day;
  const quality = filters.resolution !== '全部规格' ? filters.resolution : undefined;
  const subtitle = filters.subtitle !== '全部字幕' ? filters.subtitle : undefined;
  const minimum = minimumSeeders(filters.minSeeders);
  const searchParams = useMemo(() => ({
    category: 'anime', day: searchDay, q: submittedQuery, quality, subtitle_lang: subtitle, min_seeders: minimum, sort: filters.sort,
  }), [searchDay, submittedQuery, quality, subtitle, minimum, filters.sort]);
  const torrents = useMediaSearch(searchParams, provider === 'all' ? ALL_TORRENT_SOURCES : provider, {
    enabled: viewMode === 'torrents' && active && online, refreshKey: refreshTick, retryKey: searchNonce,
  });
  const torrentItems = torrents.data?.items;
  const torrentsLoading = torrents.loading;
  useEffect(() => {
    if (torrentItems) {
      setSelectedRowId((id) => id && torrentItems.some((item) => item.id === id) ? id : null);
    }
  }, [torrentItems]);

  const visibleDetailTorrents = useMemo(() => {
    if (!detail) return [];
    if (activeSubgroupId === 'all') return detail.torrents;
    const picked = detail.subgroups.find((s) => s.id === activeSubgroupId);
    return detail.torrents.filter(
      (t) =>
        String(t.metadata.subgroup_id || '') === activeSubgroupId ||
        (picked && t.metadata.subgroup === picked.name),
    );
  }, [detail, activeSubgroupId]);

  const handleDownload = async (item: MediaItem) => {
    const engine = settings.bt_engine === 'qbit' ? 'qbit' : 'aria2';
    await enqueueTask({
      title: item.title,
      category: 'anime',
      provider: item.provider,
      engine,
      engine_badge: engine === 'qbit' ? 'qBittorrent · BT' : 'aria2c · BT',
      payload: item.download_payload,
      options: {
        subgroup: item.metadata.subgroup,
        quality_tags: item.quality_tags,
      },
    });
  };

  const handleSubscribeBangumiRss = async () => {
    if (!detail) return;
    setSubscribing(true);
    try {
      const pickedSubgroup =
        activeSubgroupId !== 'all'
          ? detail.subgroups.find((s) => s.id === activeSubgroupId)
          : undefined;
      const rssUrl = pickedSubgroup?.rss_url || detail.rss_url;
      const subName = pickedSubgroup?.name || '全部字幕组';
      await api.createRss({
        title: pickedSubgroup ? `${detail.title} · ${subName}` : detail.title,
        subgroup: subName,
        feed_url: rssUrl,
        schedule_hint: detail.day_label ? `${detail.day_label}更新` : '定时追番',
      });
      await refreshRss();
      showToast(`已订阅 Mikan RSS：${detail.title} (${subName})`, 'success');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '添加 RSS 订阅失败', 'error');
    } finally {
      setSubscribing(false);
    }
  };

  const handleSyncRss = async () => {
    setSyncingRss(true);
    try {
      await syncRssNow();
    } finally {
      setSyncingRss(false);
    }
  };

  // 独立全宽番剧详情界面（不显示视图切换栏与右侧 Mikan RSS 追番面板）
  const detailView = viewMode === 'wall' && selectedBangumi && (
      <section key={`detail-${selectedBangumi.bangumi_id}`} className="stage-view view-detail-enter" aria-label="番剧详情">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <button
            type="button"
            className="ml-button sm"
            onClick={() => {
              setSelectedBangumi(null);
            }}
          >
            <ArrowLeft />
            <span>返回番剧封面墙</span>
          </button>
          <span style={{ fontSize: 12, color: 'var(--ed-text-muted)' }}>
            Mikan 番剧 ID #{selectedBangumi.bangumi_id}
          </span>
        </div>

        <div className="ed-card bangumi-detail-hero">
          <div className={`bangumi-detail-poster art-${selectedBangumi.cover_theme || 'slate'}`}>
            <CoverImage
              src={detail?.cover_url || selectedBangumi.cover_url}
              alt={selectedBangumi.title}
              withScrim={false}
            />
            <span className="poster-fallback-word" style={{ fontSize: 20, fontWeight: 700, opacity: 0.25 }}>
              {selectedBangumi.title.slice(0, 2)}
            </span>
          </div>

          <div style={{ flex: 1, minWidth: 220, display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <h2 style={{ fontSize: 17 }}>{detail?.title || selectedBangumi.title}</h2>
              <span className="badge">{detail?.day_label || selectedBangumi.day_label}</span>
              {detail && (
                <span className="badge dot success">
                  {detail.subgroups.length} 个字幕组 · {detail.torrents.length} 条种子
                </span>
              )}
            </div>
            <p style={{ fontSize: 12.5, color: 'var(--ed-text-secondary)' }}>
              选择下方字幕组可精准筛选种子，并一键将对应 Mikan RSS 地址加入自动追番列表。
            </p>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              {(() => {
                const pickedSubgroup =
                  activeSubgroupId !== 'all'
                    ? detail?.subgroups.find((s) => s.id === activeSubgroupId)
                    : undefined;
                const targetFeedUrl = (pickedSubgroup?.rss_url || detail?.rss_url || '').trim();
                const alreadySubscribed = Boolean(
                  targetFeedUrl && rssList.some((r) => r.feed_url.trim() === targetFeedUrl),
                );
                return (
                  <>
                    <button
                      type="button"
                      className={`ml-button sm ${alreadySubscribed ? 'soft' : 'primary'}`}
                      disabled={detailLoading || !detail || subscribing || alreadySubscribed}
                      onClick={() => void handleSubscribeBangumiRss()}
                    >
                      <Rss />
                      <span>
                        {subscribing
                          ? '正在订阅…'
                          : alreadySubscribed
                            ? '已订阅此 RSS'
                            : activeSubgroupId === 'all'
                              ? '订阅全字幕组 RSS'
                              : `订阅「${pickedSubgroup?.name ?? '所选字幕组'}」RSS`}
                      </span>
                    </button>
                    {activeSubgroupId === 'all' && !alreadySubscribed && (
                      <span style={{ fontSize: 11.5, color: 'var(--ed-text-muted)' }}>
                        建议先在下方选定单个字幕组再订阅，避免多组重复入队
                      </span>
                    )}
                  </>
                );
              })()}
            </div>
          </div>
        </div>

        {detail && detail.subgroups.length > 0 && (
          <div className="segmented-group" role="group" aria-label="字幕组筛选">
            <button
              type="button"
              className="pill-btn"
              aria-pressed={activeSubgroupId === 'all'}
              onClick={() => setActiveSubgroupId('all')}
            >
              全部字幕组 ({detail.torrents.length})
            </button>
            {detail.subgroups.map((sg) => (
              <button
                key={sg.id}
                type="button"
                className="pill-btn"
                aria-pressed={activeSubgroupId === sg.id}
                onClick={() => setActiveSubgroupId(sg.id)}
              >
                {sg.name} ({sg.count})
              </button>
            ))}
          </div>
        )}

        <div className="ed-card" style={{ overflow: 'hidden' }}>
          <table className="compact-table">
            <thead>
              <tr>
                <th>发行标题（字幕组 / 清晰度）</th>
                <th style={{ width: 148 }}>发布日期</th>
                <th style={{ width: 96 }}>体积</th>
                <th style={{ width: 92, textAlign: 'right' }}>操作</th>
              </tr>
            </thead>
            <tbody>
              {detailLoading ? (
                <tr>
                  <td colSpan={4} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                    正在加载该番剧的全部字幕组与种子…
                  </td>
                </tr>
              ) : visibleDetailTorrents.length === 0 ? (
                <tr>
                  <td colSpan={4} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                    该字幕组暂无可用种子，可切换「全部字幕组」或返回「种子列表」查找其他来源
                  </td>
                </tr>
              ) : (
                visibleDetailTorrents.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <div className="row-title">{item.title}</div>
                      <div className="row-meta">
                        {item.metadata.subgroup && <span className="badge info">{item.metadata.subgroup}</span>}
                        {item.quality_tags.map((tag) => (
                          <span key={tag} className="badge">
                            {tag}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td
                      className="mono"
                      style={{ fontSize: 12, color: 'var(--ed-text-secondary)', whiteSpace: 'nowrap' }}
                      title={item.published_at || undefined}
                    >
                      {formatTorrentDate(item.published_at)}
                    </td>
                    <td className="mono">{item.size_text || '--'}</td>
                    <td style={{ textAlign: 'right' }}>
                      <button
                        type="button"
                        className="ml-button soft sm"
                        onClick={() => void handleDownload(item)}
                      >
                        下载
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    );

  return (<>
    {detailView}
    <section ref={wallRef} hidden={Boolean(detailView)} className="stage-view" aria-label="动画番剧封面墙与 RSS 追番">
      <div className="section-bar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          {/* 视图模式切换：默认 Mikan 番剧封面墙 */}
          <div className="segmented-group" role="group" aria-label="动画视图切换">
            <button
              type="button"
              className="pill-btn"
              aria-pressed={viewMode === 'wall'}
              onClick={() => setViewMode('wall')}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
            >
              <Grid2x2 style={{ width: 13, height: 13 }} />
              <span>番剧封面墙</span>
            </button>
            <button
              type="button"
              className="pill-btn"
              aria-pressed={viewMode === 'torrents'}
              onClick={() => setViewMode('torrents')}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
            >
              <List style={{ width: 13, height: 13 }} />
              <span>种子列表</span>
            </button>
          </div>

          {/* 星期筛选 */}
          <div className="segmented-group" role="group" aria-label="星期筛选">
            {DAY_PILLS.filter((p) => viewMode === 'wall' || !['movie', 'ova'].includes(p.key)).map((p) => (
              <button
                key={p.key}
                type="button"
                className="pill-btn"
                aria-pressed={(viewMode === 'wall' ? day : searchDay) === p.key}
                onClick={() => setDay(p.key)}
              >
                {p.label}
                {p.key === todayKey ? ' · 今' : ''}
              </button>
            ))}
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          {viewMode === 'wall' && <FilterPopoverButton stage="wall" />}
          {viewMode === 'torrents' && (
            <>
              <div className="inline-switch" role="group" aria-label="动画源站">
                {SOURCE_PILLS.map((p) => (
                  <button
                    key={p.key}
                    type="button"
                    className="pill-btn"
                    aria-pressed={provider === p.key}
                    onClick={() => setProvider(p.key)}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
              <FilterPopoverButton stage="anime" />
            </>
          )}

          <button
            type="button"
            className="ml-button sm"
            disabled={wallLoading || torrentsLoading}
            title={(viewMode === 'wall' && week?.message) || '穿透缓存重新拉取最新数据'}
            onClick={() => setRefreshTick((n) => n + 1)}
          >
            <RefreshCw className={wallLoading || torrentsLoading ? 'spin' : ''} />
            <span>{wallLoading || torrentsLoading ? '刷新中' : '刷新'}</span>
          </button>

          <button
            type="button"
            className="ml-button sm"
            onClick={toggleRssCollapsed}
            title="折叠或展开 Mikan RSS 追番面板"
          >
            <PanelRight />
            <span>{rssCollapsed ? '展开追番' : '收起追番'}</span>
          </button>
        </div>
      </div>

      {week?.is_fallback && viewMode === 'wall' && (
        <div style={{ fontSize: 12, color: 'var(--ed-text-muted)', padding: '0 2px' }}>
          {week.message}
        </div>
      )}

      <div className="anime-layout">
        <div key={viewMode} className="anime-table-col view-swap-enter" style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
          {viewMode === 'wall' ? (
            /* 视图 A：Mikan 风格按星期番剧封面墙 */
            wallLoading && !week ? (
              <BangumiGridSkeleton count={12} />
            ) : week ? (
              <BangumiWall week={week} day={day} query={submittedQuery} active={active && online && !selectedBangumi}
                refreshTick={refreshTick} onSelect={openBangumi} />
            ) : (
              <div className="ed-card empty-state">周表暂时无法加载，请检查本地服务连接</div>
            )
          ) : (
            /* 各发布站的种子直搜列表 */
            <div className="ed-card" style={{ overflow: 'hidden' }}>
              <table className="compact-table">
                <thead>
                  <tr>
                    <th>动画发行标题（自动提取字幕组 / 清晰度）</th>
                    <th style={{ width: 82 }}>源站</th>
                    <th style={{ width: 142 }}>发布日期</th>
                    <th style={{ width: 90 }}>体积</th>
                    <th style={{ width: 78 }}>做种</th>
                    <th style={{ width: 92, textAlign: 'right' }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {torrentsLoading && !torrentItems?.length ? (
                    <CompactTableRowsSkeleton cols={6} rows={6} />
                  ) : !torrentItems?.length ? (
                    <tr>
                      <td colSpan={6} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                        {torrents.error?.message || sourceFailure(torrents.data) || '未找到匹配的动画资源，请尝试更换关键词或放宽筛选条件'}
                      </td>
                    </tr>
                  ) : (
                    torrentItems.map((item) => {
                      const isSelected = selectedRowId === item.id;
                      return (
                        <tr
                          key={item.id}
                          className={isSelected ? 'selected' : ''}
                          onClick={() => setSelectedRowId(item.id)}
                        >
                          <td>
                            <div className="row-title">{item.title}</div>
                            <div className="row-meta">
                              {item.quality_tags.map((tag) => (
                                <span key={tag} className="badge">
                                  {tag}
                                </span>
                              ))}
                            </div>
                          </td>
                          <td>
                            <span className="badge">{SOURCE_NAMES[item.provider] || item.provider}</span>
                          </td>
                          <td
                            className="mono"
                            style={{ fontSize: 12, color: 'var(--ed-text-secondary)', whiteSpace: 'nowrap' }}
                            title={item.published_at || undefined}
                          >
                            {formatTorrentDate(item.published_at)}
                          </td>
                          <td className="mono">{item.size_text}</td>
                          <td>
                            <span className="badge">{item.seeders ?? '—'}</span>
                          </td>
                          <td style={{ textAlign: 'right' }}>
                            <button
                              type="button"
                              className="ml-button soft sm"
                              disabled={!item.download_payload.magnet && !item.download_payload.torrent_url}
                              onClick={(e) => {
                                e.stopPropagation();
                                void handleDownload(item);
                              }}
                            >
                              下载
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
              <SearchPages {...torrents} count={torrentItems?.length ?? 0} />
            </div>
          )}
        </div>

        <aside
          className={`rss-panel-wrap ${rssCollapsed ? 'collapsed' : ''}`}
          aria-label="Mikan RSS 自动追番"
          aria-hidden={rssCollapsed}
        >
          <div className="ed-card rss-card-inner">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <strong style={{ fontSize: 13.5 }}>Mikan RSS 追番</strong>
                <span className="badge dot success">{rssInterval}m</span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 2 }}>
                <button
                  type="button"
                  className="icon-btn-30"
                  style={{ width: 26, height: 26 }}
                  title="新增追番订阅"
                  aria-label="新增追番订阅"
                  onClick={() => setRssAddDialogOpen(true)}
                >
                  <Plus />
                </button>
                <button
                  type="button"
                  className="icon-btn-30"
                  style={{ width: 26, height: 26 }}
                  title="折叠面板"
                  aria-label="折叠追番面板"
                  onClick={toggleRssCollapsed}
                >
                  <ChevronRight />
                </button>
              </div>
            </div>

            <div className="flat-list">
              {rssList.length === 0 ? (
                <div style={{ padding: '16px 0', fontSize: 12, color: 'var(--ed-text-muted)' }}>
                  暂无追番规则，点击任意番剧封面可一键订阅 Mikan RSS
                </div>
              ) : (
                rssList.map((sub) => (
                  <div key={sub.id} className="flat-row" style={{ alignItems: 'flex-start' }}>
                    <div className="flat-row-info" style={{ flex: 1 }}>
                      <strong title={sub.title}>{sub.title}</strong>
                      <small className="mono">{sub.status_text}</small>
                      {(sub.include_regex || sub.exclude_regex) && (
                        <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginTop: 4 }}>
                          {sub.include_regex && (
                            <span className="badge mono" style={{ fontSize: 10 }}>
                              含: {sub.include_regex}
                            </span>
                          )}
                          {sub.exclude_regex && (
                            <span className="badge mono" style={{ fontSize: 10 }}>
                              排: {sub.exclude_regex}
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0, paddingTop: 1 }}>
                      <button
                        type="button"
                        className="icon-btn-30"
                        style={{ width: 24, height: 24 }}
                        title="复制 RSS 订阅地址"
                        aria-label={`复制 ${sub.title} RSS 地址`}
                        onClick={() => {
                          void navigator.clipboard?.writeText(sub.feed_url);
                          showToast('已复制 RSS 订阅地址');
                        }}
                      >
                        <Copy style={{ width: 12, height: 12 }} />
                      </button>
                      <button
                        type="button"
                        className="icon-btn-30"
                        style={{ width: 24, height: 24, color: 'var(--ed-status-danger)' }}
                        title="删除此追番订阅"
                        aria-label={`删除 ${sub.title}`}
                        onClick={() => void deleteRss(sub.id)}
                      >
                        <Trash2 style={{ width: 12, height: 12 }} />
                      </button>
                      <input
                        type="checkbox"
                        checked={sub.enabled}
                        aria-label={`启用 ${sub.title}`}
                        onChange={(e) => void toggleRssEnabled(sub.id, e.target.checked)}
                      />
                    </div>
                  </div>
                ))
              )}
            </div>

            <button
              type="button"
              className="ml-button sm"
              style={{ width: '100%' }}
              disabled={syncingRss}
              onClick={() => void handleSyncRss()}
            >
              {syncingRss ? '正在同步 RSS…' : '立即同步 RSS'}
            </button>
          </div>
        </aside>
      </div>
    </section>
  </>);
}
