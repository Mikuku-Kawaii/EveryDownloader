export interface GameLink {
  source: string;
  label: string;
  kind: string;
  action: 'page' | 'direct' | 'resolve';
  url: string;
  resource_id: string;
  platform: string;
  language: string;
  size: string;
  count?: number | null;
}

export interface Game {
  key: string;
  title: string;
  original: string;
  cover: string;
  banner?: string;
  intro: string;
  date: string;
  company: string;
  tags: string[];
  platforms: string[];
  languages: string[];
  ratings: Record<string, number>;
  minutes: number | null;
  adult: boolean;
  free: boolean;
  refs: Record<string, string>;
  links: GameLink[];
  related: string[];
}

export interface GameRecord {
  game: Game;
  favorite: boolean;
  executable: string;
  seconds: number;
  folder: string;
  running: boolean;
  has_password: boolean;
  note: string;
  archives: { folder: string; kind: string; method: '网盘' | '直链' | '授权取链'; provider: string }[];
}

export interface GamePage { items: Game[]; links: GameLink[]; notices: string[]; next_cursor: string }
export interface GameMirror { id: string; hosted: boolean; label: string; url: string; passcode: string; password: string }
export interface GameAccess { nextmoe: boolean; touchgal: boolean }
export type GameSave = { game: Game; favorite?: boolean; password?: string };
