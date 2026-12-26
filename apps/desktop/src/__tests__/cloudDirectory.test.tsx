import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { CloudDirectory } from '@/components/CloudDirectory';
import { SniffActions } from '@/components/shell/SniffActions';
import { useAppStore } from '@/store/useAppStore';
import type { CloudFileEntry, CloudParseResponse, SniffResponse } from '@/types/api';
import { downloadSniffResult } from '@/utils/sniff';
import { clearAllViewCache } from '@/utils/viewCache';

const url = 'https://pan.quark.cn/s/demo';
const passcode = '42ab';
const share: SniffResponse = {
  matched: true, title: '分享资料', kind: 'cloud', action: 'cloud', provider: 'quark',
  engine: 'http_tree', engine_badge: '夸克网盘', normalized_url: url, code: passcode,
};
const entry = (id: string, name: string, is_dir = false): CloudFileEntry => ({
  id, name, is_dir, file_type: is_dir ? 'folder' : 'document',
  size_bytes: is_dir ? null : 4, size_text: '', updated_at: null,
  download_url: null, headers: {}, extra: { fid_token: 'token-' + id },
});
const page = (folder_id: string, items: CloudFileEntry[]): CloudParseResponse => ({
  ok: true, platform: 'quark', platform_label: '夸克网盘', share_url: url, passcode,
  share_title: share.title, folder_id, breadcrumbs: [{ id: '0', name: share.title }],
  items, requires_account: false, message: null,
});
const root = page('0', [entry('a', '资料', true), entry('b', '说明.txt'), entry('c', '封面.pdf')]);
const docs = page('a', [entry('d', '说明.txt'), entry('e', '附录', true)]);
docs.breadcrumbs.push({ id: 'a', name: '资料' });
const appendix = page('e', [entry('f', '说明.txt')]);
const enqueue = vi.fn();
const toast = vi.fn();
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

beforeEach(() => {
  clearAllViewCache();
  localStorage.removeItem('everydownloader.order.v1.目录');
  enqueue.mockReset().mockResolvedValue({ id: 'new' });
  toast.mockReset();
  useAppStore.setState({ ...useAppStore.getInitialState(), enqueueTask: enqueue, showToast: toast }, true);
  vi.spyOn(api, 'listCloudAccounts').mockResolvedValue({ items: [
    { id: 'my-account', platform: 'quark', name: '工作号', credential_preview: '', is_default: false },
  ] });
  vi.spyOn(api, 'parseCloudShare').mockImplementation(async ({ folder_id }) => {
    if (!folder_id) return root;
    if (folder_id === 'a') return docs;
    if (folder_id === 'e') return appendix;
    throw new Error('未预期的目录请求');
  });
  vi.spyOn(api, 'resolveCloudDownload').mockImplementation(async ({ item }) => ({
    ok: true, download_url: 'https://cdn.example/' + item.id, filename: item.name, size_bytes: item.size_bytes,
    headers: { Referer: url, Cookie: 'secret', authorization: 'secret', 'Proxy-Authorization': 'secret' },
    message: null,
  }));
});

async function openDirectory() {
  render(<CloudDirectory active text={url} links={[]} />);
  click('解析目录');
  await screen.findByText(share.title);
}

it('网盘目录中文件和文件夹共用列，长名称保留原文，缺失大小和时间仍占位', async () => {
  const folder = '山野录音集 · 原始录音与采样素材（含完整说明文档）';
  const file = '声音档案'.repeat(15) + '.flac';
  vi.mocked(api.parseCloudShare).mockResolvedValue(page('0', [entry('a', folder, true), entry('b', file)]));
  await openDirectory();
  const [head, ...rows] = within(screen.getByRole('table', { name: '目录内容' })).getAllByRole('row');
  expect(within(head).getAllByRole('columnheader').map((cell) => cell.textContent))
    .toEqual(['文件名', '大小', '修改时间', '操作']);
  expect(rows).toHaveLength(2);
  rows.forEach((row, index) => {
    const name = index === 0 ? folder : file;
    const cells = within(row).getAllByRole('cell');
    expect(within(cells[0]).getByTitle(name)).toHaveClass('ellipsis');
    expect(cells.slice(1, 3).map((cell) => cell.textContent)).toEqual(['—', '—']);
    expect(within(cells[3]).getByRole('button', { name: '下载 ' + name })).toBeEnabled();
  });
  fireEvent.click(screen.getByText(file));
  expect(screen.getByRole('checkbox', { name: file })).toBeChecked();
  expect(enqueue).not.toHaveBeenCalled();
});

it('目录排序可调整文件夹优先级，按体积过滤不丢失隐藏文件的勾选', async () => {
  const rows = [entry('a', '子目录', true), entry('b', '2.txt'), { ...entry('c', '10.txt'), size_bytes: 2097152 }];
  vi.mocked(api.parseCloudShare).mockResolvedValue(page('0', rows));
  await openDirectory();
  const names = () => screen.getAllByRole('button', { name: /^下载 / }).map((el) => el.getAttribute('aria-label'));
  expect(names()).toEqual(['下载 子目录', '下载 2.txt', '下载 10.txt']);
  fireEvent.click(screen.getByRole('checkbox', { name: '2.txt' }));
  click('文件夹优先');
  fireEvent.click(screen.getByRole('combobox', { name: '目录排序' }));
  fireEvent.click(screen.getByRole('option', { name: '大小' }));
  expect(names()).toEqual(['下载 10.txt', '下载 2.txt', '下载 子目录']);
  click('目录改为升序');
  expect(names()).toEqual(['下载 2.txt', '下载 10.txt', '下载 子目录']);
  fireEvent.click(screen.getByRole('combobox', { name: '文件大小' }));
  fireEvent.click(screen.getByRole('option', { name: '至少 1 MiB' }));
  expect(names()).toEqual(['下载 10.txt']);
  expect(screen.getByText('匹配 1 项，另有 1 项已选但未显示')).toBeVisible();
  click('移除大小 至少 1 MiB');
  expect(screen.getByRole('checkbox', { name: '2.txt' })).toBeChecked();
});

it('直接下载文件夹时沿用选定账号和提取码，递归保留同名文件且不切换当前目录', async () => {
  await openDirectory();
  fireEvent.click(screen.getByRole('combobox', { name: '平台账号' }));
  fireEvent.click(screen.getByRole('option', { name: /工作号/ }));
  fireEvent.change(screen.getByLabelText('提取码'), { target: { value: passcode } });
  click('解析目录');
  fireEvent.click(await screen.findByRole('button', { name: '下载 资料' }));
  await waitFor(() => expect(enqueue).toHaveBeenCalledOnce());
  expect(vi.mocked(api.parseCloudShare).mock.calls.slice(2).map(([body]) => body)).toEqual(
    ['a', 'e'].map((folder_id) => ({ url, passcode, folder_id, account_id: 'my-account', save_history: false })),
  );
  const context = { share_url: url, passcode, account_id: 'my-account' };
  expect(vi.mocked(api.resolveCloudDownload).mock.calls.map(([body]) => body)).toEqual(
    [docs.items[0], appendix.items[0]].map((item) => ({ ...context, platform: 'quark', item })),
  );
  const paths = ['资料/说明.txt', '资料/附录/说明.txt'];
  expect(enqueue).toHaveBeenCalledWith(expect.objectContaining({
    title: '资料', category: 'cloud', provider: 'quark', engine: 'http_tree',
    options: { selected_files: paths },
    payload: { ...context, files: ['d', 'f'].map((id, index) => ({
      id, extra: { fid_token: 'token-' + id }, path: paths[index], url: 'https://cdn.example/' + id,
      headers: { Referer: url }, requires_runtime_auth: true, size_bytes: 4,
    })) },
  }));
  expect(screen.getByRole('button', { name: '资料' })).toBeEnabled();
});

it('全选和反选只改变筛选可见的条目，混选目录和文件一次入队', async () => {
  await openDirectory();
  click('全选');
  expect(screen.getByRole('checkbox', { name: '资料' })).toBeChecked();
  fireEvent.change(screen.getByLabelText('搜索当前目录'), { target: { value: '封面' } });
  click('反选');
  expect(screen.getByText('匹配 1 项，另有 2 项已选但未显示')).toBeVisible();
  click('移除关键词 封面');
  expect(screen.getByRole('checkbox', { name: '资料' })).toBeChecked();
  click('下载所选 (2)');
  await waitFor(() => expect(enqueue).toHaveBeenCalledOnce());
  expect(enqueue.mock.calls[0][0].options.selected_files).toEqual(['资料/说明.txt', '资料/附录/说明.txt', '说明.txt']);
  expect(screen.getByRole('button', { name: '下载所选 (0)' })).toBeDisabled();
});

it('进入文件夹后可以下载当前目录，包含被搜索隐藏的子目录，不重复请求当前层', async () => {
  await openDirectory();
  click('资料');
  await screen.findByRole('button', { name: '附录' });
  fireEvent.change(screen.getByLabelText('搜索当前目录'), { target: { value: '说明' } });
  click('下载当前目录');
  await waitFor(() => expect(enqueue).toHaveBeenCalledOnce());
  expect(enqueue.mock.calls[0][0].options.selected_files).toEqual(['资料/说明.txt', '资料/附录/说明.txt']);
  expect(api.parseCloudShare).toHaveBeenCalledTimes(3);
});

it('清理目录名中的 Windows 非法字符，避免路径跳转、大小写冲突和临时文件重名', async () => {
  vi.mocked(api.parseCloudShare)
    .mockResolvedValueOnce(page('0', [entry('a', '样本:/资料.', true)]))
    .mockResolvedValueOnce(page('a', [
      entry('1', 'CON.txt'), entry('2', '_con.TXT'), entry('3', '原稿'), entry('4', '原稿.part'),
      entry('5', '..', true),
    ]))
    .mockResolvedValueOnce(page('5', [entry('6', '数据.txt')]));
  await openDirectory();
  click('下载当前目录');
  await waitFor(() => expect(enqueue).toHaveBeenCalledOnce());
  expect(enqueue.mock.calls[0][0].options.selected_files).toEqual([
    '样本__资料/_CON.txt', '样本__资料/_con (2).TXT', '样本__资料/原稿', '样本__资料/原稿 (2).part',
    '样本__资料/_/数据.txt',
  ]);
});

it('一个文件取链失败时提示具体路径，整批不入队并可原地重试', async () => {
  await openDirectory();
  vi.mocked(api.resolveCloudDownload).mockResolvedValueOnce({
    ok: false, download_url: null, filename: '说明.txt', headers: {}, size_bytes: null, message: '下载权限不足',
  });
  click('下载 资料');
  await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.stringMatching(/资料\/说明.txt.*下载权限不足/), 'error'));
  expect(enqueue).not.toHaveBeenCalled();
  click('下载 资料');
  await waitFor(() => expect(enqueue).toHaveBeenCalledOnce());
});

it.each([
  [page('a', []), '没有可下载的文件'],
  [{ ...docs, ok: false, requires_account: true, message: '需要登录' }, '需要登录'],
  [page('a', [root.items[0]]), '重复或无效'],
] as const)('目录为空、受限或循环时不提交不完整任务，保留勾选项（%#）', async (child, message) => {
  await openDirectory();
  vi.mocked(api.parseCloudShare).mockResolvedValueOnce(child);
  fireEvent.click(screen.getByRole('checkbox', { name: '资料' }));
  click('下载所选 (1)');
  await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.stringContaining(message), 'error'));
  expect(enqueue).not.toHaveBeenCalled();
  expect(api.resolveCloudDownload).not.toHaveBeenCalled();
  expect(screen.getByRole('checkbox', { name: '资料' })).toBeChecked();
});

it('取消解析会中止请求，恢复操作且不入队', async () => {
  await openDirectory();
  vi.mocked(api.parseCloudShare).mockImplementationOnce((_, signal) => new Promise((_, reject) => {
    signal?.addEventListener('abort', () => reject(signal.reason));
  }));
  click('下载当前目录');
  expect(screen.getByRole('button', { name: '下载 资料' })).toBeDisabled();
  click('取消解析');
  await waitFor(() => expect(screen.getByRole('button', { name: '下载当前目录' })).toBeEnabled());
  expect(toast).not.toHaveBeenCalled();
  expect(enqueue).not.toHaveBeenCalled();
});

it('快捷入口明确下载整个分享，资源库的单文件入口遇到多文件时仍打开目录', async () => {
  await downloadSniffResult(share, url, { singleFileOnly: true });
  expect(useAppStore.getState().pendingCloudShare).toEqual({ url, passcode });
  expect(enqueue).not.toHaveBeenCalled();
  render(<SniffActions result={share} text={url} dismiss={vi.fn()} />);
  click('下载整个分享');
  await waitFor(() => expect(enqueue).toHaveBeenCalledOnce());
  expect(enqueue.mock.calls[0][0].options.selected_files).toEqual([
    '资料/说明.txt', '资料/附录/说明.txt', '说明.txt', '封面.pdf',
  ]);
});
