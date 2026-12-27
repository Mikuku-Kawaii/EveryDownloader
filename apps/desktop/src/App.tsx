import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react';
import { api, connectTaskWebSocket, initApiConnection } from '@/api/client';
import { RssAddDialog } from '@/components/RssAddDialog';
import { TorrentDownloadDialog } from '@/components/TorrentDownloadDialog';
import { UpdateDialog } from '@/components/UpdateDialog';
import { AppSidebar } from '@/components/shell/AppSidebar';
import { AppTopbar } from '@/components/shell/AppTopbar';
import { ClipboardSniffCard } from '@/components/shell/ClipboardSniffCard';
import { useDesktop } from '@/components/shell/useDesktop';
import { stageOrder } from '@/components/shell/navigation';
import { ContextMenu } from '@/components/ui/ContextMenu';
import { StatusToast } from '@/components/ui/StatusToast';
import { useAppStore } from '@/store/useAppStore';

const views = {
  home: lazy(() => import('@/stages/HomeStage').then((m) => ({ default: m.HomeStage }))),
  anime: lazy(() => import('@/stages/AnimeStage').then((m) => ({ default: m.AnimeStage }))),
  movie: lazy(() => import('@/stages/MovieStage').then((m) => ({ default: m.MovieStage }))),
  audio: lazy(() => import('@/stages/AudioStage').then((m) => ({ default: m.AudioStage }))),
  games: lazy(() => import('@/stages/GameStage').then((m) => ({ default: m.GameStage }))),
  sniffer: lazy(() => import('@/stages/LinkSnifferStage').then((m) => ({ default: m.LinkSnifferStage }))),
  converter: lazy(() => import('@/stages/ConverterStage').then((m) => ({ default: m.ConverterStage }))),
  archives: lazy(() => import('@/stages/PublicArchivesStage').then((m) => ({ default: m.PublicArchivesStage }))),
  transfers: lazy(() => import('@/stages/TransferCenterStage').then((m) => ({ default: m.TransferCenterStage }))),
  settings: lazy(() => import('@/stages/SettingsStage').then((m) => ({ default: m.SettingsStage }))),
};

/** 首次进入才挂载页面，之后保留已经渲染的列表和用户选择。 */
function StagePane({ active, children }: { active: boolean; children: ReactNode }) {
  const [visited, setVisited] = useState(active);
  useEffect(() => {
    if (active) setVisited(true);
  }, [active]);
  return (
    <div className={active ? 'stage-pane is-active' : 'stage-pane'} hidden={!active} inert={!active}>
      <div className="ed-scroll">
        {(active || visited) && (
          <Suspense
            fallback={
              <div className="stage-loading" role="status" aria-label="正在加载页面">
                <div className="sk-box" />
                <div className="sk-box" />
                <div className="sk-box" />
              </div>
            }
          >
            {children}
          </Suspense>
        )}
      </div>
    </div>
  );
}

export function App() {
  useDesktop();
  const collapsed = useAppStore((s) => s.sidebarCollapsed);
  const backendOnline = useAppStore((s) => s.backendOnline);
  const watchSystemProxy = useAppStore(
    (s) =>
      s.backendOnline &&
      (s.activeStage === 'settings' || (s.settings.proxy_enabled && s.settings.proxy_follow_system)),
  );
  const setSystemProxyAddress = useAppStore((s) => s.setSystemProxyAddress);
  const activeStage = useAppStore((s) => s.activeStage);
  const loadInitialData = useAppStore((s) => s.loadInitialData);
  const applyTasksSnapshot = useAppStore((s) => s.applyTasksSnapshot);
  const upsertTask = useAppStore((s) => s.upsertTask);
  const removeTaskFromState = useAppStore((s) => s.removeTaskFromState);
  const setWsConnected = useAppStore((s) => s.setWsConnected);
  const showToast = useAppStore((s) => s.showToast);
  const syncSystemTheme = useAppStore((s) => s.syncSystemTheme);
  const autoCheckUpdates = useAppStore((s) => s.settings.auto_check_updates !== false);
  const checkAppUpdate = useAppStore((s) => s.checkAppUpdate);
  const setUpdateDownload = useAppStore((s) => s.setUpdateDownload);
  const openUpdateDialog = useAppStore((s) => s.openUpdateDialog);
  const updateDownloadState = useAppStore((s) => s.updateDownload?.state);
  const updateDialogOpen = useAppStore((s) => s.updateDialogOpen);
  const autoUpdateCheckedRef = useRef(false);
  const updateDialogOpenRef = useRef(updateDialogOpen);
  updateDialogOpenRef.current = updateDialogOpen;

  useEffect(() => {
    if (!watchSystemProxy) return;
    const controller = new AbortController();
    let pending = false;
    const sync = async () => {
      if (document.hidden || pending) return;
      pending = true;
      try {
        const { address } = await api.systemProxy(controller.signal);
        if (!controller.signal.aborted) setSystemProxyAddress(address);
      } catch {
        // 本地服务暂时不可用时保留上次状态，待窗口恢复或下次检查时更新。
      } finally {
        pending = false;
      }
    };
    void sync();
    const timer = window.setInterval(sync, 5000);
    window.addEventListener('focus', sync);
    document.addEventListener('visibilitychange', sync);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      window.removeEventListener('focus', sync);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [watchSystemProxy, setSystemProxyAddress]);

  useEffect(() => {
    let disposed = false;
    let attempt: AbortController;
    let retryTimer: number | undefined;
    let retryDelay = 400;

    const bootstrap = async () => {
      attempt = new AbortController();
      let deadline: number | undefined;
      try {
        await initApiConnection();
        if (disposed) return;
        let signal = attempt.signal;
        if (typeof AbortSignal.any === 'function' && typeof AbortSignal.timeout === 'function') {
          signal = AbortSignal.any([signal, AbortSignal.timeout(10_000)]);
        } else {
          deadline = window.setTimeout(() => attempt.abort(), 10_000);
        }
        await loadInitialData(signal);
      } catch {
        attempt.abort();
        if (!disposed) {
          // 冷启动解包和数据库恢复可能较慢，继续探测直到本地服务就绪。
          retryTimer = window.setTimeout(bootstrap, retryDelay);
          retryDelay = Math.min(retryDelay * 2, 4000);
        }
        return;
      } finally {
        window.clearTimeout(deadline);
      }
    };

    void bootstrap();

    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onSystemThemeChange = () => syncSystemTheme();
    mq.addEventListener('change', onSystemThemeChange);

    const onStorage = (ev: StorageEvent) => {
      if (ev.key === 'ed-color-scheme') {
        syncSystemTheme();
      }
    };
    window.addEventListener('storage', onStorage);

    return () => {
      disposed = true;
      attempt.abort();
      window.clearTimeout(retryTimer);
      mq.removeEventListener('change', onSystemThemeChange);
      window.removeEventListener('storage', onStorage);
    };
  }, [loadInitialData, syncSystemTheme]);

  useEffect(() => {
    if (!backendOnline) return;
    return connectTaskWebSocket((msg) => {
      if (msg.type === 'snapshot') {
        applyTasksSnapshot(msg.tasks, msg.summary);
      } else if (msg.type === 'task_update') {
        upsertTask(msg.task, msg.summary);
      } else if (msg.type === 'task_deleted') {
        removeTaskFromState(msg.task_id, msg.summary);
      } else if (msg.type === 'toast') {
        showToast(msg.message, msg.level);
      }
    }, setWsConnected);
  }, [backendOnline, applyTasksSnapshot, upsertTask, removeTaskFromState, setWsConnected, showToast]);

  useEffect(() => {
    if (!backendOnline || !autoCheckUpdates || autoUpdateCheckedRef.current) return;
    const timer = window.setTimeout(() => {
      autoUpdateCheckedRef.current = true;
      void checkAppUpdate({ refresh: false, silent: true, openModalOnAvailable: true });
    }, 2500);
    return () => {
      window.clearTimeout(timer);
    };
  }, [backendOnline, autoCheckUpdates, checkAppUpdate]);

  useEffect(() => {
    const active = updateDownloadState === 'downloading' || updateDownloadState === 'verifying';
    if (!backendOnline || !active) return;
    let disposed = false;
    const timer = window.setInterval(() => {
      void api
        .appUpdateStatus()
        .then((status) => {
          if (disposed) return;
          setUpdateDownload(status);
          if (status.state === 'ready' && !updateDialogOpenRef.current) {
            const ver = status.version ? `v${status.version} ` : '';
            showToast(`${ver}安装包已就绪`, 'success', {
              label: '查看并安装',
              onClick: openUpdateDialog,
            });
          }
        })
        .catch(() => {
          // 下次轮询自动恢复或由用户打开弹窗手动重试。
        });
    }, 400);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [backendOnline, updateDownloadState, setUpdateDownload, showToast, openUpdateDialog]);

  return (
    <div className="app-shell" data-collapsed={collapsed}>
      <AppTopbar />
      <AppSidebar />
      <main className="app-workspace">
        {stageOrder.map((key) => {
          const View = views[key];
          return (
            <StagePane key={key} active={activeStage === key}>
              <View active={activeStage === key} />
            </StagePane>
          );
        })}
      </main>
      <ClipboardSniffCard />
      <RssAddDialog />
      <TorrentDownloadDialog />
      <UpdateDialog />
      <ContextMenu />
      <StatusToast />
    </div>
  );
}
