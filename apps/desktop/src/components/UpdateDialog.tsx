import { useEffect, useId, useRef, type ReactNode } from 'react';
import {
  ArrowDownToLine,
  ArrowRight,
  CheckCircle2,
  ExternalLink,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react';
import appIcon from '@/assets/app-icon.svg';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { useAppStore } from '@/store/useAppStore';
import { attachDialogLightDismissFallback } from '@/utils/dialogFallback';
import { formatBytes, formatDateTime, formatSpeed } from '@/utils/format';

const GITHUB_REPO_URL = 'https://github.com/Mikuku-Kawaii/EveryDownloader';

/** 轻量无依赖 Markdown 更新日志渲染，避免引入 HTML 注入风险。 */
function renderReleaseNotes(notes: string): ReactNode {
  const lines = notes
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (!lines.length) {
    return <p className="update-note-empty">暂无详细更新说明，可前往 GitHub Releases 查看完整变更记录。</p>;
  }
  return lines.map((line, index) => {
    const headingMatch = line.match(/^#{1,4}\s+(.+)$/);
    if (headingMatch) {
      return (
        <h4 key={index} className="update-note-heading">
          {headingMatch[1]}
        </h4>
      );
    }
    const bulletMatch = line.match(/^(?:[-*•]|\d+\.)\s+(.+)$/);
    if (bulletMatch) {
      return (
        <div key={index} className="update-note-item">
          <span className="update-note-bullet" aria-hidden="true" />
          <span>{bulletMatch[1]}</span>
        </div>
      );
    }
    return (
      <p key={index} className="update-note-paragraph">
        {line}
      </p>
    );
  });
}

/** 全局自动更新二级弹窗：展示版本对比、更新日志、下载校验进度与一键安装重启。 */
export function UpdateDialog() {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const headingId = useId();
  const descId = useId();

  const open = useAppStore((s) => s.updateDialogOpen);
  const appVersion = useAppStore((s) => s.appVersion);
  const updateInfo = useAppStore((s) => s.updateInfo);
  const updateDownload = useAppStore((s) => s.updateDownload);
  const checking = useAppStore((s) => s.updateChecking);
  const installing = useAppStore((s) => s.updateInstalling);
  const {
    closeUpdateDialog,
    dismissUpdateVersion,
    checkAppUpdate,
    startAppUpdateDownload,
    installAppUpdateNow,
    systemOpen,
  } = useAppStore.getState();

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    return attachDialogLightDismissFallback(dlg);
  }, []);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open) {
      if (!dlg.open) {
        dlg.showModal();
        dlg.focus({ preventScroll: true });
      }
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open]);

  const currentVersion = updateInfo?.current_version || appVersion;
  const latestVersion = updateInfo?.latest_version || null;
  const hasUpdate = Boolean(updateInfo?.update_available);
  const downloadState = updateDownload?.state ?? (updateInfo?.downloaded_path ? 'ready' : 'idle');
  const isDownloading = downloadState === 'downloading' || downloadState === 'verifying';
  const isReady = downloadState === 'ready' && Boolean(updateDownload?.file_path || updateInfo?.downloaded_path);
  const progress = Math.max(0, Math.min(100, updateDownload?.progress ?? 0));

  const prevReadyRef = useRef(isReady);
  useEffect(() => {
    if (open && isReady && !prevReadyRef.current) {
      useAppStore
        .getState()
        .showToast('安装包已准备就绪，点击「立即安装并重启」即可完成更新', 'success', {
          key: 'update-ready-modal',
        });
    }
    prevReadyRef.current = isReady;
  }, [open, isReady]);

  let statusBadge: { cls: string; text: string } = { cls: '', text: '待检查' };
  if (isReady) {
    statusBadge = { cls: 'success', text: '安装包已就绪' };
  } else if (downloadState === 'verifying') {
    statusBadge = { cls: 'info dot', text: '正在校验 SHA-256' };
  } else if (downloadState === 'downloading') {
    statusBadge = { cls: 'info dot', text: '正在下载更新' };
  } else if (downloadState === 'error') {
    statusBadge = { cls: 'danger', text: '下载失败' };
  } else if (hasUpdate) {
    statusBadge = { cls: 'info dot', text: '新版本可用' };
  } else if (updateInfo?.ok) {
    statusBadge = { cls: 'success', text: '已是最新' };
  } else if (updateInfo && !updateInfo.ok) {
    statusBadge = { cls: 'danger', text: '检查受阻' };
  }

  const titleText = isReady ? '更新安装包已就绪' : hasUpdate ? '发现新版本' : '软件更新';

  return (
    <dialog
      ref={dialogRef}
      tabIndex={-1}
      className="ml-dialog ml-dialog-update"
      aria-labelledby={headingId}
      aria-describedby={descId}
      {...({ closedby: 'any' } as Record<string, unknown>)}
      onCancel={(event) => {
        event.preventDefault();
        if (!installing) closeUpdateDialog();
      }}
      onClose={() => {
        if (open) closeUpdateDialog();
      }}
    >
      {open && (
        <>
          <div className="ml-dialog-head update-dialog-head">
            <div className="update-dialog-title">
              <span className="update-app-badge" aria-hidden="true">
                <img src={appIcon} alt="" width="24" height="24" />
              </span>
              <div className="stack-xs">
                <h2 id={headingId}>{titleText}</h2>
                <p id={descId} className="update-dialog-subtitle">
                  Every Downloader 桌面端 · GitHub Releases 自动更新
                </p>
              </div>
            </div>
            <button
              type="button"
              className="icon-btn-30 update-close-btn"
              aria-label="关闭"
              disabled={installing}
              onClick={closeUpdateDialog}
            >
              <X size={15} />
            </button>
          </div>

          <div className="ml-dialog-body update-dialog-body">
            <section className="update-version-hero">
              <div className="line wrap">
                <div className="update-version-flow">
                  <span className="badge numeric">v{currentVersion}</span>
                  {latestVersion && latestVersion !== currentVersion && (
                    <>
                      <ArrowRight size={13} className="update-version-arrow" aria-hidden="true" />
                      <span className="badge info numeric">
                        <Sparkles size={11} />v{latestVersion}
                      </span>
                    </>
                  )}
                </div>
                <span className={`badge push ${statusBadge.cls}`.trim()}>{statusBadge.text}</span>
              </div>

              {(updateInfo?.release_name ||
                updateInfo?.published_at ||
                updateInfo?.asset_size != null ||
                updateInfo?.sha256 ||
                (!hasUpdate && updateInfo?.checked_at)) && (
                <div className="update-meta-strip">
                  {updateInfo?.release_name && <strong className="selectable">{updateInfo.release_name}</strong>}
                  <div className="update-meta-facts">
                    {updateInfo?.published_at && <span>发布于 {formatDateTime(updateInfo.published_at)}</span>}
                    {!hasUpdate && updateInfo?.checked_at && (
                      <span>最近检查 {formatDateTime(updateInfo.checked_at)}</span>
                    )}
                    {updateInfo?.asset_name && <span className="numeric">{updateInfo.asset_name}</span>}
                    {updateInfo?.asset_size != null && (
                      <span className="numeric">{formatBytes(updateInfo.asset_size)}</span>
                    )}
                    {updateInfo?.sha256 && (
                      <span className={`badge ${updateDownload?.sha256_verified ? 'success' : ''}`.trim()}>
                        <ShieldCheck size={11} />
                        {updateDownload?.sha256_verified ? 'SHA-256 已验证' : 'SHA-256 校验'}
                      </span>
                    )}
                  </div>
                </div>
              )}
            </section>

            {updateInfo && !updateInfo.ok && (
              <InlineAlert
                level="warn"
                actions={[
                  {
                    label: '重新检查',
                    onClick: () => void checkAppUpdate({ refresh: true, openModalOnAvailable: true }),
                  },
                ]}
              >
                {updateInfo.message}
              </InlineAlert>
            )}

            {downloadState === 'error' && updateDownload?.message && (
              <InlineAlert
                level="warn"
                actions={[{ label: '重试下载', onClick: () => void startAppUpdateDownload() }]}
              >
                {updateDownload.message}
              </InlineAlert>
            )}

            {hasUpdate && (
              <section className="update-notes-panel">
                <div className="update-notes-head">
                  <span>更新日志</span>
                  <button
                    type="button"
                    className="ml-button sm ghost"
                    onClick={() => void systemOpen('url', updateInfo?.release_url || GITHUB_REPO_URL)}
                  >
                    <ExternalLink size={13} />
                    GitHub Release
                  </button>
                </div>
                <div className="update-notes-content selectable">
                  {renderReleaseNotes(updateInfo?.release_notes || '')}
                </div>
              </section>
            )}

            {isDownloading && updateDownload && (
              <section className="update-progress-card">
                <div className="line wrap">
                  <strong>{updateDownload.message || '正在下载安装包…'}</strong>
                  <span className="push numeric update-progress-pct">{progress.toFixed(1)}%</span>
                </div>
                <div className="progress-track" aria-label="更新下载进度">
                  <span style={{ width: `${progress}%` }} />
                </div>
                <div className="line wrap">
                  <small className="numeric">
                    {formatBytes(updateDownload.downloaded_bytes)} /{' '}
                    {formatBytes(updateDownload.total_bytes || updateInfo?.asset_size)}
                  </small>
                  {updateDownload.speed_bps > 0 && (
                    <small className="push numeric">{formatSpeed(updateDownload.speed_bps)}</small>
                  )}
                </div>
              </section>
            )}
          </div>

          <div className="ml-dialog-footer update-dialog-footer">
            <div className="line">
              {hasUpdate && updateInfo?.latest_version && !isDownloading && !isReady && (
                <button
                  type="button"
                  className="ml-button sm ghost"
                  disabled={installing}
                  onClick={() => dismissUpdateVersion(updateInfo.latest_version!)}
                >
                  跳过此版本
                </button>
              )}
              {(hasUpdate || isDownloading || isReady) && (
                <button
                  type="button"
                  className="ml-button sm ghost"
                  disabled={installing}
                  onClick={closeUpdateDialog}
                >
                  {isDownloading ? '后台继续下载' : '稍后提醒'}
                </button>
              )}
            </div>

            <div className="line">
              {isReady ? (
                <button
                  type="button"
                  className="ml-button primary pill"
                  disabled={installing}
                  onClick={() => void installAppUpdateNow()}
                >
                  <RotateCcw />
                  {installing ? '正在启动安装程序…' : '立即安装并重启'}
                </button>
              ) : hasUpdate && updateInfo?.download_url ? (
                <button
                  type="button"
                  className="ml-button primary pill"
                  disabled={isDownloading}
                  onClick={() => void startAppUpdateDownload()}
                >
                  <ArrowDownToLine />
                  {isDownloading ? '正在下载…' : downloadState === 'error' ? '重新下载更新' : '立即下载更新'}
                </button>
              ) : hasUpdate ? (
                <button
                  type="button"
                  className="ml-button primary pill"
                  onClick={() => void systemOpen('url', updateInfo?.release_url || GITHUB_REPO_URL)}
                >
                  <ExternalLink />
                  前往 Releases 下载
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    className="ml-button pill"
                    disabled={checking}
                    onClick={() => void checkAppUpdate({ refresh: true, openModalOnAvailable: true })}
                  >
                    <RefreshCw className={checking ? 'spin' : undefined} />
                    {checking ? '正在检查…' : '重新检查'}
                  </button>
                  <button type="button" className="ml-button primary pill" onClick={closeUpdateDialog}>
                    <CheckCircle2 size={14} />
                    知道了
                  </button>
                </>
              )}
            </div>
          </div>
        </>
      )}
    </dialog>
  );
}
