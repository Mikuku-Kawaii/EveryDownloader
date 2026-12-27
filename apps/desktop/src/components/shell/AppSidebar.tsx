import { Activity, ArrowUpCircle } from 'lucide-react';
import type { NavStageKey } from '@/types/api';
import { useAppStore } from '@/store/useAppStore';
import { stageOrder, stages } from './navigation';
import { SidebarTransferCard } from './SidebarTransferCard';

function NavItem({ stage }: { stage: NavStageKey }) {
  const active = useAppStore((s) => s.activeStage === stage && (stage !== 'settings' || s.settingsSection !== 'engines'));
  const navigate = useAppStore((s) => s.setActiveStage);
  const count = useAppStore((s) => stage === 'transfers' ? s.taskSummary.active_count : 0);
  const { icon: Icon, title } = stages[stage];
  const shortcut = 'Ctrl+' + ((stageOrder.indexOf(stage) + 1) % 10);
  return <button className="nav-item" aria-label={title} aria-current={active ? 'page' : undefined}
    aria-keyshortcuts={shortcut} title={title + '  ' + shortcut} onClick={() => stage === 'settings' ? useAppStore.getState().openSettings() : navigate(stage)}>
    <Icon /><span className="rail-text">{title}</span>
    {count > 0 && <span className="nav-count numeric">{count}</span>}
  </button>;
}

export function AppSidebar() {
  const ready = useAppStore((s) => s.engines.filter((engine) => engine.installed).length);
  const openSettings = useAppStore((s) => s.openSettings);
  const openUpdateDialog = useAppStore((s) => s.openUpdateDialog);
  const updateInfo = useAppStore((s) => s.updateInfo);
  const updateDownload = useAppStore((s) => s.updateDownload);
  const health = useAppStore((s) => s.activeStage === 'settings' && s.settingsSection === 'engines');
  const hasUpdate = Boolean(updateInfo?.update_available && updateInfo.latest_version);
  const isReady = updateDownload?.state === 'ready' || Boolean(updateInfo?.downloaded_path);
  return <aside className="app-sidebar">
    <nav aria-label="主导航">
      <section><h2>发现与探索</h2>
        <NavItem stage="home" /><NavItem stage="anime" /><NavItem stage="movie" /><NavItem stage="audio" />
        <NavItem stage="games" />
      </section>
      <section><h2>解析与资源库</h2>
        <NavItem stage="sniffer" /><NavItem stage="converter" /><NavItem stage="archives" />
      </section>
      <section><h2>任务与归档</h2>
        <NavItem stage="transfers" />
        <SidebarTransferCard />
      </section>
    </nav>
    <footer>
      {hasUpdate && (
        <button
          className="nav-item nav-update"
          aria-label={isReady ? `安装新版本 v${updateInfo?.latest_version}` : `发现新版本 v${updateInfo?.latest_version}`}
          title={`发现新版本 v${updateInfo?.latest_version}（点击查看详情）`}
          onClick={openUpdateDialog}
        >
          <ArrowUpCircle />
          <span className="rail-text">{isReady ? '安装新版本' : '发现新版本'}</span>
          <span className="update-pill numeric">v{updateInfo?.latest_version}</span>
        </button>
      )}
      <button className="nav-item nav-health" aria-current={health ? 'page' : undefined} aria-label="引擎与来源健康" title={`引擎与来源健康 · ${ready}/6 已就绪`}
        onClick={() => openSettings('engines')}>
        <Activity /><span className="rail-text">引擎与来源健康</span>
        <span className="rail-text numeric ready-pill" data-ready={ready > 0}>{ready}/6</span>
      </button>
      <NavItem stage="settings" />
    </footer>
  </aside>;
}
