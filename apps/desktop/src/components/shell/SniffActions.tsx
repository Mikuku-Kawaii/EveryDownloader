import { useState } from 'react';
import { Download } from 'lucide-react';
import type { SniffResponse } from '@/types/api';
import { useAppStore } from '@/store/useAppStore';
import { downloadSniffResult, openSniffResult, torrentCategory } from '@/utils/sniff';

export function SniffActions({ result, text, dismiss }: { result: SniffResponse; text: string; dismiss: () => void }) {
  const [busy, setBusy] = useState(false);
  const stage = useAppStore((s) => s.activeStage);
  const [category, setCategory] = useState(() => torrentCategory(stage));
  return <div className="sniff-actions">
    {(result.kind === 'magnet' || result.kind === 'torrent') &&
      <select aria-label="快速下载归档分类" value={category} onChange={(e) => setCategory(e.target.value as typeof category)}>
        <option value="anime">动画</option><option value="movie">影视</option><option value="audio">音频</option>
      </select>}
    <button type="button" className="ml-button sm ghost" onClick={dismiss}>忽略</button>
    <button type="button" className="ml-button sm" disabled={busy} onClick={() => {
      dismiss();
      openSniffResult(result, text);
    }}>解析详情</button>
    <button type="button" className="ml-button sm primary" disabled={busy} onClick={async () => {
      setBusy(true);
      if (await downloadSniffResult(result, text, category)) dismiss();
      setBusy(false);
    }}><Download />{busy ? '正在添加' : '直接下载'}</button>
  </div>;
}
