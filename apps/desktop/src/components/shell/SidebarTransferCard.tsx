import { ArrowDown } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { formatEta, formatSpeed } from '@/utils/format';
import { ProgressBar } from '../ui/ProgressBar';

export function SidebarTransferCard() {
  const count = useAppStore((s) => s.taskSummary.active_count);
  const bps = useAppStore((s) => s.taskSummary.total_speed_bps);
  const visible = useAppStore((s) => !s.sidebarCollapsed && s.activeStage !== 'transfers');
  const tasks = useAppStore((s) => s.tasks);
  const navigate = useAppStore((s) => s.setActiveStage);
  if (!visible || count <= 0) return null;
  const active = tasks.filter((task) => ['resolving', 'downloading', 'postprocessing'].includes(task.status));
  const lead = active.find((t) => t.status === 'downloading') ?? active[0] ?? tasks.find((t) => t.status === 'queued');
  const total = active.reduce((sum, t) => sum + (t.total_bytes ?? 0), 0);
  const progress = total && active.every((t) => t.total_bytes)
    ? active.reduce((sum, t) => sum + t.progress * (t.total_bytes ?? 0), 0) / total
    : active.reduce((sum, t) => sum + t.progress, 0) / (active.length || 1);

  return <button className="sidebar-transfer-card numeric" aria-label="查看活动传输" onClick={() => navigate('transfers')}>
    <span><strong><ArrowDown size={14} />{formatSpeed(bps)}</strong><span>{count} 项 · {Math.round(progress)}%</span></span>
    <ProgressBar value={progress} />
    <span><span className="ellipsis" title={lead?.title}>{lead?.title || '传输中'}</span>
      <span>剩余 {formatEta(lead?.eta_seconds)}</span></span>
  </button>;
}
