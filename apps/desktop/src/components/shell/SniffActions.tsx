import { useState } from 'react';
import { Download } from 'lucide-react';
import type { SniffResponse } from '@/types/api';
import { useAppStore } from '@/store/useAppStore';
import { downloadSniffResult, openSniffResult, torrentCategory } from '@/utils/sniff';
import { Select } from '@/components/ui/Select';

export function SniffActions({ result, text, dismiss }: { result: SniffResponse; text: string; dismiss: () => void }) {
  const [busy, setBusy] = useState(false);
  const stage = useAppStore((s) => s.activeStage);
  const [category, setCategory] = useState(() => torrentCategory(stage));
  const catalog = result.provider === 'japanese_asmr' && !result.code;
  return <div className="sniff-actions">
    {(result.kind === 'magnet' || result.kind === 'torrent') &&
      <Select
        size="sm" ariaLabel="快速下载归档分类" value={category}
        onChange={(value) => setCategory(value as typeof category)}
        options={[
          { value: 'anime', label: '动画' },
          { value: 'movie', label: '影视' },
          { value: 'audio', label: '音频' },
        ]}
      />}
    <button type="button" className="ml-button sm ghost" onClick={dismiss}>忽略</button>
    <button type="button" className="ml-button sm" disabled={busy} onClick={() => {
      dismiss();
      openSniffResult(result, text);
    }}>{catalog ? '浏览作品' : '解析详情'}</button>
    {!catalog && <button type="button" className="ml-button sm primary" disabled={busy} onClick={async () => {
      setBusy(true);
      if (await downloadSniffResult(result, text, { category })) dismiss();
      setBusy(false);
    }}><Download />{busy ? '正在添加' : result.kind === 'cloud' ? '下载整个分享' : '直接下载'}</button>}
  </div>;
}
