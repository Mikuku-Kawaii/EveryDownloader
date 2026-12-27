import { useEffect, useState, type ClipboardEvent } from 'react';
import { ArrowUpRight, Bookmark, Check, Copy, Download, FolderOpen, Gamepad2, PackageOpen, Play, Store, Trash2 } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { CreateTaskRequest, ExtractedCloudLink } from '@/types/api';
import type { Game, GameLink, GameMirror, GameRecord, GameSave } from '@/types/games';
import { elapsed, gameLinks, gameSources, gameTask, isPatch, missingParts } from '@/utils/games';
import { copyText } from '@/utils/media';
import { CloudDirectory } from './CloudDirectory';
import { CoverImage } from './CoverImage';
import { GameDialog, gameError, openGamePage, PasswordField } from './GameDialogs';
import { InlineAlert } from './ui/InlineAlert';
import { Segments } from './ui/Segments';
import { Select } from './ui/Select';
import { ConfirmDialog } from './ui/ConfirmDialog';

export function GameCover({ game }: { game: Game }) {
  return <span className="game-art">{game.cover ? <CoverImage src={game.cover} alt={game.title} /> :
    <span className="game-monogram"><Gamepad2 /><strong>{game.company || game.title}</strong></span>}</span>;
}

function SharePanel({ game, text, change, prepare, busy, download }: {
  game: Game; text: string; change: (v: string) => void; busy: boolean;
  prepare: (req: CreateTaskRequest, kind: string, siblings?: string[]) => Promise<CreateTaskRequest>;
  download: (task: CreateTaskRequest, kind: string) => Promise<void>;
}) {
  const [kind, setKind] = useState('本体');
  const [links, setLinks] = useState<ExtractedCloudLink[]>([]);
  const [error, setError] = useState('');
  const [files, setFiles] = useState<{ url: string; path: string }[]>([]);
  useEffect(() => {
    let stale = false;
    setLinks([]); setFiles([]); setError('');
    if (!text.trim()) return;
    const timer = setTimeout(async () => {
      try {
        const found = await api.extractCloudLinks(text);
        if (stale) return;
        if (found.links.length) { setLinks(found.links); return; }
        const urls = [...new Set(text.match(/https:\/\/[^\s<>"'，。]+/g) || [])];
        const items = urls.flatMap(url => {
          const address = new URL(url);
          const file = decodeURIComponent(address.pathname.split('/').pop() || '');
          if (!/\.(?:zip|7z|rar|z\d{2,4}|r\d{2,4}|\d{3,5})$/i.test(file) || /[\\/:]/.test(file)
            || address.username || address.password) return [];
          return [{ url, path: file }];
        });
        if (!items.length || items.length !== urls.length) {
          setError('请复制资源页里的实际网盘分享链接或 HTTPS 压缩包地址，作品页本身不包含文件。');
        } else {
          const missing = missingParts(items.map(item => item.path));
          if (missing) setError(missing + '，请补齐后再下载');
          else if (new Set(items.map(item => item.path.toLowerCase())).size !== items.length) {
            setError('链接中含有同名文件，请分开下载。');
          } else setFiles(items);
        }
      } catch (e) { if (!stale) setError(e instanceof Error ? e.message : '无法识别链接'); }
    }, 320);
    return () => { stale = true; clearTimeout(timer); };
  }, [text]);

  function paste(e: ClipboardEvent<HTMLTextAreaElement>) {
    const html = e.clipboardData.getData('text/html');
    if (!html) return;
    const parsed = document.createElement('template');
    parsed.innerHTML = html;
    const addresses = Array.from(parsed.content.querySelectorAll('a[href]'))
      .map(a => a.getAttribute('href') || '').filter(v => /^https:\/\//i.test(v));
    if (!addresses.length) return;
    e.preventDefault();
    const raw = e.clipboardData.getData('text/plain');
    change([raw, ...addresses.filter(u => !raw.includes(u))].join('\n').trim());
  }

  return <div className="stack">
    <div className="line wrap">
      <Select ariaLabel="导入资源分类" size="sm" value={kind} onChange={setKind}
        options={['本体', '试玩版', '汉化补丁', '机翻补丁', '更新补丁', '存档'].map(value => ({ value, label: value }))} />
      <small>支持多条分享链接或同一组压缩分卷，每行一条。</small>
    </div>
    <textarea aria-label="游戏分享链接" value={text} placeholder="粘贴网盘链接和提取码，或有权下载的压缩包直链"
      rows={3} onChange={e => change(e.target.value)} onPaste={paste} />
    {error && <InlineAlert level="warn">{error}</InlineAlert>}
    {!!links.length && <CloudDirectory key={text} text={text} links={links} active
      prepareGame={(req, siblings) => prepare(req, kind, siblings)} />}
    {!!files.length && <div className="stack-sm">
      {files.map(f => <span className="ellipsis" key={f.url} title={f.path}>{f.path}</span>)}
      <button className="ml-button primary" disabled={busy} onClick={() => void download({
        title: game.title, provider: 'games', category: 'cloud', engine: 'http_tree', engine_badge: '游戏直链',
        payload: { files },
      }, kind)}><Download />下载 {files.length} 个文件</button>
    </div>}
  </div>;
}

function VersionGroup({ title, items, busy, choose }: {
  title: string; items: GameLink[]; busy: boolean; choose: (link: GameLink) => void;
}) {
  if (!items.length) return null;
  return <section className="game-resource-group" aria-label={title}>
    <h3>{title}<small>{new Set(items.map(item => item.source)).size} 个来源</small></h3>
    {items.map(item => {
      const name = gameSources[item.source] || item.source;
      const direct = item.action !== 'page';
      const label = item.kind === '商店' ? '打开商店' : item.kind === '作品页' ? '查看作品' :
        isPatch(item) ? '查看补丁' : '查看资源';
      const Icon = direct ? Download : item.kind === '商店' ? Store : isPatch(item) ? PackageOpen : Gamepad2;
      const sub = [!name.startsWith(item.label) && item.label !== '原站作品页' && item.label, item.kind, item.count && item.count + ' 项',
        item.platform, item.language, item.size].filter(Boolean).join(' · ');
      return <button className="game-version-link" data-direct={direct}
        aria-label={direct ? (item.action === 'resolve' ? '获取链接' : '直接下载') : name + ' · ' + label} disabled={busy}
        key={[item.source, item.kind, item.action, item.resource_id, item.url].join(':')}
        title={direct ? sub : item.url} onClick={() => choose(item)}>
        <span className="game-version-icon"><Icon size={18} /></span>
        <span className="game-version-caption"><strong className="ellipsis">{name}</strong>
          <small className="ellipsis" title={sub}>{sub}</small></span>
        <span className="game-version-action">
          {direct ? (item.action === 'resolve' ? '获取链接' : '直接下载') : <>{label}<ArrowUpRight size={15} /></>}
        </span>
      </button>;
    })}
  </section>;
}

export function GameDetails({ game, record, adult, close, save, reload, search, readDetails }: {
  game: Game; record?: GameRecord; adult: boolean; close: () => void;
  save: (body: GameSave) => Promise<GameRecord>; reload: () => void; search: (q: string) => void;
  readDetails: (game: Game) => ReturnType<typeof api.gameDetail>;
}) {
  // 旧收藏可能带有过期的资源地址，核对完成前不提供这些入口。
  const [work, setWork] = useState(() => game.key.startsWith('local-') ? game : {
    ...game, links: game.links.filter(link => !['letmoe', 'kungal', 'moyu', 'touchgal'].includes(link.source)),
  });
  const [customTitle, setCustomTitle] = useState('');
  const needsTitle = ['huang', 'touchgal'].some(site => work.refs[site] &&
    work.title === gameSources[site] + ' · ' + work.refs[site]);
  const [tab, setTab] = useState(game.key.startsWith('local-') ? '本地管理' : '可用资源');
  const [loading, setLoading] = useState(!game.key.startsWith('local-'));
  const [notices, setNotices] = useState<string[]>([]);
  const [text, setText] = useState('');
  const [password, setPassword] = useState('');
  const [extract, setExtract] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<'remove' | 'launch'>();
  const [sources, setSources] = useState<{ link: GameLink; mirrors: GameMirror[] }>();
  const { enqueueTask, showToast, systemOpen } = useAppStore.getState();
  useEffect(() => {
    if (game.key.startsWith('local-')) return;
    let gone = false;
    setLoading(true);
    void readDetails(game).then(data => {
      if (!gone) { setWork(data.game); setNotices(data.notices); }
    }).catch(e => { if (!gone) setNotices([e.message]); })
      .finally(() => { if (!gone) setLoading(false); });
    return () => { gone = true; };
  }, [game, readDetails]);
  const visible = gameLinks(work);
  const body = visible.filter(item => !isPatch(item) && !['商店', '资料'].includes(item.kind));
  const patches = visible.filter(isPatch);
  const stores = visible.filter(item => item.kind === '商店');
  const resources = [...body, ...patches];
  const downloadTab = tab === '导入链接' || (tab === '可用资源' && resources.some(link => link.action !== 'page'));

  async function run(action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    try { await action(); } catch (e) { gameError(e); } finally { setBusy(false); }
  }
  async function prepare(task: CreateTaskRequest, kind: string, siblings?: string[]) {
    const entry = needsTitle && customTitle.trim() ? { ...work, title: customTitle.trim() } : work;
    const next = gameTask(entry, kind, extract, task, siblings);
    await save({ game: entry, password: password || undefined });
    if (entry !== work) setWork(entry);
    return next;
  }
  async function download(task: CreateTaskRequest, kind: string) {
    await run(async () => {
      await enqueueTask(await prepare(task, kind));
    });
  }
  function clickLink(link: GameLink) {
    if (link.action === 'page') { openGamePage(link.url); return; }
    if (link.action === 'resolve') {
      void run(async () => {
        setSources(undefined);
        const { mirrors } = await api.gameMirrors(link.resource_id, adult);
        if (!mirrors.length) throw new Error('没有可用的下载方式，请查看原站');
        setSources({ link, mirrors });
      });
    } else {
      const file = new URL(link.url).pathname.split('/').pop();
      void download({ title: work.title, category: 'cloud', engine: 'http_tree', engine_badge: gameSources[link.source],
        provider: link.source, payload: { url: link.url, filename: file } }, link.kind);
    }
  }
  function chooseMirror(link: GameLink, mirror: GameMirror) {
    if (mirror.hosted) {
      void download({ title: work.title, category: 'cloud', provider: 'letmoe', engine: 'http_tree', engine_badge: 'LetMoe',
        payload: { resource_id: link.resource_id, mirror_id: mirror.id, adult } }, link.kind);
    } else {
      setText(mirror.url + (mirror.passcode ? ' 提取码 ' + mirror.passcode : ''));
      setPassword(mirror.password);
      setTab('导入链接');
    }
  }
  async function local(action: 'pick' | 'launch' | 'remove') {
    setConfirm(undefined);
    await run(async () => {
      if (action === 'remove') {
        await api.forgetGame(work.key);
        close();
      } else {
        if (!record) await save({ game: work });
        await api.gameAction(work.key, action);
      }
      reload();
    });
  }
  return <GameDialog title={work.title} className="game-detail-dialog" close={close}>
    <div className="game-detail-body">
      <aside className="game-cover-column stack">
        <GameCover game={work} />
        <div className="stack-xs">
          <strong>{work.title}</strong>
          {work.original && work.original !== work.title && <small>{work.original}</small>}
          <small>{[work.company, work.date].filter(Boolean).join(' · ')}</small>
          {work.minutes != null && <small>预计时长 {Math.round(work.minutes / 6) / 10} 小时</small>}
        </div>
        <div className="game-ratings">{Object.entries(work.ratings).map(([k, v]) => <span key={k}>
          <small>{k}</small><b>{v.toFixed(1)}</b></span>)}</div>
        <button className="ml-button sm" disabled={busy} aria-pressed={!!record?.favorite}
          onClick={() => void run(() => save({ game: work, favorite: !record?.favorite }))}>
          <Bookmark fill={record?.favorite ? 'currentColor' : 'none'} />{record?.favorite ? '已收藏' : '收藏游戏'}</button>
        <button className="ml-button sm ghost" onClick={() => void copyText(work.title)}><Copy />复制标题</button>
      </aside>
      <div className="game-detail-main">
        <Segments variant="tabs" ariaLabel="作品详情">
          {['可用资源', '作品介绍', '导入链接', '本地管理'].map(name => <button key={name}
            aria-pressed={tab === name} onClick={() => setTab(name)}>{name}</button>)}
        </Segments>
        <div className="game-detail-content stack" key={tab}>
          {loading && <small role="status">正在补全版本与关联资料…</small>}
          {notices.length > 0 && <InlineAlert level="warn">{notices.join(' · ')}</InlineAlert>}
          {tab === '导入链接' && needsTitle && <label className="stack-xs">
            <small>游戏名称</small>
            <input value={customTitle} maxLength={120} onChange={e => setCustomTitle(e.target.value)}
              placeholder="填写作品名，留空时按原站编号归档" />
          </label>}
          {downloadTab && <div className="game-unpack">
            <PasswordField value={password} change={setPassword}
              load={record?.has_password ? async () => (await api.gamePassword(work.key)).password : undefined} />
            <label className="line"><input type="checkbox" checked={extract} onChange={e => setExtract(e.target.checked)} />下载后解压</label>
            {extract && <small>ZIP 可直接解压，7z 和 RAR 需要本机安装 7-Zip。保留压缩包，不会运行程序。</small>}
          </div>}
          {tab === '可用资源' && <>
            <VersionGroup title="游戏版本" items={body} busy={busy} choose={clickLink} />
            <VersionGroup title="补丁与存档" items={patches} busy={busy} choose={clickLink} />
            {sources && resources.some(item => item.resource_id === sources.link.resource_id) && <div className="line wrap">
              {sources.mirrors.map(m => <button key={m.id} className="ml-button sm" disabled={busy} onClick={() => chooseMirror(sources.link, m)}>
                {m.hosted ? '下载托管文件' : '解析 ' + m.label}</button>)}</div>}
            <VersionGroup title="商店" items={stores} busy={busy} choose={clickLink} />
            {!loading && !resources.length && !stores.length && <div className="game-no-resource">
              <PackageOpen size={26} /><strong>暂未匹配到资源</strong>
              <button className="ml-button sm" onClick={() => setTab('导入链接')}>导入网盘分享</button>
            </div>}
            {!!work.intro && <section className="game-intro-preview"><h3>作品简介</h3>
              <p>{work.intro.replace(/^#+\s*/gm, '')}</p>
              <button className="ml-button sm ghost" onClick={() => setTab('作品介绍')}>查看完整介绍</button></section>}
          </>}
          {tab === '作品介绍' && <>
            <small>{[...work.platforms, ...work.languages].join(' · ') || '暂无平台和语言资料'}</small>
            <p>{work.intro || '暂无简介'}</p>
            <div className="chips">{visible.filter(l => l.kind === '资料').map(l =>
              <button key={l.url} onClick={() => openGamePage(l.url)}>{l.label} ↗</button>)}</div>
            {!!work.related.length && <><h3>相关作品</h3><div className="chips">{work.related.map(name =>
              <button key={name} onClick={() => search(name)}>{name}</button>)}</div></>}
            {!!work.tags.length && <><h3>标签</h3><p>{work.tags.join(' · ')}</p></>}
          </>}
          {tab === '导入链接' && <SharePanel game={work} text={text} change={setText} prepare={prepare} busy={busy} download={download} />}
          {tab === '本地管理' && <>
            {record?.note && <InlineAlert level="warn">{record.note}</InlineAlert>}
            <h3>游戏文件</h3>
            {record?.folder && <button className="ml-button sm" title={record.folder} onClick={() => void systemOpen('path', record.folder)}>
              <FolderOpen />打开游戏目录</button>}
            {!!record?.archives.length && <div className="game-versions">
              {record.archives.map(item => <div key={item.folder}>
                <div className="stack-xs"><strong className="ellipsis">{item.kind} · {item.provider}</strong>
                  <small className="ellipsis" title={item.folder}>{item.folder}</small>
                </div>
                <button className="ml-button sm" onClick={() => void systemOpen('path', item.folder)}>
                  <FolderOpen />打开文件夹</button>
              </div>)}
            </div>}
            <small>{record?.executable || '通过系统文件选择器绑定受信任的游戏程序。'} · {elapsed(record?.seconds || 0)}</small>
            <div className="line wrap">
              <button className="ml-button sm" disabled={busy || record?.running} onClick={() => void local('pick')}>
                <FolderOpen />{record?.executable ? '更换程序' : '选择启动程序'}</button>
              {record?.executable && <button className="ml-button sm primary" disabled={busy || record.running}
                onClick={() => setConfirm('launch')}><Play />{record.running ? '运行中' : '启动游戏'}</button>}
            </div>
            <small>仅统计从这里启动的进程在下载器运行期间的游玩时间。</small>
            <h3>解压密码</h3>
            <PasswordField value={password} change={setPassword}
              load={record?.has_password ? async () => (await api.gamePassword(work.key)).password : undefined} />
            <div className="line">
              <button disabled={!password || busy} className="ml-button sm" onClick={() => void run(async () => {
                await save({ game: work, password }); setPassword(''); showToast('密码已保存', 'success');
              })}><Check />保存密码</button>
              {record?.has_password && <button className="ml-button sm ghost" onClick={() => void run(async () => {
                await save({ game: work, password: '' }); setPassword('');
              })}>清除密码</button>}
              {record && <button className="ml-button sm danger-ghost push" disabled={busy || record.running}
                onClick={() => setConfirm('remove')}><Trash2 />移出游戏库</button>}
            </div>
          </>}
        </div>
      </div>
    </div>
    <ConfirmDialog open={!!confirm} title={confirm === 'launch' ? '启动游戏' : '移出游戏库'}
      tone={confirm === 'launch' ? 'primary' : 'danger'} confirmLabel={confirm === 'launch' ? '启动' : '移除'}
      description={confirm === 'launch' ? <span className="game-program-path">请确认信任此程序<br />{record?.executable}</span> :
        '移除本地记录、游玩时间和已保存的解压密码。已下载的文件仍会保留。'}
      onConfirm={() => confirm && void local(confirm)} onCancel={() => setConfirm(undefined)} />
  </GameDialog>;
}
