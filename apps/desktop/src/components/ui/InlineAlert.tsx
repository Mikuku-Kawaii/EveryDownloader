import { AlertTriangle, CircleCheck, CircleX, Info } from 'lucide-react';
import type { ReactNode } from 'react';
import type { UiAction } from '@/store/useAppStore';

const icons = { info: Info, warn: AlertTriangle, danger: CircleX, success: CircleCheck };

export function InlineAlert({ level = 'info', actions, children }: {
  level?: keyof typeof icons;
  actions?: UiAction[];
  children: ReactNode;
}) {
  const Icon = icons[level];
  return <div role={level === 'danger' ? 'alert' : 'status'} className="inline-alert" data-level={level}>
    <Icon size={16} aria-hidden />
    <span>{children}</span>
    {actions?.map(({ label, onClick }) => <button type="button" key={label} className="ml-button sm" onClick={onClick}>{label}</button>)}
  </div>;
}
