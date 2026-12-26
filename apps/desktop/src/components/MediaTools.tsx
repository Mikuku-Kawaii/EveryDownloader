import { RefreshCw } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { SOURCE_NAMES, sourceFailure, type useMediaSearch } from '@/utils/useMediaSearch';
import type { ProviderHealth } from '@/types/api';
import { EmptyState } from './ui/EmptyState';
import { InlineAlert } from './ui/InlineAlert';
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
