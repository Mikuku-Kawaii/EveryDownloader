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

const statusNames: Record<ProviderHealth['status'], string> = {
  healthy: '可用', degraded: '部分可用', proxy_required: '需要代理', auth_required: '需要登录',
  blocked: '访问受限', offline: '离线', circuit_open: '暂时停用',
};

/** 聚合和多选保持中性。单选时把检测状态合并进选择器，不重复显示来源名称。 */
export function SourcePicker({
  sources,
  value,
  change,
  statuses,
  all = '全部来源',
  subset,
  names = SOURCE_NAMES,
  ariaLabel = '筛选来源',
  showStatus = true,
}: {
  sources: string[];
  value: string;
  change: (value: string) => void;
  statuses?: Record<string, ProviderHealth>;
  all?: string;
  subset?: string[];
  ariaLabel?: string;
  showStatus?: boolean;
  names?: Record<string, string>;
}) {
  const selected = subset == null ? value : subset.length === 1 ? subset[0] : '';
  const single = showStatus && sources.includes(selected) && selected !== 'all';
  const snapshot = useAppStore((s) => single
    ? s.providerHealthSnapshot?.providers.find(p => p.id === selected) : undefined);
  const health = single ? statuses?.[selected] ?? snapshot : undefined;
  const tone = health?.status || (health && (health.ok ? 'healthy' : 'offline'));
  const keys = value === 'all' || sources.includes(value) ? sources : [value, ...sources];
  const options = keys.map(key => ({
    value: key, label: names[key] || key, badge: statuses?.[key]?.count?.toString(),
    tone: key === selected ? tone : undefined,
  }));
  return <Select className="toolbar-source" size="sm" compactLabel align="end"
    ariaLabel={ariaLabel} value={selected} onChange={change}
    description={health ? [names[selected] || selected, health.message || statusNames[health.status]].join(' · ') : undefined}
    placeholder={subset ? '已选 ' + subset.length + ' 个来源' : all}
    options={[{ value: 'all', label: all, badge: String(sources.length) }, ...options]} />;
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
