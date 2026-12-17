import { Children, isValidElement, useEffect, useRef, useState, type ReactNode } from 'react';
import { useAppStore, type UiAction } from '@/store/useAppStore';

type AlertLevel = 'info' | 'warn' | 'danger' | 'success';

/** 递归提取提示节点中的纯文本，用于投递自动关闭 Toast。 */
function extractNodeText(node: ReactNode): string {
  if (node == null || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) {
    return node.map(extractNodeText).filter(Boolean).join('');
  }
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return extractNodeText(node.props.children);
  }
  return Children.toArray(node).map(extractNodeText).filter(Boolean).join('');
}

/**
 * 零占位 Toast 桥接组件：彻底告别页面内通栏提示条，
 * 仅在所属视图可见时去重投递可自动关闭的右侧 Toast（含原有操作按钮）。
 */
export function InlineAlert({
  level = 'info',
  actions,
  children,
}: {
  level?: AlertLevel;
  actions?: UiAction[];
  children: ReactNode;
}) {
  const activeStage = useAppStore((s) => s.activeStage);
  const sentinelRef = useRef<HTMLSpanElement>(null);
  const actionsRef = useRef(actions);
  actionsRef.current = actions;
  const lastSignatureRef = useRef<string | null>(null);
  const [visibilityNonce, setVisibilityNonce] = useState(0);

  const text = extractNodeText(children).replace(/\s+/g, ' ').trim();
  const actionLabels = (actions || []).map((a) => a.label).join('|');

  useEffect(() => {
    if (!text) {
      lastSignatureRef.current = null;
      return;
    }
    const blocker = sentinelRef.current?.parentElement?.closest('[hidden], dialog:not([open])');
    if (blocker) {
      lastSignatureRef.current = null;
      if (typeof MutationObserver === 'undefined') return;
      const observer = new MutationObserver(() => {
        if (!sentinelRef.current?.parentElement?.closest('[hidden], dialog:not([open])')) {
          observer.disconnect();
          setVisibilityNonce((n) => n + 1);
        }
      });
      observer.observe(blocker, { attributes: true, attributeFilter: ['hidden', 'open'] });
      return () => observer.disconnect();
    }

    const sig = `${level}:${text}:${actionLabels}`;
    if (lastSignatureRef.current === sig) return;
    lastSignatureRef.current = sig;

    const toastLevel = level === 'danger' ? 'error' : level;
    const stableActions = actionsRef.current?.map((act, idx) => ({
      label: act.label,
      onClick: () => actionsRef.current?.[idx]?.onClick(),
    }));
    useAppStore.getState().showToast(text, toastLevel, {
      key: `inline:${level}:${text}`,
      actions: stableActions,
    });
  }, [level, text, actionLabels, activeStage, visibilityNonce]);

  useEffect(() => {
    return () => {
      lastSignatureRef.current = null;
    };
  }, []);

  return <span ref={sentinelRef} hidden aria-hidden="true" />;
}
