import { useEffect, useRef } from 'react';
import { listenDesktopEvent, updateTrayTooltip } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import { formatSpeed } from '@/utils/format';
import { stageOrder } from './navigation';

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
      if (!/^[1-8kj,]$/.test(key)) return;
      e.preventDefault();
      pop?.hidePopover?.();
      pop?.removeAttribute('data-open');
      state.setContextMenu(null);
      if (key === 'k') {
        const input = document.querySelector<HTMLInputElement>('#omni-search');
        input?.focus();
        input?.select();
      } else if (key === ',') state.openSettings();
      else state.setActiveStage(key === 'j' ? 'transfers' : stageOrder[Number(key) - 1]);
    };
    document.addEventListener('keydown', shortcut);
    return () => document.removeEventListener('keydown', shortcut);
  }, []);
}
