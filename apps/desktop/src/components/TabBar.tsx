import { useEffect, useRef, useState } from 'react';
import {
  Copy,
  Disc3,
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
import appIconUrl from '@/assets/app-icon.svg';
import { isWindowMaximized, windowAction } from '@/api/client';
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

interface TabBarProps {
  maximized: boolean;
  onMaximizedChange: (next: boolean) => void;
}

export function TabBar({ maximized, onMaximizedChange }: TabBarProps) {
  const activeStage = useAppStore((s) => s.activeStage);
  const setActiveStage = useAppStore((s) => s.setActiveStage);
  const resolvedTheme = useAppStore((s) => s.resolvedTheme);
  const quickToggleTheme = useAppStore((s) => s.quickToggleTheme);
  const settings = useAppStore((s) => s.settings);
  const toggleProxyQuick = useAppStore((s) => s.toggleProxyQuick);
  const openSettingsDialog = useAppStore((s) => s.openSettingsDialog);
  const backendOnline = useAppStore((s) => s.backendOnline);
  const showToast = useAppStore((s) => s.showToast);

  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const [draggingHint, setDraggingHint] = useState(false);

  // 同步窗口最大化状态（窗口缩放时实时更新还原图标与外边框）
  useEffect(() => {
    let alive = true;
    const sync = () => {
      void isWindowMaximized().then((m) => {
        if (alive) onMaximizedChange(m);
      });
    };
    sync();
    window.addEventListener('resize', sync);
    return () => {
      alive = false;
      window.removeEventListener('resize', sync);
    };
  }, [onMaximizedChange]);

  const handleWindowControl = async (action: 'minimize' | 'toggleMaximize' | 'hideToTray') => {
    const res = await windowAction(action);
    if (action === 'toggleMaximize') {
      const m = await isWindowMaximized();
      onMaximizedChange(m);
    } else if (!res && action === 'hideToTray') {
      showToast('桌面客户端模式下关闭窗口将最小化至系统托盘挂机下载');
    }
  };

  /**
   * 显式处理标题栏空白处拖拽（兼容双击最大化/还原，消除 Tauri data-tauri-drag-region 嵌套盲区）
   */
  const handleDragMouseDown = (e: React.MouseEvent<HTMLElement>) => {
    if (e.button !== 0) return;
    if (e.detail === 2) {
      void handleWindowControl('toggleMaximize');
      return;
    }
    setDraggingHint(true);
    void windowAction('startDragging').finally(() => setDraggingHint(false));
  };

  /** ARIA Tablist 键盘方向键切换（ArrowLeft / ArrowRight / Home / End） */
  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, idx: number) => {
    let nextIdx: number | null = null;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % TABS.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + TABS.length) % TABS.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = TABS.length - 1;
    if (nextIdx !== null) {
      e.preventDefault();
      setActiveStage(TABS[nextIdx].key);
      tabRefs.current[nextIdx]?.focus();
    }
  };

  return (
    <header className="ed-tabbar" data-tauri-drag-region data-dragging={draggingHint ? 'true' : undefined}>
      {/* 品牌区：整块可拖拽、双击最大化/还原 */}
      <div
        className="brand"
        data-tauri-drag-region
        onMouseDown={handleDragMouseDown}
      >
        <div className="brand-mark" aria-hidden="true">
          <img src={appIconUrl} alt="" draggable={false} />
        </div>
        <span className="brand-title">EveryDownloader</span>
      </div>

      {/* 方案 A 物理便签页组（仅按钮本身点击切页，顶部 8px 与缝隙透传拖拽） */}
      <nav
        className="folder-tabs"
        role="tablist"
        aria-label="媒体便签页"
        data-tauri-drag-region
        onMouseDown={(e) => {
          if (e.target === e.currentTarget) handleDragMouseDown(e);
        }}
      >
        {TABS.map(({ key, label, icon: Icon }, idx) => {
          const selected = activeStage === key;
          return (
            <button
              key={key}
              ref={(el) => {
                tabRefs.current[idx] = el;
              }}
              type="button"
              className="folder-tab"
              role="tab"
              aria-selected={selected}
              tabIndex={selected ? 0 : -1}
              onClick={() => setActiveStage(key)}
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
            >
              {/* 左侧单笔连续相切外翻底角（精确对齐 x=0.5 竖边与 y=44.5 底线） */}
              <svg className="tab-curve-l" viewBox="0 0 11 10" aria-hidden="true">
                <path
                  d="M11 0 L10.5 0 A9.5 9.5 0 0 1 1 9.5 L0 9.5 L0 10 L11 10 Z"
                  fill="var(--ed-bg-canvas)"
                />
                <path
                  d="M0 9.5 L1 9.5 A9.5 9.5 0 0 0 10.5 0"
                  fill="none"
                  stroke="var(--ed-border-shell)"
                  strokeWidth="1"
                  shapeRendering="geometricPrecision"
                />
              </svg>
              <Icon />
              <span>{label}</span>
              {/* 右侧单笔连续相切外翻底角（精确对齐 x=W-0.5 竖边与 y=44.5 底线） */}
              <svg className="tab-curve-r" viewBox="0 0 11 10" aria-hidden="true">
                <path
                  d="M0 0 L0.5 0 A9.5 9.5 0 0 0 10 9.5 L11 9.5 L11 10 L0 10 Z"
                  fill="var(--ed-bg-canvas)"
                />
                <path
                  d="M0.5 0 A9.5 9.5 0 0 0 10 9.5 L11 9.5"
                  fill="none"
                  stroke="var(--ed-border-shell)"
                  strokeWidth="1"
                  shapeRendering="geometricPrecision"
                />
              </svg>
            </button>
          );
        })}
      </nav>

      {/* 独立弹性窗口拖拽空白区：完整覆盖便签页与右侧操作区之间全部空白 */}
      <div
        className="tabbar-drag-spacer"
        data-tauri-drag-region
        onMouseDown={handleDragMouseDown}
      />

      {/* 右侧状态与窗口控制区 */}
      <div
        className="tabbar-right"
        data-tauri-drag-region
        onMouseDown={(e) => {
          if (e.target === e.currentTarget) handleDragMouseDown(e);
        }}
      >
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
          onClick={() => openSettingsDialog('general')}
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
            aria-label={maximized ? '还原窗口' : '最大化'}
            title={maximized ? '还原窗口' : '最大化'}
            onClick={() => void handleWindowControl('toggleMaximize')}
          >
            {maximized ? <Copy style={{ transform: 'scaleX(-1)' }} /> : <Square />}
          </button>
          <button
            type="button"
            className="win-close"
            aria-label="最小化到托盘"
            title="最小化到系统托盘"
            onClick={() => void handleWindowControl('hideToTray')}
          >
            <X />
          </button>
        </div>
      </div>
    </header>
  );
}
