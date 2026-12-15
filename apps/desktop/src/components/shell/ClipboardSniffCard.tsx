import { useCallback, useEffect, useRef, useState } from 'react';
import { ClipboardCheck } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import type { SniffResponse } from '@/types/api';
import { readClipboardSafe } from '@/utils/clipboard';
import { looksLikeLink, sniffLink } from '@/utils/sniff';
import { SniffActions } from './SniffActions';

export function ClipboardSniffCard() {
  const online = useAppStore((s) => s.backendOnline);
  const enabled = useAppStore((s) => s.settings.clipboard_sniff_enabled);
  const manualGrab = useAppStore((s) => s.clipboardGrabNonce);
  const [clip, setClip] = useState<{ text: string; result: SniffResponse } | null>(null);
  const previous = useRef('');
  const sequence = useRef(0);

  const inspect = useCallback(async (manual: boolean) => {
    const ticket = ++sequence.current;
    const text = await readClipboardSafe();
    if (ticket !== sequence.current || (!manual && previous.current === text)) return;
    const result = looksLikeLink(text) ? await sniffLink(text) : null;
    if (ticket !== sequence.current) return;
    const { settings, showToast } = useAppStore.getState();
    previous.current = text;
    if (!manual && (!settings.clipboard_sniff_enabled || (result?.kind === 'cloud' && !settings.cloud_auto_sniff))) return;
    setClip(result ? { text, result } : null);
    if (!result && manual) showToast(text ? '剪贴板中没有可识别的链接或作品编号' : '剪贴板为空或暂时无法读取', 'warn');
  }, []);

  useEffect(() => {
    if (manualGrab) void inspect(true);
  }, [manualGrab, inspect]);

  useEffect(() => {
    if (!enabled || !online) return;
    let timer: number;
    const check = () => {
      window.clearTimeout(timer);
      if (!document.hidden) timer = window.setTimeout(() => void inspect(false), 220);
    };
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    return () => {
      sequence.current++;
      window.clearTimeout(timer);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', check);
    };
  }, [enabled, online, inspect]);

  useEffect(() => {
    const dismiss = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('dialog[open]')) setClip(null);
    };
    if (clip) window.addEventListener('keydown', dismiss);
    return () => window.removeEventListener('keydown', dismiss);
  }, [clip]);

  if (!clip) return null;
  return <aside className="clipboard-card view-swap-enter" aria-label="剪贴板链接" aria-live="polite">
    <header><ClipboardCheck size={16} /><strong>{clip.result.title || '已识别剪贴板链接'}</strong>
      <span className="badge info">{clip.result.engine_badge}</span>
    </header>
    <p className="ellipsis" title={clip.result.normalized_url}>{clip.result.normalized_url}</p>
    <SniffActions text={clip.text} result={clip.result} dismiss={() => setClip(null)} />
  </aside>;
}
