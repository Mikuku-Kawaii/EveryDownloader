import '@/styles/converter.css';
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { Clapperboard, FolderOpen, ListPlus, Plus, Sparkles, Trash2, Upload, X } from 'lucide-react';
import { api, listenDesktopEvent } from '@/api/client';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { EmptyState } from '@/components/ui/EmptyState';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { ProgressBar } from '@/components/ui/ProgressBar';
import { Select } from '@/components/ui/Select';
import { Segments } from '@/components/ui/Segments';
import { useAppStore } from '@/store/useAppStore';
import type { ConvertPreset, ConvertPresetsResponse, MediaProbeResult } from '@/types/api';
import { formatBytes } from '@/utils/format';

interface QueuedMediaItem {
  path: string;
  filename: string;
  probing: boolean;
  probe?: MediaProbeResult;
  error?: string;
}

const fallbackPresets: ConvertPreset[] = [
  {
    id: 'ae_mp4',
    name: 'AE / PR 剪辑兼容 MP4',
    subtitle: 'H.264 + AAC + yuv420p + 恒定帧率 CFR',
    container: 'mp4',
    video_codec: 'H.264',
    audio_codec: 'AAC 256k',
    audio_only: false,
    recommended: true,
    suffix: '_ae',
  },
  {
    id: 'ae_prores',
    name: 'AE / PR 中间帧 MOV',
    subtitle: 'Apple ProRes 422 LT + PCM 无损音频',
    container: 'mov',
    video_codec: 'ProRes 422 LT',
    audio_codec: 'PCM 16-bit',
    audio_only: false,
    recommended: false,
    suffix: '_prores',
  },
  {
    id: 'smart_mp4',
    name: '极速智能兼容 MP4',
    subtitle: '已是 H.264 则零损直拷，仅修复音频或非兼容编码',
    container: 'mp4',
    video_codec: '智能直拷 / H.264',
    audio_codec: 'AAC 256k',
    audio_only: false,
    recommended: false,
    suffix: '_compat',
  },
  {
    id: 'web_mp4',
    name: '通用分享 MP4',
    subtitle: 'H.264 + AAC 192k，兼顾画质与体积',
    container: 'mp4',
    video_codec: 'H.264',
    audio_codec: 'AAC 192k',
    audio_only: false,
    recommended: false,
    suffix: '_web',
  },
  {
    id: 'audio_wav',
    name: '剪辑无损 WAV',
    subtitle: '提取或转换为 48kHz 16-bit PCM 音轨',
    container: 'wav',
    video_codec: '仅音频',
    audio_codec: 'PCM 16-bit',
    audio_only: true,
    recommended: false,
    suffix: '_pcm',
  },
  {
    id: 'audio_flac',
    name: '无损 / 通用音频导出',
    subtitle: '默认无损 FLAC，可在高级选项切换 MP3 / M4A / Opus',
    container: 'flac',
    video_codec: '仅音频',
    audio_codec: 'FLAC',
    audio_only: true,
    recommended: false,
    suffix: '_audio',
  },
];

const hwNames: Record<string, string> = {
  auto: '自动（硬件优先，失败回退 CPU）',
  cpu: 'CPU 软件编码 (libx264)',
  h264_nvenc: 'NVIDIA NVENC',
  h264_qsv: 'Intel QSV',
  h264_amf: 'AMD AMF',
};

const statusLabels: Record<string, string> = {
  queued: '排队中',
  resolving: '准备中',
  downloading: '转换中',
  paused: '已暂停',
  postprocessing: '整理输出',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

function basename(path: string): string {
  const parts = path.split(/[\\/]/);
  return parts[parts.length - 1] || path;
}

/** 将 file:// URI 还原为本地文件路径（兼容 Windows 盘符与 percent-encoding）。 */
function fileUriToPath(uri: string): string | null {
  const trimmed = uri.trim();
  if (!/^file:\/\//i.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    let pathname = decodeURIComponent(parsed.pathname);
    if (parsed.host && parsed.host.toLowerCase() !== 'localhost') {
      return `\\\\${parsed.host}${pathname.replace(/\//g, '\\')}`;
    }
    if (/^\/[a-zA-Z]:/.test(pathname)) {
      pathname = pathname.slice(1).replace(/\//g, '\\');
    }
    return pathname || null;
  } catch {
    return null;
  }
}

/** 从 HTML5 drop DataTransfer 中尽可能提取本地文件路径。 */
function extractHtml5DroppedPaths(dt: DataTransfer): { paths: string[]; hadFilesWithoutPath: boolean } {
  const paths: string[] = [];
  let hadFilesWithoutPath = false;
  const files = Array.from(dt.files ?? []);
  for (const file of files) {
    const rawPath = (file as File & { path?: string }).path;
    if (typeof rawPath === 'string' && rawPath.trim()) {
      paths.push(rawPath.trim());
    } else {
      hadFilesWithoutPath = true;
    }
  }
  const uriList = dt.getData('text/uri-list');
  if (uriList) {
    for (const line of uriList.split(/\r?\n/)) {
      const cleaned = line.trim();
      if (!cleaned || cleaned.startsWith('#')) continue;
      const converted = fileUriToPath(cleaned);
      if (converted) paths.push(converted);
    }
  }
  return { paths: Array.from(new Set(paths)), hadFilesWithoutPath };
}

/** 媒体格式转换工作台（支持本地文件与已完成下载导入、AE/PR 兼容性体检与实时批量转码）。 */
export function ConverterStage({ active = true }: { active?: boolean }) {
  const backendOnline = useAppStore((s) => s.backendOnline);
  const tasks = useAppStore((s) => s.tasks);
  const pendingPaths = useAppStore((s) => s.pendingConvertPaths);
  const consumePending = useAppStore((s) => s.consumePendingConvertPaths);
  const pickFiles = useAppStore((s) => s.systemPickFiles);
  const pickDir = useAppStore((s) => s.systemPick);
  const systemOpen = useAppStore((s) => s.systemOpen);
  const openSettings = useAppStore((s) => s.openSettings);
  const deleteTask = useAppStore((s) => s.deleteTask);
  const showToast = useAppStore((s) => s.showToast);

  const [capabilities, setCapabilities] = useState<ConvertPresetsResponse | null>(null);
  const [queue, setQueue] = useState<QueuedMediaItem[]>([]);
  const queuePathsRef = useRef<Set<string>>(new Set());
  const [preset, setPreset] = useState('ae_mp4');
  const [hwAccel, setHwAccel] = useState<'auto' | 'cpu' | 'h264_nvenc' | 'h264_qsv' | 'h264_amf'>('auto');
  const [fps, setFps] = useState<'' | '24' | '30' | '60'>('');
  const [quality, setQuality] = useState<'high' | 'balanced' | 'compact'>('high');
  const [resolution, setResolution] = useState<'original' | '1080p' | '720p'>('original');
  const [audioFormat, setAudioFormat] = useState<'flac' | 'mp3' | 'm4a' | 'opus' | 'wav'>('flac');
  const [sameDir, setSameDir] = useState(true);
  const [outputDir, setOutputDir] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const [importOpen, setImportOpen] = useState(false);
  const [importSelected, setImportSelected] = useState<Set<string>>(new Set());
  const [dragging, setDragging] = useState(false);
  const [dragCount, setDragCount] = useState<number | null>(null);
  const dragDepthRef = useRef(0);

  const presets = capabilities?.presets.length ? capabilities.presets : fallbackPresets;
  const activePreset = presets.find((item) => item.id === preset) || presets[0];

  useEffect(() => {
    if (!active || !backendOnline) return;
    let alive = true;
    void api
      .convertPresets()
      .then((res) => {
        if (alive) setCapabilities(res);
      })
      .catch(() => {
        // 离线或旧后端保持静态预设占位，由提示横幅告知。
      });
    return () => {
      alive = false;
    };
  }, [active, backendOnline]);

  const addPaths = useCallback((rawPaths: string[]) => {
    const unique = Array.from(new Set(rawPaths.map((p) => p.trim()).filter(Boolean)));
    const toProbe = unique.filter((p) => !queuePathsRef.current.has(p));
    const duplicates = unique.length - toProbe.length;
    if (!toProbe.length) return { added: 0, duplicates };
    for (const path of toProbe) queuePathsRef.current.add(path);
    setQueue((prev) => [
      ...prev,
      ...toProbe.map((path) => ({ path, filename: basename(path), probing: true })),
    ]);

    for (const path of toProbe) {
      void api
        .probeMedia(path)
        .then((probe) => {
          setQueue((prev) =>
            prev.map((item) => (item.path === path ? { ...item, probing: false, probe, error: undefined } : item)),
          );
        })
        .catch((err: unknown) => {
          const msg = err instanceof Error ? err.message : '编码探测失败';
          setQueue((prev) =>
            prev.map((item) => (item.path === path ? { ...item, probing: false, error: msg } : item)),
          );
        });
    }
    return { added: toProbe.length, duplicates };
  }, []);

  const handleDroppedPaths = useCallback(
    (paths: string[], ignored = 0) => {
      const { added, duplicates } = addPaths(paths);
      const skipped = duplicates + Math.max(0, ignored);
      if (added > 0 && skipped > 0) {
        showToast(`已拖入 ${added} 个媒体文件（跳过 ${skipped} 个重复或不支持项）`, 'success');
      } else if (added > 0) {
        showToast(`已拖入 ${added} 个媒体文件`, 'success');
      } else if (duplicates > 0) {
        showToast('拖入的文件已在待转换列表中', 'info');
      } else {
        showToast('未检测到可转换的本地音视频文件', 'warn');
      }
    },
    [addPaths, showToast],
  );

  useEffect(() => {
    if (!active) {
      setDragging(false);
      setDragCount(null);
      dragDepthRef.current = 0;
      return;
    }
    const stopEnter = listenDesktopEvent('desktop://file-drag-enter', (payload) => {
      const count =
        payload && typeof payload === 'object' && 'count' in payload && typeof (payload as { count?: unknown }).count === 'number'
          ? (payload as { count: number }).count
          : null;
      setDragging(true);
      setDragCount(count);
    });
    const stopLeave = listenDesktopEvent('desktop://file-drag-leave', () => {
      setDragging(false);
      setDragCount(null);
      dragDepthRef.current = 0;
    });
    const stopDrop = listenDesktopEvent('desktop://file-drop', (payload) => {
      setDragging(false);
      setDragCount(null);
      dragDepthRef.current = 0;
      const data = payload as { paths?: unknown; ignored?: unknown } | null;
      const paths = Array.isArray(data?.paths)
        ? data.paths.filter((p): p is string => typeof p === 'string')
        : [];
      const ignored = typeof data?.ignored === 'number' ? data.ignored : 0;
      handleDroppedPaths(paths, ignored);
    });
    return () => {
      stopEnter();
      stopLeave();
      stopDrop();
      setDragging(false);
      setDragCount(null);
      dragDepthRef.current = 0;
    };
  }, [active, handleDroppedPaths]);

  const onHtmlDragEnter = (event: DragEvent<HTMLDivElement>) => {
    if (!event.dataTransfer?.types?.includes('Files') && !event.dataTransfer?.types?.includes('text/uri-list')) return;
    event.preventDefault();
    dragDepthRef.current += 1;
    setDragging(true);
    setDragCount(event.dataTransfer.items?.length || null);
  };

  const onHtmlDragOver = (event: DragEvent<HTMLDivElement>) => {
    if (!event.dataTransfer?.types?.includes('Files') && !event.dataTransfer?.types?.includes('text/uri-list')) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
  };

  const onHtmlDragLeave = (event: DragEvent<HTMLDivElement>) => {
    if (!dragging && dragDepthRef.current === 0) return;
    event.preventDefault();
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) {
      setDragging(false);
      setDragCount(null);
    }
  };

  const onHtmlDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    dragDepthRef.current = 0;
    setDragging(false);
    setDragCount(null);
    const { paths, hadFilesWithoutPath } = extractHtml5DroppedPaths(event.dataTransfer);
    if (paths.length) {
      handleDroppedPaths(paths, 0);
    } else if (hadFilesWithoutPath) {
      showToast('浏览器预览模式无法读取本地完整路径，请在桌面端直接拖入或点击「添加本地文件」', 'info');
    }
  };

  useEffect(() => {
    if (!active || !pendingPaths.length) return;
    const paths = consumePending();
    if (paths.length) addPaths(paths);
  }, [active, pendingPaths, consumePending, addPaths]);

  const completedSources = useMemo(
    () => tasks.filter((t) => t.status === 'completed' && Boolean(t.save_path) && t.category !== 'convert'),
    [tasks],
  );
  const convertTasks = useMemo(() => tasks.filter((t) => t.category === 'convert'), [tasks]);

  const pickLocalFiles = async () => {
    const selected = await pickFiles({ title: '选择要转换的视频或音频文件' });
    if (selected.length) addPaths(selected);
  };

  const openImportModal = () => {
    setImportSelected(new Set(completedSources.slice(0, 5).map((t) => t.save_path!).filter(Boolean)));
    setImportOpen(true);
  };

  const submitConvert = async () => {
    if (!queue.length) return;
    setSubmitting(true);
    try {
      const res = await api.createConvertTasks({
        items: queue.map((item) => ({
          source_path: item.path,
          title: `${item.filename.replace(/\.[^.]+$/, '')} [${activePreset.name}]`,
        })),
        preset: activePreset.id,
        hw_accel: hwAccel,
        fps: fps ? (Number(fps) as 24 | 30 | 60) : null,
        quality,
        resolution,
        audio_format: activePreset.id === 'audio_flac' ? audioFormat : null,
        same_dir: sameDir,
        output_dir: !sameDir && outputDir.trim() ? outputDir.trim() : null,
      });
      showToast(`已加入 ${res.count} 项格式转换任务`, 'success');
      queuePathsRef.current.clear();
      setQueue([]);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '创建格式转换任务失败', 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const ffmpegReady = capabilities ? capabilities.ffmpeg_available : true;

  return (
    <div
      className={'workbench' + (dragging ? ' is-file-dragging' : '')}
      onDragEnter={onHtmlDragEnter}
      onDragOver={onHtmlDragOver}
      onDragLeave={onHtmlDragLeave}
      onDrop={onHtmlDrop}
    >
      <div className="stage-toolbar line wrap">
        <strong>格式转换工作台</strong>
        {capabilities && (
          <span className={'badge ' + (capabilities.ffmpeg_available ? 'success' : 'warn')}>
            {capabilities.ffmpeg_available ? 'FFmpeg 就绪' : '未检测到 FFmpeg'}
          </span>
        )}
        {capabilities?.hw_encoders.map((enc) => (
          <span key={enc} className="badge info">
            {enc.replace('h264_', '').toUpperCase()} 加速
          </span>
        ))}
        <button type="button" className="ml-button sm primary push" onClick={() => void pickLocalFiles()}>
          <Plus />
          添加本地文件
        </button>
        <button
          type="button"
          className="ml-button sm"
          disabled={!completedSources.length}
          onClick={openImportModal}
        >
          <ListPlus />
          导入已完成下载
        </button>
        <button
          type="button"
          className="ml-button sm ghost"
          disabled={!queue.length}
          onClick={() => {
            queuePathsRef.current.clear();
            setQueue([]);
          }}
        >
          <Trash2 />
          清空待转列表
        </button>
      </div>

      <div className="work-body stack">
        {capabilities && !capabilities.ffmpeg_available && (
          <InlineAlert
            level="warn"
            actions={[{ label: '去配置 FFmpeg', onClick: () => openSettings('engines') }]}
          >
            格式转换依赖 FFmpeg，请前往「引擎与来源健康」一键下载或导入本机 ffmpeg.exe。
          </InlineAlert>
        )}

        <div className="converter-grid">
          <div className="stack">
            <section className={'ed-card converter-queue stack' + (dragging ? ' is-dragging' : '')}>
              <div className="line">
                <h2 className="grow">待转换媒体（{queue.length}）</h2>
                <small>支持直接拖入文件或文件夹</small>
              </div>

              {dragging && (
                <div className="converter-drop-overlay" role="status" aria-live="polite">
                  <span className="converter-drop-badge" aria-hidden="true">
                    <Upload size={22} />
                  </span>
                  <strong>
                    {dragCount && dragCount > 0
                      ? `松开鼠标，将 ${dragCount} 个项目加入待转换列表`
                      : '松开鼠标，将本地音视频文件加入待转换列表'}
                  </strong>
                  <small>自动展开文件夹内的音视频并检测 AE / PR 兼容性</small>
                </div>
              )}

              {!queue.length ? (
                <div className="converter-dropzone">
                  <EmptyState
                    icon={Upload}
                    title="拖入视频或音频文件，或点击选择"
                    description="支持直接从资源管理器拖入 MP4 / MKV / WebM / MOV / FLAC / WAV 文件或文件夹；自动识别 YouTube AV1、Opus 音轨与可变帧率（VFR）等 AE 不兼容问题。"
                    action={{ label: '添加本地媒体文件', onClick: () => void pickLocalFiles() }}
                  />
                </div>
              ) : (
                <div className="converter-file-list">
                  {queue.map((item) => {
                    const p = item.probe;
                    return (
                      <article className="converter-file-row" key={item.path}>
                        <div className="converter-file-head">
                          <strong className="ellipsis grow" title={item.path}>
                            {item.filename}
                          </strong>
                          {item.probing ? (
                            <span className="badge neutral">正在探测…</span>
                          ) : item.error ? (
                            <span className="badge danger">探测失败</span>
                          ) : p?.ae_compatible ? (
                            <span className="badge success">AE 可直接导入</span>
                          ) : (
                            <span className="badge warn">AE 需转码</span>
                          )}
                          <button
                            type="button"
                            className="icon-btn-30"
                            aria-label={`移除 ${item.filename}`}
                            onClick={() => {
                              queuePathsRef.current.delete(item.path);
                              setQueue((prev) => prev.filter((row) => row.path !== item.path));
                            }}
                          >
                            <X />
                          </button>
                        </div>

                        {p && (
                          <div className="converter-specs">
                            {p.container && <span className="converter-spec-pill">{p.container.toUpperCase()}</span>}
                            <span className="converter-spec-pill numeric">{formatBytes(p.size_bytes)}</span>
                            {p.duration_text && <span className="converter-spec-pill numeric">{p.duration_text}</span>}
                            {p.width && p.height && (
                              <span className="converter-spec-pill numeric">
                                {p.width}×{p.height}
                              </span>
                            )}
                            {p.video_codec && <span className="converter-spec-pill">视频 {p.video_codec.toUpperCase()}</span>}
                            {p.fps_text && <span className="converter-spec-pill numeric">{p.fps_text}</span>}
                            {p.audio_codec && <span className="converter-spec-pill">音频 {p.audio_codec.toUpperCase()}</span>}
                          </div>
                        )}

                        {item.error && <small className="settings-error">{item.error}</small>}

                        {p && !p.ae_compatible && !!p.ae_issues.length && (
                          <div className="converter-issues">
                            <span>{p.ae_issues.join('；')}</span>
                            {p.recommended_preset !== preset && (
                              <button
                                type="button"
                                className="ml-button sm ghost"
                                onClick={() => setPreset(p.recommended_preset)}
                              >
                                <Sparkles />
                                应用推荐预设
                              </button>
                            )}
                          </div>
                        )}
                      </article>
                    );
                  })}
                  <button
                    type="button"
                    className="converter-drop-strip"
                    onClick={() => void pickLocalFiles()}
                  >
                    <Upload size={14} />
                    <span>继续拖入音视频文件或文件夹，或点击添加更多</span>
                  </button>
                </div>
              )}
            </section>

            {!!convertTasks.length && (
              <section className="ed-card converter-tasks stack-sm">
                <div className="line">
                  <h3 className="grow">转换队列与记录（{convertTasks.length}）</h3>
                  <button
                    type="button"
                    className="ml-button sm ghost"
                    onClick={() => useAppStore.getState().setActiveStage('transfers')}
                  >
                    在传输中心查看
                  </button>
                </div>
                {convertTasks.slice(0, 6).map((task) => (
                  <div className="converter-task-row" key={task.id}>
                    <div className="task-line">
                      <span className="badge" title={task.engine_badge}>{task.engine_badge}</span>
                      <strong className="ellipsis grow" title={task.title}>
                        {task.title}
                      </strong>
                      <small className="numeric">
                        {statusLabels[task.status] || task.status} · {+task.progress.toFixed(1)}%
                      </small>
                      <div className="task-actions">
                        {task.save_path && (
                          <button
                            type="button"
                            className="icon-btn-30"
                            title="打开输出目录"
                            aria-label={`打开 ${task.title} 输出目录`}
                            onClick={() => void systemOpen('path', task.save_path!)}
                          >
                            <FolderOpen />
                          </button>
                        )}
                        <button
                          type="button"
                          className="icon-btn-30"
                          title="移除任务"
                          aria-label={`移除 ${task.title}`}
                          onClick={() => void deleteTask(task.id)}
                        >
                          <Trash2 />
                        </button>
                      </div>
                    </div>
                    <ProgressBar value={task.progress} />
                    {task.detail_text && <small className="settings-hint ellipsis" title={task.detail_text}>{task.detail_text}</small>}
                    {task.status === 'failed' && task.error_message && (
                      <small className="settings-error">{task.error_message}</small>
                    )}
                  </div>
                ))}
              </section>
            )}
          </div>

          <section className="ed-card stream-spec">
            <div className="stack">
              <div className="line">
                <h2 className="grow">转换预设与输出参数</h2>
                <small>{activePreset.container.toUpperCase()}</small>
              </div>

              <div className="quality-grid">
                {presets.map((item) => (
                  <label key={item.id} className="choice">
                    <span className="stack-sm grow">
                      <span className="line wrap" style={{ gap: 6 }}>
                        <strong>{item.name}</strong>
                        {item.recommended && <span className="badge success">推荐</span>}
                      </span>
                      <small>{item.subtitle}</small>
                    </span>
                    <input
                      type="radio"
                      name="convert-preset"
                      checked={item.id === activePreset.id}
                      onChange={() => setPreset(item.id)}
                    />
                  </label>
                ))}
              </div>

              <div className="stack-sm">
                <label className="switch-line">
                  保存到原文件同目录（自动加后缀防覆盖）
                  <input
                    type="checkbox"
                    role="switch"
                    checked={sameDir}
                    onChange={(e) => setSameDir(e.target.checked)}
                  />
                </label>
                {!sameDir && (
                  <div className="line">
                    <input
                      className="grow"
                      value={outputDir}
                      onChange={(e) => setOutputDir(e.target.value)}
                      placeholder="留空则输出至 下载根目录/Converted"
                      aria-label="自定义输出目录"
                    />
                    <button
                      type="button"
                      className="ml-button sm"
                      onClick={() => {
                        void pickDir({ mode: 'directory', title: '选择转换输出目录', initialDir: outputDir || undefined }).then(
                          (chosen) => {
                            if (chosen) setOutputDir(chosen);
                          },
                        );
                      }}
                    >
                      <FolderOpen />
                      选择目录
                    </button>
                  </div>
                )}
              </div>

              <details className="converter-advanced">
                <summary>高级编码选项</summary>
                <div className="stack-sm">
                  <div className="converter-param-grid">
                    <div className="ml-field">
                      <label htmlFor="conv-hw">硬件编码加速</label>
                      <Select
                        id="conv-hw"
                        ariaLabel="硬件编码加速"
                        value={hwAccel}
                        onChange={(v) => setHwAccel(v as typeof hwAccel)}
                        options={Object.entries(hwNames).map(([value, label]) => ({ value, label }))}
                      />
                    </div>
                    <div className="ml-field">
                      <label htmlFor="conv-fps">目标帧率（恒定帧率 CFR）</label>
                      <Select
                        id="conv-fps"
                        ariaLabel="目标帧率"
                        value={fps}
                        onChange={(v) => setFps(v as typeof fps)}
                        options={[
                          { value: '', label: '保持原帧率 (CFR)' },
                          { value: '24', label: '24 fps' },
                          { value: '30', label: '30 fps' },
                          { value: '60', label: '60 fps' },
                        ]}
                      />
                    </div>
                    <div className="ml-field">
                      <label htmlFor="conv-res">分辨率缩放</label>
                      <Select
                        id="conv-res"
                        ariaLabel="分辨率缩放"
                        value={resolution}
                        onChange={(v) => setResolution(v as typeof resolution)}
                        options={[
                          { value: 'original', label: '保持原分辨率' },
                          { value: '1080p', label: '限制最高 1080P' },
                          { value: '720p', label: '限制最高 720P' },
                        ]}
                      />
                    </div>
                    {activePreset.id === 'audio_flac' && (
                      <div className="ml-field">
                        <label htmlFor="conv-audio-fmt">音频导出格式</label>
                        <Select
                          id="conv-audio-fmt"
                          ariaLabel="音频导出格式"
                          value={audioFormat}
                          onChange={(v) => setAudioFormat(v as typeof audioFormat)}
                          options={[
                            { value: 'flac', label: 'FLAC (无损)' },
                            { value: 'mp3', label: 'MP3 (320k)' },
                            { value: 'm4a', label: 'M4A (AAC 256k)' },
                            { value: 'opus', label: 'Opus (192k)' },
                            { value: 'wav', label: 'WAV (PCM 48kHz)' },
                          ]}
                        />
                      </div>
                    )}
                  </div>
                  <div className="line wrap">
                    <span className="grow" style={{ fontSize: 12, color: 'var(--sub)' }}>
                      画质档位
                    </span>
                    <Segments variant="pills" ariaLabel="画质档位">
                      {(
                        [
                          ['high', '高画质'],
                          ['balanced', '均衡'],
                          ['compact', '小体积'],
                        ] as const
                      ).map(([val, text]) => (
                        <button key={val} type="button" aria-pressed={quality === val} onClick={() => setQuality(val)}>
                          {text}
                        </button>
                      ))}
                    </Segments>
                  </div>
                </div>
              </details>
            </div>

            <footer className="stack">
              <div className="line">
                <span className="grow">已选 {queue.length} 项 · 目标 {activePreset.name}</span>
              </div>
              <button
                type="button"
                className="ml-button primary"
                disabled={!queue.length || !ffmpegReady || submitting}
                onClick={() => void submitConvert()}
              >
                <Clapperboard />
                {submitting ? '正在提交转换…' : !ffmpegReady ? '请先在设置安装 FFmpeg' : `开始转换（${queue.length} 项）`}
              </button>
            </footer>
          </section>
        </div>
      </div>

      <ConfirmDialog
        open={importOpen}
        title="从已完成下载任务导入"
        description="勾选需要转换的视频或音频任务，将自动带入工作台并检测 AE / PR 兼容性。"
        confirmLabel={`导入所选（${importSelected.size}）`}
        tone="primary"
        onCancel={() => setImportOpen(false)}
        onConfirm={() => {
          const paths = Array.from(importSelected);
          setImportOpen(false);
          if (paths.length) addPaths(paths);
        }}
      >
        <div className="converter-import-list">
          {completedSources.map((task) => {
            const path = task.save_path!;
            const checked = importSelected.has(path);
            return (
              <label key={task.id} className="converter-import-item">
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => {
                    const next = new Set(importSelected);
                    if (next.has(path)) next.delete(path);
                    else next.add(path);
                    setImportSelected(next);
                  }}
                />
                <span className="stack-xs grow" style={{ minWidth: 0 }}>
                  <strong className="ellipsis" title={task.title}>{task.title}</strong>
                  <small className="ellipsis settings-hint" title={path}>{path}</small>
                </span>
              </label>
            );
          })}
        </div>
      </ConfirmDialog>
    </div>
  );
}
