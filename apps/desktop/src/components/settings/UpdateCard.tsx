import { ArrowDownToLine, ExternalLink, RefreshCw, RotateCcw, ShieldCheck, Sparkles } from 'lucide-react';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { useAppStore } from '@/store/useAppStore';
import { formatBytes, formatDateTime, formatSpeed } from '@/utils/format';

const GITHUB_REPO_URL = 'https://github.com/Mikuku-Kawaii/EveryDownloader';

/** 设置页中的版本信息与 GitHub Releases 自动更新卡片。 */
export function UpdateCard() {
  const appVersion = useAppStore((s) => s.appVersion);
  const autoCheck = useAppStore((s) => s.settings.auto_check_updates !== false);
  const updateInfo = useAppStore((s) => s.updateInfo);
  const updateDownload = useAppStore((s) => s.updateDownload);
  const checking = useAppStore((s) => s.updateChecking);
  const installing = useAppStore((s) => s.updateInstalling);
  const {
    checkAppUpdate,
    startAppUpdateDownload,
    installAppUpdateNow,
    openUpdateDialog,
    toggleAutoCheckUpdates,
    systemOpen,
  } = useAppStore.getState();

  const downloadState = updateDownload?.state ?? (updateInfo?.downloaded_path ? 'ready' : 'idle');
  const isDownloading = downloadState === 'downloading' || downloadState === 'verifying';
  const isReady = downloadState === 'ready' && Boolean(updateDownload?.file_path || updateInfo?.downloaded_path);
  const progress = Math.max(0, Math.min(100, updateDownload?.progress ?? 0));

  let statusBadge: { cls: string; text: string } | null = null;
  if (isReady) {
    statusBadge = { cls: 'success', text: '安装包已就绪' };
  } else if (updateInfo?.update_available && updateInfo.latest_version) {
    statusBadge = { cls: 'warn', text: `新版本 v${updateInfo.latest_version}` };
  } else if (updateInfo?.ok) {
    statusBadge = { cls: 'success', text: '已是最新版本' };
  } else if (updateInfo && !updateInfo.ok) {
    statusBadge = { cls: 'danger', text: '检查受阻' };
  }

  return (
    <section className="ed-card pref-group stack">
      <div className="line wrap">
        <div className="line wrap grow">
          <h3>应用版本与自动更新</h3>
          <span className="badge info numeric">v{appVersion}</span>
          {statusBadge && <span className={`badge ${statusBadge.cls}`}>{statusBadge.text}</span>}
        </div>
        <div className="line">
          {updateInfo?.update_available && (
            <button type="button" className="ml-button sm" onClick={openUpdateDialog}>
              <Sparkles />
              更新详情
            </button>
          )}
          <button
            type="button"
            className="ml-button sm"
            onClick={() => void systemOpen('url', updateInfo?.release_url || GITHUB_REPO_URL)}
          >
            <ExternalLink />
            GitHub 仓库
          </button>
          <button
            type="button"
            className="ml-button sm"
            disabled={checking || isDownloading}
            onClick={() => void checkAppUpdate({ refresh: true, silent: false, openModalOnAvailable: true })}
          >
            <RefreshCw className={checking ? 'spin' : undefined} />
            {checking ? '正在检查…' : '检查更新'}
          </button>
        </div>
      </div>

      {updateInfo && !updateInfo.ok && (
        <InlineAlert
          level="warn"
          actions={[
            {
              label: '重试',
              onClick: () => void checkAppUpdate({ refresh: true, silent: false, openModalOnAvailable: true }),
            },
          ]}
        >
          {updateInfo.message}
        </InlineAlert>
      )}

      {updateDownload?.state === 'error' && (
        <InlineAlert level="warn" actions={[{ label: '重试下载', onClick: () => void startAppUpdateDownload() }]}>
          {updateDownload.message}
        </InlineAlert>
      )}

      {updateInfo?.update_available && (
        <div className="update-release-box stack-sm">
          <div className="line wrap">
            <strong>{updateInfo.release_name || `v${updateInfo.latest_version}`}</strong>
            {updateInfo.published_at && <small>{formatDateTime(updateInfo.published_at)}</small>}
            {updateInfo.asset_size != null && <small className="numeric">{formatBytes(updateInfo.asset_size)}</small>}
            {updateInfo.sha256 && (
              <span className="badge">
                <ShieldCheck size={12} />
                SHA-256 校验
              </span>
            )}
          </div>

          {updateInfo.release_notes && <pre className="update-release-notes">{updateInfo.release_notes}</pre>}

          {isDownloading && updateDownload && (
            <div className="stack-sm">
              <div className="progress-track" aria-label="更新下载进度">
                <span style={{ width: `${progress}%` }} />
              </div>
              <div className="line wrap">
                <small>{updateDownload.message}</small>
                <small className="push numeric">
                  {progress.toFixed(1)}% · {formatBytes(updateDownload.downloaded_bytes)} /{' '}
                  {formatBytes(updateDownload.total_bytes || updateInfo.asset_size)}
                  {updateDownload.speed_bps > 0 ? ` · ${formatSpeed(updateDownload.speed_bps)}` : ''}
                </small>
              </div>
            </div>
          )}

          <div className="line wrap">
            {isReady ? (
              <>
                <button
                  type="button"
                  className="ml-button primary sm"
                  disabled={installing}
                  onClick={() => void installAppUpdateNow()}
                >
                  <RotateCcw />
                  {installing ? '正在启动安装程序…' : '立即安装并重启'}
                </button>
                <small>
                  {updateDownload?.sha256_verified
                    ? 'SHA-256 校验已通过，安装向导启动后将自动关闭当前窗口。'
                    : '安装包已下载就绪，安装向导启动后将自动关闭当前窗口。'}
                </small>
              </>
            ) : updateInfo.download_url ? (
              <button
                type="button"
                className="ml-button primary sm"
                disabled={isDownloading}
                onClick={() => void startAppUpdateDownload()}
              >
                <ArrowDownToLine />
                {isDownloading ? '正在下载安装包…' : downloadState === 'error' ? '重新下载更新' : '下载更新'}
              </button>
            ) : (
              <button
                type="button"
                className="ml-button sm"
                onClick={() => void systemOpen('url', updateInfo.release_url)}
              >
                <ExternalLink />
                前往 Releases 页面下载
              </button>
            )}
          </div>
        </div>
      )}

      {updateInfo && updateInfo.ok && !updateInfo.update_available && (
        <small>
          {updateInfo.message}
          {updateInfo.checked_at ? ` · 最近检查 ${formatDateTime(updateInfo.checked_at)}` : ''}
        </small>
      )}

      <label className="switch-line">
        启动时自动检查更新
        <input
          type="checkbox"
          role="switch"
          checked={autoCheck}
          onChange={() => void toggleAutoCheckUpdates()}
        />
      </label>
    </section>
  );
}
