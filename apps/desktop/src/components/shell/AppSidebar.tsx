import { Activity, PanelLeft } from 'lucide-react';
import appIcon from '@/assets/app-icon.svg';
import type { NavStageKey } from '@/types/api';
import { useAppStore } from '@/store/useAppStore';
import { stageOrder, stages } from './navigation';
import { SidebarTransferCard } from './SidebarTransferCard';

function NavItem({ stage }: { stage: NavStageKey }) {
  const active = useAppStore((s) => s.activeStage === stage && (stage !== 'settings' || s.settingsSection !== 'engines'));
  const navigate = useAppStore((s) => s.setActiveStage);
  const count = useAppStore((s) => stage === 'transfers' ? s.taskSummary.active_count : 0);
  const { icon: Icon, title } = stages[stage];
  const shortcut = 'Ctrl+' + (stageOrder.indexOf(stage) + 1);
  return <button className="nav-item" aria-label={title} aria-current={active ? 'page' : undefined}
    aria-keyshortcuts={shortcut} title={title + '  ' + shortcut} onClick={() => stage === 'settings' ? useAppStore.getState().openSettings() : navigate(stage)}>
    <Icon /><span className="rail-text">{title}</span>
    {count > 0 && <span className="nav-count numeric">{count}</span>}
  </button>;
}

export function AppSidebar() {
  const collapsed = useAppStore((s) => s.sidebarCollapsed);
  const collapse = useAppStore((s) => s.setSidebarCollapsed);
  const ready = useAppStore((s) => s.engines.filter((engine) => engine.installed).length);
  const openSettings = useAppStore((s) => s.openSettings);
  const health = useAppStore((s) => s.activeStage === 'settings' && s.settingsSection === 'engines');
  const label = collapsed ? '展开侧栏' : '收起侧栏';
  return <aside className="app-sidebar">
    <div className="brand" data-tauri-drag-region>
      <img src={appIcon} alt="" width="24" height="24" />
      <strong className="rail-text">Every Downloader</strong>
      <button className="icon-btn-30" title={label} aria-label={label} aria-expanded={!collapsed}
        onClick={() => collapse(!collapsed)}><PanelLeft /></button>
    </div>
    <nav aria-label="主导航">
      <section><h2>发现与探索</h2>
        <NavItem stage="home" /><NavItem stage="anime" /><NavItem stage="movie" /><NavItem stage="audio" />
      </section>
      <section><h2>解析与资源库</h2>
        <NavItem stage="sniffer" /><NavItem stage="archives" />
      </section>
      <section><h2>任务与归档</h2>
        <NavItem stage="transfers" />
        <SidebarTransferCard />
      </section>
    </nav>
    <footer>
      <button className="nav-item nav-health" aria-current={health ? 'page' : undefined} aria-label="引擎与来源健康" title={`引擎与来源健康 · ${ready}/6 已就绪`}
        onClick={() => openSettings('engines')}>
        <Activity /><span className="rail-text">引擎与来源健康</span>
        <span className="rail-text numeric ready-pill" data-ready={ready > 0}>{ready}/6</span>
      </button>
      <NavItem stage="settings" />
    </footer>
  </aside>;
}
