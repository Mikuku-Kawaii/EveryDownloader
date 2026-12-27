import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Segments } from './ui/Segments';
import { Select } from './ui/Select';

type Category<T extends string> = { value: T; label: string };

/** 工具栏只保留一行。优先显示当前分类，超出可用空间的其他分类放进「更多」。 */
export function StageToolbar<T extends string>({ label, tabs, value, onChange, children }: {
  label: string;
  tabs: Category<T>[];
  value: T;
  onChange: (value: T) => void;
  children: ReactNode;
}) {
  const nav = useRef<HTMLDivElement>(null);
  const [limit, setLimit] = useState(Infinity);
  const active = tabs.findIndex(tab => tab.value === value);
  useLayoutEffect(() => {
    const root = nav.current!;
    const buttons = Array.from(root.querySelectorAll<HTMLButtonElement>('.segments > button'));
    function measure() {
      if (!root.clientWidth || !buttons.length) return;
      const gap = parseFloat(getComputedStyle(buttons[0].parentElement!).columnGap) || 0;
      const widths = buttons.map(btn => btn.offsetWidth + gap);
      const available = root.clientWidth + gap;
      if (widths.reduce((total, width) => total + width, 0) <= available) {
        setLimit(Infinity);
        return;
      }
      // 先给「更多」和已选分类留位，再按页面顺序放入其余分类。
      const more = parseFloat(getComputedStyle(root).getPropertyValue('--more-width'));
      let space = available - more - (widths[active] || 0);
      let count = 0;
      while (count < widths.length) {
        if (count !== active) {
          if (space < widths[count]) break;
          space -= widths[count];
        }
        count++;
      }
      setLimit(count);
    }
    measure();
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure);
      return () => window.removeEventListener('resize', measure);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    buttons.forEach(btn => observer.observe(btn));
    return () => observer.disconnect();
  }, [active, tabs.length]);
  const overflow = tabs.filter((_, index) => index >= limit && index !== active);

  return <div className="stage-toolbar browse-toolbar">
    <div className="toolbar-categories" ref={nav}>
      <Segments variant="tabs" ariaLabel={label}>
        {tabs.map((tab, i) => (
          <button key={tab.value} type="button" aria-pressed={tab.value === value}
            disabled={i >= limit && i !== active} onClick={() => onChange(tab.value)}>
            {tab.label}
          </button>
        ))}
      </Segments>
      {!!overflow.length && <Select size="sm" className="toolbar-more" ariaLabel={'更多' + label}
        placeholder="更多" options={overflow} value="__more__" onChange={id => onChange(id as T)} />}
    </div>
    <div className="toolbar-actions">{children}</div>
  </div>;
}
