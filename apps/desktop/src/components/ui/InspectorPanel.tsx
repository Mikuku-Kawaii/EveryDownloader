import { X } from 'lucide-react';
import { useLayoutEffect, useRef, type ReactNode } from 'react';

export function InspectorPanel({
  title,
  width = 360,
  children,
  footer,
  onClose,
  drawerOpen = true,
}: {
  drawerOpen?: boolean;
  title: string;
  width?: 340 | 360 | 380;
  children: ReactNode;
  footer?: ReactNode;
  onClose?: () => void;
}) {
  const panel = useRef<HTMLElement>(null);
  const interactive = drawerOpen && !!onClose;
  useLayoutEffect(() => {
    const element = panel.current;
    const list = element?.previousElementSibling;
    if (!interactive || !element || !(list instanceof HTMLElement)) return;
    const narrow = window.matchMedia('(width < 1160px)');
    const origin = document.activeElement;
    const sync = () => {
      list.inert = narrow.matches;
      if (narrow.matches) element.querySelector<HTMLButtonElement>('header button')?.focus();
    };
    sync();
    narrow.addEventListener('change', sync);
    return () => {
      narrow.removeEventListener('change', sync);
      list.inert = false;
      if (narrow.matches && origin instanceof HTMLElement && list.contains(origin)) origin.focus();
    };
  }, [interactive]);
  return (
    <>
      <aside ref={panel} className="inspector-panel ed-card" data-width={width} aria-label={title}>
        <header>
          <h2>{title}</h2>
          {onClose && (
            <button type="button" className="icon-btn-30" aria-label="关闭详情" onClick={onClose}>
              <X />
            </button>
          )}
        </header>
        <div className="inspector-body">{children}</div>
        {footer && <footer>{footer}</footer>}
      </aside>
      {interactive && <div className="inspector-backdrop" aria-hidden onClick={onClose} />}
    </>
  );
}
