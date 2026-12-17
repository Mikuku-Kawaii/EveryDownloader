import {
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from 'react';

export interface SegmentsProps {
  children: ReactNode;
  variant?: 'tabs' | 'pills';
  className?: string;
  ariaLabel?: string;
}

interface PillGeometry {
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * 分段控制器：支持物理滑块指示器（零过冲定位）、隐藏面板恢复自愈及方向键/Home/End 键盘导航。
 */
export function Segments({ children, variant = 'pills', className = '', ariaLabel }: SegmentsProps) {
  const rootRef = useRef<HTMLDivElement>(null);
  const wasReadyRef = useRef(false);
  const rafRef = useRef<number | undefined>(undefined);
  const [geom, setGeom] = useState<PillGeometry | null>(null);
  const [ready, setReady] = useState(false);
  const [animated, setAnimated] = useState(false);
  const [instant, setInstant] = useState(false);

  const measure = useCallback(() => {
    const root = rootRef.current;
    if (!root) return;
    const active = root.querySelector<HTMLButtonElement>("button[aria-pressed='true'], button[aria-selected='true']");
    if (!active || active.offsetWidth <= 0 || active.offsetHeight <= 0) {
      if (wasReadyRef.current) {
        wasReadyRef.current = false;
        setReady(false);
        setAnimated(false);
      }
      return;
    }
    const next: PillGeometry = {
      x: active.offsetLeft,
      y: active.offsetTop,
      w: active.offsetWidth,
      h: active.offsetHeight,
    };
    setGeom((prev) =>
      prev && prev.x === next.x && prev.y === next.y && prev.w === next.w && prev.h === next.h ? prev : next,
    );
    if (!wasReadyRef.current) {
      wasReadyRef.current = true;
      setReady(true);
      if (rafRef.current !== undefined) window.cancelAnimationFrame(rafRef.current);
      rafRef.current = window.requestAnimationFrame(() => setAnimated(true));
    }
  }, []);

  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    measure();

    const resizeObserver =
      typeof ResizeObserver !== 'undefined'
        ? new ResizeObserver(() => {
            measure();
          })
        : null;

    const observeButtons = () => {
      if (!resizeObserver) return;
      resizeObserver.disconnect();
      resizeObserver.observe(root);
      root.querySelectorAll('button').forEach((btn) => resizeObserver.observe(btn));
    };
    observeButtons();

    const mutationObserver =
      typeof MutationObserver !== 'undefined'
        ? new MutationObserver((mutations) => {
            if (mutations.some((m) => m.type === 'childList')) {
              observeButtons();
            }
            measure();
          })
        : null;
    mutationObserver?.observe(root, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['aria-pressed', 'aria-selected', 'hidden'],
    });

    return () => {
      if (rafRef.current !== undefined) window.cancelAnimationFrame(rafRef.current);
      resizeObserver?.disconnect();
      mutationObserver?.disconnect();
    };
  }, [children, measure]);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const keys = ['ArrowLeft', 'ArrowRight', 'Home', 'End'];
    if (!keys.includes(event.key)) return;
    const root = rootRef.current;
    if (!root) return;
    const buttons = Array.from(root.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'));
    if (!buttons.length) return;

    let idx = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (idx < 0) {
      idx = buttons.findIndex(
        (btn) => btn.getAttribute('aria-pressed') === 'true' || btn.getAttribute('aria-selected') === 'true',
      );
      if (idx < 0) idx = 0;
    }

    let nextIdx = idx;
    if (event.key === 'ArrowRight') nextIdx = (idx + 1) % buttons.length;
    else if (event.key === 'ArrowLeft') nextIdx = (idx - 1 + buttons.length) % buttons.length;
    else if (event.key === 'Home') nextIdx = 0;
    else if (event.key === 'End') nextIdx = buttons.length - 1;

    event.preventDefault();
    setInstant(event.repeat);
    const nextBtn = buttons[nextIdx];
    nextBtn.focus();
    nextBtn.click();
  };

  const pillStyle = (
    ready && geom
      ? {
          '--seg-x': `${geom.x}px`,
          '--seg-y': `${geom.y}px`,
          '--seg-w': `${geom.w}px`,
          '--seg-h': `${geom.h}px`,
        }
      : undefined
  ) as CSSProperties | undefined;

  return (
    <div
      ref={rootRef}
      role="group"
      aria-label={ariaLabel}
      data-variant={variant}
      className={('segments ' + className).trim()}
      data-indicator={ready ? 'ready' : undefined}
      data-animate={animated ? 'true' : undefined}
      data-instant={instant ? 'true' : undefined}
      onKeyDown={handleKeyDown}
      onKeyUp={() => {
        if (instant) setInstant(false);
      }}
    >
      <span className="segments-pill" aria-hidden="true" style={pillStyle} />
      {children}
    </div>
  );
}
