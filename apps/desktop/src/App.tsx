import { useEffect, useState, type ReactNode } from 'react';
import { api, connectTaskWebSocket, initApiConnection } from '@/api/client';
import { AsmrTreeDialog } from '@/components/AsmrTreeDialog';
import { ClipboardSniffBar } from '@/components/ClipboardSniffBar';
import { OmniBar } from '@/components/OmniBar';
import { RssAddDialog } from '@/components/RssAddDialog';
import { SettingsDialog } from '@/components/SettingsDialog';
import { TabBar } from '@/components/TabBar';
import { TorrentDownloadDialog } from '@/components/TorrentDownloadDialog';
import { TransferDock } from '@/components/TransferDock';
import { AnimeStage } from '@/stages/AnimeStage';
import { AudioStage } from '@/stages/AudioStage';
import { CloudStage } from '@/stages/CloudStage';
import { MovieStage } from '@/stages/MovieStage';
import { StreamingStage } from '@/stages/StreamingStage';
import { useAppStore } from '@/store/useAppStore';

/** 首次进入才挂载页面，之后保留已经渲染的列表和用户选择。 */
function StagePane({ active, children }: { active: boolean; children: ReactNode }) {
  const [visited, setVisited] = useState(active);
  useEffect(() => { if (active) setVisited(true); }, [active]);
  return <div className={active ? 'stage-pane is-active' : 'stage-pane'} hidden={!active}>
    {(active || visited) && children}
  </div>;
}

export function App() {
  const backendOnline = useAppStore((s) => s.backendOnline);
  const watchSystemProxy = useAppStore((s) => s.backendOnline && (s.settingsDialogOpen || (s.settings.proxy_enabled && s.settings.proxy_follow_system)));
  const setSystemProxyAddress = useAppStore((s) => s.setSystemProxyAddress);
  const activeStage = useAppStore((s) => s.activeStage);
  const toast = useAppStore((s) => s.toast);
  const loadInitialData = useAppStore((s) => s.loadInitialData);
  const applyTasksSnapshot = useAppStore((s) => s.applyTasksSnapshot);
  const upsertTask = useAppStore((s) => s.upsertTask);
  const removeTaskFromState = useAppStore((s) => s.removeTaskFromState);
  const setWsConnected = useAppStore((s) => s.setWsConnected);
  const showToast = useAppStore((s) => s.showToast);
  const syncSystemTheme = useAppStore((s) => s.syncSystemTheme);

  const [maximized, setMaximized] = useState(false);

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

  return (
    <div className="ed-shell" data-maximized={maximized ? 'true' : 'false'}>
      <TabBar maximized={maximized} onMaximizedChange={setMaximized} />

      <main className="ed-stage-sheet">
        <div className="ed-scroll">
          <div className="stage-inner">
            <ClipboardSniffBar />
            <OmniBar />

            <StagePane active={activeStage === 'anime'}><AnimeStage active={activeStage === 'anime'} /></StagePane>
            <StagePane active={activeStage === 'movie'}><MovieStage active={activeStage === 'movie'} /></StagePane>
            <StagePane active={activeStage === 'audio'}><AudioStage active={activeStage === 'audio'} /></StagePane>
            <StagePane active={activeStage === 'streaming'}><StreamingStage active={activeStage === 'streaming'} /></StagePane>
            <StagePane active={activeStage === 'cloud'}><CloudStage active={activeStage === 'cloud'} /></StagePane>
          </div>
        </div>

        <TransferDock />
      </main>

      <AsmrTreeDialog />
      <SettingsDialog />
      <RssAddDialog />
      <TorrentDownloadDialog />

      <div
        className={`ml-toast ${toast.visible ? 'show' : ''}`}
        role="status"
        aria-live="polite"
      >
        {toast.level !== 'info' && (
          <span
            className={`badge dot ${
              toast.level === 'success' ? 'success' : toast.level === 'warn' ? 'warn' : 'danger'
            }`}
            style={{ padding: '2px 6px' }}
          >
            {toast.level === 'success' ? '完成' : toast.level === 'warn' ? '提示' : '异常'}
          </span>
        )}
        <span>{toast.message}</span>
      </div>
    </div>
  );
}
