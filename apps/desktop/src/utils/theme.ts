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

/**
 * 同步更新 <meta name="color-scheme">、data-theme 与 localStorage
 * 严格遵循 modern-web-guidance `dark-mode-toggle` 规范：
 * - 'system' 移除 localStorage 覆盖值并设置 meta 为 'light dark'
 * - 'light' | 'dark' 显式写入 meta 与 localStorage
 */
export function applyThemePreference(pref: ThemePreference): 'light' | 'dark' {
  const metaContent = pref === 'system' ? 'light dark' : pref;
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.setAttribute('content', metaContent);
  }

  try {
    if (pref === 'system') {
      localStorage.removeItem(STORAGE_SCHEME_KEY);
    } else {
      localStorage.setItem(STORAGE_SCHEME_KEY, pref);
    }
  } catch {
    // 忽略被禁用的本地存储
  }

  const resolved = resolveTheme(pref);
  document.documentElement.dataset.theme = resolved;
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
    if (v === 'light' || v === 'dark') return v;
  } catch {
    // 忽略
  }
  return 'system';
}

export function readStoredAccentPreference(): AccentName {
  const valid: AccentName[] = ['mono', 'cobalt', 'emerald', 'amber', 'violet', 'crimson', 'slate'];
  try {
    const v = localStorage.getItem(STORAGE_ACCENT_KEY) as AccentName | null;
    if (v && valid.includes(v)) return v;
  } catch {
    // 忽略
  }
  return 'mono';
}
