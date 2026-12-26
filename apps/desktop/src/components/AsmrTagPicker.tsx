import { Check, RefreshCw, Star, Ban, Minus } from 'lucide-react';
import { useMemo, useState } from 'react';
import { api } from '@/api/client';
import { useExplorer } from '@/store/explorer';
import { toggle as toggleName } from './ExtraFilters';
import { ASMR_TAG_LIMIT, withFacets, type StageFilterValues } from '@/store/stageFilters';
import type { AsmrTag } from '@/types/api';
import { filterText } from '@/utils/filterText';
import { useViewQuery } from '@/utils/useViewQuery';

type AsmrFilters = StageFilterValues['asmr'];
const loadTags = (refresh: boolean) => api.asmrTags(refresh);

const categories: Record<string, RegExp> = {
  场景: /睡|起床|日常|旅|浴|店|教室|校园|学校|医院|办公室|约会|家|温泉|场景/,
  声音: /耳|声音|声控|语音|敲|音声|口音|朗读|对话|录音|单声|双声|音效|麦克风|拟音|音质|歌/,
  人物: /女|男|姐姐|妹妹|哥哥|老师|同学|人设|同事|前辈|后辈|声优|主人/,
  语言: /国语|中文|英语|日语|韩语|方言|中国語|日本語|英文|汉语|粤语|语言|翻译/,
  环境: /环境|雨|风声|自然|火焰|水声|海浪|森林|户外|白噪|虫鸣|雷声/,
};

/** 仅在打开标签页时请求目录，搜索和多选都在本地草稿中进行。 */
export function AsmrTagPicker({ value, change, query }: {
  value: AsmrFilters;
  change: (next: AsmrFilters) => void;
  query: string;
}) {
  const { data, loading, error, refresh } = useViewQuery('asmr-tags', loadTags, { maxAgeMs: 30 * 60_000 });
  const { stars, muted, recent, setTags } = useExplorer();
  const [mode, setMode] = useState('包含');
  const [category, setCategory] = useState('全部标签');
  const selected = value.tags;
  const blocked = value.facets?.blocked || [];
  const full = selected.length >= ASMR_TAG_LIMIT;
  const words = query.trim();
  const groups = useMemo(() => {
    const tags = (data ?? []).slice().sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, 'zh-CN'));
    if (category !== '全部标签') {
      const shelf = category === '我的收藏' ? stars : category === '最近使用' ? recent : category === '长期屏蔽' ? muted : null;
      const subset = shelf ? shelf.flatMap((name) => tags.filter((tag) => tag.name === name))
        : tags.filter((tag) => categories[category]?.test(tag.label));
      const matches = filterText(words);
      return [{ title: category, tags: subset.filter((tag) => matches(tag.name, tag.label, ...tag.aliases)) }];
    }
    if (words) {
      const matches = filterText(words);
      const results = tags.filter((tag) => matches(tag.label, tag.name, ...tag.aliases));
      return [{ title: '匹配标签', tags: results }];
    }
    const others = tags.filter((tag) => !stars.includes(tag.name));
    return [
      { title: '我的收藏', tags: tags.filter((tag) => stars.includes(tag.name)) },
      { title: '热门标签', tags: others.slice(0, 12) },
      { title: '更多标签', tags: others.slice(12).sort((a, b) => a.label.localeCompare(b.label, 'zh-CN')) },
    ];
  }, [data, words, category, stars, recent, muted]);

  function toggle(tag: AsmrTag, checked: boolean) {
    if (mode === '收藏') return setTags('stars', toggleName(stars, tag.name));
    if (mode === '屏蔽') {
      if (checked && !muted.includes(tag.name)) return;
      return setTags('muted', toggleName(muted, tag.name));
    }
    const choice = { name: tag.name, label: tag.label };
    const rest = blocked.filter((entry) => entry.name !== tag.name);
    const included = selected.filter((entry) => entry.name !== tag.name);
    if (mode === '包含' && !checked && full) return;
    const tags = mode === '包含' && !checked ? [...included, choice] : included;
    change(withFacets({ ...value, tags }, {
      blocked: mode === '排除' && rest.length === blocked.length ? [...rest, choice] : rest,
      tagMode: tags.length < 2 ? undefined : value.facets?.tagMode,
    }));
  }

  return (
    <>
      <div className="filter-special" role="group" aria-label="分级和字幕">
        {(['general', 'adult'] as const).map((age) => (
          <button type="button" key={age} className="filter-chip" aria-pressed={value.age === age}
            onClick={() => change({ ...value, age: value.age === age ? '' : age })}>
            {age === 'adult' ? 'R18' : '全年龄'}
          </button>
        ))}
        <button type="button" className="filter-chip" aria-pressed={value.lrcOnly.startsWith('仅看')}
          onClick={() => change({ ...value, lrcOnly: value.lrcOnly.startsWith('仅看') ? '全部作品' : '仅看带 LRC / VTT 字幕' })}>
          带字幕
        </button>
        <button type="button" className="filter-chip" aria-pressed={value.lrcOnly === '无字幕'}
          onClick={() => change({ ...value, lrcOnly: value.lrcOnly === '无字幕' ? '全部作品' : '无字幕' })}>无字幕</button>
        <small>{full ? '已选满 ' + ASMR_TAG_LIMIT + ' 个标签' : '不占标签名额'}</small>
      </div>
      <div className="tag-modes">
        {['包含', '排除', '收藏', '屏蔽'].map((action) => (
          <button key={action} type="button" aria-pressed={mode === action} onClick={() => setMode(action)}>{action}</button>
        ))}
        <select value={category} aria-label="标签分类" onChange={(e) => setCategory(e.target.value)}>
          {['全部标签', '我的收藏', '最近使用', '长期屏蔽', ...Object.keys(categories)].map((label) =>
            <option key={label}>{label}</option>)}
        </select>
        {selected.length > 1 && <select aria-label="标签匹配方式" value={value.facets?.tagMode || 'all'}
          onChange={(e) => change(withFacets(value, { tagMode: e.target.value === 'any' ? 'any' : undefined }))}>
          <option value="all">同时满足</option><option value="any">满足任一</option>
        </select>}
      </div>
      <div className="filter-scroll asmr-tag-groups" aria-busy={loading} key={words}>
        {(mode === '收藏' || mode === '屏蔽') && <p className="tag-mode-note">点击标签切换{mode}，立即保存到本机。{mode === '屏蔽' && '仅隐藏有对应标签的作品。'}</p>}
        {loading && !data && <p role="status">正在加载标签…</p>}
        {(error || (data && !data.length)) && (
          <div className="filter-empty" role="status">
            <span>{error ? '暂时无法获取标签，其他条件仍可使用' : '站点暂无可用标签'}</span>
            <button type="button" className="ml-button sm" onClick={refresh} disabled={loading}>
              <RefreshCw />重新加载
            </button>
          </div>
        )}
        {!!data?.length && !groups.some((group) => group.tags.length) && (
          <p className="filter-empty" role="status">没有匹配的标签，试试原名或其他译名</p>
        )}
        {groups.map((group) => group.tags.length > 0 && (
          <section className="filter-section" key={group.title} aria-label={group.title}>
            <h3 className="filter-section-label">{group.title}<span>{group.tags.length}</span></h3>
            <div className="asmr-tag-grid">
              {group.tags.map((tag) => {
                const checked = selected.some((entry) => entry.name === tag.name);
                const negative = blocked.some((entry) => entry.name === tag.name);
                const hidden = muted.includes(tag.name);
                const favorite = stars.includes(tag.name);
                const pressed = mode === '收藏' ? favorite : mode === '屏蔽' ? hidden : mode === '排除' ? negative : checked;
                return (
                  <button key={tag.name} type="button" className="asmr-tag" title={[...new Set([tag.label, tag.name, ...tag.aliases])].join(' · ')}
                    data-negative={hidden || negative} data-include={checked}
                    aria-pressed={pressed} disabled={(mode === '包含' && !checked && (full || hidden)) || (mode === '屏蔽' && checked && !hidden)}
                    onClick={() => toggle(tag, checked)}>
                    {hidden ? <Ban size={13} aria-hidden /> : negative ? <Minus size={13} aria-hidden />
                      : checked ? <Check size={13} aria-hidden /> : favorite ? <Star size={12} aria-hidden /> : null}
                    <span className="ellipsis">{tag.label}</span>
                    <span className="numeric" aria-label={tag.count + ' 部作品'}>{tag.count.toLocaleString('zh-CN')}</span>
                  </button>
                );
              })}
            </div>
          </section>
        ))}
      </div>
    </>
  );
}
