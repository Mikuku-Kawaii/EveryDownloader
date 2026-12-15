import { Copy, Download, RefreshCw } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { formatDateTime } from '@/utils/format';
import { copyText, downloadMedia, mediaLink } from '@/utils/media';
import { SOURCE_NAMES, sourceFailure, type useMediaSearch } from '@/utils/useMediaSearch';
import type { MediaItem, ProviderHealth } from '@/types/api';
import { CoverImage } from './CoverImage';
import { EmptyState } from './ui/EmptyState';
import { InlineAlert } from './ui/InlineAlert';
import { openContextMenu } from './ui/ContextMenu';

export function Refresh({ busy, onClick }: { busy?: boolean; onClick: () => void }) {
  return (
    <button className="icon-btn-30" aria-label="刷新" title="刷新" disabled={busy} onClick={onClick}>
      <RefreshCw className={busy ? 'spin' : ''} />
    </button>
  );
}

export function SourcePicker({
  sources,
  value,
  change,
  statuses,
  all = '全部来源',
  names = SOURCE_NAMES,
}: {
  sources: string[];
  value: string;
  change: (value: string) => void;
  statuses?: Record<string, ProviderHealth>;
  all?: string;
  names?: Record<string, string>;
}) {
  const snapshot = useAppStore((s) => s.providerHealthSnapshot);
  const shortcuts = value === 'all' ? sources : [value, ...sources.filter((key) => key !== value)];
  return (
    <div className="source-picker">
      <div className="source-rail">
        {shortcuts.slice(0, 5).map((key) => {
          const status = statuses?.[key] ?? snapshot?.providers.find((p) => p.id === key);
          return (
            <button
              key={key}
              className="source-chip"
              data-status={status?.status || (status && (status.ok ? 'healthy' : 'offline'))}
              aria-pressed={key === value}
              title={status?.message || names[key] || key}
              onClick={() => change(value === key ? 'all' : key)}
            >
              <span>{names[key] || key}</span>
            </button>
          );
        })}
      </div>
      <select aria-label="筛选来源" value={value} onChange={(e) => change(e.target.value)}>
        <option value="all">{all}</option>
        {!sources.includes(value) && value !== 'all' && (
          <option value={value}>{names[value] || value}</option>
        )}
        {sources.map((key) => (
          <option key={key} value={key}>
            {names[key] || key}
          </option>
        ))}
      </select>
    </div>
  );
}

export function QueryNotice({ query, empty }: { query: ReturnType<typeof useMediaSearch>; empty: boolean }) {
  const issue =
    query.error?.message || sourceFailure(query.data) || (query.data?.is_fallback ? '正在展示离线快照' : '');
  if (issue)
    return (
      <InlineAlert level={empty ? 'danger' : 'warn'} actions={[{ label: '重试', onClick: query.refresh }]}>
        {issue}
      </InlineAlert>
    );
  return empty && !query.loading ? (
    <EmptyState title="没有匹配的资源" description="请调整关键词或放宽筛选条件。" />
  ) : null;
}

export function Tags({ tags }: { tags: string[] }) {
  return (
    <span className="row-tags">
      {tags
        .filter(Boolean)
        .slice(0, 4)
        .map((tag, i) => (
          <span className="mini-tag" key={i}>
            {tag}
          </span>
        ))}
    </span>
  );
}

export function DenseTorrentRow({
  item,
  selected,
  select,
  compact = false,
}: {
  item: MediaItem;
  selected?: boolean;
  select?: () => void;
  compact?: boolean;
}) {
  const link = mediaLink(item);
  const copy = () => void copyText(link);
  const download = () => downloadMedia(item);
  const copyLabel = link.startsWith('magnet:') ? '复制磁链' : '复制链接';
  const source = item.metadata.subgroup || SOURCE_NAMES[item.provider] || item.provider;
  return (
    <div
      className={'dense-torrent-row' + (compact ? ' compact' : '')}
      role="row"
      tabIndex={0}
      aria-selected={selected}
      onClick={select}
      onKeyDown={(e) => {
        if (e.target === e.currentTarget && ['Enter', ' '].includes(e.key)) {
          e.preventDefault();
          if (select) select();
          else e.currentTarget.querySelector('button')?.focus();
        }
      }}
      onContextMenu={(e) =>
        openContextMenu(e, [
          ...(select ? [{ label: '查看详情', onClick: select }] : []),
          { label: '下载', onClick: download },
          { label: copyLabel, disabled: !link, onClick: copy },
          { label: '复制标题', onClick: () => void copyText(item.title) },
        ])
      }
    >
      <div role="cell" className="resource-title">
        {!compact && (
          <span className="row-cover">
            <CoverImage src={item.cover_url} alt={item.title} withScrim={false} />
          </span>
        )}
        <div className="stack-xs">
          <strong className="clamp" title={item.title}>
            {item.title}
          </strong>
          <Tags tags={item.quality_tags} />
          <small className="condensed-meta">
            {source} · {item.size_text} {item.seeders != null && ' · ↑ ' + item.seeders}
          </small>
        </div>
      </div>
      <span role="cell" className="mini-tag" title={source}>
        {source}
      </span>
      <span role="cell" className="numeric">
        {item.size_text}
      </span>
      <span role="cell" className="numeric success-text">
        {item.seeders == null ? '—' : '↑ ' + item.seeders}
      </span>
      <span role="cell" className="muted" title={formatDateTime(item.published_at)}>
        {item.published_at?.slice(5, 10) || '—'}
      </span>
      <span role="cell" className="actions" onClick={(e) => e.stopPropagation()}>
        <button
          className="icon-btn-30"
          aria-label="下载"
          title={item.category === 'movie' ? '仅下载正片' : '下载'}
          onClick={download}
        >
          <Download />
        </button>
        <button className="icon-btn-30" aria-label={copyLabel} title={copyLabel} disabled={!link} onClick={copy}>
          <Copy />
        </button>
      </span>
    </div>
  );
}

export function TorrentList({
  items,
  selected,
  select,
}: {
  items: MediaItem[];
  selected?: string;
  select?: (id: string) => void;
}) {
  return (
    <div className="ed-card torrent-list" role="table">
      <div className="torrent-heading" role="row">
        {['标题与发行版本', '来源', '体积', '做种', '发布', '操作'].map((title) => (
          <span role="columnheader" key={title}>
            {title}
          </span>
        ))}
      </div>
      {items.map((item) => (
        <DenseTorrentRow
          key={item.id}
          item={item}
          selected={select && selected === item.id}
          select={select && (() => select(item.id))}
        />
      ))}
    </div>
  );
}
