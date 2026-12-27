import { renderHook, act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useDesktop } from '@/components/shell/useDesktop';
import { App } from '@/App';
import { api, ApiError } from '@/api/client';
import { stageOrder, stages } from '@/components/shell/navigation';
import { useAppStore, DEFAULT_SETTINGS } from '@/store/useAppStore';
import { normalizeAccent } from '@/utils/theme';
import { quickLocalSniff } from '@/utils/sniff';
import { clearAllViewCache, getViewCache, loadView, setViewCache, viewSnapshot } from '@/utils/viewCache';

const initial = useAppStore.getInitialState();

beforeEach(() => {
  clearAllViewCache();
  useAppStore.setState(initial, true);
  vi.spyOn(api, 'health').mockImplementation(() => new Promise(() => {}));
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('测试中未连接本地服务')));
});

describe('桌面外壳', () => {
  it('在各页间切换并保持同一搜索框，顶栏不显示页面标题文案且快捷键可达', () => {
    const { container } = render(<App />);
    const topbar = container.querySelector('.app-topbar') as HTMLElement;
    const sidebar = container.querySelector('.app-sidebar') as HTMLElement;
    const input = screen.getByRole('textbox', { name: '全局搜索或粘贴链接' });
    expect(topbar.querySelector('h1')).toBeNull();
    expect(topbar.querySelector('.topbar-sep')).toBeNull();
    stageOrder.forEach((stage, index) => {
      fireEvent.keyDown(document, { ctrlKey: true, key: String((index + 1) % 10) });
      expect(useAppStore.getState().activeStage).toBe(stage);
      expect(within(sidebar).getByRole('button', { name: stages[stage].title })).toHaveAttribute('aria-current', 'page');
      fireEvent.keyDown(document, { ctrlKey: true, key: 'k' });
      expect(input).toHaveFocus();
    });
    fireEvent.keyDown(document, { ctrlKey: true, key: 'j' });
    expect(useAppStore.getState().activeStage).toBe('transfers');
    fireEvent.keyDown(document, { ctrlKey: true, key: ',' });
    expect(useAppStore.getState().activeStage).toBe('settings');
    fireEvent.click(screen.getByRole('button', { name: '引擎与来源健康' }));
    expect(useAppStore.getState().settingsSection).toBe('engines');
  });

  it('活动卡随快照、折叠及导航完全收起，顶栏统一保留品牌与侧栏开关', () => {
    const { container } = render(<App />);
    const topbar = container.querySelector('.app-topbar') as HTMLElement;
    expect(within(topbar).getByText('Every')).toBeVisible();
    expect(within(topbar).getByText('Downloader')).toBeVisible();
    expect(topbar.querySelector('.brand-mark img')).toBeInTheDocument();
    expect(within(topbar).getByRole('button', { name: '收起侧栏' })).toBeVisible();
    const card = () => screen.queryByRole('button', { name: '查看活动传输' });
    expect(card()).toBeNull();
    act(() => initial.applyTasksSnapshot([], { ...initial.taskSummary, active_count: 2, total_speed_bps: 1024 }));
    expect(card()).toHaveTextContent('1 KB/s');
    fireEvent.click(within(topbar).getByRole('button', { name: '收起侧栏' }));
    expect(card()).toBeNull();
    expect(within(topbar).getByRole('button', { name: '展开侧栏' })).toBeVisible();
    fireEvent.click(within(topbar).getByRole('button', { name: '展开侧栏' }));
    fireEvent.click(card()!);
    expect(card()).toBeNull();
    expect(useAppStore.getState().activeStage).toBe('transfers');
  });

  it('输入磁力链接先显示分流操作，通知可在模态框内堆叠、暂停和关闭', () => {
    vi.useFakeTimers();
    render(<App />);
    const input = screen.getByRole('textbox', { name: '全局搜索或粘贴链接' });
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: 'magnet:?xt=urn:btih:1234' } });
    fireEvent.click(screen.getByRole('button', { name: '解析详情' }));
    const dialog = screen.getByRole('dialog');
    const recover = vi.fn();
    act(() => {
      initial.showToast('未能连接', 'error', { label: '重试', onClick: recover });
      initial.showToast('请检查设置');
    });
    const stack = within(dialog);
    expect(stack.getByRole('alert').parentElement).toHaveAttribute('popover', 'manual');
    expect(stack.getAllByRole('button', { name: '关闭通知' })).toHaveLength(2);
    fireEvent.mouseEnter(stack.getByRole('alert'));
    act(() => vi.advanceTimersByTime(8500));
    expect(stack.queryByText('请检查设置')).toBeNull();
    fireEvent.click(stack.getByText('重试'));
    expect(recover).toHaveBeenCalledOnce();
    expect(stack.queryByRole('alert')).toBeNull();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(dialog).not.toHaveAttribute('open');
  });

  it('手动读取剪贴板不依赖自动监听，忽略后不重复弹出', async () => {
    const read = vi.spyOn(api, 'readSystemClipboard').mockResolvedValue({ text: 'https://soundcloud.com/music/track' });
    useAppStore.setState({ settings: { ...DEFAULT_SETTINGS, clipboard_sniff_enabled: false } });
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: '快捷新建' }));
    fireEvent.click(screen.getByRole('menuitem', { name: '抓取剪贴板链接' }));
    const clip = await screen.findByRole('complementary', { name: '剪贴板链接' });
    fireEvent.click(within(clip).getByText('忽略'));
    expect(clip).not.toBeInTheDocument();
    expect(read).toHaveBeenCalledOnce();
  });

  it('旧色名回退为樱粉，无法使用 PATCH 时保留 PUT 兼容', async () => {
    expect(normalizeAccent('crimson')).toBe('sakura');
    expect(quickLocalSniff('https://asmr.one/')).toBeNull();
    expect(quickLocalSniff('https://nico.ms/sm100')?.provider).toBe('nicovideo');
    const patch = vi.spyOn(api, 'patchSettings').mockRejectedValue(new ApiError('不支持此方法', 405));
    const put = vi.spyOn(api, 'saveSettings').mockResolvedValue({ ...DEFAULT_SETTINGS, accent: 'mono' });
    useAppStore.setState({ backendOnline: true });
    initial.setAccent('mono');
    await waitFor(() => expect(put).toHaveBeenCalledWith({ accent: 'mono' }));
    expect(patch).toHaveBeenCalledWith({ accent: 'mono' });
    expect(document.documentElement.dataset.accent).toBe('mono');
  });

  it('断开实时通道后批量暂停和恢复均重新读取队列', async () => {
    vi.spyOn(api, 'pauseAllTasks').mockResolvedValue({ affected: 1 });
    vi.spyOn(api, 'resumeAllTasks').mockResolvedValue({ affected: 1 });
    const list = vi.spyOn(api, 'listTasks').mockResolvedValue({ tasks: [], summary: initial.taskSummary });
    await initial.pauseAllTasks();
    await initial.resumeAllTasks();
    expect(list).toHaveBeenCalledTimes(2);
    vi.useFakeTimers();
    initial.setWsConnected(true);
    renderHook(useDesktop);
    act(() => {
      for (let i = 0; i < 70; i++) {
        initial.applyTasksSnapshot([], { ...initial.taskSummary, total_speed_bps: i + 1 });
        initial.applyTasksSnapshot([], { ...initial.taskSummary, total_speed_bps: i });
        vi.advanceTimersByTime(1000);
      }
    });
    expect(useAppStore.getState().speedHistory).toHaveLength(60);
    expect(useAppStore.getState().speedHistory[0]).toBe(10);
  });
});

describe('查询缓存与接口', () => {
  it('强制刷新取代在途请求，迟到的普通响应无法覆盖新数据', async () => {
    let finish!: (value: string) => void;
    setViewCache('test', '旧记录', 123);
    const slow = loadView<string>('test', (_, snapshot) => {
      snapshot('离线快照');
      return new Promise((resolve) => { finish = resolve; });
    });
    await Promise.resolve();
    expect(viewSnapshot('test').updatedAt).toBe(123);
    const refresh = vi.fn(async () => '新记录');
    await loadView('test', refresh, true);
    expect(refresh).toHaveBeenCalledWith(true, expect.any(Function));
    finish('过期结果');
    await slow;
    expect(getViewCache('test')?.data).toBe('新记录');
  });

  it('错误响应保留 HTTP 状态、中文详情和业务错误码', async () => {
    vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify({ detail: '请配置代理', code: 'PROXY_REQUIRED' }), { status: 403 }));
    await expect(api.providersHealth()).rejects.toMatchObject({ status: 403, code: 'PROXY_REQUIRED', message: '请配置代理' });
  });
});
