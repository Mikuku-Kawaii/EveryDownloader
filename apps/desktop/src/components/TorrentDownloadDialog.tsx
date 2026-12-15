import { useCallback, useEffect, useRef, useState } from 'react';
import { ClipboardPaste, FileUp, Magnet, Trash2, X } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import type { EngineType, MediaCategory } from '@/types/api';
import {
  deriveTorrentTitle,
  extractTorrentLinks,
  isTorrentLikeText,
  readClipboardSafe,
} from '@/utils/clipboard';
import { formatBytes } from '@/utils/format';
import { torrentCategory } from '@/utils/sniff';
import { attachDialogLightDismissFallback } from '@/utils/dialogFallback';
import { Select } from './ui/Select';

interface SelectedTorrentFile {
  name: string;
  size: number;
  base64: string;
}

const MAX_TORRENT_BYTES = 20 * 1024 * 1024;

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = typeof reader.result === 'string' ? reader.result : '';
      const idx = result.indexOf(',');
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error('读取本地 .torrent 文件失败'));
    reader.readAsDataURL(file);
  });
}

export function TorrentDownloadDialog() {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const open = useAppStore((s) => s.torrentDialogOpen);
  const initialInput = useAppStore((s) => s.torrentDialogInitialInput);
  const closeTorrentDialog = useAppStore((s) => s.closeTorrentDialog);
  const settings = useAppStore((s) => s.settings);
  const activeStage = useAppStore((s) => s.activeStage);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const showToast = useAppStore((s) => s.showToast);

  const [linksText, setLinksText] = useState('');
  const [title, setTitle] = useState('');
  const [engine, setEngine] = useState<'aria2' | 'qbit'>('aria2');
  const [category, setCategory] = useState<MediaCategory>(() => torrentCategory(activeStage));
  const [torrentFile, setTorrentFile] = useState<SelectedTorrentFile | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [clipboardHint, setClipboardHint] = useState('');
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    return attachDialogLightDismissFallback(dlg);
  }, []);

  // 打开弹窗时初始化默认引擎、分类，并自动回填预置链接或剪贴板磁力/种子链接
  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open) {
      if (!dlg.open) {
        dlg.showModal();
        dlg.focus({ preventScroll: true });
      }
      setEngine(settings.bt_engine === 'qbit' ? 'qbit' : 'aria2');
      setCategory(torrentCategory(activeStage));
      setTorrentFile(null);
      setClipboardHint('');
      if (initialInput.trim()) {
        setLinksText(initialInput.trim());
        const links = extractTorrentLinks(initialInput);
        setTitle(links.length === 1 ? deriveTorrentTitle(links[0]) : '');
      } else {
        setLinksText('');
        setTitle('');
        if (useAppStore.getState().pickTorrentFile) {
          fileInputRef.current?.click();
          return;
        }
        // 静默检查剪贴板：若当前正好是磁力或 .torrent 链接，自动填入省去粘贴步骤
        void readClipboardSafe().then((clip) => {
          if (!clip) return;
          const links = extractTorrentLinks(clip);
          if (links.length > 0) {
            setLinksText(links.join('\n'));
            if (links.length === 1) {
              setTitle(deriveTorrentTitle(links[0]));
            }
            setClipboardHint(`已从剪贴板自动捕获 ${links.length} 条链接`);
          }
        });
      }
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open, initialInput, settings.bt_engine, activeStage]);

  const handleGrabClipboard = useCallback(async () => {
    const clip = await readClipboardSafe();
    if (!clip) {
      showToast('剪贴板为空或暂无可读文本', 'warn');
      return;
    }
    const links = extractTorrentLinks(clip);
    if (links.length > 0) {
      setLinksText(links.join('\n'));
      setTorrentFile(null);
      if (links.length === 1) {
        setTitle(deriveTorrentTitle(links[0]));
      } else {
        setTitle('');
      }
      setClipboardHint(`已抓取 ${links.length} 条磁力 / 种子链接`);
      showToast(`已从剪贴板填入 ${links.length} 条链接`, 'success');
      return;
    }
    if (isTorrentLikeText(clip)) {
      setLinksText(clip);
      setTitle(deriveTorrentTitle(clip));
      setClipboardHint('已从剪贴板填入链接');
      return;
    }
    showToast('剪贴板中未检测到 magnet:? 或 .torrent 链接', 'warn');
  }, [showToast]);

  const handleSelectFile = useCallback(
    async (file: File | null) => {
      if (!file) return;
      if (!file.name.toLowerCase().endsWith('.torrent')) {
        showToast('请选择 .torrent 格式的种子文件', 'warn');
        return;
      }
      if (file.size === 0) {
        showToast('所选 .torrent 文件为空', 'warn');
        return;
      }
      if (file.size > MAX_TORRENT_BYTES) {
        showToast('种子文件体积超过 20 MiB 限制', 'warn');
        return;
      }
      try {
        const base64 = await readFileAsBase64(file);
        setTorrentFile({ name: file.name, size: file.size, base64 });
        setLinksText('');
        setClipboardHint('');
        setTitle(file.name.replace(/\.torrent$/i, ''));
      } catch (err) {
        showToast(err instanceof Error ? err.message : '读取种子文件失败', 'error');
      }
    },
    [showToast],
  );

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files?.[0] ?? null;
    if (file) {
      void handleSelectFile(file);
      return;
    }
    const text = e.dataTransfer.getData('text/plain').trim();
    if (text) {
      const links = extractTorrentLinks(text);
      if (links.length > 0) {
        setLinksText(links.join('\n'));
        setTorrentFile(null);
        if (links.length === 1) setTitle(deriveTorrentTitle(links[0]));
      }
    }
  };

  const detectedLinks = extractTorrentLinks(linksText);
  const canSubmit = Boolean(torrentFile || detectedLinks.length > 0);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canSubmit) {
      showToast('请输入有效的 magnet:? / .torrent 链接，或选择本地 .torrent 文件', 'warn');
      return;
    }
    setSubmitting(true);
    const chosenEngine: EngineType = engine;
    const badge = chosenEngine === 'qbit' ? 'qBittorrent · Torrent' : 'aria2c · Torrent';
    try {
      if (torrentFile) {
        const taskTitle = title.trim() || torrentFile.name.replace(/\.torrent$/i, '') || 'Torrent 种子下载';
        const task = await enqueueTask({
          title: taskTitle,
          category,
          provider: 'torrent',
          engine: chosenEngine,
          engine_badge: badge,
          payload: {
            torrent_base64: torrentFile.base64,
            torrent_filename: torrentFile.name,
          },
          options: { source: 'manual_torrent_file' },
        });
        if (task) {
          closeTorrentDialog();
        }
        return;
      }

      let created = 0;
      for (let i = 0; i < detectedLinks.length; i++) {
        const link = detectedLinks[i];
        const isMagnet = /^magnet:\?/i.test(link);
        const taskTitle =
          detectedLinks.length === 1 && title.trim()
            ? title.trim()
            : deriveTorrentTitle(link, detectedLinks.length > 1 ? i : undefined);
        const task = await enqueueTask({
          title: taskTitle,
          category,
          provider: isMagnet ? 'magnet' : 'torrent',
          engine: chosenEngine,
          engine_badge: isMagnet
            ? chosenEngine === 'qbit'
              ? 'qBittorrent · Magnet'
              : 'aria2c · Magnet'
            : badge,
          payload: isMagnet ? { magnet: link } : { torrent_url: link },
          options: { source: 'manual_torrent' },
        });
        if (task) created++;
      }
      if (created > 0) {
        if (detectedLinks.length > 1) {
          showToast(`已批量加入 ${created} 条 Torrent / 磁力任务`, 'success');
        }
        closeTorrentDialog();
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      tabIndex={-1}
      className="ml-dialog"
      style={{ inlineSize: 'min(38rem, calc(100% - 2rem))' }}
      {...({ closedby: 'any' } as Record<string, unknown>)}
      aria-labelledby="torrentDialogTitle"
      onClose={closeTorrentDialog}
    >
      <div className="ml-dialog-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Magnet style={{ width: 16, height: 16, color: 'var(--ed-accent)' }} />
          <h2 id="torrentDialogTitle" style={{ fontSize: 15 }}>
            新建 Torrent / 磁力下载
          </h2>
        </div>
        <button type="button" className="icon-btn-30" aria-label="关闭" onClick={closeTorrentDialog}>
          <X />
        </button>
      </div>

      <form onSubmit={(e) => void handleSubmit(e)}>
        <div className="ml-dialog-body">
          <div className="ml-field">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <span>磁力链接（magnet:?）或 .torrent 链接（支持多行批量）</span>
              <button
                type="button"
                className="ml-button sm ghost"
                onClick={() => void handleGrabClipboard()}
              >
                <ClipboardPaste />
                <span>抓取剪贴板</span>
              </button>
            </div>
            <textarea
              rows={4}
              value={linksText}
              onChange={(e) => {
                const next = e.target.value;
                setLinksText(next);
                setClipboardHint('');
                if (next.trim()) setTorrentFile(null);
                const links = extractTorrentLinks(next);
                if (links.length === 1 && !title.trim()) {
                  setTitle(deriveTorrentTitle(links[0]));
                }
              }}
              placeholder="粘贴磁力链接或种子下载地址，每行一条"
              style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }}
            />
            {(clipboardHint || detectedLinks.length > 0) && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 11.5, color: 'var(--ed-text-secondary)' }}>
                {clipboardHint && <span className="badge dot info">{clipboardHint}</span>}
                {detectedLinks.length > 0 && (
                  <span>已识别 {detectedLinks.length} 条有效链接</span>
                )}
              </div>
            )}
          </div>

          <div
            className={`torrent-dropzone${dragOver ? ' is-dragover' : ''}${torrentFile ? ' has-file' : ''}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".torrent,application/x-bittorrent"
              hidden
              onChange={(e) => {
                const file = e.target.files?.[0] ?? null;
                void handleSelectFile(file);
                e.target.value = '';
              }}
            />
            {torrentFile ? (
              <div className="torrent-file-picked" onClick={(e) => e.stopPropagation()}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                  <FileUp style={{ width: 16, height: 16, color: 'var(--ed-accent)', flexShrink: 0 }} />
                  <strong style={{ fontSize: 12.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {torrentFile.name}
                  </strong>
                  <span className="badge mono">{formatBytes(torrentFile.size)}</span>
                </div>
                <button
                  type="button"
                  className="icon-btn-30"
                  title="移除种子文件"
                  aria-label="移除种子文件"
                  onClick={() => setTorrentFile(null)}
                >
                  <Trash2 />
                </button>
              </div>
            ) : (
              <div className="torrent-dropzone-empty">
                <FileUp style={{ width: 17, height: 17, color: 'var(--ed-text-muted)' }} />
                <span>拖拽本地 .torrent 种子文件到此处，或点击浏览选择</span>
              </div>
            )}
          </div>

          <label className="ml-field">
            <span>任务名称（留空则自动从磁力或种子文件名提取）</span>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              disabled={detectedLinks.length > 1}
              placeholder={detectedLinks.length > 1 ? '批量任务将自动为每条链接独立命名' : '自动识别'}
            />
          </label>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <div className="ml-field">
              <label htmlFor="torrent-engine">下载引擎</label>
              <Select
                id="torrent-engine" ariaLabel="下载引擎" value={engine}
                onChange={(value) => setEngine(value as 'aria2' | 'qbit')}
                options={[
                  { value: 'aria2', label: 'aria2c（内置 / RPC）' },
                  { value: 'qbit', label: 'qBittorrent WebUI' },
                ]}
              />
            </div>

            <div className="ml-field">
              <label htmlFor="torrent-category">归档目录分类</label>
              <Select
                id="torrent-category" ariaLabel="归档目录分类" value={category}
                onChange={(value) => setCategory(value as MediaCategory)}
                options={[
                  { value: 'anime', label: '动画（Anime）' },
                  { value: 'movie', label: '影视（Movies）' },
                  { value: 'audio', label: '音频（Audio）' },
                ]}
              />
            </div>
          </div>
        </div>

        <div className="ml-dialog-footer">
          <button type="button" className="ml-button" onClick={closeTorrentDialog}>
            取消
          </button>
          <button type="submit" className="ml-button primary" disabled={submitting || !canSubmit}>
            <Magnet />
            <span>
              {submitting
                ? '正在提交…'
                : torrentFile
                  ? '上传种子并开始下载'
                  : detectedLinks.length > 1
                    ? `批量开始下载（${detectedLinks.length}）`
                    : '开始下载'}
            </span>
          </button>
        </div>
      </form>
    </dialog>
  );
}
