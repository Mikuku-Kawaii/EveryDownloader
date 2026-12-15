import { useLayoutEffect, useRef, type MouseEvent } from 'react';
import { useAppStore, type ContextMenuState } from '@/store/useAppStore';

export function openContextMenu(event: MouseEvent, items: ContextMenuState['items']) {
  if (!items.some((item) => !item.disabled)) return;
  event.preventDefault();
  event.stopPropagation();
  const rect = event.currentTarget.getBoundingClientRect();
  const [x, y] = event.clientX || event.clientY ? [event.clientX, event.clientY] : [rect.left, rect.bottom];
  useAppStore.getState().setContextMenu({ x, y, items });
}

export function ContextMenu() {
  const menu = useAppStore((s) => s.contextMenu);
  const setMenu = useAppStore((s) => s.setContextMenu);
  const ref = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const node = ref.current;
    if (!menu || !node) return;
    const origin = document.activeElement;
    const position = () => {
      node.style.left = Math.max(6, Math.min(menu.x, window.innerWidth - node.offsetWidth - 6)) + 'px';
      node.style.top = Math.max(6, Math.min(menu.y, window.innerHeight - node.offsetHeight - 6)) + 'px';
    };
    const outside = (e: PointerEvent) => { if (!node.contains(e.target as Node)) setMenu(null); };
    position();
    node.querySelector<HTMLButtonElement>('button:enabled')?.focus({ preventScroll: true });
    window.addEventListener('resize', position);
    document.addEventListener('pointerdown', outside, true);
    return () => {
      window.removeEventListener('resize', position);
      document.removeEventListener('pointerdown', outside, true);
      if (origin instanceof HTMLElement && node.contains(document.activeElement)) origin.focus({ preventScroll: true });
    };
  }, [menu, setMenu]);

  if (!menu) return null;
  return <div className="context-menu" role="menu" aria-label="更多操作" ref={ref} onContextMenu={(e) => e.preventDefault()}
    onKeyDown={(e) => {
      if (e.key === 'Escape' || e.key === 'Tab') {
        e.preventDefault();
        setMenu(null);
        return;
      }
      const buttons = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('button:enabled'));
      const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
      const n = buttons.length;
      const index = { ArrowDown: (i + 1) % n, ArrowUp: (i + n - 1) % n, Home: 0, End: n - 1 }[e.key];
      if (index !== undefined) {
        e.preventDefault();
        buttons[index]?.focus();
      }
    }}>
    {menu.items.map((item) => <button type="button" role="menuitem" key={item.label} tabIndex={-1}
      disabled={item.disabled} data-danger={item.danger} onClick={() => { setMenu(null); item.onClick(); }}>
      {item.label}
    </button>)}
  </div>;
}
