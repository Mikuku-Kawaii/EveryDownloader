import { useState, type ReactNode } from 'react';
import { Plus, X } from 'lucide-react';
import { usesAsmrIndex, withFacets, type Facets, type FilterStageKey } from '@/store/stageFilters';
import type { MediaItem } from '@/types/api';
import { facetLabels, type FilterValues } from './FilterSummary';
import { FILTER_SCHEMA } from './filterSchema';
import { filterText } from '@/utils/filterText';

export function rangeError(f: Facets = {}, stage: FilterStageKey) {
  const sources = FILTER_SCHEMA[stage].fields.find((field) => field.key === 'source')?.options
    .filter((id) => !['bt', 'http', 'all'].includes(id));
  if (sources?.length && sources.every((id) => f.omitSources?.includes(id))) return '请至少保留一个来源';
  if (f.minVotes && !Number.isInteger(Number(f.minVotes))) return '评价人数必须为整数';
  if (f.minMinutes && f.maxMinutes && Number(f.minMinutes) > Number(f.maxMinutes)) return '最短时长不能超过最长时长';
  if (f.minSize && f.maxSize && Number(f.minSize) > Number(f.maxSize)) return '最小体积不能超过最大体积';
  if (f.since && f.until && f.since > f.until) return '开始日期不能晚于结束日期';
  if (Number(f.minRating) > (stage === 'asmr' ? 5 : 10)) return '最低评分超出站点满分';
  if ([f.minMinutes, f.maxMinutes, f.minSize, f.maxSize, f.minRating, f.minVotes].some((v) => v && (!Number.isFinite(Number(v)) || Number(v) < 0))) return '筛选数值不能小于零';
  return '';
}

function People({ title, values, choices, change }: {
  title: string; values: string[]; choices: string[]; change: (v: string[]) => void;
}) {
  const [query, setQuery] = useState('');
  function add() {
    if (query.trim()) change([...new Set([...values, query.trim()])]);
    setQuery('');
  }
  return (
    <fieldset className="filter-section">
      <legend className="filter-section-label">{title}<span>匹配任一</span></legend>
      <div className="line person-input">
        <input className="grow" value={query} aria-label={'搜索' + title} placeholder={'输入' + title + '后按回车添加'}
          onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing && !e.ctrlKey) { e.preventDefault(); add(); }
          }} />
        <button type="button" className="ml-button sm" disabled={!query.trim()} onClick={add}><Plus />添加</button>
      </div>
      <div className="filter-chip-grid">
        {[...new Set([...values, ...choices.filter((v) => filterText(query)(v)).slice(0, 10)])].map((name) => (
          <button key={name} type="button" className="filter-chip" aria-pressed={values.includes(name)}
            onClick={() => change(toggle(values, name))}>{name}{values.includes(name) && <X size={12} />}</button>
        ))}
      </div>
    </fieldset>
  );
}

export const toggle = (list: string[] = [], value: string) =>
  list.includes(value) ? list.filter((entry) => entry !== value) : [...list, value];

export function ExtraFilters({ stage, draft, change, query, items }: {
  stage: FilterStageKey; draft: FilterValues; change: (next: FilterValues) => void; query: string; items: MediaItem[];
}) {
  const f = draft.facets || {};
  const [omit, setOmit] = useState(false);
  if (stage === 'wall' || stage === 'streaming') return null;
  const source = FILTER_SCHEMA[stage].fields.find((field) => field.key === 'source');
  const set = (changes: Partial<Facets>) => change(withFacets(draft, changes));
  const matches = filterText(query);
  const spoken = 'duration' in draft;
  const indexed = 'tags' in draft && usesAsmrIndex(draft);
  const film = stage === 'anime' || stage === 'movie';
  function field(key: keyof Facets, type: 'date' | 'number' | 'text', placeholder = '') {
    return <label className="extra-input">
      <small>{facetLabels[key]}</small>
      <input aria-label={facetLabels[key]} type={type} value={String(f[key] || '')} placeholder={placeholder}
        min={type === 'number' ? 0 : undefined} step={type === 'number' ? 'any' : undefined}
        onChange={(e) => {
          const next = withFacets(draft, { [key]: e.target.value, ...((key === 'since' || key === 'until') && { recent: '' }) });
          change(key.endsWith('Minutes') && spoken ? { ...next, duration: '不限时长' } : next);
        }} />
    </label>;
  }
  function section(title: string, content: ReactNode, terms = '') {
    if (!matches(title, terms)) return null;
    return <fieldset className="filter-section">
      <legend className="filter-section-label">{title}</legend>
      <div className="filter-chip-grid">{content}</div>
    </fieldset>;
  }
  function picks(key: 'recent' | 'codec' | 'language', options: string[]) {
    return options.map((value) => <button className="filter-chip" type="button" key={value}
      aria-pressed={f[key] === value}
      onClick={() => set({ [key]: f[key] === value ? '' : value, ...(key === 'recent' && { since: '', until: '' }) })}>
      {key === 'recent' ? '近 ' + value + ' 天' : value}
    </button>);
  }
  const names = source?.options.filter((id) => !['bt', 'http', 'all'].includes(id)) || [];
  const formats = film ? ['4K', '1080P', '720P', 'REMUX', 'BLURAY'] : ['FLAC', 'WAV', 'MP3', 'AAC', 'M4A', 'OPUS'];
  return <>
    {section('标题与作品信息', <>{field('include', 'text', '空格分隔，全部包含')}{field('exclude', 'text', '排除任一关键词')}</>, '包含 排除 关键词')}
    {indexed && matches('多选来源') && <p className="tag-mode-note">当前条件需要 asmr.one 的作品信息。清除专属条件后可多选来源。</p>}
    {source && !indexed && section('多选来源', <>
      <div className="extra-line">
        <button type="button" className="filter-chip" aria-pressed={!omit} onClick={() => setOmit(false)}>只看所选</button>
        <button type="button" className="filter-chip" aria-pressed={omit} onClick={() => setOmit(true)}>排除所选</button>
        <small>数量为已获取条目</small>
      </div>
      {names.map((id) => {
        const included = f.sources?.includes(id);
        const excluded = f.omitSources?.includes(id);
        const count = items.filter((item) => item.provider === id).length;
        return <button key={id} className="filter-chip" type="button" aria-pressed={!!(included || excluded)}
          data-negative={!!excluded} aria-label={(omit ? '排除来源 ' : '包含来源 ') + source.labels?.[id]}
          onClick={() => change(withFacets({ ...draft, source: 'all' } as FilterValues, {
            sources: omit ? f.sources?.filter((name) => name !== id) : toggle(f.sources, id),
            omitSources: omit ? toggle(f.omitSources, id) : f.omitSources?.filter((name) => name !== id),
          }))}>
          {excluded ? '− ' : included ? '✓ ' : ''}{source.labels?.[id] || id}{count > 0 && <small>{count}</small>}
        </button>;
      })}
    </>, '包含 排除')}
    {spoken && section('自定义时长 · 分钟', <>{field('minMinutes', 'number', '不限')}{field('maxMinutes', 'number', '不限')}</>)}
    {stage !== 'asmr' && stage !== 'cloud' && section('文件体积 · MiB', <>{field('minSize', 'number', '不限')}{field('maxSize', 'number', '不限')}</>)}
    {section('发布时间', <><div className="extra-line">{picks('recent', ['7', '30', '365'])}</div>{field('since', 'date')}{field('until', 'date')}</>, '日期 最近')}
    {stage === 'anime' && section('字幕组', field('subgroup', 'text', '名称或发布标题'))}
    {film && section('视频编码', picks('codec', ['HEVC', 'AVC', 'AV1']), 'HEVC AVC AV1')}
    {stage === 'podcasts' && section('节目语言', picks('language', ['中文', '英语', '日语', '韩语']), '中文 英语 日语 韩语')}
    {(film || stage === 'audio') && section('规格多选 · 匹配任一', formats.map((fmt) =>
      <button type="button" key={fmt} className="filter-chip" aria-pressed={!!f.formats?.includes(fmt)}
        onClick={() => {
          const next = withFacets(draft, { formats: toggle(f.formats, fmt) });
          if ('quality' in next) next.quality = '全部画质';
          if ('resolution' in next) next.resolution = '全部规格';
          if ('audioQuality' in next) next.audioQuality = '全部音质';
          change(next);
        }}>{fmt}</button>), formats.join(' '))}
    {(stage === 'asmr' || stage === 'movie') && section(stage === 'asmr' ? '作品评分 · 5 分制' : '作品评分 · 10 分制',
      <>{field('minRating', 'number', '不限')}{field('minVotes', 'number', '不限')}</>, '最低评分 评价人数')}
    {stage === 'asmr' && matches('声优 CV') && <People title="声优" values={f.voices || []}
      choices={items.flatMap((i) => i.metadata.cv_list || [])} change={(voices) => set({ voices })} />}
    {stage === 'asmr' && matches('社团') && <People title="社团" values={f.circles || []}
      choices={items.flatMap((i) => i.metadata.circle ? [i.metadata.circle] : [])} change={(circles) => set({ circles })} />}
  </>;
}
