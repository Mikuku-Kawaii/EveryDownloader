import type { CSSProperties, ReactNode } from 'react';

/** 信息列和操作区先占位，标题使用剩余宽度。表头、主行和展开的版本继承同一组列宽。 */
export function resultLayout(widths: number[], actions: number): CSSProperties {
  const fixed = widths.reduce((sum, width) => sum + width, actions);
  return {
    '--result-cols': ['minmax(0, 1fr)', ...widths.map((width) => width + 'px'), actions + 'px'].join(' '),
    '--row-min': `calc(var(--title-min) + ${fixed}px + ${widths.length + 1} * var(--result-gap))`,
  } as CSSProperties;
}

/** 无需点击表头排序的列表共用这一套表头和列宽。 */
export function ResultTable({ name, title, fields, actions, children, embedded = false }: {
  name: string;
  title: string;
  fields: [label: string, width: number][];
  actions: number;
  children: ReactNode;
  embedded?: boolean;
}) {
  return (
    <div role="table" aria-label={name} className={embedded ? 'result-table' : 'ed-card result-table'}
      data-brief={fields.length <= 2} style={resultLayout(fields.map(([, width]) => width), actions)}>
      <div role="row" className="media-row result-labels">
        <span role="columnheader" data-field="title">{title}</span>
        {fields.map(([label]) => <span key={label} role="columnheader">{label}</span>)}
        <span role="columnheader">操作</span>
      </div>
      {children}
    </div>
  );
}

export function ResultField({ children, field, title }: { children: ReactNode; field?: string; title?: string }) {
  const value = children == null || children === '' ? '—' : children;
  return (
    <span role="cell" className="result-field ellipsis" data-field={field} data-empty={value === '—'}
      title={title ?? (typeof value === 'string' ? value : undefined)}>{value}</span>
  );
}
