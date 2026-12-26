interface ViewEntry<T> {
  data?: T;
  updatedAt?: number;
  request?: Promise<T>;
  refreshing?: boolean;
  error?: Error;
}

export type ViewLoader<T> = (refresh: boolean, showSnapshot: (data: T) => void) => Promise<T>;

const entries = new Map<string, ViewEntry<unknown>>();
const listeners = new Map<string, Set<() => void>>();
const empty: ViewEntry<never> = {};
const MAX_ENTRIES = 120;
export const VIEW_TTL = 5 * 60_000;
let generation = 0;
const revisions = new Map<string, number>();

/** 缓存键按参数分段编码，搜索词中的标点不会与其他筛选条件冲突。 */
export function viewKey(...parts: (string | number | boolean | null | undefined)[]): string {
  return JSON.stringify(parts);
}

export function viewSnapshot<T>(key: string | null): ViewEntry<T> {
  return (key === null ? undefined : entries.get(key) as ViewEntry<T> | undefined) ?? empty;
}

export function viewGeneration(key?: string | null): number {
  return generation + (key ? revisions.get(key) ?? 0 : 0);
}

export function subscribeView(key: string | null, notify: () => void): () => void {
  if (key === null) return () => {};
  const group = listeners.get(key) ?? new Set();
  listeners.set(key, group);
  group.add(notify);
  return () => {
    group.delete(notify);
    if (!group.size) {
      listeners.delete(key);
      revisions.delete(key);
    }
  };
}

function publish<T>(key: string, entry: ViewEntry<T>): void {
  entries.delete(key);
  entries.set(key, entry);
  if (entries.size > MAX_ENTRIES) {
    for (const [oldKey, old] of entries) {
      if (!old.request && !listeners.has(oldKey)) entries.delete(oldKey);
      if (entries.size <= MAX_ENTRIES) break;
    }
  }
  listeners.get(key)?.forEach((notify) => notify());
}

export function getViewCache<T>(key: string, maxAgeMs = VIEW_TTL): { data: T; stale: boolean } | null {
  const entry = entries.get(key);
  if (entry?.updatedAt === undefined) return null;
  const data = entry.data as T;
  const fallback = data && typeof data === 'object' && 'is_fallback' in data && data.is_fallback;
  const ttl = fallback ? Math.min(maxAgeMs, 30_000) : maxAgeMs;
  return { data, stale: Date.now() - entry.updatedAt >= ttl };
}

export function setViewCache<T>(key: string, data: T, updatedAt = Date.now()): void {
  publish(key, { data, updatedAt });
}

/** 同一查询共用在途请求。切走后仍可填充缓存，清理前的旧请求不能写回。 */
export function loadView<T>(
  key: string, load: ViewLoader<T>, refresh = false, maxAgeMs = VIEW_TTL,
): Promise<T> {
  const current = viewSnapshot<T>(key);
  // 强制刷新可以取代普通请求，旧响应由下方的请求身份检查拦截。
  if (current.request && (!refresh || current.refreshing)) return current.request;
  const cached = getViewCache<T>(key, maxAgeMs);
  if (!refresh && cached && !cached.stale) {
    entries.delete(key);
    entries.set(key, current);
    return Promise.resolve(cached.data);
  }
  const request: Promise<T> = Promise.resolve().then(() => load(refresh, (data) => {
    // 先展示磁盘快照，在同一请求取得最终数据前仍保持刷新状态。
    const latest = viewSnapshot<T>(key);
    if (latest.request === request) publish(key, { ...latest, data });
  }));
  publish(key, { ...current, error: undefined, request, refreshing: refresh });
  request.then((data) => {
    if (entries.get(key)?.request === request) setViewCache(key, data);
  }, (cause: unknown) => {
    const latest = viewSnapshot<T>(key);
    if (latest.request === request) {
      publish(key, { data: latest.data, updatedAt: latest.updatedAt, error: cause instanceof Error ? cause : new Error('加载失败') });
    }
  });
  return request;
}

export function deleteViewCache(key: string): void {
  entries.delete(key);
  if (listeners.has(key)) revisions.set(key, (revisions.get(key) ?? 0) + 1);
  listeners.get(key)?.forEach((notify) => notify());
}

export function clearAllViewCache(): void {
  entries.clear();
  generation++;
  listeners.forEach((group) => group.forEach((notify) => notify()));
}

const accountRevisions = new Map<string, number>();

/** 让已聚合的多页结果也跟随登录状态失效。 */
export function mediaGeneration(sources: string) {
  return viewKey(generation, ...sources.split(',').map((source) => accountRevisions.get(source) || 0));
}

/** 登录变化只重取包含该音乐平台的结果，其余平台与封面继续复用。 */
export function invalidateMusicSource(source: string): void {
  accountRevisions.set(source, (accountRevisions.get(source) || 0) + 1);
  for (const key of Array.from(entries.keys())) {
    if (!key.startsWith('["media-search",')) continue;
    const sources = JSON.parse(key)[3] as string;
    if (sources.split(',').includes(source)) deleteViewCache(key);
  }
}
