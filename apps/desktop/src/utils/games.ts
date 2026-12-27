import type { CreateTaskRequest } from '@/types/api';
import type { Game, GameLink, GameRecord } from '@/types/games';

export const gameSources: Record<string, string> = {
  nextmoe: 'NextMoe', touchgal: 'TouchGal', huang: '煌星次元站', letmoe: 'LetMoe',
  kungal: '鲲 Galgame', moyu: 'Moyu 补丁', cngal: 'CnGal', vndb: 'VNDB', bangumi: 'Bangumi',
  steam: 'Steam', itch: 'itch.io', novelgame: 'NovelGame', key: 'Key',
};
export const gameSections = {
  all: '发现', updates: '资源更新', new: '发售日历', hot: '人气榜', domestic: '国产游戏',
  patches: '汉化与补丁', free: '免费与试玩', local: '我的游戏',
};
export type GameSection = keyof typeof gameSections;
export const gameOptions = {
  platform: ['全部平台', 'Windows', 'Android', 'iOS', '模拟器', 'macOS', 'Linux'],
  language: ['全部语言', '中文', '官方中文', '汉化', '机翻', '日文', '英文'],
  genre: ['全部类型', 'ADV', 'AVG', 'RPG', 'SLG', 'ACT'],
  age: ['常规分级', '全年龄', '包含成人', '仅成人'],
  duration: ['时长不限', '2 小时内', '2–10 小时', '10–30 小时', '30 小时以上'],
  kind: ['全部资源', '本体', '试玩版', '汉化补丁', '机翻补丁', '更新补丁', '补丁', '存档'],
  method: ['获取方式', '直链', '网盘', '原站获取', '授权取链'],
  rating: ['评分来源', 'VNDB', 'Bangumi', 'NextMoe'],
  score: ['评分不限', '6 分以上', '7 分以上', '8 分以上', '9 分以上'],
  local: ['全部记录', '已收藏', '已归档', '可启动', '运行中'],
} as const;
export const optionNames = {
  platform: '平台', language: '语言', genre: '类型', age: '内容分级', duration: '游戏时长', kind: '资源类型',
  method: '获取方式', rating: '评分来源', score: '最低评分', local: '游戏状态',
};
export type Field = keyof typeof gameOptions;
export const gameDefaults = {
  platform: '', language: '', genre: '', age: '', duration: '', kind: '', method: '', rating: '', score: '',
  local: '', company: '', include: [] as string[], exclude: [] as string[], allTags: true,
};
export type GameFilters = typeof gameDefaults;
export type GamePrefs = { layout: 'grid' | 'compact' | 'list'; size: number; sort: string; reverse: boolean };
export const gameSorts = ['综合推荐', '最新发布', '评分优先', '游戏时长', '标题', '游玩时间'];
export function gamePrefs(): GamePrefs {
  const defaults: GamePrefs = { layout: 'grid', size: 196, sort: gameSorts[0], reverse: false };
  try {
    const p = JSON.parse(localStorage.getItem('games:view') || 'null');
    if (p && ['grid', 'compact', 'list'].includes(p.layout) && gameSorts.includes(p.sort)
      && p.size >= 115 && p.size <= 320) return p;
  } catch { /* 隐私模式下使用内存偏好。 */ }
  return defaults;
}

export function localGame(name: string): Game {
  return { key: 'local-' + crypto.randomUUID().replaceAll('-', ''), title: name, original: '', date: '', company: '',
    cover: '', intro: '', minutes: null, ratings: {}, refs: {}, tags: [], languages: [], platforms: ['Windows'],
    adult: false, free: false, links: [], related: [] };
}

export function gameScore(g: Game, source = '') {
  return source ? g.ratings[source] : g.ratings.Bangumi ?? g.ratings.VNDB ?? g.ratings.NextMoe ?? g.ratings.TouchGal;
}
export function elapsed(seconds: number) {
  if (!seconds) return '未游玩';
  if (seconds < 60) return '不到 1 分钟';
  return [seconds >= 3600 ? Math.floor(seconds / 3600) + ' 小时' : '', Math.floor(seconds % 3600 / 60) + ' 分钟'].filter(Boolean).join(' ');
}

export function matchesGame(g: Game, f: GameFilters, row?: GameRecord) {
  const text = [g.title, g.original, ...g.tags].join(' ').toLowerCase();
  if (f.platform && !g.platforms.includes(f.platform) && !g.links.some(l => l.platform.includes(f.platform))
      && !(f.platform === '模拟器' && /模拟器|onscripter|tyranor|kirikiroid/.test(text))) return false;
  const language = [...g.languages, ...g.links.map(l => l.language + l.kind), ...g.tags].join(' ');
  if (f.language && !language.includes(f.language) && !(f.language === '中文' && /汉化|机翻/.test(language))) return false;
  const genres: Record<string, RegExp> = { ADV: /adv|avg|视觉小说|文字冒险|galgame/i, AVG: /avg|adv|文字冒险|视觉小说/i,
    RPG: /rpg|角色扮演/i, SLG: /slg|策略|模拟经营/i, ACT: /act|动作/i };
  if (f.genre && !genres[f.genre]?.test(text)) return false;
  if ((f.age === '仅成人' && !g.adult) || (g.adult && !f.age.includes('成人'))) return false;
  if (f.age === '全年龄' && !g.tags.some(t => /^(全年龄|all ages)$/i.test(t))) return false;
  if (f.company && !g.company.toLowerCase().includes(f.company.trim().toLowerCase())) return false;
  const score = gameScore(g, f.rating);
  if ((f.rating && score == null) || (f.score && (score == null || score < parseInt(f.score)))) return false;
  if (f.duration) {
    const m = g.minutes;
    if (!m || gameOptions.duration[[120, 600, 1800, Infinity].findIndex(max => m <= max) + 1] !== f.duration) return false;
  }
  if (f.local && !(f.local === '已收藏' ? row?.favorite : f.local === '已归档' ? row?.folder :
    f.local === '运行中' ? row?.running : row?.executable)) return false;
  if (f.kind || f.method) {
    const match = (kind: string, method: string) =>
      (!f.kind || kind.includes(f.kind)) && (!f.method || method === f.method);
    const methods = { page: '原站获取', direct: '直链', resolve: '授权取链' };
    if (!gameLinks(g).some(l => !['资料', '商店'].includes(l.kind) && match(l.kind, methods[l.action])) &&
        !row?.archives.some(a => match(a.kind, a.method))) return false;
  }
  if (f.exclude.some(t => g.tags.includes(t))) return false;
  return !f.include.length || (f.allTags ? f.include.every(t => g.tags.includes(t)) : f.include.some(t => g.tags.includes(t)));
}

export function orderGames(items: Game[], prefs: GamePrefs, rating: string, records: Map<string, GameRecord>) {
  const metric = (g: Game) => {
    if (prefs.sort === '评分优先') return gameScore(g, rating);
    if (prefs.sort === '游戏时长') return g.minutes;
    if (prefs.sort === '游玩时间') return records.get(g.key)?.seconds;
    if (prefs.sort === '最新发布') return g.date || undefined;
    return g.title;
  };
  const direction = prefs.reverse ? -1 : 1;
  if (prefs.sort === '综合推荐') return direction === 1 ? items : items.slice().reverse();
  return items.slice().sort((a, b) => {
    const x = metric(a), y = metric(b);
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    if (prefs.sort === '标题') return String(x).localeCompare(String(y), 'zh', { numeric: true }) * direction;
    return (x === y ? 0 : x > y ? -1 : 1) * direction;
  });
}

/** 针对分享中同一目录的常见分卷格式，找出中间断号与漏选的末卷。 */
export function missingParts(selected: string[], available = selected) {
  const groups = new Map<string, { stem: string; mode: number; nums: Set<number>; max: number }>();
  const names = new Set(selected.map(p => p.toLowerCase()));
  const pattern = /^(.*?)(?:\.part(\d+)\.rar|\.(\d{3,5})|\.z(\d{2,4})|\.r(\d{2,4}))$/i;
  for (const name of new Set([...selected, ...available])) {
    const m = pattern.exec(name);
    if (!m) continue;
    const mode = [2, 3, 4, 5].find(i => m[i] != null)!;
    const key = m[1].toLowerCase() + '#' + mode;
    const row = groups.get(key) || { stem: m[1], mode, nums: new Set<number>(), max: 0 };
    const part = Number(m[mode]);
    row.max = Math.max(row.max, part);
    if (names.has(name.toLowerCase())) row.nums.add(part);
    groups.set(key, row);
  }
  const problems: string[] = [];
  for (const { stem, mode, nums, max } of groups.values()) {
    const main = mode > 3 ? stem + (mode === 4 ? '.zip' : '.rar') : '';
    const hasMain = main && names.has(main.toLowerCase());
    if (!nums.size && !hasMain) continue;
    const missing: string[] = [];
    for (let i = mode === 5 ? 0 : 1; i <= max && missing.length < 8; i++) {
      if (!nums.has(i)) missing.push(String(i));
    }
    if (main && !hasMain) missing.push(main);
    if (missing.length) problems.push(stem + ' 缺少分卷 ' + missing.join('、'));
  }
  return problems.join('；');
}

export function gameTask(game: Game, kind: string, extract: boolean, task: CreateTaskRequest, siblings?: string[]) {
  const paths = (task.payload?.files as { path: string }[] | undefined)?.map(i => i.path) || [];
  const missing = missingParts(paths, siblings);
  if (missing) throw new Error(missing + '，请补齐后再下载');
  return { ...task, title: game.title + ' · ' + kind, options: { ...task.options, game_id: game.key,
    game_title: game.title, game_kind: kind, game_extract: extract } };
}

/** 兼容旧收藏。只有带具体作品编号的站点页面才可作为入口。 */
const workPages: Record<string, RegExp> = {
  touchgal: /^https:\/\/(?:www\.)?touchgal\.(?:pro|ink)\/[a-z0-9]{8}(?:[/?#]|$)/i,
  huang: /^https:\/\/galgames\.vip\/posts\/[\w-]+(?:[/?#]|$)/i,
  letmoe: /^https:\/\/(?:www\.)?letmoe\.com\/(?:game|resource)\/\d+(?:[/?#]|$)/i,
  kungal: /^https:\/\/(?:www\.)?kungal\.com\/galgame\/\d+(?:[/?#]|$)/i,
  moyu: /^https:\/\/(?:www\.)?moyu\.moe\/(?:galgame|patch|resource)\/\d+(?:[/?#]|$)/i,
  steam: /^https:\/\/store\.steampowered\.com\/app\/\d+(?:[/?#]|$)/i,
  cngal: /^https:\/\/(?:www\.)?cngal\.org\/entries\/index\/\d+(?:[/?#]|$)/i,
  novelgame: /^https:\/\/novelgame\.jp\/games\/show\/\d+(?:[/?#]|$)/i,
  itch: /^https:\/\/[\w-]+\.itch\.io\/[\w-]+(?:[/?#]|$)/i,
  key: /^https:\/\/key\.visualarts\.gr\.jp\/[\w-]+\/download\.html(?:[?#]|$)/i,
  vndb: /^https:\/\/vndb\.org\/v\d+(?:[/?#]|$)/i,
  bangumi: /^https:\/\/bgm\.tv\/subject\/\d+(?:[/?#]|$)/i,
};

export const isPatch = (link: GameLink) => /补丁|存档/.test(link.kind);

export function gameLinks(game: Game): GameLink[] {
  const unique = new Map<string, GameLink>();
  for (const item of game.links) {
    if (item.action === 'resolve') {
      if (item.source === 'letmoe' && /^\d+$/.test(item.resource_id)) unique.set('file-' + item.resource_id, item);
      continue;
    }
    if (item.action === 'direct') {
      if (/^https:\/\/[^\s\\]+$/i.test(item.url)) unique.set(item.url, item);
      continue;
    }
    if (item.kind === '原站' || (item.count != null && item.count <= 0) || !workPages[item.source]?.test(item.url)) continue;
    const kind = item.source === 'steam' ? '商店' : item.kind;
    const key = item.url.replace(/\/$/, '') + (isPatch(item) ? '#patch' : '');
    if (!unique.has(key) || item.count) unique.set(key, { ...item, kind });
  }
  const links = [...unique.values()];
  return links.filter(link => link.action !== 'page' || !links.some(other =>
    other !== link && other.source === link.source && isPatch(link) === isPatch(other)
    && (other.action === 'resolve' || (link.kind === '作品页' && other.kind !== '作品页'))));
}

export function gameOrigins(game: Game): string[] {
  return [...new Set(gameLinks(game).filter(link => !['资料', '商店'].includes(link.kind)).map(link => link.source))];
}

export function changeMonth(current: string, offset: number) {
  const [year, month] = current.split('-').map(Number);
  const date = new Date(year, month - 1 + offset, 1);
  return date.getFullYear() + '-' + String(date.getMonth() + 1).padStart(2, '0');
}
