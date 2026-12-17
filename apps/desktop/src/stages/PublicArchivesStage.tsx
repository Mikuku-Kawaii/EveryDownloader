import { useCallback, useState } from 'react';
import { BookOpen, Cloud, Code, Cpu, Download, Film, FolderOpen, History, Star, Trash2 } from 'lucide-react';
import { api } from '@/api/client';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { Refresh, SourcePicker } from '@/components/MediaTools';
import { RowsSkeleton } from '@/components/Skeleton';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { EmptyState } from '@/components/ui/EmptyState';
import { InspectorPanel } from '@/components/ui/InspectorPanel';
import { openContextMenu } from '@/components/ui/ContextMenu';
import { Segments } from '@/components/ui/Segments';
import { useAppStore } from '@/store/useAppStore';
import type { CloudResourceHit } from '@/types/api';
import { copyText, openShare } from '@/utils/media';
import { SOURCE_NAMES } from '@/utils/useMediaSearch';
import { useViewQuery } from '@/utils/useViewQuery';
import { deleteViewCache, viewKey } from '@/utils/viewCache';
import { formatDateTime } from '@/utils/format';
import { downloadSniffResult } from '@/utils/sniff';

const platformNames: Record<string, string> = { ...SOURCE_NAMES, xunlei: '迅雷网盘' };
const groups = [
  { label: 'AI 模型与数据集', icon: Cpu, keys: ['modelscope', 'huggingface'] },
  { label: '开源发行版', icon: Code, keys: ['github_search', 'fdroid'] },
  { label: '电子书与论文', icon: BookOpen, keys: ['gutendex', 'openlibrary', 'standard_ebooks', 'arxiv'] },
  { label: '公共影音', icon: Film, keys: ['internet_archive', 'wikimedia', 'openverse'] },
  {
    label: '公开网盘分享',
    icon: Cloud,
    keys: ['quark', 'baidu', 'aliyun', 'pan123', 'uc', 'xunlei', 'cloud_search'],
  },
];
const sources = groups.flatMap((g) => g.keys);
const groupFor = (id: string) => groups.find((g) => g.keys.includes(id)) || groups[4];

async function updateLibrary(action: () => Promise<unknown>, key: string) {
  try {
    await action();
    deleteViewCache('library:' + key);
    useAppStore.getState().showToast(key === 'history' ? '已清空解析历史' : '收藏已更新', 'success');
  } catch (e) {
    useAppStore.getState().showToast(e instanceof Error ? e.message : '操作失败', 'error');
  }
}

function Library({ active, close, drawer }: { active: boolean; close: () => void; drawer: boolean }) {
  const [history, setHistory] = useState(false);
  const [term, search] = useState('');
  const [confirm, setConfirm] = useState(false);
  const favorites = useViewQuery('library:favorites', api.listCloudFavorites, { enabled: active, maxAgeMs: 0 });
  const recent = useViewQuery('library:history', api.listCloudHistory, { enabled: active, maxAgeMs: 0 });
  const current = history ? recent : favorites;
  const rows =
    current.data?.items.filter((item) =>
      [item.title, item.platform_label].join(' ').toLowerCase().includes(term.trim().toLowerCase()),
    ) || [];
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
        <input
          type="search"
          aria-label="搜索收藏或历史"
          placeholder="搜索标题或平台"
          value={term}
          onChange={(e) => search(e.target.value)}
        />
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
                  {item.platform_label || platformNames[item.platform] || item.platform} ·{' '}
                  {formatDateTime(
                    'parsed_at' in item ? item.parsed_at : 'created_at' in item ? item.created_at : null,
                  )}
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

function ResourceRow({ hit }: { hit: CloudResourceHit }) {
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
    );
  };
  const favorite = () =>
    void updateLibrary(
      () =>
        api.addCloudFavorite({ title: hit.title, platform: hit.platform, url: hit.url, passcode: hit.passcode }),
      'favorites',
    );
  const label = quick ? '直链下载' : '解析目录';
  return (
    <article
      className="resource-row list-entry"
      onContextMenu={(e) =>
        openContextMenu(e, [
          { label, onClick: act },
          { label: '加入收藏', onClick: favorite },
          { label: '复制链接', onClick: () => void copyText(hit.url) },
          { label: '打开原页', onClick: () => void useAppStore.getState().systemOpen('url', hit.url) },
        ])
      }
    >
      <span className="resource-icon">
        <Icon size={18} />
      </span>
      <div className="grow stack-xs">
        <strong className="ellipsis" title={hit.title}>
          {hit.title}
        </strong>
        <small className="ellipsis">
          {[hit.category || group.label, size, format, hit.updated_at?.slice(0, 10)].filter(Boolean).join(' · ')}
        </small>
      </div>
      <span className="mini-tag">{hit.platform_label || platformNames[hit.platform] || hit.platform}</span>
      <div className="stack-xs">
        {hit.validity === 'valid' && <small className="success-text">● 有效</small>}
        {hit.validity === 'invalid' && <small className="danger-text">已失效</small>}
        {hit.passcode && <small className="warning-text">提取码 {hit.passcode}</small>}
        {direct && hit.platform === 'modelscope' && <small className="success-text">国内直连</small>}
      </div>
      <div className="actions">
        <button className="icon-btn-30" aria-label={'收藏 ' + hit.title} onClick={favorite}>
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
  const { validity, passcode, sort } = useAppStore((s) => s.stageFilters.cloud);
  const [platform, pick] = useState('all');
  const [group, setGroup] = useState('');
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
      (platform === 'all' || hit.platform === platform) &&
      (validity === '全部状态' ||
        { valid: '已验证有效', unknown: '待验证', invalid: '已失效' }[hit.validity] === validity) &&
      (passcode === '不限提取码' || Boolean(hit.passcode) === (passcode === '附提取码')),
  );
  if (sort === '最近更新') items.sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || ''));
  if (sort === '标题升序') items.sort((a, b) => a.title.localeCompare(b.title, 'zh-CN'));
  return (
    <section className="workbench">
      <div className="stage-toolbar archive-tools">
        <Segments variant="tabs" ariaLabel="公开库分类">
          {['', ...groups.map((g) => g.label)].map((value) => (
            <button
              key={value}
              aria-pressed={value === group}
              onClick={() => {
                setGroup(value);
                pick('all');
              }}
            >
              {value || '全部'}
            </button>
          ))}
        </Segments>
        <SourcePicker
          sources={sources}
          names={platformNames}
          change={(v) => {
            pick(v);
            setGroup('');
          }}
          value={platform}
          all="全部平台"
        />
        <FilterPopoverButton stage="cloud" />
        <Refresh onClick={query.refresh} busy={query.loading} />
      </div>
      <div className={'split-view library-view' + (drawer ? ' show-drawer' : '')}>
        <div className="work-body stack">
          <div className="line">
            <h2>公开资源库</h2>
            <small className="grow">{items.length} 条结果</small>
            <button
              className="ml-button sm ghost"
              onClick={() => {
                setShow(true);
                setDrawer(true);
              }}
            >
              <History />
              收藏与历史
            </button>
          </div>
          {(query.error || query.data?.message || query.data?.is_fallback) && (
            <InlineAlert level="warn" actions={[{ label: '重试', onClick: query.refresh }]}>
              {query.error?.message || query.data?.message || '当前为离线快照'}
            </InlineAlert>
          )}
          {query.loading && !items.length ? (
            <RowsSkeleton />
          ) : !items.length ? (
            <EmptyState title="未找到资源" description="可在顶栏搜索项目、作品或作者。" />
          ) : (
            <div className="ed-card resource-list">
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
