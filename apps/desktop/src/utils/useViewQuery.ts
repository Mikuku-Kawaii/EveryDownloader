import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react';
import { loadView, subscribeView, viewGeneration, viewSnapshot, VIEW_TTL, type ViewLoader } from './viewCache';

/** 同一帧读取当前选择的数据；进入可见页面时才检查是否需要请求。 */
export function useViewQuery<T>(
  key: string | null, load: ViewLoader<T>,
  { enabled = true, maxAgeMs = VIEW_TTL, retryKey = 0, refreshKey = 0 } = {},
) {
  const subscribe = useCallback((notify: () => void) => subscribeView(key, notify), [key]);
  const snapshot = useSyncExternalStore(subscribe, () => viewSnapshot<T>(key));
  const generation = useSyncExternalStore(subscribe, () => viewGeneration(key));
  const lastRefresh = useRef(0);
  const lastGeneration = useRef(viewGeneration());
  useEffect(() => {
    if (key === null || !enabled) return;
    // 代理等全局配置变化后跳过服务端旧快照，同时保留各页面的查询和筛选。
    const force = refreshKey !== lastRefresh.current || lastGeneration.current !== viewGeneration();
    lastGeneration.current = viewGeneration();
    lastRefresh.current = refreshKey;
    void loadView(key, load, force, maxAgeMs).catch(() => {});
  }, [key, enabled, load, maxAgeMs, retryKey, refreshKey, generation]);

  function refresh() {
    if (key !== null && enabled) void loadView(key, load, true, maxAgeMs).catch(() => {});
  }
  return {
    data: snapshot.data,
    loading: enabled && key !== null && (Boolean(snapshot.request) || (snapshot.updatedAt === undefined && !snapshot.error)),
    error: snapshot.error,
    refresh,
  };
}
