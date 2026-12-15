import type { ProviderHealth } from '@/types/api';

const states = {
  healthy: ['在线可用', 'emerald'],
  degraded: ['慢速 · 仅外链', 'amber'],
  proxy_required: ['需代理', 'indigo'],
  auth_required: ['需账号 · Key', 'slate'],
  blocked: ['反爬拦截', 'coral'],
  offline: ['离线快照', 'neutral'],
  circuit_open: ['已熔断', 'coral'],
} as const;

export function SourceHealthPill({ status, message }: Pick<ProviderHealth, 'status'> & { message?: string | null }) {
  const [label, color] = states[status] ?? states.offline;
  return <span className="health-pill" data-tone={color} title={message || label}>{label}</span>;
}
