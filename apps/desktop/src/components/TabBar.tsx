import { useEffect, useRef, useState } from 'react';
import {
  Check,
  ClipboardPaste,
  Cloud,
  Copy,
  Disc3,
  Film,
  Magnet,
  Minus,
  Moon,
  Play,
  Plus,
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
  { key: 'cloud', label: '网盘解析', icon: Cloud },
];

function formatProxyBadge(enabled: boolean, proxyUrl: string | null, followSystem: boolean): string {
  if (!enabled) return '直连模式';
  if (followSystem && proxyUrl === null) return '跟随系统';
  if (followSystem && !proxyUrl) return '系统 · 直连';
  const label = followSystem ? '系统代理' : '代理';
  try {
    const u = new URL(proxyUrl ?? '');
    return u.port ? `${label} :${u.port}` : `${label} ${u.hostname}`;
  } catch {
    return label;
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
  const systemProxyAddress = useAppStore((s) => s.systemProxyAddress);
  const proxyAddress = settings.proxy_follow_system ? systemProxyAddress : settings.proxy_url;
  const toggleProxyQuick = useAppStore((s) => s.toggleProxyQuick);
  const openSettingsDialog = useAppStore((s) => s.openSettingsDialog);
  const openTorrentDialog = useAppStore((s) => s.openTorrentDialog);
  const triggerClipboardGrab = useAppStore((s) => s.triggerClipboardGrab);
  const toggleClipboardSniff = useAppStore((s) => s.toggleClipboardSniff);
  const backendOnline = useAppStore((s) => s.backendOnline);
  const showToast = useAppStore((s) => s.showToast);

  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const addMenuRef = useRef<HTMLDivElement | null>(null);
  const [draggingHint, setDraggingHint] = useState(false);
  const [addMenuOpen, setAddMenuOpen] = useState(false);

  // 点击外部或按 Esc 自动收起顶部 + 新建菜单
  useEffect(() => {
    if (!addMenuOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      if (addMenuRef.current && !addMenuRef.current.contains(e.target as Node)) {
        setAddMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setAddMenuOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [addMenuOpen]);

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
        <span className="brand-title">Every Downloader</span>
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

        {/* 标签栏末尾 + 快捷新建入口（支持 Torrent / 磁力下载与剪贴板抓取） */}
        <div className="tabbar-add-wrap" ref={addMenuRef}>
          <button
            type="button"
            className="tabbar-add-btn"
            aria-label="新建下载或抓取剪贴板"
            aria-haspopup="menu"
            aria-expanded={addMenuOpen}
            title="新建 Torrent 下载 / 抓取剪贴板"
            onClick={() => setAddMenuOpen((v) => !v)}
          >
            <Plus />
          </button>

          {addMenuOpen && (
            <div className="tabbar-add-menu view-swap-enter" role="menu" aria-label="快捷新建菜单">
              <button
                type="button"
                className="tabbar-add-item"
                role="menuitem"
                onClick={() => {
                  setAddMenuOpen(false);
                  openTorrentDialog('');
                }}
              >
                <span className="tabbar-add-icon">
                  <Magnet />
                </span>
                <span className="tabbar-add-text">
                  <strong>Torrent / 磁力下载</strong>
                  <small>粘贴 magnet:?、.torrent 链接或选择种子文件</small>
                </span>
              </button>

              <button
                type="button"
                className="tabbar-add-item"
                role="menuitem"
                onClick={() => {
                  setAddMenuOpen(false);
                  triggerClipboardGrab();
                }}
              >
                <span className="tabbar-add-icon">
                  <ClipboardPaste />
                </span>
                <span className="tabbar-add-text">
                  <strong>抓取剪贴板链接</strong>
                  <small>立即识别磁力、种子、流媒体或网盘分享</small>
                </span>
              </button>

              <div className="tabbar-add-divider" role="separator" />

              <button
                type="button"
                className="tabbar-add-item"
                role="menuitemcheckbox"
                aria-checked={settings.clipboard_sniff_enabled}
                onClick={() => {
                  void toggleClipboardSniff();
                }}
              >
                <span className={`tabbar-add-check${settings.clipboard_sniff_enabled ? ' is-on' : ''}`}>
                  {settings.clipboard_sniff_enabled && <Check />}
                </span>
                <span className="tabbar-add-text">
                  <strong>自动监听剪贴板</strong>
                  <small>{settings.clipboard_sniff_enabled ? '复制链接后自动弹出捕获提示' : '已暂停自动监听'}</small>
                </span>
              </button>
            </div>
          )}
        </div>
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
          className={`badge dot ${settings.proxy_enabled && proxyAddress ? 'success' : ''}`}
          style={{ cursor: 'pointer' }}
          disabled={!backendOnline}
          title={settings.proxy_enabled && settings.proxy_follow_system && systemProxyAddress
            ? `当前系统代理 ${systemProxyAddress}，点击切换为直连` : '点击切换代理或直连模式'}
          onClick={() => void toggleProxyQuick()}
        >
          {formatProxyBadge(settings.proxy_enabled, proxyAddress, settings.proxy_follow_system)}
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
