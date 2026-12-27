import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { Check, Pin, PinOff, RotateCcw, Search, SlidersHorizontal, X } from 'lucide-react';
import { countActiveStageFilters, DEFAULT_STAGE_FILTERS, useAppStore, type FilterStageKey } from '@/store/useAppStore';
import { ASMR_TAG_LIMIT, selectAsmrSource, usesAsmrIndex, withFacets } from '@/store/stageFilters';
import { filterText } from '@/utils/filterText';
import type { MediaItem } from '@/types/api';
import { ExtraFilters, rangeError } from './ExtraFilters';
import { AsmrTagPicker } from './AsmrTagPicker';
import { activeFilters, applyFilters, FilterChips, type FilterValues } from './FilterSummary';
import { FILTER_SCHEMA, seasonLabel } from './filterSchema';

interface FilterPopoverButtonProps {
  stage: FilterStageKey;
  label?: string;
  seasons?: string[];
  items?: MediaItem[];
  shortcut?: boolean;
}

/** 只让来源支持的条件一起生效，切换同类选项时保留其余草稿。 */
export function changeOption(draft: FilterValues, key: string, option: string): FilterValues {
  if ('tags' in draft && key === 'source') return selectAsmrSource(draft, option);
  if (key === 'source') return withFacets({ ...draft, [key]: option }, { sources: [], omitSources: [] });
  if (key === 'duration') return withFacets({ ...draft, [key]: option }, { minMinutes: '', maxMinutes: '' });
  if (['resolution', 'quality', 'audioQuality'].includes(key)) return withFacets({ ...draft, [key]: option }, { formats: [] });
  if ('platform' in draft) {
    if (key === 'platform') return { ...draft, group: '', platform: option };
    if (key === 'group') return { ...draft, platform: 'all', group: option };
  }
  return { ...draft, [key]: option };
}

function FilterPanel({ stage, seasons, items = [], trigger, id, close }: FilterPopoverButtonProps & {
  trigger: RefObject<HTMLButtonElement | null>;
  id: string;
  close: (restoreFocus: boolean) => void;
}) {
  const committed = useAppStore((s) => s.stageFilters[stage]);
  const [draft, setDraft] = useState<FilterValues>(committed);
  const [tab, setTab] = useState(stage === 'asmr' ? '作品标签' : '来源与排序');
  const showTags = tab === '作品标签';
  const advanced = tab === '更多条件';
  const [pinned, pin] = useState(false);
  const [wide, setWide] = useState(window.innerWidth >= 1280);
  const dock = pinned && wide ? trigger.current?.closest('.workbench') : null;
  const error = rangeError(draft.facets, stage);
  useEffect(() => {
    const resize = () => setWide(window.innerWidth >= 1280);
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, []);
  useEffect(() => { setDraft(committed); }, [committed]);
  function update(next: FilterValues) {
    if ('tags' in next && usesAsmrIndex(next)) {
      setDraft(withFacets({ ...next, source: next.source === 'all' ? 'all' : 'asmr_one' }, { sources: [], omitSources: [] }));
    } else setDraft(next);
  }
  const [query, setQuery] = useState('');
  const panel = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const schema = FILTER_SCHEMA[stage];
  const entries = activeFilters(stage, draft, update);
  const asmr = 'tags' in draft ? draft : null;
  const indexed = asmr && usesAsmrIndex(asmr);
  const search = query.trim();
  const matches = filterText(search);
  const fields = schema.fields.flatMap((field) => {
    if (stage === 'asmr' && ['age', 'lrcOnly'].includes(field.key)) return [];
    const season = field.key === 'season';
    const options = season ? (seasons?.length ? ['', ...seasons] : []) : field.options;
    const label = (option: string) => season ? seasonLabel(option) : field.labels?.[option] ?? option;
    const shown = options.filter((option) => matches(field.label, label(option), option));
    return shown.length ? [{ ...field, shown, display: label }] : [];
  });

  useLayoutEffect(() => {
    if (dock) return;
    const pop = panel.current!;
    const button = trigger.current!;
    pop.showPopover?.();
    const place = () => {
      const r = button.getBoundingClientRect();
      const below = window.innerHeight - r.bottom - 20;
      const above = r.top - 20;
      const up = below < 320 && above > below;
      const centered = Math.max(above, below) < 320;
      const left = Math.max(12, Math.min(r.right - pop.offsetWidth, window.innerWidth - pop.offsetWidth - 12));
      pop.style.left = left + 'px';
      pop.style.maxHeight = Math.min(640, centered ? window.innerHeight - 24 : up ? above : below) + 'px';
      pop.style.top = centered ? '12px' : up ? 'auto' : r.bottom + 8 + 'px';
      pop.style.bottom = up && !centered ? window.innerHeight - r.top + 8 + 'px' : 'auto';
    };
    place();
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
      pop.hidePopover?.();
    };
  }, [trigger, dock]);

  useLayoutEffect(() => { input.current?.focus({ preventScroll: true }); }, [tab, dock]);
  useLayoutEffect(() => {
    // 删除已聚焦的条件后，将键盘焦点留在面板中。
    if (document.activeElement === document.body) input.current?.focus({ preventScroll: true });
  }, [draft]);

  useEffect(() => {
    function outside(event: Event) {
      if (dock) return;
      if (event.target instanceof Node && !panel.current?.contains(event.target) && !trigger.current?.contains(event.target)) close(false);
    }
    // 浏览器可能在控件被移除或禁用时把焦点交给页面，此时仍应能取消草稿。
    function cancel(event: KeyboardEvent) {
      if (dock && !panel.current?.contains(event.target as Node)) return;
      if (event.key !== 'Escape' || event.isComposing || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      close(true);
    }
    document.addEventListener('keydown', cancel, true);
    document.addEventListener('pointerdown', outside);
    document.addEventListener('focusin', outside);
    return () => {
      document.removeEventListener('keydown', cancel, true);
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('focusin', outside);
    };
  }, [trigger, close, dock]);

  function apply() {
    if (error) return;
    applyFilters(stage, draft);
    if (!dock) close(true);
  }

  return createPortal(
    <div ref={panel} id={id} role="dialog" aria-label={schema.title + '筛选'} popover={dock ? undefined : 'manual'}
      className={'dropdown-popover' + (dock ? ' browse-dock' : '')} data-open="" onKeyDown={(event) => {
        event.stopPropagation();
        if (event.nativeEvent.isComposing) return;
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
          event.preventDefault();
          apply();
        } else if (event.target === input.current && event.key === 'ArrowDown') {
          event.preventDefault();
          panel.current?.querySelector<HTMLButtonElement>('.filter-scroll button:enabled')?.focus();
        }
      }}>
      <header className="filter-popover-head">
        <SlidersHorizontal size={16} aria-hidden />
        <strong>{schema.title}</strong>
        {showTags && asmr
          ? <small className="numeric" role="status">已选 {asmr.tags.length} / {ASMR_TAG_LIMIT}</small>
          : <small role="status">{entries.length ? '已选 ' + entries.length + ' 项' : '筛选与排序'}</small>}
        {wide && stage !== 'streaming' && <button className="icon-btn-30" type="button"
          onClick={() => pin(!pinned)} title={dock ? '取消固定' : '固定到侧边'} aria-label={dock ? '取消固定' : '固定到侧边'}>
          {dock ? <PinOff /> : <Pin />}</button>}
        <button className="icon-btn-30" type="button" onClick={() => close(true)} aria-label="关闭筛选"><X /></button>
      </header>
      {stage !== 'wall' && stage !== 'streaming' && (
        <div role="group" aria-label="筛选类别" className="filter-switch">
          {[...(asmr ? ['作品标签'] : []), '来源与排序', '更多条件'].map((label) => (
            <button key={label} type="button" data-tab={label} aria-pressed={tab === label}
              onClick={() => { setTab(label); setQuery(''); }}>{label}</button>
          ))}
        </div>
      )}
      <div className="filter-find">
        <Search size={15} aria-hidden />
        <input ref={input} type="search" aria-label={showTags ? '搜索标签' : '搜索筛选条件'}
          placeholder={showTags ? '搜索标签、原名或译名' : '搜索筛选条件'} value={query}
          onChange={(event) => setQuery(event.currentTarget.value)} />
      </div>
      <FilterChips entries={entries} draft />
      {showTags && asmr ? (
        <AsmrTagPicker value={asmr} query={query} change={update} />
      ) : advanced ? (
        <div className="filter-scroll filter-fields" key="extra">
          <ExtraFilters stage={stage} draft={draft} query={query} change={update} items={items} />
        </div>
      ) : (
        <div className="filter-scroll filter-fields" key={search}>
          {fields.map((field) => {
            const current = (draft as Record<string, unknown>)[field.key];
            const subset = draft.facets?.sources || draft.facets?.omitSources;
            const selected = field.key !== 'source' ? current : indexed ? 'asmr_one' : subset ? null : current;
            return (
              <fieldset key={field.key} className="filter-section">
                <legend className="filter-section-label">{field.label}</legend>
                <div className="filter-chip-grid">
                  {field.shown.map((option) => (
                    <button key={option} type="button" className="filter-chip" aria-pressed={selected === option}
                      onClick={() => update(changeOption(draft, field.key, option))}>
                      {selected === option && <Check size={13} aria-hidden />}
                      {field.display(option)}
                    </button>
                  ))}
                </div>
              </fieldset>
            );
          })}
          {!fields.length && <p className="filter-empty" role="status">没有匹配的条件，请换个关键词</p>}
        </div>
      )}
      {asmr && (
        <small className="filter-hint">{showTags
          ? (draft.facets?.tagMode === 'any' ? '匹配任一标签。' : '同时匹配所选标签。') + '数量为 asmr.one 全站作品数。'
          : '选择其他来源会清除 asmr.one 专属条件。'}
          {indexed && ' 当前仅检索 asmr.one。'}
        </small>
      )}
      {error && <small role="alert" className="filter-range-error">{error}</small>}
      <footer className="filter-popover-foot">
        <button type="button" className="ml-button sm ghost" disabled={!entries.length}
          onClick={() => {
            input.current?.focus({ preventScroll: true });
            setDraft(DEFAULT_STAGE_FILTERS[stage]);
            setQuery('');
          }}>
          <RotateCcw />清空选择
        </button>
        <button type="button" className="ml-button sm primary" onClick={apply} disabled={!!error}
          title="应用筛选 (Ctrl+Enter)" aria-keyshortcuts="Control+Enter">应用筛选</button>
      </footer>
    </div>,
    dock || document.body,
  );
}

/** 弹层和独立筛选对话框使用同一个触发器及条件计数。 */
export function FilterTrigger({ trigger, count, label = '筛选', open, id, shortcut, onClick }: {
  trigger?: RefObject<HTMLButtonElement | null>;
  count: number;
  label?: string;
  open: boolean;
  id?: string;
  shortcut?: boolean;
  onClick: () => void;
}) {
  const showCount = !shortcut && count > 0;
  return (
    <button ref={trigger} type="button"
      className={'ml-button sm ' + (shortcut ? 'quick-trigger' : 'filter-trigger') + (showCount ? ' has-filter' : '')}
      aria-label={showCount ? label + '，已应用 ' + count + ' 项' : label}
      aria-expanded={open} aria-controls={open ? id : undefined} aria-haspopup="dialog" onClick={onClick}>
      {!shortcut && <SlidersHorizontal />}<span>{label}</span>
      {showCount && <span className="filter-count">{count}</span>}
    </button>
  );
}

/** 打开时创建草稿，点按外部或按 Escape 均不提交。 */
export function FilterPopoverButton({ stage, label = '筛选', seasons, items, shortcut }: FilterPopoverButtonProps) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const count = useAppStore((s) => countActiveStageFilters(stage, s.stageFilters));
  const activeStage = useAppStore((s) => s.activeStage);
  useEffect(() => { setOpen(false); }, [stage, activeStage]);
  function close(restoreFocus: boolean) {
    setOpen(false);
    if (restoreFocus) trigger.current?.focus({ preventScroll: true });
  }

  return (
    <>
      <FilterTrigger trigger={trigger} count={count} label={label} open={open} id={id} shortcut={shortcut}
        onClick={() => {
          const existing = trigger.current?.closest('.workbench')?.querySelector('.browse-dock');
          if (existing && !open) {
            existing.querySelector<HTMLButtonElement>(shortcut ? '[data-tab="作品标签"]' : '[data-tab="来源与排序"]')?.click();
            existing.querySelector<HTMLInputElement>('input[type="search"]')?.focus();
          } else setOpen(!open);
        }} />
      {open && <FilterPanel key={stage} id={id} stage={stage} trigger={trigger} close={close} seasons={seasons} items={items} />}
    </>
  );
}
