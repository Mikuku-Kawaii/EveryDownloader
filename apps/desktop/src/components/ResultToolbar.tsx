import { useLayoutEffect, useRef, type ReactNode, type RefObject } from 'react';
import { ArrowDown, ArrowUp, Search } from 'lucide-react';
import { Select, type SelectProps } from './ui/Select';

/** 按标题、条件、操作三组的实际宽度换行，计数和选项文本变长时也重新测量。 */
export function ResultToolbar({ heading, actions, children, main = false, ref }: {
  heading: ReactNode;
  actions: ReactNode;
  children: ReactNode;
  main?: boolean;
  ref?: RefObject<HTMLDivElement | null>;
}) {
  const local = useRef<HTMLDivElement>(null);
  const target = ref ?? local;
  useLayoutEffect(() => {
    const row = target.current!;
    const groups = Array.from(row.children);
    const measure = () => {
      const style = getComputedStyle(row);
      const available = row.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      const required = groups.reduce((width, group) => width + group.getBoundingClientRect().width, 0)
        + (groups.length - 1) * parseFloat(style.columnGap);
      row.toggleAttribute('data-stacked', required > available);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(row);
    groups.forEach((group) => observer.observe(group));
    return () => observer.disconnect();
  }, [target]);

  return (
    <div ref={target} className={main ? 'browse-tools' : 'browse-tools list-tools'}>
      <div className="browse-title">{heading}</div>
      <div className="browse-filters">{children}</div>
      <div className="browse-actions">{actions}</div>
    </div>
  );
}

/** 快捷筛选的首项是默认值，只有生效的条件使用强调色。 */
export function FilterSelect({ value, options, ...props }: Pick<SelectProps, 'ariaLabel' | 'value' | 'options' | 'onChange'>) {
  return <Select {...props} size="sm" className={value !== options[0]?.value ? 'has-value' : ''}
    value={value} options={options} />;
}

export function SortControl({ name = '', asc, onReverse, ...select }: {
  name?: string; asc: boolean; onReverse: () => void;
} & Pick<SelectProps, 'ariaLabel' | 'value' | 'options' | 'onChange'>) {
  return (
    <div className="browse-order" role="group" aria-label={name + '排序'}>
      <Select {...select} size="sm" align="end" />
      <button type="button" className="icon-btn-30" title={asc ? '升序，点击改为降序' : '降序，点击改为升序'}
        aria-label={name + (asc ? '改为降序' : '改为升序')} onClick={onReverse}>
        {asc ? <ArrowUp /> : <ArrowDown />}
      </button>
    </div>
  );
}

export function ListSearch({ label, placeholder = label, value, onChange }: {
  label: string; placeholder?: string; value: string; onChange: (term: string) => void;
}) {
  return (
    <label className="list-search">
      <Search size={14} aria-hidden="true" />
      <input type="search" aria-label={label} placeholder={placeholder} value={value}
        onChange={(event) => onChange(event.currentTarget.value)} />
    </label>
  );
}
