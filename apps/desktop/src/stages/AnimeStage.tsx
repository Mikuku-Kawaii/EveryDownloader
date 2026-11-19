import { useEffect, useState } from 'react';
import { ChevronRight, PanelRight, Plus } from 'lucide-react';
import { api } from '@/api/client';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { useAppStore } from '@/store/useAppStore';
import type { MediaItem } from '@/types/api';

const DAY_PILLS = [
  { key: 'all', label: '全部' },
  { key: 'mon', label: '周一' },
  { key: 'tue', label: '周二' },
  { key: 'wed', label: '周三' },
  { key: 'thu', label: '周四' },
  { key: 'fri', label: '周五' },
  { key: 'weekend', label: '周末' },
  { key: 'completed', label: '完结合集' },
];

const SOURCE_PILLS = [
  { key: 'all', label: '全部源' },
  { key: 'nyaa', label: 'Nyaa' },
  { key: 'mikan', label: 'Mikan' },
];

export function AnimeStage() {
  const submittedQuery = useAppStore((s) => s.submittedSearchQuery);
  const searchNonce = useAppStore((s) => s.searchNonce);
  const filters = useAppStore((s) => s.stageFilters.anime);
  const rssList = useAppStore((s) => s.rssList);
  const rssInterval = useAppStore((s) => s.rssIntervalMinutes);
  const rssCollapsed = useAppStore((s) => s.rssCollapsed);
  const toggleRssCollapsed = useAppStore((s) => s.toggleRssCollapsed);
  const toggleRssEnabled = useAppStore((s) => s.toggleRssEnabled);
  const syncRssNow = useAppStore((s) => s.syncRssNow);
  const setRssAddDialogOpen = useAppStore((s) => s.setRssAddDialogOpen);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const settings = useAppStore((s) => s.settings);

  const [day, setDay] = useState('all');
  const [provider, setProvider] = useState('all');
  const [items, setItems] = useState<MediaItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [isFallback, setIsFallback] = useState(false);
  const [syncingRss, setSyncingRss] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .search({
        category: 'anime',
        provider,
        day,
        q: submittedQuery,
        quality: filters.resolution !== '全部规格' ? filters.resolution : undefined,
        subtitle_lang: filters.subtitle !== '全部字幕' ? filters.subtitle : undefined,
        sort: filters.sort,
      })
      .then((res) => {
        if (!active) return;
        setItems(res.items);
        setIsFallback(res.is_fallback);
        setSelectedId((prev) =>
          prev && res.items.some((i) => i.id === prev) ? prev : res.items[0]?.id ?? null,
        );
      })
      .catch(() => {
        if (!active) return;
        setItems([]);
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [provider, day, submittedQuery, searchNonce, filters]);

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

  const handleSyncRss = async () => {
    setSyncingRss(true);
    try {
      await syncRssNow();
    } finally {
      setSyncingRss(false);
    }
  };

  return (
    <section className="stage-view" aria-label="动画探索与 RSS 追番">
      <div className="section-bar">
        <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }} role="group" aria-label="星期筛选">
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

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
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

      {isFallback && (
        <div style={{ fontSize: 12, color: 'var(--ed-text-muted)', padding: '0 2px' }}>
          当前网络直连 Nyaa / Mikan 超时，已展示内置索引快照；在右上角开启代理或修改代理端口后可拉取实时线上新番。
        </div>
      )}

      <div className="anime-layout">
        <div className="anime-table-col">
          <div className="ed-card" style={{ overflow: 'hidden' }}>
            <table className="compact-table">
              <thead>
                <tr>
                  <th>动画发行标题（自动提取字幕组 / 清晰度）</th>
                  <th style={{ width: 82 }}>源站</th>
                  <th style={{ width: 90 }}>体积</th>
                  <th style={{ width: 78 }}>做种</th>
                  <th style={{ width: 100, textAlign: 'right' }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {loading ? (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                      正在聚合查询 Nyaa 与 Mikan 种子源…
                    </td>
                  </tr>
                ) : items.length === 0 ? (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'center', padding: 28, color: 'var(--ed-text-muted)' }}>
                      未找到匹配的动画资源，请尝试更换关键词或放宽筛选条件
                    </td>
                  </tr>
                ) : (
                  items.map((item) => {
                    const isSelected = selectedId === item.id;
                    return (
                      <tr
                        key={item.id}
                        className={isSelected ? 'selected' : ''}
                        onClick={() => setSelectedId(item.id)}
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
                        <td className="mono">{item.size_text}</td>
                        <td>
                          <span className="badge dot success">{item.seeders ?? 0}</span>
                        </td>
                        <td style={{ textAlign: 'right' }}>
                          <button
                            type="button"
                            className="ml-button primary sm calm-actions"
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
                  暂无追番规则，点击右上角「+」添加 Mikan RSS 链接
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
