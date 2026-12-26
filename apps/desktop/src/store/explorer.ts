import { create } from 'zustand';
import { DEFAULT_STAGE_FILTERS, type FilterStageKey, type StageFilterValues } from './stageFilters';

export type Layout = 'grid' | 'compact' | 'list';
export type BrowseView = {
  layout: Layout;
  width?: number;
  group: boolean;
  reversed?: string;
  hidden?: string[];
  columns?: Record<string, number>;
};
type Preset = { name: string; filters: StageFilterValues[FilterStageKey]; view: BrowseView };
type Section = { saved: Preset[]; preferred?: string; view: BrowseView };
type TagShelf = 'stars' | 'recent' | 'muted';
type Library = { sections: Record<FilterStageKey, Section>; stars: string[]; recent: string[]; muted: string[] };
const key = 'everydownloader.explorer.v1';

export function defaultView(stage: FilterStageKey): BrowseView {
  return { layout: ['audio', 'asmr', 'podcasts', 'wall'].includes(stage) ? 'grid' : 'list', group: false };
}

function strings(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === 'string');
}

function validView(value: BrowseView) {
  return value && ['grid', 'compact', 'list'].includes(value.layout) &&
    (!value.hidden || strings(value.hidden)) && (!value.width || Number.isFinite(value.width));
}

/** 本地只保留用户明确保存的条件与显示设置，排除查询词、账号和下载链接。 */
function loadLibrary(): Library {
  let data: Partial<Library> = {};
  try { data = JSON.parse(localStorage.getItem(key) || '{}') || {}; } catch { /* 隐私模式使用会话默认值。 */ }
  const sections = {} as Library['sections'];
  for (const stage of Object.keys(DEFAULT_STAGE_FILTERS) as FilterStageKey[]) {
    const row = data.sections?.[stage];
    const saved = Array.isArray(row?.saved) ? row.saved.filter((preset) => {
      if (!preset?.name || !validView(preset.view) || !preset.filters) return false;
      const values = preset.filters as Record<string, unknown>;
      const tags = (v: unknown) => Array.isArray(v) && v.every((t) => typeof t?.name === 'string' && typeof t?.label === 'string');
      return Object.keys(DEFAULT_STAGE_FILTERS[stage]).every((k) => k === 'tags' ? tags(values[k]) : typeof values[k] === 'string')
        && Object.entries(preset.filters.facets || {}).every(([k, v]) =>
          k === 'blocked' ? tags(v) : ['voices', 'circles', 'sources', 'omitSources', 'formats'].includes(k) ? strings(v) : typeof v === 'string');
    }) : [];
    const preferred = saved.find((item) => item.name === row?.preferred);
    sections[stage] = { saved, preferred: preferred?.name,
      view: preferred?.view ?? (row && validView(row.view) ? row.view : defaultView(stage)) };
  }
  return { sections, stars: strings(data.stars) ? data.stars : [], recent: strings(data.recent) ? data.recent : [],
    muted: strings(data.muted) ? data.muted : [] };
}

const library = loadLibrary();

export function initialStageFilters() {
  const { sections } = loadLibrary();
  const filters = structuredClone(DEFAULT_STAGE_FILTERS);
  for (const stage of Object.keys(filters) as FilterStageKey[]) {
    const section = sections[stage];
    const preferred = section.saved.find((p) => p.name === section.preferred);
    if (preferred) Object.assign(filters[stage], structuredClone(preferred.filters));
  }
  return filters;
}

interface Preferences extends Library {
  temporary: boolean;
  update: (stage: FilterStageKey, changes: Partial<Section>) => void;
  setView: (stage: FilterStageKey, changes: Partial<BrowseView>) => void;
  setTags: (shelf: TagShelf, names: string[]) => void;
}

export const useExplorer = create<Preferences>((set, get) => {
  function save(changes: Partial<Library>) {
    const { sections, stars, recent, muted } = { ...get(), ...changes };
    let temporary = false;
    try { localStorage.setItem(key, JSON.stringify({ sections, stars, recent, muted })); }
    catch { temporary = true; }
    set({ ...changes, temporary });
  }
  return {
    ...library, temporary: false,
    update: (stage, changes) => {
      const sections = get().sections;
      save({ sections: { ...sections, [stage]: { ...sections[stage], ...changes } } });
    },
    setView: (stage, changes) => get().update(stage, { view: { ...get().sections[stage].view, ...changes } }),
    setTags: (shelf, names) => save({ [shelf]: [...new Set(names)].slice(0, shelf === 'recent' ? 16 : undefined) }),
  };
});
