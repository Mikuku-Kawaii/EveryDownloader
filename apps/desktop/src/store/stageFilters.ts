import type { AsmrTag, StreamParseRequest } from '@/types/api';

export type FilterStageKey = keyof StageFilterValues;
export const ASMR_TAG_LIMIT = 5;

export type TagChoice = Pick<AsmrTag, 'name' | 'label'>;
export interface Facets {
  include?: string;
  exclude?: string;
  sources?: string[];
  omitSources?: string[];
  formats?: string[];
  minSize?: string;
  maxSize?: string;
  minMinutes?: string;
  maxMinutes?: string;
  since?: string;
  until?: string;
  recent?: string;
  language?: string;
  subgroup?: string;
  codec?: string;
  minRating?: string;
  minVotes?: string;
  voices?: string[];
  circles?: string[];
  tagMode?: 'any';
  blocked?: TagChoice[];
}
export type StageFilterValues = { [K in keyof CategoryFields]: CategoryFields[K] & { facets?: Facets } };

interface CategoryFields {
  wall: { updates: string; sort: string; day: string; season: string };
  anime: { source: string; resolution: string; subtitle: string; minSeeders: string; sort: string };
  movie: { source: string; quality: string; subSource: string; subLang: string; minSeeders: string; sort: string };
  audio: { source: string; kind: string; audioQuality: string; genre: string; downloadableOnly: string; sort: string };
  asmr: {
    source: string; lrcOnly: string; duration: string; sort: string; treePreset: string;
    age: '' | 'adult' | 'general';
    tags: Pick<AsmrTag, 'name' | 'label'>[];
  };
  podcasts: { source: string; duration: string; sort: string };
  streaming: {
    tracks: string;
    codec: NonNullable<StreamParseRequest['prefer_codec']>;
    audio: NonNullable<StreamParseRequest['prefer_audio']>;
    proxyPolicy: NonNullable<StreamParseRequest['proxy_policy']>;
  };
  cloud: { group: string; platform: string; validity: string; passcode: string; sort: string };
}

export const DEFAULT_STAGE_FILTERS: StageFilterValues = {
  wall: { updates: '全部番剧', sort: '播出顺序', day: 'all', season: '' },
  anime: { source: 'all', resolution: '全部规格', subtitle: '全部字幕', minSeeders: '不限', sort: '综合推荐' },
  movie: {
    source: 'all',
    quality: '全部画质',
    subSource: 'all',
    subLang: '简英双语优先',
    minSeeders: '不限',
    sort: '综合推荐',
  },
  audio: {
    source: 'all',
    kind: 'album',
    audioQuality: '全部音质',
    genre: '全部风格',
    downloadableOnly: '仅看可下载',
    sort: '综合推荐',
  },
  asmr: {
    source: 'all', lrcOnly: '全部作品', duration: '不限时长', sort: '综合推荐', treePreset: 'FLAC + LRC',
    age: '', tags: [],
  },
  podcasts: { source: 'all', duration: '不限时长', sort: '综合推荐' },
  streaming: { tracks: '全部轨道', codec: 'hevc', audio: 'auto', proxyPolicy: 'auto' },
  cloud: { group: '', platform: 'all', validity: '全部状态', passcode: '不限提取码', sort: '来源推荐' },
};

/** 缺省字段不参与缓存键、计数和方案保存。 */
export function withFacets<T extends { facets?: Facets }>(values: T, changes: Partial<Facets>): T {
  const facets = Object.fromEntries(Object.entries({ ...values.facets, ...changes })
    .filter(([, value]) => Array.isArray(value) ? value.length : value?.trim()));
  const next = { ...values };
  if (Object.keys(facets).length) next.facets = facets;
  else delete next.facets;
  return next;
}

/** 专属条件依赖 asmr.one 的目录索引。 */
export function usesAsmrIndex(values: StageFilterValues['asmr']) {
  const { blocked, minRating, minVotes } = values.facets || {};
  return !!(values.tags.length || values.age || values.lrcOnly !== '全部作品' || blocked?.length || minRating || minVotes);
}

/** 快捷入口与弹层共用来源切换规则，避免新来源背着无法执行的条件。 */
export function selectAsmrSource(values: StageFilterValues['asmr'], source: string): StageFilterValues['asmr'] {
  const next = withFacets({ ...values, source }, { sources: [], omitSources: [] });
  if (source === 'asmr_one') return next;
  return withFacets({ ...next, tags: [], age: '', lrcOnly: '全部作品' }, {
    blocked: [], minRating: '', minVotes: '', tagMode: undefined,
  });
}

/** 计算某页面当前激活的非默认筛选数量 */
export function countActiveStageFilters(stage: FilterStageKey, values: StageFilterValues): number {
  const defaults: Record<string, unknown> = DEFAULT_STAGE_FILTERS[stage];
  const { facets, ...simple } = values[stage];
  const extra = Object.values(facets || {}).reduce<number>((n, v) => n + (Array.isArray(v) ? v.length : 1), 0);
  return Object.entries(simple).reduce((count, [key, value]) =>
    count + (Array.isArray(value) ? value.length : Number(value !== defaults[key])), extra);
}
