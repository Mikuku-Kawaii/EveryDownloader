import { useCallback, useState } from 'react';
import { ChevronRight, Plus } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { AsmrFileItem, AsmrWorkDetail } from '@/types/api';
import { useListOrder } from './ListOrder';
import { ListSearch } from './ResultToolbar';
import { formatBytes } from '@/utils/format';
import { filterText } from '@/utils/filterText';
import { useViewQuery } from '@/utils/useViewQuery';
import { CoverImage } from './CoverImage';
import { ListFilters } from './FilterSummary';
import { RowsSkeleton } from './Skeleton';
import { EmptyState } from './ui/EmptyState';
import { InlineAlert } from './ui/InlineAlert';
import { InspectorPanel } from './ui/InspectorPanel';

const presets = ['FLAC + LRC', 'MP3 + LRC', '全选含 WAV'];
function Tree({ detail }: { detail: AsmrWorkDetail }) {
  const enqueue = useAppStore((s) => s.enqueueTask);
  const initial = useAppStore((s) => s.stageFilters.asmr.treePreset);
  const groups = detail.groups;
  const all = groups.flatMap((g) => g.files);
  const paths = (index: number, items = all) =>
    new Set(
      items
        .filter((f) => index === 2 || f.kind === 'lrc' || f.kind === (index === 1 ? 'mp3' : 'flac'))
        .map((f) => f.path),
    );
  const [expanded, setExpanded] = useState(new Set<string>());
  const [term, search] = useState('');
  const [folded, setFolded] = useState(new Set<string>());
  const searching = Boolean(term.trim());
  const matches = filterText(term);
  const index = new Map(all.map((file, i) => [file, i]));
  const order = useListOrder<AsmrFileItem>('音轨', {
    原始顺序: (file) => index.get(file), 文件名: (file) => file.path, 大小: (file) => file.size_bytes,
  }, '原始顺序', ['原始顺序', '文件名']);
  const visibleGroups = groups.map((group) => {
    const files = group.files.filter((file) => matches(file.path, file.kind, group.label)).sort(order.compare);
    return { ...group, files, size_bytes: searching ? files.reduce((sum, file) => sum + file.size_bytes, 0) : group.size_bytes };
  }).filter((group) => group.files.length);
  const visibleFiles = searching ? visibleGroups.flatMap((group) => group.files) : all;
  const [preferredPreset, setPreferredPreset] = useState(initial === '全部原盘' ? 2 : initial === 'MP3 + LRC' ? 1 : 0);
  const [selectedPaths, setSelectedPaths] = useState(() => {
    const choice = paths(preferredPreset);
    return all.some((f) => choice.has(f.path) && f.kind !== 'lrc')
      ? choice
      : new Set(groups.filter((g) => g.default_selected).flatMap((g) => g.files.map((f) => f.path)));
  });
  const [busy, setBusy] = useState(false);
  const activeGroups = groups.filter((group) => group.files.some((f) => selectedPaths.has(f.path)));
  const files = all.filter((f) => selectedPaths.has(f.path));
  const visibleSelected = searching ? visibleFiles.filter((file) => selectedPaths.has(file.path)) : files;
  // 目录只有一种音频格式时，多个预设可能选中同一批文件，优先标明用户点选的那一个。
  const choices = presets.map((_, i) => paths(i, visibleFiles));
  const matchesSelection = (choice: Set<string>) => choice.size > 0 && choice.size === visibleSelected.length
    && visibleSelected.every((file) => choice.has(file.path));
  const activePreset = matchesSelection(choices[preferredPreset]) ? preferredPreset : choices.findIndex(matchesSelection);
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
        <div className="line list-search-row">
          <ListSearch label="搜索音轨" placeholder="名称、路径或格式" value={term}
            onChange={(value) => { search(value); setFolded(new Set()); }} />
          {order.controls}
        </div>
        <ListFilters matched={visibleFiles.length} hiddenSelected={files.length - visibleSelected.length}
          fields={[['关键词', term, () => search('')]]} />
        <strong className="panel-heading">{searching ? '格式预设（仅匹配项）' : '格式预设'}</strong>
        <div className="browse-quick track-presets" role="group" aria-label="格式预设">
          {presets.map((preset, i) => {
            const chosen = choices[i];
            return (
              <button
                key={preset}
                className="ml-button sm ghost"
                disabled={!chosen.size}
                aria-pressed={i === activePreset}
                onClick={() => {
                  setPreferredPreset(i);
                  const next = new Set(selectedPaths);
                  for (const file of visibleSelected) next.delete(file.path);
                  for (const path of chosen) next.add(path);
                  setSelectedPaths(next);
                }}
              >
                {preset}
              </button>
            );
          })}
        </div>
        <div>
          {visibleGroups.map((g) => {
            const names = g.files.map((f) => f.path);
            const count = names.filter((name) => selectedPaths.has(name)).length;
            const open = searching ? !folded.has(g.id) : expanded.has(g.id);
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
                      const next = new Set(searching ? folded : expanded);
                      if (next.has(g.id)) next.delete(g.id);
                      else next.add(g.id);
                      if (searching) setFolded(next);
                      else setExpanded(next);
                    }}
                  >
                    <ChevronRight size={14} />
                    <strong className="grow ellipsis" title={g.label}>{g.label}</strong>
                    <small className="numeric">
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
