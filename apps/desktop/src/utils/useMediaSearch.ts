import { useAppStore } from '@/store/useAppStore';
import { useCallback, useEffect, useState } from 'react';
import { api } from '@/api/client';
import type { SearchResponse } from '@/types/api';
import { orderResults, exactKey, workKey, type CompareOptions, type OrderedResults } from './resourceOrder';
import { loadView, mediaGeneration, viewKey, VIEW_TTL } from './viewCache';
import { useViewQuery } from './useViewQuery';

export const SOURCE_NAMES: Record<string, string> = {
  bt: '全部 BT 种子',
  http: '全部直链',
  quark: '夸克网盘',
  baidu: '百度网盘',
  aliyun: '阿里云盘',
  pan123: '123 云盘',
  uc: 'UC 网盘',
  yifysubtitles: 'YIFY Subtitles',
  tpb: 'The Pirate Bay',
  yts: 'YTS',
  knaben: 'Knaben',
  archive_movies: 'Internet Archive',
  blender: 'Blender',
  nyaa: 'Nyaa',
  mikan: 'Mikan',
  dmhy: '动漫花园',
  bangumi_moe: '萌番组',
  nyaa_audio: 'Nyaa Audio',
  bandcamp: 'Bandcamp',
  khinsider: 'KHInsider',
  slskd: 'Soulseek',
  dmhy_music: '动漫花园音乐',
  zophar: 'Zophar',
  ocremix: 'OC ReMix',
  archive_audio: 'Netlabels',
  asmr_one: 'asmr.one',
  japanese_asmr: 'Japanese ASMR',
  ximalaya_asmr: '喜马拉雅 ASMR',
  firstory_asmr: 'Firstory ASMR',
  asmr_jp: '日语 ASMR',
  asmr_en: '英语 ASMR',
  youtube: 'YouTube',
  youtube_channels: 'YouTube 频道',
  podcasts: 'iTunes 播客',
  netease: '网易云音乐',
  qqmusic: 'QQ 音乐',
  youtube_music: 'YouTube Music',
  bilibili_music: 'B站音乐',
  nasa: 'NASA 影像库',
  bangumi: 'Bangumi.tv',
  bangumi_tv: 'Bangumi.tv',
  subsplease: 'SubsPlease',
  anilist: 'AniList',
  acgnx: 'AcgnX',
  kisssub: '爱恋',
  comicat: '漫猫',
  knaben_anime: 'Knaben 动画',
  eztv: 'EZTV',
  torrents_csv: 'Torrents-CSV',
  knaben_tv: 'Knaben 剧集',
  knaben_audio: 'Knaben 音频',
  opensubtitles: 'OpenSubtitles',
  xunlei_sub: '迅雷字幕',
  cloud_search: '聚合公开网盘',
  opensubtitles_v3: 'OpenSubtitles v3',
  xunlei: '迅雷字幕',
  xunlei_subtitles: '迅雷字幕',
  tmdb: 'TMDB',
  subhd: 'SubHD',
  zimuku: 'Zimuku',
  librivox: 'LibriVox',
  musicbrainz: 'MusicBrainz',
  deezer: 'Deezer',
  openverse_audio: 'Openverse 音频',
  hearthis: 'Hearthis',
  soundcloud: 'SoundCloud',
  bilibili: '哔哩哔哩',
  nicovideo: 'NicoNico',
  niconico: 'NicoNico',
  peertube: 'PeerTube',
  internet_archive: 'Internet Archive',
  huggingface: 'Hugging Face',
  modelscope: 'ModelScope 魔搭',
  github_search: 'GitHub Releases',
  gutendex: 'Project Gutenberg',
  openlibrary: 'Open Library',
  standard_ebooks: 'Standard Ebooks',
  arxiv: 'arXiv',
  wikimedia: 'Wikimedia Commons',
  openverse: 'Openverse',
  fdroid: 'F-Droid',
  cloud: '聚合公开网盘',
  public_library: '公开资源库',
  acgrip: 'ACG.RIP',
  tokyotosho: 'Tokyo Toshokan',
  nyaa_live: 'Nyaa 真人影视',
};

export const ASMR_SOURCES = [
  'asmr_one', 'japanese_asmr', 'ximalaya_asmr', 'firstory_asmr', 'asmr_jp', 'asmr_en', 'youtube_channels', 'youtube',
];

export const ANIME_SOURCES = [
  'nyaa',
  'mikan',
  'dmhy',
  'bangumi_moe',
  'acgrip',
  'tokyotosho',
  'subsplease',
  'acgnx',
  'kisssub',
  'comicat',
  'knaben_anime',
];
export const MOVIE_SOURCES = [
  'tpb',
  'yts',
  'knaben',
  'eztv',
  'torrents_csv',
  'knaben_tv',
  'archive_movies',
  'blender',
  'nyaa_live',
  'nasa',
];
export const BROWSE_ONLY_MUSIC_SOURCES = new Set(['qqmusic', 'deezer']);

export const MUSIC_SOURCES = [
  'bilibili_music',
  'youtube_music',
  'nyaa_audio',
  'dmhy_music',
  'knaben_audio',
  'bandcamp',
  'hearthis',
  'openverse_audio',
  'zophar',
  'ocremix',
  'archive_audio',
  'netease',
  'qqmusic',
  'deezer',
];
export const SEEDER_OPTIONS = ['不限', '≥ 1', '≥ 10', '≥ 50', '≥ 100', '≥ 200'];
export function minimumSeeders(option: string) {
  return Number(option.replace('≥ ', '')) || undefined;
}

export function sourceFailure(data?: SearchResponse) {
  const statuses = Object.entries(data?.provider_status ?? {});
  const failed = statuses.filter(([, status]) => !status.ok);
  if (!failed.length) {
    const partial = statuses.filter(([, status]) => status.status === 'degraded' && status.message);
    return partial.length ? partial.map(([key]) => SOURCE_NAMES[key] || key).join('、') + ' 只返回了部分结果。' : '';
  }
  const hasHealthy = failed.length < statuses.length;
  const surfaced = hasHealthy
    ? failed.filter(
        ([key, status]) =>
          status.status !== 'auth_required' && !['slskd', 'khinsider', 'zimuku', 'opensubtitles'].includes(key),
      )
    : failed;
  if (!surfaced.length) return '';
  const names = surfaced.map(([key]) => SOURCE_NAMES[key] || key).join('、');
  return surfaced.length === statuses.length
    ? `当前来源均未能完成检索（${names}）。${surfaced[0][1].message || '请检查网络或代理后重试。'}`
    : `${names} 暂不可用，其余来源已返回。`;
}

interface PagedSearchResponse extends OrderedResults {
  has_next?: boolean;
  pool_total?: number;
  partial?: boolean;
}
interface BrowsePool {
  batches: SearchResponse[][];
  exhausted: boolean;
  updated: number;
  seen: Set<string>;
}
const pools = new Map<string, BrowsePool>();
type Cursor = { scope: string; page: number; depth: number; visited: string[] };
const positions = new Map<string, Cursor>();

function initialCursor(section: string, scope: string, poolKey: string, paged: boolean): Cursor {
  const last = positions.get(section);
  const pool = pools.get(poolKey);
  if (last?.scope === scope && (!paged || (pool && Date.now() - pool.updated < VIEW_TTL))) return last;
  return { scope, page: 1, depth: 0, visited: [] };
}

function remember<T>(map: Map<string, T>, key: string, value: T) {
  map.delete(key);
  map.set(key, value);
  if (map.size > 20) map.delete(map.keys().next().value!);
}

function failure(source: string, page: number, error: unknown): SearchResponse {
  return {
    items: [], total: 0, page, is_fallback: false,
    provider_status: { [source]: {
      ok: false, count: 0, status: 'offline', error_code: null, latency_ms: null, cached: false,
      is_fallback: false, cooldown_until: null, message: error instanceof Error ? error.message : '来源请求失败',
    } },
  };
}

/** 分批补齐本地筛选结果。各来源单页独立缓存，改变布局或本地条件时复用原始数据。 */
export function useMediaSearch(
  params: Parameters<typeof api.search>[0],
  sources: string,
  options: { enabled: boolean; retryKey?: number; refreshKey?: number; pageSize?: number; browse?: CompareOptions },
) {
  const signature = JSON.stringify(params, Object.keys(params).sort());
  const compare = JSON.stringify(options.browse || {});
  const pageSize = options.pageSize;
  const scope = viewKey(signature, sources, options.retryKey, pageSize, compare);
  const section = params.category === 'audio' && params.subtype === 'asmr'
    ? options.browse?.filters && 'tags' in options.browse.filters ? 'asmr' : 'podcasts' : String(params.category);
  const anyTag = options.browse?.filters?.facets?.tagMode === 'any';
  // 只有会改变上游分页内容的排序才分开缓存。其余排序复用已加载的全部批次。
  const remoteSort = params.category === 'movie'
    ? params.sort === '做种数优先' ? '做种数优先' : '相关度'
    : ['asmr', 'podcasts'].includes(section) && ['最新上架', '好评率优先'].includes(String(params.sort))
      ? String(params.sort) : '来源推荐';
  const rawSignature = JSON.stringify({ ...JSON.parse(signature), sort: remoteSort });
  const poolKey = viewKey(mediaGeneration(sources), rawSignature, sources, anyTag, options.retryKey);
  const [cursor, setCursor] = useState(() => initialCursor(section, scope, poolKey, !!pageSize));
  const current = cursor.scope === scope ? cursor : initialCursor(section, scope, poolKey, !!pageSize);
  if (cursor !== current) setCursor(current);
  useEffect(() => { if (options.enabled) remember(positions, section, current); }, [section, current, options.enabled]);
  const { page, depth, visited } = current;
  const key = viewKey('media-search', signature, page, sources, pageSize, compare, depth, options.retryKey, JSON.stringify(visited));
  const load = useCallback(
    async (refresh: boolean, publish: (data: PagedSearchResponse) => void): Promise<PagedSearchResponse> => {
      const parsed = JSON.parse(rawSignature) as Parameters<typeof api.search>[0];
      const rules = JSON.parse(compare) as CompareOptions;
      rules.sort = String(JSON.parse(signature).sort || '综合推荐');
      if (!refresh) rules.visited = visited;
      rules.query = String(parsed.q || '');
      const names = sources.split(',').filter(Boolean);
      const tags = parsed.asmr_tag;
      const groups = rules.filters?.facets?.tagMode === 'any' && Array.isArray(tags) && tags.length > 1
        ? tags.map((tag) => [tag]) : [tags];
      const requests = names.flatMap((source) => groups.map((group) => ({ source, group })));
      const readBatch = async (n: number, partial?: (parts: SearchResponse[]) => void) => {
        const results: SearchResponse[] = [];
        await Promise.all(requests.map(async ({ source, group }, index) => {
          const raw = { ...parsed, ...(group ? { asmr_tag: group } : {}), provider: source, page: n };
          const get = (force: boolean) => api.search({ ...raw, refresh: force || undefined });
          try {
            results[index] = pageSize || requests.length > 1
              ? await loadView(viewKey('media-search', JSON.stringify(raw), n, source, 'raw'), get, refresh)
              : await get(refresh);
          } catch (error) {
            if (requests.length === 1 && !pageSize) throw error;
            results[index] = failure(source, n, error);
          }
          if (requests.length > 1) partial?.(results.filter(Boolean));
        }));
        return results;
      };
      if (!pageSize) {
        const merged = (raw: SearchResponse[]) => ({ ...orderResults([raw], rules), page });
        return merged(await readBatch(page, (part) => publish(merged(part))));
      }

      const prev = pools.get(poolKey);
      const ttl = prev?.batches.some((batch) => batch.some((r) => r.is_fallback)) ? 30_000 : VIEW_TTL;
      const pool: BrowsePool = !refresh && prev && Date.now() - prev.updated < ttl
        ? prev : { batches: [], seen: new Set(), exhausted: false, updated: Date.now() };
      remember(pools, poolKey, pool);
      const slice = (ordered: OrderedResults, done: boolean): PagedSearchResponse => {
        const visiblePage = done ? Math.min(page, Math.max(1, Math.ceil(ordered.total / pageSize))) : page;
        const offset = (visiblePage - 1) * pageSize;
        return { ...ordered, page: visiblePage, items: ordered.items.slice(offset, offset + pageSize),
          has_next: ordered.total > offset + pageSize || !done, pool_total: ordered.total,
          partial: !done && ordered.total < page * pageSize };
      };

      let result = orderResults(pool.batches, rules);
      const target = page * pageSize;
      // 每轮最多追加三批，条件很窄时交给用户决定是否继续，避免无限扫描。
      for (let step = 0; step < 3 && !pool.exhausted && (result.total < target || pool.batches.length < depth); step++) {
        const currentPage = pool.batches.length + 1;
        const batch = await readBatch(currentPage, currentPage === 1
          ? (part) => publish(slice(orderResults([part], rules), false)) : undefined);
        // 同一原始页可由多个筛选视图同时等待，完成时只合并一次。
        if (pool.batches.length >= currentPage) {
          result = orderResults(pool.batches, rules);
          continue;
        }
        const before = pool.seen.size;
        for (const response of batch) for (const item of response.items) pool.seen.add(exactKey(item));
        pool.batches.push(batch);
        pool.exhausted = before === pool.seen.size;
        result = orderResults(pool.batches, rules);
        pool.updated = Date.now();
        if (!result.fetched && pool.exhausted && pools.get(poolKey) === pool) pools.delete(poolKey);
        if (!pool.exhausted && result.total < target) publish(slice(result, false));
      }
      return slice(result, pool.exhausted);
    },
    [signature, rawSignature, compare, sources, page, depth, pageSize, poolKey, visited],
  );
  const query = useViewQuery(options.enabled ? key : null, load, {
    ...options, maxAgeMs: pageSize ? 0 : VIEW_TTL,
  });
  useEffect(() => {
    if (query.data?.provider_status) useAppStore.getState().recordSources(query.data.provider_status);
  }, [query.data]);
  const visiblePage = query.data?.page ?? page;
  const change = (next: number, more = false) => {
    const data = query.data;
    const ids = visited.slice();
    if (pageSize && data) {
      const index = (visiblePage - 1) * pageSize;
      ids.splice(index, data.items.length, ...data.items.map(options.browse?.group ? workKey : exactKey));
    }
    const fetched = pools.get(poolKey)?.batches.length ?? 0;
    setCursor({ scope, page: Math.max(1, next), depth: fetched + Number(more), visited: ids });
  };
  return { ...query, page: visiblePage, setPage: change, more: () => change(visiblePage, true),
    pageSize, hasNext: query.data?.has_next, poolTotal: query.data?.pool_total };
}
