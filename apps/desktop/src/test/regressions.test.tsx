import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { api, listenDesktopEvent, updateTrayTooltip } from '@/api/client';
import { ClipboardSniffCard } from '@/components/shell/ClipboardSniffCard';
import { useAppStore } from '@/store/useAppStore';
import { useMediaSearch } from '@/utils/useMediaSearch';
import { clearAllViewCache, invalidateMusicSource } from '@/utils/viewCache';
import { useDesktop } from '@/components/shell/useDesktop';
import { OmniSearch } from '@/components/shell/OmniSearch';
import { CoverImage } from '@/components/CoverImage';
import { AudioStage } from '@/stages/AudioStage';
import type { SearchResponse } from '@/types/api';
import userEvent from '@testing-library/user-event';

const state = useAppStore.getInitialState();

beforeEach(() => {
  clearAllViewCache();
  useAppStore.setState(state, true);
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('未模拟的网络请求')));
});

describe('缓存与桌面事件', () => {
  it('切换代理和修改代理地址会重新请求当前来源，保存无关偏好不刷新', async () => {
    const refreshProviders = vi.fn().mockResolvedValue(undefined);
    useAppStore.setState({ backendOnline: true, refreshProviders });
    const proxied = { ...state.settings, proxy_enabled: true, proxy_follow_system: true };
    vi.spyOn(api, 'patchSettings')
      .mockResolvedValueOnce(proxied)
      .mockResolvedValue({ ...proxied, proxy_url: 'http://localhost:7890' });
    const search = vi.spyOn(api, 'search').mockRejectedValue(new Error('请求超时'));
    const { result } = renderHook(() => useMediaSearch({ category: 'anime', q: '测试' }, 'mikan', { enabled: true }));
    await waitFor(() => expect(result.current.error?.message).toBe('请求超时'));
    search.mockResolvedValue({ items: [], provider_status: {}, total: 0, page: 1, is_fallback: false });
    await act(() => state.toggleProxyQuick());
    await waitFor(() => expect(result.current.data?.items).toEqual([]));
    expect(search).toHaveBeenLastCalledWith(expect.objectContaining({ provider: 'mikan', refresh: true }));
    expect(result.current.error).toBeUndefined();
    await act(async () => { await state.saveSettings({ ...useAppStore.getState().settings, proxy_url: 'http://localhost:7890' }); });
    await act(async () => { await state.saveSettings({ ...useAppStore.getState().settings, max_concurrent_tasks: 5 }); });
    expect(refreshProviders).toHaveBeenCalledTimes(2);
    expect(search).toHaveBeenCalledTimes(3);
  });

  it('内联查询条件和无关来源失效均不重试失败请求', async () => {
    const search = vi.spyOn(api, 'search').mockRejectedValue(new Error('暂时不可用'));
    const { result, rerender } = renderHook(() =>
      useMediaSearch({ category: 'audio', q: '曲名' }, 'netease', { enabled: true }));
    await waitFor(() => expect(result.current.error?.message).toBe('暂时不可用'));
    rerender();
    act(() => invalidateMusicSource('qqmusic'));
    rerender();
    expect(search).toHaveBeenCalledTimes(1);
    act(() => invalidateMusicSource('netease'));
    await waitFor(() => expect(search).toHaveBeenCalledTimes(2));
  });

  it('窗口恢复只读一次剪贴板，空闲期间不轮询', async () => {
    vi.useFakeTimers();
    const read = vi.spyOn(api, 'readSystemClipboard').mockResolvedValue({ text: 'https://example.org/archive.torrent' });
    useAppStore.setState({ backendOnline: true });
    render(<ClipboardSniffCard />);
    fireEvent.focus(window);
    fireEvent(document, new Event('visibilitychange'));
    await act(() => vi.advanceTimersByTimeAsync(300));
    expect(screen.getByText('直接下载')).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(15000));
    expect(read).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText('忽略'));
    fireEvent.focus(window);
    await act(() => vi.advanceTimersByTimeAsync(300));
    expect(screen.queryByText('直接下载')).toBeNull();
  });

  it('快速切换外观仅同步最终选择，保留独立偏好字段', async () => {
    useAppStore.setState({ backendOnline: true });
    const patch = vi.spyOn(api, 'patchSettings').mockResolvedValue(state.settings);
    state.setThemePref('light');
    state.setAccent('amber');
    state.setAccent('slate');
    await waitFor(() => expect(patch).toHaveBeenCalledWith({ theme: 'light', accent: 'slate' }));
    expect(patch).toHaveBeenCalledTimes(1);
  });

  it('桌面事件桥在浏览器无操作，挂载和卸载时成对注册与解绑', async () => {
    expect(await updateTrayTooltip('空闲')).toBe(false);
    expect(() => listenDesktopEvent('tray://pause-all', vi.fn())()).not.toThrow();
    const pauseAllTasks = vi.fn();
    const resumeAllTasks = vi.fn();
    const toggleClipboardSniff = vi.fn();
    useAppStore.setState({ pauseAllTasks, resumeAllTasks, toggleClipboardSniff });
    vi.spyOn(window, 'focus').mockImplementation(() => {});
    const callbacks: ((event: { payload: unknown }) => void)[] = [];
    const invoke = vi.fn(async (command: string) => command.endsWith('|listen') ? 42 : undefined);
    const unregisterCallback = vi.fn();
    vi.stubGlobal('__TAURI_INTERNALS__', {
      invoke, unregisterCallback,
      transformCallback: (callback: typeof callbacks[number]) => callbacks.push(callback) - 1,
    });
    const { unmount } = renderHook(useDesktop);
    await waitFor(() => expect(invoke).toHaveBeenCalledWith('plugin:event|listen', expect.objectContaining({ event: 'tray://pause-all' })));
    callbacks.forEach((callback) => callback({ payload: null }));
    expect(pauseAllTasks).toHaveBeenCalledOnce();
    expect(resumeAllTasks).toHaveBeenCalledOnce();
    expect(toggleClipboardSniff).toHaveBeenCalledOnce();
    unmount();
    await waitFor(() => expect(unregisterCallback).toHaveBeenCalledTimes(5));
    expect(invoke).toHaveBeenCalledWith('plugin:event|unlisten', { event: 'tray://resume-all', eventId: 42 });
    callbacks[0]({ payload: null });
    expect(pauseAllTasks).toHaveBeenCalledOnce();
  });
});

it('按回车或点击搜索选项后都收起浮层，非搜索页草稿与首页隔离', async () => {
  const user = userEvent.setup();
  state.setActiveStage('anime');
  render(<OmniSearch />);
  const input = screen.getByRole('textbox');
  expect(screen.getByText('动画')).toBeVisible();
  await user.type(input, '葬送的芙莉莲{Enter}');
  expect(screen.queryByText('在本页搜索')).toBeNull();
  expect(useAppStore.getState().stageSubmittedQueries.anime).toBe('葬送的芙莉莲');
  await user.click(input);
  await user.click(screen.getByText('在本页搜索'));
  expect(screen.queryByText('在首页融合搜索')).toBeNull();
  await user.click(input);
  await user.click(screen.getByText('在首页融合搜索'));
  expect(useAppStore.getState().activeStage).toBe('home');
  expect(input).not.toHaveFocus();
  for (const page of ['settings', 'sniffer', 'transfers'] as const) {
    act(() => state.setActiveStage(page));
    expect(screen.getByText('全站')).toBeVisible();
    expect(input).toHaveValue('');
    await user.type(input, '临时搜索');
    expect(useAppStore.getState().stageInputs.home).toBe('葬送的芙莉莲');
  }
  await user.keyboard('{Enter}');
  expect(useAppStore.getState().activeStage).toBe('home');
  expect(useAppStore.getState().stageSubmittedQueries.home).toBe('临时搜索');
});

it('音声聚合等待慢源时只显示骨架，缺少 yt-dlp 时仍允许手选 YouTube', async () => {
  const engine = {
    name: 'yt-dlp', display_name: 'yt-dlp', installed: false, version: null, path: null, latest_version: null,
    role: '视频下载', update_available: false, hot_updatable: true, status_text: '未安装',
  };
  useAppStore.setState({ audioBranch: 'asmr', backendOnline: true, engines: [engine] });
  vi.spyOn(api, 'musicAccount').mockResolvedValue({ nickname: '', status: 'signed_out', persistent: false });
  let finish!: (data: SearchResponse) => void;
  const pending = new Promise<SearchResponse>((resolve) => { finish = resolve; });
  const search = vi.spyOn(api, 'search').mockImplementation(async ({ provider }) => {
    if (provider === 'youtube_channels') return pending;
    throw new Error('暂时不可用');
  });
  render(<AudioStage />);
  await screen.findByText('网易云 · 未登录');
  await waitFor(() => expect(useAppStore.getState().sourceReports.asmr_one?.ok).toBe(false));
  expect(search.mock.calls.map(([params]) => params.provider)).toEqual(['asmr_one', 'youtube_channels']);
  expect(screen.getByLabelText('正在加载封面')).toBeVisible();
  expect(screen.queryByText(/当前来源均未能完成检索/)).toBeNull();
  await act(async () => finish({ items: [], total: 0, is_fallback: false, page: 1, provider_status: {} }));
  expect(await screen.findByText(/当前来源均未能完成检索/)).toBeVisible();
  expect(screen.queryByLabelText('正在加载封面')).toBeNull();
  fireEvent.click(screen.getByRole('combobox', { name: '筛选来源' }));
  fireEvent.click(screen.getByRole('option', { name: 'YouTube' }));
  await waitFor(() => expect(search).toHaveBeenCalledWith(expect.objectContaining({ provider: 'youtube' })));
});

it.each([
  ['[喵萌奶茶屋] 【字幕组】（双语）… 葬送的芙莉莲', '葬'],
  ['…【先行】 - [发布组] 《山海之间》', '山'],
  ['(前缀) 「42」', '4'],
  ['【标签】', '标'],
  ['...！', '♪'],
])('缺失封面时从「%s」提取可辨认的首字', (alt, expected) => {
  render(<CoverImage alt={alt} src={null} />);
  expect(screen.getByRole('img', { name: alt })).toHaveTextContent(expected);
});

it('提交英文解析枚举、强制刷新、精确文件和可空字幕字段', async () => {
  const request = vi.mocked(fetch).mockImplementation(async () => Response.json({}));
  await api.unifiedSearch({ q: '作品名', limit_per_category: 4, refresh: true });
  await api.discoverStreaming({ source: 'niconico', page: 2, refresh: true });
  await api.probeProvider('站点/1');
  const parse = { url: 'https://nico.ms/sm123', prefer_codec: 'hevc', prefer_audio: 'dolby', proxy_policy: 'direct', refresh: true } as const;
  await api.parseStreaming(parse);
  const options = { subtitle_url: null, selected_files: ['音乐/01.flac'] };
  await api.createTask({ title: '原声', provider: 'asmr_one', category: 'audio', engine: 'http_tree', engine_badge: 'HTTP', options });
  const calls = request.mock.calls;
  expect(String(calls[0][0])).toContain('/api/search/unified?q=' + encodeURIComponent('作品名') + '&limit_per_category=4&refresh=true');
  expect(calls[1][0]).toBe('/api/streaming/discover?source=niconico&page=2&refresh=true');
  expect(calls[2][0]).toBe('/api/providers/' + encodeURIComponent('站点/1') + '/probe');
  expect(JSON.parse(String(calls[3][1]?.body))).toEqual(parse);
  expect(JSON.parse(String(calls[4][1]?.body)).options).toEqual(options);
});
