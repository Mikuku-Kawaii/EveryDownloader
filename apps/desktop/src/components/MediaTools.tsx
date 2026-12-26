import { Copy, Download, RefreshCw } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { formatDateTime } from '@/utils/format';
import { copyText, downloadMedia, mediaLink } from '@/utils/media';
import { SOURCE_NAMES, sourceFailure, type useMediaSearch } from '@/utils/useMediaSearch';
import type { MediaItem, ProviderHealth } from '@/types/api';
import { CoverImage, type CoverKind } from './CoverImage';
import { EmptyState } from './ui/EmptyState';
import { InlineAlert } from './ui/InlineAlert';
import { openContextMenu } from './ui/ContextMenu';
import { Select } from './ui/Select';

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
  subset,
  names = SOURCE_NAMES,
}: {
  sources: string[];
  value: string;
  change: (value: string) => void;
  statuses?: Record<string, ProviderHealth>;
  all?: string;
  subset?: number;
  names?: Record<string, string>;
}) {
  const snapshot = useAppStore((s) => s.providerHealthSnapshot);
  const keys = value === 'all' || sources.includes(value) ? sources : [value, ...sources];
  const options = keys.map((key) => {
    const status = statuses?.[key] ?? snapshot?.providers.find((p) => p.id === key);
    return {
      value: key,
      label: names[key] || key,
      tone: status?.status || (status && (status.ok ? 'healthy' : 'offline')),
      badge: statuses?.[key]?.count?.toString(),
      message: status?.message,
    };
  });
  const selected = options.find((option) => option.value === value);
  const shortcuts = selected ? [selected, ...options.filter((option) => option !== selected)] : options;
  return (
    <div className="source-picker">
      <div className="source-rail">
        {shortcuts.slice(0, 5).map(({ value: key, tone, message, label }) => (
          <button
            key={key}
            className="source-chip"
            data-status={tone}
            aria-pressed={key === value}
            title={message || label}
            onClick={() => change(value === key ? 'all' : key)}
          >
            <span>{label}</span>
          </button>
        ))}
      </div>
      <Select
        size="sm" ariaLabel="筛选来源" value={subset == null ? value : ''} onChange={change} align="end"
        placeholder={subset == null ? all : '已选 ' + subset + ' 个来源'}
        options={[{ value: 'all', label: all, badge: String(sources.length) }, ...options]}
      />
    </div>
  );
}

export function QueryNotice({ query, empty }: { query: ReturnType<typeof useMediaSearch>; empty: boolean }) {
  const issue =
    query.error?.message || sourceFailure(query.data) || (query.data?.is_fallback ? '正在展示离线快照' : '');
  return (
    <>
      {issue && (
        <InlineAlert level={empty ? 'danger' : 'warn'} actions={[{ label: '重试', onClick: query.refresh }]}>
          {issue}
        </InlineAlert>
      )}
      {empty && !query.loading && (
        <EmptyState
          title={query.data?.partial ? '已获取的资源暂未匹配' : '没有匹配的资源'}
          description={issue || (query.data?.partial ? '继续查找可以保留当前条件，检索后续页面。' : '请调整关键词或放宽筛选条件。')}
          action={issue ? { label: '重试', onClick: query.refresh } : undefined}
        />
      )}
    </>
  );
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
  hideCover = false,
}: {
  item: MediaItem;
  selected?: boolean;
  select?: () => void;
  compact?: boolean;
  hideCover?: boolean;
}) {
  const link = mediaLink(item);
  const copy = () => void copyText(link);
  const download = () => downloadMedia(item);
  const copyLabel = link.startsWith('magnet:') ? '复制磁链' : '复制链接';
  const source = item.metadata.subgroup || SOURCE_NAMES[item.provider] || item.provider;
  const coverKind: CoverKind =
    item.subtype === 'asmr'
      ? 'asmr'
      : item.category === 'streaming' || item.category === 'convert'
        ? 'stream'
        : item.category;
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
        {!compact && !hideCover && (
          <span className="row-cover">
            <CoverImage src={item.cover_url} alt={item.title} kind={coverKind} withScrim={false} />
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
  hideCover = false,
}: {
  items: MediaItem[];
  selected?: string;
  select?: (id: string) => void;
  hideCover?: boolean;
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
          hideCover={hideCover}
          selected={select && selected === item.id}
          select={select && (() => select(item.id))}
        />
      ))}
    </div>
  );
}
