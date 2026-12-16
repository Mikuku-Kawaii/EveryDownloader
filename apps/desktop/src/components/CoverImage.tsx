import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { buildCoverProxyUrl } from '@/api/client';

const RETRY_DELAYS = [650, 2400, 8000, 20000];

const retries = new Set<() => void>();

/** 优先取去掉发布组和标签后的首个文字，纯标签标题仍保留可辨认的首字。 */
function coverGlyph(title: string) {
  const cleaned = title.replace(/^(?:[^\p{L}\p{N}\[【(（]*[\[【(（][^\]】)）]{1,24}[\]】)）])+/u, '');
  const glyph = /[\p{L}\p{N}]/u;
  return cleaned.match(glyph)?.[0] ?? title.match(glyph)?.[0] ?? '♪';
}

function retryVisible() {
  if (!document.hidden) retries.forEach((retry) => retry());
}

/** 只有存在加载失败的封面时才监听窗口事件。 */
function subscribeRetry(retry: () => void) {
  if (!retries.size) {
    window.addEventListener('online', retryVisible);
    window.addEventListener('focus', retryVisible);
    document.addEventListener('visibilitychange', retryVisible);
  }
  retries.add(retry);
  return () => {
    retries.delete(retry);
    if (retries.size) return;
    window.removeEventListener('online', retryVisible);
    window.removeEventListener('focus', retryVisible);
    document.removeEventListener('visibilitychange', retryVisible);
  };
}

interface CoverImageProps {
  src: string | null | undefined;
  alt: string;
  className?: string;
  withScrim?: boolean;
  priority?: 'high' | 'eager';
  onFallbackChange?: (showingFallback: boolean) => void;
}

/** 更换封面时重建图片状态，上一张图的错误或迟到事件不能影响新图。 */
export function CoverImage(props: CoverImageProps) {
  const url = buildCoverProxyUrl(props.src);
  return <Poster key={url} {...props} url={url} />;
}

function Poster({ url, src, alt, className = 'art-cover-img', withScrim = true, priority, onFallbackChange }:
  CoverImageProps & { url: string | null }) {
  const image = useRef<HTMLImageElement>(null);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<'loading' | 'loaded' | 'failed'>('loading');
  const source = attempt ? buildCoverProxyUrl(src, attempt) : url;

  useLayoutEffect(() => {
    const element = image.current;
    if (element?.complete && element.currentSrc) setState(element.naturalWidth > 0 ? 'loaded' : 'failed');
  }, [source]);

  useEffect(() => {
    if (!url || state !== 'failed') return;
    const retry = () => { setState('loading'); setAttempt(attempt + 1); };
    const unsubscribe = subscribeRetry(retry);
    const delay = RETRY_DELAYS[attempt];
    const timer = delay === undefined ? undefined : window.setTimeout(retry, delay);
    return () => {
      window.clearTimeout(timer);
      unsubscribe();
    };
  }, [url, attempt, state]);

  useEffect(() => { onFallbackChange?.(!source || state === 'failed'); }, [source, state, onFallbackChange]);
  if (!source || state === 'failed') {
    return <span className="cover-fallback" role="img" aria-label={alt}>{coverGlyph(alt)}</span>;
  }
  return <>
    {state === 'loading' && <div className="cover-shimmer" aria-hidden="true" />}
    <img key={attempt} ref={image} className={className + (state === 'loaded' ? ' is-loaded' : '')}
      src={source} alt={alt} draggable={false} loading={priority ? 'eager' : 'lazy'} fetchPriority={priority === 'high' ? 'high' : 'auto'}
      decoding="async" crossOrigin={source.includes('/api/proxy/image?') ? 'anonymous' : undefined}
      referrerPolicy="no-referrer" onLoad={() => setState('loaded')} onError={() => setState('failed')} />
    {withScrim && state === 'loaded' && <div className="art-cover-scrim" aria-hidden="true" />}
  </>;
}
