import { useCallback, useEffect, useRef, useState } from 'react';
import { Cloud, Plus, RefreshCw, ScanLine } from 'lucide-react';
import { api } from '@/api/client';
import { CloudDirectory } from '@/components/CloudDirectory';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { Presets } from '@/components/BrowseTools';
import { FilterSummary, ListFilters } from '@/components/FilterSummary';
import { filterText } from '@/utils/filterText';
import { SearchPages } from '@/components/SearchPages';
import { RowsSkeleton } from '@/components/Skeleton';
import { Select } from '@/components/ui/Select';
import { Segments } from '@/components/ui/Segments';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { EmptyState } from '@/components/ui/EmptyState';
import { openContextMenu } from '@/components/ui/ContextMenu';
import { useAppStore, type StageFilterValues } from '@/store/useAppStore';
import type { ExtractedCloudLink, StreamEpisode, StreamParseResult, StreamingDiscoverResponse } from '@/types/api';
import { useListOrder } from '@/components/ListOrder';
import { ListSearch, ResultToolbar } from '@/components/ResultToolbar';
import { seconds } from '@/utils/resourceOrder';
import { formatBytes } from '@/utils/format';
import { copyText, mediaLink } from '@/utils/media';
import { quickLocalSniff } from '@/utils/sniff';
import { useViewQuery } from '@/utils/useViewQuery';
import { viewKey } from '@/utils/viewCache';

const modes = { stream: '流媒体轨道解析', cloud: '网盘分享目录解析', discover: '站内流媒体发现' };
const platforms = { bilibili: 'B站', niconico: 'NicoNico', peertube: 'PeerTube' };

function Discover({ active, parse }: { active: boolean; parse: (url: string) => void }) {
  const [source, setSource] = useState<StreamingDiscoverResponse['source']>('bilibili');
  const [input, setInput] = useState('');
  const [q, search] = useState('');
  const [page, setPage] = useState(1);
  const query = useViewQuery(
    viewKey('discover', source, q, page),
    useCallback((refresh) => api.discoverStreaming({ source, q, page, refresh }), [source, q, page]),
    { enabled: active },
  );
  const items = query.data?.items || [];
  const fault = query.error?.message || query.data?.provider_status?.[source]?.message;
  return (
    <div className="stack view-swap-enter">
      <form
        className="line discover-controls"
        onSubmit={(e) => {
          e.preventDefault();
          if (input.trim() === q && page === 1) query.refresh();
          search(input.trim());
          setPage(1);
        }}
      >
        <Segments variant="tabs" ariaLabel="发现来源">
          {(Object.keys(platforms) as Array<keyof typeof platforms>).map((key) => (
            <button
              type="button"
              key={key}
              aria-pressed={source === key}
              onClick={() => {
                setSource(key);
                setPage(1);
              }}
            >
              {platforms[key]}
            </button>
          ))}
        </Segments>
        <ListSearch label="站内关键词" placeholder="输入关键词，留空查看热门" value={input} onChange={setInput} />
        <button type="submit" className="ml-button sm primary">站内搜索</button>
      </form>
      {fault && (
        <InlineAlert level="warn" actions={[{ label: '重试', onClick: query.refresh }]}>
          {fault}
        </InlineAlert>
      )}
      {query.loading && !items.length ? <RowsSkeleton /> : !items.length && <EmptyState title="暂无匹配的视频" />}
      <div className="discovery-grid">
        {items.map((item) => {
          const url = String(item.download_payload.url || mediaLink(item));
          return (
            <button
              key={item.id}
              disabled={!url}
              className="ed-card media-tile"
              onClick={() => parse(url)}
              onContextMenu={(e) =>
                openContextMenu(e, [
                  { label: '解析轨道', disabled: !url, onClick: () => parse(url) },
                  { label: '复制视频链接', disabled: !url, onClick: () => void copyText(url) },
                  { label: '复制标题', onClick: () => void copyText(item.title) },
                ])
              }
            >
              <span className="video-art">
                <CoverImage src={item.cover_url} alt={item.title} kind="stream" withScrim={false} />
              </span>
              <span className="tile-caption">
                <strong className="ellipsis" title={item.title}>{item.title}</strong>
                <span className="line">
                  <small className="grow ellipsis">
                    {item.metadata.artist || item.subtitle || platforms[source]}
                  </small>
                  解析轨道
                </span>
              </span>
            </button>
          );
        })}
      </div>
      <SearchPages page={page} setPage={setPage} count={items.length} loading={query.loading} />
    </div>
  );
}

function TrackPicker({ data, scan }: { data: StreamParseResult; scan: StageFilterValues['streaming'] }) {
  const filters = useAppStore((s) => s.stageFilters.streaming);
  const enqueue = useAppStore((s) => s.enqueueTask);
  const [selected, setSelected] = useState(
    () => new Set(data.episodes.filter((e) => e.default_selected).map((e) => e.id)),
  );
  const [term, search] = useState('');
  const [choice, choose] = useState('');
  const [convertPreset, setConvertPreset] = useState('');
  const [busy, setBusy] = useState(false);
  const [extras, setExtras] = useState({
    download_cover: true,
    download_subtitles: true,
    danmaku_to_ass: false,
    route_to_asmr: data.is_asmr_hint,
  });
  const labels = {
    download_cover: '下载高清封面',
    download_subtitles: '下载多语字幕',
    danmaku_to_ass: 'B站弹幕转 ASS',
    route_to_asmr: '归档至 ASMR 目录',
  };
  const matches = filterText(term);
  const index = new Map(data.episodes.map((ep, i) => [ep.id, i]));
  const order = useListOrder<StreamEpisode>('合集', {
    原始顺序: (ep) => index.get(ep.id), 标题: (ep) => ep.title, 时长: (ep) => seconds(ep.duration_text),
  }, '原始顺序', ['原始顺序', '标题']);
  const visible = data.episodes.filter((ep) => matches(ep.index_label, ep.title)).sort(order.compare);
  const toggle = (ids: string[], all = false) => {
    const next = new Set(selected);
    for (const id of ids) {
      if (!all && next.has(id)) next.delete(id);
      else next.add(id);
    }
    setSelected(next);
  };
  const options = data.quality_options.filter(
    (o) => filters.tracks === '全部轨道' || o.audio_only === (filters.tracks === '仅音频'),
  );
  const quality = options.find((o) => o.id === choice) || options[0];
  const count = data.episodes.length ? selected.size : 1;
  const total = quality?.est_size_bytes ? quality.est_size_bytes * count : null;
  async function submit() {
    if (!quality || !count) return;
    setBusy(true);
    await enqueue({
      title: data.title + ' [' + quality.label + ']',
      provider: data.provider,
      engine: data.engine,
      engine_badge: data.engine_label,
      category: extras.route_to_asmr ? 'audio' : 'streaming',
      subtype: extras.route_to_asmr ? 'asmr' : null,
      payload: {
        url: data.url,
        episodes: data.episodes.filter((ep) => selected.has(ep.id)).map((ep) => ep.id),
        quality_id: quality.id,
        est_size_bytes: total,
      },
      options: {
        ...extras,
        audio_only: quality.audio_only,
        author: data.author,
        prefer_codec: scan.codec,
        prefer_audio: scan.audio,
        proxy_policy: scan.proxyPolicy,
        danmaku_to_ass: data.provider === 'bilibili' && extras.danmaku_to_ass,
        ...(convertPreset && !quality.audio_only ? { convert_preset: convertPreset } : {}),
      },
    });
    setBusy(false);
  }
  return (
    <div className="stream-grid view-swap-enter">
      <div className="ed-card stream-preview">
        <div className="video-art">
          <CoverImage src={data.cover_url} alt={data.title} kind="stream" withScrim={false} />
          <span className="overlay-label">{[data.codec_badge, data.audio_badge].filter(Boolean).join(' · ')}</span>
          <span className="overlay-label bottom">{data.duration_text}</span>
        </div>
        <div className="list-entry stack-xs">
          <h2>{data.title}</h2>
          <small>{[data.author, data.publish_date, data.archive_dir].filter(Boolean).join('　·　')}</small>
        </div>
        {!!data.episodes.length && (
          <div className="list-entry stack-sm">
            <ResultToolbar
              heading={<>
                <h3>合集分集</h3>
                <small className="browse-count">已选 {count}/{data.episodes.length}</small>
              </>}
              actions={order.controls}
            >
              <ListSearch label="搜索分集" value={term} onChange={search} />
              <div className="browse-quick">
                <button className="ml-button sm ghost" disabled={!visible.length}
                  onClick={() => toggle(visible.map((ep) => ep.id), true)}>全选</button>
                <button className="ml-button sm ghost" disabled={!visible.length}
                  onClick={() => toggle(visible.map((ep) => ep.id))}>反选</button>
              </div>
            </ResultToolbar>
            <ListFilters matched={visible.length} hiddenSelected={selected.size - visible.filter((ep) => selected.has(ep.id)).length}
              fields={[['关键词', term, () => search('')]]} />
            <div className="episode-list">
              {visible.map((ep) => (
                <label className="line" key={ep.id}>
                  <input type="checkbox" checked={selected.has(ep.id)} onChange={() => toggle([ep.id])} />
                  <small className="ellipsis" title={ep.index_label}>{ep.index_label}</small>
                  <span className="grow ellipsis" title={ep.title}>
                    {ep.title}
                  </span>
                  <small className="numeric">{ep.duration_text}</small>
                </label>
              ))}
            </div>
          </div>
        )}
      </div>
      <div className="ed-card stream-spec">
        <div className="stack">
          <div className="line">
            <h2 className="grow">画质与音轨</h2>
            <small>按单集估算</small>
          </div>
          <div className="quality-grid">
            {options.map((o) => (
              <label key={o.id} className="choice">
                <span className="stack-sm grow">
                  <strong>{o.label}</strong>
                  <small>{o.desc}</small>
                  <small>{o.est_size_text} / 集</small>
                </span>
                <input type="radio" name="quality" checked={o.id === quality?.id} onChange={() => choose(o.id)} />
              </label>
            ))}
          </div>
          {!quality && <InlineAlert level="warn">没有符合偏好的轨道，请调整解析筛选。</InlineAlert>}
          {quality && !quality.audio_only && (
            <div className="ml-field">
              <label htmlFor="sniffer-convert-preset">输出兼容模式（AE / PR 剪辑适配）</label>
              <Select
                id="sniffer-convert-preset"
                ariaLabel="输出兼容模式"
                value={convertPreset}
                onChange={setConvertPreset}
                options={[
                  { value: '', label: '原始最佳格式（不额外转码）' },
                  { value: 'ae_mp4', label: 'AE / PR 剪辑兼容 MP4 (H.264 + AAC + CFR)' },
                  { value: 'ae_prores', label: 'AE / PR 中间帧 MOV (ProRes 422 LT)' },
                  { value: 'smart_mp4', label: '极速智能兼容 MP4（优先零损拷贝）' },
                ]}
              />
            </div>
          )}
          <h3 className="panel-heading">附属文件与归档</h3>
          <div>
            {(Object.keys(labels) as Array<keyof typeof labels>)
              .filter((key) => key !== 'danmaku_to_ass' || data.provider === 'bilibili')
              .map((key) => (
                <label className="switch-line" key={key}>
                  {labels[key]}
                  <input
                    type="checkbox"
                    role="switch"
                    checked={extras[key]}
                    onChange={(e) => setExtras({ ...extras, [key]: e.target.checked })}
                  />
                </label>
              ))}
          </div>
          {data.cookie_hint && (
            <InlineAlert
              actions={[
                { label: '配置 Cookie', onClick: () => useAppStore.getState().openSettings('integrations') },
              ]}
            >
              {data.cookie_hint}
            </InlineAlert>
          )}
        </div>
        <footer className="stack">
          <div className="line">
            <span className="grow">已选 {count} 集 · 预估总计</span>
            <h2 className="numeric">{formatBytes(total)}</h2>
          </div>
          <button className="ml-button primary" disabled={!quality || !count || busy} onClick={submit}>
            <Plus />
            加入队列
          </button>
        </footer>
      </div>
    </div>
  );
}

export function LinkSnifferStage({ active = true }: { active?: boolean }) {
  const pendingStream = useAppStore((s) => s.pendingStreamUrl);
  const pendingCloud = useAppStore((s) => s.pendingCloudShare);
  const filters = useAppStore((s) => s.stageFilters.streaming);
  const [mode, setMode] = useState<keyof typeof modes>('stream');
  const [text, setText] = useState('');
  const [links, setLinks] = useState<ExtractedCloudLink[]>([]);
  const [parsed, setParsed] = useState<StreamParseResult>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const sequence = useRef(0);
  const [scanOptions, setScanOptions] = useState(filters);
  const local = quickLocalSniff(text);
  const parse = useCallback(
    async (raw: string, refresh = false) => {
      const local = quickLocalSniff(raw);
      const url = local?.normalized_url || raw.match(/https?:\/\/[^\s，。！）】]+/i)?.[0] || raw.trim();
      if (!url) return;
      const ticket = ++sequence.current;
      setMode('stream');
      setScanOptions(filters);
      setBusy(true);
      setText(raw);
      setError('');
      setParsed(undefined);
      try {
        const data = await api.parseStreaming({
          url,
          refresh,
          prefer_codec: filters.codec,
          prefer_audio: filters.audio,
          proxy_policy: filters.proxyPolicy,
        });
        if (ticket === sequence.current) setParsed(data);
      } catch (e) {
        if (ticket === sequence.current) setError(e instanceof Error ? e.message : '轨道解析失败');
      } finally {
        if (ticket === sequence.current) setBusy(false);
      }
    },
    [filters],
  );
  useEffect(() => {
    if (!active) return;
    const state = useAppStore.getState();
    if (pendingStream && state.pendingStreamUrl === pendingStream) {
      state.setPendingStreamUrl(null);
      void parse(pendingStream);
    } else if (pendingCloud) {
      setMode('cloud');
      setText(pendingCloud.url);
      setLinks([]);
    }
  }, [active, pendingStream, pendingCloud, parse]);
  useEffect(() => {
    setLinks([]);
    if (!active || !text.trim() || mode === 'discover') return;
    let disposed = false;
    const timer = window.setTimeout(() => {
      void api
        .extractCloudLinks(text)
        .then(({ links }) => {
          if (!disposed) setLinks(links);
        })
        .catch(() => {});
    }, 220);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
    };
  }, [active, text, mode]);
  const cloud = mode === 'cloud';
  const hasCloud = links.length > 0 || local?.kind === 'cloud';
  return (
    <section className="workbench">
      <div className="stage-toolbar">
        <Segments variant="tabs" ariaLabel="解析模式">
          {(Object.keys(modes) as Array<keyof typeof modes>).map((name) => (
            <button key={name} aria-pressed={name === mode} onClick={() => setMode(name)}>
              {modes[name]}
            </button>
          ))}
        </Segments>
        <small className="push">支持分享文案、多行链接与裸 BV 号</small>
      </div>
      <div className="work-body stack">
        {mode === 'discover' ? (
          <Discover active={active} parse={parse} />
        ) : (
          <>
            <div className="line parser-input">
              <textarea
                className="grow"
                aria-label={cloud ? '网盘分享文案' : '流媒体链接'}
                rows={2}
                placeholder={
                  cloud ? '粘贴网盘分享链接、提取码或整段分享文案' : '粘贴视频、歌单、BV 号或网盘分享文案'
                }
                value={text}
                onChange={(e) => {
                  ++sequence.current;
                  setText(e.target.value);
                  setLinks([]);
                  setBusy(false);
                  setParsed(undefined);
                  setError('');
                }}
              />
              {!cloud && (
                <div className="line wrap parser-tools">
                  <span className="badge dot success">
                    {parsed?.engine_label || local?.engine_badge || '自动识别'}
                  </span>
                  <div className="browse-filters">
                    <div className="browse-quick"><FilterPopoverButton stage="streaming" label="解析筛选" /></div>
                    <div className="browse-presets"><Presets stage="streaming" /></div>
                  </div>
                  <div className="actions push">
                    <button className="ml-button sm" disabled={busy || !text.trim()} onClick={() => void parse(text, true)}>
                      <RefreshCw />
                      跳过缓存重扫
                    </button>
                    <button className="ml-button sm primary" disabled={busy || !text.trim()} onClick={() => void parse(text)}>
                      <ScanLine />
                      解析轨道
                    </button>
                  </div>
                </div>
              )}
            </div>
            {!cloud && <FilterSummary stage="streaming" />}
            {cloud ? (
              <div className="view-swap-enter" key="cloud-dir">
                <CloudDirectory
                  key={text}
                  active={active && (!pendingCloud || text === pendingCloud.url)}
                  text={text}
                  links={links}
                />
              </div>
            ) : (
              <>
                {hasCloud && parsed && (
                  <div className="line">
                    <small>另有 {links.length || 1} 条网盘分享链接</small>
                    <button className="ml-button sm" onClick={() => setMode('cloud')}>切换到网盘解析</button>
                  </div>
                )}
                {error && (
                  <InlineAlert level="danger" actions={[{ label: '重试', onClick: () => void parse(text, true) }]}>
                    {error}
                  </InlineAlert>
                )}
                {busy ? (
                  <RowsSkeleton />
                ) : parsed ? (
                  <>
                    {(scanOptions.codec !== filters.codec ||
                      scanOptions.audio !== filters.audio ||
                      scanOptions.proxyPolicy !== filters.proxyPolicy) && (
                      <InlineAlert actions={[{ label: '重新解析', onClick: () => void parse(text, true) }]}>
                        轨道偏好已更新，请重新解析以使用新偏好。
                      </InlineAlert>
                    )}
                    <TrackPicker data={parsed} scan={scanOptions} />
                  </>
                ) : (
                  <EmptyState
                    icon={Cloud}
                    title={hasCloud ? '已识别网盘分享链接' : '粘贴链接，查看可下载的轨道'}
                    description={
                      error ||
                      (hasCloud
                        ? `已识别 ${links.length || 1} 条分享链接，可切换到网盘目录解析并提取文件。`
                        : '支持 B站、YouTube、NicoNico、SoundCloud 等平台。也可以从站内发现选择视频。')
                    }
                    action={
                      hasCloud
                        ? { label: '切换到网盘解析', onClick: () => setMode('cloud') }
                        : error
                          ? { label: '重试', onClick: () => void parse(text, true) }
                          : { label: '站内流媒体发现', onClick: () => setMode('discover') }
                    }
                  />
                )}
              </>
            )}
          </>
        )}
      </div>
    </section>
  );
}
