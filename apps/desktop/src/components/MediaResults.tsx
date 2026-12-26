import { useState } from 'react';
import { ArrowDown, ArrowUp, ChevronDown, Copy, Download } from 'lucide-react';
import type { MediaItem } from '@/types/api';
import { ASMR_TAG_LIMIT, withFacets, type TagChoice } from '@/store/stageFilters';
import { useAppStore } from '@/store/useAppStore';
import { useExplorer } from '@/store/explorer';
import { accessLabel, copyText, downloadMedia, findDownloadableAudio, isDownloadableMedia, mediaLink } from '@/utils/media';
import { ascending, itemKey, yearOf, type OrderedResults } from '@/utils/resourceOrder';
import { SOURCE_NAMES } from '@/utils/useMediaSearch';
import { chooseSort, columnsFor, gridStyle, useBrowse } from './BrowseTools';
import { applyFilters } from './FilterSummary';
import { CoverImage } from './CoverImage';
import { openContextMenu } from './ui/ContextMenu';

type ResultStage = 'anime' | 'movie' | 'audio' | 'asmr' | 'podcasts';
type Props = {
  stage: ResultStage;
  data: OrderedResults;
  selected?: string;
  onSelect?: (item: MediaItem) => void;
};

function narrow(field: 'circles' | 'voices' | 'tags', choice: TagChoice) {
  const state = useAppStore.getState();
  const values = state.stageFilters.asmr;
  if (field !== 'tags') {
    applyFilters('asmr', withFacets(values, { [field]: [choice.name] }));
    return;
  }
  if (useExplorer.getState().muted.includes(choice.name)) {
    state.showToast('该标签已屏蔽，可在作品标签里解除屏蔽', 'warn');
    return;
  }
  if (values.tags.some((tag) => tag.name === choice.name)) return;
  if (values.tags.length >= ASMR_TAG_LIMIT) {
    state.showToast('已选满 5 个标签，请先移除一个标签', 'warn');
    return;
  }
  applyFilters('asmr', withFacets({
    ...values, source: values.source === 'all' ? 'all' : 'asmr_one', tags: [...values.tags, choice],
  }, { sources: [], omitSources: [], blocked: values.facets?.blocked?.filter((t) => t.name !== choice.name) }));
}

function Credits({ item }: { item: MediaItem }) {
  const { circle, cv_list, work_tags } = item.metadata;
  const [all, expand] = useState(false);
  return <div className="resource-credits" onClick={(e) => e.stopPropagation()}>
    <div>
      {circle && <button title={'筛选社团 ' + circle} onClick={() => narrow('circles', { name: circle, label: circle })}>{circle}</button>}
      {cv_list?.map((name, i) => <button key={i} title={'筛选声优 ' + name}
        onClick={() => narrow('voices', { name, label: name })}>CV {name}</button>)}
      {!circle && !cv_list?.length && <small>{item.metadata.artist || item.subtitle}</small>}
    </div>
    {!!work_tags?.length && <div className="credit-tags">
      {work_tags.slice(0, all ? undefined : 3).map((tag) =>
        <button key={tag.name} title={'添加标签 ' + tag.label} onClick={() => narrow('tags', tag)}>{tag.label}</button>)}
      {work_tags.length > 3 && <button aria-expanded={all} onClick={() => expand(!all)}>
        {all ? '收起' : '+' + (work_tags.length - 3)}</button>}
    </div>}
  </div>;
}

function valuesFor(item: MediaItem): Record<string, string> {
  const m = item.metadata;
  return {
    source: SOURCE_NAMES[item.provider] || item.provider,
    size: item.size_text || '—',
    seeds: item.seeders == null ? '—' : '↑ ' + item.seeders,
    date: item.published_at?.slice(0, 10) || '—',
    duration: m.duration_text || '—',
    rating: m.rating || m.tmdb_rating ? '★ ' + (m.rating || m.tmdb_rating) : '—',
  };
}

function Result({ stage, selected, onSelect, item, versions, grid }: Omit<Props, 'data'> & {
  item: MediaItem; versions?: MediaItem[]; grid: boolean;
}) {
  const view = useExplorer((s) => s.sections[stage].view);
  const [expanded, setExpanded] = useState(false);
  const video = stage === 'movie' || stage === 'anime';
  const m = item.metadata;
  const fields = valuesFor(item);
  const label = accessLabel(item);
  const link = mediaLink(item);
  const external = !video && !isDownloadableMedia(item);
  const primary = () => external && stage === 'audio' ? findDownloadableAudio(item) : downloadMedia(item);
  const choose = () => onSelect?.(item);
  const copy = () => void copyText(link);
  const copyLabel = link.startsWith('magnet:') ? '复制磁链' : '复制链接';
  const open = !!versions && expanded;
  const formats = [...new Set([...item.quality_tags, ...m.formats || []])].filter(Boolean);
  const caption = <div className="result-caption">
    <strong title={item.title} className="clamp">{item.title}</strong>
    {stage === 'asmr' ? <Credits item={item} /> :
      <small className="ellipsis">{[m.subgroup || m.artist || item.subtitle, ...formats.slice(0, 4)].filter(Boolean).join(' · ')}</small>}
    {stage === 'asmr' && <small className="result-spec">
      {[...formats.filter((v) => v !== 'LRC'), m.has_lrc && '含字幕',
        m.sales != null && '销量 ' + m.sales.toLocaleString('zh-CN'), m.rating_count != null && m.rating_count + ' 人评价']
        .filter(Boolean).join(' · ')}
    </small>}
    {stage === 'movie' && (m.rating || yearOf(item)) && <small>{[yearOf(item), m.rating && fields.rating].filter(Boolean).join(' · ')}</small>}
    {grid && <small>{[fields.source, item.size_text, stage === 'asmr' && m.rating && fields.rating,
      item.seeders != null && fields.seeds, item.published_at?.slice(0, 10)].filter(Boolean).join(' · ')}</small>}
    {versions && <button className="version-trigger" aria-expanded={expanded}
      onClick={(e) => { e.stopPropagation(); setExpanded(!expanded); }}>
      <ChevronDown size={13} />{versions.length} 个版本 · {new Set(versions.map((v) => v.provider)).size} 个来源
    </button>}
  </div>;
  return <>
    <article role={grid ? undefined : 'row'} tabIndex={0}
      className={grid ? 'ed-card media-tile result-tile' : 'result-row'}
      data-picked={selected === itemKey(item) || (stage === 'asmr' && selected && selected === m.rj_code)}
      data-interactive={!!onSelect} onClick={choose} onKeyDown={(e) => {
        if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
          e.preventDefault();
          if (onSelect) choose();
          else e.currentTarget.querySelector('button')?.focus();
        }
      }}
      onContextMenu={(e) => openContextMenu(e, [
        ...(onSelect ? [{ label: '查看详情', onClick: choose }] : []),
        ...(external && stage === 'audio' ? [{ label: '搜可下载源', onClick: primary }] : []),
        { label: video || label === '可直下' ? '下载' : label, onClick: () => downloadMedia(item) },
        { label: copyLabel, disabled: !link, onClick: copy },
        { label: '复制标题', onClick: () => void copyText(item.title) },
      ])}>
      <div className="result-summary" role={grid ? undefined : 'cell'}>
        <div className={grid ? 'tile-art' : 'row-cover'}>
          <CoverImage src={item.cover_url} alt={item.title} kind={video ? stage : stage === 'asmr' ? 'asmr' : 'audio'} withScrim={false} />
          {grid && <span className="overlay-label">{m.rj_code || fields.source}</span>}
          {grid && m.duration_text && <span className="overlay-label bottom numeric">{m.duration_text}</span>}
        </div>
        {caption}
      </div>
      {!grid && columnsFor(stage).filter(([id]) => !view.hidden?.includes(id)).map(([id]) =>
        <span key={id} role="cell" className={'result-field ellipsis ' + id} title={fields[id]}>{fields[id]}</span>)}
      <div className="actions" role={grid ? undefined : 'cell'} onClick={(e) => e.stopPropagation()}>
        {!video && external && <small>仅外链</small>}
        {video ? <>
          <button className="icon-btn-30" aria-label="下载" title={stage === 'movie' ? '仅下载正片' : '下载'} onClick={primary}><Download /></button>
          <button className="icon-btn-30" aria-label={copyLabel} title={copyLabel} disabled={!link} onClick={copy}><Copy /></button>
        </> : <button className="ml-button sm" onClick={primary}>
          {external && stage === 'audio' ? '搜可下载源' : label}
        </button>}
      </div>
    </article>
    {open && <div className="version-list" role={grid ? undefined : 'rowgroup'}>
      {versions.slice(grid ? 0 : 1).map((v) => <Result key={itemKey(v)} stage={stage} item={v} selected={selected} onSelect={onSelect} grid={false} />)}
    </div>}
  </>;
}

/** 网格、表格和展开的版本行均保留实际来源、下载参数及详情入口。 */
export function MediaResults(props: Props) {
  const { stage, data } = props;
  const { view, compare: { filters, reverse } } = useBrowse(stage);
  const sort = 'sort' in filters ? filters.sort : '';
  const grid = view.layout !== 'list';
  const columns = columnsFor(stage).filter(([id]) => !view.hidden?.includes(id));
  const size = (key: string, width: number) => Number(view.columns?.[key]) || width;
  const tracks = columns.map(([id, , width]) => size(id, width) + 'px');
  const actions = stage === 'movie' || stage === 'anime' ? 72 : 116;
  const style = { ...gridStyle(view), '--result-cols': ['minmax(180px, 1fr)', ...tracks, actions + 'px'].join(' '),
    '--row-min': 220 + actions + columns.reduce((a, [id, , w]) => a + size(id, w) + 10, 0) + 'px' };
  return <div role={grid ? undefined : 'table'} aria-label="资源结果" style={style}
    className={grid ? 'browse-grid audio-grid layout-' + view.layout : 'ed-card result-table'}>
    {!grid && <div role="row" className="result-row result-labels">
      {([['title', '作品与版本', 0, '标题升序'], ...columns] as const).map(([id, label, , key]) => {
        const field = stage === 'anime' && id === 'size' ? '文件体积升序'
          : stage === 'movie' && id === 'rating' ? '评分'
          : id !== 'date' ? key : stage === 'anime' ? '最新发布时间' : ['asmr', 'podcasts'].includes(stage) ? '最新上架' : '最新发布';
        const asc = ascending(field) !== reverse;
        return <button key={id} role="columnheader" aria-sort={sort !== field ? 'none' : asc ? 'ascending' : 'descending'}
          onClick={() => chooseSort(stage, field)}>{label}{sort === field && (asc ? <ArrowUp /> : <ArrowDown />)}</button>;
      })}
      <span role="columnheader">操作</span>
    </div>}
    {data.items.map((item) => <Result key={itemKey(item)} stage={stage} selected={props.selected} onSelect={props.onSelect}
      item={item} versions={data.versions.get(itemKey(item))} grid={grid} />)}
  </div>;
}
