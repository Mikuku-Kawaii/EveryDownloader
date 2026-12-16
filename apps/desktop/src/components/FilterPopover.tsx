import { useEffect, useId, useRef, useState } from 'react';
import { RotateCcw, SlidersHorizontal } from 'lucide-react';
import { MOVIE_SOURCES, MUSIC_SOURCES, SEEDER_OPTIONS, SOURCE_NAMES } from '@/utils/useMediaSearch';
import {
  countActiveStageFilters,
  type FilterStageKey,
  type StageFilterValues,
  useAppStore,
} from '@/store/useAppStore';

interface FieldDef {
  key: string;
  label: string;
  options: string[];
  labels?: Record<string, string>;
}

/**
 * 所有筛选字段均与后端真实查询/过滤参数 1:1 映射，不保留任何无效占位选项
 */
const FILTER_SCHEMA: Record<FilterStageKey, { title: string; fields: FieldDef[] }> = {
  wall: {
    title: '番剧封面墙 · 筛选与排序',
    fields: [
      { key: 'updates', label: '更新状态', options: ['全部番剧', '今日有更新'] },
      { key: 'sort', label: '每季排列', options: ['播出顺序', '标题升序', '标题降序'] },
    ],
  },
  anime: {
    title: '动画种子 · 筛选与排序',
    fields: [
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
      { key: 'sort', label: '排序方式', options: ['做种数优先', '最新发布时间', '文件体积升序', '标题升序'] },
    ],
  },
  movie: {
    title: '电影与字幕 · 筛选与排序',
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
      { key: 'sort', label: '电影排序', options: ['相关度', '做种数优先', '最新发布', '体积升序', '标题升序'] },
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
    title: '专辑 / OST · 筛选',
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
      { key: 'sort', label: '结果排序', options: ['来源推荐', '最新发布', '体积升序', '标题升序'] },
    ],
  },
  asmr: {
    title: 'ASMR 音声 · 筛选与排序',
    fields: [
      { key: 'lrcOnly', label: '字幕要求', options: ['全部作品', '仅看带 LRC / VTT 字幕'] },
      {
        key: 'duration',
        label: '本页作品时长',
        options: ['不限时长', '不足 30 分钟', '30–60 分钟', '至少 1 小时'],
      },
      { key: 'sort', label: '排序方式', options: ['销量 / 热度优先', '最新上架', '好评率优先', '标题升序'] },
      { key: 'treePreset', label: '文件树默认勾选', options: ['FLAC + LRC', 'MP3 + LRC', '全部原盘'] },
    ],
  },
  podcasts: {
    title: '播客与有声书 · 筛选与排序',
    fields: [
      {
        key: 'duration',
        label: '本页作品时长',
        options: ['不限时长', '不足 30 分钟', '30–60 分钟', '至少 1 小时'],
      },
      { key: 'sort', label: '排序方式', options: ['来源推荐', '最新上架', '标题升序', '体积升序'] },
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
    title: '网盘资源 · 筛选与排序',
    fields: [
      { key: 'validity', label: '链接状态', options: ['全部状态', '已验证有效', '待验证', '已失效'] },
      { key: 'passcode', label: '提取码', options: ['不限提取码', '附提取码', '未附提取码'] },
      { key: 'sort', label: '结果排序', options: ['来源推荐', '最近更新', '标题升序'] },
    ],
  },
};

interface FilterPopoverButtonProps {
  stage: FilterStageKey;
  label?: string;
}

/**
 * 原生 Popover API 专属筛选按钮与可视化芯片组弹层
 * - 点选任意芯片即刻生效，免去原生 select 二次下拉与手动点确认的繁琐步骤
 * - 支持 CSS Anchor Positioning（原生 position-area），并在不支持时使用轻量兜底定位
 */
export function FilterPopoverButton({ stage, label = '筛选' }: FilterPopoverButtonProps) {
  const popoverId = `ed-filter-${stage}-${useId().replace(/:/g, '')}`;
  const btnRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);

  const stageFilters = useAppStore((s) => s.stageFilters);
  const setStageFilter = useAppStore((s) => s.setStageFilter);
  const resetStageFilter = useAppStore((s) => s.resetStageFilter);
  const showToast = useAppStore((s) => s.showToast);

  const schema = FILTER_SCHEMA[stage];
  const currentValues = stageFilters[stage] as Record<string, string>;
  const activeCount = countActiveStageFilters(stage, stageFilters);

  const [supportsAnchor, setSupportsAnchor] = useState(false);

  useEffect(() => {
    setSupportsAnchor(
      typeof HTMLElement.prototype.showPopover === 'function' &&
        typeof CSS !== 'undefined' &&
        typeof CSS.supports === 'function' &&
        CSS.supports('position-area: block-end'),
    );
  }, []);

  const positionFallback = () => {
    const btn = btnRef.current;
    const pop = popRef.current;
    if (!btn || !pop || supportsAnchor) return;
    const r = btn.getBoundingClientRect();
    const width = Math.min(368, window.innerWidth - 24);
    pop.style.position = 'fixed';
    pop.style.margin = '0';
    pop.style.top = `${Math.round(r.bottom + 6)}px`;
    pop.style.left = `${Math.max(12, Math.min(r.right - width, window.innerWidth - width - 12))}px`;
  };

  const handleToggle = () => {
    const pop = popRef.current as (HTMLDivElement & { togglePopover?: () => void }) | null;
    if (!pop) return;
    positionFallback();
    if (typeof pop.togglePopover === 'function') pop.togglePopover();
    else pop.toggleAttribute('data-open');
  };

  const handleSelectOption = (key: string, value: string) => {
    const next = { ...currentValues, [key]: value };
    setStageFilter(stage, next as StageFilterValues[typeof stage]);
  };

  const handleReset = () => {
    resetStageFilter(stage);
    showToast('已恢复默认筛选');
  };

  const handleClose = () => {
    const pop = popRef.current as (HTMLDivElement & { hidePopover?: () => void }) | null;
    pop?.removeAttribute('data-open');
    pop?.hidePopover?.();
  };

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        className={`ml-button sm ${activeCount > 0 ? 'has-filter' : ''}`}
        {...(supportsAnchor ? ({ popoverTarget: popoverId } as Record<string, unknown>) : {})}
        onClick={supportsAnchor ? undefined : handleToggle}
      >
        <SlidersHorizontal />
        <span>{label}</span>
        {activeCount > 0 && <span className="filter-count">{activeCount}</span>}
      </button>

      <div
        ref={popRef}
        id={popoverId}
        {...({ popover: 'auto' } as Record<string, unknown>)}
        data-anchored={supportsAnchor ? 'css' : 'js'}
        className="dropdown-popover"
      >
        <div className="filter-popover-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
            <strong style={{ fontSize: 13 }}>{schema.title}</strong>
            {activeCount > 0 && <span className="badge info">{activeCount} 项已选</span>}
          </div>
          <button type="button" className="ml-button sm ghost" disabled={activeCount === 0} onClick={handleReset}>
            <RotateCcw style={{ width: 12, height: 12 }} />
            <span>重置</span>
          </button>
        </div>

        <div style={{ display: 'grid', gap: 12 }}>
          {schema.fields.map((field) => {
            const selected = currentValues[field.key] ?? field.options[0];
            return (
              <fieldset key={field.key} className="filter-section">
                <legend className="filter-section-label">{field.label}</legend>
                <div className="filter-chip-grid">
                  {field.options.map((opt) => (
                    <button
                      key={opt}
                      type="button"
                      className="filter-chip"
                      aria-pressed={selected === opt}
                      onClick={() => handleSelectOption(field.key, opt)}
                    >
                      {field.labels?.[opt] ?? opt}
                    </button>
                  ))}
                </div>
              </fieldset>
            );
          })}
        </div>

        <div className="filter-popover-foot">
          <span style={{ fontSize: 11.5, color: 'var(--ed-text-muted)' }}>点选条件即刻生效</span>
          <button type="button" className="ml-button sm" onClick={handleClose}>
            完成
          </button>
        </div>
      </div>
    </>
  );
}
