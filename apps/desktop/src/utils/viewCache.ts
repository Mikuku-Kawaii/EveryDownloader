/**
 * 前端轻量 SWR 会话缓存：
 * - 切换舞台、返回封面墙或重复点开番剧/电影时瞬间回显上次成功数据，消除白屏闪烁；
 * - 清理缓存或点击「刷新」时自动穿透并覆写。
 */

interface CacheEntry<T> {
  data: T;
  updatedAt: number;
}

const store = new Map<string, CacheEntry<unknown>>();
const MAX_ENTRIES = 120;

export function getViewCache<T>(key: string, maxAgeMs = 5 * 60_000): { data: T; stale: boolean } | null {
  const hit = store.get(key);
  if (!hit) return null;
  // 命中时移到队尾维持 LRU 顺序
  store.delete(key);
  store.set(key, hit);
  const age = Date.now() - hit.updatedAt;
  return { data: hit.data as T, stale: age > maxAgeMs };
}

export function setViewCache<T>(key: string, data: T): void {
  store.delete(key);
  store.set(key, { data, updatedAt: Date.now() });
  while (store.size > MAX_ENTRIES) {
    const oldest = store.keys().next().value;
    if (oldest !== undefined) store.delete(oldest);
    else break;
  }
}

export function deleteViewCache(key: string): void {
  store.delete(key);
}

export function clearAllViewCache(): void {
  store.clear();
}
