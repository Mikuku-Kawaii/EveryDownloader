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
import { TransferCenterStage } from '@/stages/TransferCenterStage';
import { accessLabel, downloadMedia, isDownloadableMedia } from '@/utils/media';
import { downloadSniffResult, openSniffResult, quickLocalSniff } from '@/utils/sniff';
import type { DownloadTask, MediaItem, SearchResponse } from '@/types/api';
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

it('Japanese ASMR 首页定位目录，指定该来源后输入 RJ 号会在本页检索', async () => {
  const user = userEvent.setup();
  const root = 'https://japaneseasmr.com/';
  const result = quickLocalSniff(root)!;
  expect(result).toMatchObject({ provider: 'japanese_asmr', code: null });
  openSniffResult(result, root);
  expect(useAppStore.getState()).toMatchObject({
    activeStage: 'audio', audioBranch: 'asmr', stageFilters: { asmr: { source: 'japanese_asmr' } },
  });
  render(<OmniSearch />);
  await user.type(screen.getByRole('textbox'), 'RJ01234567{Enter}');
  expect(useAppStore.getState().stageSubmittedQueries.asmr).toBe('RJ01234567');
  expect(useAppStore.getState().asmrWorkId).toBeNull();
});

it('Japanese ASMR 作品链接在详情和快速下载中使用同一作品页，按音声作品归档', async () => {
  const url = 'https://japaneseasmr.com/123456/';
  const result = quickLocalSniff('作品 ' + url + '?share=1')!;
  expect(result).toMatchObject({ provider: 'japanese_asmr', code: '123456', normalized_url: url });
  expect(quickLocalSniff('https://japaneseasmr.com.example/123456/')).toBeNull();
  const item: MediaItem = {
    id: 'japanese_asmr-123456', category: 'audio', provider: 'japanese_asmr', subtype: 'asmr',
    title: '雨夜', subtitle: '雨声社', cover_url: null, cover_theme: '', cover_word: null,
    size_bytes: null, size_text: '', seeders: null, quality_tags: [], day_of_week: null, published_at: null,
    metadata: { circle: '雨声社', rj_code: 'RJ01234567', formats: ['M4A'] },
    download_payload: { url }, preferred_engine: 'ytdlp',
  };
  const enqueueTask = vi.fn().mockResolvedValue({ id: 'work' });
  const tracks = vi.spyOn(api, 'asmrTracks');
  const search = vi.spyOn(api, 'search').mockResolvedValue({
    items: [item], total: 1, page: 1, is_fallback: false, provider_status: {},
  });
  vi.spyOn(api, 'musicAccount').mockResolvedValue({ nickname: '', status: 'signed_out', persistent: false });
  useAppStore.setState({ backendOnline: true, enqueueTask });
  openSniffResult(result, url);
  render(<AudioStage />);
  expect(await screen.findByText('雨夜')).toBeVisible();
  expect(search).toHaveBeenCalledOnce();
  expect(search).toHaveBeenCalledWith(expect.objectContaining({ provider: 'japanese_asmr', q: url }));
  fireEvent.click(screen.getByRole('button', { name: '可直下' }));
  expect(await downloadSniffResult(result, url)).toBe(true);
  expect(enqueueTask).toHaveBeenCalledTimes(2);
  expect(enqueueTask.mock.calls[0][0]).toEqual(enqueueTask.mock.calls[1][0]);
  expect(enqueueTask.mock.calls[0][0]).toMatchObject({
    category: 'audio', subtype: 'asmr', engine: 'ytdlp', payload: { url },
    options: { circle: '雨声社', rj_code: 'RJ01234567', audio_only: true },
  });
  expect(enqueueTask.mock.calls[0][0].options.route_to_asmr).toBeUndefined();
  expect(tracks).not.toHaveBeenCalled();
});

it('Japanese ASMR 当前目录没有匹配时仍可继续翻页', async () => {
  const url = 'https://japaneseasmr.com/';
  openSniffResult(quickLocalSniff(url)!, url);
  state.submitStageSearch('asmr', '耳语');
  useAppStore.setState({ backendOnline: true });
  vi.spyOn(api, 'musicAccount').mockResolvedValue({ nickname: '', status: 'signed_out', persistent: false });
  const search = vi.spyOn(api, 'search').mockResolvedValue({
    items: [], total: 0, page: 1, is_fallback: false,
    provider_status: {
      japanese_asmr: {
        ok: true, count: 0, message: 'HTTP 403', status: 'healthy', error_code: null,
        latency_ms: null, cached: false, is_fallback: false, cooldown_until: null,
      },
    },
  });
  render(<AudioStage />);
  expect(await screen.findByText(/部分目录未能加载/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '下一页' }));
  await waitFor(() => expect(search).toHaveBeenLastCalledWith(expect.objectContaining({
    provider: 'japanese_asmr', q: '耳语', page: 2,
  })));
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
  expect(screen.queryByText(/网易云 ·|Soulseek (未)?就绪/)).not.toBeInTheDocument();
  expect(api.musicAccount).not.toHaveBeenCalled();
  await waitFor(() => expect(useAppStore.getState().sourceReports.asmr_one?.ok).toBe(false));
  expect(search.mock.calls.map(([params]) => params.provider)).toEqual([
    'asmr_one', 'ximalaya_asmr', 'firstory_asmr', 'asmr_jp', 'asmr_en', 'youtube_channels',
  ]);
  expect(screen.getByLabelText('正在加载封面')).toBeVisible();
  expect(screen.queryByText(/当前来源均未能完成检索/)).toBeNull();
  await act(async () => finish({ items: [], total: 0, is_fallback: false, page: 1, provider_status: {} }));
  expect(await screen.findByText(/当前来源均未能完成检索/)).toBeVisible();
  expect(screen.queryByLabelText('正在加载封面')).toBeNull();
  fireEvent.click(screen.getByRole('combobox', { name: '筛选来源' }));
  fireEvent.click(screen.getByRole('option', { name: 'YouTube' }));
  await waitFor(() => expect(search).toHaveBeenCalledWith(expect.objectContaining({ provider: 'youtube' })));
});

it('缺失或加载失败封面显示插画预设徽标与类型标签，加载中显示呼吸加载预设', () => {
  const { container } = render(<CoverImage alt="葬送的芙莉莲" kind="anime" src={null} />);
  const fallback = screen.getByRole('img', { name: '葬送的芙莉莲' });
  expect(fallback).toHaveAttribute('data-state', 'fallback');
  expect(fallback).toHaveAttribute('data-kind', 'anime');
  expect(fallback.querySelector('.cover-emblem svg')).toBeInTheDocument();
  expect(fallback).toHaveTextContent('番剧');
  expect(fallback).toHaveTextContent('暂无封面');

  const pending = render(<CoverImage alt="城市之声" kind="audio" src="https://example.test/cover.jpg" />);
  const shimmer = pending.container.querySelector('.cover-shimmer[data-state="loading"]');
  expect(shimmer).toBeInTheDocument();
  expect(shimmer).toHaveAttribute('data-kind', 'audio');
  expect(shimmer?.querySelector('.cover-emblem-loading svg')).toBeInTheDocument();

  const img = pending.container.querySelector('img')!;
  fireEvent.error(img);
  expect(pending.container.querySelector('.cover-fallback[data-kind="audio"]')).toBeInTheDocument();
  expect(container.isConnected).toBe(true);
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

it('Bandcamp 标注可直下、AudioStage 默认仅看可下载并支持搜索可下载源', async () => {
  const bandcampItem: MediaItem = {
    id: 'bc-1',
    provider: 'bandcamp',
    category: 'audio',
    subtype: 'album',
    title: 'Sky Ambient',
    subtitle: 'Artist',
    cover_url: null,
    cover_theme: 'plum',
    cover_word: 'SKY',
    size_bytes: null,
    size_text: '',
    seeders: null,
    quality_tags: ['Bandcamp'],
    day_of_week: null,
    published_at: null,
    preferred_engine: 'ytdlp',
    metadata: { artist: 'Artist', access_mode: 'discover_only', source_url: 'https://a.bandcamp.com/album/sky' },
    download_payload: { url: 'https://a.bandcamp.com/album/sky' },
  };
  const qqItem: MediaItem = {
    ...bandcampItem,
    id: 'qq-1',
    provider: 'qqmusic',
    subtype: 'single',
    title: '尘埃',
    subtitle: '王菲',
    preferred_engine: 'http_tree',
    metadata: { artist: '王菲', access_mode: 'platform', source_url: 'https://y.qq.com/song/1' },
    download_payload: {},
  };
  expect(isDownloadableMedia(bandcampItem)).toBe(true);
  expect(accessLabel(bandcampItem)).toBe('可直下');
  expect(isDownloadableMedia(qqItem)).toBe(false);
  expect(accessLabel(qqItem)).toBe('打开原页');

  const emptyResp: SearchResponse = { items: [], total: 0, page: 1, is_fallback: false, provider_status: {} };
  const search = vi.spyOn(api, 'search').mockImplementation(async ({ provider }) => {
    if (provider === 'bandcamp') return { ...emptyResp, items: [bandcampItem], total: 1 };
    if (provider === 'qqmusic') return { ...emptyResp, items: [qqItem], total: 1 };
    return emptyResp;
  });
  vi.spyOn(api, 'musicAccount').mockResolvedValue({ nickname: '', status: 'signed_out', persistent: false });
  useAppStore.setState({ audioBranch: 'albums', backendOnline: true });

  render(<AudioStage />);
  expect(await screen.findByText('Sky Ambient')).toBeVisible();
  expect(screen.getByRole('button', { name: '可直下' })).toBeVisible();
  const initialProviders = search.mock.calls.map(([p]) => p.provider);
  expect(initialProviders).toContain('bilibili_music');
  expect(initialProviders).not.toContain('qqmusic');
  expect(initialProviders).not.toContain('deezer');
  expect(search).toHaveBeenCalledWith(expect.objectContaining({ direct_only: true }));

  fireEvent.click(screen.getByRole('button', { name: '仅看可下载' }));
  expect(await screen.findByText('尘埃')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '搜可下载源' }));
  await waitFor(() => expect(useAppStore.getState().stageSubmittedQueries.audio).toBe('尘埃 王菲'));
  expect(useAppStore.getState().stageFilters.audio.downloadableOnly).toBe('仅看可下载');
});

it('未安装 BBDown 但已安装 yt-dlp 时，B站音乐自动降级使用 ytdlp 入队', () => {
  const enqueueTask = vi.fn().mockResolvedValue(null);
  useAppStore.setState({
    enqueueTask,
    engines: [
      { name: 'BBDown', display_name: 'BBDown', role: 'B站', installed: false, path: null, version: null, latest_version: null, update_available: false, hot_updatable: true, status_text: '未安装' },
      { name: 'yt-dlp', display_name: 'yt-dlp', role: '流媒体', installed: true, path: 'yt-dlp.exe', version: '2026', latest_version: null, update_available: false, hot_updatable: true, status_text: '已安装' },
    ],
  });
  downloadMedia({
    id: 'bili-1',
    provider: 'bilibili_music',
    category: 'audio',
    subtype: 'single',
    title: '尘埃现场版',
    subtitle: 'UP主',
    cover_url: null,
    cover_theme: 'plum',
    cover_word: 'BV1',
    size_bytes: null,
    size_text: '',
    seeders: null,
    quality_tags: ['B站音乐'],
    day_of_week: null,
    published_at: null,
    preferred_engine: 'bbdown',
    metadata: { artist: 'UP主', access_mode: 'download' },
    download_payload: { url: 'https://www.bilibili.com/video/BV11sCRzdEA2' },
  });
  expect(enqueueTask).toHaveBeenCalledWith(
    expect.objectContaining({ engine: 'ytdlp', provider: 'bilibili_music' }),
  );
});

it('传输中心移除单条任务使用应用内确认弹窗而非系统原生 confirm', () => {
  const nativeConfirm = vi.spyOn(window, 'confirm');
  const deleteTask = vi.fn().mockResolvedValue(undefined);
  useAppStore.setState({
    deleteTask,
    tasks: [
      {
        id: 't-1',
        title: '测试音频.flac',
        status: 'completed',
        category: 'audio',
        provider: 'bilibili_music',
        engine: 'ytdlp',
        engine_badge: 'yt-dlp',
        progress: 100,
      } as DownloadTask,
    ],
  });

  render(<TransferCenterStage />);
  fireEvent.click(screen.getByRole('button', { name: '移除任务 测试音频.flac' }));
  expect(nativeConfirm).not.toHaveBeenCalled();
  expect(screen.getByText('移除下载任务')).toBeVisible();

  fireEvent.click(screen.getByRole('button', { name: '取消' }));
  expect(deleteTask).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: '移除任务 测试音频.flac' }));
  fireEvent.click(screen.getByRole('button', { name: '确认移除' }));
  expect(deleteTask).toHaveBeenCalledWith('t-1');
});
