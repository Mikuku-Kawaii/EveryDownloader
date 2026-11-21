import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ChevronRight, Grid2x2, List, PanelRight, Plus, RefreshCw, Rss } from 'lucide-react';
import { api } from '@/api/client';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { BangumiGridSkeleton, CompactTableRowsSkeleton } from '@/components/Skeleton';
import { useAppStore } from '@/store/useAppStore';
import type { BangumiCard, BangumiDetailResponse, BangumiListResponse, MediaItem } from '@/types/api';
import { getViewCache, setViewCache } from '@/utils/viewCache';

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
];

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

const SOURCE_PILLS = [
  { key: 'all', label: '全部源' },
  { key: 'nyaa', label: 'Nyaa' },
  { key: 'mikan', label: 'Mikan' },
];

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

export function AnimeStage() {
  const submittedQuery = useAppStore((s) => s.stageSubmittedQueries.anime);
  const searchNonce = useAppStore((s) => s.stageSearchNonces.anime);
  const filters = useAppStore((s) => s.stageFilters.anime);
  const rssList = useAppStore((s) => s.rssList);
  const rssInterval = useAppStore((s) => s.rssIntervalMinutes);
  const rssCollapsed = useAppStore((s) => s.rssCollapsed);
  const toggleRssCollapsed = useAppStore((s) => s.toggleRssCollapsed);
  const toggleRssEnabled = useAppStore((s) => s.toggleRssEnabled);
  const syncRssNow = useAppStore((s) => s.syncRssNow);
  const refreshRss = useAppStore((s) => s.refreshRss);
  const setRssAddDialogOpen = useAppStore((s) => s.setRssAddDialogOpen);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const settings = useAppStore((s) => s.settings);
  const showToast = useAppStore((s) => s.showToast);

  /** 默认 Mikan 风格「番剧封面墙」视图，支持一键切「种子列表」 */
  const [viewMode, setViewMode] = useState<'wall' | 'torrents'>('wall');
  const [day, setDay] = useState('all');
  const [provider, setProvider] = useState('all');

  // 封面墙数据
  const [bangumiItems, setBangumiItems] = useState<BangumiCard[]>([]);
  const [wallLoading, setWallLoading] = useState(true);
  const [wallFallback, setWallFallback] = useState(false);

  // 点击番剧进入的详情子视图
  const [selectedBangumi, setSelectedBangumi] = useState<BangumiCard | null>(null);
  const [detail, setDetail] = useState<BangumiDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [activeSubgroupId, setActiveSubgroupId] = useState<string>('all');
  const [subscribing, setSubscribing] = useState(false);

  // 种子直搜列表数据
  const [torrentItems, setTorrentItems] = useState<MediaItem[]>([]);
  const [torrentsLoading, setTorrentsLoading] = useState(false);
  const [selectedRowId, setSelectedRowId] = useState<string | null>(null);
  const [syncingRss, setSyncingRss] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const lastWallRefresh = useRef(0);
  const lastTorrentRefresh = useRef(0);

  // 1. 拉取 Mikan 番剧封面墙（接入 SWR 会话缓存，切换视图 0 白屏闪烁）
  useEffect(() => {
    if (viewMode !== 'wall') return;
    let active = true;
    setSelectedBangumi(null);
    setDetail(null);

    const cacheKey = `anime:wall:${day}:${submittedQuery}`;
    const forceRefresh = refreshTick !== lastWallRefresh.current;
    lastWallRefresh.current = refreshTick;
    const cached = forceRefresh ? null : getViewCache<BangumiListResponse>(cacheKey, 10 * 60_000);
    if (cached && !cached.stale) {
      setBangumiItems(cached.data.items);
      setWallFallback(cached.data.is_fallback);
      setWallLoading(false);
      return;
    }
    if (cached) {
      setBangumiItems(cached.data.items);
      setWallFallback(cached.data.is_fallback);
    }
    setWallLoading(true);

    api
      .listBangumi({ day, q: submittedQuery, refresh: forceRefresh || undefined })
      .then((res) => {
        if (!active) return;
        setBangumiItems(res.items);
        setWallFallback(res.is_fallback);
        setViewCache(cacheKey, res);
      })
      .catch(() => {
        if (!active) return;
        if (!cached) setBangumiItems([]);
      })
      .finally(() => {
        if (active) setWallLoading(false);
      });

    return () => {
      active = false;
    };
  }, [viewMode, day, submittedQuery, searchNonce, refreshTick]);

  // 2. 点击番剧封面后加载该番剧的字幕组与种子详情（带 SWR 缓存）
  useEffect(() => {
    if (!selectedBangumi) return;
    let active = true;
    setActiveSubgroupId('all');

    const cacheKey = `anime:detail:${selectedBangumi.bangumi_id}`;
    const cached = getViewCache<BangumiDetailResponse>(cacheKey, 5 * 60_000);
    if (cached && !cached.stale) {
      setDetail(cached.data);
      setDetailLoading(false);
      return;
    }
    if (cached) {
      setDetail(cached.data);
    }
    setDetailLoading(true);

    api
      .bangumiDetail(selectedBangumi.bangumi_id)
      .then((res) => {
        if (!active) return;
        setDetail(res);
        setViewCache(cacheKey, res);
      })
      .catch(() => {
        if (!active) return;
        if (!cached) setDetail(null);
        showToast('加载番剧详情失败，请检查网络或代理设置', 'error');
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });

    return () => {
      active = false;
    };
  }, [selectedBangumi, showToast]);

  // 3. 种子列表视图数据（带 SWR 缓存）
  useEffect(() => {
    if (viewMode !== 'torrents') return;
    let active = true;
    const searchDay = day === 'sat' || day === 'sun' ? 'weekend' : day === 'movie' ? 'all' : day;
    const qualityParam = filters.resolution !== '全部规格' ? filters.resolution : undefined;
    const subParam = filters.subtitle !== '全部字幕' ? filters.subtitle : undefined;

    const cacheKey = `anime:torrents:${provider}:${searchDay}:${submittedQuery}:${qualityParam ?? ''}:${subParam ?? ''}:${filters.sort}`;
    const forceRefresh = refreshTick !== lastTorrentRefresh.current;
    lastTorrentRefresh.current = refreshTick;
    const cached = forceRefresh ? null : getViewCache<MediaItem[]>(cacheKey, 5 * 60_000);
    if (cached && !cached.stale) {
      setTorrentItems(cached.data);
      setTorrentsLoading(false);
      return;
    }
    if (cached) {
      setTorrentItems(cached.data);
    }
    setTorrentsLoading(true);

    api
      .search({
        category: 'anime',
        provider,
        day: searchDay,
        q: submittedQuery,
        quality: qualityParam,
        subtitle_lang: subParam,
        sort: filters.sort,
        refresh: forceRefresh || undefined,
      })
      .then((res) => {
        if (!active) return;
        setTorrentItems(res.items);
        setViewCache(cacheKey, res.items);
        setSelectedRowId((prev) => (prev && res.items.some((i) => i.id === prev) ? prev : null));
      })
      .catch(() => {
        if (!active) return;
        if (!cached) setTorrentItems([]);
      })
      .finally(() => {
        if (active) setTorrentsLoading(false);
      });

    return () => {
      active = false;
    };
  }, [viewMode, provider, day, submittedQuery, searchNonce, filters, refreshTick]);

  /** 全部且无搜索词时，像 mikanani.me 首页一样按星期分组展示 */
  const groupedBangumi = useMemo(() => {
    if (day !== 'all' || submittedQuery.trim()) {
      return null;
    }
    const buckets = new Map<string, BangumiCard[]>();
    for (const item of bangumiItems) {
      const k = item.day_of_week || 'mon';
      const arr = buckets.get(k);
      if (arr) arr.push(item);
      else buckets.set(k, [item]);
    }
    const orderedKeys = [
      ...DAY_ORDER.filter((k) => buckets.has(k)),
      ...[...buckets.keys()].filter((k) => !DAY_ORDER.includes(k)),
    ];
    return orderedKeys.map((k) => ({
      key: k,
      label: DAY_TITLES[k] || buckets.get(k)?.[0]?.day_label || k,
      items: buckets.get(k) || [],
    }));
  }, [bangumiItems, day, submittedQuery]);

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

  const renderBangumiGrid = (cards: BangumiCard[]) => (
    <div className="bangumi-grid">
      {cards.map((card) => (
        <button
          key={card.bangumi_id}
          type="button"
          className="bangumi-card"
          onClick={() => setSelectedBangumi(card)}
        >
          <div className={`bangumi-poster art-${card.cover_theme || 'slate'}`}>
            <CoverImage src={card.cover_url} alt={card.title} />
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

  // 独立全宽番剧详情界面（不显示视图切换栏与右侧 Mikan RSS 追番面板）
  if (viewMode === 'wall' && selectedBangumi) {
    return (
      <section className="stage-view" aria-label="番剧详情">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <button
            type="button"
            className="ml-button sm"
            onClick={() => {
              setSelectedBangumi(null);
              setDetail(null);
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
            <span style={{ fontSize: 20, fontWeight: 700, opacity: 0.25 }}>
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
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="ml-button primary sm"
                disabled={detailLoading || !detail || subscribing}
                onClick={() => void handleSubscribeBangumiRss()}
              >
                <Rss />
                <span>
                  {subscribing
                    ? '正在订阅…'
                    : activeSubgroupId === 'all'
                      ? '订阅该番剧 Mikan RSS'
                      : '订阅所选字幕组 RSS'}
                </span>
              </button>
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
                    该字幕组暂无可用种子，可切换「全部字幕组」或返回后切至「种子列表」直搜 Nyaa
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
  }

  return (
    <section className="stage-view" aria-label="动画番剧封面墙与 RSS 追番">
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
            {DAY_PILLS.map((p) => (
              <button
                key={p.key}
                type="button"
                className="pill-btn"
                aria-pressed={day === p.key}
                onClick={() => setDay(p.key)}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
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
            title="穿透缓存重新拉取最新数据"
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

      {wallFallback && viewMode === 'wall' && (
        <div style={{ fontSize: 12, color: 'var(--ed-text-muted)', padding: '0 2px' }}>
          直连 mikanani.me 超时，当前展示内置番剧目录；在右上角开启代理可获取实时本季放送封面墙。
        </div>
      )}

      <div className="anime-layout">
        <div className="anime-table-col" style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
          {viewMode === 'wall' ? (
            /* 视图 A：Mikan 风格按星期番剧封面墙 */
            wallLoading && bangumiItems.length === 0 ? (
              <BangumiGridSkeleton count={12} />
            ) : bangumiItems.length === 0 ? (
              <div className="ed-card empty-state">
                <span style={{ fontSize: 13 }}>未找到匹配的番剧，请更换搜索词或切换至「种子列表」直搜 Nyaa</span>
              </div>
            ) : groupedBangumi ? (
              groupedBangumi.map((group) => (
                <div key={group.key} className="bangumi-day-section">
                  <div className="bangumi-day-header">
                    <h3>{group.label}</h3>
                    <span className="badge mono">{group.items.length} 部</span>
                    <div className="bangumi-day-line" />
                  </div>
                  {renderBangumiGrid(group.items)}
                </div>
              ))
            ) : (
              renderBangumiGrid(bangumiItems)
            )
          ) : (
            /* 视图 B：全量 Nyaa / Mikan 种子直搜列表 */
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
                  {torrentsLoading && torrentItems.length === 0 ? (
                    <CompactTableRowsSkeleton cols={6} rows={6} />
                  ) : torrentItems.length === 0 ? (
                    <tr>
                      <td colSpan={6} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                        未找到匹配的动画资源，请尝试更换关键词或放宽筛选条件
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
                            <span className="badge">{item.provider === 'mikan' ? 'Mikan' : 'Nyaa'}</span>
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
                            <span className="badge dot success">{item.seeders ?? 0}</span>
                          </td>
                          <td style={{ textAlign: 'right' }}>
                            <button
                              type="button"
                              className="ml-button soft sm"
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
                  <div key={sub.id} className="flat-row">
                    <div className="flat-row-info">
                      <strong>{sub.title}</strong>
                      <small className="mono">{sub.status_text}</small>
                    </div>
                    <input
                      type="checkbox"
                      checked={sub.enabled}
                      aria-label={`启用 ${sub.title}`}
                      onChange={(e) => void toggleRssEnabled(sub.id, e.target.checked)}
                    />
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
  );
}
