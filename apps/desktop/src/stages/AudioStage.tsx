import { useMemo, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { MediaCardGridSkeleton } from '@/components/Skeleton';
import { SearchPages } from '@/components/SearchPages';
import { useAppStore } from '@/store/useAppStore';
import type { MediaItem } from '@/types/api';
import { MUSIC_SOURCES, SOURCE_NAMES, sourceFailure, useMediaSearch } from '@/utils/useMediaSearch';

const ASMR_SOURCES = [
  { key: 'all', label: '全部' },
  { key: 'asmr_one', label: 'asmr.one' },
  { key: 'lrc_only', label: '仅带 LRC' },
  { key: 'youtube', label: 'YouTube' },
  { key: 'youtube_channels', label: '创作者频道' },
  { key: 'podcasts', label: '播客' },
];

function matchesDuration(text: string | null | undefined, range: string) {
  if (range === '不限时长') return true;
  if (!text || !/^\d+:\d{2}(:\d{2})?$/.test(text)) return false;
  const seconds = text.split(':').reduce((sum, part) => sum * 60 + Number(part), 0);
  if (range === '不足 30 分钟') return seconds < 1800;
  if (range === '30–60 分钟') return seconds >= 1800 && seconds < 3600;
  return seconds >= 3600;
}

function actionLabel(item: MediaItem): string {
  if (item.subtype === 'single') {
    if (item.metadata.access_mode === 'account_download') return '账号下载';
    if (item.metadata.access_mode === 'preview') return '去官网试听';
    if (item.metadata.access_mode === 'platform') return '打开歌曲';
    return item.preferred_engine === 'ytdlp' ? '提取音频' : '下载单曲';
  }
  if (item.subtype === 'asmr') {
    return item.provider === 'asmr_one' ? '过滤文件树' : item.preferred_engine === 'http_tree' ? '下载音频' : '提取音频';
  }
  switch (item.preferred_engine) {
    case 'http_tree':
      return '直链批量下';
    case 'slskd':
      return 'P2P 拉取';
    case 'ytdlp':
      return '提取专辑';
    default:
      return '下载并打标签';
  }
}

function engineBadgeFor(engine: MediaItem['preferred_engine']): string {
  switch (engine) {
    case 'http_tree':
      return 'HTTP · 文件树';
    case 'slskd':
      return 'slskd · P2P';
    case 'ytdlp':
      return 'yt-dlp · Audio';
    case 'qbit':
      return 'qBittorrent · Audio';
    default:
      return 'aria2c · Audio';
  }
}

export function AudioStage({ active }: { active: boolean }) {
  const audioBranch = useAppStore((s) => s.audioBranch);
  const setAudioBranch = useAppStore((s) => s.setAudioBranch);
  const searchStage = audioBranch === 'asmr' ? 'asmr' : 'audio';
  const submittedQuery = useAppStore((s) => s.stageSubmittedQueries[searchStage]);
  const searchNonce = useAppStore((s) => s.stageSearchNonces[searchStage]);
  const audioFilters = useAppStore((s) => s.stageFilters.audio);
  const asmrFilters = useAppStore((s) => s.stageFilters.asmr);
  const settings = useAppStore((s) => s.settings);
  const openAsmrDialog = useAppStore((s) => s.openAsmrDialog);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const showToast = useAppStore((s) => s.showToast);
  const systemOpen = useAppStore((s) => s.systemOpen);
  const openSettings = useAppStore((s) => s.openSettingsDialog);

  const online = useAppStore((s) => s.backendOnline);
  const [asmrSource, setAsmrSource] = useState('all');
  const isAsmr = audioBranch === 'asmr';
  const provider = isAsmr ? (asmrSource === 'lrc_only' ? 'asmr_one' : asmrSource) : audioFilters.source;
  const subtype = isAsmr ? 'asmr' : audioFilters.kind;
  const hasLrc = isAsmr && (asmrSource === 'lrc_only' || asmrFilters.lrcOnly === '仅看带 LRC / VTT 字幕');
  const quality = !isAsmr && audioFilters.audioQuality !== '全部音质' ? audioFilters.audioQuality : undefined;
  const genre = !isAsmr && audioFilters.genre !== '全部风格' ? audioFilters.genre : undefined;
  const sort = isAsmr ? asmrFilters.sort : audioFilters.sort;
  const searchParams = useMemo(() => ({
    category: 'audio', subtype, q: submittedQuery, quality, genre, has_lrc_only: hasLrc || undefined, sort,
  }), [subtype, submittedQuery, quality, genre, hasLrc, sort]);
  const allAlbums = [...MUSIC_SOURCES, ...(settings.slskd_api_key.trim() ? ['slskd'] : [])];
  const asmrSources = hasLrc ? 'asmr_one' : 'asmr_one,youtube_channels,podcasts,youtube';
  const sourcesToQuery = provider === 'all' ? (isAsmr ? asmrSources : allAlbums.join(',')) :
    provider === 'youtube' && !hasLrc ? 'youtube_channels,youtube' : provider;
  const query = useMediaSearch(searchParams, sourcesToQuery, { enabled: active && online, retryKey: searchNonce });
  const pageItems = query.data?.items ?? [];
  const items = isAsmr ? pageItems.filter((item) => matchesDuration(item.metadata.duration_text, asmrFilters.duration)) : pageItems;
  const loading = query.loading;
  const sourceStatus = query.data?.provider_status[provider];
  const sourceError = query.error?.message || (sourceStatus?.ok === false ? sourceStatus.message : null);
  const youtubeError = query.data?.provider_status.youtube?.message;

  const handleDownloadAction = async (item: MediaItem) => {
    if (item.metadata.access_mode === 'platform' || item.metadata.access_mode === 'preview') {
      if (typeof item.metadata.source_url === 'string') await systemOpen('url', item.metadata.source_url);
      return;
    }
    if (item.subtype === 'asmr' && item.provider === 'asmr_one') {
      const workId = String(item.metadata.rj_code || item.download_payload.work_id || item.id);
      openAsmrDialog(workId, item.title);
      return;
    }

    const engine = item.download_payload.magnet || item.download_payload.torrent_url ? settings.bt_engine : item.preferred_engine;
    await enqueueTask({
      title: item.title,
      category: 'audio',
      subtype: item.subtype ?? 'album',
      provider: item.provider,
      engine,
      engine_badge: engineBadgeFor(engine),
      payload: item.download_payload,
      options: {
        audio_only: true,
        auto_tag: true,
        artist: item.metadata.artist,
        ...(item.subtype === 'asmr' && engine === 'ytdlp' && { route_to_asmr: true, author: item.metadata.artist }),
      },
    });
  };

  const copyVideoUrl = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url);
      showToast('已复制 YouTube 原视频链接', 'success');
    } catch {
      showToast('无法写入剪贴板，请检查剪贴板权限', 'warn');
    }
  };


  return (
    <section className="stage-view" aria-label="专辑音频与下属 ASMR 舞台">
      <div className="section-bar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <div className="segmented-group" role="group" aria-label="音频子频道">
            <button
              type="button"
              className="pill-btn"
              aria-pressed={!isAsmr}
              onClick={() => setAudioBranch('albums')}
            >
              音乐 / 专辑 / OST
            </button>
            <button
              type="button"
              className="pill-btn"
              aria-pressed={isAsmr}
              onClick={() => setAudioBranch('asmr')}
            >
              下属 · ASMR 音声
            </button>
          </div>
          <span style={{ fontSize: 12.5, color: 'var(--ed-text-muted)' }}>
            {isAsmr
              ? 'asmr.one · YouTube 创作者与关键词 · 播客'
              : '单曲、无损专辑与游戏原声'}
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          {isAsmr && <div className="inline-switch" role="group" aria-label="ASMR 来源筛选">
            {ASMR_SOURCES.map((p) => (
              <button
                key={p.key}
                type="button"
                className="pill-btn"
                aria-pressed={asmrSource === p.key}
                onClick={() => setAsmrSource(p.key)}
              >
                {p.label}
              </button>
            ))}
          </div>}
          {!isAsmr && <button type="button" className="ml-button sm" onClick={() => openSettings('integrations')}>音乐账号</button>}
          <button
            type="button"
            className="ml-button sm"
            disabled={loading}
            title="穿透缓存重新拉取专辑与封面"
            onClick={query.refresh}
          >
            <RefreshCw className={loading ? 'spin' : ''} />
            <span>{loading ? '刷新中' : '刷新'}</span>
          </button>
          <FilterPopoverButton stage={isAsmr ? 'asmr' : 'audio'} />
        </div>
      </div>

      {youtubeError && items.length > 0 && <span role="status">YouTube · {youtubeError}</span>}
      {loading && items.length === 0 ? (
        <MediaCardGridSkeleton wide={isAsmr} count={isAsmr ? 6 : 8} />
      ) : items.length === 0 ? (
        <div className="ed-card empty-state" role="status">
          <span style={{ fontSize: 13 }}>{pageItems.length ? '本页没有符合时长的作品，可翻页或调整时长。' :
            sourceError || sourceFailure(query.data) || (query.page > 1 && '本页没有更多音频') ||
            (provider === 'youtube' && hasLrc ? '关闭仅看字幕筛选，可查看 YouTube 视频' : '未找到匹配的音频作品，请尝试更换搜索词')}</span>
        </div>
      ) : !isAsmr ? (
        <div key="albums-grid" className="album-grid view-swap-enter">
          {items.map((item) => {
            const themeClass = `art-${item.cover_theme || 'stone'}`;
            const topBadge = item.quality_tags[0] || '音频';
            return (
              /* 专辑卡取消整卡误触下单，仅通过下方显式按钮触发下载 */
              <article key={item.id} className="ed-card card-item stack">
                <div className={`art-cover ${themeClass}`}>
                  <CoverImage src={item.cover_url} alt={item.title} />
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6 }}>
                    <span className="cover-pill">{SOURCE_NAMES[item.provider] || item.provider}</span>
                    <span className="cover-pill">{topBadge}</span>
                  </div>
                  <div className="cover-word">{item.cover_word || 'AUDIO'}</div>
                </div>
                <div className="card-content">
                  <strong className="card-title-clamp" title={item.title}>
                    {item.title}
                  </strong>
                  <span className="card-sub-clamp" title={item.subtitle || ''}>
                    {item.subtitle || item.metadata.artist || '自动补全 ID3/Vorbis 标签与封面'}
                  </span>
                  <div className="card-foot">
                    <span className="mono">{item.metadata.duration_text || item.size_text || '待解析'}</span>
                    {item.metadata.source_url && item.metadata.access_mode !== 'platform' && item.metadata.access_mode !== 'preview' && (
                      <button type="button" className="ml-button sm" aria-label={`在官网打开${item.title}`}
                        onClick={() => void systemOpen('url', item.metadata.source_url!)}>官网</button>
                    )}
                    <button
                      type="button"
                      className="ml-button soft sm"
                      disabled={!Object.values(item.download_payload).some(Boolean) && !item.metadata.source_url}
                      onClick={() => void handleDownloadAction(item)}
                    >
                      {actionLabel(item)}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <div key="asmr-grid" className="asmr-grid view-swap-enter">
          {items.map((item) => {
            const themeClass = `art-${item.cover_theme || 'plum'}`;
            const rj = item.metadata.rj_code || SOURCE_NAMES[item.provider] || item.provider;
            const formatsText =
              item.metadata.formats && item.metadata.formats.length > 0
                ? item.metadata.formats.join(' · ')
                : item.size_text || '多轨道';
            const isTreeWork = item.provider === 'asmr_one';
            const videoUrl = item.preferred_engine === 'ytdlp' && typeof item.download_payload.url === 'string'
              ? item.download_payload.url : null;
            return (
              <article
                key={item.id}
                className={`ed-card ${isTreeWork ? 'selectable' : 'card-item'}`}
                onClick={isTreeWork ? () => void handleDownloadAction(item) : undefined}
              >
                <div className={`art-cover wide ${themeClass}`}>
                  <CoverImage src={item.cover_url} alt={item.title} />
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                    <span className="cover-pill">{rj}</span>
                    {item.metadata.has_lrc ? (
                      <span className="badge dot success">含 LRC 字幕</span>
                    ) : (
                      <span className="cover-pill">{item.provider === 'podcasts' ? '音频直链' : '仅提取音频'}</span>
                    )}
                  </div>
                  <div className="cover-word">{item.cover_word || 'ASMR'}</div>
                </div>
                <div className="card-content">
                  <strong className="card-title-clamp" title={item.title}>
                    {item.title}
                  </strong>
                  <span className="card-sub-clamp">
                    {item.subtitle ||
                      `${item.metadata.circle || ''}${item.metadata.cv_list?.length ? ` · CV: ${item.metadata.cv_list.join(' / ')}` : ''}${item.metadata.duration_text ? ` · ${item.metadata.duration_text}` : ''}`}
                  </span>
                  <div className="card-foot">
                    {videoUrl ? (
                      <button type="button" className="ml-button sm ghost" title={videoUrl}
                        aria-label={`复制《${item.title}》的原视频链接`} onClick={() => void copyVideoUrl(videoUrl)}>
                        复制原链接
                      </button>
                    ) : <span className="mono">{formatsText}</span>}
                    <button
                      type="button"
                      className="ml-button soft sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleDownloadAction(item);
                      }}
                    >
                      {actionLabel(item)}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
      <SearchPages {...query} count={pageItems.length} />
    </section>
  );
}
