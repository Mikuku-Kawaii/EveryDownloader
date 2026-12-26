import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { BrowseTools, Presets } from '@/components/BrowseTools';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { EpisodeResults, MediaResults } from '@/components/MediaResults';
import { initialStageFilters, useExplorer } from '@/store/explorer';
import { DEFAULT_STAGE_FILTERS, withFacets } from '@/store/stageFilters';
import { useAppStore } from '@/store/useAppStore';
import type { MediaItem, SearchResponse } from '@/types/api';
import { matchesMedia, orderResults, workKey } from '@/utils/resourceOrder';
import { useMediaSearch } from '@/utils/useMediaSearch';
import { clearAllViewCache, invalidateMusicSource } from '@/utils/viewCache';

const defaults = DEFAULT_STAGE_FILTERS;
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const tags = ['雨声', '白噪音', '朗读'].map((name, i) => ({ name, label: name, id: String(i), count: 20 - i, aliases: [] }));

function item(id: string, fields: Partial<MediaItem> = {}): MediaItem {
  return {
    id, title: id, category: 'audio', subtype: 'asmr', provider: 'asmr_one', metadata: {},
    download_payload: {}, subtitle: null, cover_url: null, cover_theme: 'plum', cover_word: null,
    size_bytes: null, size_text: '', seeders: null, quality_tags: [], day_of_week: null,
    published_at: null, preferred_engine: 'http_tree', ...fields,
  };
}

function response(...items: MediaItem[]): SearchResponse {
  return { items, total: items.length, page: 1, is_fallback: false, provider_status: {} };
}

beforeEach(() => {
  clearAllViewCache();
  vi.restoreAllMocks();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('未模拟的请求')));
  localStorage.removeItem('everydownloader.explorer.v1');
  useAppStore.setState(useAppStore.getInitialState(), true);
  useExplorer.setState(useExplorer.getInitialState(), true);
});

it('多批次按真实数值和时间比较，反向时未知值仍排在最后', () => {
  const older = item('短', { published_at: '2024-01-01', metadata: { duration_text: '59:15', rating_count: 9 } });
  const newer = item('长', { published_at: '2025-01-01', metadata: { duration_text: '1:03:00', rating_count: 100 } });
  const missing = item('未知');
  const batches = [[response(missing, older)], [response(newer, older)]];
  for (const sort of ['时长', '评价人数', '最新上架']) {
    expect(orderResults(batches, { sort }).items).toEqual([newer, older, missing]);
    expect(orderResults(batches, { sort, reverse: true }).items).toEqual([older, newer, missing]);
  }
  expect(orderResults(batches, { sort: '来源推荐', reverse: true }).items).toEqual([newer, older, missing]);
  expect(orderResults(batches, { query: '短' }).items[0]).toEqual(older);
});

it('同一下载实体只保留一次，RJ、剧集、同名电影和同专辑曲目按作品分组', () => {
  const a = item('雨', { metadata: { rj_code: 'RJ001234' } });
  const b = item('风', { provider: 'japanese_asmr', metadata: { rj_code: 'RJ1234' } });
  const grouped = orderResults([[response(a), response(b, b)]], { group: true });
  expect(grouped).toMatchObject({ fetched: 2, matched: 2, total: 1 });
  expect(grouped.versions.get('asmr_one:雨')).toEqual([a, b]);
  const film = (title: string) => item(title, { category: 'movie', subtype: null });
  expect(workKey(film('山海 (2021) 4K'))).toEqual(workKey(film('山海 2021 1080p')));
  expect(workKey(film('山海 (2021)'))).not.toEqual(workKey(film('风雪 (2021)')));
  expect(workKey(film('山海 (2021)'))).not.toEqual(workKey(film('山海 (2022)')));
  const first = { ...film('山海 2021 4K'), metadata: { imdb_id: 'tt1234' } };
  const second = { ...film('山海 2021 720p'), metadata: { imdb_id: 'tt2000' } };
  const third = film('山海 (2021) 1080p');
  expect(orderResults([[response(first, third)]], { group: true }).total).toBe(1);
  expect(orderResults([[response(first, second, third)]], { group: true }).total).toBe(3);
  const ep = (title: string) => item(title, { category: 'anime', subtype: null });
  expect(workKey(ep('[甲] 夏日 - 03 [1080p]'))).toEqual(workKey(ep('[乙] 夏日 - 03 [720p]')));
  expect(workKey(ep('夏日 S01E04'))).not.toEqual(workKey(ep('夏日 S02E04')));
  const track = (album: string, title: string) => item(title, { subtype: 'single', metadata: { artist: '合唱团', album } });
  expect(workKey(track('一', '小河 (FLAC)'))).toEqual(workKey(track('一', '小河')));
  expect(workKey(track('二', '小河'))).not.toEqual(workKey(track('一', '小河')));
  const same = ['x', 'y'].map((id) => item(id, { download_payload: { magnet: 'magnet:?xt=urn:btih:' + 'a'.repeat(40) } }));
  expect(orderResults([[response(...same)]], {}).fetched).toBe(1);
});

it('组合标签支持交集、并集、排除、长期屏蔽、字幕和演职人员', () => {
  const work = item('海边', { metadata: {
    work_tags: [tags[0]], circle: '月色', cv_list: ['小溪'], subtitle_known: true, has_lrc: false,
    duration_text: '01:10:00', rating: 4.8, rating_count: 100,
  } });
  const all = { ...defaults.asmr, tags: tags.slice(0, 2), lrcOnly: '无字幕' };
  const any = withFacets(all, { tagMode: 'any', voices: ['小溪'], circles: ['月色'], minMinutes: '60', minVotes: '50', minRating: '4.7' });
  expect(matchesMedia(work, all)).toBe(false);
  expect(matchesMedia(work, any)).toBe(true);
  expect(matchesMedia(work, any, ['雨声'])).toBe(false);
  expect(matchesMedia(work, withFacets(any, { blocked: [tags[0]] }))).toBe(false);
  expect(matchesMedia(work, withFacets(any, { exclude: '月色 森林' }))).toBe(false);
  expect(matchesMedia(work, withFacets(any, { minRating: '4.9' }))).toBe(false);
  expect(matchesMedia(item('无字段'), any)).toBe(false);
});

it('任一标签拆分为独立检索，某个标签失败时仍保留其他结果', async () => {
  const search = vi.spyOn(api, 'search').mockImplementation(async ({ asmr_tag }) => {
    if (Array.isArray(asmr_tag) && asmr_tag[0] === tags[0].name) throw Error('此标签请求失败');
    return {
      ...response(item('白噪音', { metadata: { work_tags: [tags[1]] } })),
      provider_status: { asmr_one: { ok: true, count: 1, status: 'healthy', error_code: null, message: null,
        latency_ms: 15, cached: false, is_fallback: false, cooldown_until: null } },
    };
  });
  const filters = withFacets({ ...defaults.asmr, tags: tags.slice(0, 2) }, { tagMode: 'any' });
  const { result } = renderHook(() => useMediaSearch({
    category: 'audio', subtype: 'asmr', asmr_tag: filters.tags.map((v) => v.name),
  }, 'asmr_one', { enabled: true, pageSize: 1, browse: { filters } }));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data?.items.map((v) => v.title)).toEqual(['白噪音']);
  expect(result.current.data?.provider_status.asmr_one).toMatchObject({ ok: true, status: 'degraded', count: 1 });
  expect(search.mock.calls.map(([v]) => v.asmr_tag)).toEqual([['雨声'], ['白噪音']]);
});

it('时长筛选在分页前执行，一轮最多补三批，继续查找复用旧页', async () => {
  const search = vi.spyOn(api, 'search').mockImplementation(async ({ page }) =>
    response(item(String(page), { metadata: { duration_text: Number(page) <= 3 ? '15:00' : '80:00' } })));
  const filters = withFacets(defaults.asmr, { minMinutes: '60' });
  const { result } = renderHook(() => useMediaSearch({ category: 'audio', subtype: 'asmr' }, 'asmr_one',
    { enabled: true, pageSize: 2, browse: { filters } }));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data).toMatchObject({ partial: true, items: [], matched: 0, fetched: 3 });
  act(() => result.current.more());
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data?.items.map((v) => v.id)).toEqual(['4', '5']);
  expect(search.mock.calls.map(([v]) => v.page)).toEqual([1, 2, 3, 4, 5]);
});

it('后续批次的高分作品不挤走已读页，切换本地排序复用全部批次，重新进入恢复页码', async () => {
  const search = vi.spyOn(api, 'search').mockImplementation(async ({ page }) =>
    response(...(page === 1 ? [2, 1] : page === 2 ? [10, 3] : []).map((n) =>
      item(String(n), { metadata: { rating_count: n } }))));
  const hook = (reverse: boolean) => useMediaSearch({ category: 'audio', subtype: 'asmr', sort: '评价人数' },
    'asmr_one', { enabled: true, pageSize: 2, browse: { filters: defaults.asmr, reverse } });
  const first = renderHook(hook, { initialProps: false });
  await waitFor(() => expect(first.result.current.loading).toBe(false));
  expect(first.result.current.data?.items.map((v) => v.id)).toEqual(['2', '1']);
  act(() => first.result.current.setPage(2));
  await waitFor(() => expect(first.result.current.loading).toBe(false));
  expect(first.result.current.data?.items.map((v) => v.id)).toEqual(['10', '3']);
  first.unmount();
  const { result, rerender } = renderHook(hook, { initialProps: false });
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.page).toBe(2);
  act(() => result.current.setPage(1));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data?.items.map((v) => v.id)).toEqual(['2', '1']);
  rerender(true);
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data?.items.map((v) => v.id)).toEqual(['1', '2']);
  rerender(false);
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data?.items.map((v) => v.id)).toEqual(['10', '3']);
  expect(search).toHaveBeenCalledTimes(2);
  act(() => invalidateMusicSource('asmr_one'));
  await waitFor(() => expect(search).toHaveBeenCalledTimes(3));
});

it('高级筛选阻止错误时长，收藏与屏蔽单独保存，默认方案可恢复有效条件', async () => {
  vi.spyOn(api, 'asmrTags').mockResolvedValue(tags);
  render(<><FilterPopoverButton stage="asmr" /><Presets stage="asmr" /></>);
  click('筛选');
  await screen.findByText('雨声');
  click('收藏');
  fireEvent.click(screen.getByText('白噪音'));
  expect(screen.getAllByText('白噪音')).toHaveLength(1);
  click('屏蔽');
  fireEvent.click(screen.getByText('朗读'));
  click('包含');
  fireEvent.click(screen.getByText('雨声'));
  click('更多条件');
  const number = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });
  number('最短时长', '60');
  number('最长时长', '10');
  expect(screen.getByRole('button', { name: '应用筛选' })).toBeDisabled();
  number('最长时长', '120');
  click('应用筛选');
  expect(useExplorer.getState()).toMatchObject({ stars: ['白噪音'], muted: ['朗读'], recent: ['雨声'] });
  click('筛选方案');
  number('方案名称', '睡前');
  click('保存组合');
  click('默认方案 睡前');
  expect(initialStageFilters().asmr).toMatchObject({ tags: [{ name: '雨声' }], facets: { minMinutes: '60', maxMinutes: '120' } });
  click('删除方案 睡前');
  expect(initialStageFilters().asmr).toEqual(defaults.asmr);
});

it('封面滑条、加减按钮和视图切换同步，尺寸受限且不修改检索条件', () => {
  const filters = useAppStore.getState().stageFilters.wall;
  render(<BrowseTools stage="wall" title="番剧放送" />);
  const size = screen.getByRole('slider', { name: '封面大小' });
  expect(size).toHaveAttribute('aria-valuetext', '218 像素');
  click('放大封面');
  expect(size).toHaveValue('234');
  fireEvent.change(size, { target: { value: '124' } });
  click('缩小封面');
  expect(screen.getByRole('button', { name: '缩小封面' })).toBeDisabled();
  expect(useExplorer.getState().sections.wall.view.width).toBe(115);
  fireEvent.change(size, { target: { value: '319' } });
  click('放大封面');
  expect(screen.getByRole('button', { name: '放大封面' })).toBeDisabled();
  expect(size).toHaveAttribute('aria-valuetext', '320 像素');
  click('紧凑网格');
  expect(size).toHaveValue('150');
  click('详细列表');
  expect(screen.queryByRole('slider')).toBeNull();
  expect(useAppStore.getState().stageFilters.wall).toEqual(filters);
});

it('展开影视版本后准确选择对应来源，点击表头再次点击切换方向', () => {
  const rows = ['yts', 'tpb'].map((provider) => item('同一编号', {
    provider, category: 'movie', subtype: null, metadata: { imdb_id: 'tt1111' }, title: '山海 ' + provider,
  }));
  const data = orderResults([[response(...rows)]], { group: true });
  const onSelect = vi.fn();
  render(<MediaResults stage="movie" data={data} onSelect={onSelect} />);
  click('2 个版本 · 2 个来源');
  fireEvent.click(within(screen.getByRole('rowgroup')).getByText('山海 tpb'));
  expect(onSelect).toHaveBeenCalledWith(rows[1]);
  const size = screen.getByRole('columnheader', { name: '体积' });
  fireEvent.click(size);
  expect(size).toHaveAttribute('aria-sort', 'ascending');
  fireEvent.click(size);
  expect(size).toHaveAttribute('aria-sort', 'descending');
});

it('影视长标题单行省略，主行与展开版本共用可见列，下载保留完整标题', () => {
  const title = '山海.2026.2160p.IMAX.WEB-DL.DDP5.1.HEVC.简日双语字幕.超长发行版';
  const rows = ['yts', 'tpb'].map((provider, i) => item(provider, {
    provider, category: 'movie', subtype: null, title: i ? '山海' : title, quality_tags: ['4K', 'HEVC'],
    size_text: '3.49 GiB', published_at: '2026-12-26', seeders: 4391,
    metadata: { imdb_id: 'tt1234', release_year: 2026, rating: 8.799 },
    download_payload: { magnet: 'magnet:?xt=urn:btih:' + String(i).repeat(40) },
  }));
  const enqueueTask = vi.fn();
  const onSelect = vi.fn();
  useAppStore.setState({ enqueueTask });
  useExplorer.getState().setView('movie', { columns: { size: 112 }, hidden: ['seeds'] });
  render(<MediaResults stage="movie" data={orderResults([[response(...rows)]], { group: true })} onSelect={onSelect} />);
  click('2 个版本 · 2 个来源');
  const table = screen.getByRole('table');
  expect(table.style.getPropertyValue('--result-cols')).toContain('112px');
  const [head, ...body] = within(table).getAllByRole('row');
  expect(within(head).getAllByRole('columnheader').map((c) => c.textContent))
    .toEqual(['作品与版本', '来源', '体积', '评分', '发布', '操作']);
  expect(body).toHaveLength(2);
  for (const row of body) {
    const cells = within(row).getAllByRole('cell');
    expect(cells).toHaveLength(6);
    expect(cells[0]).toHaveTextContent('2026 · 4K · HEVC');
    expect(cells[0]).not.toHaveTextContent('★');
    expect(cells.slice(2, 5).map((c) => c.textContent)).toEqual(['3.49 GiB', '★ 8.8', '2026-12-26']);
    expect(within(cells[5]).getByRole('button', { name: '复制磁链' })).toBeEnabled();
    fireEvent.click(within(cells[5]).getByRole('button', { name: '下载' }));
  }
  expect(screen.getByText(title)).toHaveClass('ellipsis');
  expect(screen.getByText(title)).toHaveAttribute('title', title);
  expect(enqueueTask).toHaveBeenCalledWith(expect.objectContaining({ provider: 'yts', title }));
  expect(enqueueTask).toHaveBeenCalledWith(expect.objectContaining({ provider: 'tpb', title: '山海' }));
  expect(onSelect).not.toHaveBeenCalled();
});

it('番剧分集保留字幕组和完整发布日期，缺失字段不移动下载和复制按钮', () => {
  const title = '[夏日字幕组] 海岸线的尽头 第 12 话（完结）[1080p][简日双语字幕][HEVC]';
  const episode = item('12', {
    title, category: 'anime', subtype: null, provider: 'mikan', metadata: { subgroup: '夏日字幕组' },
    published_at: '2026-06-12T00:00:00Z', download_payload: { magnet: 'magnet:?xt=urn:btih:test' },
  });
  const enqueueTask = vi.fn();
  useAppStore.setState({ enqueueTask });
  render(<EpisodeResults items={[episode, { ...episode, id: '11', title: '第 11 话', download_payload: {} }]} />);
  const [head, first, second] = within(screen.getByRole('table', { name: '分集资源' })).getAllByRole('row');
  expect(within(head).getAllByRole('columnheader')).toHaveLength(6);
  const cells = within(first).getAllByRole('cell');
  expect(cells.slice(1, 5).map((cell) => cell.textContent)).toEqual(['夏日字幕组', '—', '—', '2026-06-12']);
  expect(within(first).getByText(title)).toHaveAttribute('title', title);
  expect(within(second).getAllByRole('cell')).toHaveLength(cells.length);
  expect(within(second).getByRole('button', { name: '复制链接' })).toBeDisabled();
  fireEvent.click(within(cells[5]).getByRole('button', { name: '下载' }));
  expect(enqueueTask).toHaveBeenCalledWith(expect.objectContaining({ title, provider: 'mikan' }));
});
