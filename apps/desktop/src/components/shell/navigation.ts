import { ArrowRightLeft, Clapperboard, Film, Gamepad2, House, Library, Link2, Music, Settings, Tv, type LucideIcon } from 'lucide-react';
import type { NavStageKey } from '@/types/api';

export const stages = {
  home: { title: '首页总览', icon: House },
  anime: { title: '动画与追番', icon: Tv },
  movie: { title: '影视与字幕', icon: Film },
  audio: { title: '音乐与音声', icon: Music },
  sniffer: { title: '链接解析台', icon: Link2 },
  converter: { title: '格式转换', icon: Clapperboard },
  archives: { title: '公开资源库', icon: Library },
  transfers: { title: '传输中心', icon: ArrowRightLeft },
  settings: { title: '系统设置', icon: Settings },
  games: { title: '游戏资源库', icon: Gamepad2 },
} satisfies Record<NavStageKey, { title: string; icon: LucideIcon }>;

export const stageOrder = Object.keys(stages) as NavStageKey[];
