import { useEffect, useRef } from 'react';
import { ChevronUp, FolderOpen, Pause, Play, RotateCcw, Trash2 } from 'lucide-react';
import { openPathInExplorer } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { DownloadTask } from '@/types/api';

function statusBadgeClass(status: DownloadTask['status']): string {
  switch (status) {
    case 'completed':
      return 'success';
    case 'postprocessing':
    case 'paused':
      return 'warn';
    case 'failed':
    case 'cancelled':
      return 'danger';
    default:
      return 'info';
  }
}

function statusRightText(task: DownloadTask): string {
  const pct = `${Math.round(task.progress)}%`;
  switch (task.status) {
    case 'completed':
      return '已完成 · 100%';
    case 'paused':
      return `已暂停 · ${pct}`;
    case 'failed':
      return '下载异常';
    case 'postprocessing':
      return `后处理中 · ${pct}`;
    case 'resolving':
      return '正在解析…';
    case 'queued':
      return '排队中';
    default:
      if (task.files_total != null && task.files_total > 1) {
        return `${task.speed_text} · ${task.files_done}/${task.files_total} 文件`;
      }
      return `${task.speed_text} · ${pct}`;
  }
}

function BenchoProgressBar({
  progress,
  status,
  height = 7,
}: {
  progress: number;
  status: DownloadTask['status'];
  height?: number;
}) {
  const clamped = Math.max(0, Math.min(100, progress));
  const fullCount = Math.floor(clamped / 10);
  const hasPartial = clamped % 10 > 0 && fullCount < 10;

  return (
    <div className="bencho-segments" style={{ height }} aria-label={`进度 ${Math.round(clamped)}%`}>
      {Array.from({ length: 10 }).map((_, idx) => {
        let cls = 'bencho-seg';
        if (status === 'failed') {
          if (idx <= fullCount) cls += ' failed';
        } else if (status === 'paused') {
          if (idx < fullCount || (idx === fullCount && hasPartial)) cls += ' paused';
        } else if (idx < fullCount) {
          cls += ' filled';
        } else if (idx === fullCount && hasPartial) {
          cls += ' partial';
        }
        return <div key={idx} className={cls} />;
      })}
    </div>
  );
}

export function TransferDock() {
  const dockRef = useRef<HTMLElement>(null);
  const tasks = useAppStore((s) => s.tasks);
  const summary = useAppStore((s) => s.taskSummary);
  const expanded = useAppStore((s) => s.dockExpanded);
  const setDockExpanded = useAppStore((s) => s.setDockExpanded);
  const pauseTask = useAppStore((s) => s.pauseTask);
  const resumeTask = useAppStore((s) => s.resumeTask);
  const retryTask = useAppStore((s) => s.retryTask);
  const deleteTask = useAppStore((s) => s.deleteTask);
  const pauseAllTasks = useAppStore((s) => s.pauseAllTasks);
  const resumeAllTasks = useAppStore((s) => s.resumeAllTasks);
  const clearCompletedTasks = useAppStore((s) => s.clearCompletedTasks);
  const showToast = useAppStore((s) => s.showToast);

  // 点击外部画布或按 Esc 自动收起传输坞
  useEffect(() => {
    if (!expanded) return;
    const onPointerDown = (e: PointerEvent) => {
      if (dockRef.current && !dockRef.current.contains(e.target as Node)) {
        setDockExpanded(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setDockExpanded(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [expanded, setDockExpanded]);

  const leadTask =
    tasks.find((t) => ['downloading', 'postprocessing', 'resolving', 'queued'].includes(t.status)) ??
    tasks[0] ??
    null;

  const hasCompleted = tasks.some((t) => t.status === 'completed' || t.status === 'cancelled');

  const handleOpenFolder = async (savePath: string | null) => {
    if (!savePath) return;
    const opened = await openPathInExplorer(savePath);
    if (!opened) {
      try {
        await navigator.clipboard.writeText(savePath);
        showToast(`已复制归档路径：${savePath}`);
      } catch {
        showToast(`归档路径：${savePath}`);
      }
    }
  };

  const toggle = () => setDockExpanded(!expanded);

  return (
    <div className="transfer-dock-wrap">
      <section
        ref={dockRef}
        className={`transfer-dock ${expanded ? 'expanded' : ''}`}
        aria-label="底部传输坞与下载队列"
      >
        <div className="dock-sheet">
          <div className="dock-sheet-inner">
            <div className="dock-sheet-head">
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <strong style={{ fontSize: 13 }}>全部传输任务</strong>
                <span className="badge mono">
                  {summary.active_count} 项进行中 · 共 {tasks.length} 项 · 磁盘剩余 {summary.free_disk_text}
                </span>
              </div>
              <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="ml-button sm ghost"
                  onClick={() => void clearCompletedTasks()}
                  disabled={!hasCompleted}
                >
                  清理已完成
                </button>
                <button
                  type="button"
                  className="ml-button sm ghost"
                  onClick={() => void resumeAllTasks()}
                  disabled={!tasks.some((t) => t.status === 'paused')}
                >
                  全部恢复
                </button>
                <button
                  type="button"
                  className="ml-button sm ghost"
                  onClick={() => void pauseAllTasks()}
                  disabled={summary.active_count === 0}
                >
                  全部暂停
                </button>
                <button type="button" className="ml-button sm ghost" onClick={() => setDockExpanded(false)}>
                  收起
                </button>
              </div>
            </div>

            <div className="dock-task-list">
              {tasks.length === 0 ? (
                <div className="empty-state" style={{ padding: '22px 12px' }}>
                  <span style={{ fontSize: 13 }}>传输队列空闲</span>
                  <small style={{ fontSize: 12 }}>在上方任意便签页点击下载，或直接粘贴链接即粘即下</small>
                </div>
              ) : (
                tasks.map((task) => {
                  const isActive = ['queued', 'resolving', 'downloading', 'postprocessing'].includes(task.status);
                  return (
                    <div key={task.id} className="dock-task-item">
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
                          <span className={`badge dot ${statusBadgeClass(task.status)}`}>{task.engine_badge}</span>
                          <strong
                            style={{
                              fontSize: 12.5,
                              whiteSpace: 'nowrap',
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                            }}
                            title={task.title}
                          >
                            {task.title}
                          </strong>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                          <span className="mono" style={{ fontSize: 12, color: 'var(--ed-text-secondary)', marginRight: 4 }}>
                            {statusRightText(task)}
                          </span>

                          {task.save_path && task.status === 'completed' && (
                            <button
                              type="button"
                              className="icon-btn-30"
                              style={{ width: 26, height: 26 }}
                              title="打开文件所在目录"
                              aria-label={`打开 ${task.title} 目录`}
                              onClick={() => void handleOpenFolder(task.save_path)}
                            >
                              <FolderOpen />
                            </button>
                          )}
                          {isActive && (
                            <button
                              type="button"
                              className="icon-btn-30"
                              style={{ width: 26, height: 26 }}
                              title="暂停任务"
                              aria-label={`暂停 ${task.title}`}
                              onClick={() => void pauseTask(task.id)}
                            >
                              <Pause />
                            </button>
                          )}
                          {task.status === 'paused' && (
                            <button
                              type="button"
                              className="icon-btn-30"
                              style={{ width: 26, height: 26 }}
                              title="恢复任务"
                              aria-label={`恢复 ${task.title}`}
                              onClick={() => void resumeTask(task.id)}
                            >
                              <Play />
                            </button>
                          )}
                          {task.status === 'failed' && (
                            <button
                              type="button"
                              className="icon-btn-30"
                              style={{ width: 26, height: 26 }}
                              title="重试任务"
                              aria-label={`重试 ${task.title}`}
                              onClick={() => void retryTask(task.id)}
                            >
                              <RotateCcw />
                            </button>
                          )}
                          <button
                            type="button"
                            className="icon-btn-30"
                            style={{ width: 26, height: 26 }}
                            title="移除任务"
                            aria-label={`移除 ${task.title}`}
                            onClick={() => void deleteTask(task.id)}
                          >
                            <Trash2 />
                          </button>
                        </div>
                      </div>

                      <BenchoProgressBar progress={task.progress} status={task.status} />

                      <div style={{ fontSize: 11.5, color: task.status === 'failed' ? 'var(--ed-status-danger)' : 'var(--ed-text-muted)' }}>
                        {task.error_message || task.detail_text || (task.save_path ? `归档路径：${task.save_path}` : '正在准备下载目录')}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>

        <div
          className="dock-bar"
          role="button"
          tabIndex={0}
          aria-expanded={expanded}
          onClick={toggle}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              toggle();
            }
          }}
        >
          <span className={`badge dot ${summary.active_count > 0 ? 'success' : ''}`}>
            ↓ {summary.total_speed_text}
          </span>

          <div className="dock-headline">
            <div className="dock-headline-top">
              <strong>{leadTask ? leadTask.title : '传输坞空闲 · 等待下载任务'}</strong>
              <span className="mono" style={{ color: 'var(--ed-text-muted)', flexShrink: 0 }}>
                {leadTask
                  ? `${summary.active_count} 项进行中 · ${Math.round(leadTask.progress)}%`
                  : `磁盘剩余 ${summary.free_disk_text}`}
              </span>
            </div>
            <BenchoProgressBar
              progress={leadTask ? leadTask.progress : 0}
              status={leadTask ? leadTask.status : 'queued'}
              height={5}
            />
          </div>

          <span className="ml-button sm" aria-hidden="true">
            <span>{expanded ? '收起队列' : '展开队列'}</span>
            <ChevronUp
              style={{
                transition: 'transform 200ms ease',
                transform: expanded ? 'rotate(180deg)' : 'rotate(0deg)',
              }}
            />
          </span>
        </div>
      </section>
    </div>
  );
}
