import { useCallback, useState } from 'react';
import { ChevronRight, Plus } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { AsmrWorkDetail } from '@/types/api';
import { formatBytes } from '@/utils/format';
import { useViewQuery } from '@/utils/useViewQuery';
import { CoverImage } from './CoverImage';
import { RowsSkeleton } from './Skeleton';
import { EmptyState } from './ui/EmptyState';
import { InlineAlert } from './ui/InlineAlert';
import { InspectorPanel } from './ui/InspectorPanel';

const presets = ['仅 FLAC + LRC（推荐）', '轻量 MP3', '全选含 WAV'];
function Tree({ detail }: { detail: AsmrWorkDetail }) {
  const enqueue = useAppStore((s) => s.enqueueTask);
  const initial = useAppStore((s) => s.stageFilters.asmr.treePreset);
  const groups = detail.groups;
  const all = groups.flatMap((g) => g.files);
  const paths = (index: number) =>
    new Set(
      all
        .filter((f) => index === 2 || f.kind === 'lrc' || f.kind === (index === 1 ? 'mp3' : 'flac'))
        .map((f) => f.path),
    );
  const [expanded, setExpanded] = useState(new Set<string>());
  const [selectedPaths, setSelectedPaths] = useState(() => {
    const choice = paths(initial === '全部原盘' ? 2 : initial === 'MP3 + LRC' ? 1 : 0);
    return all.some((f) => choice.has(f.path) && f.kind !== 'lrc')
      ? choice
      : new Set(groups.filter((g) => g.default_selected).flatMap((g) => g.files.map((f) => f.path)));
  });
  const [busy, setBusy] = useState(false);
  const activeGroups = groups.filter((group) => group.files.some((f) => selectedPaths.has(f.path)));
  const files = all.filter((f) => selectedPaths.has(f.path));
  const total = files.reduce((sum, file) => sum + file.size_bytes, 0);
  const setChecked = (names: string[], checked: boolean) =>
    setSelectedPaths((prev) => {
      const next = new Set(prev);
      for (const name of names) {
        if (checked) next.add(name);
        else next.delete(name);
      }
      return next;
    });
  const download = async () => {
    if (!files.length || busy) return;
    setBusy(true);
    await enqueue({
      title: detail.title,
      provider: 'asmr_one',
      category: 'audio',
      subtype: 'asmr',
      engine: 'http_tree',
      engine_badge: 'HTTP · 文件树',
      payload: { work_id: detail.work_id, files, circle: detail.circle, archive_target: detail.archive_target },
      options: { selected_files: files.map((f) => f.path), selected_groups: activeGroups.map((g) => g.id) },
    });
    setBusy(false);
  };
  return (
    <InspectorPanel
      title="音声文件树"
      width={380}
      onClose={useAppStore.getState().closeAsmrDrawer}
      footer={
        <div className="stack-sm">
          <strong aria-live="polite">
            已选 {files.length} 个文件 · {formatBytes(total)}
          </strong>
          <small className="ellipsis" title={detail.archive_target}>
            {detail.archive_target}
          </small>
          <button className="ml-button primary" disabled={!files.length || busy} onClick={download}>
            <Plus />
            加入 HTTP 文件树队列
          </button>
        </div>
      }
    >
      <div className="stack">
        <div className="meta-block">
          <span className="detail-art square">
            <CoverImage src={detail.cover_url} alt={detail.title} kind="asmr" withScrim={false} />
          </span>
          <div className="stack-xs">
            <strong>{detail.title}</strong>
            <small>
              {detail.circle} · CV {detail.cv_list.join('、') || '未标注'}
            </small>
            <small>
              {detail.work_id} · {detail.duration_text}
            </small>
          </div>
        </div>
        <strong className="panel-heading">格式预设</strong>
        <div className="chips">
          {presets.map((preset, i) => {
            const chosen = paths(i);
            return (
              <button
                key={preset}
                aria-pressed={chosen.size === selectedPaths.size && files.every((f) => chosen.has(f.path))}
                onClick={() => setSelectedPaths(chosen)}
              >
                {preset}
              </button>
            );
          })}
        </div>
        <div>
          {groups.map((g) => {
            const names = g.files.map((f) => f.path);
            const count = names.filter((name) => selectedPaths.has(name)).length;
            const open = expanded.has(g.id);
            return (
              <section key={g.id} className="track-folder">
                <div className="line">
                  <input
                    type="checkbox"
                    aria-label={'全选 ' + g.label}
                    checked={!!count && count === names.length}
                    ref={(el) => {
                      if (el) el.indeterminate = count > 0 && count < names.length;
                    }}
                    onChange={(e) => setChecked(names, e.target.checked)}
                  />
                  <button
                    aria-expanded={open}
                    className="line grow"
                    onClick={() => {
                      const next = new Set(expanded);
                      if (open) next.delete(g.id);
                      else next.add(g.id);
                      setExpanded(next);
                    }}
                  >
                    <ChevronRight size={14} />
                    <strong className="grow">{g.label}</strong>
                    <small>
                      {count}/{names.length} · {formatBytes(g.size_bytes)}
                    </small>
                  </button>
                </div>
                {open &&
                  g.files.map((f) => (
                    <label className="line" key={f.path} title={f.path}>
                      <input
                        type="checkbox"
                        checked={selectedPaths.has(f.path)}
                        onChange={(e) => setChecked([f.path], e.target.checked)}
                      />
                      <span className="grow ellipsis">{f.path.split(/[\\/]/).pop()}</span>
                      <small className="numeric">{formatBytes(f.size_bytes)}</small>
                    </label>
                  ))}
              </section>
            );
          })}
        </div>
      </div>
    </InspectorPanel>
  );
}

export function AsmrTreeDrawer({ id, active }: { id: string; active: boolean }) {
  const query = useViewQuery(
    'asmr:tracks:' + id,
    useCallback(() => api.asmrTracks(id), [id]),
    { enabled: active },
  );
  if (query.data && !query.data.is_fallback && query.data.groups.some((g) => g.files.length))
    return <Tree key={id} detail={query.data} />;
  const errMsg = query.error?.message || query.data?.message || '上游暂不可用，未取得有效音轨。';
  return (
    <InspectorPanel title="音声文件树" width={380} onClose={useAppStore.getState().closeAsmrDrawer}>
      {query.loading ? (
        <RowsSkeleton />
      ) : (
        <>
          <InlineAlert level="warn" actions={[{ label: '重试', onClick: query.refresh }]}>
            {errMsg}
          </InlineAlert>
          <EmptyState
            title="未取得有效音轨"
            description={errMsg}
            action={{ label: '重试', onClick: query.refresh }}
          />
        </>
      )}
    </InspectorPanel>
  );
}
