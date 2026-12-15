import { useEffect, useMemo, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { AsmrWorkDetail } from '@/types/api';
import { getViewCache, loadView, viewKey } from '@/utils/viewCache';
import { attachDialogLightDismissFallback } from '@/utils/dialogFallback';

function formatBytesText(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${Math.round(bytes / (1024 * 1024))} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

export function AsmrTreeDialog() {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const pendingCloseEvents = useRef(0);
  const workId = useAppStore((s) => s.asmrDialogWorkId);
  const fallbackTitle = useAppStore((s) => s.asmrDialogFallbackTitle);
  const treePresetPref = useAppStore((s) => s.stageFilters.asmr.treePreset);
  const closeAsmrDialog = useAppStore((s) => s.closeAsmrDialog);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const showToast = useAppStore((s) => s.showToast);

  const [loading, setLoading] = useState(false);
  const [detail, setDetail] = useState<AsmrWorkDetail | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [preset, setPreset] = useState<'flac' | 'mp3' | 'all' | 'custom'>('flac');

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    return attachDialogLightDismissFallback(dlg);
  }, []);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (workId) {
      if (!dlg.open) {
        dlg.showModal();
        dlg.focus({ preventScroll: true });
      }
      const key = viewKey('asmr-tracks', workId);
      const cached = getViewCache<AsmrWorkDetail>(key);
      let current = true;
      const display = (res: AsmrWorkDetail) => {
        setDetail(res);
        const kind = treePresetPref.includes('MP3') ? 'mp3' : treePresetPref.includes('全部') ? 'all' : 'flac';
        const preferred = res.groups.filter((g) => kind === 'all' || g.kind === kind || g.kind === 'lrc' || g.kind === 'img');
        const defaults = preferred.length ? preferred : res.groups.filter((g) => g.default_selected);
        setSelectedIds(new Set((defaults.length ? defaults : res.groups).map((g) => g.id)));
        setPreset(kind);
      };
      if (cached) display(cached.data);
      else setDetail(null);
      setLoading(!cached);
      void loadView(key, () => api.asmrTracks(workId)).then((res) => {
        if (!current || res === cached?.data) return;
        if (!cached) {
          display(res);
          return;
        }
        setDetail(res);
        setSelectedIds((ids) => new Set(res.groups.filter((group) => ids.has(group.id)).map((group) => group.id)));
      }, (err) => {
        if (current) showToast(err instanceof Error ? err.message : `拉取 ${workId} 文件树失败`, 'error');
      }).finally(() => { if (current) setLoading(false); });
      return () => { current = false; };
    } else if (dlg.open) {
      pendingCloseEvents.current++;
      dlg.close();
    }
  }, [workId, treePresetPref, showToast]);

  const applyPreset = (kind: 'flac' | 'mp3' | 'all') => {
    setPreset(kind);
    if (!detail) return;
    const next = new Set<string>();
    for (const g of detail.groups) {
      if (kind === 'all') {
        next.add(g.id);
      } else if (kind === 'flac') {
        if (g.kind === 'flac' || g.kind === 'lrc' || g.kind === 'img') next.add(g.id);
      } else if (kind === 'mp3') {
        if (g.kind === 'mp3' || g.kind === 'lrc' || g.kind === 'img') next.add(g.id);
      }
    }
    setSelectedIds(next);
  };

  const toggleGroup = (id: string) => {
    setPreset('custom');
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectedSummary = useMemo(() => {
    if (!detail) return { bytes: 0, files: 0 };
    let bytes = 0;
    let files = 0;
    for (const g of detail.groups) {
      if (selectedIds.has(g.id)) {
        bytes += g.size_bytes;
        files += g.file_count;
      }
    }
    return { bytes, files };
  }, [detail, selectedIds]);

  const handleConfirm = async () => {
    if (!detail) return;
    const chosenGroups = detail.groups.filter((g) => selectedIds.has(g.id));
    if (chosenGroups.length === 0) {
      showToast('请至少勾选一个音频或字幕目录', 'warn');
      return;
    }
    const chosenFiles = chosenGroups.flatMap((g) => g.files);
    const labelSuffix =
      preset === 'flac' ? '[仅 FLAC + LRC]' : preset === 'mp3' ? '[轻量 MP3]' : '[自定义目录]';

    await enqueueTask({
      title: `${detail.work_id} - ${detail.title} ${labelSuffix}`,
      category: 'audio',
      subtype: 'asmr',
      provider: 'asmr_one',
      engine: 'http_tree',
      engine_badge: 'HTTP · 文件树',
      payload: {
        work_id: detail.work_id,
        files: chosenFiles,
        total_bytes: selectedSummary.bytes,
      },
      options: {
        archive_target: detail.archive_target,
        circle: detail.circle,
        cv_list: detail.cv_list,
        selected_group_kinds: chosenGroups.map((g) => g.kind),
      },
    });
    closeAsmrDialog();
  };

  return (
    <dialog
      ref={dialogRef}
      tabIndex={-1}
      className="ml-dialog"
      {...({ closedby: 'any' } as Record<string, unknown>)}
      aria-labelledby="asmrDialogTitle"
      onClose={(event) => {
        // close 事件异步派发，快速重开时仅消费上一次主动关闭的回执。
        if (pendingCloseEvents.current > 0) pendingCloseEvents.current--;
        else if (!event.currentTarget.open) closeAsmrDialog();
      }}
    >
      <div className="ml-dialog-head">
        <h2 id="asmrDialogTitle" style={{ fontSize: 15 }}>
          {workId ?? 'ASMR'} · 文件树过滤下载
        </h2>
        <button
          type="button"
          className="icon-btn-30"
          aria-label="关闭弹窗"
          onClick={() => closeAsmrDialog()}
        >
          <X />
        </button>
      </div>

      <div className="ml-dialog-body">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13.5, fontWeight: 500 }}>
              {detail?.title ?? fallbackTitle ?? '正在加载作品文件树…'}
            </div>
            {detail && (
              <div style={{ fontSize: 12, color: 'var(--ed-text-muted)', marginTop: 2 }}>
                {detail.circle}
                {detail.cv_list.length > 0 ? ` · CV: ${detail.cv_list.join(' / ')}` : ''}
                {detail.duration_text ? ` · ${detail.duration_text}` : ''}
              </div>
            )}
          </div>

          <div className="inline-switch">
            <button
              type="button"
              className="pill-btn"
              aria-pressed={preset === 'flac'}
              onClick={() => applyPreset('flac')}
            >
              仅 FLAC + LRC
            </button>
            <button
              type="button"
              className="pill-btn"
              aria-pressed={preset === 'mp3'}
              onClick={() => applyPreset('mp3')}
            >
              轻量 MP3
            </button>
            <button
              type="button"
              className="pill-btn"
              aria-pressed={preset === 'all'}
              onClick={() => applyPreset('all')}
            >
              全选含 WAV
            </button>
          </div>
        </div>

        {loading ? (
          <div className="empty-state" style={{ padding: '24px 0' }}>
            <span style={{ fontSize: 13 }}>正在从 asmr.one 解析文件树结构…</span>
          </div>
        ) : detail ? (
          <div>
            {detail.groups.map((grp, idx) => (
              <div key={grp.id} className="tree-item">
                <label>
                  <input
                    type="checkbox"
                    checked={selectedIds.has(grp.id)}
                    autoFocus={idx === 1}
                    onChange={() => toggleGroup(grp.id)}
                  />
                  <span>{grp.label}</span>
                </label>
                <span className="mono" style={{ color: 'var(--ed-text-muted)' }}>
                  {grp.size_text}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <div className="empty-state" style={{ padding: '20px 0' }}>
            <span style={{ fontSize: 13 }}>未能加载文件树，请检查网络或代理设置</span>
          </div>
        )}
      </div>

      <div className="ml-dialog-footer">
        <span className="mono" style={{ fontSize: 12.5, color: 'var(--ed-text-secondary)' }}>
          已选 {formatBytesText(selectedSummary.bytes)}（{selectedSummary.files} 文件）→{' '}
          {detail?.archive_target ?? 'Audio/ASMR/'}
        </span>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="ml-button" onClick={() => closeAsmrDialog()}>
            取消
          </button>
          <button
            type="button"
            className="ml-button primary"
            disabled={loading || !detail || selectedIds.size === 0}
            onClick={() => void handleConfirm()}
          >
            加入传输坞
          </button>
        </div>
      </div>
    </dialog>
  );
}
