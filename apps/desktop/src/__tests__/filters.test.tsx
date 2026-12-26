import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { FilterSummary } from '@/components/FilterSummary';
import { RssAddDialog } from '@/components/RssAddDialog';
import { AudioStage } from '@/stages/AudioStage';
import { TransferCenterStage } from '@/stages/TransferCenterStage';
import { DEFAULT_STAGE_FILTERS, useAppStore, type FilterStageKey } from '@/store/useAppStore';
import type { AsmrTag, DownloadTask } from '@/types/api';
import { clearAllViewCache } from '@/utils/viewCache';

const initial = useAppStore.getInitialState();
const tags: AsmrTag[] = [
  { id: '0', name: '耳かき', label: '掏耳', aliases: ['Ear Cleaning'], count: 5280 },
  ...Array.from({ length: 13 }, (_, index) => ({
    id: String(index + 1), name: '标签' + index, label: '标签' + index, aliases: [], count: index,
  })),
];
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
const filters = () => useAppStore.getState().stageFilters;

beforeEach(() => {
  clearAllViewCache();
  useAppStore.setState(initial, true);
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('未模拟的网络请求')));
});

function renderPanel(stage: FilterStageKey) {
  render(<><FilterPopoverButton stage={stage} seasons={['2026-Q1']} /><FilterSummary stage={stage} /></>);
  click('筛选');
}

it.each([
  ['wall', '2026 冬季', '季度'],
  ['anime', '1080P HEVC', '分辨率与封装'],
  ['movie', '4K WEB-DL', '画质'],
  ['audio', 'Hi-Res 24bit', '音质规格'],
  ['podcasts', 'LibriVox', '节目来源'],
  ['streaming', '无损 FLAC', '音频轨道优先'],
  ['cloud', '公共影音', '资源分类'],
] as const)('%s 面板只在确认时提交，摘要可单独移除条件', (stage, option, label) => {
  renderPanel(stage);
  click(option);
  expect(filters()[stage]).toEqual(DEFAULT_STAGE_FILTERS[stage]);
  click('应用筛选');
  expect(screen.getByRole('button', { name: '筛选，已应用 1 项' })).toHaveFocus();
  expect(filters()[stage]).not.toEqual(DEFAULT_STAGE_FILTERS[stage]);
  click('移除' + label + ' ' + option);
  expect(filters()).toEqual(DEFAULT_STAGE_FILTERS);
});

it('筛选项可跨字段检索，输入法组合中不关闭，Escape 和外部点击都放弃草稿', () => {
  renderPanel('anime');
  const input = screen.getByRole('searchbox', { name: '搜索筛选条件' });
  expect(input).toHaveFocus();
  fireEvent.change(input, { target: { value: '封装 １０８０ｐ' } });
  expect(screen.queryByText('4K')).toBeNull();
  click('1080P HEVC');
  fireEvent.keyDown(input, { key: 'Escape', isComposing: true });
  expect(screen.getByRole('dialog')).toBeVisible();
  fireEvent.keyDown(input, { key: 'Escape' });
  expect(screen.getByRole('button', { name: '筛选' })).toHaveFocus();
  click('筛选');
  click('最新发布时间');
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(filters()).toEqual(DEFAULT_STAGE_FILTERS);
});

it('键盘可跳到检索结果并提交，清空草稿后关闭不影响已提交条件', () => {
  renderPanel('cloud');
  click('公共影音');
  const input = screen.getByRole('searchbox');
  fireEvent.change(input, { target: { value: '平台 夸克' } });
  fireEvent.keyDown(input, { key: 'ArrowDown' });
  const first = screen.getByRole('button', { name: '夸克网盘' });
  expect(first).toHaveFocus();
  fireEvent.click(first);
  fireEvent.keyDown(first, { key: 'Enter', ctrlKey: true });
  expect(filters().cloud).toMatchObject({ group: '', platform: 'quark' });
  click('筛选，已应用 1 项');
  screen.getByRole('button', { name: '清空选择' }).focus();
  click('清空选择');
  expect(screen.getByRole('searchbox')).toHaveFocus();
  fireEvent.keyDown(document.body, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(filters().cloud.platform).toBe('quark');
  click('筛选，已应用 1 项');
  click('清空选择');
  click('应用筛选');
  expect(filters()).toEqual(DEFAULT_STAGE_FILTERS);
});

it('标签按需加载，失败后重试，热门与更多不重复，原名和多语言译名可检索', async () => {
  const read = vi.spyOn(api, 'asmrTags').mockRejectedValueOnce(new Error('网络错误')).mockResolvedValue(tags);
  render(<FilterPopoverButton stage="asmr" />);
  expect(read).not.toHaveBeenCalled();
  click('筛选');
  fireEvent.click(await screen.findByRole('button', { name: '重新加载' }));
  const popular = await screen.findByRole('region', { name: '热门标签' });
  expect(read).toHaveBeenLastCalledWith(true);
  expect(within(popular).getAllByRole('button')).toHaveLength(12);
  expect(within(popular).getAllByRole('button')[0]).toHaveTextContent('掏耳5,280');
  expect(within(screen.getByRole('region', { name: '更多标签' })).getAllByRole('button')).toHaveLength(2);
  const input = screen.getByRole('searchbox', { name: '搜索标签' });
  for (const value of ['耳かき', '掏耳', 'ＣＬＥＡＮＩＮＧ ear']) {
    fireEvent.change(input, { target: { value } });
    expect(screen.getByRole('button', { name: /^掏耳/ })).toBeVisible();
  }
  fireEvent.change(input, { target: { value: '没有这个标签' } });
  expect(screen.getByText(/没有匹配的标签/)).toBeVisible();
  click('关闭筛选');
  click('筛选');
  expect(read).toHaveBeenCalledTimes(2);
});

it('同时应用五个普通标签、分级和字幕只发一次搜索，切换来源清除专属条件', async () => {
  useAppStore.setState({ backendOnline: true, audioBranch: 'asmr' });
  initial.setStageFilter('asmr', { ...DEFAULT_STAGE_FILTERS.asmr, source: 'japanese_asmr' });
  initial.submitStageSearch('asmr', 'https://japaneseasmr.com/1234/');
  vi.spyOn(api, 'musicAccount').mockResolvedValue({ status: 'signed_out', nickname: '', persistent: false });
  vi.spyOn(api, 'asmrTags').mockResolvedValue(tags);
  const search = vi.spyOn(api, 'search').mockResolvedValue({
    items: [], provider_status: {}, total: 0, page: 1, is_fallback: false,
  });
  render(<AudioStage />);
  await waitFor(() => expect(search).toHaveBeenCalledOnce());
  search.mockClear();
  click('筛选，已应用 1 项');
  await screen.findByText('掏耳');
  for (const tag of ['掏耳', '标签12', '标签11', '标签10', '标签9']) fireEvent.click(screen.getByText(tag));
  expect(screen.getByText('标签8').closest('button')).toBeDisabled();
  click('全年龄');
  click('R18');
  click('带字幕');
  expect(screen.getByRole('button', { name: '全年龄' })).toHaveAttribute('aria-pressed', 'false');
  expect(screen.getByText('已选 5 / 5')).toBeVisible();
  expect(screen.getByRole('button', { name: '取消选择音声来源 asmr.one' })).toBeVisible();
  click('取消选择标签 标签9');
  expect(screen.getByText('标签8').closest('button')).toBeEnabled();
  fireEvent.click(screen.getByText('标签8'));
  expect(search).not.toHaveBeenCalled();
  click('应用筛选');
  await waitFor(() => expect(search).toHaveBeenCalledOnce());
  expect(search).toHaveBeenCalledWith(expect.objectContaining({
    provider: 'asmr_one', asmr_tag: ['耳かき', '标签8', '标签10', '标签11', '标签12'].sort(),
    has_lrc_only: true, asmr_age: 'adult', page: 1,
  }));
  expect(useAppStore.getState().stageSubmittedQueries.asmr).toBe('');
  expect(screen.getByRole('button', { name: '筛选，已应用 8 项' })).toBeVisible();
  click('移除标签 掏耳');
  await waitFor(() => expect(search).toHaveBeenCalledTimes(2));
  expect(filters().asmr.tags).toHaveLength(4);
  click('筛选，已应用 7 项');
  click('来源与排序');
  const panel = within(screen.getByRole('dialog'));
  fireEvent.click(panel.getByRole('button', { name: 'Japanese ASMR' }));
  click('应用筛选');
  expect(filters().asmr).toEqual({ ...DEFAULT_STAGE_FILTERS.asmr, source: 'japanese_asmr' });
  expect(filters().podcasts).toEqual(DEFAULT_STAGE_FILTERS.podcasts);
  click('重置筛选');
  expect(filters()).toEqual(DEFAULT_STAGE_FILTERS);
});

it('检索请求将每个标签编码为独立的查询参数', async () => {
  const request = vi.fn().mockResolvedValue(new Response('{}'));
  vi.stubGlobal('fetch', request);
  await api.search({ category: 'audio', subtype: 'asmr', asmr_tag: ['耳かき', '雨 & 风'], asmr_age: 'general' });
  const url = new URL(request.mock.calls[0][0], window.location.origin);
  expect(url.searchParams.getAll('asmr_tag')).toEqual(['耳かき', '雨 & 风']);
  expect(url.searchParams.get('asmr_age')).toBe('general');
});

it('任务关键词同时匹配本地化来源和文件名，各状态数量与当前筛选一致', () => {
  const task = { status: 'completed', category: 'audio', engine: 'ytdlp', engine_badge: 'yt-dlp', progress: 100 };
  useAppStore.setState({ tasks: [
    { ...task, id: 'a', title: 'ＡＢＣ 春雨', provider: 'bilibili_music' },
    { ...task, id: 'b', title: 'ABC 秋雨', provider: 'netease' },
  ] as DownloadTask[] });
  render(<TransferCenterStage />);
  fireEvent.change(screen.getByLabelText('搜索任务'), { target: { value: 'B站 abc' } });
  click('已完成 1');
  expect(screen.queryByText('ABC 秋雨')).toBeNull();
  expect(screen.getByText('ＡＢＣ 春雨')).toBeVisible();
  click('重置筛选');
  expect(screen.getByRole('button', { name: '全部 2' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('ABC 秋雨')).toBeVisible();
});

it('传输列表按速度正反向排序，保留引擎筛选且未知速度始终置底', () => {
  const base = { status: 'completed', category: 'audio', engine: 'ytdlp', engine_badge: 'yt-dlp', progress: 100 };
  useAppStore.setState({ tasks: [
    { ...base, id: 'a', title: '慢速任务', speed_bps: 50 },
    { ...base, id: 'b', title: '未知任务', engine: 'aria2', engine_badge: 'aria2c' },
    { ...base, id: 'c', title: '快速任务', speed_bps: 150 },
  ] as DownloadTask[] });
  render(<TransferCenterStage />);
  const names = () => screen.getAllByText(/^(快速|慢速|未知)任务$/).map((el) => el.textContent);
  fireEvent.click(screen.getByRole('combobox', { name: '任务排序' }));
  fireEvent.click(screen.getByRole('option', { name: '下载速度' }));
  expect(names()).toEqual(['快速任务', '慢速任务', '未知任务']);
  click('任务改为升序');
  expect(names()).toEqual(['慢速任务', '快速任务', '未知任务']);
  fireEvent.click(screen.getByRole('combobox', { name: '下载引擎' }));
  fireEvent.click(screen.getByRole('option', { name: 'yt-dlp' }));
  expect(names()).toEqual(['慢速任务', '快速任务']);
});

it('RSS 快捷筛选支持组合、单独取消和清空', () => {
  useAppStore.setState({ rssAddDialogOpen: true });
  render(<RssAddDialog />);
  const include = screen.getByPlaceholderText('1080P|HEVC') as HTMLInputElement;
  click('仅简中/双语');
  const pattern = new RegExp(include.value, 'i');
  expect(pattern.test('1080p 简日')).toBe(true);
  expect(pattern.test('CHS 1080P')).toBe(true);
  expect(pattern.test('720P CHS')).toBe(false);
  expect(pattern.test('1080P ENG')).toBe(false);
  click('仅 1080P');
  expect(include).toHaveValue('简|CHS|简繁');
  click('排除繁体与 720P');
  click('清空筛选');
  expect(include).toHaveValue('');
  expect(screen.getByPlaceholderText('繁体|CHT|720P')).toHaveValue('');
});
