import { useCallback, useEffect, useRef, useState } from 'react';
import { Bookmark, ChevronRight, Copy, Download, File, Folder, FolderOpen } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { CloudFileEntry, CloudParseResponse, CreateTaskRequest, ExtractedCloudLink } from '@/types/api';
import { buildCloudTask } from '@/utils/cloudDownload';
import { filterText } from '@/utils/filterText';
import { ListFilters } from './FilterSummary';
import { useListOrder } from './ListOrder';
import { FilterSelect, ListSearch, ResultToolbar } from './ResultToolbar';
import { ResultField, ResultTable } from './ResultTable';
import { inPeriod, inRange } from '@/utils/resourceOrder';
import { copyText } from '@/utils/media';
import { deleteViewCache } from '@/utils/viewCache';
import { useViewQuery } from '@/utils/useViewQuery';
import { InlineAlert } from './ui/InlineAlert';
import { EmptyState } from './ui/EmptyState';
import { Select } from './ui/Select';
import { RowsSkeleton } from './Skeleton';

const fileTypes: Record<string, string> = {
  folder: '文件夹',
  video: '视频',
  audio: '音频',
  image: '图片',
  archive: '压缩包',
  document: '文档',
  other: '其他',
};
const readAccounts = () => api.listCloudAccounts();

export function CloudDirectory({
  text,
  links,
  active,
  prepareGame,
}: {
  text: string;
  links: ExtractedCloudLink[];
  active: boolean;
  prepareGame?: (task: CreateTaskRequest, siblings: string[]) => Promise<CreateTaskRequest>;
}) {
  const pending = useAppStore((s) => prepareGame ? null : s.pendingCloudShare);
  const { setPendingCloudShare, openSettings, showToast, enqueueTask } = useAppStore.getState();
  const accounts = useViewQuery('directory:accounts', readAccounts, { enabled: active });
  const [account, setAccount] = useState('');
  const [index, choose] = useState(0);
  const [code, setCode] = useState<string | null>(null);
  const candidate = links[index];
  const url = candidate?.url || text.trim();
  const passcode = code ?? candidate?.passcode ?? '';
  const [folder, setFolder] = useState<CloudParseResponse>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<{ text: string; cancel?: () => void } | null>(null);
  const resolving = !!progress;
  const preparation = useRef<AbortController | null>(null);
  const [selected, select] = useState(new Set<string>());
  const [term, search] = useState('');
  const [size, setSize] = useState('');
  const [recent, setRecent] = useState('');
  const [foldersFirst, prioritize] = useState(true);
  const order = useListOrder<CloudFileEntry>('目录', {
    文件名: (f) => f.name, 大小: (f) => f.size_bytes, 修改时间: (f) => Date.parse(f.updated_at || ''),
    类型: (f) => fileTypes[f.file_type],
  }, '文件名', ['文件名', '类型']);
  const [type, filter] = useState('');
  const seq = useRef(0);
  useEffect(() => () => preparation.current?.abort(), []);
  const parse = useCallback(async (url: string, passcode: string, account: string, folder_id = '', root = true) => {
    preparation.current?.abort();
    const ticket = ++seq.current;
    setBusy(true);
    setError('');
    if (root) setFolder(undefined);
    try {
      const data = await api.parseCloudShare({
        url,
        passcode,
        account_id: account || null,
        folder_id,
        save_history: root,
      });
      if (ticket !== seq.current) return;
      setFolder(data);
      if (!data.ok && !data.requires_account) setError(data.message || '目录解析失败');
      if (root && data.ok) deleteViewCache('library:history');
      select(new Set());
      search('');
      filter('');
    } catch (e) {
      if (ticket === seq.current) setError(e instanceof Error ? e.message : '网盘解析失败');
    } finally {
      if (ticket === seq.current) setBusy(false);
    }
  }, []);
  useEffect(() => {
    if (!active || !pending || useAppStore.getState().pendingCloudShare !== pending) return;
    setPendingCloudShare(null);
    setCode(pending.passcode ?? null);
    void parse(pending.url, pending.passcode || '', '');
  }, [pending, active, parse, setPendingCloudShare]);
  const platform = folder?.platform || candidate?.platform;
  const crumbs = (() => {
    const trail: { id: string; name: string; isRoot?: boolean }[] = [{ id: '', name: '根目录', isRoot: true }];
    if (!folder) return trail;
    const seen = new Set<string>(['']);
    for (let i = 0; i < folder.breadcrumbs.length; i += 1) {
      const b = folder.breadcrumbs[i];
      if (!b.id || seen.has(b.id)) continue;
      if (i === 0 && (b.id === '0' || b.id === '/' || b.id === 'root' || b.name === folder.share_title)) {
        seen.add(b.id);
        continue;
      }
      seen.add(b.id);
      trail.push({ id: b.id, name: b.name });
    }
    return trail;
  })();
  const matches = filterText(term);
  const visible = (folder?.items || []).filter((f) =>
    (!type || f.file_type === type) && matches(f.name) && inPeriod(f.updated_at, { recent }) &&
    inRange(f.size_bytes, size, undefined, 1048576),
  ).sort((a, b) => (foldersFirst && a.is_dir !== b.is_dir ? Number(b.is_dir) - Number(a.is_dir) : order.compare(a, b)));
  const currentFolder = crumbs[crumbs.length - 1];
  const picked = folder?.items.filter((f) => selected.has(f.id)) || [];
  const toggle = (items: CloudFileEntry[], checked?: boolean) => {
    const next = new Set(selected);
    for (const item of items) {
      if (checked ?? !next.has(item.id)) next.add(item.id);
      else next.delete(item.id);
    }
    select(next);
  };
  const visit = (id: string) => folder && void parse(folder.share_url, folder.passcode, account, id, false);

  const download = async (items: CloudFileEntry[], directoryName?: string) => {
    if (!folder || resolving || !items.length) return;
    const ticket = seq.current;
    const controller = new AbortController();
    preparation.current = controller;
    const onProgress = (text: string) => setProgress({ text, cancel: () => controller.abort() });
    onProgress('正在准备下载');
    setError('');
    try {
      const request = await buildCloudTask(folder, items, {
        accountId: account || null,
        directoryName,
        signal: controller.signal,
        onProgress,
      });
      if (controller.signal.aborted) return;
      preparation.current = null;
      setProgress({ text: '正在加入队列' });
      const ready = prepareGame ? await prepareGame(request, folder.items.filter(i => !i.is_dir).map(i => i.name)) : request;
      if (controller.signal.aborted) return;
      const task = await enqueueTask(ready);
      if (task && ticket === seq.current) toggle(items, false);
    } catch (e) {
      if (!controller.signal.aborted) showToast(e instanceof Error ? e.message : '无法解析文件直链', 'error');
    } finally {
      preparation.current = null;
      setProgress(null);
    }
  };
  const favorite = async () => {
    if (!folder) return;
    try {
      await api.addCloudFavorite({
        title: folder.share_title,
        platform: folder.platform,
        url: folder.share_url,
        passcode: folder.passcode,
      });
      deleteViewCache('library:favorites');
      showToast('已加入我的收藏', 'success');
    } catch (e) {
      showToast(e instanceof Error ? e.message : '收藏失败', 'error');
    }
  };
  return (
    <div className="stack">
      {links.length > 1 && (
        <div className="chips">
          {links.map((link, i) => (
            <button
              key={link.url + i}
              title={link.url}
              disabled={resolving}
              aria-pressed={index === i}
              onClick={() => {
                choose(i);
                setAccount('');
                setCode(null);
                void parse(link.url, link.passcode || '', '');
              }}
            >
              {i + 1} · {link.platform_label} {link.passcode && ' · ' + link.passcode}
            </button>
          ))}
        </div>
      )}
      <div className="line wrap">
        <input
          aria-label="提取码"
          placeholder="提取码"
          disabled={busy || resolving}
          value={passcode}
          onChange={(e) => {
            setCode(e.target.value);
            setFolder(undefined);
          }}
        />
        <Select
          ariaLabel="平台账号"
          value={account}
          disabled={busy || resolving}
          onChange={(value) => {
            setAccount(value);
            setFolder(undefined);
          }}
          options={[
            { value: '', label: '平台默认账号' },
            ...(accounts.data?.items ?? [])
              .filter((a) => !platform || a.platform === platform)
              .map((a) => ({ value: a.id, label: (a.platform_label || a.platform) + ' · ' + a.name })),
          ]}
        />
        <button className="ml-button sm ghost" onClick={() => openSettings('cloud')}>
          管理账号
        </button>
        <button
          className="ml-button primary push"
          disabled={!url || busy || resolving}
          onClick={() => void parse(url, passcode, account)}
        >
          <FolderOpen />
          解析目录
        </button>
      </div>
      {accounts.error && (
        <InlineAlert level="warn" actions={[{ label: '重试', onClick: accounts.refresh }]}>
          读取网盘账号失败
        </InlineAlert>
      )}
      {error && (
        <InlineAlert
          level="danger"
          actions={[{ label: '重试', onClick: () => void parse(url, passcode, account) }]}
        >
          {error}
        </InlineAlert>
      )}
      {busy && <RowsSkeleton count={3} />}
      {!busy && folder?.requires_account && (
        <InlineAlert
          level="warn"
          actions={[
            { label: '前往账号中心', onClick: () => openSettings('cloud') },
            { label: '重新解析', onClick: () => void parse(url, passcode, account) },
          ]}
        >
          {folder.message || '请先添加该平台的账号'}
        </InlineAlert>
      )}
      {!busy && folder?.ok && !folder.requires_account && (
        <section className="ed-card directory">
          <header className="list-entry stack">
            <div className="line wrap">
              <span className="badge">{folder.platform_label}</span>
              <strong className="grow ellipsis" title={folder.share_title}>{folder.share_title}</strong>
              <button className="ml-button sm" onClick={favorite}>
                <Bookmark />
                收藏分享
              </button>
              <button
                className="ml-button sm"
                onClick={() =>
                  void copyText(
                    [folder.share_url, folder.passcode && '提取码 ' + folder.passcode].filter(Boolean).join(' '),
                  )
                }
              >
                <Copy />
                复制链接
              </button>
              <button
                className="ml-button sm"
                disabled={resolving || !folder.items.length}
                title="下载当前目录中的所有文件和子目录，不受筛选条件影响"
                onClick={() => void download(folder.items, currentFolder.isRoot ? undefined : currentFolder.name)}
              >
                <Download />
                下载当前目录
              </button>
            </div>
            <div className="line wrap directory-navigation">
              <nav className="cloud-breadcrumbs" aria-label="目录层级">
                <ol>
                  {crumbs.map((crumb, idx) => {
                    const current = idx === crumbs.length - 1;
                    return (
                      <li key={`${crumb.id || 'root'}-${idx}`}>
                        {idx > 0 && <ChevronRight size={13} className="crumb-sep" aria-hidden="true" />}
                        {current ? (
                          <span className="crumb-current" aria-current="page" title={crumb.name}>
                            {crumb.isRoot && <FolderOpen size={13} aria-hidden="true" />}
                            <span className="ellipsis">{crumb.name}</span>
                          </span>
                        ) : (
                          <button
                            type="button"
                            className="crumb-link"
                            disabled={resolving}
                            title={crumb.name}
                            onClick={() => visit(crumb.id)}
                          >
                            {crumb.isRoot && <FolderOpen size={13} aria-hidden="true" />}
                            <span className="ellipsis">{crumb.name}</span>
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </nav>
              <div className="browse-quick push">
                <button className="ml-button sm ghost" disabled={resolving || !visible.length}
                  onClick={() => toggle(visible, true)}>全选</button>
                <button className="ml-button sm ghost" disabled={resolving || !visible.length}
                  onClick={() => toggle(visible)}>反选</button>
              </div>
              {progress ? (
                <div className="line" role="status">
                  <small>{progress.text}</small>
                  {progress.cancel && (
                    <button className="ml-button sm" onClick={progress.cancel}>取消解析</button>
                  )}
                </div>
              ) : (
                <button
                  className="ml-button sm primary"
                  disabled={!picked.length}
                  onClick={() => void download(picked)}
                >
                  下载所选 ({picked.length})
                </button>
              )}
            </div>
            <ResultToolbar
              heading={<>
                <h3>目录内容</h3>
                <small className="browse-count">{folder.items.length} 项</small>
              </>}
              actions={order.controls}
            >
              <div className="browse-quick">
                <FilterSelect ariaLabel="文件类型" value={type} onChange={filter} options={[
                  { value: '', label: '全部类型' },
                  ...Object.entries(fileTypes).map(([value, label]) => ({ value, label })),
                ]} />
                <FilterSelect ariaLabel="文件大小" value={size} onChange={setSize}
                  options={['', '1', '100', '1024', '4096'].map((value) => ({ value, label: value ? '至少 ' + value + ' MiB' : '大小不限' }))} />
                <FilterSelect ariaLabel="修改时间" value={recent} onChange={setRecent}
                  options={['', '7', '30', '365'].map((value) => ({ value, label: value ? '近 ' + value + ' 天' : '修改时间不限' }))} />
                <button className="ml-button sm ghost" aria-pressed={foldersFirst}
                  onClick={() => prioritize(!foldersFirst)}>文件夹优先</button>
              </div>
              <ListSearch label="搜索当前目录" value={term} onChange={search} />
            </ResultToolbar>
            <ListFilters matched={visible.length} hiddenSelected={picked.length - visible.filter((item) => selected.has(item.id)).length}
              fields={[
                ['类型', fileTypes[type] || '', () => filter('')],
                ['大小', size && '至少 ' + size + ' MiB', () => setSize('')],
                ['修改时间', recent && '近 ' + recent + ' 天', () => setRecent('')],
                ['关键词', term, () => search('')],
              ]} />
          </header>
          {!visible.length && <EmptyState title={folder.items.length ? '没有匹配的文件或文件夹' : '此目录为空'} />}
          {!!visible.length && (
            <ResultTable embedded name="目录内容" title="文件名" fields={[['大小', 90], ['修改时间', 98]]} actions={64}>
              {visible.map((f) => {
                const check = <input type="checkbox" aria-label={f.name} checked={selected.has(f.id)}
                  disabled={resolving} onChange={() => toggle([f])} />;
                const name = <strong className="ellipsis" title={f.name}>{f.name}</strong>;
                return (
                  <div className="media-row" role="row" key={f.id} data-picked={selected.has(f.id)}>
                    <div className="result-summary" role="cell">
                      {f.is_dir ? (
                        <>
                          {check}
                          <button className="grow line" disabled={resolving} onClick={() => visit(f.id)}>
                            <Folder size={16} />{name}
                          </button>
                        </>
                      ) : (
                        <label className="line grow">{check}<File size={16} />{name}</label>
                      )}
                    </div>
                    <ResultField>{f.size_text}</ResultField>
                    <ResultField title={f.updated_at || undefined}>{f.updated_at?.slice(0, 10)}</ResultField>
                    <div className="actions" role="cell">
                      <button className="icon-btn-30" disabled={resolving} onClick={() => void download([f])}
                        aria-label={'下载 ' + f.name} title={f.is_dir ? '下载整个文件夹' : '下载文件'}>
                        <Download />
                      </button>
                    </div>
                  </div>
                );
              })}
            </ResultTable>
          )}
        </section>
      )}
    </div>
  );
}
