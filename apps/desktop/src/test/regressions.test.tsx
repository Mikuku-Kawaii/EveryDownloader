import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { api, listenDesktopEvent, updateTrayTooltip } from '@/api/client';
import { ClipboardSniffCard } from '@/components/shell/ClipboardSniffCard';
import { useAppStore } from '@/store/useAppStore';
import { useMediaSearch } from '@/utils/useMediaSearch';
import { clearAllViewCache, invalidateMusicSource } from '@/utils/viewCache';
import { useDesktop } from '@/components/shell/useDesktop';

const state = useAppStore.getInitialState();

beforeEach(() => {
  clearAllViewCache();
  useAppStore.setState(state, true);
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('未模拟的网络请求')));
});

describe('缓存与桌面事件', () => {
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
