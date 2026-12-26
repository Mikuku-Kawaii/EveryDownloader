import { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, Copy, Plus, Rss, Search, Trash2 } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { BangumiCard, MediaItem } from '@/types/api';
import { episodeOf } from '@/utils/resourceOrder';
import { useListOrder } from './ListOrder';
import { useViewQuery } from '@/utils/useViewQuery';
import { loadView } from '@/utils/viewCache';
import { copyText } from '@/utils/media';
import { formatDateTime } from '@/utils/format';
import { filterText } from '@/utils/filterText';
import { ListFilters } from './FilterSummary';
import { CoverImage } from './CoverImage';
import { Refresh } from './MediaTools';
import { EpisodeResults } from './MediaResults';
import { ResultField, ResultTable } from './ResultTable';
import { BangumiDetailSkeleton } from './Skeleton';
import { FilterSelect, ListSearch, ResultToolbar } from './ResultToolbar';
import { InlineAlert } from './ui/InlineAlert';
import { ConfirmDialog } from './ui/ConfirmDialog';
import { EmptyState } from './ui/EmptyState';

const qualityOptions = [
  { value: '', label: '全部画质' },
  { value: '(2160[Pp]|4[Kk])', label: '4K' },
  { value: '1080[Pp]', label: '1080P' },
  { value: '720[Pp]', label: '720P' },
];
const languageOptions = [
  { value: '', label: '全部语言' },
  { value: '(简|CHS|GB)', label: '简体中文' },
  { value: '(繁|CHT|BIG5)', label: '繁体中文' },
  { value: '(双语|雙語|简日|繁日)', label: '双语' },
  { value: '(英|ENG)', label: '英文' },
];

/** 悬停或按下番剧卡片时预取详情数据，命中统一缓存以缩短二级界面开启延迟。 */
export function prefetchBangumiDetail(id: string, source?: string): void {
  if (!id || !useAppStore.getState().backendOnline) return;
  const key = 'anime:detail:' + (source || 'auto') + ':' + id;
  void loadView(key, (refresh) => api.bangumiDetail(id, refresh, source)).catch(() => {});
}

export function AnimeDetails({
  id,
  card,
  source,
  active,
  close,
  onSearchSeeds,
}: {
  id: string;
  card?: BangumiCard;
  source?: string;
  active: boolean;
  close: () => void;
  onSearchSeeds?: (title: string) => void;
}) {
  const query = useViewQuery(
    'anime:detail:' + (source || 'auto') + ':' + id,
    useCallback((refresh) => api.bangumiDetail(id, refresh, source), [id, source]),
    { enabled: active },
  );
  const detail = query.data;
  const interval = useAppStore((s) => s.settings.rss_interval_minutes);
  const rss = useAppStore((s) => s.rssList);
  const [group, setGroup] = useState('');
  const [term, setTerm] = useState('');
  const [quality, setQuality] = useState('');
  const [lang, setLang] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!active) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (document.querySelector('dialog[open], [role="menu"]:not([hidden]), [role="listbox"]:not([hidden])')) return;
      const target = document.activeElement;
      if (target && ['INPUT', 'TEXTAREA'].includes(target.tagName)) return;
      event.preventDefault();
      close();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active, close]);

  const chosen = detail?.subgroups.find((g) => g.id === group);
  const feed = chosen?.rss_url || (!chosen && (detail?.rss_url || card?.rss_url)) || '';
  const subscribed = Boolean(feed && rss.some((s) => s.feed_url === feed));
  const include = [quality, lang]
    .filter(Boolean)
    .map((v) => '(?=.*' + v + ')')
    .join('');
  const hasFilters = Boolean(group || term.trim() || quality || lang);
  const matches = filterText(term);
  const pattern = new RegExp(include, 'i');
  const index = new Map(detail?.torrents.map((row, i) => [row, i]));
  const order = useListOrder<MediaItem>('分集', {
    原始顺序: (row) => index.get(row), 集数: episodeOf, 发布时间: (row) => Date.parse(row.published_at || ''),
    做种数: (row) => row.seeders, 大小: (row) => row.size_bytes, 字幕组: (row) => row.metadata.subgroup,
  }, '原始顺序', ['原始顺序', '集数', '字幕组']);
  const rows =
    detail?.torrents.filter((item) => {
      const text = [item.title, ...item.quality_tags, item.metadata.subgroup].join(' ');
      return (
        (!chosen || chosen.name === item.metadata.subgroup || String(item.metadata.subgroup_id) === group) &&
        matches(text) && pattern.test(text)
      );
    }).sort(order.compare) || [];

  const displayTitle = detail?.title || card?.title || '番剧详情';
  const displayCover = card?.cover_url || detail?.cover_url || null;
  const displayDay = detail?.day_label || card?.day_label || '';
  const displaySource = (detail?.source || source) === 'bangumi' ? 'Bangumi' : 'Mikan';

  const resetFilters = () => {
    setLang('');
    setQuality('');
    setTerm('');
    setGroup('');
  };

  async function subscribe() {
    if (!detail || !feed) return;
    const { refreshRss, showToast } = useAppStore.getState();
    setBusy(true);
    try {
      await api.createRss({
        title: detail.title,
        subgroup: chosen?.name || '全部字幕组',
        feed_url: feed,
        include_regex: include,
        exclude_regex: '',
        schedule_hint: detail.day_label,
      });
      await refreshRss();
      showToast('已订阅 ' + detail.title, 'success');
    } catch (error) {
      showToast(error instanceof Error ? error.message : '订阅失败', 'error');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="anime-detail-view view-detail-enter">
      <div className="stage-toolbar anime-detail-bar">
        <button className="ml-button sm ghost anime-back-btn" onClick={close}>
          <ArrowLeft size={15} />
          返回番剧放送墙
        </button>
        <span className="anime-crumb-sep" aria-hidden="true">/</span>
        <span className="anime-crumb ellipsis" title={displayTitle}>
          {displayTitle}
        </span>
        {onSearchSeeds && (detail?.title || card?.title) && (
          <button
            className="ml-button sm"
            onClick={() => onSearchSeeds(displayTitle)}
          >
            <Search size={14} />
            聚合种子搜索
          </button>
        )}
        <Refresh busy={query.loading} onClick={query.refresh} />
      </div>

      <div className="work-body anime-detail-body">
        <div className="anime-detail-shell stack">
          {(query.error || detail?.is_fallback) && (
            <InlineAlert level="warn" actions={[{ label: '重试', onClick: query.refresh }]}>
              {query.error?.message || detail?.message || '当前为离线快照'}
            </InlineAlert>
          )}

          <section className="ed-card anime-hero">
            <span className="anime-hero-poster">
              <CoverImage alt={displayTitle} src={displayCover} kind="anime" withScrim={false} priority="high" />
            </span>
            <div className="anime-hero-info">
              <div className="chips anime-hero-badges">
                <span className="badge">{displaySource}</span>
                {displayDay && <span className="mini-tag">{displayDay}</span>}
                {card?.updated_today && <span className="mini-tag success-text">今日更新</span>}
                {detail && (
                  <small className="muted">
                    {detail.subgroups.length} 个字幕组 · {detail.torrents.length} 条资源
                  </small>
                )}
                {card?.update_text && <small className="muted selectable">· {card.update_text}</small>}
              </div>
              <h2 className="anime-hero-title selectable">{displayTitle}</h2>

              <div className="anime-rss-strip">
                <div className="line wrap anime-rss-meta">
                  <Rss size={14} className="warning-text" />
                  <strong>RSS 追番</strong>
                  <span className="mini-tag">{chosen ? chosen.name : '全部字幕组'}</span>
                  <small className="muted">每 {interval} 分钟同步</small>
                  <small className="muted">
                    规则 <code>{include || '不限'}</code>
                  </small>
                </div>
                <div className="actions anime-rss-actions">
                  {feed && (
                    <button className="ml-button sm" onClick={() => void copyText(feed)}>
                      <Copy size={13} />
                      复制 RSS
                    </button>
                  )}
                  <button disabled={!detail || !feed || subscribed || busy} className="ml-button primary sm" onClick={subscribe}>
                    <Rss size={13} />
                    {subscribed ? '已订阅' : chosen ? '一键订阅该字幕组 RSS' : '订阅全部字幕组 RSS'}
                  </button>
                </div>
              </div>
            </div>
          </section>

          {query.loading && !detail && <BangumiDetailSkeleton />}

          {detail && (
            <>
              <section className="ed-card anime-subgroups-card">
                <div className="browse-title">
                  <strong>字幕组筛选</strong>
                  <small className="browse-count">{detail.subgroups.length} 组</small>
                </div>
                <div className="browse-quick" role="group" aria-label="字幕组筛选">
                  <button className="ml-button sm ghost" aria-pressed={!chosen} onClick={() => setGroup('')}>
                    全部 ({detail.torrents.length})
                  </button>
                  {detail.subgroups.map((g) => (
                    <button className="ml-button sm ghost" key={g.id} aria-pressed={g.id === group} onClick={() => setGroup(g.id === group ? '' : g.id)}>
                      {g.name} ({g.count})
                    </button>
                  ))}
                </div>
              </section>

              <section className="stack-sm anime-releases-section">
                <ResultToolbar
                  heading={<>
                    <h3>分集与发布列表</h3>
                    <small className="browse-count">{detail.torrents.length} 条</small>
                  </>}
                  actions={order.controls}
                >
                  <div className="browse-quick">
                    <FilterSelect ariaLabel="分集画质" value={quality} onChange={setQuality} options={qualityOptions} />
                    <FilterSelect ariaLabel="分集语言" value={lang} onChange={setLang} options={languageOptions} />
                  </div>
                  <ListSearch label="搜索分集" placeholder="搜索分集、字幕组或标题" value={term} onChange={setTerm} />
                </ResultToolbar>
                <ListFilters matched={rows.length} fields={[
                  ['字幕组', chosen?.name || '', () => setGroup('')],
                  ['画质', quality && qualityOptions.find((opt) => opt.value === quality)!.label, () => setQuality('')],
                  ['语言', lang && languageOptions.find((opt) => opt.value === lang)!.label, () => setLang('')],
                  ['关键词', term, () => setTerm('')],
                ]} />

                {rows.length > 0 ? (
                  <EpisodeResults items={rows} />
                ) : (
                  <div className="ed-card">
                    <EmptyState
                      title="暂无匹配的分集资源"
                      description={hasFilters ? '当前字幕组或画质/语言过滤条件过窄，可重置后查看全部发布。' : '当前站点暂未索引到该番剧的分集种子，可前往聚合种子表跨站检索。'}
                      action={
                        hasFilters
                          ? { label: '查看全部发布', onClick: resetFilters }
                          : onSearchSeeds
                            ? { label: '聚合种子搜索', onClick: () => onSearchSeeds(displayTitle) }
                            : undefined
                      }
                    />
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export function RssList() {
  const items = useAppStore((s) => s.rssList);
  const interval = useAppStore((s) => s.settings.rss_interval_minutes);
  const { toggleRssEnabled, deleteRss, syncRssNow, setRssAddDialogOpen } = useAppStore.getState();
  const [confirm, setConfirm] = useState('');
  const [syncing, setSyncing] = useState(false);
  const confirmTarget = items.find((s) => s.id === confirm) ?? null;
  return (
    <div className="work-body stack">
      <div className="line">
        <h2>自动追番</h2>
        <small className="grow">每 {interval} 分钟检查一次</small>
        <button
          className="ml-button sm"
          disabled={syncing}
          onClick={async () => {
            setSyncing(true);
            await syncRssNow();
            setSyncing(false);
          }}
        >
          {syncing ? '正在同步' : '立即同步'}
        </button>
        <button className="ml-button primary sm" onClick={() => setRssAddDialogOpen(true)}>
          <Plus />
          新增订阅
        </button>
      </div>
      {!items.length ? (
        <div className="ed-card">
          <EmptyState title="还没有追番订阅" icon={Rss} description="从番剧详情订阅字幕组，或直接添加 RSS 链接。" />
        </div>
      ) : (
        <ResultTable name="追番订阅" title="番剧与规则" fields={[['最新集', 72], ['状态', 100], ['上次同步', 140]]} actions={166}>
          {items.map((s) => {
            const rules = '包含 ' + (s.include_regex || '不限') + ' · 排除 ' + (s.exclude_regex || '无');
            return (
              <article className="media-row" role="row" key={s.id}>
                <div className="result-summary" role="cell">
                  <div className="result-caption">
                    <strong className="ellipsis" title={s.title}>{s.title}</strong>
                    <small className="ellipsis" title={s.subgroup}>{s.subgroup}</small>
                    <small className="ellipsis" title={rules}>{rules}</small>
                  </div>
                </div>
                <ResultField>{s.latest_episode}</ResultField>
                <ResultField>{s.status_text}</ResultField>
                <ResultField>{formatDateTime(s.last_synced_at)}</ResultField>
                <div className="actions" role="cell">
                  <label className="line">
                    <input type="checkbox" role="switch" checked={s.enabled}
                      onChange={() => void toggleRssEnabled(s.id, !s.enabled)} />
                    启用
                  </label>
                  <button className="icon-btn-30" title="复制 RSS" aria-label="复制 RSS" onClick={() => void copyText(s.feed_url)}>
                    <Copy />
                  </button>
                  <button className="icon-btn-30" title="删除订阅" aria-label={'删除订阅 ' + s.title} onClick={() => setConfirm(s.id)}>
                    <Trash2 />
                  </button>
                </div>
              </article>
            );
          })}
        </ResultTable>
      )}
      <ConfirmDialog
        open={Boolean(confirmTarget)}
        title="删除追番订阅"
        description={confirmTarget ? `删除「${confirmTarget.title}」的订阅？已下载文件会保留。` : ''}
        confirmLabel="确认删除"
        tone="danger"
        onCancel={() => setConfirm('')}
        onConfirm={() => {
          const targetId = confirmTarget?.id;
          setConfirm('');
          if (targetId) void deleteRss(targetId);
        }}
      />
    </div>
  );
}
