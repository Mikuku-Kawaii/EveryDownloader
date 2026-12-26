import { useState } from 'react';
import { compareValues } from '@/utils/resourceOrder';
import { SortControl } from './ResultToolbar';

export function useListOrder<T>(name: string, fields: Record<string, (row: T) => unknown>, first: string, ascending: string[]) {
  const key = 'everydownloader.order.v1.' + name;
  const [{ sort, asc }, set] = useState(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(key) || 'null');
      if (typeof saved?.sort === 'string' && Object.hasOwn(fields, saved.sort) && typeof saved.asc === 'boolean') {
        return { sort: saved.sort as string, asc: saved.asc as boolean };
      }
    } catch { /* 无法读取偏好时按默认顺序显示。 */ }
    return { sort: first, asc: ascending.includes(first) };
  });
  function change(sort: string, asc: boolean) {
    set({ sort, asc });
    try { localStorage.setItem(key, JSON.stringify({ sort, asc })); } catch { /* 本次会话仍可调整。 */ }
  }
  const controls = <SortControl name={name} ariaLabel={name + '排序'} value={sort} asc={asc}
    options={Object.keys(fields).map((value) => ({ value, label: value }))}
    onChange={(value) => change(value, ascending.includes(value))} onReverse={() => change(sort, !asc)} />;
  return { controls, compare: (a: T, b: T) => compareValues(fields[sort](a), fields[sort](b), asc) };
}
