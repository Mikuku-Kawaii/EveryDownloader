import { useAppStore } from '@/store/useAppStore';
import { useCallback, useEffect, useState } from 'react';
import { api } from '@/api/client';
import type { MediaItem, SearchResponse } from '@/types/api';
import { isDownloadableMedia } from './media';
import { loadView, viewKey } from './viewCache';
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
  if (!failed.length) return '';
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

function normAudioText(text: string | null | undefined) {
  return String(text || '')
    .toLocaleLowerCase()
    .replace(/[\W_]+/g, '');
}

function combine(results: SearchResponse[], page: number, sort: unknown): SearchResponse {
  const live = results.filter((r) => !r.is_fallback && r.items.length);
  const groups = live.length ? results.filter((r) => !r.is_fallback) : results;
  const items: MediaItem[] = [];
  const seen = new Set<string>();
  const singleIndexByKey = new Map<string, number>();
  // 交错展示各发布站的条目，同一视频或种子只留一份；同曲跨源优先保留可下载条目。
  for (let index = 0; groups.some((r) => index < r.items.length); index++) {
    for (const group of groups) {
      const item = group.items[index];
      if (!item) continue;
      const key = String(item.metadata.info_hash || item.download_payload.torrent_url || item.id);
      if (seen.has(key)) continue;
      if (item.category === 'audio' && item.subtype === 'single') {
        const titleKey = normAudioText(item.title);
        const artistKey = normAudioText(String(item.metadata.artist || item.subtitle || ''));
        if (titleKey) {
          const singleKey = `${titleKey}:${artistKey}`;
          const prevIdx = singleIndexByKey.get(singleKey);
          if (prevIdx !== undefined && items[prevIdx].provider !== item.provider) {
            if (!isDownloadableMedia(items[prevIdx]) && isDownloadableMedia(item)) {
              seen.add(key);
              items[prevIdx] = item;
            }
            continue;
          }
          singleIndexByKey.set(singleKey, items.length);
        }
      }
      seen.add(key);
      items.push(item);
    }
  }
  if (!sort || sort === '来源推荐' || sort === '相关度') {
    items.sort((a, b) => {
      const rel = Number(b.metadata.search_relevance ?? 0) - Number(a.metadata.search_relevance ?? 0);
      if (rel !== 0) return rel;
      if (a.category === 'audio' && b.category === 'audio') {
        const dlDiff = Number(isDownloadableMedia(b)) - Number(isDownloadableMedia(a));
        if (dlDiff !== 0) return dlDiff;
      }
      return 0;
    });
  }
  if (sort === '做种数优先') items.sort((a, b) => (b.seeders ?? -1) - (a.seeders ?? -1));
  if (sort === '标题升序') items.sort((a, b) => a.title.localeCompare(b.title, 'zh-CN', { numeric: true }));
  if (sort === '文件体积升序' || sort === '体积升序')
    items.sort((a, b) => (a.size_bytes ?? Infinity) - (b.size_bytes ?? Infinity));
  if (sort === '最新发布时间' || sort === '最新发布' || sort === '最新上架') {
    items.sort((a, b) => Date.parse(b.published_at || '1970-01-01') - Date.parse(a.published_at || '1970-01-01'));
  }
  return {
    items,
    total: items.length,
    page,
    is_fallback: !live.length && results.some((r) => r.is_fallback && r.items.length > 0),
    provider_status: Object.assign({}, ...results.map((r) => r.provider_status)),
  };
}

/** 单源与聚合视图共享逐页缓存，慢源在返回时补入当前查询。 */
export function useMediaSearch(
  params: Parameters<typeof api.search>[0],
  sources: string,
  options: { enabled: boolean; retryKey?: number; refreshKey?: number },
) {
  const signature = JSON.stringify(params, Object.keys(params).sort());
  const scope = viewKey(signature, sources, options.retryKey);
  const [cursor, setCursor] = useState({ scope, page: 1 });
  const page = cursor.scope === scope ? cursor.page : 1;
  useEffect(() => {
    setCursor((previous) => (previous.scope === scope ? previous : { scope, page: 1 }));
  }, [scope]);
  const setPage = (next: number) => setCursor({ scope, page: Math.max(1, next) });
  const key = viewKey('media-search', signature, page, sources);
  const load = useCallback(
    async (refresh: boolean, publish: (data: SearchResponse) => void) => {
      const params = JSON.parse(signature) as Parameters<typeof api.search>[0];
      const names = sources.split(',');
      const get = (source: string, force: boolean) =>
        api.search({ ...params, provider: source, page, refresh: force || undefined });
      if (names.length === 1) return combine([await get(names[0], refresh)], page, params.sort);
      const parts = new Map<string, SearchResponse>();
      const snapshot = () =>
        combine(
          names.flatMap((name) => (parts.has(name) ? [parts.get(name)!] : [])),
          page,
          params.sort,
        );
      await Promise.all(
        names.map(async (source) => {
          try {
            const data = await loadView(
              viewKey('media-search', signature, page, source),
              (force) => get(source, force),
              refresh,
            );
            parts.set(source, data);
          } catch (error) {
            parts.set(source, {
              items: [],
              total: 0,
              page,
              is_fallback: false,
              provider_status: {
                [source]: {
                  ok: false,
                  count: 0,
                  status: 'offline',
                  error_code: null,
                  latency_ms: null,
                  cached: false,
                  is_fallback: false,
                  cooldown_until: null,
                  message: error instanceof Error ? error.message : '来源请求失败',
                },
              },
            });
          }
          publish(snapshot());
        }),
      );
      return snapshot();
    },
    [signature, sources, page],
  );
  const query = useViewQuery(options.enabled ? key : null, load, options);
  useEffect(() => {
    if (query.data?.provider_status) useAppStore.getState().recordSources(query.data.provider_status);
  }, [query.data]);
  return { ...query, page, setPage };
}
