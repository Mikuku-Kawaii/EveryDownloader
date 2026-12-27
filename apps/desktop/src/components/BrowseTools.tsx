import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { Bookmark, Columns3, Grid2X2, Grid3X3, Layers, List, Minus, Plus, Star, Trash2, X } from 'lucide-react';
import { useAppStore, type FilterStageKey } from '@/store/useAppStore';
import { withFacets, usesAsmrIndex } from '@/store/stageFilters';
import { useExplorer, type BrowseView } from '@/store/explorer';
import { ascending, sortTitle, type OrderedResults } from '@/utils/resourceOrder';
import { applyFilters } from './FilterSummary';
import { FilterPopoverButton, changeOption } from './FilterPopover';
import { FILTER_SCHEMA } from './filterSchema';
import { Select } from './ui/Select';
import { FilterSelect, ResultToolbar, SortControl } from './ResultToolbar';

const views = [['grid', '大封面网格', Grid2X2], ['compact', '紧凑网格', Grid3X3], ['list', '详细列表', List]] as const;
export const resultColumns = [
  ['source', '来源', 94, '来源'], ['size', '体积', 76, '体积升序'], ['seeds', '做种', 60, '做种数优先'],
  ['duration', '时长', 76, '时长'], ['rating', '评分', 60, '好评率优先'], ['date', '发布', 82, '最新发布'],
] as const;

export function columnsFor(stage: FilterStageKey) {
  return resultColumns.filter(([id]) => {
    if (id === 'seeds') return stage === 'movie' || stage === 'anime';
    if (id === 'rating') return stage === 'asmr' || stage === 'movie';
    if (id === 'duration') return ['audio', 'asmr', 'podcasts'].includes(stage);
    return id !== 'size' || stage !== 'asmr';
  });
}
export function useBrowse(stage: FilterStageKey) {
  const filters = useAppStore((s) => s.stageFilters[stage]);
  const view = useExplorer((s) => s.sections[stage].view);
  const muted = useExplorer((s) => s.muted);
  const sort = 'sort' in filters ? filters.sort : '';
  const reverse = view.reversed === sort;
  return { view, compare: { filters, group: view.group, reverse, muted: stage === 'asmr' ? muted : undefined } };
}

const coverWidth = (view: BrowseView) => view.width ?? (view.layout === 'compact' ? 150 : 218);
export function gridStyle(view: BrowseView) {
  return { '--browse-width': coverWidth(view) + 'px' } as CSSProperties;
}

/** 轨道填充跟随数值，拖动和键盘调节都使用系统原生范围控件。 */
function SizeRange({ label, value, min, max, step = 1, disabled, onChange }: {
  label: string; value: number; min: number; max: number; step?: number; disabled?: boolean; onChange: (n: number) => void;
}) {
  const fill = (value - min) / (max - min) * 100;
  return <input className="size-range" type="range" min={min} max={max} step={step} value={value} disabled={disabled}
    aria-label={label} aria-valuetext={value + ' 像素'} style={{ '--range-fill': fill + '%' } as CSSProperties}
    onChange={(event) => onChange(event.currentTarget.valueAsNumber)} />;
}

export function CoverSize({ value, change }: { value: number; change: (n: number) => void }) {
  const min = 115;
  const max = 320;
  return <div className="cover-size" role="group" aria-label="调整封面大小">
    <button type="button" className="icon-btn-30" disabled={value <= min} title="缩小封面" aria-label="缩小封面"
      onClick={() => change(Math.max(min, value - 16))}><Minus /></button>
    <SizeRange label="封面大小" value={value} min={min} max={max} onChange={change} />
    <button type="button" className="icon-btn-30" disabled={value >= max} title="放大封面" aria-label="放大封面"
      onClick={() => change(Math.min(max, value + 16))}><Plus /></button>
    <span className="cover-readout" aria-hidden="true">{value} px</span>
  </div>;
}

export function chooseSort(stage: FilterStageKey, value: string) {
  const filters = useAppStore.getState().stageFilters[stage];
  const prefs = useExplorer.getState();
  const same = 'sort' in filters && filters.sort === value;
  prefs.setView(stage, { reversed: same && prefs.sections[stage].view.reversed !== value ? value : undefined });
  if (!same) applyFilters(stage, { ...filters, sort: value });
}

function Manage({ stage, display, close }: { stage: FilterStageKey; display: boolean; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const section = useExplorer((s) => s.sections[stage]);
  const { setView, update, temporary } = useExplorer();
  const [name, setName] = useState('');
  const [notice, notify] = useState('');
  const filters = useAppStore((s) => s.stageFilters[stage]);
  const { view, saved, preferred } = section;
  const duplicate = saved.some((p) => p.name === name.trim());
  useLayoutEffect(() => { ref.current?.showModal(); }, []);
  return <dialog className="ml-dialog explore-dialog" ref={ref} onClose={close} aria-label={display ? '自定义列表' : '筛选方案'}>
    <div className="ml-dialog-head"><strong>{FILTER_SCHEMA[stage].title} · {display ? '自定义列表' : '筛选方案'}</strong>
      <button className="icon-btn-30" onClick={close} aria-label="关闭"><X /></button></div>
    <div className="ml-dialog-body stack">
      {display ? <>
        <small>勾选显示字段，拖动滑块调整列宽。标题和操作始终保留。</small>
        {columnsFor(stage).map(([id, label, width]) => {
          const visible = !view.hidden?.includes(id);
          const size = view.columns?.[id] ?? width;
          return <div className="line" key={id}>
            <label className="line"><input type="checkbox" checked={visible} onChange={() =>
              setView(stage, { hidden: visible ? [...view.hidden || [], id] : view.hidden?.filter((k) => k !== id) })} />{label}</label>
            <SizeRange label={label + '列宽'} min={60} max={210} step={2} value={size} disabled={!visible}
              onChange={(value) => setView(stage, { columns: { ...view.columns, [id]: value } })} />
            <small className="numeric">{size} px</small>
          </div>;
        })}
        <button className="ml-button sm" onClick={() => setView(stage, { columns: {}, hidden: [] })}>恢复默认列</button>
      </> : <>
        <small>保存已生效的条件、排序和显示方式。星标方案将在下次启动时自动应用。</small>
        <form className="line" onSubmit={(e) => {
          e.preventDefault();
          if (!name.trim() || duplicate) return;
          update(stage, { saved: [...saved, { name: name.trim(), filters, view }] });
          setName(''); notify('方案已保存');
        }}>
          <input className="grow" placeholder="给当前筛选起个名字" aria-label="方案名称" maxLength={36} value={name}
            onChange={(e) => { setName(e.target.value); notify(''); }} />
          <button className="ml-button sm primary" disabled={!name.trim() || duplicate}>保存组合</button>
        </form>
        {duplicate && <small role="alert">该名称已存在，请换一个名称。</small>}
        {notice && <small role="status">{notice}</small>}
        {saved.map((preset) => (
          <div className="line preset-row" key={preset.name}>
            <button className="grow ellipsis" title={'应用 ' + preset.name} onClick={() => {
              applyFilters(stage, preset.filters);
              update(stage, { view: preset.view });
              close();
            }}>{preset.name}</button>
            {preferred === preset.name && <small>默认</small>}
            <button className="icon-btn-30" aria-pressed={preferred === preset.name} title="设为默认方案或取消默认"
              aria-label={'默认方案 ' + preset.name} onClick={() => update(stage, { preferred: preferred === preset.name ? undefined : preset.name })}>
              <Star fill={preferred === preset.name ? 'currentColor' : 'none'} />
            </button>
            <button className="icon-btn-30" aria-label={'删除方案 ' + preset.name} title="删除方案" onClick={() => {
              update(stage, { saved: saved.filter((p) => p !== preset), preferred: preferred === preset.name ? undefined : preferred });
              notify('已删除方案“' + preset.name + '”');
            }}><Trash2 /></button>
          </div>
        ))}
      </>}
      {temporary && <small role="alert">本机存储不可用，此次修改只在当前会话生效。</small>}
    </div>
  </dialog>;
}

export function Presets({ stage }: { stage: FilterStageKey }) {
  const [open, setOpen] = useState(false);
  const saved = useExplorer((s) => s.sections[stage].saved);
  return <>
    {!!saved.length && <Select size="sm" ariaLabel="应用筛选方案" value="" placeholder="应用方案" align="end"
      options={saved.map((p) => ({ label: p.name, value: p.name }))} onChange={(value) => {
        const selected = saved.find((p) => p.name === value);
        if (selected) {
          applyFilters(stage, selected.filters);
          useExplorer.getState().update(stage, { view: selected.view });
        }
      }} />}
    <button className="ml-button sm ghost browse-save" title="保存和管理筛选方案" aria-label="筛选方案" onClick={() => setOpen(true)}>
      <Bookmark /><span>方案</span>
    </button>
    {open && <Manage stage={stage} display={false} close={() => setOpen(false)} />}
  </>;
}

const quick: Partial<Record<FilterStageKey, string[]>> = {
  anime: ['resolution', 'subtitle', 'minSeeders'], audio: ['kind', 'audioQuality', 'genre'],
  movie: ['minSeeders'], asmr: ['duration'], podcasts: ['duration'], cloud: ['validity', 'passcode'],
};

function QuickFilters({ stage, data }: { stage: FilterStageKey; data?: OrderedResults }) {
  const values = useAppStore((s) => s.stageFilters[stage]);
  const muted = useExplorer((s) => s.muted);
  const more = (key: 'language' | 'recent' | 'codec' | 'maxSize' | 'subgroup', label: string, options: string[], suffix = '') => (
    <FilterSelect ariaLabel={label} value={String(values.facets?.[key] || '')}
      options={[{ value: '', label }, ...options.map((v) => ({ value: v, label: v + suffix }))]}
      onChange={(v) => applyFilters(stage, withFacets(values, { [key]: v,
        ...(key === 'recent' ? { since: '', until: '' } : {}), ...(key === 'maxSize' ? { minSize: '' } : {}),
      }))} />
  );
  const groups = [...new Set(data?.candidates.map((item) => item.metadata.subgroup).filter((s): s is string => !!s))];
  if (values.facets?.subgroup && !groups.includes(values.facets.subgroup)) groups.unshift(values.facets.subgroup);
  return <div className="browse-quick" role="group" aria-label="快捷筛选">
    {stage === 'asmr' && <FilterPopoverButton stage="asmr" label="作品标签" shortcut items={data?.candidates} />}
    {FILTER_SCHEMA[stage].fields.filter((field) => quick[stage]?.includes(field.key)).map((field) => (
      <FilterSelect key={field.key} ariaLabel={field.label} value={String((values as Record<string, unknown>)[field.key])}
        options={field.options.map((v) => ({ value: v, label: field.labels?.[v] || (v === '不限' ? '做种不限' : v) }))}
        onChange={(v) => applyFilters(stage, changeOption(values, field.key, v))} />
    ))}
    {stage === 'anime' && !!groups.length && more('subgroup', '全部字幕组', groups)}
    {stage === 'movie' && <>{more('codec', '全部编码', ['HEVC', 'AVC', 'AV1'])}
      {more('maxSize', '体积不限', ['1024', '4096', '10240', '20480', '51200'], ' MiB 以内')}</>}
    {stage === 'podcasts' && more('language', '全部语言', ['中文', '日语', '英语', '韩语'])}
    {['podcasts', 'asmr', 'cloud'].includes(stage) && more('recent', '全部时间', ['7', '30', '365'], ' 天内')}
    {'tags' in values && <>
      <button className="ml-button sm" aria-label="快捷筛选带字幕" aria-pressed={values.lrcOnly.startsWith('仅看')}
        onClick={() => applyFilters(stage, { ...withFacets(values, { sources: [], omitSources: [] }),
          source: values.source === 'all' ? 'all' : 'asmr_one',
          lrcOnly: values.lrcOnly.startsWith('仅看') ? '全部作品' : '仅看带 LRC / VTT 字幕' })}>带字幕</button>
      {!!muted.length && <small>已屏蔽 {muted.length} 个标签</small>}
      {usesAsmrIndex(values) && <small>仅 asmr.one</small>}
    </>}
  </div>;
}

const scrolls = new Map<string, number>();

export function BrowseTools({ stage, title, data, summary, children, scope = '' }: {
  stage: FilterStageKey; title: string; data?: OrderedResults; summary?: ReactNode; children?: ReactNode; scope?: string;
}) {
  const { view, compare: { filters } } = useBrowse(stage);
  const [open, setOpen] = useState(false);
  const set = (patch: Partial<BrowseView>) => useExplorer.getState().setView(stage, patch);
  const sort = 'sort' in filters ? filters.sort : '';
  const field = FILTER_SCHEMA[stage].fields.find((item) => item.key === 'sort');
  const asc = ascending(sort) !== (view.reversed === sort);
  const groupable = ['anime', 'movie', 'asmr', 'audio'].includes(stage);
  const pos = JSON.stringify([stage, scope, filters, data?.page, view.layout, view.group, view.reversed]);
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const body = ref.current?.closest('.workbench')?.querySelector<HTMLElement>('.work-body');
    if (!body) return;
    const old = scrolls.get(pos) || 0;
    body.scrollTop = old;
    const frame = requestAnimationFrame(() => { if (old && !body.scrollTop) body.scrollTop = old; });
    return () => {
      cancelAnimationFrame(frame);
      if (body.clientHeight) {
        scrolls.set(pos, body.scrollTop);
        if (scrolls.size > 80) scrolls.delete(scrolls.keys().next().value!);
      }
    };
  }, [pos, ref]);
  return <ResultToolbar main ref={ref}
    heading={<>
      <h2>{title}</h2>
      {data && <small className="browse-count" title={'已聚合 ' + data.fetched + ' 条去重资源，匹配 ' + data.matched + ' 条'}>
        {data.matched === data.fetched ? data.fetched + ' 条' : data.matched + ' / ' + data.fetched + ' 条'}
        {view.group && ' · ' + data.total + ' 部'}
      </small>}
      {summary && <small className="browse-count">{summary}</small>}
    </>}
    actions={<>
      {field && <SortControl ariaLabel={field.label} value={sort} asc={asc}
        onChange={(s) => chooseSort(stage, s)} onReverse={() => chooseSort(stage, sort)}
        options={field.options.map((value) => ({ value, label: sortTitle(value) }))} />}
      {groupable && <button className="icon-btn-30" title="按作品聚合版本" aria-label="按作品聚合" aria-pressed={view.group}
        onClick={() => set({ group: !view.group })}><Layers /></button>}
      <div className="browse-modes" role="group" aria-label="结果布局">
        {views.map(([value, label, Icon]) => <button key={value} className="icon-btn-30" title={label} aria-label={label}
          aria-pressed={view.layout === value} onClick={() => set({ layout: value, width: undefined })}><Icon /></button>)}
      </div>
      {view.layout !== 'list' ? <CoverSize value={coverWidth(view)} change={(width) => set({ width })} />
        : !!data && <button className="icon-btn-30" title="自定义列表" aria-label="自定义列表" onClick={() => setOpen(true)}><Columns3 /></button>}
      {open && <Manage stage={stage} display close={() => setOpen(false)} />}
    </>}
  >
    {stage !== 'wall' && <QuickFilters stage={stage} data={data} />}
    <div className="browse-presets"><Presets stage={stage} />{children}</div>
  </ResultToolbar>;
}
