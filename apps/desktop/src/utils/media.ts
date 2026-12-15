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

export function accessLabel(item: MediaItem) {
  if (item.provider === 'asmr_one') return '选择音轨';
  return { preview: '去官网试听', platform: '打开原页', download: '可直下', account_download: '账号下载' }[
    item.metadata.access_mode || 'download'
  ];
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
  const engine =
    payload.magnet || payload.torrent_url || ['aria2', 'qbit'].includes(item.preferred_engine)
      ? state.settings.bt_engine
      : item.preferred_engine;
  const badge = {
    aria2: 'aria2c',
    qbit: 'qBittorrent',
    http_tree: 'HTTP',
    bbdown: 'BBDown',
    ytdlp: 'yt-dlp',
    slskd: 'slskd',
  };
  const sub = subtitle && canAttach(subtitle) ? subtitle : null;
  void state.enqueueTask({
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
              ...(subtype === 'asmr' && engine === 'ytdlp' && { route_to_asmr: true, author: metadata.artist }),
            }
          : { subgroup: metadata.subgroup, quality_tags: item.quality_tags },
  });
}
