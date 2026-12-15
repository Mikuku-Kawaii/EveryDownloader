import { Inbox, type LucideIcon } from 'lucide-react';
import type { UiAction } from '@/store/useAppStore';

export function EmptyState({ title, description, action, icon: Icon = Inbox }: {
  title: string;
  description?: string;
  action?: UiAction;
  icon?: LucideIcon;
}) {
  return <div className="empty-state">
    <Icon size={28} strokeWidth={1.5} aria-hidden />
    <strong>{title}</strong>
    {description && <p>{description}</p>}
    {action && <button type="button" className="ml-button sm" onClick={action.onClick}>{action.label}</button>}
  </div>;
}
