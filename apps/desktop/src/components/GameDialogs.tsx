import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { ExternalLink, Eye, EyeOff, KeyRound, X } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import type { Game, GameAccess } from '@/types/games';
import { attachDialogLightDismissFallback } from '@/utils/dialogFallback';
import { gameDefaults, gameOptions, gameSources, optionNames, type Field, type GameFilters } from '@/utils/games';
import { Select } from './ui/Select';
import { FilterSelect } from './ResultToolbar';
import { InlineAlert } from './ui/InlineAlert';

export function gameError(e: unknown) {
  useAppStore.getState().showToast(e instanceof Error ? e.message : '操作失败，请重试', 'error');
}

export function openGamePage(url: string) {
  if (/^https:\/\/[^\s\\]+$/i.test(url)) void useAppStore.getState().systemOpen('url', url);
}

export function GameDialog({ title, className = '', close, children }: {
  title: string; className?: string; close: () => void; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const el = ref.current!;
    const detach = attachDialogLightDismissFallback(el);
    if (el.showModal) el.showModal();
    else el.setAttribute('open', '');
    return () => { detach(); el.close?.(); };
  }, []);
  return <dialog ref={ref} className={'game-dialog ' + className} aria-labelledby={id} {...({ closedby: 'any' } as Record<string, unknown>)}
    onClose={e => { if (!e.currentTarget.open) close(); }}>
    <header><h2 className="ellipsis" id={id} title={title}>{title}</h2>
      <button className="icon-btn-30 push" aria-label="关闭" onClick={close}><X /></button>
    </header>
    {children}
  </dialog>;
}

export function GameAccessDialog({ close, changed }: { close: () => void; changed: () => void }) {
  const [keys, setKeys] = useState({ nextmoe: '', touchgal: '' });
  const [access, setAccess] = useState<GameAccess>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { void api.gameAccess().then(setAccess).catch(e => setError(e.message)); }, []);
  async function save(key: keyof GameAccess, clear: boolean) {
    setBusy(true);
    try {
      const result = await api.saveGameAccess({ [key]: clear ? '' : keys[key].trim() });
      setAccess(result);
      setKeys(prev => ({ ...prev, [key]: '' }));
      setError('');
      changed();
      useAppStore.getState().showToast(clear ? '密钥已清除' : '密钥已保存在本机', 'success');
    } catch (e) { setError(e instanceof Error ? e.message : '保存失败'); }
    finally { setBusy(false); }
  }
  return <GameDialog title="游戏来源设置" close={close}>
    <div className="game-dialog-body stack">
      <small>公开目录无需密钥。密钥仅在本机保存，留空不会覆盖已有配置。</small>
      {(['nextmoe', 'touchgal'] as const).map(k => <section key={k} className="stack-sm">
        <div className="line"><KeyRound size={16} /><strong>{gameSources[k]}</strong>
          <small>{access?.[k] ? '已配置' : '未配置'}</small>
          <button className="ml-button sm ghost push"
            onClick={() => openGamePage(k === 'nextmoe' ? 'https://developer.nextmoe.dev/' : 'https://developer.touchgal.com/')}>
            开发者平台 <ExternalLink /></button></div>
        <small>{k === 'nextmoe' ? '关联 LetMoe 资源和 Moyu 补丁。托管下载还需对应权限。' :
          '启用站内搜索与版本查询。实际下载在 TouchGal 资源页进行。'}</small>
        <div className="line">
          <input type="password" aria-label={gameSources[k] + ' 密钥'} autoComplete="off" className="grow"
            placeholder="输入 API 密钥" value={keys[k]} onChange={e => setKeys({ ...keys, [k]: e.target.value })} />
          <button className="ml-button sm" disabled={busy || !keys[k].trim()} onClick={() => void save(k, false)}>保存</button>
          {access?.[k] && <button className="ml-button sm ghost" disabled={busy} onClick={() => void save(k, true)}>清除</button>}
        </div>
      </section>)}
      {error && <InlineAlert level="warn">{error}</InlineAlert>}
    </div>
  </GameDialog>;
}

export function GameField({ name, filters, change, quick }: {
  name: Field; filters: GameFilters; change: (f: GameFilters) => void; quick?: boolean;
}) {
  const Control = quick ? FilterSelect : Select;
  return <Control ariaLabel={optionNames[name]} value={filters[name]}
    options={gameOptions[name].map((label, i) => ({ label, value: i ? label : '' }))}
    onChange={value => change({ ...filters, [name]: value })} />;
}

export function GameFilterDialog({ current, items, local, close, apply }: {
  current: GameFilters; items: Game[]; local: boolean; close: () => void; apply: (f: GameFilters) => void;
}) {
  const [f, change] = useState(current);
  const [keyword, setKeyword] = useState('');
  const [negative, exclude] = useState(false);
  const counts = new Map<string, number>();
  items.forEach(g => g.tags.forEach(t => counts.set(t, (counts.get(t) || 0) + 1)));
  const tags = [...counts.keys()].filter(t => t.toLowerCase().includes(keyword.toLowerCase()))
    .sort((a, b) => counts.get(b)! - counts.get(a)!).slice(0, 60);
  function toggle(t: string) {
    const next = { ...f, include: f.include.filter(x => x !== t), exclude: f.exclude.filter(x => x !== t) };
    const key = negative ? 'exclude' : 'include';
    if (!f[key].includes(t)) next[key].push(t);
    change(next);
  }
  return <GameDialog title="筛选游戏" close={close} className="game-filter-dialog">
    <div className="game-dialog-body stack">
      <div className="game-filter-fields">
        {(Object.keys(optionNames) as Field[]).filter(k => k !== 'local' || local).map(k =>
          <label key={k}><small>{optionNames[k]}</small><GameField name={k} filters={f} change={change} /></label>)}
        <label><small>会社</small><input placeholder="输入制作公司" value={f.company} onChange={e => change({ ...f, company: e.target.value })} /></label>
      </div>
      <div className="line wrap">
        <h3>游戏标签</h3>
        <div className="chips"><button aria-pressed={!negative} onClick={() => exclude(false)}>包含</button>
          <button aria-pressed={negative} onClick={() => exclude(true)}>排除</button></div>
        <label className="line push"><input type="checkbox" checked={f.allTags} onChange={e => change({ ...f, allTags: e.target.checked })} />
          同时满足全部包含标签</label>
      </div>
      <input aria-label="查找游戏标签" value={keyword} placeholder="输入标签名，回车添加" onChange={e => setKeyword(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing && keyword.trim()) { toggle(keyword.trim()); setKeyword(''); } }} />
      <div className="chips game-tags">
        {[...new Set([...f.include, ...f.exclude, ...tags])].map(t => <button key={t} type="button"
          aria-pressed={f.include.includes(t) || f.exclude.includes(t)} data-negative={f.exclude.includes(t)}
          onClick={() => toggle(t)}>{f.exclude.includes(t) ? '− ' : f.include.includes(t) ? '+ ' : ''}{t}</button>)}
      </div>
    </div>
    <footer className="line"><button className="ml-button ghost" onClick={() => change(gameDefaults)}>重置</button>
      <button className="ml-button primary push" onClick={() => apply(f)}>应用筛选</button></footer>
  </GameDialog>;
}

export function PasswordField({ value, change, load }: { value: string; change: (s: string) => void; load?: () => Promise<string> }) {
  const [visible, reveal] = useState(false);
  return <div className="line"><input type={visible ? 'text' : 'password'} className="grow" autoComplete="off"
    aria-label="解压密码" placeholder={load ? '已保存解压密码' : '解压密码（可选）'}
    value={value} onChange={e => change(e.target.value)} />
    <button className="icon-btn-30" aria-label={visible ? '隐藏密码' : '显示密码'} onClick={async () => {
      try {
        if (!visible && !value && load) change(await load());
        reveal(!visible);
      } catch (e) { gameError(e); }
    }}>{visible ? <EyeOff /> : <Eye />}</button></div>;
}
