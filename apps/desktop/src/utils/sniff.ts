import { api } from '@/api/client';
import { selectAsmrSource } from '@/store/stageFilters';
import { useAppStore } from '@/store/useAppStore';
import type { NavStageKey, SniffResponse } from '@/types/api';
import { deriveTorrentTitle, extractTorrentLinks } from './clipboard';
import { buildCloudTask } from './cloudDownload';
import { downloadMedia, isDownloadableMedia } from './media';

const platforms = [
  ['bilibili.com', 'bilibili', 'B站'], ['b23.tv', 'bilibili', 'B站'],
  ['music.youtube.com', 'youtube_music', 'YouTube Music'], ['youtu.be', 'youtube', 'YouTube'],
  ['youtube.com', 'youtube', 'YouTube'], ['nicovideo.jp', 'nicovideo', 'NicoNico'],
  ['nico.ms', 'nicovideo', 'NicoNico'], ['soundcloud.com', 'soundcloud', 'SoundCloud'],
  ['bandcamp.com', 'bandcamp', 'Bandcamp'], ['vimeo.com', 'vimeo', 'Vimeo'],
  ['dailymotion.com', 'dailymotion', 'Dailymotion'], ['dai.ly', 'dailymotion', 'Dailymotion'],
] as const;

type TorrentCategory = 'anime' | 'movie' | 'audio';

/** 优先沿用当前媒体分类。通用页复用最近的 BT 归档偏好，并在下载前显示选项。 */
export function torrentCategory(stage: NavStageKey): TorrentCategory {
  if (stage === 'anime' || stage === 'movie' || stage === 'audio') return stage;
  const recent = useAppStore.getState().tasks.find((task) => task.engine === 'aria2' || task.engine === 'qbit');
  return recent?.category === 'anime' || recent?.category === 'audio' ? recent.category : 'movie';
}

export function looksLikeLink(text: string) {
  return /https?:\/\/|magnet:\?|[\w-]+\.[a-z]{2,}\/|\bBV[\w]{10}\b|RJ\d{5,10}|提取码|网盘口令/i.test(text);
}

/** 分享文案只取实际链接和作品编号，网盘提取码与链接一起交给解析页。 */
export function quickLocalSniff(raw: string): SniffResponse | null {
  const text = raw.trim();
  const torrent = extractTorrentLinks(text)[0];
  if (torrent) {
    const kind = /^magnet:/i.test(torrent) ? 'magnet' : 'torrent';
    return { matched: true, kind, provider: kind, engine: 'aria2', engine_badge: 'BT',
      title: deriveTorrentTitle(torrent), action: 'download', normalized_url: torrent, code: null };
  }
  const rj = text.match(/RJ\d{5,10}(?!\d)/i)?.[0].toUpperCase();
  if (rj && !/https?:\/\//i.test(text.replace(/https?:\/\/(?:[\w-]+\.)?asmr\.one\//ig, ''))) {
    return { matched: true, kind: 'asmr', provider: 'asmr_one', engine: 'http_tree', engine_badge: 'asmr.one',
      title: '音声作品 ' + rj, action: 'asmr', normalized_url: rj, code: rj };
  }
  const bv = text.match(/\bBV[\w]{10}\b/i)?.[0];
  const link = text.match(/https?:\/\/[^\s<>"'，。！？【】]+/i)?.[0]?.replace(/[.,;!)）]+$/, '')
    || (bv ? 'https://www.bilibili.com/video/' + bv : 'https://' + text);
  let url: URL;
  try { url = new URL(link); } catch { return null; }
  if (!/^https?:$/.test(url.protocol) || url.username || url.password) return null;
  const japaneseWork = /^\/(?:(\d{1,10})\/?)?$/.exec(url.pathname);
  if (japaneseWork && /^(www\.)?japaneseasmr\.com$/.test(url.host)) {
    const code = japaneseWork[1] || null;
    return { matched: true, kind: 'asmr', provider: 'japanese_asmr', engine: 'ytdlp', engine_badge: 'Japanese ASMR · M4A',
      title: code ? 'Japanese ASMR 作品' : 'Japanese ASMR 目录', action: 'asmr',
      normalized_url: 'https://japaneseasmr.com/' + (code ? code + '/' : ''), code };
  }
  const on = (domain: string) => url.hostname === domain || url.hostname.endsWith('.' + domain);
  const hit = platforms.find(([domain]) => on(domain));
  if (hit) {
    const [, provider, label] = hit;
    const bili = provider === 'bilibili';
    return { matched: true, kind: 'stream', provider, engine: bili ? 'bbdown' : 'ytdlp',
      engine_badge: bili ? 'BBDown' : 'yt-dlp', title: label + ' 链接', action: bili ? 'bili' : 'ytb',
      normalized_url: url.href, code: bv ?? null };
  }
  if (['pan.quark.cn', 'drive.uc.cn', 'pan.baidu.com', 'alipan.com', 'aliyundrive.com', 'cloud.189.cn',
    'pan.xunlei.com', '115.com', 'mypikpak.com', 'feijipan.com', 'yun.139.com', 'pan.wo.cn',
    'huggingface.co'].some(on) || on('archive.org') && url.pathname.startsWith('/details/') ||
    /(^|\.)(123(?:pan|\d+)|lanzou[\w-]*|ctfile)\.(?:com|cn|net)$/i.test(url.hostname)) {
    const code = text.match(/(?:提取码|访问码|密码|pwd)\s*[:：=]?\s*([A-Za-z0-9]{4,8})/i)?.[1];
    return { matched: true, kind: 'cloud', provider: 'cloud', engine: 'http_tree', engine_badge: '文件树',
      title: '网盘分享与公开资源', action: 'cloud', normalized_url: url.href, code: code ?? null };
  }
  return null;
}

export async function sniffLink(text: string) {
  const local = quickLocalSniff(text);
  if (local?.kind === 'magnet' || local?.kind === 'torrent') return local;
  try {
    const result = await api.sniff(text);
    if (result.kind === 'asmr' && result.provider !== 'japanese_asmr' && (!result.code || !/RJ\d{5,10}|\/work\/\d+/i.test(text))) return local;
    if (result.matched && result.kind !== 'search' && result.normalized_url) return result;
  } catch {
    // 本地服务未就绪时保留可以明确识别的链接。
  }
  return local;
}

export function openSniffResult(result: SniffResponse, raw: string) {
  const state = useAppStore.getState();
  const url = result.normalized_url;
  switch (result.kind) {
    case 'stream':
      state.setPendingStreamUrl(url);
      state.setActiveStage('sniffer');
      break;
    case 'cloud':
      state.setPendingCloudShare({ url, passcode: result.code || undefined });
      state.setActiveStage('sniffer');
      break;
    case 'asmr':
      if (result.provider === 'japanese_asmr') {
        state.closeAsmrDrawer();
        state.setAudioBranch('asmr');
        state.setStageFilter('asmr', {
          ...selectAsmrSource(state.stageFilters.asmr, 'japanese_asmr'), duration: '不限时长', facets: undefined,
        });
        state.submitStageSearch('asmr', result.code ? url : '');
        state.setActiveStage('audio');
      } else if (result.code) state.openAsmrDrawer(result.code);
      break;
    case 'magnet':
    case 'torrent':
      state.openTorrentDialog(extractTorrentLinks(raw).join('\n') || url);
      break;
  }
}

export async function downloadSniffResult(
  result: SniffResponse,
  raw: string,
  options: { category?: TorrentCategory; singleFileOnly?: boolean } = {},
) {
  const { activeStage, settings, enqueueTask, showToast } = useAppStore.getState();
  const url = result.normalized_url;
  try {
    if (result.kind === 'cloud') {
      const share = await api.parseCloudShare({ url, passcode: result.code ?? '', save_history: false });
      const singleFile = share.items.length === 1 && !share.items[0].is_dir;
      if (!share.ok || share.requires_account || !share.items.length || (options.singleFileOnly && !singleFile)) {
        showToast(share.message || (share.items.length ? '请在目录中选择要下载的内容' : '分享中没有可下载的文件'));
        openSniffResult(result, raw);
        return true;
      }
      const request = await buildCloudTask(share, share.items);
      return !!await enqueueTask(request);
    }
    if (result.kind === 'asmr' && result.provider === 'japanese_asmr') {
      if (!result.code) {
        openSniffResult(result, raw);
        return true;
      }
      const data = await api.search({ category: 'audio', subtype: 'asmr', provider: result.provider, q: url });
      const item = data.items.find((row) => row.provider === result.provider && row.download_payload.url === url);
      if (!item || !isDownloadableMedia(item)) {
        showToast(data.provider_status.japanese_asmr?.message || '没有可用的公开音频，请检查作品原页', 'warn');
        openSniffResult(result, raw);
        return true;
      }
      return !!await downloadMedia(item);
    }
    if (result.kind === 'asmr' && result.code) {
      const detail = await api.asmrTracks(result.code);
      const groups = detail.groups.filter((group) => group.default_selected);
      const files = groups.flatMap((group) => group.files);
      if (detail.is_fallback || !files.length) {
        showToast(detail.message || '请选择要下载的音轨');
        openSniffResult(result, raw);
        return true;
      }
      return !!await enqueueTask({ title: detail.title, category: 'audio', subtype: 'asmr', provider: 'asmr_one',
        engine: 'http_tree', engine_badge: 'HTTP · 文件树', payload: { work_id: detail.work_id, files },
        options: { selected_groups: groups.map((g) => g.id), selected_files: files.map((file) => file.path) } });
    }
    if (result.kind === 'stream') {
      return !!await enqueueTask({ title: result.title || url, category: 'streaming', provider: result.provider || 'direct',
        engine: result.engine || 'ytdlp', engine_badge: result.engine_badge, payload: { url },
        options: { audio_only: result.provider === 'youtube_music' } });
    }
    const category = options.category ?? torrentCategory(activeStage);
    if (extractTorrentLinks(raw).length > 1) {
      openSniffResult(result, raw);
      return true;
    }
    return !!await enqueueTask({ title: deriveTorrentTitle(url), category,
      provider: result.kind, engine: settings.bt_engine, engine_badge: settings.bt_engine === 'qbit' ? 'qBittorrent' : 'aria2c',
      payload: result.kind === 'magnet' ? { magnet: url } : { torrent_url: url } });
  } catch (error) {
    showToast(error instanceof Error ? error.message : '解析失败', 'error', { label: '解析详情', onClick: () => openSniffResult(result, raw) });
    return false;
  }
}
