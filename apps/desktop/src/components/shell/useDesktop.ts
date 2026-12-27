import { useEffect, useRef } from 'react';
import { listenDesktopEvent, updateTrayTooltip } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import { formatSpeed } from '@/utils/format';
import { copyText } from '@/utils/media';
import { stageOrder } from './navigation';

const SELECTABLE_TEXT_SELECTOR = [
  '.selectable',
  'code',
  'pre',
  '.synopsis',
  '.archive-path',
  '.toast-content > span',
  '.transfer-error-note > span',
  '.clipboard-card p',
  '.meta-block h2',
  '.meta-block small',
  '.stream-preview h2',
  '.stream-preview .list-entry small',
  '.transfer-row > header strong',
  '.transfer-details .ellipsis',
  '.settings-hint',
  '.settings-error',
  '.flat-row-info small',
  '.engine-grid small.numeric',
  '.engine-role',
].join(', ');

export function useDesktop() {
  const lastUpdate = useRef(performance.now());
  const count = useAppStore((s) => s.taskSummary.active_count);
  const speed = useAppStore((s) => s.taskSummary.total_speed_bps);

  useEffect(() => {
    const state = useAppStore.getState();
    const unsubscribe = [
      listenDesktopEvent('tray://show-main', () => {
        window.focus();
        void state.syncOfflineTasks();
      }),
      listenDesktopEvent('tray://pause-all', state.pauseAllTasks),
      listenDesktopEvent('tray://resume-all', state.resumeAllTasks),
      listenDesktopEvent('tray://toggle-clipboard-sniff', state.toggleClipboardSniff),
      listenDesktopEvent('tray://minimized-to-tray', () => state.showToast('已最小化至托盘，下载将在后台继续')),
    ];
    return () => unsubscribe.forEach((stop) => stop());
  }, []);

  useEffect(() => {
    if (!window.__TAURI_INTERNALS__?.invoke) return;
    // 高频任务事件连续到达时也至少每三秒同步一次。
    const delay = Math.max(0, Math.min(250, 3000 - (performance.now() - lastUpdate.current)));
    const timer = window.setTimeout(() => {
      lastUpdate.current = performance.now();
      const text = count ? count + ' 项传输 · ' + formatSpeed(speed) : '空闲';
      void updateTrayTooltip('Every Downloader · ' + text);
    }, delay);
    return () => window.clearTimeout(timer);
  }, [count, speed]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      const { speedHistory, taskSummary, wsConnected } = useAppStore.getState();
      if (!wsConnected && !speedHistory.length) return;
      useAppStore.setState({
        speedHistory: [...speedHistory.slice(-59), wsConnected ? taskSummary.total_speed_bps : 0],
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    const shortcut = (e: KeyboardEvent) => {
      if (e.isComposing || e.defaultPrevented || e.altKey) return;
      const state = useAppStore.getState();
      if (state.contextMenu && e.key === 'Escape') {
        e.preventDefault();
        state.setContextMenu(null);
        return;
      }
      const dialog = document.querySelector<HTMLDialogElement>('dialog[open]');
      const pop = Array.from(document.querySelectorAll<HTMLElement>('[popover="auto"]')).find(
        (el) =>
          el.hasAttribute('data-open') || (typeof el.showPopover === 'function' && el.matches(':popover-open')),
      );
      if (e.key === 'Escape') {
        if (pop) {
          e.preventDefault();
          pop.removeAttribute('data-open');
          pop.hidePopover?.();
        } else if (dialog) {
          e.preventDefault();
          dialog.close();
        } else if (state.sniffResult) {
          e.preventDefault();
          state.setSniffResult(null);
        } else {
          const close = document.querySelector<HTMLButtonElement>(
            '.stage-pane.is-active .inspector-panel header button',
          );
          if (close && close.getClientRects().length) {
            e.preventDefault();
            close.click();
          }
        }
        return;
      }
      if (dialog || !(e.ctrlKey || e.metaKey) || e.shiftKey) return;
      const key = e.key.toLowerCase();
      if (!/^[0-9kj,]$/.test(key)) return;
      e.preventDefault();
      pop?.hidePopover?.();
      pop?.removeAttribute('data-open');
      state.setContextMenu(null);
      if (key === 'k') {
        const input = document.querySelector<HTMLInputElement>('#omni-search');
        input?.focus();
        input?.select();
      } else if (key === ',') state.openSettings();
      else if (key === 'j') state.setActiveStage('transfers');
      else {
        const target = stageOrder[key === '0' ? 9 : Number(key) - 1];
        if (target) state.setActiveStage(target);
      }
    };
    document.addEventListener('keydown', shortcut);
    return () => document.removeEventListener('keydown', shortcut);
  }, []);

  useEffect(() => {
    const handleContextMenu = (e: MouseEvent) => {
      if (e.defaultPrevented) return;
      const target = e.target instanceof Element ? e.target : null;
      if (target?.closest('input, textarea, [contenteditable="true"]')) {
        useAppStore.getState().setContextMenu(null);
        return;
      }
      e.preventDefault();
      const selected = window.getSelection()?.toString().trim() ?? '';
      if (selected && target?.closest(SELECTABLE_TEXT_SELECTOR)) {
        useAppStore.getState().setContextMenu({
          x: e.clientX,
          y: e.clientY,
          items: [{ label: '复制选中文本', onClick: () => void copyText(selected) }],
        });
        return;
      }
      useAppStore.getState().setContextMenu(null);
    };
    document.addEventListener('contextmenu', handleContextMenu);
    return () => document.removeEventListener('contextmenu', handleContextMenu);
  }, []);
}
