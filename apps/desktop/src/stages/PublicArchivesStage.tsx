import { useCallback, useState } from 'react';
import { Download, FolderOpen, History, Star, Trash2 } from 'lucide-react';
import { api } from '@/api/client';
import { BrowseTools, gridStyle, useBrowse } from '@/components/BrowseTools';
import { compareValues, inPeriod } from '@/utils/resourceOrder';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { FilterSummary, ListFilters } from '@/components/FilterSummary';
import { useListOrder } from '@/components/ListOrder';
import { ListSearch } from '@/components/ResultToolbar';
import { ResultField, ResultTable } from '@/components/ResultTable';
import { filterText } from '@/utils/filterText';
import { Refresh, SourcePicker } from '@/components/MediaTools';
import { RowsSkeleton } from '@/components/Skeleton';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { EmptyState } from '@/components/ui/EmptyState';
import { InspectorPanel } from '@/components/ui/InspectorPanel';
import { openContextMenu } from '@/components/ui/ContextMenu';
import { Segments } from '@/components/ui/Segments';
import { useAppStore } from '@/store/useAppStore';
import type { CloudFavorite, CloudHistoryEntry, CloudResourceHit } from '@/types/api';
import { copyText, openShare } from '@/utils/media';
import { useViewQuery } from '@/utils/useViewQuery';
import { deleteViewCache, viewKey } from '@/utils/viewCache';
import { formatDateTime } from '@/utils/format';
import { downloadSniffResult } from '@/utils/sniff';

import { groups, groupFor, sources, platformNames } from '@/utils/archiveSources';

async function updateLibrary(action: () => Promise<unknown>, key: string) {
  try {
    await action();
    deleteViewCache('library:' + key);
    useAppStore.getState().showToast(key === 'history' ? '已清空解析历史' : '收藏已更新', 'success');
  } catch (e) {
    useAppStore.getState().showToast(e instanceof Error ? e.message : '操作失败', 'error');
  }
}

type LibraryEntry = CloudFavorite | CloudHistoryEntry;

const entryTime = (item: LibraryEntry) =>
  'parsed_at' in item ? item.parsed_at : 'created_at' in item ? item.created_at : undefined;
const entryPlatform = (item: LibraryEntry) => item.platform_label || platformNames[item.platform] || item.platform;

function Library({ active, close, drawer }: { active: boolean; close: () => void; drawer: boolean }) {
  const [history, setHistory] = useState(false);
  const [term, search] = useState('');
  const [confirm, setConfirm] = useState(false);
  const favorites = useViewQuery('library:favorites', api.listCloudFavorites, { enabled: active, maxAgeMs: 0 });
  const recent = useViewQuery('library:history', api.listCloudHistory, { enabled: active, maxAgeMs: 0 });
  const current = history ? recent : favorites;
  const matches = filterText(term);
  const order = useListOrder<LibraryEntry>('收藏与历史', {
    时间: (item) => Date.parse(entryTime(item) || ''),
    标题: (item) => item.title,
    平台: entryPlatform,
  }, '时间', ['标题', '平台']);
  const rows = current.data?.items.filter((item) => matches(item.title, entryPlatform(item))).sort(order.compare) || [];
  return (
    <>
      <InspectorPanel
        drawerOpen={drawer}
        width={340}
        title="收藏与历史"
        onClose={close}
        footer={
          <>
            <small>仅清除解析记录</small>
            <button
              className="ml-button sm danger-ghost"
              disabled={!recent.data?.items.length}
              onClick={() => setConfirm(true)}
            >
              <Trash2 />
              清空历史
            </button>
          </>
        }
      >
      <div className="stack">
        <Segments variant="tabs" ariaLabel="我的资料切换">
          <button aria-pressed={!history} onClick={() => setHistory(false)}>
            我的收藏 ({favorites.data?.items.length || 0})
          </button>
          <button aria-pressed={history} onClick={() => setHistory(true)}>
            解析历史 ({recent.data?.items.length || 0})
          </button>
        </Segments>
        <div className="line list-search-row">
          <ListSearch label="搜索收藏或历史" placeholder="搜索标题或平台" value={term} onChange={search} />
          {order.controls}
        </div>
        <ListFilters matched={rows.length} fields={[['关键词', term, () => search('')]]} />
        {current.error && (
          <InlineAlert level="warn" actions={[{ label: '重试', onClick: current.refresh }]}>
            {current.error.message}
          </InlineAlert>
        )}
        {current.loading && !rows.length ? (
          <RowsSkeleton count={3} />
        ) : (
          !rows.length && <EmptyState title={term ? '没有匹配记录' : history ? '暂无解析历史' : '还没有收藏'} />
        )}
        <div>
          {rows.map((item) => (
            <div className="library-item stack-xs" key={item.id}>
              <div className="line">
                {history ? <History size={15} /> : <Star size={15} className="warning-text" />}
                <strong className="ellipsis grow" title={item.title}>
                  {item.title}
                </strong>
                {!history && (
                  <button
                    aria-label={'取消收藏 ' + item.title}
                    className="icon-btn-30"
                    onClick={() => void updateLibrary(() => api.deleteCloudFavorite(item.id), 'favorites')}
                  >
                    <Trash2 />
                  </button>
                )}
              </div>
              <div className="line">
                <small className="grow ellipsis">
                  {entryPlatform(item)} · {formatDateTime(entryTime(item))}
                </small>
                <button className="ml-button sm ghost" onClick={() => openShare(item.url, item.passcode)}>
                  <FolderOpen />
                  打开目录
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
      </InspectorPanel>
      <ConfirmDialog
        open={confirm}
        title="清空解析历史"
        description="确定清空所有解析历史？只清除记录，不删除本地文件。"
        confirmLabel="确认清空"
        tone="danger"
        onCancel={() => setConfirm(false)}
        onConfirm={() => {
          setConfirm(false);
          void updateLibrary(api.clearCloudHistory, 'history');
        }}
      />
    </>
  );
}

function ResourceRow({ hit, list = false }: { hit: CloudResourceHit; list?: boolean }) {
  const group = groupFor(hit.platform);
  const Icon = group.icon;
  const format = hit.url
    .match(/\.(pdf|zip|epub|apk|tar|gz|mp3|mp4|flac|exe|safetensors)(?=[?#]|$)/i)?.[1]
    ?.toUpperCase();
  const direct = useAppStore((s) => !s.settings.proxy_enabled);
  const size = hit.title.match(/\b[\d.]+\s*(?:[KMGT]i?B)\b/i)?.[0];
  const quick = !!format && group !== groups[4];
  const parse = () => openShare(hit.url, hit.passcode);
  const act = () => {
    if (!quick) return parse();
    // 文件链接也先通过目录接口复核权限，多文件分享回到目录选择。
    void downloadSniffResult(
      {
        matched: true,
        kind: 'cloud',
        action: 'cloud',
        title: hit.title,
        provider: hit.platform,
        engine: 'http_tree',
        engine_badge: hit.platform_label,
        normalized_url: hit.url,
        code: hit.passcode || null,
      },
      hit.url,
      { singleFileOnly: true },
    );
  };
  const favorite = () =>
    void updateLibrary(
      () =>
        api.addCloudFavorite({ title: hit.title, platform: hit.platform, url: hit.url, passcode: hit.passcode }),
      'favorites',
    );
  const label = quick ? '直链下载' : '解析目录';
  const platform = hit.platform_label || platformNames[hit.platform] || hit.platform;
  const updated = hit.updated_at?.slice(0, 10);
  const info = [hit.category || group.label, size, format, !list && updated].filter(Boolean).join(' · ');
  const status = (
    <span className="stack-xs">
      {hit.validity === 'valid' ? <small className="success-text">● 有效</small>
        : hit.validity === 'invalid' ? <small className="danger-text">已失效</small> : list && <small>待验证</small>}
      {hit.passcode && <small className="ellipsis warning-text" title={hit.passcode}>提取码 {hit.passcode}</small>}
      {direct && hit.platform === 'modelscope' && <small className="success-text">国内直连</small>}
    </span>
  );
  return (
    <article
      className={list ? 'media-row' : 'resource-row list-entry'}
      role={list ? 'row' : undefined}
      onContextMenu={(e) =>
        openContextMenu(e, [
          { label, onClick: act },
          { label: '加入收藏', onClick: favorite },
          { label: '复制链接', onClick: () => void copyText(hit.url) },
          { label: '打开原页', onClick: () => void useAppStore.getState().systemOpen('url', hit.url) },
        ])
      }
    >
      <div className={list ? 'result-summary' : 'stack-sm'} role={list ? 'cell' : undefined}>
        <span className={list ? 'resource-icon row-cover' : 'resource-icon'}><Icon size={18} /></span>
        <div className={list ? 'result-caption' : 'stack-xs'}>
          <strong className="ellipsis" title={hit.title}>{hit.title}</strong>
          <small className="ellipsis" title={info}>{info}</small>
        </div>
      </div>
      {list ? (
        <>
          <ResultField>{platform}</ResultField>
          <ResultField>{status}</ResultField>
          <ResultField title={hit.updated_at || undefined}>{updated}</ResultField>
        </>
      ) : (
        <><span className="mini-tag">{platform}</span>{status}</>
      )}
      <div className="actions" role={list ? 'cell' : undefined}>
        <button className="icon-btn-30" aria-label={'收藏 ' + hit.title} title="收藏" onClick={favorite}>
          <Star />
        </button>
        <button className="ml-button sm" onClick={act}>
          {quick ? <Download /> : <FolderOpen />}
          {label}
        </button>
      </div>
    </article>
  );
}

export function PublicArchivesStage({ active = true }: { active?: boolean }) {
  const q = useAppStore((s) => s.stageSubmittedQueries.archives);
  const nonce = useAppStore((s) => s.stageSearchNonces.archives);
  const filters = useAppStore((s) => s.stageFilters.cloud);
  const { validity, passcode, sort, platform, group, facets } = filters;
  const { view, compare: { reverse } } = useBrowse('cloud');
  const setFilter = useAppStore((s) => s.setStageFilter);
  const [show, setShow] = useState(true);
  const [drawer, setDrawer] = useState(false);
  const load = useCallback(
    async (refresh: boolean) => {
      if (q) return api.searchCloudResources({ q, platform, refresh });
      const data = await api.cloudCatalog(refresh);
      const hits = [...data.popular, ...data.categories.flatMap((c) => c.items)];
      return { ...data, items: [...new Map(hits.map((hit) => [hit.url, hit])).values()] };
    },
    [q, platform],
  );
  const query = useViewQuery(viewKey('archive', q, platform), load, { enabled: active, retryKey: nonce });
  const items = (query.data?.items || []).filter(
    (hit) =>
      (!group || groupFor(hit.platform).label === group) &&
      (!facets?.include || filterText(facets.include)(hit.title, hit.platform_label, hit.category)) &&
      !facets?.exclude?.trim().split(/\s+/).some((word) => filterText(word)(hit.title, hit.platform_label, hit.category)) &&
      inPeriod(hit.updated_at, facets || {}) &&
      (platform === 'all' || hit.platform === platform) &&
      (validity === '全部状态' ||
        { valid: '已验证有效', unknown: '待验证', invalid: '已失效' }[hit.validity] === validity) &&
      (passcode === '不限提取码' || Boolean(hit.passcode) === (passcode === '附提取码')),
  );
  if (sort === '最近更新') items.sort((a, b) => compareValues(Date.parse(a.updated_at || ''), Date.parse(b.updated_at || ''), reverse));
  else if (sort === '标题升序') items.sort((a, b) => compareValues(a.title, b.title, !reverse));
  else if (sort === '来源') items.sort((a, b) => compareValues(a.platform_label, b.platform_label, !reverse));
  else if (reverse) items.reverse();
  return (
    <section className="workbench">
      <div className="stage-toolbar archive-tools">
        <Segments variant="tabs" ariaLabel="公开库分类">
          {['', ...groups.map((g) => g.label)].map((value) => (
            <button
              key={value}
              aria-pressed={value === group}
              onClick={() => setFilter('cloud', { ...filters, group: value, platform: 'all' })}
            >
              {value || '全部'}
            </button>
          ))}
        </Segments>
        <SourcePicker
          sources={sources}
          names={platformNames}
          change={(value) => setFilter('cloud', { ...filters, platform: value, group: '' })}
          value={platform}
          all="全部平台"
        />
        <FilterPopoverButton stage="cloud" />
        <Refresh onClick={query.refresh} busy={query.loading} />
      </div>
      <BrowseTools title="公开资源库" stage="cloud" scope={q} summary={items.length + ' 条'}>
        <button className="ml-button sm ghost" onClick={() => { setShow(true); setDrawer(true); }}>
          <History />
          收藏与历史
        </button>
      </BrowseTools>
      <FilterSummary stage="cloud" />
      <div className={'split-view library-view' + (drawer ? ' show-drawer' : '')}>
        <div className="work-body stack">
          {(query.error || query.data?.message || query.data?.is_fallback) && (
            <InlineAlert level="warn" actions={[{ label: '重试', onClick: query.refresh }]}>
              {query.error?.message || query.data?.message || '当前为离线快照'}
            </InlineAlert>
          )}
          {query.loading && !items.length ? (
            <RowsSkeleton />
          ) : !items.length ? (
            <EmptyState title="未找到资源" description="可在顶栏搜索项目、作品或作者。" />
          ) : view.layout === 'list' ? (
            <ResultTable name="公开资源" title="资源名称" fields={[['平台', 94], ['状态', 92], ['更新', 86]]} actions={148}>
              {items.map((hit) => <ResourceRow key={hit.id} hit={hit} list />)}
            </ResultTable>
          ) : (
            <div className={'browse-grid archive-grid layout-' + view.layout} style={gridStyle(view)}>
              {items.map((hit) => (
                <ResourceRow key={hit.id} hit={hit} />
              ))}
            </div>
          )}
        </div>
        {show && (
          <Library
            drawer={drawer}
            active={active}
            close={() => {
              setShow(false);
              setDrawer(false);
            }}
          />
        )}
      </div>
    </section>
  );
}
