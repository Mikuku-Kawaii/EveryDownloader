import type { AccentName, ThemePreference } from '@/types/api';

const STORAGE_SCHEME_KEY = 'ed-color-scheme';
const STORAGE_ACCENT_KEY = 'ed-accent';

export function getSystemTheme(): 'light' | 'dark' {
  if (typeof window === 'undefined') return 'light';
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function resolveTheme(pref: ThemePreference): 'light' | 'dark' {
  return pref === 'system' ? getSystemTheme() : pref;
}

/** 同步系统配色提示、根元素主题和本地外观偏好。 */
export function applyThemePreference(pref: ThemePreference): 'light' | 'dark' {
  const metaContent = pref === 'system' ? 'light dark' : pref;
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.setAttribute('content', metaContent);
  }

  try {
    localStorage.setItem(STORAGE_SCHEME_KEY, pref);
  } catch {
    // 忽略被禁用的本地存储
  }

  const resolved = resolveTheme(pref);
  const root = document.documentElement;
  const changed = root.dataset.theme && root.dataset.theme !== resolved;
  if (changed) root.classList.add('ed-theme-switching');
  root.dataset.theme = resolved;
  if (changed && typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => root.classList.remove('ed-theme-switching'));
    });
  }
  return resolved;
}

/**
 * 顶栏两态快捷切换：始终切换到当前实际渲染外观的反面；
 * 若目标恰好等于当前系统外观，则撤销覆盖回归 'system'（不隐式锁定）。
 */
export function computeQuickTogglePreference(currentPref: ThemePreference): ThemePreference {
  const rendered = resolveTheme(currentPref);
  const target: 'light' | 'dark' = rendered === 'dark' ? 'light' : 'dark';
  const sys = getSystemTheme();
  return target === sys ? 'system' : target;
}

export function applyAccentPreference(accent: AccentName): void {
  document.documentElement.dataset.accent = accent;
  try {
    localStorage.setItem(STORAGE_ACCENT_KEY, accent);
  } catch {
    // 忽略被禁用的本地存储
  }
}

export function readStoredThemePreference(): ThemePreference {
  try {
    const v = localStorage.getItem(STORAGE_SCHEME_KEY);
    if (v === 'light' || v === 'dark' || v === 'system') return v;
  } catch {
    // 忽略
  }
  return 'dark';
}

export const ACCENTS: Record<AccentName, string> = {
  sakura: 'Sakura 樱粉', mono: 'Mono 黑白', cobalt: 'Cobalt 钴蓝', emerald: 'Emerald 翠绿',
  amber: 'Amber 琥珀', violet: 'Violet 紫罗兰', slate: 'Slate 石板灰',
};

/** 旧版 crimson 和未知色名均回退至樱粉。 */
export function normalizeAccent(value: unknown): AccentName {
  return typeof value === 'string' && Object.hasOwn(ACCENTS, value) ? value as AccentName : 'sakura';
}

export function readStoredAccentPreference(): AccentName {
  try {
    return normalizeAccent(localStorage.getItem(STORAGE_ACCENT_KEY));
  } catch {
    return 'sakura';
  }
}
