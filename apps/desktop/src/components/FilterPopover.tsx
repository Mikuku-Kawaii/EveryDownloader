import { useEffect, useId, useRef, useState } from 'react';
import { SlidersHorizontal } from 'lucide-react';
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
}

const FILTER_SCHEMA: Record<FilterStageKey, { title: string; fields: FieldDef[] }> = {
  anime: {
    title: '动画 · 筛选条件',
    fields: [
      { key: 'resolution', label: '分辨率与封装', options: ['全部规格', '1080P HEVC-10bit', '4K / BDRip 无损', '720P 轻量'] },
      { key: 'subtitle', label: '字幕语言', options: ['全部字幕', '简繁双语内封', '仅简体中文', '外挂 / 生肉 Raw'] },
      { key: 'sort', label: '排序方式', options: ['做种数优先', '最新发布时间', '文件体积升序'] },
    ],
  },
  movie: {
    title: '电影与字幕 · 筛选条件',
    fields: [
      { key: 'quality', label: '发行画质', options: ['全部画质', '2160p UHD REMUX / DV', '2160p WEB-DL', '1080p BluRay x265'] },
      { key: 'subLang', label: '字幕匹配语言', options: ['简英双语优先', '仅简体中文', '繁英双语', '不限语言'] },
      { key: 'minSeeders', label: '最低做种数', options: ['不限', '≥ 50 做种', '≥ 200 高速做种'] },
    ],
  },
  audio: {
    title: '专辑 / 音频 · 筛选条件',
    fields: [
      { key: 'audioQuality', label: '音质规格', options: ['全部音质', 'Hi-Res FLAC 24bit', '无损 FLAC 16bit / WAV', 'MP3 320kbps'] },
      { key: 'genre', label: '音乐类别', options: ['全部类别', '二次元 / ACG / 游戏 OST', '欧美 / 流行 / 电子', '古典 / 爵士'] },
      { key: 'extra', label: '附属内容', options: ['不限', '仅看含扫图 Booklet / CUE', '仅看 MusicBrainz 已匹配'] },
    ],
  },
  asmr: {
    title: 'ASMR 音声 · 筛选条件',
    fields: [
      { key: 'lrcOnly', label: '字幕要求', options: ['全部作品', '仅看带 LRC / VTT 字幕'] },
      { key: 'treePreset', label: '默认文件树过滤', options: ['仅 FLAC + LRC（跳过 WAV）', '轻量 MP3 + LRC', '保留全部原盘文件'] },
      { key: 'sort', label: '排序方式', options: ['销量 / 热度优先', '最新上架', '好评率优先'] },
    ],
  },
  streaming: {
    title: '流媒体解析 · 轨道筛选',
    fields: [
      { key: 'codec', label: '视频编码优先', options: ['HEVC (H.265) 优先', 'AV1 优先', 'AVC (H.264) 强兼容'] },
      { key: 'audio', label: '音频轨道优先', options: ['杜比全景声 / Hi-Res 优先', '无损 FLAC / 最高 Opus', '标准 AAC'] },
      { key: 'proxyPolicy', label: '下载代理策略', options: ['按站点规则自动分流', '强制走本地代理', '强制直连'] },
    ],
  },
};

interface FilterPopoverButtonProps {
  stage: FilterStageKey;
  label?: string;
}

/**
 * 原生 Popover API 专属筛选按钮与弹层
 * 遵守 modern-web-guidance `viewport-aware-dropdowns` 规范：
 * - 不误用 role="menu" / aria-haspopup
 * - 支持 CSS Anchor Positioning 的浏览器采用原生 `position-area` + `position-try-fallbacks`
 * - 不支持时使用轻量 boundingClientRect 兜底定位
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

  const [draft, setDraft] = useState<Record<string, string>>(currentValues);
  const [supportsAnchor, setSupportsAnchor] = useState(false);

  useEffect(() => {
    setDraft(currentValues);
  }, [currentValues]);

  useEffect(() => {
    setSupportsAnchor(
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
    const width = Math.min(310, window.innerWidth - 24);
    pop.style.position = 'fixed';
    pop.style.margin = '0';
    pop.style.top = `${Math.round(r.bottom + 6)}px`;
    pop.style.left = `${Math.max(12, Math.min(r.right - width, window.innerWidth - width - 12))}px`;
  };

  const handleToggle = () => {
    const pop = popRef.current as (HTMLDivElement & { showPopover?: () => void; hidePopover?: () => void; togglePopover?: () => void }) | null;
    if (!pop) return;
    setDraft(currentValues);
    positionFallback();
    if (typeof pop.togglePopover === 'function') {
      pop.togglePopover();
    }
  };

  const handleApply = () => {
    setStageFilter(stage, draft as StageFilterValues[typeof stage]);
    const pop = popRef.current as (HTMLDivElement & { hidePopover?: () => void }) | null;
    pop?.hidePopover?.();
    const count = countActiveStageFilters(stage, { ...stageFilters, [stage]: draft });
    showToast(count > 0 ? `已应用 ${count} 项筛选条件` : '已恢复默认筛选');
  };

  const handleReset = () => {
    resetStageFilter(stage);
    const pop = popRef.current as (HTMLDivElement & { hidePopover?: () => void }) | null;
    pop?.hidePopover?.();
    showToast('已重置为默认筛选');
  };

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        className={`ml-button sm ${activeCount > 0 ? 'has-filter' : ''}`}
        {...(supportsAnchor ? ({ popoverTarget: popoverId } as Record<string, unknown>) : {})}
        onClick={supportsAnchor ? () => setDraft(currentValues) : handleToggle}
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
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <strong style={{ fontSize: 13 }}>{schema.title}</strong>
          <button type="button" className="ml-button sm ghost" onClick={handleReset}>
            重置
          </button>
        </div>

        <div style={{ display: 'grid', gap: 10 }}>
          {schema.fields.map((field) => (
            <label key={field.key} className="ml-field">
              <span>{field.label}</span>
              <select
                value={draft[field.key] ?? field.options[0]}
                onChange={(e) => setDraft((prev) => ({ ...prev, [field.key]: e.target.value }))}
              >
                {field.options.map((opt) => (
                  <option key={opt} value={opt}>
                    {opt}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
          <button
            type="button"
            className="ml-button sm"
            onClick={() => {
              const pop = popRef.current as (HTMLDivElement & { hidePopover?: () => void }) | null;
              pop?.hidePopover?.();
            }}
          >
            关闭
          </button>
          <button type="button" className="ml-button primary sm" onClick={handleApply}>
            应用筛选
          </button>
        </div>
      </div>
    </>
  );
}
