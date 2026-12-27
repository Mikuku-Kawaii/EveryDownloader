import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { useState } from 'react';
import { SourcePicker, Refresh } from '@/components/MediaTools';
import { StageToolbar } from '@/components/StageToolbar';
import { AudioStage } from '@/stages/AudioStage';
import { useAppStore } from '@/store/useAppStore';
import type { ProviderHealth } from '@/types/api';

const healthy: ProviderHealth = {
  count: 12, status: 'healthy', ok: true, message: '可正常访问', error_code: null, latency_ms: 21,
  cached: false, is_fallback: false, cooldown_until: null,
};
const statuses = { yts: healthy, tpb: { ...healthy, status: 'offline' as const, ok: false, message: '暂时离线' } };
const sources = Object.keys(statuses);
beforeEach(() => useAppStore.setState(useAppStore.getInitialState(), true));

it('全部来源和多选没有状态色，手动选中一个来源才展示其状态', () => {
  const change = vi.fn();
  const picker = (value: string, subset?: string[]) => (
    <SourcePicker sources={sources} value={value} statuses={statuses} subset={subset} change={change} />
  );
  const { container, rerender } = render(picker('all'));
  const trigger = screen.getByRole('combobox', { name: '筛选来源' });
  expect(trigger).toHaveTextContent(/^全部来源$/);
  expect(container.querySelector('[data-tone]')).toBeNull();
  expect(screen.queryByText('YTS')).toBeNull();
  fireEvent.click(trigger);
  expect(container.querySelector('[data-tone]')).toBeNull();
  fireEvent.click(screen.getByRole('option', { name: /YTS/ }));
  expect(change).toHaveBeenCalledWith('yts');
  rerender(picker('yts'));
  expect(trigger).toHaveAccessibleDescription('YTS · 可正常访问');
  expect(trigger.querySelector('[data-tone="healthy"]')).not.toBeNull();
  expect(screen.getAllByText('YTS')).toHaveLength(1);
  rerender(picker('tpb'));
  expect(trigger).toHaveAccessibleDescription('The Pirate Bay · 暂时离线');
  expect(container.querySelector('[data-tone="healthy"]')).toBeNull();
  rerender(picker('all', sources));
  expect(trigger).toHaveTextContent('已选 2 个来源');
  expect(trigger.querySelector('[data-tone]')).toBeNull();
  rerender(picker('all', ['yts']));
  expect(trigger.querySelector('[data-tone="healthy"]')).not.toBeNull();
  rerender(picker('all'));
  expect(trigger.querySelector('[data-tone]')).toBeNull();
});

it('音乐下载条件留在二级工具栏，账号和引擎操作只随所选来源出现', () => {
  const { container } = render(<AudioStage active={false} />);
  const bar = container.querySelector<HTMLElement>('.browse-toolbar')!;
  const picker = within(bar).getByRole('combobox', { name: '筛选来源' });
  expect(within(bar).queryByText('仅看可下载')).toBeNull();
  expect(screen.getByRole('button', { name: '仅看可下载' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByText(/网易云 ·|Soulseek 未就绪/)).toBeNull();
  fireEvent.click(picker);
  fireEvent.click(screen.getByRole('option', { name: '网易云音乐' }));
  expect(screen.getByRole('button', { name: '网易云 · 未连接' })).toBeVisible();
  expect(screen.queryByText('Soulseek 未就绪')).toBeNull();
  fireEvent.click(picker);
  fireEvent.click(screen.getByRole('option', { name: 'Soulseek' }));
  expect(screen.queryByText(/网易云 ·/)).toBeNull();
  expect(screen.getByText('Soulseek 未就绪')).toBeVisible();
  fireEvent.click(picker);
  fireEvent.click(screen.getByRole('option', { name: /全部来源/ }));
  expect(screen.queryByText(/网易云 ·|Soulseek 未就绪/)).toBeNull();
});

it('空间不足时分类折叠，选中隐藏分类后会将它放回顶栏', () => {
  const observers = new Set<() => void>();
  class Observer {
    constructor(readonly measure: () => void) {}
    observe() { observers.add(this.measure); }
    disconnect() { observers.delete(this.measure); }
  }
  vi.stubGlobal('ResizeObserver', Observer);
  const tabs = ['全部游戏', '热门推荐', '最新发布', '我的游戏'].map(label => ({ value: label, label }));
  function Page() {
    const [value, select] = useState(tabs[0].value);
    return <StageToolbar label="分类" value={value} tabs={tabs} onChange={select}><Refresh onClick={vi.fn()} /></StageToolbar>;
  }
  const { container } = render(<Page />);
  const nav = container.querySelector<HTMLElement>('.toolbar-categories')!;
  nav.style.setProperty('--more-width', '68px');
  Object.defineProperty(nav, 'clientWidth', { configurable: true, value: 238 });
  nav.querySelectorAll('.segments button').forEach(btn => Object.defineProperty(btn, 'offsetWidth', { value: 80 }));
  act(() => [...observers].forEach(measure => measure()));
  const more = screen.getByRole('combobox', { name: '更多分类' });
  fireEvent.click(more);
  fireEvent.click(screen.getByRole('option', { name: '我的游戏' }));
  expect(screen.getByRole('button', { name: '我的游戏' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', { name: '刷新' })).toBeVisible();
  Object.defineProperty(nav, 'clientWidth', { value: 500 });
  act(() => [...observers].forEach(measure => measure()));
  expect(screen.queryByRole('combobox', { name: '更多分类' })).toBeNull();
});
