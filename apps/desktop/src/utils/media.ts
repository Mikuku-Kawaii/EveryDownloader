import { useAppStore } from '@/store/useAppStore';
import type { MediaItem, MovieMeta, SubtitleItem } from '@/types/api';

export async function copyText(text: string) {
  const { showToast } = useAppStore.getState();
  try {
    await navigator.clipboard.writeText(text);
    showToast('已复制到剪贴板', 'success');
  } catch {
    showToast('无法写入剪贴板，请检查系统权限', 'warn');
  }
}

export function mediaLink(item: MediaItem) {
  const { magnet, torrent_url, url } = item.download_payload;
  return String(magnet || torrent_url || item.metadata.source_url || url || '');
}

function hasDownloadPayload(payload: Record<string, unknown> | null | undefined): boolean {
  if (!payload) return false;
  return Object.values(payload).some((value) => {
    if (Array.isArray(value)) return value.length > 0;
    return value !== null && value !== undefined && value !== '' && value !== false;
  });
}

export function isDownloadableMedia(item: MediaItem): boolean {
  if (item.provider === 'asmr_one') return true;
  const mode = item.metadata.access_mode;
  if (mode === 'platform' || mode === 'preview') return false;
  return hasDownloadPayload(item.download_payload);
}

export function accessLabel(item: MediaItem): string {
  if (item.provider === 'asmr_one') return '选择音轨';
  const mode = item.metadata.access_mode;
  if (mode === 'account_download') return '账号下载';
  if (mode === 'preview') return '去官网试听';
  if (mode === 'platform') return '打开原页';
  if (isDownloadableMedia(item)) return '可直下';
  return '打开原页';
}

export function findDownloadableAudio(item: MediaItem): void {
  const artist = String(item.metadata.artist || item.subtitle || '').trim();
  const title = item.title.trim();
  const query =
    artist && !title.toLocaleLowerCase().includes(artist.toLocaleLowerCase())
      ? `${title} ${artist}`.trim()
      : title;
  const state = useAppStore.getState();
  state.setAudioBranch('albums');
  state.setStageFilter('audio', {
    ...state.stageFilters.audio,
    source: 'all',
    downloadableOnly: '仅看可下载',
  });
  state.submitStageSearch('audio', query);
  state.setActiveStage('audio');
}

export function openShare(url: string, passcode?: string) {
  const state = useAppStore.getState();
  state.setPendingCloudShare({ url, passcode });
  state.setActiveStage('sniffer');
}

/** 旧服务只有直链和人工验证标志，显式标注为外链的项目始终排除。 */
export function canAttach(sub: SubtitleItem) {
  return sub.direct_download !== false && !sub.requires_manual_verify && !!sub.download_url;
}

/** 行内下载和融合搜索共用任务构造逻辑。外链来源没有可提交的下载载荷。 */
export function downloadMedia(item: MediaItem, subtitle?: SubtitleItem | null, movie?: MovieMeta, title?: string) {
  const state = useAppStore.getState();
  const { metadata, download_payload: payload, category, provider, subtype } = item;
  if (provider === 'asmr_one') {
    state.openAsmrDrawer(String(metadata.rj_code || payload.work_id || item.id));
    return;
  }
  if (metadata.access_mode === 'platform' || metadata.access_mode === 'preview' || !Object.keys(payload).length) {
    if (metadata.source_url) void state.systemOpen('url', metadata.source_url);
    else state.showToast('暂无可用下载地址，请刷新来源', 'warn');
    return;
  }
  const rawEngine =
    payload.magnet || payload.torrent_url || ['aria2', 'qbit'].includes(item.preferred_engine)
      ? state.settings.bt_engine
      : item.preferred_engine;
  const engine =
    rawEngine === 'bbdown' &&
    state.engines.length > 0 &&
    !state.engines.some((e) => e.name.toLowerCase() === 'bbdown' && e.installed) &&
    state.engines.some((e) => e.name.toLowerCase() === 'yt-dlp' && e.installed)
      ? 'ytdlp'
      : rawEngine;
  const badge = {
    aria2: 'aria2c',
    qbit: 'qBittorrent',
    http_tree: 'HTTP',
    bbdown: 'BBDown',
    ytdlp: 'yt-dlp',
    slskd: 'slskd',
    ffmpeg: 'FFmpeg',
  };
  const sub = subtitle && canAttach(subtitle) ? subtitle : null;
  return state.enqueueTask({
    title: item.title,
    category,
    provider,
    subtype,
    engine,
    engine_badge: badge[engine],
    payload: category === 'movie' ? { ...payload, subtitle: sub } : payload,
    options:
      category === 'movie'
        ? {
            movie_title: movie?.original_title || title || item.title,
            year: movie?.year,
            imdb_id: movie?.imdb_id || metadata.imdb_id,
            subtitle_url: sub?.download_url ?? null,
            auto_bind_subtitle: !!sub,
          }
        : category === 'audio'
          ? {
              audio_only: true,
              auto_tag: true,
              artist: metadata.artist,
              ...(provider === 'japanese_asmr' && {
                rj_code: metadata.rj_code, circle: metadata.circle, output_template: '%(id)s.%(ext)s',
              }),
              ...(subtype === 'asmr' && engine === 'ytdlp' && provider !== 'japanese_asmr'
                && { route_to_asmr: true, author: metadata.artist }),
            }
          : { subgroup: metadata.subgroup, quality_tags: item.quality_tags },
  });
}
