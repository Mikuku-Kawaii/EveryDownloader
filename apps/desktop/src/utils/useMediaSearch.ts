import { useCallback, useEffect, useState } from 'react';
import { api } from '@/api/client';
import type { MediaItem, SearchResponse } from '@/types/api';
import { loadView, viewKey } from './viewCache';
import { useViewQuery } from './useViewQuery';

export const SOURCE_NAMES: Record<string, string> = {
  tpb: 'The Pirate Bay', yts: 'YTS', knaben: 'Knaben', archive_movies: 'Internet Archive', blender: 'Blender',
  nyaa: 'Nyaa', mikan: 'Mikan', dmhy: '动漫花园', bangumi_moe: '萌番组', nyaa_audio: 'Nyaa Audio',
  bandcamp: 'Bandcamp', khinsider: 'KHInsider', slskd: 'Soulseek', dmhy_music: '动漫花园音乐',
  zophar: 'Zophar', ocremix: 'OC ReMix', archive_audio: 'Netlabels',
  asmr_one: 'asmr.one', youtube: 'YouTube', youtube_channels: 'YouTube 频道', podcasts: 'ASMR 播客',
  netease: '网易云音乐', qqmusic: 'QQ 音乐', youtube_music: 'YouTube Music', nasa: 'NASA 影像库',
  acgrip: 'ACG.RIP', tokyotosho: 'Tokyo Toshokan', nyaa_live: 'Nyaa 真人影视',
};

export const MOVIE_SOURCES = ['tpb', 'yts', 'knaben', 'archive_movies', 'blender', 'nyaa_live', 'nasa'];
export const MUSIC_SOURCES = ['netease', 'qqmusic', 'youtube_music', 'nyaa_audio', 'bandcamp', 'dmhy_music',
  'zophar', 'ocremix', 'archive_audio', 'khinsider'];
export const SEEDER_OPTIONS = ['不限', '≥ 1', '≥ 10', '≥ 50', '≥ 100', '≥ 200'];
export function minimumSeeders(option: string) {
  return Number(option.replace('≥ ', '')) || undefined;
}

export function sourceFailure(data?: SearchResponse) {
  const statuses = Object.entries(data?.provider_status ?? {});
  const failed = statuses.filter(([, status]) => !status.ok);
  if (!failed.length) return '';
  const names = failed.map(([key]) => SOURCE_NAMES[key] || key).join('、');
  return failed.length === statuses.length
    ? `当前来源均未能完成检索（${names}）。${failed[0][1].message || '请检查网络或代理后重试。'}`
    : `${names} 暂不可用，其余来源已返回。`;
}

function combine(results: SearchResponse[], page: number, sort: unknown): SearchResponse {
  const live = results.filter((r) => !r.is_fallback && r.items.length);
  const groups = live.length ? results.filter((r) => !r.is_fallback) : results;
  const items: MediaItem[] = [];
  const seen = new Set<string>();
  // 交错展示各发布站的条目，同一视频或种子只留一份。
  for (let index = 0; groups.some((r) => index < r.items.length); index++) {
    for (const group of groups) {
      const item = group.items[index];
      if (!item) continue;
      const key = String(item.metadata.info_hash || item.download_payload.torrent_url || item.id);
      if (!seen.has(key)) {
        seen.add(key);
        items.push(item);
      }
    }
  }
  if (sort === '相关度') items.sort((a, b) => Number(b.metadata.search_relevance ?? 0) - Number(a.metadata.search_relevance ?? 0));
  if (sort === '做种数优先') items.sort((a, b) => (b.seeders ?? -1) - (a.seeders ?? -1));
  if (sort === '标题升序') items.sort((a, b) => a.title.localeCompare(b.title, 'zh-CN', { numeric: true }));
  if (sort === '文件体积升序' || sort === '体积升序') items.sort((a, b) => (a.size_bytes ?? Infinity) - (b.size_bytes ?? Infinity));
  if (sort === '最新发布时间' || sort === '最新发布' || sort === '最新上架') {
    items.sort((a, b) => Date.parse(b.published_at || '1970-01-01') - Date.parse(a.published_at || '1970-01-01'));
  }
  return { items, total: items.length, page, is_fallback: results.some((r) => r.is_fallback),
    provider_status: Object.assign({}, ...results.map((r) => r.provider_status)) };
}

/** 单源与聚合视图共享逐页缓存，慢源在返回时补入当前查询。 */
export function useMediaSearch(
  params: Parameters<typeof api.search>[0], sources: string,
  options: { enabled: boolean; retryKey?: number; refreshKey?: number },
) {
  const signature = JSON.stringify(params);
  const scope = viewKey(signature, sources, options.retryKey);
  const [cursor, setCursor] = useState({ scope, page: 1 });
  const page = cursor.scope === scope ? cursor.page : 1;
  useEffect(() => {
    setCursor((previous) => previous.scope === scope ? previous : { scope, page: 1 });
  }, [scope]);
  const setPage = (next: number) => setCursor({ scope, page: Math.max(1, next) });
  const key = viewKey('media-search', signature, page, sources);
  const load = useCallback(async (refresh: boolean, publish: (data: SearchResponse) => void) => {
    const names = sources.split(',');
    const get = (source: string, force: boolean) => api.search({ ...params, provider: source, page, refresh: force || undefined });
    if (names.length === 1) return combine([await get(names[0], refresh)], page, params.sort);
    const parts = new Map<string, SearchResponse>();
    const snapshot = () => combine(names.flatMap((name) => parts.has(name) ? [parts.get(name)!] : []), page, params.sort);
    await Promise.all(names.map(async (source) => {
      try {
        const data = await loadView(viewKey('media-search', signature, page, source), (force) => get(source, force), refresh);
        parts.set(source, data);
      } catch (error) {
        parts.set(source, { items: [], total: 0, page, is_fallback: true, provider_status: {
          [source]: { ok: false, count: 0, message: error instanceof Error ? error.message : '来源请求失败' },
        } });
      }
      publish(snapshot());
    }));
    return snapshot();
  }, [params, signature, sources, page]);
  const query = useViewQuery(options.enabled ? key : null, load, options);
  return { ...query, page, setPage };
}
