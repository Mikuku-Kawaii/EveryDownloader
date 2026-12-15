/** 保留加载中内容的基本比例，避免首次显示时布局跳动。 */
export function RowsSkeleton({ count = 6 }: { count?: number }) {
  return (
    <div className="stack" aria-busy="true" aria-label="正在加载">
      {Array.from({ length: count }, (_, i) => (
        <div className="sk-box loading-row" key={i} />
      ))}
    </div>
  );
}

export function BangumiDetailSkeleton() {
  return (
    <div aria-label="正在加载番剧详情">
      <RowsSkeleton count={5} />
    </div>
  );
}

export function GridSkeleton({ anime = false }: { anime?: boolean }) {
  return (
    <div className={anime ? 'poster-grid' : 'audio-grid'} aria-busy="true" aria-label="正在加载封面">
      {Array.from({ length: anime ? 8 : 6 }, (_, i) => (
        <div className="sk-box loading-cover" key={i} />
      ))}
    </div>
  );
}
