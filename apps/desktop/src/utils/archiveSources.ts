import { BookOpen, Cloud, Code, Cpu, Film } from 'lucide-react';
import { SOURCE_NAMES } from './useMediaSearch';

export const platformNames: Record<string, string> = { ...SOURCE_NAMES, xunlei: '迅雷网盘' };
export const groups = [
  { label: 'AI 模型与数据集', icon: Cpu, keys: ['modelscope', 'huggingface'] },
  { label: '开源发行版', icon: Code, keys: ['github_search', 'fdroid'] },
  { label: '电子书与论文', icon: BookOpen, keys: ['gutendex', 'openlibrary', 'standard_ebooks', 'arxiv'] },
  { label: '公共影音', icon: Film, keys: ['internet_archive', 'wikimedia', 'openverse'] },
  {
    label: '公开网盘分享',
    icon: Cloud,
    keys: ['quark', 'baidu', 'aliyun', 'pan123', 'uc', 'xunlei', 'cloud_search'],
  },
];
export const sources = groups.flatMap((g) => g.keys);
export const groupFor = (id: string) => groups.find((g) => g.keys.includes(id)) || groups[4];
