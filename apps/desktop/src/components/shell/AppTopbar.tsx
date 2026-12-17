import { useEffect, useRef, useState } from 'react';
import { Check, ClipboardPaste, ClipboardCheck, Magnet, Moon, PanelLeft, Plus, ShieldCheck, Sun } from 'lucide-react';
import appIcon from '@/assets/app-icon.svg';
import { isWindowMaximized, windowAction } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import { OmniSearch } from './OmniSearch';
import { stages } from './navigation';

function QuickCreate() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const listen = useAppStore((s) => s.settings.clipboard_sniff_enabled);
  const toggle = useAppStore((s) => s.toggleClipboardSniff);
  const grab = useAppStore((s) => s.triggerClipboardGrab);
  const torrent = useAppStore((s) => s.openTorrentDialog);
  const active = useAppStore((s) => s.activeStage);
  useEffect(() => setOpen(false), [active]);
  useEffect(() => {
    if (!open) return;
    ref.current?.querySelector<HTMLButtonElement>('div > [role="menuitem"]')?.focus();
    const outside = (event: PointerEvent) => {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  return <div className="quick-create" ref={ref}
    onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}
    onKeyDown={(e) => {
      if (e.key === 'Escape' && open) {
        e.preventDefault();
        button.current?.focus();
        setOpen(false);
      }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (!open) { setOpen(true); return; }
        const items = [...e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menu"] button')];
        const i = items.indexOf(document.activeElement as HTMLButtonElement);
        items[(i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus();
      }
    }}>
    <button ref={button} className="icon-btn-30" aria-label="快捷新建" title="快捷新建"
      aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}><Plus /></button>
    {open && <div role="menu" aria-label="快捷新建" className="quick-menu" onClick={() => setOpen(false)}>
      <button role="menuitem" onClick={() => torrent()}><Magnet />新建磁力 / 种子</button>
      <button role="menuitem" onClick={grab}><ClipboardPaste />抓取剪贴板链接</button>
      <button role="menuitemcheckbox" aria-checked={listen} onClick={() => void toggle()}>
        <ClipboardCheck />自动监听剪贴板<span>{listen && <Check strokeWidth={3} />}</span>
      </button>
    </div>}
  </div>;
}

function WindowButtons() {
  const [maximized, setMaximized] = useState(false);
  useEffect(() => {
    const sync = () => void isWindowMaximized().then(setMaximized);
    sync();
    window.addEventListener('resize', sync);
    return () => window.removeEventListener('resize', sync);
  }, []);
  const resize = maximized ? '还原' : '最大化';
  return <div className="window-actions">
    <button title="最小化" aria-label="最小化" onClick={() => void windowAction('minimize')}>
      <svg viewBox="0 0 12 12"><path d="M1 6.5H11" /></svg>
    </button>
    <button title={resize} aria-label={resize} onClick={() => void windowAction('toggleMaximize').then(setMaximized)}>
      <svg viewBox="0 0 12 12">{maximized
        ? <path d="M3.5 3.5v-2h7v7h-2M1.5 3.5h7v7h-7z" />
        : <rect x="1.5" y="1.5" width="9" height="9" rx="1.5" />}</svg>
    </button>
    <button title="关闭并隐藏至托盘" aria-label="关闭并隐藏至托盘" onClick={() => void windowAction('hideToTray')}>
      <svg viewBox="0 0 12 12"><path d="m1.5 1.5 9 9m0-9-9 9" /></svg>
    </button>
  </div>;
}

function ProxySwitch() {
  const online = useAppStore((s) => s.backendOnline);
  const { proxy_enabled, proxy_follow_system, proxy_url } = useAppStore((s) => s.settings);
  const system = useAppStore((s) => s.systemProxyAddress);
  const toggle = useAppStore((s) => s.toggleProxyQuick);
  const address = proxy_follow_system ? system : proxy_url;
  const port = address?.match(/:(\d+)\/?$/)?.[1];
  const label = !online ? '等待连接' : !proxy_enabled ? '直连' : proxy_follow_system
    ? system === '' ? '系统直连' : '系统代理' : '手动代理';
  return <button className="proxy-switch" disabled={!online} aria-pressed={proxy_enabled}
    title={online ? (proxy_enabled ? '切换为直连' : '启用代理') : '正在连接本地服务'} onClick={() => void toggle()}>
    <ShieldCheck size={14} />{label}{proxy_enabled && port && <span className="numeric">:{port}</span>}
  </button>;
}

export function AppTopbar() {
  const stage = useAppStore((s) => s.activeStage);
  const collapsed = useAppStore((s) => s.sidebarCollapsed);
  const collapse = useAppStore((s) => s.setSidebarCollapsed);
  const dark = useAppStore((s) => s.resolvedTheme === 'dark');
  const toggle = useAppStore((s) => s.quickToggleTheme);
  const label = dark ? '切换到浅色主题' : '切换到深色主题';
  const sidebarLabel = collapsed ? '展开侧栏' : '收起侧栏';
  return <header className="app-topbar" data-tauri-drag-region>
    <div className="topbar-left" data-tauri-drag-region>
      <div className="brand" data-tauri-drag-region>
        <span className="brand-mark" aria-hidden="true">
          <img src={appIcon} alt="" width="28" height="28" />
        </span>
        <strong className="brand-wordmark">
          <span className="brand-every">Every</span>{' '}
          <span className="brand-downloader">Downloader</span>
        </strong>
      </div>
      <button
        className="icon-btn-30 sidebar-toggle"
        title={sidebarLabel}
        aria-label={sidebarLabel}
        aria-expanded={!collapsed}
        onClick={() => collapse(!collapsed)}
      >
        <PanelLeft />
      </button>
      <span className="topbar-sep" aria-hidden="true" />
      <h1 data-tauri-drag-region>{stages[stage].title}</h1>
    </div>
    <OmniSearch />
    <div className="topbar-tools">
      <ProxySwitch />
      <QuickCreate />
      <button className="icon-btn-30" title={label} aria-label={label} onClick={toggle}>{dark ? <Sun /> : <Moon />}</button>
      <WindowButtons />
    </div>
  </header>;
}
