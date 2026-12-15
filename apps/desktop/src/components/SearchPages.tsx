interface SearchPagesProps {
  page: number;
  count: number;
  loading: boolean;
  setPage: (page: number) => void;
}

/** 页码归属当前查询，从空页仍可返回已有结果。 */
export function SearchPages({ page, count, loading, setPage }: SearchPagesProps) {
  if (page === 1 && count === 0) return null;
  return (
    <nav className="inline-switch" aria-label="搜索结果分页">
      <button type="button" className="ml-button sm" disabled={page === 1} onClick={() => setPage(page - 1)}>上一页</button>
      <span className="mono" aria-live="polite">第 {page} 页</span>
      <button type="button" className="ml-button sm" disabled={count === 0 || loading} onClick={() => setPage(page + 1)}>下一页</button>
    </nav>
  );
}
