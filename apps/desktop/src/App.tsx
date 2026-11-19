import { useEffect, useState } from 'react';
import { connectTaskWebSocket, initApiConnection } from '@/api/client';
import { AsmrTreeDialog } from '@/components/AsmrTreeDialog';
import { OmniBar } from '@/components/OmniBar';
import { RssAddDialog } from '@/components/RssAddDialog';
import { SettingsDialog } from '@/components/SettingsDialog';
import { TabBar } from '@/components/TabBar';
import { TransferDock } from '@/components/TransferDock';
import { AnimeStage } from '@/stages/AnimeStage';
import { AudioStage } from '@/stages/AudioStage';
import { MovieStage } from '@/stages/MovieStage';
import { StreamingStage } from '@/stages/StreamingStage';
import { useAppStore } from '@/store/useAppStore';

export function App() {
  const activeStage = useAppStore((s) => s.activeStage);
  const toast = useAppStore((s) => s.toast);
  const loadInitialData = useAppStore((s) => s.loadInitialData);
  const applyTasksSnapshot = useAppStore((s) => s.applyTasksSnapshot);
  const upsertTask = useAppStore((s) => s.upsertTask);
  const removeTaskFromState = useAppStore((s) => s.removeTaskFromState);
  const setWsConnected = useAppStore((s) => s.setWsConnected);
  const setBackendOnline = useAppStore((s) => s.setBackendOnline);
  const showToast = useAppStore((s) => s.showToast);
  const syncSystemTheme = useAppStore((s) => s.syncSystemTheme);

  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    let disconnectWs: (() => void) | undefined;
    let disposed = false;

    const bootstrap = async () => {
      await initApiConnection();
      if (disposed) return;

      for (let attempt = 0; attempt < 6; attempt++) {
        if (disposed) return;
        await loadInitialData();
        if (useAppStore.getState().backendOnline) break;
        await new Promise((r) => window.setTimeout(r, 600));
      }
      if (disposed) return;

      disconnectWs = connectTaskWebSocket(
        (msg) => {
          if (msg.type === 'snapshot') {
            applyTasksSnapshot(msg.tasks, msg.summary);
          } else if (msg.type === 'task_update') {
            upsertTask(msg.task, msg.summary);
          } else if (msg.type === 'task_deleted') {
            removeTaskFromState(msg.task_id, msg.summary);
          } else if (msg.type === 'toast') {
            showToast(msg.message, msg.level);
          }
        },
        (connected) => {
          setWsConnected(connected);
          if (connected) {
            setBackendOnline(true);
          }
        },
      );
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
      disconnectWs?.();
      mq.removeEventListener('change', onSystemThemeChange);
      window.removeEventListener('storage', onStorage);
    };
  }, [
    loadInitialData,
    applyTasksSnapshot,
    upsertTask,
    removeTaskFromState,
    setWsConnected,
    setBackendOnline,
    showToast,
    syncSystemTheme,
  ]);

  return (
    <div className="ed-shell" data-maximized={maximized ? 'true' : 'false'}>
      <TabBar maximized={maximized} onMaximizedChange={setMaximized} />

      <main className="ed-stage-sheet">
        <div className="ed-scroll">
          <div className="stage-inner">
            <OmniBar />

            {/* 四个主舞台保活挂载：切换便签页时完整保留数据、选中态与筛选状态 */}
            <div hidden={activeStage !== 'anime'}>
              <AnimeStage />
            </div>
            <div hidden={activeStage !== 'movie'}>
              <MovieStage active={activeStage === 'movie'} />
            </div>
            <div hidden={activeStage !== 'audio'}>
              <AudioStage active={activeStage === 'audio'} />
            </div>
            <div hidden={activeStage !== 'streaming'}>
              <StreamingStage active={activeStage === 'streaming'} />
            </div>
          </div>
        </div>

        <TransferDock />
      </main>

      <AsmrTreeDialog />
      <SettingsDialog />
      <RssAddDialog />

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
