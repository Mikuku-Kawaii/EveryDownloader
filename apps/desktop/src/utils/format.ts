const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];

export function formatBytes(bytes?: number | null): string {
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return '—';
  const unit = Math.min(units.length - 1, Math.floor(Math.log2(Math.max(1, bytes)) / 10));
  return `${Number((bytes / 1024 ** unit).toFixed(unit ? 1 : 0))} ${units[unit]}`;
}

export function formatSpeed(bps?: number | null): string {
  const value = formatBytes(bps);
  return value === '—' ? value : value + '/s';
}

export function formatEta(seconds?: number | null): string {
  if (seconds == null || seconds < 0 || !Number.isFinite(seconds)) return '—';
  const total = Math.ceil(seconds);
  const hours = Math.floor(total / 3600);
  const parts = [Math.floor(total / 60) % 60, total % 60];
  if (hours) parts.unshift(hours);
  return parts.map((n) => String(n).padStart(2, '0')).join(':');
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short', hour12: false });

export function formatDateTime(value?: string | number | Date | null): string {
  const date = value == null ? null : new Date(value);
  return date && Number.isFinite(date.getTime()) ? dateFormat.format(date) : '—';
}

export function formatLatency(ms?: number | null): string {
  if (ms == null || ms < 0 || !Number.isFinite(ms)) return '—';
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}
