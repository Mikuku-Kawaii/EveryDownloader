import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { Select, type SelectProps } from '@/components/ui/Select';

const options = [
  { value: '', label: '全部来源', badge: '3' },
  { value: 'a', label: '来源甲', tone: 'healthy' },
  { value: 'b', label: '来源乙', disabled: true },
  { value: 'c', label: '来源丙' },
];

function setup(overrides: Partial<SelectProps> = {}) {
  const user = userEvent.setup();
  const onChange = vi.fn();
  const props = { options, ariaLabel: '筛选来源', value: 'a', onChange, ...overrides };
  const { rerender } = render(<Select {...props} />);
  const trigger = screen.getByRole('combobox', { name: '筛选来源' });
  return { user, trigger, onChange, update: (value: string) => rerender(<Select {...props} value={value} />) };
}

it('展示当前来源与状态点，单击打开和收起列表，选中值由调用方更新', async () => {
  const { user, trigger, onChange, update } = setup();
  expect(trigger).toHaveTextContent('来源甲');
  expect(trigger.querySelector('[data-tone="healthy"]')).toBeInTheDocument();
  expect(screen.queryByRole('listbox')).toBeNull();
  await user.click(trigger);
  const list = screen.getByRole('listbox');
  expect(list).toHaveAttribute('popover', 'auto');
  expect(list).toHaveAttribute('data-open');
  expect(trigger).toHaveAttribute('aria-controls', list.id);
  expect(within(list).getByRole('option', { selected: true })).toHaveTextContent('来源甲');
  await user.click(trigger);
  expect(list).not.toHaveAttribute('data-open');
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  await user.click(trigger);
  await user.click(screen.getByRole('option', { name: /全部来源/ }));
  expect(onChange).toHaveBeenCalledWith('');
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveTextContent('来源甲');
  update('');
  expect(trigger).toHaveTextContent('全部来源3');
});

it('方向键跳过禁用项，回车确认，退出键保留原选项', async () => {
  const { user, trigger, onChange, update } = setup();
  await user.click(trigger);
  await user.keyboard('{ArrowDown}');
  expect(trigger).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: '来源丙' }).id);
  expect(onChange).not.toHaveBeenCalled();
  await user.keyboard('{Enter}');
  expect(onChange).toHaveBeenCalledWith('c');
  expect(screen.queryByRole('listbox')).toBeNull();
  update('c');
  await user.keyboard(' {Home}{End}{ArrowUp}');
  expect(trigger).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: '来源甲' }).id);
  await user.keyboard('{Escape}');
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveTextContent('来源丙');
  expect(onChange).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('listbox')).toBeNull();
});

it('禁用时无法打开或更改选择', async () => {
  const { user, trigger, onChange } = setup({ disabled: true });
  expect(trigger).toBeDisabled();
  await user.click(trigger);
  expect(screen.queryByRole('listbox')).toBeNull();
  expect(onChange).not.toHaveBeenCalled();
});

it('无锚点定位时使用触发器坐标，移出焦点即收起，不提交高亮项', async () => {
  vi.stubGlobal('CSS', undefined);
  const { user, trigger, onChange } = setup({ value: 'unknown', placeholder: '请选择来源' });
  expect(trigger).toHaveTextContent('请选择来源');
  vi.spyOn(trigger, 'getBoundingClientRect').mockReturnValue(new DOMRect(60, 30, 140, 28));
  await user.click(trigger);
  expect(screen.getByRole('listbox')).toHaveStyle({ top: '63px', left: '60px' });
  await user.keyboard('{ArrowDown}{Tab}');
  expect(screen.queryByRole('listbox')).toBeNull();
  expect(onChange).not.toHaveBeenCalled();
});

it('支持可打印字符前缀速查，展开时定位高亮、收起时切换选项', async () => {
  const richOptions = [
    { value: 'all', label: 'All Sources' },
    { value: 'mikan', label: 'Mikan' },
    { value: 'nyaa', label: 'Nyaa' },
    { value: 'nyaa_audio', label: 'Nyaa Audio' },
  ];
  const { user, trigger, onChange, update } = setup({ options: richOptions, value: 'all' });
  trigger.focus();
  await user.keyboard('n');
  expect(onChange).toHaveBeenCalledWith('nyaa');
  update('nyaa');
  await user.click(trigger);
  await user.keyboard('m');
  expect(trigger).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: 'Mikan' }).id);
});
