import {
  Disc3,
  Download,
  Film,
  Minus,
  Moon,
  Play,
  Settings,
  Square,
  Sun,
  Tv,
  X,
} from 'lucide-react';
import { windowAction } from '@/api/client';
import { type StageKey, useAppStore } from '@/store/useAppStore';

const TABS: Array<{ key: StageKey; label: string; icon: typeof Tv }> = [
  { key: 'anime', label: '动画', icon: Tv },
  { key: 'movie', label: '电影·字幕', icon: Film },
  { key: 'audio', label: '专辑·音频', icon: Disc3 },
  { key: 'streaming', label: '流媒体', icon: Play },
];

function formatProxyBadge(enabled: boolean, proxyUrl: string): string {
  if (!enabled) return '直连模式';
  try {
    const u = new URL(proxyUrl);
    return u.port ? `代理 :${u.port}` : `代理 ${u.hostname}`;
  } catch {
    return '代理已开';
  }
}

export function TabBar() {
  const activeStage = useAppStore((s) => s.activeStage);
  const setActiveStage = useAppStore((s) => s.setActiveStage);
  const resolvedTheme = useAppStore((s) => s.resolvedTheme);
  const quickToggleTheme = useAppStore((s) => s.quickToggleTheme);
  const settings = useAppStore((s) => s.settings);
  const toggleProxyQuick = useAppStore((s) => s.toggleProxyQuick);
  const setSettingsDialogOpen = useAppStore((s) => s.setSettingsDialogOpen);
  const backendOnline = useAppStore((s) => s.backendOnline);
  const showToast = useAppStore((s) => s.showToast);

  const handleWindowControl = async (action: 'minimize' | 'toggleMaximize' | 'hideToTray') => {
    const handled = await windowAction(action);
    if (!handled && action === 'hideToTray') {
      showToast('桌面客户端模式下关闭窗口将最小化至系统托盘挂机下载');
    }
  };

  return (
    <header className="ed-tabbar" data-tauri-drag-region>
      <div className="tabbar-left">
        <div className="brand" data-tauri-drag-region>
          <div className="brand-mark" aria-hidden="true">
            <Download />
          </div>
          <span className="brand-title">EveryDownloader</span>
        </div>

        <nav className="folder-tabs" role="tablist" aria-label="媒体便签页">
          {TABS.map(({ key, label, icon: Icon }) => {
            const selected = activeStage === key;
            return (
              <button
                key={key}
                type="button"
                className="folder-tab"
                role="tab"
                aria-selected={selected}
                onClick={() => setActiveStage(key)}
              >
                <svg className="tab-curve-l" viewBox="0 0 10 10" aria-hidden="true">
                  <path d="M10 0 L10 10 L0 10 A10 10 0 0 0 10 0 Z" fill="var(--ed-bg-canvas)" />
                </svg>
                <Icon />
                <span>{label}</span>
                <svg className="tab-curve-r" viewBox="0 0 10 10" aria-hidden="true">
                  <path d="M0 0 L0 10 L10 10 A10 10 0 0 1 0 0 Z" fill="var(--ed-bg-canvas)" />
                </svg>
              </button>
            );
          })}
        </nav>
      </div>

      <div className="tabbar-right">
        {!backendOnline && (
          <span className="badge dot warn" title="本地控制面 Sidecar 尚未连接">
            核心离线
          </span>
        )}

        <button
          type="button"
          className={`badge dot ${settings.proxy_enabled ? 'success' : ''}`}
          style={{ cursor: 'pointer' }}
          title="点击切换本地代理 / 直连模式"
          onClick={() => void toggleProxyQuick()}
        >
          {formatProxyBadge(settings.proxy_enabled, settings.proxy_url)}
        </button>

        <button
          type="button"
          className="icon-btn-30"
          title={resolvedTheme === 'dark' ? '切换为亮色模式' : '切换为暗色模式'}
          aria-label={resolvedTheme === 'dark' ? '切换为亮色模式' : '切换为暗色模式'}
          onClick={quickToggleTheme}
        >
          {resolvedTheme === 'dark' ? <Sun /> : <Moon />}
        </button>

        <button
          type="button"
          className="icon-btn-30"
          title="设置与核心引擎中心"
          aria-label="打开设置"
          onClick={() => setSettingsDialogOpen(true)}
        >
          <Settings />
        </button>

        <div className="win-controls" aria-label="窗口控制">
          <button
            type="button"
            aria-label="最小化"
            onClick={() => void handleWindowControl('minimize')}
          >
            <Minus />
          </button>
          <button
            type="button"
            aria-label="最大化"
            onClick={() => void handleWindowControl('toggleMaximize')}
          >
            <Square />
          </button>
          <button
            type="button"
            className="win-close"
            aria-label="最小化到托盘"
            onClick={() => void handleWindowControl('hideToTray')}
          >
            <X />
          </button>
        </div>
      </div>
    </header>
  );
}
