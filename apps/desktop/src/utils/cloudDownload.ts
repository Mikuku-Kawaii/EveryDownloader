import { api } from '@/api/client';
import type { CloudFileEntry, CloudParseResponse, CreateTaskRequest } from '@/types/api';

const sensitiveHeaders = new Set(['cookie', 'authorization', 'proxy-authorization']);
const reservedName = /^(?:CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]) *(?:\.|$)/i;
const batchSize = 4;

/** 每个上游名称只占一个路径段，避免非法字符、设备名及同层文件与临时文件重名。 */
function reserveName(raw: string, siblings: Set<string>, isDir: boolean) {
  let name = raw.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').replace(/[ .]+$/, '') || '_';
  if (reservedName.test(name)) name = '_' + name;
  const dot = isDir ? -1 : name.lastIndexOf('.');
  const stem = dot > 0 ? name.slice(0, dot) : name;
  const suffix = dot > 0 ? name.slice(dot) : '';
  let key = name.toLowerCase();
  for (let n = 2; siblings.has(key) || (!isDir && siblings.has(key + '.part')); n++) {
    name = `${stem} (${n})${suffix}`;
    key = name.toLowerCase();
  }
  siblings.add(key);
  if (!isDir) siblings.add(key + '.part');
  return name;
}

interface CloudDownloadOptions {
  accountId?: string | null;
  directoryName?: string;
  signal?: AbortSignal;
  onProgress?: (text: string) => void;
}

/** 先展开选中的目录，再分批获取文件直链。整棵树准备好后才交给传输中心。 */
export async function buildCloudTask(
  share: CloudParseResponse,
  items: CloudFileEntry[],
  { accountId = null, directoryName, signal, onProgress }: CloudDownloadOptions = {},
): Promise<CreateTaskRequest> {
  const context = { share_url: share.share_url, passcode: share.passcode, account_id: accountId };
  const visited = new Set([share.folder_id, ...share.breadcrumbs.map((crumb) => crumb.id)]);
  const pending: { item: CloudFileEntry; prefix: string; siblings: Set<string> }[] = [];

  /** 在独立的目录列表上遍历，不改动浏览位置和页面勾选状态。 */
  async function collect(entries: CloudFileEntry[], prefix: string) {
    const siblings = new Set<string>();
    for (const item of entries) {
      if (!item.is_dir) {
        pending.push({ item, prefix, siblings });
        continue;
      }
      signal?.throwIfAborted();
      const path = prefix + reserveName(item.name, siblings, true);
      if (!item.id || visited.has(item.id)) throw new Error(`目录「${path}」重复或无效，请刷新分享后重试。`);
      visited.add(item.id);
      onProgress?.(`正在读取目录 · 已找到 ${pending.length} 个文件`);
      const page = await api.parseCloudShare({
        url: share.share_url,
        passcode: share.passcode,
        account_id: accountId,
        folder_id: item.id,
        save_history: false,
      }, signal);
      if (!page.ok || page.requires_account) {
        throw new Error(`无法读取「${path}」 · ${page.message || '请检查分享权限后重试'}`);
      }
      await collect(page.items, path + '/');
    }
  }

  await collect(items, directoryName ? reserveName(directoryName, new Set(), true) + '/' : '');
  if (!pending.length) throw new Error('所选目录中没有可下载的文件。');
  const files = [];
  for (let i = 0; i < pending.length; i += batchSize) {
    signal?.throwIfAborted();
    onProgress?.(`正在解析直链 · ${i}/${pending.length}`);
    const batch = pending.slice(i, i + batchSize);
    const results = await Promise.all(batch.map(({ item }) =>
      api.resolveCloudDownload({ ...context, platform: share.platform, item }, signal),
    ));
    for (const [index, result] of results.entries()) {
      const { item, prefix, siblings } = batch[index];
      if (!result.ok || !result.download_url) {
        throw new Error(`无法下载「${prefix}${item.name}」 · ${result.message || '请重新解析分享'}`);
      }
      // 敏感请求头交给下载引擎按分享与账号重新获取。
      const headers = Object.entries(result.headers ?? {});
      const safeHeaders = headers.filter(([key]) => !sensitiveHeaders.has(key.toLowerCase()));
      files.push({
        id: item.id,
        extra: item.extra,
        path: prefix + reserveName(result.filename || item.name, siblings, false),
        url: result.download_url,
        headers: Object.fromEntries(safeHeaders),
        size_bytes: result.size_bytes,
        requires_runtime_auth: safeHeaders.length !== headers.length,
      });
    }
  }
  signal?.throwIfAborted();
  let title = share.share_title;
  if (items.length === 1) title = items[0].is_dir ? items[0].name : files[0].path;
  return {
    category: 'cloud',
    title: directoryName || title || '网盘分享',
    provider: share.platform,
    engine: 'http_tree',
    engine_badge: share.platform_label,
    payload: { ...context, files },
    options: { selected_files: files.map((file) => file.path) },
  };
}
