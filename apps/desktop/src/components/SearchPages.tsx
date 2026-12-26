interface SearchPagesProps {
  page: number;
  count: number;
  loading: boolean;
  setPage: (page: number) => void;
  hasNext?: boolean;
  total?: number;
  pageSize?: number;
  more?: () => void;
  data?: { partial?: boolean };
}

/** 页码归属当前查询，从空页仍可返回已有结果；支持固定每页条数禁用态提示。 */
export function SearchPages({ page, count, loading, setPage, hasNext, total, pageSize, more, data }: SearchPagesProps) {
  if (page === 1 && count === 0 && !hasNext) return null;
  const disableNext = loading || (hasNext !== undefined ? !hasNext : count === 0);
  const totalPages = pageSize && total && total > 0 ? Math.max(page, Math.ceil(total / pageSize)) : null;
  return (
    <nav className="inline-switch" aria-label="搜索结果分页">
      <button type="button" className="ml-button sm" disabled={page === 1} onClick={() => setPage(page - 1)}>上一页</button>
      <span className="mono" aria-live="polite">
        {pageSize
          ? hasNext === false && totalPages
            ? `第 ${page} / ${totalPages} 页 · 每页 ${pageSize} 条`
            : `第 ${page} 页 · 每页 ${pageSize} 条`
          : `第 ${page} 页`}
      </span>
      {more && data?.partial
        ? <button type="button" className="ml-button sm" disabled={loading} onClick={more}>继续查找</button>
        : <button type="button" className="ml-button sm" disabled={disableNext} onClick={() => setPage(page + 1)}>下一页</button>}
    </nav>
  );
}
