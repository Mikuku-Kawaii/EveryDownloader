import { useCallback, useEffect, useRef, useState } from 'react';
import { Bookmark, ChevronRight, Copy, Download, File, Folder, FolderOpen } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { CloudFileEntry, CloudParseResponse, ExtractedCloudLink } from '@/types/api';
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
}: {
  text: string;
  links: ExtractedCloudLink[];
  active: boolean;
}) {
  const pending = useAppStore((s) => s.pendingCloudShare);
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
  const [resolving, setResolving] = useState(false);
  const [selected, select] = useState(new Set<string>());
  const [term, search] = useState('');
  const [type, filter] = useState('');
  const seq = useRef(0);
  const parse = useCallback(async (url: string, passcode: string, account: string, folder_id = '', root = true) => {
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
  const visible = (folder?.items || []).filter(
    (f) => (!type || f.file_type === type) && f.name.toLowerCase().includes(term.trim().toLowerCase()),
  );
  const files = visible.filter((f) => !f.is_dir);
  const picked = folder?.items.filter((f) => !f.is_dir && selected.has(f.id)) || [];
  const toggle = (items: CloudFileEntry[], checked?: boolean) => {
    const next = new Set(selected);
    for (const item of items) {
      if (checked ?? !next.has(item.id)) next.add(item.id);
      else next.delete(item.id);
    }
    select(next);
  };
  const visit = (id: string) => folder && void parse(folder.share_url, folder.passcode, account, id, false);
const SENSITIVE_TASK_HEADERS = new Set(['cookie', 'authorization', 'proxy-authorization']);

function stripSensitiveHeaders(headers?: Record<string, string>) {
  const clean: Record<string, string> = {};
  let stripped = false;
  for (const [key, val] of Object.entries(headers || {})) {
    if (SENSITIVE_TASK_HEADERS.has(key.toLowerCase())) {
      stripped = true;
      continue;
    }
    clean[key] = val;
  }
  return { clean, stripped };
}

  const download = async (items: CloudFileEntry[]) => {
    if (!folder || resolving || !items.length) return;
    setResolving(true);
    setError('');
    try {
      const files = [];
      for (const item of items) {
        const result = await api.resolveCloudDownload({
          platform: folder.platform,
          share_url: folder.share_url,
          passcode: folder.passcode,
          account_id: account || null,
          item,
        });
        if (!result.ok || !result.download_url) throw new Error(result.message || item.name + ' 暂时无法下载');
        // 剥离 Cookie/Authorization，由后端按 share_url/account_id 在运行时重解析，避免明文凭据落盘
        const { clean, stripped } = stripSensitiveHeaders(result.headers);
        files.push({
          id: item.id,
          extra: item.extra,
          path: result.filename,
          url: result.download_url,
          headers: clean,
          size_bytes: result.size_bytes,
          requires_runtime_auth: stripped,
        });
      }
      const task = await enqueueTask({
        category: 'cloud',
        title: files.length === 1 ? files[0].path : folder.share_title,
        provider: folder.platform,
        engine: 'http_tree',
        engine_badge: folder.platform_label,
        payload: {
          files,
          share_url: folder.share_url,
          passcode: folder.passcode || '',
          account_id: account || null,
        },
        options: { selected_files: files.map((file) => file.path) },
      });
      if (task) select(new Set());
    } catch (e) {
      setError(e instanceof Error ? e.message : '无法解析文件直链');
    } finally {
      setResolving(false);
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
            <div className="line">
              <span className="badge">{folder.platform_label}</span>
              <strong className="grow ellipsis">{folder.share_title}</strong>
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
            </div>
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
            <div className="line wrap">
              <input
                type="search"
                aria-label="搜索当前目录"
                placeholder="搜索当前目录"
                value={term}
                onChange={(e) => search(e.target.value)}
              />
              <Select ariaLabel="文件类型" value={type} onChange={filter} options={[
                { value: '', label: '全部类型' },
                ...Object.entries(fileTypes).map(([value, label]) => ({ value, label })),
              ]} />
              <button className="ml-button sm ghost" onClick={() => toggle(files, true)}>
                全选
              </button>
              <button className="ml-button sm ghost" onClick={() => toggle(files)}>
                反选
              </button>
              <button
                className="ml-button sm primary push"
                disabled={!picked.length || resolving}
                onClick={() => void download(picked)}
              >
                {resolving ? '正在解析直链' : '下载所选 (' + picked.length + ')'}
              </button>
            </div>
          </header>
          {!visible.length && <EmptyState title="此目录下没有匹配的文件" />}
          {visible.map((f) => (
            <div className="line list-entry" key={f.id}>
              {f.is_dir ? (
                <button className="grow line" disabled={resolving} onClick={() => visit(f.id)}>
                  <Folder size={16} />
                  {f.name}
                </button>
              ) : (
                <label className="line grow">
                  <input type="checkbox" checked={selected.has(f.id)} onChange={() => toggle([f])} />
                  <File size={15} />
                  {f.name}
                </label>
              )}
              <small>{f.size_text}</small>
              {!f.is_dir && (
                <button
                  className="icon-btn-30"
                  disabled={resolving}
                  onClick={() => void download([f])}
                  aria-label={'下载 ' + f.name}
                >
                  <Download />
                </button>
              )}
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
