import type { StreamParseRequest } from '@/types/api';

export type FilterStageKey = keyof StageFilterValues;

export interface StageFilterValues {
  wall: { updates: string; sort: string };
  anime: { resolution: string; subtitle: string; minSeeders: string; sort: string };
  movie: { source: string; quality: string; subSource: string; subLang: string; minSeeders: string; sort: string };
  audio: { source: string; kind: string; audioQuality: string; genre: string; downloadableOnly: string; sort: string };
  asmr: { lrcOnly: string; duration: string; sort: string; treePreset: string };
  podcasts: { duration: string; sort: string };
  streaming: {
    tracks: string;
    codec: NonNullable<StreamParseRequest['prefer_codec']>;
    audio: NonNullable<StreamParseRequest['prefer_audio']>;
    proxyPolicy: NonNullable<StreamParseRequest['proxy_policy']>;
  };
  cloud: { validity: string; passcode: string; sort: string };
}

export const DEFAULT_STAGE_FILTERS: StageFilterValues = {
  wall: { updates: '全部番剧', sort: '播出顺序' },
  anime: { resolution: '全部规格', subtitle: '全部字幕', minSeeders: '不限', sort: '做种数优先' },
  movie: {
    source: 'all',
    quality: '全部画质',
    subSource: 'all',
    subLang: '简英双语优先',
    minSeeders: '不限',
    sort: '相关度',
  },
  audio: {
    source: 'all',
    kind: 'album',
    audioQuality: '全部音质',
    genre: '全部风格',
    downloadableOnly: '仅看可下载',
    sort: '来源推荐',
  },
  asmr: { lrcOnly: '全部作品', duration: '不限时长', sort: '销量 / 热度优先', treePreset: 'FLAC + LRC' },
  podcasts: { duration: '不限时长', sort: '来源推荐' },
  streaming: { tracks: '全部轨道', codec: 'hevc', audio: 'auto', proxyPolicy: 'auto' },
  cloud: { validity: '全部状态', passcode: '不限提取码', sort: '来源推荐' },
};

/** 计算某页面当前激活的非默认筛选数量 */
export function countActiveStageFilters(stage: FilterStageKey, values: StageFilterValues): number {
  const cur = values[stage] as Record<string, string>;
  const def = DEFAULT_STAGE_FILTERS[stage] as Record<string, string>;
  return Object.keys(def).filter((k) => cur[k] !== def[k]).length;
}
