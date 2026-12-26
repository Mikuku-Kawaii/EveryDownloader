import type { Facets, StageFilterValues, FilterStageKey } from '@/store/stageFilters';
import type { MediaItem, SearchResponse } from '@/types/api';
import { filterText } from './filterText';
import { isDownloadableMedia } from './media';

export type Filters = StageFilterValues[FilterStageKey];
export interface CompareOptions {
  filters?: Filters;
  group?: boolean;
  reverse?: boolean;
  muted?: string[];
  query?: string;
  sort?: string;
  visited?: string[];
}
export interface OrderedResults extends SearchResponse {
  fetched: number;
  matched: number;
  versions: Map<string, MediaItem[]>;
  candidates: MediaItem[];
}

export const orderOptions = {
  anime: ['综合推荐', '最新发布时间', '集数', '做种数优先', '文件体积升序', '分辨率', '标题升序', '来源'],
  movie: ['综合推荐', '相关度', '上映年份', '评分', '画质优先', '做种数优先', '最新发布', '体积升序', '标题升序', '来源'],
  audio: ['综合推荐', '来源推荐', '音质优先', '最新发布', '歌手', '专辑', '时长', '体积升序', '标题升序', '来源'],
  asmr: ['综合推荐', '最新上架', '销量 / 热度优先', '好评率优先', '评价人数', '时长', '标题升序', '来源'],
  podcasts: ['综合推荐', '来源推荐', '最新上架', '节目顺序', '时长', '标题升序', '体积升序', '来源'],
};

const collator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });
const clean = (s: unknown) => String(s ?? '').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
const numeric = (v: unknown) => v != null && v !== '' && Number.isFinite(Number(v)) ? Number(v) : undefined;
export const itemKey = (item: MediaItem) => item.provider + ':' + item.id;
export const ascending = (key: string) => /升序|集数|节目顺序|播出顺序|歌手|专辑|来源$|名称|类型|剩余时间/.test(key);
const sortTitles: Record<string, string> = {
  标题升序: '标题', 文件体积升序: '文件体积', 体积升序: '体积', 最新发布时间: '发布时间', 最新发布: '发布时间',
  最新上架: '上架时间', 最近更新: '更新时间', 做种数优先: '做种数', 好评率优先: '评分', '销量 / 热度优先': '销量',
};
export const sortTitle = (sort: string) => sortTitles[sort] ?? sort;
export function compareValues(a: unknown, b: unknown, asc: boolean) {
  const unknown = (v: unknown) => v == null || v === '' || (typeof v === 'number' && !Number.isFinite(v));
  if (unknown(a) || unknown(b)) return Number(unknown(a)) - Number(unknown(b));
  return (asc ? 1 : -1) * (typeof a === 'number' && typeof b === 'number' ? a - b : collator.compare(String(a), String(b)));
}

export function seconds(text?: string | null) {
  if (!text || !/^\d+:[0-5]\d(?::[0-5]\d)?$/.test(text)) return undefined;
  return text.split(':').reduce((n, v) => n * 60 + Number(v), 0);
}

export function inRange(value: number | null | undefined, lo?: string, hi?: string, unit = 1) {
  if (!lo && !hi) return true;
  return value != null && Number.isFinite(value) && (!lo || value >= Number(lo) * unit) && (!hi || value <= Number(hi) * unit);
}

export function inPeriod(text: string | null | undefined, f: Facets, now = Date.now()) {
  if (!f.since && !f.until && !f.recent) return true;
  const date = Date.parse(text || '');
  return Number.isFinite(date) && (!f.since || date >= Date.parse(f.since + 'T00:00:00')) &&
    (!f.until || date <= Date.parse(f.until + 'T23:59:59.999')) &&
    (!f.recent || date >= now - Number(f.recent) * 86400000);
}

export function permittedSources(names: string[], f?: Facets) {
  return names.filter((name) => (!f?.sources?.length || f.sources.includes(name)) && !f?.omitSources?.includes(name));
}

function technical(item: MediaItem) {
  return [item.title, ...item.quality_tags, ...(item.metadata.formats || [])].join(' ');
}

function qualityScore(item: MediaItem) {
  const text = technical(item);
  if (item.category === 'audio') {
    if (/24[\s-]?bit|hi[- ]?res/i.test(text)) return 1;
    if (/flac|alac|wav|无损/i.test(text)) return 0.85;
    if (/mp3|aac|m4a|opus/i.test(text)) return 0.45;
    return undefined;
  }
  if (/4320|8k/i.test(text)) return 1;
  if (/2160|4k|uhd/i.test(text)) return /remux/i.test(text) ? 0.98 : 0.9;
  if (/1080/i.test(text)) return 0.68;
  if (/720/i.test(text)) return 0.46;
  if (/480/i.test(text)) return 0.25;
  return undefined;
}

export function episodeOf(item: MediaItem) {
  const title = item.title.normalize('NFKC');
  return numeric(item.metadata.episode ?? title.match(/(?:第\s*|\b(?:S\d{1,2})?E(?:P)?\.?\s*|#| - |\[)(\d{1,3})(?:[集话話回期\]]|\b)/i)?.[1]);
}

export function yearOf(item: MediaItem) {
  return numeric(item.metadata.release_year ?? item.metadata.year ?? item.title.match(/\b(?:19|20)\d{2}\b/)?.[0]);
}

/** 相同下载实体去重，不用标题删除可独立选择的不同版本。 */
export function exactKey(item: MediaItem) {
  const hash = String(item.metadata.info_hash || String(item.download_payload.magnet || '').match(/btih:([a-f\d]{40}|[a-z2-7]{32})\b/i)?.[1] || '');
  if (hash) return 'bt:' + hash.toLowerCase();
  if (item.download_payload.torrent_url) return 'torrent:' + item.download_payload.torrent_url;
  const link = String(item.download_payload.url || '').match(/(?:youtu\.be\/|youtube\.com\/(?:watch\?v=|shorts\/))([\w-]{11})/i);
  return link ? 'yt:' + link[1] : 'id:' + itemKey(item);
}

function movieKey(item: MediaItem, preferId = true) {
  const title = item.title.normalize('NFKC');
  const series = title.match(/\bS\d{1,2}(?:E\d{1,3})?\b|第\s*\d+\s*[季集]/i)?.[0]?.toLowerCase() || '';
  const imdb = String(item.metadata.imdb_id || '').toLowerCase();
  if (preferId && /^tt\d+$/.test(imdb)) return 'imdb:' + imdb + ':' + series;
  const year = yearOf(item);
  if (!year) return;
  const name = clean(title.split(String(year))[0].split(/\b(?:2160p|1080p|720p|4k|uhd|blu-?ray|web-dl|remux)\b/i)[0]);
  if (name) return ['film', name, year, series].join(':');
}

/** 强标识优先。缺少年份、集数或艺人时避免按相似标题强行合并。 */
export function workKey(item: MediaItem) {
  const m = item.metadata;
  const title = item.title.normalize('NFKC');
  const fallback = 'one:' + itemKey(item);
  if (item.subtype === 'asmr') {
    const code = m.rj_code?.match(/^RJ0*(\d+)$/i);
    return code ? 'rj:' + code[1] : fallback;
  }
  if (item.category === 'movie') return movieKey(item) || fallback;
  if (item.category === 'anime') {
    const episode = episodeOf(item);
    const name = clean(title.replace(/^(?:\[[^\]]+\]\s*)+/, '').split(/(?:第\s*\d| - \d|\[\d|\b(?:S\d{1,2})?E(?:P)?\d)/i)[0]);
    const season = title.match(/\bS(\d{1,2})E/i)?.[1] || '';
    return name && episode != null && !/\d+\s*[-~]\s*\d+|合集|全集/.test(title)
      ? ['anime', name, season, episode].join(':') : fallback;
  }
  if (item.category === 'audio') {
    const artist = clean(m.artist || item.subtitle);
    const name = clean(title.replace(/\s*[\[(](?:FLAC|Hi-Res|MP3|WAV|AAC)[\])]\s*$/i, ''));
    const album = clean(m.album || m.album_name);
    return artist && name ? ['music', item.subtype, artist, album, name].join(':') : fallback;
  }
  return fallback;
}

const languages: Record<string, RegExp> = {
  中文: /^(zh|cmn|chinese|中文|汉语)/i, 日语: /^(ja|jpn|japanese|日本語|日语)/i,
  英语: /^(en|english|英语|英文)/i, 韩语: /^(ko|korean|韩语)/i,
};

export function matchesMedia(item: MediaItem, filters?: Filters, muted: string[] = []) {
  const m = item.metadata;
  const names = m.work_tags?.map((tag) => tag.name);
  if (muted.length && names?.some((name) => muted.includes(name))) return false;
  if (!filters) return true;
  const f = filters.facets || {};
  const text = technical(item);
  if (f.sources?.length && !f.sources.includes(item.provider) || f.omitSources?.includes(item.provider)) return false;
  if (f.include || f.exclude) {
    const words = [text, item.subtitle, m.artist, m.subgroup, m.circle, m.rj_code, ...(m.cv_list || []), ...(names || [])];
    if (f.include && !filterText(f.include)(...words)) return false;
    if (f.exclude?.trim().split(/\s+/).some((word) => filterText(word)(...words))) return false;
  }
  if ('quality' in filters && filters.quality === '剧集合集' && !/合集|全集|剧集|完结|complete|season|S\d{1,2}\b/i.test(text)) return false;
  if ('minSeeders' in filters && filters.minSeeders !== '不限' && (item.seeders ?? -1) < Number(filters.minSeeders.replace(/\D/g, ''))) return false;
  if (f.subgroup && !filterText(f.subgroup)(m.subgroup, item.title, item.subtitle)) return false;
  if (f.codec && !(f.codec === 'HEVC' ? /hevc|[hx]\.?265/i : f.codec === 'AVC' ? /avc|[hx]\.?264/i : /av1/i).test(text)) return false;
  if (f.formats?.length && !f.formats.some((fmt) => fmt === '4K' ? /2160|4k|uhd/i.test(text)
    : fmt === 'BLURAY' ? /blu[\s-]?ray|bdrip/i.test(text) : text.toUpperCase().includes(fmt))) return false;
  if (!inRange(item.size_bytes, f.minSize, f.maxSize, 1048576) || !inPeriod(item.published_at, f)) return false;
  if (!inRange(numeric(m.rating ?? m.tmdb_rating), f.minRating) || !inRange(numeric(m.rating_count), f.minVotes)) return false;
  if (f.language && !languages[f.language]?.test(m.language || '')) return false;
  if ('duration' in filters) {
    const duration = seconds(m.duration_text);
    if (!inRange(duration, f.minMinutes, f.maxMinutes, 60)) return false;
    if (filters.duration !== '不限时长') {
      if (duration === undefined) return false;
      if (filters.duration === '不足 30 分钟' ? duration >= 1800
        : filters.duration === '30–60 分钟' ? duration < 1800 || duration >= 3600 : duration < 3600) return false;
    }
  }
  if ('tags' in filters) {
    if (filters.tags.length && names) {
      const has = (tag: { name: string }) => names.includes(tag.name);
      if (f.tagMode === 'any' ? !filters.tags.some(has) : !filters.tags.every(has)) return false;
    }
    if (filters.lrcOnly.startsWith('仅看') && m.subtitle_known && !m.has_lrc) return false;
    if (f.blocked?.length && (!names || f.blocked.some((tag) => names.includes(tag.name)))) return false;
    if (filters.lrcOnly === '无字幕' && (!m.subtitle_known || m.has_lrc)) return false;
    if (f.voices?.length && !f.voices.some((name) => filterText(name)(...(m.cv_list || [])))) return false;
    if (f.circles?.length && !f.circles.some((name) => filterText(name)(m.circle))) return false;
  }
  return true;
}

function relevance(item: MediaItem, q: string) {
  const name = clean(item.title);
  const query = clean(q);
  if (!query) return 0.5;
  const match = numeric(item.metadata.search_relevance);
  if (match === 3) return 1;
  if (query === name || query === clean(item.metadata.rj_code) || query === clean(item.metadata.imdb_id)) return 1;
  if (match === 2) return 0.95;
  if (name.startsWith(query)) return 0.92;
  if (name.includes(query)) return 0.82;
  if (filterText(q)(item.title, item.subtitle, item.metadata.artist, item.metadata.circle, ...item.metadata.cv_list || [])) return 0.72;
  return match === 1 ? 0.7 : 0;
}

function trend(item: MediaItem) {
  return numeric(item.metadata.sales ?? item.seeders ?? item.metadata.rating_count);
}

function orderValue(item: MediaItem, sort: string, query: string, max: number, now: number) {
  const m = item.metadata;
  const time = Date.parse(item.published_at || '');
  if (sort === '相关度') return relevance(item, query);
  if (sort.includes('体积')) return item.size_bytes;
  if (sort.startsWith('标题')) return item.title;
  if (sort.startsWith('最新')) return time;
  if (sort.startsWith('做种')) return item.seeders;
  if (sort === '上映年份') return yearOf(item);
  if (sort === '评分' || sort.startsWith('好评')) return numeric(m.rating ?? m.tmdb_rating);
  if (sort.startsWith('销量')) return numeric(m.sales);
  if (sort === '评价人数') return numeric(m.rating_count);
  if (sort === '来源') return item.provider;
  if (sort === '歌手') return m.artist || item.subtitle;
  if (sort === '专辑') return m.album || m.album_name || (item.subtype === 'album' ? item.title : null);
  if (sort === '时长') return seconds(m.duration_text);
  if (sort === '集数' || sort === '节目顺序') return episodeOf(item);
  if (['分辨率', '画质优先', '音质优先'].includes(sort)) return qualityScore(item);
  if (sort === '来源推荐') return 0;
  const popularity = trend(item);
  const quality = qualityScore(item) ?? (m.rating ? m.rating / (item.category === 'movie' ? 10 : 5) : 0.5);
  const hot = popularity == null || !max ? 0.5 : Math.log1p(popularity) / Math.log1p(max);
  const recent = Number.isFinite(time) ? 1 / (1 + Math.max(0, now - time) / 86400000 / 180) : 0.5;
  const available = isDownloadableMedia(item) ? (m.access_mode === 'account_download' ? 0.75 : 1) : 0;
  return 40 * relevance(item, query) + 25 * available + 15 * quality + 10 * hot + 10 * recent;
}

/** 按批次交错各源的原始顺序，合并后统一评分。相等时保留站点顺序，缺失值始终置底。 */
export function orderResults(batches: SearchResponse[][], options: CompareOptions): OrderedResults {
  const results = batches.flat();
  const live = results.some((r) => !r.is_fallback && r.items.length);
  const unique = new Map<string, MediaItem>();
  const maxima = new Map<string, number>();
  for (const batch of batches) {
    const groups = batch.filter((r) => !live || !r.is_fallback);
    for (let i = 0; groups.some((r) => i < r.items.length); i++) {
      for (const group of groups) {
        const item = group.items[i];
        if (!item) continue;
        const key = exactKey(item);
        const previous = unique.get(key);
        if (!previous) unique.set(key, item);
        else {
          const wasMatch = matchesMedia(previous, options.filters, options.muted);
          const isMatch = matchesMedia(item, options.filters, options.muted);
          if (isMatch && (!wasMatch || (!isDownloadableMedia(previous) && isDownloadableMedia(item)))) unique.set(key, item);
        }
        maxima.set(item.provider, Math.max(maxima.get(item.provider) || 0, trend(item) || 0));
      }
    }
  }
  const candidates = [...unique.values()];
  const now = Date.now();
  const sort = options.sort || '综合推荐';
  const ranked = candidates.filter((item) => matchesMedia(item, options.filters, options.muted))
    .map((item) => ({ item, value: orderValue(item, sort, options.query || '', maxima.get(item.provider) || 0, now) }));
  if (sort === '来源推荐') {
    if (options.reverse) ranked.reverse();
  } else {
    ranked.sort((a, b) => compareValues(a.value, b.value, ascending(sort) !== !!options.reverse));
  }
  // 同片名、年份和集号只能指向一个 IMDb 编号时，才把缺少编号的版本并过去。
  const aliases = new Map<string, string | null>();
  if (options.group) for (const { item } of ranked) {
    if (item.category !== 'movie' || !item.metadata.imdb_id) continue;
    const name = movieKey(item, false);
    const id = movieKey(item);
    if (!name || !id?.startsWith('imdb:')) continue;
    aliases.set(name, aliases.has(name) && aliases.get(name) !== id ? null : id);
  }
  const works = new Map<string, MediaItem[]>();
  for (const { item } of ranked) {
    const identity = options.group ? workKey(item) : exactKey(item);
    const key = aliases.get(identity) || identity;
    if (!works.has(key)) works.set(key, []);
    works.get(key)!.push(item);
  }
  const items: MediaItem[] = [];
  const versions = new Map<string, MediaItem[]>();
  // 已浏览的作品保持原位，新取回的高分资源从下一条未浏览的位置开始参与排序。
  const ordered = new Map<string, MediaItem[]>();
  for (const id of options.visited || []) {
    const key = aliases.get(id) || id;
    const group = works.get(key);
    if (group) ordered.set(key, group);
  }
  for (const [id, group] of works) ordered.set(id, group);
  for (const group of ordered.values()) {
    items.push(group[0]);
    if (group.length > 1) versions.set(itemKey(group[0]), group);
  }
  const provider_status: SearchResponse['provider_status'] = {};
  for (const result of results) for (const [source, next] of Object.entries(result.provider_status)) {
    const previous = provider_status[source];
    if (!previous) { provider_status[source] = next; continue; }
    const partial = previous.ok !== next.ok;
    const failure = previous.ok ? next : previous;
    provider_status[source] = {
      ...next, ok: previous.ok || next.ok, count: previous.count + next.count,
      ...(partial || previous.status === 'degraded'
        ? { status: 'degraded', message: previous.status === 'degraded' ? previous.message : failure.message || '部分请求失败' } : {}),
    };
  }
  return {
    items, total: items.length, page: 1, fetched: unique.size, matched: ranked.length, versions, candidates,
    is_fallback: !live && results.some((r) => r.is_fallback && r.items.length),
    provider_status,
  };
}
