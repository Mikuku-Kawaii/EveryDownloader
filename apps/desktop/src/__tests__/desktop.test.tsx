import { act, fireEvent, render, renderHook, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { App } from '@/App';
import { api } from '@/api/client';
import icon from '@/assets/app-icon.svg';
import { useDesktop } from '@/components/shell/useDesktop';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { StatusToast } from '@/components/ui/StatusToast';
import { DEFAULT_SETTINGS, useAppStore } from '@/store/useAppStore';
import { sourceFailure } from '@/utils/useMediaSearch';
import { clearAllViewCache } from '@/utils/viewCache';

const initial = useAppStore.getInitialState();
beforeEach(() => {
  clearAllViewCache();
  useAppStore.setState(initial, true);
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('禁止访问网络')));
});

it('默认深色樱粉，品牌使用应用图标，活动卡只在其他页面有任务时出现', () => {
  vi.spyOn(api, 'health').mockImplementation(() => new Promise(() => {}));
  const { container } = render(<App />);
  expect(DEFAULT_SETTINGS).toMatchObject({ theme: 'dark', accent: 'sakura' });
  expect(container.querySelector('.brand img')).toHaveAttribute('src', icon);
  expect(container.querySelector('.app-shell > footer, .mini-transfer-bar, .transfer-dock')).toBeNull();
  const snapshot = (count: number) =>
    act(() => initial.applyTasksSnapshot([], { ...initial.taskSummary, active_count: count }));
  snapshot(1);
  expect(screen.getByLabelText('查看活动传输')).toBeVisible();
  snapshot(0);
  expect(screen.queryByLabelText('查看活动传输')).toBeNull();
  snapshot(2);
  act(() => initial.setActiveStage('transfers'));
  expect(screen.queryByLabelText('查看活动传输')).toBeNull();
});

it('模态框内的通知进入顶层，悬停可暂停并自动关闭，原内联提示转为自动通知且无通栏占位', async () => {
  vi.useFakeTimers();
  try {
    const recover = vi.fn();
    const { container } = render(
      <>
        <dialog>
          <InlineAlert level="danger" actions={[{ label: '复测', onClick: recover }]}>
            来源异常
          </InlineAlert>
        </dialog>
        <StatusToast />
      </>,
    );
    expect(container.querySelector('.inline-alert')).toBeNull();
    const dialog = document.querySelector('dialog')!;
    await act(async () => {
      dialog.showModal();
      initial.showToast('操作已完成');
      await Promise.resolve();
    });
    const alertToast = within(dialog).getByRole('alert');
    const statusToast = within(dialog).getByRole('status');
    expect(alertToast).toHaveClass('has-actions');
    expect(statusToast).not.toHaveClass('has-actions');
    expect(statusToast.parentElement).toHaveAttribute('popover', 'manual');
    expect(statusToast.parentElement).toHaveAttribute('data-open');
    fireEvent.mouseEnter(alertToast);
    act(() => vi.advanceTimersByTime(4500));
    expect(within(dialog).queryByText('操作已完成')).toBeNull();
    expect(alertToast).toBeInTheDocument();
    fireEvent.click(within(alertToast).getByText('复测'));
    expect(recover).toHaveBeenCalledOnce();
    expect(within(dialog).queryByRole('alert')).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it('隐藏标签页不提前触发通知，同文案通知自动去重并在到期后消失', async () => {
  vi.useFakeTimers();
  try {
    const { rerender } = render(
      <>
        <div hidden>
          <InlineAlert level="warn">后台服务暂未就绪</InlineAlert>
        </div>
        <StatusToast />
      </>,
    );
    expect(useAppStore.getState().toasts).toHaveLength(0);

    await act(async () => {
      rerender(
        <>
          <div>
            <InlineAlert level="warn">后台服务暂未就绪</InlineAlert>
          </div>
          <StatusToast />
        </>,
      );
      await Promise.resolve();
    });
    expect(screen.getByText('后台服务暂未就绪')).toBeVisible();

    act(() => {
      initial.showToast('重复提示', 'info');
      initial.showToast('重复提示', 'info');
    });
    expect(screen.getAllByText('重复提示')).toHaveLength(1);

    act(() => vi.advanceTimersByTime(6500));
    expect(screen.queryByText('后台服务暂未就绪')).toBeNull();
    expect(screen.queryByText('重复提示')).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it('同步原生托盘的五个事件，快速变速时仅提交最终提示', async () => {
  vi.useFakeTimers();
  const invoke = vi.fn().mockResolvedValue(1);
  vi.stubGlobal('__TAURI_INTERNALS__', { invoke, transformCallback: vi.fn(() => 1) });
  renderHook(useDesktop);
  await act(async () => {
    await Promise.resolve();
  });
  expect(invoke.mock.calls.map(([, args]) => args.event).sort()).toEqual([
    'tray://minimized-to-tray',
    'tray://pause-all',
    'tray://resume-all',
    'tray://show-main',
    'tray://toggle-clipboard-sniff',
  ]);
  for (const speed of [100, 2048])
    act(() => initial.applyTasksSnapshot([], { ...initial.taskSummary, active_count: 3, total_speed_bps: speed }));
  act(() => vi.advanceTimersByTime(500));
  expect(invoke.mock.calls.filter(([command]) => command === 'update_tray_tooltip')).toEqual([
    ['update_tray_tooltip', { tooltip: 'Every Downloader · 3 项传输 · 2 KB/s' }],
  ]);
});

it('多源检索忽略可选未配置的 Soulseek 与永久反爬的 KHInsider 告警，全军覆没时保留提示', () => {
  const baseStatus = {
    ok: true, count: 1, status: 'healthy' as const, error_code: null, latency_ms: 100,
    cached: false, is_fallback: false, cooldown_until: null, message: null,
  };
  expect(sourceFailure({
    items: [], total: 0, page: 1, is_fallback: false,
    provider_status: {
      netease: baseStatus,
      slskd: { ...baseStatus, ok: false, count: 0, status: 'auth_required', message: '未配置 slskd API 密钥' },
      khinsider: { ...baseStatus, ok: false, count: 0, status: 'blocked', message: 'KHInsider 已熔断' },
    },
  })).toBe('');
  expect(sourceFailure({
    items: [], total: 0, page: 1, is_fallback: true,
    provider_status: {
      slskd: { ...baseStatus, ok: false, count: 0, status: 'auth_required', message: '未配置 slskd API 密钥' },
    },
  })).toContain('未配置 slskd API 密钥');
});

it('全局右键限定：拦截界面 chrome，放行输入框，选中可复制文本时提供复制菜单', () => {
  renderHook(useDesktop);
  const { container } = render(
    <div>
      <button type="button">普通按钮</button>
      <input aria-label="输入框" defaultValue="abc" />
      <p className="synopsis">可选中简介文本</p>
    </div>,
  );
  const btn = container.querySelector('button')!;
  const input = container.querySelector('input')!;
  const synopsis = container.querySelector('.synopsis')!;

  const chromeEvent = new MouseEvent('contextmenu', { bubbles: true, cancelable: true });
  btn.dispatchEvent(chromeEvent);
  expect(chromeEvent.defaultPrevented).toBe(true);
  expect(useAppStore.getState().contextMenu).toBeNull();

  const inputEvent = new MouseEvent('contextmenu', { bubbles: true, cancelable: true });
  input.dispatchEvent(inputEvent);
  expect(inputEvent.defaultPrevented).toBe(false);

  vi.spyOn(window, 'getSelection').mockReturnValue({ toString: () => '可选中简介文本' } as Selection);
  const textEvent = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 20, clientY: 30 });
  synopsis.dispatchEvent(textEvent);
  expect(textEvent.defaultPrevented).toBe(true);
  expect(useAppStore.getState().contextMenu?.items.map((i) => i.label)).toEqual(['复制选中文本']);
});

it('顶栏搜索框移除 Ctrl+K 并将范围标签置于输入框最右侧', () => {
  vi.spyOn(api, 'health').mockImplementation(() => new Promise(() => {}));
  const { container } = render(<App />);
  const searchForm = container.querySelector('.omni-search')!;
  const input = searchForm.querySelector('#omni-search')!;
  const scope = searchForm.querySelector('.omni-scope')!;
  expect(within(searchForm as HTMLElement).queryByText('Ctrl+K')).toBeNull();
  expect(input.compareDocumentPosition(scope) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
