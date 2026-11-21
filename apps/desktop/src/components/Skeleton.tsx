/** 全站统一的 Shimmer 骨架屏组件，消除切换与初次加载的白屏闪烁 */

export function BangumiGridSkeleton({ count = 12 }: { count?: number }) {
  return (
    <div className="bangumi-day-section" aria-busy="true" aria-label="正在加载番剧封面墙">
      <div className="bangumi-day-header">
        <div className="sk-box" style={{ width: 68, height: 18, borderRadius: 6 }} />
        <div className="bangumi-day-line" />
        <div className="sk-box" style={{ width: 46, height: 18, borderRadius: 999 }} />
      </div>
      <div className="bangumi-grid">
        {Array.from({ length: count }).map((_, idx) => (
          <div key={idx} className="bangumi-card" style={{ pointerEvents: 'none' }}>
            <div className="bangumi-poster sk-box" style={{ borderRadius: 0 }} />
            <div className="bangumi-card-body">
              <div className="sk-box" style={{ width: '88%', height: 13 }} />
              <div className="sk-box" style={{ width: '58%', height: 13 }} />
              <div className="sk-box" style={{ width: '46%', height: 10, marginTop: 2 }} />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function BangumiDetailSkeleton() {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }} aria-busy="true" aria-label="正在加载番剧详情">
      <div className="ed-card bangumi-detail-hero">
        <div className="bangumi-detail-poster sk-box" />
        <div style={{ flex: 1, minWidth: 220, display: 'grid', gap: 10 }}>
          <div className="sk-box" style={{ width: '48%', height: 20 }} />
          <div style={{ display: 'flex', gap: 8 }}>
            <div className="sk-box" style={{ width: 72, height: 22, borderRadius: 999 }} />
            <div className="sk-box" style={{ width: 92, height: 22, borderRadius: 999 }} />
          </div>
          <div className="sk-box" style={{ width: '70%', height: 13 }} />
        </div>
      </div>
      <div className="ed-card" style={{ padding: 14, display: 'grid', gap: 12 }}>
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16 }}>
            <div style={{ flex: 1, display: 'grid', gap: 6 }}>
              <div className="sk-box" style={{ width: `${68 + (i % 3) * 10}%`, height: 14 }} />
              <div className="sk-box" style={{ width: '32%', height: 11 }} />
            </div>
            <div className="sk-box" style={{ width: 64, height: 24, borderRadius: 6 }} />
          </div>
        ))}
      </div>
    </div>
  );
}

export function MediaCardGridSkeleton({ wide = false, count = 8 }: { wide?: boolean; count?: number }) {
  return (
    <div className={wide ? 'asmr-grid' : 'album-grid'} aria-busy="true" aria-label="正在加载媒体卡片">
      {Array.from({ length: count }).map((_, idx) => (
        <div key={idx} className="ed-card" style={{ overflow: 'hidden' }}>
          <div className={`art-cover ${wide ? 'wide' : ''} sk-box`} style={{ borderRadius: 0 }} />
          <div className="card-content">
            <div className="sk-box" style={{ width: '86%', height: 14 }} />
            <div className="sk-box" style={{ width: '62%', height: 12 }} />
            <div className="card-foot" style={{ marginTop: 4 }}>
              <div className="sk-box" style={{ width: 58, height: 12 }} />
              <div className="sk-box" style={{ width: 82, height: 26, borderRadius: 7 }} />
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

export function MovieTableRowsSkeleton({ rows = 7 }: { rows?: number }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, idx) => (
        <tr key={idx} style={{ pointerEvents: 'none' }}>
          <td>
            <div className="movie-row-cell">
              <div className="movie-row-poster sk-box" />
              <div style={{ flex: 1, minWidth: 0, display: 'grid', gap: 7 }}>
                <div className="sk-box" style={{ width: `${65 + (idx % 3) * 11}%`, height: 14 }} />
                <div style={{ display: 'flex', gap: 6 }}>
                  <div className="sk-box" style={{ width: 56, height: 18, borderRadius: 999 }} />
                  <div className="sk-box" style={{ width: 42, height: 18, borderRadius: 999 }} />
                  <div className="sk-box" style={{ width: 48, height: 18, borderRadius: 999 }} />
                </div>
              </div>
            </div>
          </td>
          <td>
            <div className="sk-box" style={{ width: 56, height: 14 }} />
          </td>
          <td>
            <div className="sk-box" style={{ width: 50, height: 20, borderRadius: 999 }} />
          </td>
        </tr>
      ))}
    </>
  );
}

export function CompactTableRowsSkeleton({ cols = 4, rows = 6 }: { cols?: number; rows?: number }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, idx) => (
        <tr key={idx} style={{ pointerEvents: 'none' }}>
          <td colSpan={cols}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16 }}>
              <div style={{ flex: 1, display: 'grid', gap: 6 }}>
                <div className="sk-box" style={{ width: `${62 + (idx % 3) * 12}%`, height: 14 }} />
                <div className="sk-box" style={{ width: '34%', height: 11 }} />
              </div>
              <div className="sk-box" style={{ width: 64, height: 20, borderRadius: 999 }} />
              <div className="sk-box" style={{ width: 72, height: 26, borderRadius: 7 }} />
            </div>
          </td>
        </tr>
      ))}
    </>
  );
}
