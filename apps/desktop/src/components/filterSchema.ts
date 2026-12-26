import { orderOptions } from '@/utils/resourceOrder';
import type { FilterStageKey } from '@/store/stageFilters';
import { ANIME_SOURCES, ASMR_SOURCES, MOVIE_SOURCES, MUSIC_SOURCES, SEEDER_OPTIONS, SOURCE_NAMES } from '@/utils/useMediaSearch';
import { groups, sources, platformNames } from '@/utils/archiveSources';

const sourceLabels = { ...SOURCE_NAMES, all: '全部来源' };
export const PODCAST_SOURCES = ['podcasts', 'librivox'];
export const days = {
  all: '全部',
  mon: '周一',
  tue: '周二',
  wed: '周三',
  thu: '周四',
  fri: '周五',
  sat: '周六',
  sun: '周日',
  movie: '剧场版',
  ova: 'OVA',
};

export function seasonLabel(value: string) {
  return value.replace(/-Q([1-4])/, (_, n) => ' ' + '冬春夏秋'[Number(n) - 1] + '季') || '本季';
}

export interface FieldDef {
  key: string;
  label: string;
  options: string[];
  labels?: Record<string, string>;
}

export const FILTER_SCHEMA: Record<FilterStageKey, { title: string; fields: FieldDef[] }> = {
  wall: {
    title: '番剧放送墙',
    fields: [
      { key: 'day', label: '放送日', options: Object.keys(days), labels: days },
      { key: 'season', label: '季度', options: [] },
      { key: 'updates', label: '更新状态', options: ['全部番剧', '今日有更新'] },
      { key: 'sort', label: '每季排列', options: ['播出顺序', '标题升序'] },
    ],
  },
  anime: {
    title: '动画种子',
    fields: [
      { key: 'source', label: '种子来源', options: ['all', ...ANIME_SOURCES], labels: sourceLabels },
      {
        key: 'resolution',
        label: '分辨率与封装',
        options: ['全部规格', '4K', '1080P', '720P 轻量', '1080P HEVC', '4K / BDRip 无损'],
      },
      {
        key: 'subtitle',
        label: '字幕语言',
        options: ['全部字幕', '简繁双语', '仅简体中文', '繁体中文', '英文', '外挂 / 生肉 Raw'],
      },
      { key: 'minSeeders', label: '最低做种数', options: SEEDER_OPTIONS },
      { key: 'sort', label: '排序方式', options: orderOptions.anime },
    ],
  },
  movie: {
    title: '影视与字幕',
    fields: [
      {
        key: 'source',
        label: '电影来源',
        options: ['all', 'bt', 'http', ...MOVIE_SOURCES],
        labels: { ...SOURCE_NAMES, all: '全部来源', bt: '全部 BT 种子', http: '全部直链' },
      },
      {
        key: 'quality',
        label: '画质',
        options: ['全部画质', '4K', '1080P', '720P', '4K REMUX', '4K WEB-DL', '1080P BluRay', '剧集合集'],
      },
      { key: 'minSeeders', label: '最低做种数', options: SEEDER_OPTIONS },
      { key: 'sort', label: '电影排序', options: orderOptions.movie },
      {
        key: 'subSource',
        label: '优先字幕来源',
        options: ['all', 'opensubtitles_v3', 'xunlei', 'subhd', 'yifysubtitles', 'zimuku', 'opensubtitles'],
        labels: {
          ...SOURCE_NAMES,
          all: '自动匹配',
          subhd: 'SubHD',
          yifysubtitles: 'YIFY',
          zimuku: '字幕库',
          opensubtitles: 'OpenSubtitles',
        },
      },
      { key: 'subLang', label: '字幕语言偏好', options: ['简英双语优先', '仅简体中文', '繁体中文', '不限语言'] },
    ],
  },
  audio: {
    title: '音乐与专辑',
    fields: [
      {
        key: 'source',
        label: '音乐来源',
        options: ['all', ...MUSIC_SOURCES, 'slskd'],
        labels: { ...SOURCE_NAMES, all: '全部来源' },
      },
      {
        key: 'kind',
        label: '作品类型',
        options: ['album', 'single', 'ost'],
        labels: { album: '综合', single: '单曲', ost: '原声 / OST' },
      },
      { key: 'audioQuality', label: '音质规格', options: ['全部音质', 'Hi-Res 24bit', '无损 FLAC', '有损 MP3'] },
      {
        key: 'genre',
        label: '音乐风格',
        options: ['全部风格', 'ACG / 游戏 OST', '电子 / Synthwave', '独立 / 流行', '古典 / 爵士'],
      },
      {
        key: 'downloadableOnly',
        label: '下载方式',
        options: ['仅看可下载', '包含仅外链曲库'],
      },
      { key: 'sort', label: '结果排序', options: orderOptions.audio },
    ],
  },
  asmr: {
    title: 'ASMR 音声',
    fields: [
      { key: 'source', label: '音声来源', options: ['all', ...ASMR_SOURCES], labels: sourceLabels },
      { key: 'age', label: '分级', options: ['', 'general', 'adult'], labels: { '': '不限分级', general: '全年龄', adult: 'R18' } },
      { key: 'lrcOnly', label: '字幕要求', options: ['全部作品', '仅看带 LRC / VTT 字幕', '无字幕'] },
      {
        key: 'duration',
        label: '作品时长',
        options: ['不限时长', '不足 30 分钟', '30–60 分钟', '至少 1 小时'],
      },
      { key: 'sort', label: '排序方式', options: orderOptions.asmr },
      { key: 'treePreset', label: '文件树默认勾选', options: ['FLAC + LRC', 'MP3 + LRC', '全部原盘'] },
    ],
  },
  podcasts: {
    title: '播客与有声书',
    fields: [
      { key: 'source', label: '节目来源', options: ['all', ...PODCAST_SOURCES], labels: sourceLabels },
      {
        key: 'duration',
        label: '作品时长',
        options: ['不限时长', '不足 30 分钟', '30–60 分钟', '至少 1 小时'],
      },
      { key: 'sort', label: '排序方式', options: orderOptions.podcasts },
    ],
  },
  streaming: {
    title: '流媒体解析 · 轨道偏好',
    fields: [
      { key: 'tracks', label: '显示轨道', options: ['全部轨道', '仅视频', '仅音频'] },
      {
        key: 'codec',
        label: '视频编码优先',
        options: ['auto', 'hevc', 'av1', 'h264', 'vp9'],
        labels: { auto: '自动', hevc: 'HEVC (H.265)', av1: 'AV1', h264: 'AVC (H.264)', vp9: 'VP9' },
      },
      {
        key: 'audio',
        label: '音频轨道优先',
        options: ['auto', 'flac', 'opus', 'aac', 'dolby'],
        labels: { auto: '自动', flac: '无损 FLAC', opus: 'Opus', aac: 'AAC', dolby: '杜比音频' },
      },
      {
        key: 'proxyPolicy',
        label: '网络代理策略',
        options: ['auto', 'proxy', 'direct'],
        labels: { auto: '跟随全局代理', proxy: '强制代理', direct: '强制直连' },
      },
    ],
  },
  cloud: {
    title: '公开资源库',
    fields: [
      { key: 'group', label: '资源分类', options: ['', ...groups.map((g) => g.label)], labels: { '': '全部分类' } },
      { key: 'platform', label: '资源平台', options: ['all', ...sources], labels: { ...platformNames, all: '全部平台' } },
      { key: 'validity', label: '链接状态', options: ['全部状态', '已验证有效', '待验证', '已失效'] },
      { key: 'passcode', label: '提取码', options: ['不限提取码', '附提取码', '未附提取码'] },
      { key: 'sort', label: '结果排序', options: ['来源推荐', '最近更新', '标题升序', '来源'] },
    ],
  },
};
