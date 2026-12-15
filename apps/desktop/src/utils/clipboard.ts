import { api } from '@/api/client';

/**
 * 跨通道读取剪贴板纯文本：
 * 1. 优先调用本地 Sidecar Win32 剪贴板接口（零权限弹窗、不依赖焦点）；
 * 2. 失败或为空时安全回退浏览器 Clipboard API。
 */
export async function readClipboardSafe(): Promise<string> {
  try {
    const res = await api.readSystemClipboard();
    if (res && typeof res.text === 'string' && res.text.trim()) {
      return res.text.trim();
    }
  } catch {
    // Sidecar 离线时静默降级
  }
  try {
    if (navigator.clipboard && typeof navigator.clipboard.readText === 'function') {
      const text = await navigator.clipboard.readText();
      return text.trim();
    }
  } catch {
    // 浏览器未授予剪贴板权限或失焦
  }
  return '';
}

/** 判断文本中是否包含磁力链接或 .torrent 远程链接 */
export function isTorrentLikeText(raw: string): boolean {
  const text = raw.trim();
  if (!text) return false;
  return /^magnet:\?/i.test(text) || /^https?:\/\/\S+\.torrent(?:[?#]\S*)?$/i.test(text);
}

/** 从文本中提取全部磁力链接或 .torrent 链接（去重保序） */
export function extractTorrentLinks(raw: string): string[] {
  const matches = raw.match(/(?:magnet:\?[^\s<>"'，。！？【】]+|https?:\/\/[^\s<>"'，。！？【】]+\.torrent(?:[?#][^\s<>"'，。！？【】]*)?)/gi);
  if (!matches) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of matches) {
    const cleaned = item.replace(/[.,;!)]）]+$/, '').trim();
    if (!cleaned || seen.has(cleaned)) continue;
    seen.add(cleaned);
    out.push(cleaned);
  }
  return out;
}

/** 从 magnet:? 或 .torrent URL 推导可读任务名称 */
export function deriveTorrentTitle(link: string, index?: number): string {
  const trimmed = link.trim();
  if (/^magnet:\?/i.test(trimmed)) {
    try {
      const query = trimmed.slice(trimmed.indexOf('?') + 1);
      const params = new URLSearchParams(query);
      const dn = params.get('dn')?.trim();
      if (dn) return dn.slice(0, 120);
      const xt = params.get('xt') || '';
      const hash = xt.split(':').pop()?.slice(0, 12);
      if (hash) return `Magnet 种子 (${hash})`;
    } catch {
      // 忽略解析异常
    }
    return index !== undefined ? `Magnet 任务 #${index + 1}` : 'Magnet 种子下载';
  }
  try {
    const url = new URL(trimmed);
    const seg = decodeURIComponent(url.pathname.split('/').pop() || '').trim();
    if (seg) return seg.replace(/\.torrent$/i, '').slice(0, 120) || seg;
  } catch {
    // 忽略解析异常
  }
  return index !== undefined ? `Torrent 任务 #${index + 1}` : 'Torrent 种子下载';
}
