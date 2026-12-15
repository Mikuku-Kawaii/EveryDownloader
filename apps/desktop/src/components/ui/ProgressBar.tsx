export function ProgressBar({ value }: { value: number }) {
  const percent = Math.min(100, Math.max(0, value || 0));
  return <span className="progress-track" role="progressbar" aria-label="传输进度" aria-valuenow={percent}>
    <span style={{ width: percent + '%' }} />
  </span>;
}
