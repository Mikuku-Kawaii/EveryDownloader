import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { OmniSearch } from '@/components/shell/OmniSearch';
import { GameStage } from '@/stages/GameStage';
import { useAppStore } from '@/store/useAppStore';
import type { Game, GameRecord } from '@/types/games';
import { gameDefaults, gameTask, localGame, matchesGame, missingParts, orderGames } from '@/utils/games';
import { clearAllViewCache } from '@/utils/viewCache';

const sample: Game = {
  ...localGame('水仙'), key: 'nextmoe-1444', languages: ['日文', '汉化'], company: '测试会社',
  tags: ['剧情', '视觉小说', '全年龄'], ratings: { VNDB: 8.3 }, date: '2005-03-01', minutes: 112,
  links: [{ url: 'https://example.org/demo.zip', source: 'key', label: '体验版', kind: '试玩版',
    action: 'direct', platform: 'Windows', language: '日文', size: '', resource_id: '' }],
};
const other: Game = { ...sample, key: 'nextmoe-2000', title: '另一部作品', tags: ['冒险'], ratings: {}, minutes: null };
const record: GameRecord = { game: sample, favorite: false, running: false, seconds: 0, has_password: false,
  executable: '', folder: '', note: '', archives: [] };

beforeEach(() => {
  clearAllViewCache();
  localStorage.removeItem('games:view');
  useAppStore.setState({ ...useAppStore.getInitialState(), activeStage: 'games' }, true);
  vi.spyOn(api, 'gameLibrary').mockResolvedValue({ items: [] });
  vi.spyOn(api, 'gameDetail').mockImplementation(async game => ({ game, notices: [] }));
  vi.spyOn(api, 'games').mockResolvedValue({ items: [sample, other], links: [], notices: [], next_cursor: '' });
  vi.spyOn(api, 'saveGame').mockImplementation(async input => ({ ...record, ...input }));
});
afterEach(() => {
  vi.restoreAllMocks();
  clearAllViewCache();
  localStorage.removeItem('games:view');
});

describe('游戏资源库', () => {
  it('只列出具体的作品和补丁页，同站链接去重，点击直达匹配作品', async () => {
    const open = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ systemOpen: open });
    const link = { ...sample.links[0], action: 'page' as const, kind: '本体', source: 'letmoe',
      url: 'https://www.letmoe.com/game/1444', label: 'LetMoe', count: 4 };
    const patch = { ...link, source: 'moyu', url: 'https://www.moyu.moe/galgame/1444', kind: '汉化补丁', count: 1 };
    const game = { ...sample, links: [link, link, patch,
      { ...link, count: 0, source: 'kungal', url: 'https://www.kungal.com/galgame/1444' },
      { ...link, url: 'https://www.letmoe.com/' },
      { ...link, source: 'touchgal', url: 'https://www.touchgal.pro/search' }] };
    vi.mocked(api.games).mockResolvedValue({ items: [game], next_cursor: '', notices: [], links: [link] });
    render(<GameStage />);
    fireEvent.click(await screen.findByRole('button', { name: '查看 水仙' }));
    const detail = within(await screen.findByRole('dialog', { name: '水仙' }));
    fireEvent.click(await detail.findByRole('button', { name: 'LetMoe · 查看资源' }));
    expect(open).toHaveBeenCalledWith('url', link.url);
    fireEvent.click(detail.getByRole('button', { name: 'Moyu 补丁 · 查看补丁' }));
    expect(open).toHaveBeenLastCalledWith('url', patch.url);
    expect(screen.queryByText('在其他来源查找')).not.toBeInTheDocument();
    expect(detail.queryByText('TouchGal')).not.toBeInTheDocument();
    expect(detail.queryByText('鲲 Galgame')).not.toBeInTheDocument();
    expect(detail.queryByText('导入网盘分享')).not.toBeInTheDocument();
  });

  it('精选作品自动核对来源，详情和列表共用查询结果', async () => {
    const game = { ...sample, refs: { nextmoe: '1444' }, links: [],
      cover: 'https://example.org/cover.jpg', banner: 'https://example.org/banner.jpg' };
    vi.mocked(api.games).mockResolvedValue({ items: [game, { ...game, key: other.key, title: other.title }],
      next_cursor: '', notices: [], links: [] });
    vi.mocked(api.gameDetail).mockResolvedValue({ game: { ...game, links: [
      { ...sample.links[0], action: 'page', kind: '本体', source: 'letmoe',
        url: 'https://www.letmoe.com/game/1444', label: 'LetMoe', count: 4 },
    ] }, notices: [] });
    render(<GameStage />);
    const feature = within(await screen.findByRole('region', { name: '近期精选' }));
    expect(await feature.findByText('LetMoe', {}, { timeout: 3000 })).toBeVisible();
    expect(screen.getByText('4 项资源')).toBeVisible();
    fireEvent.click(feature.getByRole('button', { name: '查看详情' }));
    expect(await screen.findByRole('button', { name: 'LetMoe · 查看资源' })).toBeVisible();
    expect(api.gameDetail).toHaveBeenCalledTimes(1);
  });

  it('只有资料时提供导入，空来源不生成按钮，切换日历按月重查', async () => {
    const game = { ...sample, links: [] };
    vi.mocked(api.games).mockResolvedValue({ items: [game], next_cursor: '', notices: [], links: [] });
    render(<GameStage />);
    fireEvent.click(await screen.findByRole('button', { name: '查看 水仙' }));
    expect(await screen.findByText('暂未匹配到资源')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '导入网盘分享' }));
    expect(screen.getByRole('textbox', { name: '游戏分享链接' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    fireEvent.click(screen.getByRole('button', { name: '发售日历' }));
    const next = screen.getByRole('button', { name: '下个月' });
    expect(next).toBeDisabled();
    const first = vi.mocked(api.games).mock.calls.at(-1)![0];
    fireEvent.click(screen.getByRole('button', { name: '上个月' }));
    await waitFor(() => {
      const last = vi.mocked(api.games).mock.calls.at(-1)![0];
      expect(last.section).toBe('new');
      expect(last.month).not.toBe(first.month);
    });
    expect(next).toBeEnabled();
  });

  it('组合语言、类型、分级、评分和正反标签，未知评分沉底', () => {
    const filter = { ...gameDefaults, platform: 'Windows', language: '中文', genre: 'ADV', age: '全年龄',
      duration: '2 小时内', include: ['剧情', '视觉小说'], score: '8 分以上', rating: 'VNDB' };
    expect(matchesGame(sample, filter)).toBe(true);
    expect(matchesGame(sample, { ...filter, exclude: ['剧情'] })).toBe(false);
    expect(matchesGame({ ...sample, adult: true }, filter)).toBe(false);
    expect(matchesGame(other, filter)).toBe(false);
    const archived: GameRecord = { ...record, archives: [{ kind: '汉化补丁', folder: '目录', method: '网盘', provider: '测试网盘' }] };
    expect(matchesGame(sample, { ...gameDefaults, method: '网盘', kind: '补丁' }, archived)).toBe(true);
    expect(matchesGame(sample, { ...gameDefaults, method: '网盘', kind: '试玩版' }, archived)).toBe(false);
    for (const reverse of [false, true]) {
      expect(orderGames([other, sample], { layout: 'grid', size: 150, sort: '评分优先', reverse }, '', new Map()))
        .toEqual([sample, other]);
    }
  });

  it('检查同目录分卷、漏选末卷和配套主文件，保留分享任务原始选项', () => {
    expect(missingParts(['a.7z.001'], ['a.7z.001', 'a.7z.002'])).toContain('2');
    expect(missingParts(['a/a.7z.001', 'b/a.7z.002'])).toContain('b/a.7z');
    expect(missingParts(['a.part01.rar', 'a.part02.rar'])).toBe('');
    expect(missingParts(['a.z01'])).toContain('a.zip');
    expect(missingParts(['a.rar', 'a.r00', 'a.r01'])).toBe('');
    const req = { title: '测试', engine: 'http_tree', engine_badge: '游戏直链', category: 'cloud', provider: 'games',
      options: { original: 1 }, payload: { files: [{ path: 'a.7z.002' }] } } as const;
    expect(() => gameTask(sample, '本体', false, req)).toThrow('缺少分卷');
    const result = gameTask(sample, '汉化补丁', true, { ...req, payload: { url: 'https://example.org/test.zip' } });
    expect(result.options).toMatchObject({ original: 1, game_id: sample.key, game_kind: '汉化补丁', game_extract: true });
  });

  it('在顶部搜索识别作品页并移除跟踪参数', () => {
    render(<OmniSearch />);
    const input = screen.getByRole('textbox', { name: '全局搜索或粘贴链接' });
    const url = 'https://galgames.vip/posts/abc123';
    fireEvent.change(input, { target: { value: url + '?ref=test' } });
    fireEvent.submit(input.closest('form')!);
    expect(useAppStore.getState().stageSubmittedQueries.games).toBe(url);
    expect(useAppStore.getState().activeStage).toBe('games');
  });

  it('切换列表并按标签筛选，收藏后可在我的游戏找到', async () => {
    render(<GameStage />);
    await screen.findByRole('button', { name: '查看 水仙' });
    fireEvent.click(screen.getByRole('button', { name: '筛选' }));
    const filter = within(screen.getByRole('dialog', { name: '筛选游戏' }));
    fireEvent.click(filter.getByRole('button', { name: '剧情' }));
    fireEvent.click(filter.getByRole('button', { name: '应用筛选' }));
    expect(screen.getByRole('button', { name: '筛选，已应用 1 项' })).toBeVisible();
    expect(screen.getByRole('button', { name: '移除包含 剧情' })).toBeVisible();
    expect(screen.queryByText('另一部作品')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '详细列表' }));
    const table = within(screen.getByRole('table', { name: '游戏列表' }));
    expect(table.getAllByRole('columnheader').length).toBe(6);
    const star = table.getByRole('button', { name: '收藏 水仙' });
    fireEvent.click(star);
    await waitFor(() => expect(star).toHaveAttribute('aria-pressed', 'true'));
    fireEvent.click(screen.getByRole('button', { name: '我的游戏' }));
    expect(screen.getByText('水仙')).toBeInTheDocument();
    expect(api.saveGame).toHaveBeenCalledWith({ game: sample, favorite: true });
  });

  it('详情不自动下载或运行程序，用户点击后才创建带归档信息的任务', async () => {
    const enqueue = vi.fn().mockResolvedValue(null);
    const launch = vi.spyOn(api, 'gameAction');
    useAppStore.setState({ enqueueTask: enqueue });
    render(<GameStage />);
    fireEvent.click(await screen.findByRole('button', { name: '查看 水仙' }));
    const dialog = within(await screen.findByRole('dialog', { name: '水仙' }));
    expect(enqueue).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole('checkbox', { name: '下载后解压' }));
    fireEvent.click(dialog.getByRole('button', { name: '直接下载' }));
    await waitFor(() => expect(enqueue).toHaveBeenCalledTimes(1));
    expect(enqueue.mock.calls[0][0]).toMatchObject({
      category: 'cloud', provider: 'key', engine: 'http_tree', payload: { filename: 'demo.zip' },
      options: { game_extract: true, game_id: sample.key, game_kind: '试玩版' },
    });
    expect(launch).not.toHaveBeenCalled();
  });
});
