import { HardDrive } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { formatBytes } from '@/utils/format';

/** 契约只提供可用空间，微条表示已知的剩余下载量占可用空间的比例。 */
export function DiskSummary() {
  const dir = useAppStore((s) => s.settings.download_dir);
  const { free_disk_bytes, free_disk_text } = useAppStore((s) => s.taskSummary);
  const tasks = useAppStore((s) => s.tasks);
  const total = tasks.reduce(
    (sum, t) =>
      ['queued', 'downloading', 'resolving', 'paused'].includes(t.status)
        ? sum + Math.max(0, (t.total_bytes || 0) - t.downloaded_bytes)
        : sum,
    0,
  );
  const ratio = free_disk_bytes > 0 ? total / free_disk_bytes : total ? 1 : 0;
  return (
    <button
      className="disk-summary stack-xs"
      title={dir + ' · 预计还需 ' + formatBytes(total)}
      onClick={() => void useAppStore.getState().systemOpen('download_dir')}
    >
      <span className="line">
        <HardDrive size={14} />
        <span className="ellipsis grow">{dir}</span>
      </span>
      <span className="progress-track">
        <span style={{ width: Math.min(100, ratio * 100) + '%' }} />
      </span>
      <small>
        可用 {free_disk_text} · 待下载 {formatBytes(total)}
      </small>
    </button>
  );
}
