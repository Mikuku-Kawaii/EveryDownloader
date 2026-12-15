import type { ReactNode, Ref } from 'react';
import { ChevronRight } from 'lucide-react';

interface SettingsSectionProps {
  title: string;
  summary?: string;
  initiallyOpen?: boolean;
  ref?: Ref<HTMLDetailsElement>;
  children: ReactNode;
}

/** 保留折叠区中的编辑内容，并在标题旁显示当前设置摘要。 */
export function SettingsSection({ title, summary, initiallyOpen, ref, children }: SettingsSectionProps) {
  return (
    <details className="settings-section" open={initiallyOpen} ref={ref}>
      <summary>
        <ChevronRight aria-hidden="true" />
        <strong>{title}</strong>
        {summary && <span className="settings-section-summary">{summary}</span>}
      </summary>
      <div className="settings-section-body">{children}</div>
    </details>
  );
}
