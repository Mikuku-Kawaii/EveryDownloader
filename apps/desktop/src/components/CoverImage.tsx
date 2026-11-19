import { useEffect, useState } from 'react';
import { buildCoverProxyUrl } from '@/api/client';

interface CoverImageProps {
  src: string | null | undefined;
  alt: string;
  className?: string;
  withScrim?: boolean;
  onFallbackChange?: (showingFallback: boolean) => void;
}

/**
 * 统一封面图片组件：
 * - 自动经由后端 /api/proxy/image 拉取（复用软件内代理 + 自动适配防盗链 + 服务端缓存）；
 * - 加载失败时静默切换回底层渐变与艺术字占位，彻底消除浏览器裂图图标。
 */
export function CoverImage({
  src,
  alt,
  className = 'art-cover-img',
  withScrim = true,
  onFallbackChange,
}: CoverImageProps) {
  const proxiedUrl = buildCoverProxyUrl(src);
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    setFailed(false);
    setLoaded(false);
  }, [proxiedUrl]);

  const showImage = Boolean(proxiedUrl) && !failed;

  useEffect(() => {
    onFallbackChange?.(!showImage);
  }, [showImage, onFallbackChange]);

  if (!showImage || !proxiedUrl) {
    return null;
  }

  return (
    <>
      <img
        className={className}
        src={proxiedUrl}
        alt={alt}
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        style={{
          opacity: loaded ? 1 : 0,
          transition: 'opacity 180ms ease',
        }}
        onLoad={() => setLoaded(true)}
        onError={() => setFailed(true)}
      />
      {withScrim && loaded && <div className="art-cover-scrim" aria-hidden="true" />}
    </>
  );
}
