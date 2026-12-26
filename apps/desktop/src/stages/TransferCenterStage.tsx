import '@/styles/transfers.css';
import { DiskSummary } from '@/components/DiskSummary';
import { useState, useEffect } from 'react';
import {
  ArrowDownToLine,
  Clapperboard,
  FolderOpen,
  ListFilter,
  MoreHorizontal,
  Pause,
  Play,
  RefreshCw,
  Trash2,
} from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore, type ContextMenuState } from '@/store/useAppStore';
import { openContextMenu } from '@/components/ui/ContextMenu';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { ListFilters } from '@/components/FilterSummary';
import { useListOrder } from '@/components/ListOrder';
import { filterText } from '@/utils/filterText';
import { SOURCE_NAMES } from '@/utils/useMediaSearch';
import { EmptyState } from '@/components/ui/EmptyState';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { ProgressBar } from '@/components/ui/ProgressBar';
import { FilterSelect, ListSearch, ResultToolbar } from '@/components/ResultToolbar';
import { Segments } from '@/components/ui/Segments';
import type { DownloadTask, TaskStatus } from '@/types/api';
import { formatBytes, formatEta, formatSpeed } from '@/utils/format';

const statuses: Record<TaskStatus, string> = {
  queued: '排队中',
  resolving: '解析中',
  downloading: '下载中',
  paused: '已暂停',
  postprocessing: '后处理中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
};
const categories = { anime: '动画', movie: '影视', audio: '音频', streaming: '流媒体', cloud: '网盘', convert: '格式转换' };

function SpeedGraph() {
  const history = useAppStore((s) => s.speedHistory);
  const max = Math.max(...history, 1);
  const points = history.map((v, i) => ({
    x: (295 * i) / Math.max(1, history.length - 1),
    y: 45 - (41 * v) / max,
  }));
  if (points.length < 2) return <small className="speed-graph">正在采集实时速率…</small>;
  const start = points[0]?.x ?? 295;
  let line = 'M' + start + ' ' + (points[0]?.y ?? 45);
  for (let i = 1; i < points.length; i++) {
    const { x, y } = points[i];
    const mid = (x + points[i - 1].x) / 2;
    line += ' C' + mid + ' ' + points[i - 1].y + ' ' + mid + ' ' + y + ' ' + x + ' ' + y;
  }
  return (
    <svg
      className="speed-graph"
      viewBox="0 0 295 48"
      preserveAspectRatio="none"
      role="img"
      aria-label="最近 60 秒传输速率"
    >
      <defs>
        <linearGradient id="speed-fill" x1="0" y1="0" x2="0" y2="1">
          <stop stopColor="var(--accent-petal)" stopOpacity=".5" />
          <stop offset="1" stopColor="var(--accent-petal)" stopOpacity="0" />
        </linearGradient>
      </defs>
      <path fill="url(#speed-fill)" d={line + ' L295 48 L' + start + ' 48Z'} />
      <path fill="none" stroke="var(--accent)" strokeWidth="1.8" d={line} />
    </svg>
  );
}

function TransferRow({
  task,
  onRequestDelete,
}: {
  task: DownloadTask;
  onRequestDelete: (task: DownloadTask) => void;
}) {
  const pause = useAppStore((s) => s.pauseTask);
  const resume = useAppStore((s) => s.resumeTask);
  const retry = useAppStore((s) => s.retryTask);
  const open = useAppStore((s) => s.systemOpen);
  const settings = useAppStore((s) => s.openSettings);
  const openConverter = useAppStore((s) => s.openConverterWithPaths);
  const showToast = useAppStore((s) => s.showToast);
  const { id, title, status, save_path, recovery_action } = task;
  const active = ['downloading', 'resolving', 'queued'].includes(status);
  const items: ContextMenuState['items'] = [];
  if (active) items.push({ label: '暂停', onClick: () => void pause(id) });
  if (status === 'paused') items.push({ label: '恢复', onClick: () => void resume(id) });
  if (status === 'failed') items.push({ label: '重试', onClick: () => void retry(id) });
  if (status === 'completed' && save_path) {
    items.push({ label: '格式转换…', onClick: () => openConverter([save_path]) });
  }
  if (save_path) items.push({ label: '打开所在目录', onClick: () => void open('path', save_path) });
  items.push({
    label: '移除任务',
    danger: true,
    onClick: () => onRequestDelete(task),
  });
  const menuItems: ContextMenuState['items'] = [
    ...items,
    ...(status === 'completed' && save_path
      ? [
          {
            label: '一键转为 AE 兼容 MP4',
            onClick: () => {
              void api
                .createConvertTasks({ items: [{ source_path: save_path }], preset: 'ae_mp4', same_dir: true })
                .then(() => showToast('已加入 AE 兼容 MP4 转换队列', 'success'))
                .catch((err: unknown) =>
                  showToast(err instanceof Error ? err.message : '发起快速转换失败', 'error'),
                );
            },
          },
        ]
      : []),
  ];
  const recovery = {
    'open_settings:engines': { label: '去配置引擎', onClick: () => settings('engines') },
    'open_settings:proxy': { label: '检查代理', onClick: () => settings('network') },
    'relogin:bilibili': { label: '去导入 Cookie', onClick: () => settings('integrations') },
    'relogin:cloud': { label: '重新登录', onClick: () => settings('cloud') },
    'relogin:music': { label: '重新登录', onClick: () => settings('cloud') },
    manual_verify: { label: '查看来源状态', onClick: () => settings('engines') },
    retry: { label: '重试', onClick: () => void retry(id) },
  }[recovery_action || 'retry'];
  return (
    <article className="transfer-row" data-status={status} onContextMenu={(event) => openContextMenu(event, menuItems)}>
      <header className="task-line">
        <span className="badge" title={task.engine_badge}>{task.engine_badge}</span>
        <strong className="ellipsis" title={title}>
          {title}
        </strong>
        <span className="transfer-status">
          {categories[task.category]} · {statuses[status]}
        </span>
        <span className="numeric">{+task.progress.toFixed(2)}%</span>
        <div className="task-actions">
          {items.map((item) => (
            <button
              key={item.label}
              className="icon-btn-30"
              data-folder={item.label === '打开所在目录'}
              data-remove={item.danger}
              title={item.label}
              aria-label={item.label + ' ' + title}
              onClick={item.onClick}
            >
              {item.label === '暂停' ? (
                <Pause />
              ) : item.label === '恢复' ? (
                <Play />
              ) : item.label === '重试' ? (
                <RefreshCw />
              ) : item.label === '格式转换…' ? (
                <Clapperboard />
              ) : item.danger ? (
                <Trash2 />
              ) : (
                <FolderOpen />
              )}
            </button>
          ))}
          <button className="icon-btn-30" aria-label="更多操作" onClick={(event) => openContextMenu(event, menuItems)}>
            <MoreHorizontal />
          </button>
        </div>
      </header>
      <ProgressBar value={task.progress} />
      <div className="transfer-details">
        <span className="numeric">
          {formatBytes(task.downloaded_bytes)} / {formatBytes(task.total_bytes)}
        </span>
        <span className="ellipsis" title={task.detail_text}>{task.detail_text}</span>
        {task.files_total != null && (
          <span className="numeric">
            {task.files_done}/{task.files_total} 文件
          </span>
        )}
        {status === 'downloading' && (
          <>
            <strong className="numeric">{formatSpeed(task.speed_bps)}</strong>
            <span className="numeric">剩余 {formatEta(task.eta_seconds)}</span>
          </>
        )}
      </div>
      {(!!task.sub_files?.length || save_path) && (
        <details>
          <summary>文件与归档路径</summary>
          {task.sub_files?.map((file, index) => (
            <div data-status={file.status} key={index} className="transfer-details">
              <span className="ellipsis" title={file.name}>{file.name}</span>
              <ProgressBar value={file.progress} />
              <span className="numeric">
                {formatBytes(file.downloaded_bytes)} / {formatBytes(file.total_bytes)}
              </span>
              <span>{statuses[file.status]}</span>
            </div>
          ))}
          {save_path && <p className="archive-path">{save_path}</p>}
        </details>
      )}
      {status === 'failed' && (() => {
        const errText = [task.error_code, task.error_message].filter(Boolean).join(' · ') || '下载失败';
        return (
          <>
            <InlineAlert level="danger" actions={[recovery]}>
              {errText}
            </InlineAlert>
            <div className="transfer-error-note" role="alert">
              <span className="grow">{errText}</span>
              <button type="button" className="ml-button sm ghost" onClick={recovery.onClick}>
                {recovery.label}
              </button>
            </div>
          </>
        );
      })()}
    </article>
  );
}

const tabs: Record<string, TaskStatus[]> = {
  全部: [],
  进行中: ['downloading', 'resolving'],
  '排队/后处理': ['queued', 'postprocessing'],
  已暂停: ['paused'],
  已完成: ['completed'],
  异常: ['failed', 'cancelled'],
};

export function TransferCenterStage({ active = true }: { active?: boolean }) {
  const sampled = useAppStore((s) => s.speedHistory.length);
  const tasks = useAppStore((s) => s.tasks);
  const summary = useAppStore((s) => s.taskSummary);
  const pauseAll = useAppStore((s) => s.pauseAllTasks);
  const resumeAll = useAppStore((s) => s.resumeAllTasks);
  const clearCompleted = useAppStore((s) => s.clearCompletedTasks);
  const clearFailed = useAppStore((s) => s.clearFailedTasks);
  const clearInactive = useAppStore((s) => s.clearInactiveTasks);
  const deleteTask = useAppStore((s) => s.deleteTask);
  const torrent = useAppStore((s) => s.openTorrentDialog);
  const [term, setTerm] = useState('');
  const [status, setStatus] = useState('全部');
  const [category, setCategory] = useState('');
  const [engine, setEngine] = useState('');
  const engines = new Map(tasks.map((task) => [task.engine, task.engine_badge || task.engine]));
  const order = useListOrder<DownloadTask>('任务', {
    添加时间: (t) => Date.parse(t.created_at), 下载速度: (t) => t.speed_bps, 进度: (t) => t.progress,
    剩余时间: (t) => t.eta_seconds, 大小: (t) => t.total_bytes, 任务名称: (t) => t.title,
  }, '添加时间', ['剩余时间', '任务名称']);
  const [confirm, setConfirm] = useState(false);
  const [deleteFiles, setDeleteFiles] = useState(false);
  const [pendingDeleteTask, setPendingDeleteTask] = useState<DownloadTask | null>(null);
  const [deleteSingleFiles, setDeleteSingleFiles] = useState(false);
  useEffect(() => {
    if (!active) {
      setConfirm(false);
      setDeleteFiles(false);
      setPendingDeleteTask(null);
      setDeleteSingleFiles(false);
    }
  }, [active]);
  const requestDeleteSingle = (task: DownloadTask) => {
    setDeleteSingleFiles(task.status !== 'completed');
    setPendingDeleteTask(task);
  };
  const failedCount = tasks.filter((t) => t.status === 'failed' || t.status === 'cancelled').length;
  const matches = filterText(term);
  const candidates = tasks.filter(
    (task) =>
      (!category || task.category === category) &&
      (!engine || task.engine === engine) &&
      matches(task.title, task.engine, task.engine_badge, task.save_path, task.provider,
        SOURCE_NAMES[task.provider], categories[task.category], statuses[task.status]),
  );
  const visible = candidates.filter((task) => status === '全部' || tabs[status].includes(task.status)).sort(order.compare);
  return (
    <section className="stage-view">
      <div className="transfer-overview ed-card">
        <div className="stack">
          <div className="line">
            <strong className="grow numeric">↓ {formatSpeed(summary.total_speed_bps)}</strong>
            <small>过去 {sampled} 秒</small>
          </div>
          <SpeedGraph />
        </div>
        <div className="stack">
          <div className="transfer-counts">
            {['进行中', '后处理', '已完成', '异常'].map((name) => (
              <div key={name}>
                <strong className="numeric">
                  {
                    tasks.filter((t) =>
                      name === '后处理' ? t.status === 'postprocessing' : tabs[name].includes(t.status),
                    ).length
                  }
                </strong>
                <small>{name}</small>
              </div>
            ))}
          </div>
          <DiskSummary />
        </div>
        <div className="transfer-batch">
          <button className="ml-button sm" onClick={() => void pauseAll()}>
            <Pause />
            全部暂停
          </button>
          <button className="ml-button sm" onClick={() => void resumeAll()}>
            <Play />
            全部恢复
          </button>
          <button className="ml-button sm" onClick={() => void clearCompleted()}>
            清理已完成
          </button>
          <button className="ml-button sm" disabled={!failedCount} onClick={() => void clearFailed()}>
            清理失败/未完成
          </button>
          <button className="ml-button sm danger-ghost" disabled={!tasks.length} onClick={() => setConfirm(true)}>
            清空非活动
          </button>
          <small>失败或未完成任务默认同步清理临时目录。</small>
        </div>
      </div>
      <ConfirmDialog
        open={Boolean(pendingDeleteTask)}
        title="移除下载任务"
        description={
          pendingDeleteTask
            ? ['downloading', 'resolving', 'queued', 'postprocessing'].includes(pendingDeleteTask.status)
              ? `确定移除「${pendingDeleteTask.title}」？将中止当前传输并彻底移除队列记录。`
              : pendingDeleteTask.status === 'completed'
                ? `确定从队列中移除「${pendingDeleteTask.title}」？默认仅移除任务记录，不会删除已下载文件。`
                : `确定移除「${pendingDeleteTask.title}」？可同步清理该任务未完成的临时文件与目录。`
            : ''
        }
        confirmLabel="确认移除"
        tone="danger"
        onCancel={() => {
          setPendingDeleteTask(null);
          setDeleteSingleFiles(false);
        }}
        onConfirm={() => {
          const targetId = pendingDeleteTask?.id;
          const shouldDeleteFiles = deleteSingleFiles;
          setPendingDeleteTask(null);
          setDeleteSingleFiles(false);
          if (targetId) {
            if (shouldDeleteFiles) void deleteTask(targetId, true);
            else void deleteTask(targetId);
          }
        }}
      >
        <label className="confirm-option">
          <input
            type="checkbox"
            checked={deleteSingleFiles}
            onChange={(e) => setDeleteSingleFiles(e.target.checked)}
          />
          <span>
            {pendingDeleteTask?.status === 'completed'
              ? '同时删除本地已下载文件（不可撤销）'
              : '同时删除未完成的临时文件与目录'}
          </span>
        </label>
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm}
        title="清空非活动任务"
        description="将清空排队、暂停、已完成、失败和取消的任务。勾选删除时仅清理该任务独占产物，绝不删除共享媒体库目录。"
        confirmLabel={deleteFiles ? '确认删除文件和记录' : '仅移除记录'}
        tone={deleteFiles ? 'danger' : 'warn'}
        onCancel={() => {
          setConfirm(false);
          setDeleteFiles(false);
        }}
        onConfirm={() => {
          void clearInactive(deleteFiles);
          setDeleteFiles(false);
          setConfirm(false);
        }}
      >
        <label className="confirm-option">
          <input type="checkbox" checked={deleteFiles} onChange={(e) => setDeleteFiles(e.target.checked)} />
          <span>同时删除任务文件（不可撤销）</span>
        </label>
      </ConfirmDialog>
      <ResultToolbar
        heading={
          <Segments variant="tabs" className="transfer-status-tabs" ariaLabel="传输任务状态">
            {Object.entries(tabs).map(([name, values]) => (
              <button key={name} aria-pressed={name === status} onClick={() => setStatus(name)}>
                {name} <span>{values.length ? candidates.filter((t) => values.includes(t.status)).length : candidates.length}</span>
              </button>
            ))}
          </Segments>
        }
        actions={order.controls}
      >
        <div className="browse-quick">
          <FilterSelect ariaLabel="任务分类" value={category} onChange={setCategory}
            options={[{ value: '', label: '全部分类' }, ...Object.entries(categories).map(([value, label]) => ({ value, label }))]} />
          <FilterSelect ariaLabel="下载引擎" value={engine} onChange={setEngine}
            options={[{ value: '', label: '全部引擎' }, ...Array.from(engines, ([value, label]) => ({ value, label }))]} />
        </div>
        <ListSearch label="搜索任务" placeholder="搜索任务、来源或引擎" value={term} onChange={setTerm} />
      </ResultToolbar>
      <ListFilters matched={visible.length} fields={[
        ['状态', status === '全部' ? '' : status, () => setStatus('全部')],
        ['引擎', engines.get(engine as DownloadTask['engine']) || engine, () => setEngine('')],
        ['分类', categories[category as keyof typeof categories] || '', () => setCategory('')],
        ['关键词', term, () => setTerm('')],
      ]} />
      <div className="ed-card">
        {!tasks.length ? (
          <EmptyState
            title="还没有传输任务"
            icon={ArrowDownToLine}
            description="在搜索框粘贴链接，或添加磁力链接和种子文件。"
            action={{ label: '新建下载', onClick: () => torrent() }}
          />
        ) : visible.length ? (
          visible.map((task) => <TransferRow key={task.id} task={task} onRequestDelete={requestDeleteSingle} />)
        ) : (
          <EmptyState
            title="没有符合条件的任务"
            icon={ListFilter}
            action={{
              label: '清除筛选',
              onClick: () => {
                setTerm('');
                setStatus('全部');
                setCategory('');
                setEngine('');
              },
            }}
          />
        )}
      </div>
    </section>
  );
}
