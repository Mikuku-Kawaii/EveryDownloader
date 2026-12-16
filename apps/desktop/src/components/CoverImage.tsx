import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { buildCoverProxyUrl } from '@/api/client';

const RETRY_DELAYS = [650, 2400, 8000, 20000];

const retries = new Set<() => void>();

export type CoverKind = 'anime' | 'movie' | 'audio' | 'asmr' | 'stream' | 'cloud' | 'default';

const KIND_LABELS: Record<CoverKind, string> = {
  anime: '番剧',
  movie: '影视',
  audio: '音乐',
  asmr: '音声',
  stream: '流媒体',
  cloud: '资源',
  default: '媒体',
};

/** 按标题或地址生成稳定的樱粉渐变变体索引（0..3），避免相邻空白封面单调一致。 */
function coverVariant(seed: string): '0' | '1' | '2' | '3' {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return String(hash % 4) as '0' | '1' | '2' | '3';
}

function CoverOrnament() {
  return (
    <svg className="cover-preset-ornament" viewBox="0 0 160 160" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <circle cx="130" cy="30" r="44" fill="currentColor" opacity="0.14" />
      <circle cx="24" cy="136" r="56" fill="currentColor" opacity="0.1" />
      <path d="M98 22q9-2 10 9-9 2-10-9ZM36 42q8 2 6 10-8-2-6-10ZM124 114q10-2 11 10-10 1-11-10Z" fill="currentColor" opacity="0.34" />
    </svg>
  );
}

function CoverEmblem({ kind }: { kind: CoverKind }) {
  switch (kind) {
    case 'anime':
      return (
        <svg viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <path d="M29 12a11.5 11.5 0 1 0 9.8 17.5A9.5 9.5 0 0 1 29 12Z" fill="currentColor" fillOpacity="0.22" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round" />
          <path d="M12 36q12-7 24-2" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" opacity="0.7" />
          <path d="M35.5 13.5q3.5-1 3.5 3.5-3.5 1-3.5-3.5Z" fill="currentColor" />
        </svg>
      );
    case 'movie':
      return (
        <svg viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <rect x="9" y="12" width="30" height="24" rx="4.5" stroke="currentColor" strokeWidth="1.9" fill="currentColor" fillOpacity="0.12" />
          <path d="M15 12v24M33 12v24M9 18h6M9 24h6M9 30h6M33 18h6M33 24h6M33 30h6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" opacity="0.72" />
          <path d="m22 19.5 7 4.5-7 4.5v-9Z" fill="currentColor" />
        </svg>
      );
    case 'audio':
      return (
        <svg viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <circle cx="24" cy="24" r="14" stroke="currentColor" strokeWidth="1.9" fill="currentColor" fillOpacity="0.12" />
          <circle cx="24" cy="24" r="8.5" stroke="currentColor" strokeWidth="1.4" strokeDasharray="10 6" opacity="0.72" />
          <circle cx="24" cy="24" r="3" fill="currentColor" />
        </svg>
      );
    case 'asmr':
      return (
        <svg viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <circle cx="24" cy="24" r="4" fill="currentColor" />
          <path d="M17.5 17.5a9.2 9.2 0 0 0 0 13M30.5 17.5a9.2 9.2 0 0 1 0 13" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" />
          <path d="M12.5 12.5a16.2 16.2 0 0 0 0 23M35.5 12.5a16.2 16.2 0 0 1 0 23" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" opacity="0.65" />
        </svg>
      );
    case 'stream':
      return (
        <svg viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <rect x="10" y="13" width="28" height="20" rx="4.5" stroke="currentColor" strokeWidth="1.9" fill="currentColor" fillOpacity="0.12" />
          <path d="m21.5 18.5 8 4.5-8 4.5v-9Z" fill="currentColor" />
          <path d="M18 37h12" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" opacity="0.75" />
        </svg>
      );
    case 'cloud':
      return (
        <svg viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <path d="M16.5 34h16a6.5 6.5 0 0 0 1.4-12.8A9 9 0 0 0 16.4 19a7.5 7.5 0 0 0 .1 15Z" fill="currentColor" fillOpacity="0.14" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round" />
          <circle cx="34.5" cy="14" r="2" fill="currentColor" opacity="0.85" />
        </svg>
      );
    default:
      return (
        <svg viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <path d="M24 11c3.4 4.2 5.2 7.8 3.2 11.4 3.8-1.4 7.7.2 9.8 3.9-4.1 1.6-8 1.5-10.7-.6.8 4.1-.8 7.9-4.3 10.3-2.5-3.6-2.8-7.4-.9-10.4-3.7 1.8-7.6.7-10.1-2.8 4-2.1 7.9-1.9 10.6.1-.8-4.1.2-7.8 2.4-11.9Z" fill="currentColor" fillOpacity="0.22" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
        </svg>
      );
  }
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
  kind?: CoverKind;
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

function Poster({ url, src, alt, kind = 'default', className = 'art-cover-img', withScrim = true, priority, onFallbackChange }:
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

  const variant = coverVariant(alt || src || kind);
  useEffect(() => { onFallbackChange?.(!source || state === 'failed'); }, [source, state, onFallbackChange]);
  if (!source || state === 'failed') {
    return (
      <span
        className="cover-fallback cover-preset"
        role="img"
        aria-label={alt}
        data-kind={kind}
        data-variant={variant}
        data-state="fallback"
      >
        <CoverOrnament />
        <span className="cover-emblem" aria-hidden="true">
          <CoverEmblem kind={kind} />
        </span>
        <span className="cover-fallback-meta" aria-hidden="true">
          <span>{KIND_LABELS[kind]}</span>
          <small>暂无封面</small>
        </span>
      </span>
    );
  }
  return <>
    {state === 'loading' && (
      <div
        className="cover-shimmer cover-preset"
        aria-hidden="true"
        data-kind={kind}
        data-variant={variant}
        data-state="loading"
      >
        <CoverOrnament />
        <span className="cover-emblem cover-emblem-loading">
          <CoverEmblem kind={kind} />
        </span>
        <span className="cover-loading-bar" />
      </div>
    )}
    <img key={attempt} ref={image} className={className + (state === 'loaded' ? ' is-loaded' : '')}
      src={source} alt={alt} draggable={false} loading={priority ? 'eager' : 'lazy'} fetchPriority={priority === 'high' ? 'high' : 'auto'}
      decoding="async" crossOrigin={source.includes('/api/proxy/image?') ? 'anonymous' : undefined}
      referrerPolicy="no-referrer" onLoad={() => setState('loaded')} onError={() => setState('failed')} />
    {withScrim && state === 'loaded' && <div className="art-cover-scrim" aria-hidden="true" />}
  </>;
}
