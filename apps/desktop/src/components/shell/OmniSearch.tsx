import { useEffect, useRef, useState } from 'react';
import { Search, X } from 'lucide-react';
import { useAppStore, type SearchableStage } from '@/store/useAppStore';
import { looksLikeLink, openSniffResult, quickLocalSniff, sniffLink } from '@/utils/sniff';
import { SniffActions } from './SniffActions';

const placeholders: Record<SearchableStage, string> = {
  home: '搜索动画、影视、音乐和公开资源，或粘贴链接',
  anime: '搜索番剧、字幕组，或粘贴链接',
  movie: '搜索片名、IMDb 编号，或粘贴链接',
  audio: '搜索曲名、艺人、专辑，或粘贴链接',
  asmr: '搜索音声、创作者，或粘贴作品链接、RJ 号',
  podcasts: '搜索播客、有声书，或粘贴链接',
  archives: '搜索公开资源，或粘贴网盘分享文案',
  games: '搜索游戏名、别名，或粘贴作品页链接',
};

const scopeNames: Record<SearchableStage, string> = {
  home: '全站', anime: '动画', movie: '影视', audio: '音乐', asmr: '音声', podcasts: '播客', archives: '公开库',
  games: '游戏',
};

export function OmniSearch() {
  const active = useAppStore((s) => s.activeStage);
  const branch = useAppStore((s) => s.audioBranch);
  const scope: SearchableStage = active === 'audio' && branch !== 'albums' ? branch
    : active === 'anime' || active === 'audio' || active === 'movie' || active === 'archives' || active === 'games' ? active : 'home';
  const scratchMode = active === 'transfers' || active === 'settings' || active === 'sniffer' || active === 'converter';
  const [scratch, setScratch] = useState('');
  const stageValue = useAppStore((s) => s.stageInputs[scope]);
  const value = scratchMode ? scratch : stageValue;
  const japaneseCatalog = useAppStore((s) =>
    s.stageFilters.asmr.source === 'japanese_asmr' && s.stageFilters.asmr.lrcOnly === '全部作品',
  );
  // 在指定来源内检索 RJ 号，避免误开 asmr.one 文件树。
  const gamePage = scope === 'games' && /^(?:https?:\/\/)?(?:www\.)?(?:touchgal\.pro|galgames\.vip)\//i.test(value.trim());
  const isLink = !gamePage && looksLikeLink(value) && !(scope === 'asmr' && japaneseCatalog && /^RJ\d+$/i.test(value.trim()));
  const input = useRef<HTMLInputElement>(null);
  const setStageInput = useAppStore((s) => s.setStageInput);
  const submit = useAppStore((s) => s.submitStageSearch);
  const result = useAppStore((s) => s.sniffResult);
  const setResult = useAppStore((s) => s.setSniffResult);
  const navigate = useAppStore((s) => s.setActiveStage);
  const [focused, setFocused] = useState(false);
  const [choicesDismissed, setChoicesDismissed] = useState(false);
  const [composing, setComposing] = useState(false);
  const ticket = useRef(0);

  useEffect(() => {
    setScratch('');
    setChoicesDismissed(false);
  }, [active, branch]);

  useEffect(() => {
    const current = ++ticket.current;
    setResult(null);
    if (!focused || composing || !isLink) return;
    setResult(quickLocalSniff(value));
    const timer = window.setTimeout(async () => {
      const sniff = await sniffLink(value);
      if (ticket.current === current) setResult(sniff);
    }, 200);
    return () => { ++ticket.current; window.clearTimeout(timer); };
  }, [active, value, scope, focused, composing, isLink, setResult]);

  const setValue = (text: string) => {
    setChoicesDismissed(false);
    if (scratchMode) {
      setScratch(text);
      setResult(null);
    } else setStageInput(scope, text);
  };
  const dismiss = () => {
    ++ticket.current;
    setChoicesDismissed(false);
    setValue('');
    input.current?.focus();
  };
  const finishSubmit = () => {
    ++ticket.current;
    setFocused(false);
    setChoicesDismissed(true);
    setResult(null);
    input.current?.blur();
    if (document.activeElement instanceof HTMLElement && input.current?.form?.contains(document.activeElement)) {
      document.activeElement.blur();
    }
  };
  const search = (global = false) => {
    const target = global && !gamePage ? 'home' : scope;
    finishSubmit();
    submit(target, gamePage ? value.trim().split(/[?#]/)[0] : value);
    if (target === 'home') navigate('home');
  };

  return <form role="search" className="omni-search" onFocus={() => setFocused(true)}
    onMouseDown={(event) => {
      const target = event.target as HTMLElement;
      if (target.closest('button, input, .sniff-popup')) return;
      event.preventDefault();
      input.current?.focus();
    }}
    onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setFocused(false); }}
    onKeyDown={(e) => {
      if (e.key !== 'Escape' || e.nativeEvent.isComposing) return;
      e.preventDefault();
      ++ticket.current;
      if (result) { setResult(null); input.current?.focus(); }
      else finishSubmit();
    }}
    onSubmit={async (event) => {
      event.preventDefault();
      if (composing) return;
      const current = ++ticket.current;
      const sniff = result ?? (isLink ? await sniffLink(value) : null);
      if (ticket.current !== current) return;
      if (sniff) {
        finishSubmit();
        setValue('');
        openSniffResult(sniff, value);
      } else search();
    }}>
    <Search size={16} aria-hidden />
    <input id="omni-search" aria-label="全局搜索或粘贴链接" autoComplete="off"
      spellCheck={false} ref={input} value={value} placeholder={placeholders[scope]}
      onFocus={() => setChoicesDismissed(false)}
      onMouseDown={() => setChoicesDismissed(false)}
      onCompositionStart={() => setComposing(true)} onCompositionEnd={() => setComposing(false)}
      onChange={(event) => setValue(event.target.value)}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && !e.nativeEvent.isComposing) {
          e.preventDefault();
          e.stopPropagation();
          ++ticket.current;
          setChoicesDismissed(true);
          if (result) {
            setResult(null);
          } else {
            finishSubmit();
          }
          return;
        }
        if (e.key === 'Enter' && e.ctrlKey && !e.nativeEvent.isComposing && !result) {
          e.preventDefault();
          search(true);
        }
      }} />
    {value && <button type="button" className="icon-btn-30" aria-label="清空搜索" onClick={() => {
      dismiss();
      if (!scratchMode) submit(scope, '');
    }}><X /></button>}
    <span className="omni-scope">{scopeNames[scope]}</span>
    {focused && result && <div className="sniff-popup" role="region" aria-label="链接操作">
      <header><strong>{result.title}</strong><span className="badge info">{result.engine_badge}</span></header>
      <SniffActions result={result} text={value} dismiss={dismiss} />
    </div>}
    {focused && scope !== 'home' && !choicesDismissed && value.trim() && !result && !isLink && !composing &&
      <div className="sniff-popup search-choices">
        <button type="submit">在本页搜索<kbd>Enter</kbd></button>
        <button type="button" onClick={() => search(true)}>在首页融合搜索<kbd>Ctrl+Enter</kbd></button>
      </div>}
  </form>;
}
