import '@/styles/home.css';
import { useCallback, useEffect, useRef } from 'react';
import {
  ArrowRight,
  ChevronRight,
  FileInput,
  FolderOpen,
  Clock3,
  Download,
  Film,
  Library,
  Magnet,
  Music,
  Rss,
  Search,
  Tv,
} from 'lucide-react';
import { openContextMenu } from '@/components/ui/ContextMenu';
import { accessLabel, copyText, downloadMedia, findDownloadableAudio, isDownloadableMedia, mediaLink, openShare } from '@/utils/media';
import { api, ApiError, loadBangumiWeek } from '@/api/client';
import { CoverImage, type CoverKind } from '@/components/CoverImage';
import { prefetchBangumiDetail } from '@/components/AnimeDetails';
import { ProviderList } from '@/components/ProviderList';
import { ResultField, ResultTable } from '@/components/ResultTable';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { EmptyState } from '@/components/ui/EmptyState';
import { useAppStore } from '@/store/useAppStore';
import { formatDateTime, formatLatency } from '@/utils/format';
import { SOURCE_NAMES } from '@/utils/useMediaSearch';
import { useViewQuery } from '@/utils/useViewQuery';
import { viewKey } from '@/utils/viewCache';
import type { BangumiListResponse, CloudResourceHit, MediaItem, UnifiedSearchResponse } from '@/types/api';

const categories = [
  ['anime', '动画与番剧', Tv],
  ['movie', '影视与字幕', Film],
  ['audio', '音乐与 OST', Music],
  ['public_library', '公开资源库', Library],
] as const;

function openCategory(category: keyof UnifiedSearchResponse['groups'], query: string) {
  const stage = category === 'public_library' ? 'archives' : category;
  const state = useAppStore.getState();
  if (stage === 'anime') useAppStore.setState({ animeMode: 'wall' });
  if (stage === 'audio') state.setAudioBranch('albums');
  state.submitStageSearch(stage, query);
  state.setActiveStage(stage);
}

async function unified(q: string, refresh: boolean): Promise<UnifiedSearchResponse> {
  const start = performance.now();
  try {
    return await api.unifiedSearch({ q, limit_per_category: 4, ...(refresh && { refresh: true }) });
  } catch (e) {
    if (e instanceof ApiError && ![404, 405, 501].includes(e.status)) throw e;
    const groups: UnifiedSearchResponse['groups'] = { anime: [], movie: [], audio: [], public_library: [] };
    const provider_status: UnifiedSearchResponse['provider_status'] = {};
    const requests = await Promise.allSettled(
      categories.map(async ([category]) => {
        if (category === 'public_library') {
          groups.public_library = (await api.searchCloudResources({ q, refresh })).items.slice(0, 4);
        } else {
          const result = await api.search({ q, category, refresh });
          Object.assign(provider_status, result.provider_status);
          groups[category] = result.items.slice(0, 4);
        }
      }),
    );
    if (requests.every((r) => r.status === 'rejected')) throw e;
    return {
      groups,
      provider_status,
      query: q,
      total_count: Object.values(groups).reduce((n, items) => n + items.length, 0),
      elapsed_ms: performance.now() - start,
    };
  }
}

function extractCloudTarget(item: MediaItem | CloudResourceHit) {
  if ('platform' in item) {
    return {
      url: item.url,
      passcode: item.passcode,
      platformLabel: item.platform_label,
      tag: item.category,
    };
  }
  if (item.category === 'cloud') {
    const meta = (item.metadata || {}) as Record<string, unknown>;
    const payload = (item.download_payload || {}) as Record<string, unknown>;
    return {
      url: typeof payload.url === 'string' ? payload.url : '',
      passcode: typeof payload.passcode === 'string' ? payload.passcode : '',
      platformLabel:
        (typeof meta.platform_label === 'string' && meta.platform_label) ||
        item.subtitle ||
        SOURCE_NAMES[item.provider] ||
        item.provider,
      tag: (typeof meta.validity === 'string' && meta.validity) || item.quality_tags[0] || '',
    };
  }
  return null;
}

function resolveCoverKind(cloud: ReturnType<typeof extractCloudTarget>, media: MediaItem | null): CoverKind {
  if (cloud) return 'cloud';
  if (!media) return 'default';
  if (media.subtype === 'asmr') return 'asmr';
  if (media.category === 'streaming' || media.category === 'convert') return 'stream';
  return media.category;
}

function ResultRow({ item }: { item: MediaItem | CloudResourceHit }) {
  const cloud = extractCloudTarget(item);
  const media = 'platform' in item ? null : item;
  const externalAudio = Boolean(media && media.category === 'audio' && !isDownloadableMedia(media));
  const open = () => {
    if (cloud && cloud.url) openShare(cloud.url, cloud.passcode);
    else if (media && media.provider === 'asmr_one') downloadMedia(media);
    else if (media && (media.category === 'movie' || media.category === 'anime' || media.category === 'audio'))
      openCategory(media.category, media.title);
  };
  const label =
    cloud || media?.provider === 'asmr_one'
      ? '查看详情'
      : externalAudio
        ? '搜可下载源'
        : media && accessLabel(media) === '可直下'
          ? '下载'
          : media
            ? accessLabel(media)
            : '查看详情';
  const act = () =>
    cloud ? open() : externalAudio && media ? findDownloadableAudio(media) : media ? downloadMedia(media) : undefined;
  const link = cloud ? cloud.url : media ? mediaLink(media) : '';
  const origin = cloud ? cloud.platformLabel : media && (SOURCE_NAMES[media.provider] || media.provider);
  const description = cloud ? '' : [media?.subtitle, media?.quality_tags[0] || media?.metadata.formats?.[0]].filter(Boolean).join(' · ');
  return (
    <article
      className="media-row"
      role="row"
      onContextMenu={(e) =>
        openContextMenu(e, [
          { label: '查看详情', onClick: open },
          ...(label !== '查看详情' ? [{ label, onClick: act }] : []),
          ...(externalAudio && media ? [{ label: accessLabel(media), onClick: () => downloadMedia(media) }] : []),
          { label: '复制链接', disabled: !link, onClick: () => void copyText(link) },
        ])
      }
    >
      <div role="cell" className="result-summary">
        <span className="row-cover">
          <CoverImage alt={item.title} src={item.cover_url} kind={resolveCoverKind(cloud, media)} withScrim={false} />
        </span>
        <button className="result-caption" onClick={open}>
          <strong className="ellipsis" title={item.title}>{item.title}</strong>
          <small className="ellipsis" title={description}>{description}</small>
        </button>
      </div>
      <ResultField>{origin}</ResultField>
      <ResultField>{cloud ? cloud.tag : media?.size_text}</ResultField>
      <div className="actions" role="cell">
        <button className="ml-button sm" onClick={act}>
          {label === '下载' && <Download />}
          {label}
        </button>
      </div>
    </article>
  );
}

function Results({ active, query }: { active: boolean; query: string }) {
  const nonce = useAppStore((s) => s.stageSearchNonces.home);
  const load = useCallback((refresh: boolean) => unified(query, refresh), [query]);
  const { data, loading, error, refresh } = useViewQuery(viewKey('unified', query), load, {
    enabled: active,
    retryKey: nonce,
  });
  useEffect(() => {
    if (data) useAppStore.getState().recordSources(data.provider_status);
  }, [data]);
  return (
    <div className="stage-view view-swap-enter">
      <header className="results-title">
        <h2>融合搜索</h2>
        {data && (
          <span className="stage-note">
            找到 {data.total_count} 条结果 · 耗时 {formatLatency(data.elapsed_ms)}
          </span>
        )}
      </header>
      {loading && <div className="sk-box result-skeleton" role="status" aria-label="正在搜索" />}
      {error && (
        <InlineAlert level="danger" actions={[{ label: '重试', onClick: refresh }]}>
          {error.message}
        </InlineAlert>
      )}
      {!data?.total_count && !loading && !error && (
        <EmptyState title="没有匹配的资源" description="试试更短的关键词或原文标题。" />
      )}
      {data &&
        categories.map(([key, title, Icon]) => {
          const items = data.groups[key];
          if (!items?.length) return null;
          return (
            <section key={key} className="results-group">
              <header>
                <h2>
                  <Icon size={16} />
                  {title}
                </h2>
                <button className="ml-button sm ghost" onClick={() => openCategory(key, query)}>
                  查看全部
                  <ChevronRight />
                </button>
              </header>
              <ResultTable name={title} title="标题" actions={116}
                fields={key === 'public_library' ? [['平台', 94], ['信息', 76]] : [['来源', 94], ['体积', 76]]}>
                {items.slice(0, 4).map((item) => (
                  <ResultRow key={item.id} item={item} />
                ))}
              </ResultTable>
            </section>
          );
        })}
    </div>
  );
}

function loadSchedule(refresh: boolean, snapshot: (value: BangumiListResponse) => void) {
  return loadBangumiWeek({}, refresh, snapshot);
}

function Overview({ active }: { active: boolean }) {
  const navigate = useAppStore((s) => s.setActiveStage);
  const { data, error, loading, refresh } = useViewQuery('anime:wall:all:', loadSchedule, { enabled: active });
  const hoverTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(hoverTimer.current), []);
  const today = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'][new Date().getDay()];
  const latest = data?.items.filter((item) => item.day_of_week === today || item.updated_today) ?? [];
  const cards = (latest.length ? latest : (data?.items ?? [])).slice(0, 5);
  return (
    <div className="stage-view view-swap-enter">
      <section className="start-panel ed-card">
        <div>
          <h2>查找资源或解析链接</h2>
          <p>输入关键词，或粘贴视频、网盘和磁力链接。</p>
          <div className="start-actions">
            <button type="button" className="ml-button primary" onClick={() => document.getElementById('omni-search')?.focus()}>
              <Search />
              融合搜索
            </button>
            <button type="button" className="ml-button" onClick={() => navigate('sniffer')}>
              链接解析台
              <ArrowRight />
            </button>
          </div>
        </div>
        <svg aria-hidden className="sakura-landscape" viewBox="0 0 360 176" preserveAspectRatio="xMaxYMax meet">
          <circle cx="241" cy="89" r="51" fill="currentColor" opacity=".72" />
          <path d="M0 157 85 119 111 126 189 75 216 97 231 92 270 112 336 65 360 74V176H0Z" fill="var(--active)" />
          <path d="m136 110 53-35 27 22-22-9 3 7-10-5-17 13 4-10Z" fill="currentColor" opacity=".5" />
          <path d="M0 176 92 136 136 150 198 120 250 132 360 85V176Z" fill="var(--l2)" opacity=".82" />
          <path d="M40 176Q140 137 260 154L360 118V176Z" fill="var(--l1)" opacity=".8" />
          <g fill="currentColor">
            <path d="M121 56q-12-3-12-13 13 0 12 13M153 40q-2-13 8-15 3 11-8 15M78 108q0-9 11-10-1 9-11 10M203 28q-9-2-8-9 7 0 8 9M313 53q3-13 15-13-2 12-15 13" />
          </g>
        </svg>
      </section>
      <div className="explore-links">
        {categories.map(([key, title, Icon]) => (
          <button key={key} className="ed-card line" onClick={() => openCategory(key, '')}>
            <Icon size={16} />
            {title}
          </button>
        ))}
      </div>
      <section className="results-group">
        <header>
          <h2>
            <Tv size={16} />
            {latest.length ? '今日放送' : '本周放送'}
          </h2>
          <button className="ml-button sm ghost" onClick={() => openCategory('anime', '')}>
            查看周表
            <ChevronRight />
          </button>
        </header>
        {error && (
          <InlineAlert level="warn" actions={[{ label: '重试', onClick: refresh }]}>
            暂时无法更新放送周表
          </InlineAlert>
        )}
        {data?.is_fallback && (
          <InlineAlert level="warn" actions={[{ label: '刷新', onClick: refresh }]}>
            正在显示上次保存的放送周表
          </InlineAlert>
        )}
        <div className="home-posters">
          {loading && !cards.length && Array.from({ length: 5 }, (_, i) => <div key={i} className="sk-box" />)}
          {cards.map((card) => (
            <button
              key={card.bangumi_id}
              title={card.title}
              onMouseEnter={() => {
                window.clearTimeout(hoverTimer.current);
                hoverTimer.current = window.setTimeout(
                  () => prefetchBangumiDetail(card.bangumi_id, data?.source),
                  120,
                );
              }}
              onMouseLeave={() => window.clearTimeout(hoverTimer.current)}
              onPointerDown={() => {
                window.clearTimeout(hoverTimer.current);
                prefetchBangumiDetail(card.bangumi_id, data?.source);
              }}
              onClick={() => useAppStore.getState().openBangumiDetail(card, data?.source)}
              onContextMenu={(e) =>
                openContextMenu(e, [
                  { label: '查看番剧', onClick: () => useAppStore.getState().openBangumiDetail(card, data?.source) },
                  { label: '复制番剧标题', onClick: () => void copyText(card.title) },
                ])
              }
            >
              <span>
                <CoverImage alt={card.title} src={card.cover_url} kind="anime" withScrim={false} />
              </span>
              <strong className="ellipsis">{card.title}</strong>
            </button>
          ))}
        </div>
        {!cards.length && !loading && !error && (
          <div className="ed-card">
            <EmptyState
              icon={Tv}
              title="暂无放送信息"
              action={{ label: '浏览动画与追番', onClick: () => navigate('anime') }}
            />
          </div>
        )}
      </section>
    </div>
  );
}

export function HomeStage({ active }: { active: boolean }) {
  const query = useAppStore((s) => s.stageSubmittedQueries.home);
  const online = useAppStore((s) => s.backendOnline);
  const tasks = useAppStore((s) => s.tasks)
    .filter((task) => task.status === 'completed')
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const rss = useAppStore((s) => s.rssList);
  const navigate = useAppStore((s) => s.setActiveStage);
  const torrent = useAppStore((s) => s.openTorrentDialog);
  const open = useAppStore((s) => s.systemOpen);
  return (
    <div className="home-layout">
      {query && online ? <Results active={active} query={query} /> : <Overview active={active && online} />}
      <div className="stage-view">
        <ProviderList compact />
        <section className="ed-card dashboard-panel">
          <header>
            <h2>
              <Clock3 size={16} />
              近期活动与追番
            </h2>
            <button className="ml-button sm ghost" onClick={() => navigate('transfers')}>
              查看记录
              <ChevronRight />
            </button>
          </header>
          {!tasks.length && !rss.length && <p className="stage-note">还没有传输或追番记录</p>}
          {[...rss]
            .sort((a, b) => (b.last_synced_at || '').localeCompare(a.last_synced_at || ''))
            .slice(0, 2)
            .map((sub) => (
              <button
                key={sub.id}
                className="activity-row"
                onClick={() => {
                  useAppStore.setState({ animeMode: 'rss' });
                  navigate('anime');
                }}
              >
                <Rss size={15} />
                <span>
                  <strong className="ellipsis" title={sub.title}>{sub.title}</strong>
                  <span className="ellipsis">
                    {sub.latest_episode} · {sub.status_text}
                  </span>
                </span>
              </button>
            ))}
          {tasks.slice(0, 2).map((task) => (
            <button
              key={task.id}
              className="activity-row"
              onClick={() => (task.save_path ? void open('path', task.save_path) : navigate('transfers'))}
            >
              <Download size={15} />
              <span>
                <strong className="ellipsis" title={task.title}>{task.title}</strong>
                <span className="ellipsis">
                  {task.engine_badge} · {formatDateTime(task.updated_at)}
                </span>
              </span>
              {task.save_path && (
                <span className="line">
                  <FolderOpen size={14} />
                  打开目录
                </span>
              )}
            </button>
          ))}
        </section>
        <section className="ed-card dashboard-panel">
          <h2>新建 BT 下载</h2>
          <div className="download-shortcuts">
            <button className="ml-button" onClick={() => torrent()}>
              <Magnet />
              添加磁力链接
            </button>
            <button className="ml-button" onClick={() => torrent('', true)}>
              <FileInput />
              打开 .torrent 种子
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
