import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, CircleCheck, CircleX, Info, X } from 'lucide-react';
import { useAppStore, type ToastState } from '@/store/useAppStore';

const icons = { info: Info, warn: AlertTriangle, success: CircleCheck, error: CircleX };

function ToastItem({ toast }: { toast: ToastState }) {
  const hide = useAppStore((s) => s.hideToast);
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const actionList = toast.actions?.length ? toast.actions : toast.action ? [toast.action] : [];
  const defaultMs =
    toast.durationMs ?? (actionList.length > 0 || toast.level === 'error' || toast.level === 'warn' ? 6000 : 4000);
  const remaining = useRef(defaultMs);
  const Icon = icons[toast.level];

  useEffect(() => {
    if (hovered || focused) return;
    const start = performance.now();
    const timer = window.setTimeout(() => hide(toast.id), remaining.current);
    return () => {
      window.clearTimeout(timer);
      remaining.current -= performance.now() - start;
    };
  }, [hovered, focused, hide, toast.id]);

  return (
    <div
      className={'status-toast' + (actionList.length > 0 ? ' has-actions' : '')}
      role={toast.level === 'error' ? 'alert' : 'status'}
      data-level={toast.level}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setFocused(false);
      }}
    >
      <span className="toast-icon-badge" aria-hidden="true">
        <Icon size={15} />
      </span>
      <div className="toast-content">
        <span>{toast.message}</span>
        {actionList.length > 0 && (
          <div className="toast-actions">
            {actionList.map((act) => (
              <button
                type="button"
                key={act.label}
                className="ml-button sm"
                onClick={() => {
                  hide(toast.id);
                  act.onClick();
                }}
              >
                {act.label}
              </button>
            ))}
          </div>
        )}
      </div>
      <button type="button" className="icon-btn-30" aria-label="关闭通知" onClick={() => hide(toast.id)}>
        <X />
      </button>
    </div>
  );
}

function toastHost() {
  const dialogs = document.querySelectorAll('dialog[open]');
  return dialogs[dialogs.length - 1] ?? document.body;
}

/** 挂在当前模态框内，确保 Top Layer 上的按钮也能获得焦点和点击。 */
function ToastStack({ items }: { items: ToastState[] }) {
  const [host, setHost] = useState(toastHost);
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    setHost(toastHost());
  }, [items]);
  useLayoutEffect(() => {
    const sync = () => setHost(toastHost());
    const observer = new MutationObserver(sync);
    observer.observe(document.body, { subtree: true, attributes: true, attributeFilter: ['open'], childList: true });
    sync();
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const stack = ref.current;
    if (!stack) return;
    try {
      if (typeof stack.showPopover === 'function') stack.showPopover();
      else stack.removeAttribute('popover');
    } catch {
      stack.removeAttribute('popover');
    }
  }, [host]);
  return createPortal(
    <div className="toast-stack" ref={ref} popover="manual" aria-label="操作通知">
      {items.map((item) => (
        <ToastItem key={item.id} toast={item} />
      ))}
    </div>,
    host,
  );
}

export function StatusToast() {
  const items = useAppStore((s) => s.toasts);
  return items.length > 0 ? <ToastStack items={items} /> : null;
}
