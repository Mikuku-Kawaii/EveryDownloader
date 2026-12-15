import { useEffect, useRef, useState } from 'react';
import { ChevronDown, Link2, Play, Wrench } from 'lucide-react';
import { getViewCache, loadView, viewKey } from '@/utils/viewCache';
import { api } from '@/api/client';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { useAppStore } from '@/store/useAppStore';
import type { StreamParseResult } from '@/types/api';

const STREAM_EXAMPLES = [
  { label: '试用 B站链接', url: 'https://www.bilibili.com/video/BV1GJ411x7h7' },
  { label: '试用 YouTube 4K', url: 'https://www.youtube.com/watch?v=aqz-KE-bpKQ' },
  { label: '试用 Vimeo', url: 'https://vimeo.com/76979871' },
  { label: '试用 Dailymotion', url: 'https://www.dailymotion.com/video/x84sh87' },
];

export function StreamingStage({ active }: { active: boolean }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const pendingStreamUrl = useAppStore((s) => s.pendingStreamUrl);
  const setPendingStreamUrl = useAppStore((s) => s.setPendingStreamUrl);
  const streamFilters = useAppStore((s) => s.stageFilters.streaming);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const engines = useAppStore((s) => s.engines);
  const openSettingsDialog = useAppStore((s) => s.openSettingsDialog);
  const showToast = useAppStore((s) => s.showToast);

  const [urlInput, setUrlInput] = useState('');
  const [parsing, setParsing] = useState(false);
  const [parsed, setParsed] = useState<StreamParseResult | null>(null);
  const [selectedEpisodes, setSelectedEpisodes] = useState<Set<string>>(new Set());
  const [selectedQualityId, setSelectedQualityId] = useState<string>('');
  const [qualityExpanded, setQualityExpanded] = useState(false);
  const [episodeQuery, setEpisodeQuery] = useState('');

  const [optCover, setOptCover] = useState(true);
  const [optSubtitles, setOptSubtitles] = useState(true);
  const [optDanmaku, setOptDanmaku] = useState(true);
  const [optRouteAsmr, setOptRouteAsmr] = useState(false);

  const parseSequence = useRef(0);

  const runParse = async (targetUrl: string, silent = false) => {
    const trimmed = targetUrl.trim();
    if (!trimmed) {
      showToast('请先粘贴 B站、YouTube 或 Bandcamp 链接', 'warn');
      return;
    }
    const seq = ++parseSequence.current;
    const payload = {
      url: trimmed, prefer_codec: streamFilters.codec, prefer_audio: streamFilters.audio,
      proxy_policy: streamFilters.proxyPolicy,
    };
    const key = viewKey('stream', trimmed, payload.prefer_codec, payload.prefer_audio, payload.proxy_policy);
    const cached = getViewCache<StreamParseResult>(key);
    setParsed(cached?.data ?? null);
    setParsing(!cached || cached.stale);
    try {
      const res = await loadView(key, () => api.parseStreaming(payload));
      if (seq !== parseSequence.current) return;
      setParsed(res);
      setEpisodeQuery('');
      setQualityExpanded(false);
      setSelectedEpisodes(new Set(res.episodes.filter((e) => e.default_selected).map((e) => e.id)));
      setOptRouteAsmr(res.is_asmr_hint);
      if (res.is_asmr_hint || res.provider === 'youtube_music') {
        const audioOpt = res.quality_options.find((q) => q.audio_only) ?? res.quality_options[0];
        setSelectedQualityId(audioOpt?.id ?? '');
      } else {
        setSelectedQualityId(res.quality_options[0]?.id ?? '');
      }
      if (!silent) {
        if (res.cookie_hint) showToast(res.cookie_hint, 'warn');
        else showToast('已解析音视频轨道与剧集列表', 'success');
      }
    } catch (err) {
      if (seq === parseSequence.current) showToast(err instanceof Error ? err.message : '流媒体轨道解析失败', 'error');
    } finally {
      if (seq === parseSequence.current) setParsing(false);
    }
  };

  // 仅当由 OmniBar 显式传入链接时才自动解析；首次直接点开流媒体页展示清爽引导空态
  useEffect(() => {
    if (pendingStreamUrl) {
      setUrlInput(pendingStreamUrl);
      setPendingStreamUrl(null);
      void runParse(pendingStreamUrl, true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingStreamUrl]);

  useEffect(() => {
    if (!active) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'k' || e.key.toLowerCase() === 'f')) {
        e.preventDefault();
        inputRef.current?.focus();
        inputRef.current?.select();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active]);

  const toggleEpisode = (id: string) => {
    setSelectedEpisodes((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const episodeTerm = episodeQuery.trim().normalize('NFKC').toLocaleLowerCase();
  const visibleEpisodes = (parsed?.episodes ?? []).filter((ep) =>
    `${ep.index_label} ${ep.title}`.normalize('NFKC').toLocaleLowerCase().includes(episodeTerm));
  const visibleSelected = visibleEpisodes.length > 0 && visibleEpisodes.every((ep) => selectedEpisodes.has(ep.id));
  const toggleAllEpisodes = () => setSelectedEpisodes((previous) => {
    const next = new Set(previous);
    for (const ep of visibleEpisodes) {
      if (visibleSelected) next.delete(ep.id);
      else next.add(ep.id);
    }
    return next;
  });

  const qualities = (parsed?.quality_options ?? []).filter((q) =>
    streamFilters.tracks === '全部轨道' || q.audio_only === (streamFilters.tracks === '仅音频'));
  const activeQuality = qualities.find((q) => q.id === selectedQualityId) ?? qualities[0] ?? null;

  const missingStreamEngine =
    engines.length > 0 &&
    !engines.some((e) => (e.name === 'yt-dlp' || e.name === 'BBDown') && e.installed);

  const handleEnqueue = async () => {
    if (!parsed || !activeQuality) return;
    const pickedEps = parsed.episodes.filter((e) => selectedEpisodes.has(e.id));
    if (parsed.episodes.length > 0 && pickedEps.length === 0) {
      showToast('请至少勾选 1 个分 P 或视频剧集', 'warn');
      return;
    }

    await enqueueTask({
      title: `${parsed.title} [${activeQuality.label}]`,
      category: optRouteAsmr ? 'audio' : 'streaming',
      subtype: optRouteAsmr ? 'asmr' : null,
      provider: parsed.provider,
      engine: parsed.engine,
      engine_badge: parsed.engine_label,
      payload: {
        url: parsed.url,
        episodes: pickedEps.map((e) => e.id),
        quality_id: activeQuality.id,
        est_size_bytes: activeQuality.est_size_bytes,
      },
      options: {
        audio_only: activeQuality.audio_only,
        download_cover: optCover,
        download_subtitles: optSubtitles,
        danmaku_to_ass: optDanmaku,
        route_to_asmr: optRouteAsmr,
        ...(optRouteAsmr && { author: parsed.author }),
        prefer_codec: streamFilters.codec,
        prefer_audio: streamFilters.audio,
      },
    });
  };

  return (
    <section className="stage-view" aria-label="流媒体解析工作台">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <form
          className="stream-url-bar"
          onSubmit={(e) => {
            e.preventDefault();
            void runParse(urlInput);
          }}
        >
          <Link2 style={{ width: 16, height: 16, color: 'var(--ed-text-muted)', flexShrink: 0 }} />
          <input
            ref={inputRef}
            type="url"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            placeholder="粘贴 B站、YouTube Music、YouTube、Vimeo 等平台的作品或歌单链接…"
            aria-label="流媒体链接"
          />
          <span className="badge dot info">{parsed?.engine_label ?? '自动识别引擎'}</span>
          <FilterPopoverButton stage="streaming" label="解析筛选" />
          <button type="submit" className="ml-button primary sm" disabled={parsing}>
            {parsing ? '解析中…' : '解析轨道'}
          </button>
        </form>

        <div className="omni-hints">
          <div className="hint-chips">
            <span>快速填入示例：</span>
            {STREAM_EXAMPLES.map((ex) => (
              <button
                key={ex.label}
                type="button"
                className="hint-chip"
                onClick={() => {
                  setUrlInput(ex.url);
                  void runParse(ex.url, false);
                }}
              >
                {ex.label}
              </button>
            ))}
          </div>
          <span>{parsed?.cookie_hint ?? '支持 BBDown (B站 4K/杜比/弹幕) 与 yt-dlp (1000+ 站点)'}</span>
        </div>
      </div>

      {missingStreamEngine && (
        <div
          className="ed-card"
          style={{
            padding: '10px 14px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            flexWrap: 'wrap',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, color: 'var(--ed-text-secondary)' }}>
            <Wrench style={{ width: 14, height: 14, color: 'var(--ed-status-warning)' }} />
            <span>尚未检测到本地 `yt-dlp` 或 `BBDown`，前往核心引擎池安装后即可拉取 4K/杜比原画与音频流。</span>
          </div>
          <button
            type="button"
            className="ml-button sm"
            onClick={() => openSettingsDialog('engines')}
          >
            打开核心引擎池
          </button>
        </div>
      )}

      {!parsed ? (
        <div className="ed-card empty-state" style={{ padding: '48px 24px' }}>
          <strong style={{ fontSize: 14.5, color: 'var(--ed-text-primary)' }}>
            {parsing ? '正在嗅探视频信息与可用音视频轨道…' : '粘贴任意流媒体链接开始解析'}
          </strong>
          <span style={{ fontSize: 12.5, maxWidth: 460 }}>
            自动识别 B站（支持多 P 合集、大会员 4K/杜比与 ASS 弹幕）、YouTube（原画混流或仅提取音频归档至 ASMR）以及 Bandcamp 等 1000+ 站点。
          </span>
        </div>
      ) : (
        <div key={parsed.url} className="stream-grid view-swap-enter">
          <article className="ed-card" style={{ overflow: 'hidden' }}>
            <div className={`video-preview-hero art-${parsed.cover_theme || 'slate'}`}>
              <CoverImage src={parsed.cover_url} alt={parsed.title} />
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span className="cover-pill">{parsed.platform_tag}</span>
                <span className="cover-pill">{parsed.duration_text || '--:--'}</span>
              </div>
              <div className="play-emblem" aria-hidden="true">
                <Play fill="currentColor" style={{ width: 18, height: 18, marginLeft: 2 }} />
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <span className="cover-pill">{parsed.codec_badge}</span>
                <span className="cover-pill">{parsed.audio_badge}</span>
              </div>
            </div>

            <div style={{ padding: '15px 18px', display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <h2 style={{ fontSize: 15.5, lineHeight: 1.4 }}>{parsed.title}</h2>
                <div style={{ fontSize: 12, color: 'var(--ed-text-secondary)', marginTop: 4 }}>
                  作者: {parsed.author} · {parsed.publish_date} · 归档至{' '}
                  {optRouteAsmr ? 'Audio/ASMR/' : parsed.archive_dir}
                </div>
              </div>

              <div style={{ borderTop: '1px solid var(--ed-border-subtle)', paddingTop: 11 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                  <strong style={{ fontSize: 12.5, color: 'var(--ed-text-secondary)' }}>
                    分 P / 合集列表（已选 {selectedEpisodes.size} / {parsed.episodes.length}）
                  </strong>
                  <button type="button" className="ml-button sm ghost" onClick={toggleAllEpisodes} disabled={!visibleEpisodes.length}>
                    {visibleSelected ? '取消选中当前结果' : '选中当前结果'}
                  </button>
                </div>

                {parsed.episodes.length > 1 && <label className="search-with-label">搜索分集
                  <input type="search" value={episodeQuery} onChange={(e) => setEpisodeQuery(e.target.value)} placeholder="分集标题或编号" />
                </label>}
                <div className="episode-list">
                  {episodeTerm && !visibleEpisodes.length && <span role="status">没有匹配的分集</span>}
                  {visibleEpisodes.map((ep) => (
                    <div key={ep.id} className="episode-row">
                      <label>
                        <input
                          type="checkbox"
                          checked={selectedEpisodes.has(ep.id)}
                          onChange={() => toggleEpisode(ep.id)}
                        />
                        <span className="mono" style={{ color: 'var(--ed-text-muted)' }}>
                          {ep.index_label}
                        </span>
                        <span className="ep-name">{ep.title}</span>
                      </label>
                      <span className="mono" style={{ color: 'var(--ed-text-muted)' }}>
                        {ep.duration_text}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </article>

          <aside className="ed-card" style={{ padding: '16px 18px', display: 'flex', flexDirection: 'column', gap: 16 }}>
            <div>
              <button
                type="button"
                className="quality-collapse-head"
                aria-expanded={qualityExpanded}
                onClick={() => setQualityExpanded((v) => !v)}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                  <strong style={{ fontSize: 13.5 }}>选择输出画质 / 轨道</strong>
                  <span className="badge mono">{qualities.length} 条</span>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                  <span style={{ fontSize: 12, color: 'var(--ed-text-secondary)' }}>
                    {qualityExpanded ? '收起列表' : '展开选择'}
                  </span>
                  <ChevronDown
                    style={{
                      width: 15,
                      height: 15,
                      color: 'var(--ed-text-muted)',
                      transition: 'transform 180ms ease',
                      transform: qualityExpanded ? 'rotate(180deg)' : 'rotate(0deg)',
                    }}
                  />
                </div>
              </button>

              {!qualityExpanded && activeQuality ? (
                <button
                  type="button"
                  className="quality-tile quality-summary-tile"
                  aria-pressed="true"
                  onClick={() => setQualityExpanded(true)}
                >
                  <strong>
                    <span>{activeQuality.label}</span>
                    <span className="mono" style={{ fontSize: 11, fontWeight: 500 }}>
                      {activeQuality.tag || activeQuality.est_size_text || '点击展开更多'}
                    </span>
                  </strong>
                  <small>{activeQuality.desc || 'FFmpeg 自动混流 · 点击展开全部轨道'}</small>
                </button>
              ) : (
                <div className="quality-matrix-scroll view-swap-enter">
                  <div className="quality-matrix" role="group" aria-label="画质规格选择">
                    {!qualities.length && <span role="status">当前条件没有匹配轨道，请在解析筛选中选择其他轨道类型。</span>}
                    {qualities.map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        className="quality-tile"
                        aria-pressed={activeQuality?.id === opt.id}
                        onClick={() => {
                          setSelectedQualityId(opt.id);
                          if (qualities.length > 6) {
                            setQualityExpanded(false);
                          }
                        }}
                      >
                        <strong>
                          <span>{opt.label}</span>
                          <span className="mono" style={{ fontSize: 11, fontWeight: 500 }}>
                            {opt.tag}
                          </span>
                        </strong>
                        <small>{opt.desc}</small>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div style={{ borderTop: '1px solid var(--ed-border-subtle)', paddingTop: 12 }}>
              <strong style={{ fontSize: 13, display: 'block', marginBottom: 6 }}>附属资产与归档</strong>
              <div className="flat-list">
                <label className="flat-row" style={{ cursor: 'pointer' }}>
                  <div className="flat-row-info">
                    <strong>下载封面与元数据</strong>
                    <small>内嵌封面图与标题信息</small>
                  </div>
                  <input type="checkbox" checked={optCover} onChange={(e) => setOptCover(e.target.checked)} />
                </label>
                <label className="flat-row" style={{ cursor: 'pointer' }}>
                  <div className="flat-row-info">
                    <strong>下载多语字幕</strong>
                    <small>优先简中 / 双语 SRT</small>
                  </div>
                  <input
                    type="checkbox"
                    checked={optSubtitles}
                    onChange={(e) => setOptSubtitles(e.target.checked)}
                  />
                </label>
                <label className="flat-row" style={{ cursor: 'pointer' }}>
                  <div className="flat-row-info">
                    <strong>B站弹幕转为 ASS 字幕</strong>
                    <small>适配 PotPlayer / MPV 本地外挂</small>
                  </div>
                  <input
                    type="checkbox"
                    checked={optDanmaku}
                    onChange={(e) => setOptDanmaku(e.target.checked)}
                  />
                </label>
                <label className="flat-row" style={{ cursor: 'pointer' }}>
                  <div className="flat-row-info">
                    <strong>归档至「专辑 · ASMR」目录</strong>
                    <small>用于 YouTube 助眠音频自动分类整理</small>
                  </div>
                  <input
                    type="checkbox"
                    checked={optRouteAsmr}
                    onChange={(e) => setOptRouteAsmr(e.target.checked)}
                  />
                </label>
              </div>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, paddingTop: 4 }}>
              <div>
                <div style={{ fontSize: 11.5, color: 'var(--ed-text-muted)' }}>预估总大小</div>
                <strong className="mono" style={{ fontSize: 13.5 }}>
                  {activeQuality?.est_size_text?.trim() || '按实际轨道计算'}
                </strong>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <button
                  type="button"
                  className="ml-button"
                  disabled={parsing}
                  onClick={() => void runParse(urlInput)}
                >
                  重扫
                </button>
                <button
                  type="button"
                  className="ml-button primary"
                  disabled={parsing || !activeQuality}
                  onClick={() => void handleEnqueue()}
                >
                  加入传输坞
                </button>
              </div>
            </div>
          </aside>
        </div>
      )}
    </section>
  );
}
