import { RotateCcw, X } from 'lucide-react';
import { DEFAULT_STAGE_FILTERS, useAppStore, type FilterStageKey, type StageFilterValues } from '@/store/useAppStore';
import { FILTER_SCHEMA, seasonLabel } from './filterSchema';
import { withFacets, type Facets } from '@/store/stageFilters';
import { useExplorer } from '@/store/explorer';
import { platformNames } from '@/utils/archiveSources';
import { SOURCE_NAMES } from '@/utils/useMediaSearch';
import { sortTitle } from '@/utils/resourceOrder';

export const facetLabels: Record<keyof Facets, string> = {
  include: '包含', exclude: '排除词', sources: '来源', omitSources: '排除来源', formats: '规格',
  minSize: '最小体积', maxSize: '最大体积', minMinutes: '最短时长', maxMinutes: '最长时长',
  since: '开始日期', until: '结束日期', recent: '发布时间', language: '语言', subgroup: '字幕组',
  codec: '编码', minRating: '最低评分', minVotes: '最少评价', voices: '声优', circles: '社团',
  blocked: '排除标签', tagMode: '匹配方式',
};

export interface ActiveFilter {
  key: string;
  label: string;
  value: string;
  remove: () => void;
}

/** 当前条件和草稿共用同一份可移除摘要，不影响顶栏关键词。 */
export function FilterChips({ entries, reset, draft = false, feedback }: {
  entries: ActiveFilter[];
  reset?: () => void;
  draft?: boolean;
  feedback?: string;
}) {
  if (!entries.length) return null;
  return (
    <div className={'filter-summary' + (draft ? ' is-draft' : '')} role="group" aria-label={draft ? '已选条件' : '生效筛选条件'}>
      <div className="filter-chip-list">
        {feedback && <small role="status">{feedback}</small>}
        {entries.map(({ key, label, value, remove }) => (
          <button key={key} type="button" className="filter-remove" data-negative={label.startsWith('排除')} onClick={remove}
            title={label + ' · ' + value} aria-label={(draft ? '取消选择' : '移除') + label + ' ' + value}>
            <span className="filter-prefix">{label}</span>
            <span className="ellipsis">{value}</span>
            <X size={12} aria-hidden />
          </button>
        ))}
      </div>
      {reset && (
        <button className="ml-button sm ghost" type="button" onClick={reset}>
          <RotateCcw aria-hidden />重置筛选
        </button>
      )}
    </div>
  );
}

/** 列表内的即时筛选只清除过滤条件，保留跨筛选勾选的文件和分集。 */
export function ListFilters({ fields, matched, hiddenSelected = 0 }: {
  fields: [label: string, value: string, remove: () => void][];
  matched: number;
  hiddenSelected?: number;
}) {
  const entries = fields.filter(([, value]) => value.trim()).map(([label, value, remove]) => ({
    key: label, label, value: value.trim(), remove,
  }));
  const feedback = '匹配 ' + matched + ' 项' + (hiddenSelected ? '，另有 ' + hiddenSelected + ' 项已选但未显示' : '');
  return <FilterChips entries={entries} feedback={feedback}
    reset={entries.length > 1 ? () => entries.forEach(({ remove }) => remove()) : undefined} />;
}

export type FilterValues = StageFilterValues[FilterStageKey];

export function activeFilters(stage: FilterStageKey, current: FilterValues, change: (next: FilterValues) => void) {
  const entries: ActiveFilter[] = [];
  const defaults = DEFAULT_STAGE_FILTERS[stage] as Record<string, unknown>;
  for (const field of FILTER_SCHEMA[stage].fields) {
    const value = (current as Record<string, unknown>)[field.key];
    if (typeof value !== 'string' || value === defaults[field.key]) continue;
    entries.push({
      key: field.key, label: field.label,
      value: field.key === 'season' ? seasonLabel(value) : field.key === 'sort' ? sortTitle(value) : field.labels?.[value] ?? value,
      remove: () => change({ ...current, [field.key]: defaults[field.key] }),
    });
  }
  if ('tags' in current) {
    for (const tag of current.tags) {
      entries.push({
        key: 'tag-' + tag.name, label: '标签', value: tag.label,
        remove: () => {
          const tags = current.tags.filter((t) => t.name !== tag.name);
          change(tags.length > 1 ? { ...current, tags } : withFacets({ ...current, tags }, { tagMode: undefined }));
        },
      });
    }
  }
  for (const field of Object.keys(current.facets || {}) as (keyof Facets)[]) {
    const raw = current.facets?.[field];
    if (!raw) continue;
    const items = Array.isArray(raw) ? raw : [raw];
    items.forEach((item, i) => {
      let value = typeof item === 'string' ? item : item.label;
      if (field === 'tagMode') value = '满足任一';
      if (field === 'sources' || field === 'omitSources') value = SOURCE_NAMES[value] ?? platformNames[value] ?? value;
      if (field.endsWith('Minutes')) value += ' 分钟';
      if (field.endsWith('Size')) value += ' MiB';
      if (field === 'recent') value = '近 ' + value + ' 天';
      entries.push({ key: field + i, label: facetLabels[field], value,
        remove: () => change(withFacets(current, { [field]: Array.isArray(raw) ? items.filter((v) => v !== item) : undefined })) });
    });
  }
  return entries;
}

/** 在快捷筛选、弹层和结果摘要之间同步提交，切走来源时清除单部作品定位。 */
export function applyFilters(stage: FilterStageKey, values: FilterValues) {
  const state = useAppStore.getState();
  const current = state.stageFilters[stage];
  if ('sort' in current && 'sort' in values && (current.sort !== values.sort || values === DEFAULT_STAGE_FILTERS[stage])) {
    if (useExplorer.getState().sections[stage].view.reversed) useExplorer.getState().setView(stage, { reversed: undefined });
  }
  if (stage === 'asmr' && 'tags' in values && values.tags.length) {
    const prefs = useExplorer.getState();
    prefs.setTags('recent', [...values.tags.map((t) => t.name), ...prefs.recent]);
  }
  if (stage === 'asmr' && 'tags' in values && values.source !== 'japanese_asmr'
      && /^https:\/\/japaneseasmr\.com\/\d+\/$/.test(state.stageSubmittedQueries.asmr)) {
    state.submitStageSearch('asmr', '');
  }
  state.setStageFilter(stage, values);
}

export function FilterSummary({ stage }: { stage: FilterStageKey }) {
  const values = useAppStore((s) => s.stageFilters[stage]);
  const entries = activeFilters(stage, values, (next) => applyFilters(stage, next));
  return <FilterChips entries={entries} reset={() => applyFilters(stage, DEFAULT_STAGE_FILTERS[stage])} />;
}
