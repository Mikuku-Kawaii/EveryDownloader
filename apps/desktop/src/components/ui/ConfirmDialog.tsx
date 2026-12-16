import { useEffect, useId, useRef, type ReactNode } from 'react';
import { AlertTriangle, Trash2, X } from 'lucide-react';
import { attachDialogLightDismissFallback } from '@/utils/dialogFallback';

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: 'danger' | 'warn' | 'primary';
  busy?: boolean;
  children?: ReactNode;
  onConfirm: () => void;
  onCancel: () => void;
}

/**
 * 统一应用内确认弹窗（基于原生 top-layer `<dialog>`），
 * 取代浏览器原生 `window.confirm` 与零散的警告条确认，保持桌面端视觉与焦点管理一致。
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = '确认',
  cancelLabel = '取消',
  tone = 'danger',
  busy = false,
  children,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const headingId = useId();
  const descId = useId();

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    return attachDialogLightDismissFallback(dlg);
  }, []);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open) {
      if (!dlg.open) {
        dlg.showModal();
        dlg.focus({ preventScroll: true });
      }
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open]);

  return (
    <dialog
      ref={dialogRef}
      tabIndex={-1}
      className="ml-dialog ml-dialog-confirm"
      aria-labelledby={headingId}
      aria-describedby={descId}
      {...({ closedby: 'any' } as Record<string, unknown>)}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      onClose={() => {
        if (open && !busy) onCancel();
      }}
    >
      {open && (
        <>
          <div className="ml-dialog-head">
            <div className="confirm-title-group">
              <span className="confirm-icon" data-tone={tone} aria-hidden="true">
                {tone === 'danger' ? <Trash2 size={15} /> : <AlertTriangle size={15} />}
              </span>
              <h3 id={headingId}>{title}</h3>
            </div>
            <button type="button" className="icon-btn-30" aria-label="关闭" disabled={busy} onClick={onCancel}>
              <X size={15} />
            </button>
          </div>
          <div className="ml-dialog-body">
            <p id={descId} className="confirm-desc">
              {description}
            </p>
            {children && <div className="confirm-extra">{children}</div>}
          </div>
          <div className="ml-dialog-footer">
            <button type="button" className="ml-button sm" disabled={busy} onClick={onCancel}>
              {cancelLabel}
            </button>
            <button
              type="button"
              className={
                'ml-button sm ' + (tone === 'danger' ? 'danger' : tone === 'primary' ? 'primary' : '')
              }
              disabled={busy}
              onClick={onConfirm}
            >
              {confirmLabel}
            </button>
          </div>
        </>
      )}
    </dialog>
  );
}
