import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronRight,
  Cloud,
  Copy,
  Download,
  File,
  FileArchive,
  FileAudio,
  FileImage,
  FileText,
  FileVideo,
  Folder,
  History,
  KeyRound,
  Link2,
  RefreshCw,
  Search,
  Settings2,
  Sparkles,
  Star,
  Trash2,
  UserRound,
} from 'lucide-react';
import { api } from '@/api/client';
import { useViewQuery } from '@/utils/useViewQuery';
import { deleteViewCache, getViewCache, loadView, setViewCache, viewGeneration, viewKey } from '@/utils/viewCache';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { useAppStore } from '@/store/useAppStore';
import type {
  CloudAccountView,
  CloudFavorite,
  CloudFileEntry,
  CloudHistoryEntry,
  CloudParseResponse,
  CloudPlatformInfo,
  CloudResourceHit,
  CloudResourceSearchResponse,
  ExtractedCloudLink,
} from '@/types/api';

/** 网盘工作台的三大子视图 */
type CloudView = 'parse' | 'resources' | 'library';

/** 当前正在浏览的分享上下文（用于目录钻取、收藏与下载解析） */
interface ShareContext {
  url: string;
  passcode: string;
  accountId: string | null;
}

const VIEW_OPTIONS: { key: CloudView; label: string }[] = [
  { key: 'parse', label: '分享解析' },
  { key: 'resources', label: '资源广场' },
  { key: 'library', label: '收藏与历史' },
];

/** 资源广场的网盘平台筛选胶囊（key 与后端平台标识一致） */
const RESOURCE_PLATFORM_FILTERS: { key: string; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'quark', label: '夸克' },
  { key: 'baidu', label: '百度' },
  { key: 'aliyun', label: '阿里' },
  { key: 'uc', label: 'UC' },
  { key: 'xunlei', label: '迅雷' },
  { key: 'pan123', label: '123' },
  { key: 'tianyi', label: '天翼' },
  { key: 'internet_archive', label: 'Internet Archive' },
  { key: 'huggingface', label: 'Hugging Face' },
];

const POPULAR_CATEGORY_ID = '__popular__';
const COVER_THEMES = ['slate', 'sage', 'sand', 'plum', 'stone'] as const;

/** 清理 Windows 文件名非法字符，避免落盘失败 */
function sanitizeFilename(name: string): string {
  const cleaned = name.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').replace(/[. ]+$/g, '').trim();
  return cleaned || 'download.bin';
}

/** 将 ISO 时间格式化为紧凑的本地时间文本 */
function formatTime(value: string | null | undefined): string {
  if (!value) return '--';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

/** 依据平台标识稳定地挑选封面占位配色 */
function coverThemeFor(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  return COVER_THEMES[hash % COVER_THEMES.length];
}

/** 文件类型图标映射 */
function FileTypeIcon({ entry }: { entry: CloudFileEntry }) {
  const type = entry.is_dir ? 'folder' : entry.file_type;
  const map: Record<string, typeof File> = {
    folder: Folder,
    video: FileVideo,
    audio: FileAudio,
    image: FileImage,
    archive: FileArchive,
    document: FileText,
  };
  const Icon = map[type] ?? File;
  return <Icon className={`cloud-file-icon type-${map[type] ? type : 'other'}`} aria-hidden="true" />;
}

/** 有效性徽章 */
function ValidityBadge({ validity }: { validity: string }) {
  if (validity === 'valid') return <span className="badge success">有效</span>;
  if (validity === 'invalid') return <span className="badge danger">已失效</span>;
  return null;
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

export function CloudStage({ active }: { active: boolean }) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const pendingCloudShare = useAppStore((s) => s.pendingCloudShare);
  const setPendingCloudShare = useAppStore((s) => s.setPendingCloudShare);
  const enqueueTask = useAppStore((s) => s.enqueueTask);
  const openSettingsDialog = useAppStore((s) => s.openSettingsDialog);
  const settingsDialogOpen = useAppStore((s) => s.settingsDialogOpen);
  const backendOnline = useAppStore((s) => s.backendOnline);
  const showToast = useAppStore((s) => s.showToast);

  const [view, setView] = useState<CloudView>('parse');

  /* ===== 基础数据：平台、账号、收藏、历史 ===== */
  const [platforms, setPlatforms] = useState<CloudPlatformInfo[]>([]);
  const [accounts, setAccounts] = useState<CloudAccountView[]>([]);
  const [favorites, setFavorites] = useState<CloudFavorite[]>([]);
  const [history, setHistory] = useState<CloudHistoryEntry[]>([]);
  const [libraryLoading, setLibraryLoading] = useState(false);
  const [libraryTerm, setLibraryTerm] = useState('');
  const bootstrappedRef = useRef(false);
  const libraryVisited = useRef(false);

  /* ===== 分享解析 ===== */
  const [shareText, setShareText] = useState('');
  const [passcodeInput, setPasscodeInput] = useState('');
  const [accountId, setAccountId] = useState('');
  const [candidates, setCandidates] = useState<ExtractedCloudLink[]>([]);
  const [extracting, setExtracting] = useState(false);
  const [parsing, setParsing] = useState(false);
  const [result, setResult] = useState<CloudParseResponse | null>(null);
  const [shareCtx, setShareCtx] = useState<ShareContext | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [fileTerm, setFileTerm] = useState('');
  const [fileType, setFileType] = useState('all');
  const [resolvingIds, setResolvingIds] = useState<Set<string>>(new Set());
  const [batchResolving, setBatchResolving] = useState(false);
  const [favoriting, setFavoriting] = useState(false);
  const extractCacheRef = useRef<{ text: string; links: ExtractedCloudLink[] } | null>(null);
  const parseSeqRef = useRef(0);
  const folderSession = useRef('');

  /* ===== 资源广场 ===== */
  const [resourceQuery, setResourceQuery] = useState('');
  const [submittedQuery, setSubmittedQuery] = useState('');
  const [resourcePlatform, setResourcePlatform] = useState('all');
  const filters = useAppStore((s) => s.stageFilters.cloud);
  const [catalogCategory, setCatalogCategory] = useState(POPULAR_CATEGORY_ID);
  const [searchNonce, setSearchNonce] = useState(0);
  const endpoint = useAppStore((s) => s.settings.cloud_search_endpoint);
  const resourcesVisible = active && backendOnline && view === 'resources';
  const catalogQuery = useViewQuery(viewKey('cloud-catalog', endpoint), api.cloudCatalog, {
    enabled: resourcesVisible && !submittedQuery,
  });
  const publicLibrary = ['internet_archive', 'huggingface'].includes(resourcePlatform) ? resourcePlatform : undefined;
  const combinedKey = viewKey('cloud-search', endpoint, submittedQuery);
  const loadSearch = useCallback(async (refresh: boolean) => {
    const combined = publicLibrary && !refresh ? getViewCache<CloudResourceSearchResponse>(combinedKey) : null;
    if (combined && !combined.stale && !combined.data.is_fallback) {
      const items = combined.data.items.filter((item) => item.platform === publicLibrary);
      return { ...combined.data, items, total: items.length };
    }
    return api.searchCloudResources({ q: submittedQuery, platform: publicLibrary, refresh });
  }, [submittedQuery, publicLibrary, combinedKey]);
  const searchKey = publicLibrary ? viewKey(combinedKey, publicLibrary) : combinedKey;
  const searchQuery = useViewQuery(submittedQuery ? searchKey : null,
    loadSearch, { enabled: resourcesVisible, retryKey: searchNonce });
  const catalog = catalogQuery.data;
  const searchRes = searchQuery.data;
  const searching = searchQuery.loading;
  const catalogLoading = catalogQuery.loading;
  const searchItems = useMemo(() => {
    const all = searchRes?.items ?? [];
    return resourcePlatform === 'all' ? all : all.filter((item) => item.platform === resourcePlatform);
  }, [searchRes, resourcePlatform]);
  const resourceError = submittedQuery ? searchQuery.error : catalogQuery.error;
  useEffect(() => {
    if (resourcesVisible && resourceError) showToast(resourceError.message, 'error');
  }, [resourcesVisible, resourceError, showToast]);

  const loadAccounts = useCallback(async () => {
    try {
      const res = await api.listCloudAccounts();
      setAccounts(res.items);
    } catch {
      // 账号列表加载失败时保持静默，解析时由后端使用默认凭证
    }
  }, []);

  const loadLibrary = useCallback(async () => {
    setLibraryLoading(true);
    try {
      const [favRes, histRes] = await Promise.all([api.listCloudFavorites(), api.listCloudHistory()]);
      setFavorites(favRes.items);
      setHistory(histRes.items);
    } catch (err) {
      showToast(errorText(err, '加载网盘收藏与历史失败'), 'error');
    } finally {
      setLibraryLoading(false);
    }
  }, [showToast]);

  const refreshHistory = useCallback(async () => {
    try {
      const res = await api.listCloudHistory();
      setHistory(res.items);
    } catch {
      // 静默
    }
  }, []);

  const refreshFavorites = useCallback(async () => {
    try {
      const res = await api.listCloudFavorites();
      setFavorites(res.items);
    } catch {
      // 静默
    }
  }, []);

  // 首次激活或后端上线后加载基础数据，避免应用启动时的无谓请求
  useEffect(() => {
    if (!active || !backendOnline || bootstrappedRef.current) return;
    bootstrappedRef.current = true;
    api
      .listCloudPlatforms()
      .then((res) => setPlatforms(res.platforms))
      .catch(() => {});
    void loadAccounts();
    void refreshFavorites();
  }, [active, backendOnline, loadAccounts, refreshFavorites]);

  useEffect(() => {
    if (active && backendOnline && view === 'library' && !libraryVisited.current) {
      libraryVisited.current = true;
      void refreshHistory();
    }
  }, [active, backendOnline, view, refreshHistory]);

  // 设置弹窗关闭后刷新账号（用户可能刚在「网盘与文析」中新增了账号）
  const prevDialogOpenRef = useRef(settingsDialogOpen);
  useEffect(() => {
    if (prevDialogOpenRef.current && !settingsDialogOpen && bootstrappedRef.current) {
      folderSession.current = crypto.randomUUID();
      void loadAccounts();
      api
        .listCloudPlatforms()
        .then((res) => setPlatforms(res.platforms))
        .catch(() => {});
    }
    prevDialogOpenRef.current = settingsDialogOpen;
  }, [settingsDialogOpen, loadAccounts]);

  const platformLabel = useCallback(
    (key: string, fallback?: string) =>
      fallback || platforms.find((p) => p.key === key)?.label || key || '未知网盘',
    [platforms],
  );

  /** 识别文案中的全部网盘链接（带缓存，避免重复请求） */
  const extractLinks = useCallback(async (text: string): Promise<ExtractedCloudLink[]> => {
    const trimmed = text.trim();
    if (!trimmed) return [];
    if (extractCacheRef.current?.text === trimmed) return extractCacheRef.current.links;
    const res = await api.extractCloudLinks(trimmed);
    extractCacheRef.current = { text: trimmed, links: res.links };
    return res.links;
  }, []);

  // 输入变化后防抖识别候选链接，用于平台识别与账号筛选
  const latestTextRef = useRef('');
  latestTextRef.current = shareText.trim();
  useEffect(() => {
    const trimmed = shareText.trim();
    if (!trimmed || !backendOnline) {
      setCandidates([]);
      return;
    }
    const timer = window.setTimeout(() => {
      setExtracting(true);
      extractLinks(trimmed)
        .then((links) => {
          // 仅当输入未再变化时才采纳结果，避免旧请求覆盖新文案
          if (latestTextRef.current === trimmed) setCandidates(links);
        })
        .catch(() => setCandidates([]))
        .finally(() => setExtracting(false));
    }, 420);
    return () => window.clearTimeout(timer);
  }, [shareText, backendOnline, extractLinks]);

  /** 当前识别到的平台：优先已解析结果，其次唯一候选链接 */
  const detectedPlatform = useMemo(() => {
    if (candidates.length === 1) return candidates[0].platform;
    if (candidates.length === 0 && result) return result.platform;
    if (candidates.length > 1) {
      const keys = new Set(candidates.map((c) => c.platform));
      return keys.size === 1 ? candidates[0].platform : '';
    }
    return '';
  }, [candidates, result]);

  const platformAccounts = useMemo(
    () => (detectedPlatform ? accounts.filter((a) => a.platform === detectedPlatform) : accounts),
    [accounts, detectedPlatform],
  );

  // 平台切换后若所选账号不属于该平台，则回退为自动选择
  useEffect(() => {
    if (accountId && !platformAccounts.some((a) => a.id === accountId)) setAccountId('');
  }, [accountId, platformAccounts]);

  /** 调用后端解析分享（支持目录钻取） */
  const runParse = useCallback(
    async (opts: { url: string; passcode?: string; folderId?: string; accountId?: string | null; saveHistory?: boolean }) => {
      const seq = ++parseSeqRef.current;
      const ctx: ShareContext = {
        url: opts.url,
        passcode: opts.passcode?.trim() ?? '',
        accountId: opts.accountId ?? null,
      };
      const saveHistory = opts.saveHistory ?? !opts.folderId;
      if (saveHistory) folderSession.current = crypto.randomUUID();
      const session = folderSession.current;
      const generation = viewGeneration();
      const key = viewKey('cloud-folder', session, opts.folderId);
      const cached = !saveHistory ? getViewCache<CloudParseResponse>(key, 60_000) : null;
      setResult(cached?.data ?? null);
      setSelectedIds(new Set());
      setFileTerm('');
      setFileType('all');
      setParsing(!cached || cached.stale);
      setView('parse');
      try {
        const fetchFolder = () => api.parseCloudShare({
          url: ctx.url,
          passcode: ctx.passcode || undefined,
          folder_id: opts.folderId,
          account_id: ctx.accountId,
          save_history: saveHistory,
        });
        // 根目录解析照常写历史，面包屑只复用本次分享会话内的成功目录。
        const res = saveHistory ? await fetchFolder() : await loadView(key, fetchFolder, false, 60_000);
        if (seq !== parseSeqRef.current || session !== folderSession.current || generation !== viewGeneration()) return;
        if (res.ok && !res.requires_account) {
          if (saveHistory || opts.folderId !== res.folder_id) setViewCache(viewKey('cloud-folder', session, res.folder_id), res);
        } else {
          deleteViewCache(key);
        }
        setResult(res);
        setShareCtx({ ...ctx, passcode: res.passcode || ctx.passcode });
        setSelectedIds(new Set());
        if (res.ok && !res.requires_account && saveHistory) {
          void refreshHistory();
        }
        if (!res.ok && !res.requires_account && res.message) {
          showToast(res.message, 'warn');
        }
      } catch (err) {
        if (seq !== parseSeqRef.current) return;
        showToast(errorText(err, '网盘分享解析失败'), 'error');
      } finally {
        if (seq === parseSeqRef.current) setParsing(false);
      }
    },
    [refreshHistory, showToast],
  );

  /** 从候选链接 / 收藏 / 历史 / 广场卡片发起解析 */
  const parseLink = useCallback(
    (url: string, passcode?: string | null, opts?: { fillInput?: boolean }) => {
      if (opts?.fillInput) {
        setShareText(url);
        setPasscodeInput(passcode ?? '');
      }
      void runParse({ url, passcode: passcode ?? '', accountId: accountId || null });
    },
    [accountId, runParse],
  );

  /** 主按钮：识别文案中的链接，单条直接解析，多条列出候选 */
  const handleSubmit = async () => {
    const text = shareText.trim();
    if (!text) {
      showToast('请先粘贴网盘分享链接或整段分享文案', 'warn');
      inputRef.current?.focus();
      return;
    }
    let links: ExtractedCloudLink[] = [];
    try {
      setExtracting(true);
      links = await extractLinks(text);
      setCandidates(links);
    } catch {
      links = [];
    } finally {
      setExtracting(false);
    }

    if (links.length > 1) {
      showToast(`识别到 ${links.length} 条网盘链接，请点选需要解析的分享`, 'info');
      return;
    }
    if (links.length === 1) {
      const link = links[0];
      if (!link.supports_parse) {
        showToast(`${link.platform_label} 暂不支持在线解析目录，已尝试直接请求`, 'warn');
      }
      void runParse({
        url: link.url,
        passcode: passcodeInput.trim() || link.passcode || '',
        accountId: accountId || null,
      });
      return;
    }
    // 未识别出标准分享链接时，仍交由后端尝试（如直链或新域名）
    void runParse({ url: text, passcode: passcodeInput.trim(), accountId: accountId || null });
  };

  // 监听外部（OmniBar 嗅探等）投递的分享，自动填入并解析
  useEffect(() => {
    if (!pendingCloudShare) return;
    const { url, passcode } = pendingCloudShare;
    setPendingCloudShare(null);
    setShareText(url);
    setPasscodeInput(passcode ?? '');
    setView('parse');
    void runParse({ url, passcode: passcode ?? '', accountId: null });
  }, [pendingCloudShare, setPendingCloudShare, runParse]);

  // Ctrl/⌘ + K 聚焦当前子视图的输入框
  const searchInputRef = useRef<HTMLInputElement>(null);
  const libraryInputRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!active) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        const target = view === 'resources' ? searchInputRef.current : view === 'library' ? libraryInputRef.current : inputRef.current;
        target?.focus();
        target?.select();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active, view]);

  /* ===== 文件树操作 ===== */
  const items = result?.items ?? [];
  const fileItems = useMemo(() => items.filter((i) => !i.is_dir), [items]);
  const fileNeedle = fileTerm.trim().normalize('NFKC').toLocaleLowerCase();
  const visibleEntries = items.filter((entry) =>
    (fileType === 'all' || fileType === (entry.is_dir ? 'folder' : entry.file_type)) &&
    entry.name.normalize('NFKC').toLocaleLowerCase().includes(fileNeedle));
  const visibleFiles = visibleEntries.filter((entry) => !entry.is_dir);
  const allFilesSelected = visibleFiles.length > 0 && visibleFiles.every((i) => selectedIds.has(i.id));
  const someFilesSelected = visibleFiles.some((i) => selectedIds.has(i.id));

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectVisible = (invert: boolean) => setSelectedIds((previous) => {
    const next = new Set(previous);
    for (const file of visibleFiles) {
      if (invert ? previous.has(file.id) : allFilesSelected) next.delete(file.id);
      else next.add(file.id);
    }
    return next;
  });

  const openFolder = (folderId: string) => {
    if (!shareCtx) return;
    void runParse({ ...shareCtx, folderId, saveHistory: false });
  };

  /** 解析单个文件的真实下载地址，失败返回 null */
  const resolveItem = async (item: CloudFileEntry) => {
    if (!result || !shareCtx) return null;
    const res = await api.resolveCloudDownload({
      platform: result.platform,
      share_url: shareCtx.url,
      passcode: shareCtx.passcode || undefined,
      account_id: shareCtx.accountId,
      item,
    });
    if (!res.ok || !res.download_url) {
      throw new Error(res.message || `「${item.name}」未能获取下载直链`);
    }
    return {
      path: sanitizeFilename(res.filename || item.name),
      url: res.download_url,
      headers: res.headers ?? {},
      size_bytes: res.size_bytes ?? item.size_bytes,
    };
  };

  const downloadSingle = async (item: CloudFileEntry) => {
    if (!result) return;
    setResolvingIds((prev) => new Set(prev).add(item.id));
    try {
      const file = await resolveItem(item);
      if (!file) return;
      await enqueueTask({
        title: file.path,
        category: 'cloud',
        provider: result.platform,
        engine: 'http_tree',
        engine_badge: `${result.platform_label} · 直链`,
        payload: { url: file.url, files: [{ path: file.path, url: file.url, headers: file.headers }] },
      });
    } catch (err) {
      showToast(errorText(err, '获取下载直链失败'), 'error');
    } finally {
      setResolvingIds((prev) => {
        const next = new Set(prev);
        next.delete(item.id);
        return next;
      });
    }
  };

  const downloadSelected = async () => {
    if (!result) return;
    const picked = fileItems.filter((i) => selectedIds.has(i.id));
    if (picked.length === 0) {
      showToast('请至少勾选 1 个文件', 'warn');
      return;
    }
    setBatchResolving(true);
    const resolved: { path: string; url: string; headers: Record<string, string> }[] = [];
    const failed: string[] = [];
    // 逐个解析直链，避免并发触发网盘风控
    for (const item of picked) {
      try {
        const file = await resolveItem(item);
        if (file) resolved.push({ path: file.path, url: file.url, headers: file.headers });
      } catch {
        failed.push(item.name);
      }
    }
    setBatchResolving(false);
    if (resolved.length === 0) {
      showToast('所选文件均未能获取下载直链，请检查账号配置后重试', 'error');
      return;
    }
    // 同名文件追加序号，防止批量任务内互相覆盖
    const seen = new Map<string, number>();
    const files = resolved.map((f) => {
      const count = seen.get(f.path) ?? 0;
      seen.set(f.path, count + 1);
      if (count === 0) return f;
      const dot = f.path.lastIndexOf('.');
      const path = dot > 0 ? `${f.path.slice(0, dot)} (${count})${f.path.slice(dot)}` : `${f.path} (${count})`;
      return { ...f, path };
    });
    const baseTitle = result.share_title || `${result.platform_label}分享`;
    const created = await enqueueTask({
      title: files.length === 1 ? files[0].path : `${baseTitle}（${files.length} 个文件）`,
      category: 'cloud',
      provider: result.platform,
      engine: 'http_tree',
      engine_badge: `${result.platform_label} · 直链`,
      payload: { url: files[0].url, files },
    });
    if (created) setSelectedIds(new Set());
    if (failed.length > 0) {
      showToast(`${failed.length} 个文件获取直链失败：${failed.slice(0, 3).join('、')}${failed.length > 3 ? ' 等' : ''}`, 'warn');
    }
  };

  const favoriteCurrent = async () => {
    if (!result || !shareCtx) return;
    setFavoriting(true);
    try {
      await api.addCloudFavorite({
        title: result.share_title || `${result.platform_label}分享`,
        platform: result.platform,
        url: shareCtx.url,
        passcode: shareCtx.passcode || undefined,
      });
      showToast('已收藏此分享', 'success');
      void refreshFavorites();
    } catch (err) {
      showToast(errorText(err, '收藏失败'), 'error');
    } finally {
      setFavoriting(false);
    }
  };

  const isCurrentFavorited = Boolean(shareCtx && favorites.some((f) => f.url === shareCtx.url));

  /* ===== 资源广场 ===== */
  const submitResourceSearch = () => {
    setSubmittedQuery(resourceQuery.trim());
    setSearchNonce((n) => n + 1);
  };
  const refreshResources = submittedQuery ? searchQuery.refresh : catalogQuery.refresh;

  const catalogItems = useMemo(() => {
    if (!catalog) return [];
    if (catalogCategory === POPULAR_CATEGORY_ID && publicLibrary) {
      return catalog.categories.find((category) => category.id === publicLibrary)?.items ?? [];
    }
    const list =
      catalogCategory === POPULAR_CATEGORY_ID
        ? catalog.popular
        : catalog.categories.find((c) => c.id === catalogCategory)?.items ?? [];
    return resourcePlatform === 'all' ? list : list.filter((i) => i.platform === resourcePlatform);
  }, [catalog, catalogCategory, resourcePlatform, publicLibrary]);

  const addHitFavorite = async (hit: CloudResourceHit) => {
    try {
      await api.addCloudFavorite({
        title: hit.title,
        platform: hit.platform,
        url: hit.url,
        passcode: hit.passcode || undefined,
      });
      showToast(`已收藏：${hit.title}`, 'success');
      void refreshFavorites();
    } catch (err) {
      showToast(errorText(err, '收藏失败'), 'error');
    }
  };

  /* ===== 收藏与历史 ===== */
  const copyShare = async (url: string, passcode?: string) => {
    const text = passcode ? `${url} 提取码: ${passcode}` : url;
    try {
      await navigator.clipboard.writeText(text);
      showToast('分享链接已复制到剪贴板', 'success');
    } catch {
      showToast('复制失败，请检查剪贴板权限', 'error');
    }
  };

  const deleteFavorite = async (fav: CloudFavorite) => {
    try {
      await api.deleteCloudFavorite(fav.id);
      setFavorites((prev) => prev.filter((f) => f.id !== fav.id));
      showToast(`已取消收藏：${fav.title}`);
    } catch (err) {
      showToast(errorText(err, '删除收藏失败'), 'error');
    }
  };

  const clearHistory = async () => {
    if (history.length === 0) return;
    try {
      await api.clearCloudHistory();
      setHistory([]);
      showToast('已清空解析历史', 'success');
    } catch (err) {
      showToast(errorText(err, '清空解析历史失败'), 'error');
    }
  };

  /* ===== 渲染片段 ===== */
  const renderAccountGuide = (message?: string | null) => (
    <div className="ed-card cloud-guide-card view-swap-enter">
      <div className="cloud-guide-icon" aria-hidden="true">
        <KeyRound />
      </div>
      <div className="cloud-guide-body">
        <strong>该分享需要登录 {result?.platform_label ?? '网盘'} 账号后才能浏览</strong>
        <span>
          {message ||
            platforms.find((p) => p.key === result?.platform)?.auth_hint ||
            '请在「设置 → 网盘与文析」中添加对应平台的 Cookie 或访问令牌，凭证仅保存在本机数据库。'}
        </span>
      </div>
      <div className="cloud-guide-actions">
        <button type="button" className="ml-button primary sm" onClick={() => openSettingsDialog('cloud')}>
          <Settings2 />
          打开网盘与文析设置
        </button>
        {shareCtx && (
          <button type="button" className="ml-button sm" disabled={parsing} onClick={() => void runParse(shareCtx)}>
            重新解析
          </button>
        )}
      </div>
    </div>
  );

  const renderFileTree = (res: CloudParseResponse) => {
    const crumbs = res.breadcrumbs;
    return (
      <article key={`${res.share_url}-${res.folder_id}`} className="ed-card cloud-tree-card view-swap-enter">
        <header className="cloud-tree-head">
          <div className="cloud-tree-title">
            <span className="badge info">{res.platform_label}</span>
            <h2 title={res.share_title}>{res.share_title || `${res.platform_label}分享`}</h2>
            {shareCtx?.passcode && <span className="cloud-code-pill mono">提取码 {shareCtx.passcode}</span>}
          </div>
          <div className="cloud-tree-actions">
            <button
              type="button"
              className="ml-button sm"
              disabled={favoriting || isCurrentFavorited}
              onClick={() => void favoriteCurrent()}
            >
              <Star fill={isCurrentFavorited ? 'currentColor' : 'none'} />
              {isCurrentFavorited ? '已收藏' : '收藏此分享'}
            </button>
            <button
              type="button"
              className="ml-button sm ghost"
              disabled={!shareCtx}
              onClick={() => shareCtx && void copyShare(shareCtx.url, shareCtx.passcode)}
            >
              <Copy />
              复制链接
            </button>
          </div>
        </header>

        <nav className="cloud-breadcrumbs" aria-label="目录层级">
          {crumbs.length === 0 ? (
            <span className="cloud-crumb is-current">全部文件</span>
          ) : (
            crumbs.map((crumb, idx) => {
              const isLast = idx === crumbs.length - 1;
              return (
                <span key={`${crumb.id}-${idx}`} className="cloud-crumb-wrap">
                  {idx > 0 && <ChevronRight className="cloud-crumb-sep" aria-hidden="true" />}
                  {isLast ? (
                    <span className="cloud-crumb is-current" aria-current="page">
                      {crumb.name || '全部文件'}
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="cloud-crumb"
                      disabled={parsing}
                      onClick={() => openFolder(crumb.id)}
                    >
                      {crumb.name || '全部文件'}
                    </button>
                  )}
                </span>
              );
            })
          )}
          {parsing && <span className="cloud-crumb-loading">加载中…</span>}
        </nav>

        {items.length > 0 && <div className="search-with-label">
          <label>当前目录 <input type="search" value={fileTerm} onChange={(e) => setFileTerm(e.target.value)} placeholder="搜索文件或文件夹名称" /></label>
          <label>文件类型 <select value={fileType} onChange={(e) => setFileType(e.target.value)}>
            {Object.entries({ all: '全部类型', folder: '文件夹', video: '视频', audio: '音频', image: '图片',
              archive: '压缩包', document: '文档', other: '其他' }).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
        </div>}
        {items.length > 0 && !visibleEntries.length ? (
          <div className="empty-state" role="status">当前目录中没有符合条件的文件或文件夹。</div>
        ) : items.length === 0 ? (
          <div className="empty-state" style={{ padding: '32px 20px' }}>
            <strong style={{ color: 'var(--ed-text-primary)', fontSize: 13.5 }}>
              {res.ok ? '当前目录为空' : res.message || '未能读取分享内容'}
            </strong>
            <span style={{ fontSize: 12.5 }}>
              {res.ok ? '可通过上方面包屑返回上级目录。' : '请确认链接与提取码是否正确，或稍后重试。'}
            </span>
          </div>
        ) : (
          <div className={`cloud-table-wrap${parsing ? ' is-busy' : ''}`}>
            <table className="compact-table cloud-table">
              <thead>
                <tr>
                  <th className="cloud-col-check">
                    <input
                      type="checkbox"
                      aria-label="选中当前结果中的全部文件"
                      checked={allFilesSelected}
                      ref={(el) => {
                        if (el) el.indeterminate = someFilesSelected && !allFilesSelected;
                      }}
                      disabled={visibleFiles.length === 0}
                      onChange={() => selectVisible(false)}
                    />
                  </th>
                  <th>名称</th>
                  <th className="cloud-col-size">大小</th>
                  <th className="cloud-col-time">修改时间</th>
                  <th className="cloud-col-action">操作</th>
                </tr>
              </thead>
              <tbody>
                {visibleEntries.map((item) => {
                  const selected = selectedIds.has(item.id);
                  const resolving = resolvingIds.has(item.id);
                  return (
                    <tr
                      key={item.id}
                      className={selected ? 'selected' : undefined}
                      onClick={() => (item.is_dir ? openFolder(item.id) : toggleSelect(item.id))}
                    >
                      <td className="cloud-col-check" onClick={(e) => e.stopPropagation()}>
                        {!item.is_dir && (
                          <input
                            type="checkbox"
                            aria-label={`选择 ${item.name}`}
                            checked={selected}
                            onChange={() => toggleSelect(item.id)}
                          />
                        )}
                      </td>
                      <td>
                        <div className="cloud-file-name">
                          <FileTypeIcon entry={item} />
                          <span className="row-title" title={item.name}>
                            {item.name}
                          </span>
                        </div>
                      </td>
                      <td className="cloud-col-size mono">{item.is_dir ? '--' : item.size_text || '--'}</td>
                      <td className="cloud-col-time mono">{formatTime(item.updated_at)}</td>
                      <td className="cloud-col-action" onClick={(e) => e.stopPropagation()}>
                        {item.is_dir ? (
                          <button
                            type="button"
                            className="ml-button sm ghost"
                            disabled={parsing}
                            onClick={() => openFolder(item.id)}
                          >
                            打开
                            <ChevronRight />
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="ml-button sm soft"
                            disabled={resolving || batchResolving}
                            onClick={() => void downloadSingle(item)}
                          >
                            <Download />
                            {resolving ? '获取中…' : '下载'}
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <footer className="cloud-tree-foot">
          <div className="cloud-tree-foot-info">
            <span>
              {items.length - fileItems.length} 个文件夹 · {fileItems.length} 个文件
            </span>
            {visibleFiles.length > 0 && (
              <>
                <button type="button" className="ml-button sm ghost" onClick={() => selectVisible(false)}>
                  {allFilesSelected ? '取消选中当前结果' : '选中当前结果'}
                </button>
                <button type="button" className="ml-button sm ghost" onClick={() => selectVisible(true)}>
                  反选当前结果
                </button>
              </>
            )}
          </div>
          <button
            type="button"
            className="ml-button primary"
            disabled={selectedIds.size === 0 || batchResolving}
            onClick={() => void downloadSelected()}
          >
            <Download />
            {batchResolving ? '正在获取直链…' : `下载所选 (${selectedIds.size})`}
          </button>
        </footer>
      </article>
    );
  };

  const renderParseEmpty = () => (
    <div className="cloud-empty-grid view-swap-enter">
      <div className="ed-card empty-state cloud-empty-hero">
        <div className="cloud-empty-emblem" aria-hidden="true">
          <Cloud />
        </div>
        <strong style={{ fontSize: 14.5, color: 'var(--ed-text-primary)' }}>
          {parsing ? '正在读取分享目录…' : '粘贴网盘分享，浏览文件并直链下载'}
        </strong>
        <span style={{ fontSize: 12.5, maxWidth: 480 }}>
          支持整段分享文案自动识别链接与提取码；需要登录的平台可在「设置 → 网盘与文析」中配置多个账号，解析时自动选用默认账号。
        </span>
        {platforms.length > 0 && (
          <div className="cloud-platform-chips" aria-label="支持的网盘平台">
            {platforms.map((p) => (
              <span
                key={p.key}
                className={`badge${p.account_count > 0 ? ' success dot' : ''}`}
                title={p.auth_hint}
              >
                {p.short_name || p.label}
                {p.account_count > 0 ? ` · ${p.account_count}` : ''}
              </span>
            ))}
          </div>
        )}
      </div>

      <aside className="ed-card cloud-recent-card">
        <div className="cloud-section-head">
          <strong>
            <History />
            最近解析
          </strong>
          {history.length > 0 && (
            <button type="button" className="ml-button sm ghost" onClick={() => setView('library')}>
              查看全部
            </button>
          )}
        </div>
        {history.length === 0 ? (
          <div className="cloud-muted-note">暂无解析记录，解析成功的分享会自动出现在这里。</div>
        ) : (
          <ul className="cloud-recent-list">
            {history.slice(0, 5).map((h) => (
              <li key={h.id}>
                <button type="button" className="cloud-recent-item" onClick={() => parseLink(h.url, h.passcode, { fillInput: true })}>
                  <span className="badge">{platformLabel(h.platform, h.platform_label)}</span>
                  <span className="cloud-recent-title" title={h.title}>
                    {h.title || h.url}
                  </span>
                  <span className="cloud-recent-time mono">{formatTime(h.parsed_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </aside>
    </div>
  );

  const renderParseView = () => (
    <div className="cloud-view view-swap-enter" key="parse">
      <form
        className="ed-card cloud-composer"
        onSubmit={(e) => {
          e.preventDefault();
          void handleSubmit();
        }}
      >
        <div className="cloud-composer-main">
          <Link2 className="cloud-composer-icon" aria-hidden="true" />
          <textarea
            ref={inputRef}
            value={shareText}
            rows={2}
            onChange={(e) => setShareText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void handleSubmit();
              }
            }}
            placeholder="粘贴网盘分享链接或整段分享文案（自动识别链接与提取码，Shift + Enter 换行）…"
            aria-label="网盘分享链接或分享文案"
          />
        </div>
        <div className="cloud-composer-side">
          <label className="cloud-field">
            <KeyRound aria-hidden="true" />
            <input
              type="text"
              value={passcodeInput}
              onChange={(e) => setPasscodeInput(e.target.value)}
              placeholder="提取码（可选）"
              aria-label="提取码"
              maxLength={16}
            />
          </label>
          <label className="cloud-field">
            <UserRound aria-hidden="true" />
            <select value={accountId} onChange={(e) => setAccountId(e.target.value)} aria-label="解析使用的账号">
              <option value="">
                {platformAccounts.length > 0 ? '自动（默认账号）' : detectedPlatform ? '未配置账号（匿名）' : '自动选择账号'}
              </option>
              {platformAccounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {detectedPlatform ? '' : `[${platformLabel(a.platform, a.platform_label)}] `}
                  {a.name}
                  {a.is_default ? '（默认）' : ''}
                </option>
              ))}
            </select>
          </label>
          <button type="submit" className="ml-button primary" disabled={parsing}>
            {parsing ? '解析中…' : '解析链接'}
          </button>
          <button
            type="button"
            className="ml-button ghost"
            title="配置网盘账号"
            onClick={() => openSettingsDialog('cloud')}
          >
            <Settings2 />
            配置账号
          </button>
        </div>
      </form>

      {candidates.length > 1 && (
        <div className="cloud-candidates view-swap-enter" role="group" aria-label="识别到的网盘链接">
          <span className="cloud-candidates-label">识别到 {candidates.length} 条链接：</span>
          {candidates.map((c) => {
            const isCurrent = shareCtx?.url === c.url;
            return (
              <button
                key={c.url}
                type="button"
                className="cloud-candidate"
                aria-pressed={isCurrent}
                disabled={parsing}
                title={c.url}
                onClick={() => void runParse({ url: c.url, passcode: c.passcode ?? '', accountId: accountId || null })}
              >
                <span className="cloud-candidate-platform">{c.platform_label}</span>
                <span className="cloud-candidate-url mono">{c.share_id || c.url}</span>
                {c.passcode && <span className="cloud-code-pill mono">{c.passcode}</span>}
              </button>
            );
          })}
        </div>
      )}
      {candidates.length === 1 && !result && (
        <div className="omni-hints">
          <span>
            已识别：{candidates[0].platform_label}
            {candidates[0].passcode ? ` · 提取码 ${candidates[0].passcode}` : ''}
            {extracting ? ' · 识别中…' : ''}
          </span>
        </div>
      )}

      {result
        ? result.requires_account
          ? renderAccountGuide(result.message)
          : renderFileTree(result)
        : renderParseEmpty()}
    </div>
  );

  const renderResourceCard = (hit: CloudResourceHit) => (
    <article key={hit.id || hit.url} className="ed-card card-item cloud-resource-card">
      <div className={`art-cover wide art-${coverThemeFor(hit.platform)}`}>
        <CoverImage src={hit.cover_url} alt={hit.title} />
        <div className="cloud-cover-top">
          <span className="cover-pill">{platformLabel(hit.platform, hit.platform_label)}</span>
          {hit.passcode && <span className="cover-pill">码 {hit.passcode}</span>}
        </div>
        <span className="cover-word">{(hit.platform_label || hit.platform).slice(0, 4)}</span>
      </div>
      <div className="card-content">
        <div className="card-title-clamp" title={hit.title}>
          {hit.title}
        </div>
        <div className="cloud-card-meta">
          {hit.category && <span className="badge">{hit.category}</span>}
          <ValidityBadge validity={hit.validity} />
          {hit.updated_at && <span className="mono cloud-card-time">{formatTime(hit.updated_at)}</span>}
        </div>
        <div className="card-foot">
          <button
            type="button"
            className="ml-button sm primary"
            onClick={() => parseLink(hit.url, hit.passcode, { fillInput: true })}
          >
            <Download />
            解析下载
          </button>
          <div style={{ display: 'flex', gap: 4 }}>
            <button
              type="button"
              className="ml-button sm ghost"
              aria-label={`复制 ${hit.title} 的链接`}
              title="复制链接"
              onClick={() => void copyShare(hit.url, hit.passcode)}
            >
              <Copy />
            </button>
            <button
              type="button"
              className="ml-button sm ghost"
              aria-label={`收藏 ${hit.title}`}
              title="收藏"
              disabled={favorites.some((f) => f.url === hit.url)}
              onClick={() => void addHitFavorite(hit)}
            >
              <Star fill={favorites.some((f) => f.url === hit.url) ? 'currentColor' : 'none'} />
            </button>
          </div>
        </div>
      </div>
    </article>
  );

  const renderResourcesView = () => {
    const isSearch = Boolean(submittedQuery);
    const candidates = isSearch ? searchItems : catalogItems;
    const list = candidates.filter((hit) => {
      const state = hit.validity === 'valid' ? '已验证有效' : hit.validity === 'invalid' ? '已失效' : '待验证';
      return (filters.validity === '全部状态' || state === filters.validity) &&
        (filters.passcode === '不限提取码' || Boolean(hit.passcode) === (filters.passcode === '附提取码'));
    });
    if (filters.sort === '标题升序') list.sort((a, b) => a.title.localeCompare(b.title, 'zh-CN', { numeric: true }));
    if (filters.sort === '最近更新') list.sort((a, b) => (Date.parse(b.updated_at || '') || 0) - (Date.parse(a.updated_at || '') || 0));
    const platformChoices = [...RESOURCE_PLATFORM_FILTERS];
    for (const hit of searchRes?.items ?? catalog?.categories.flatMap((group) => group.items) ?? []) {
      if (!platformChoices.some((option) => option.key === hit.platform)) {
        platformChoices.push({ key: hit.platform, label: platformLabel(hit.platform, hit.platform_label) });
      }
    }
    const loading = isSearch ? searching : catalogLoading;
    const notice = isSearch
      ? searchRes?.is_fallback
        ? searchRes.message || '搜索源暂不可用，当前展示的是备用结果'
        : null
      : catalog?.is_fallback
        ? catalog.message || '文析资源广场暂不可用，当前展示的是缓存数据'
        : null;

    return (
      <div className="cloud-view view-swap-enter" key="resources">
        <form
          className="stream-url-bar"
          onSubmit={(e) => {
            e.preventDefault();
            submitResourceSearch();
          }}
        >
          <Search style={{ width: 16, height: 16, color: 'var(--ed-text-muted)', flexShrink: 0 }} />
          <input
            ref={searchInputRef}
            type="search"
            value={resourceQuery}
            onChange={(e) => {
              setResourceQuery(e.target.value);
              if (!e.target.value.trim() && submittedQuery) {
                setSubmittedQuery('');
              }
            }}
            placeholder="搜索公开网盘资源（影视、软件、学习资料…），回车搜索"
            aria-label="搜索公开网盘资源"
            style={{ fontFamily: 'var(--ed-font-ui)' }}
          />
          <button type="submit" className="ml-button primary sm" disabled={searching}>
            {searching ? '搜索中…' : '搜索'}
          </button>
        </form>

        <div className="section-bar">
          <div className="segmented-group" role="group" aria-label="网盘平台筛选">
            {platformChoices.map((p) => (
              <button
                key={p.key}
                type="button"
                className="pill-btn"
                aria-pressed={resourcePlatform === p.key}
                onClick={() => setResourcePlatform(p.key)}
              >
                {p.label}
              </button>
            ))}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {isSearch && searchRes && (
              <span className="cloud-muted-note">
                「{submittedQuery}」显示 {list.length} 条
              </span>
            )}
            <button type="button" className="ml-button sm" disabled={loading} onClick={refreshResources}>
              <RefreshCw className={loading ? 'cloud-spin' : undefined} />
              刷新
            </button>
            <FilterPopoverButton stage="cloud" />
          </div>
        </div>

        {!isSearch && catalog && (
          <div className="cloud-category-row" role="group" aria-label="资源分类">
            <button
              type="button"
              className="cloud-category-chip"
              aria-pressed={catalogCategory === POPULAR_CATEGORY_ID}
              onClick={() => setCatalogCategory(POPULAR_CATEGORY_ID)}
            >
              <Sparkles />
              热门精选
            </button>
            {catalog.categories.map((c) => (
              <button
                key={c.id}
                type="button"
                className="cloud-category-chip"
                aria-pressed={catalogCategory === c.id}
                onClick={() => setCatalogCategory(c.id)}
              >
                {c.name}
                <span className="cloud-category-count mono">{c.items.length}</span>
              </button>
            ))}
          </div>
        )}

        {notice && (
          <div className="cloud-notice">
            <span className="badge warn dot">降级</span>
            <span>{notice}</span>
          </div>
        )}

        {loading && list.length === 0 ? (
          <div className="cloud-resource-grid" aria-busy="true">
            {Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="ed-card cloud-resource-skeleton">
                <div className="cover-shimmer" />
              </div>
            ))}
          </div>
        ) : list.length === 0 ? (
          <div className="ed-card empty-state" style={{ padding: '44px 24px' }}>
            <strong style={{ fontSize: 14, color: 'var(--ed-text-primary)' }}>
              {resourceError?.message || (candidates.length ? '当前筛选条件下没有资源' : isSearch ? `没有找到与「${submittedQuery}」相关的公开资源` : '当前分类暂无资源')}
            </strong>
            <span style={{ fontSize: 12.5 }}>
              {isSearch ? '换个关键词或切换网盘平台筛选再试试。' : '可切换平台筛选、其他分类，或点击右上角刷新。'}
            </span>
          </div>
        ) : (
          <div key={`${submittedQuery}-${catalogCategory}-${resourcePlatform}`} className="cloud-resource-grid view-swap-enter">
            {list.map(renderResourceCard)}
          </div>
        )}
      </div>
    );
  };

  const libraryNeedle = libraryTerm.trim().normalize('NFKC').toLocaleLowerCase();
  const matchesLibrary = (entry: CloudFavorite | CloudHistoryEntry) =>
    `${entry.title} ${platformLabel(entry.platform, entry.platform_label)} ${entry.url}`.normalize('NFKC').toLocaleLowerCase().includes(libraryNeedle);
  const visibleFavorites = favorites.filter(matchesLibrary);
  const visibleHistory = history.filter(matchesLibrary);
  const renderLibraryView = () => (<>
    <label className="search-with-label">搜索收藏与历史
      <input ref={libraryInputRef} type="search" value={libraryTerm} onChange={(e) => setLibraryTerm(e.target.value)} placeholder="标题、平台或分享链接" />
    </label>
    <div className="cloud-library-grid view-swap-enter" key="library">
      <section className="ed-card cloud-library-panel" aria-label="我的网盘收藏">
        <div className="cloud-section-head">
          <strong>
            <Star />
            我的网盘收藏
            <span className="badge mono">{visibleFavorites.length}</span>
          </strong>
          <button type="button" className="ml-button sm ghost" disabled={libraryLoading} onClick={() => void loadLibrary()}>
            <RefreshCw className={libraryLoading ? 'cloud-spin' : undefined} />
            刷新
          </button>
        </div>
        {visibleFavorites.length === 0 ? (
          <div className="cloud-muted-note cloud-library-empty">
            {libraryNeedle ? '没有匹配的收藏。' : '还没有收藏。解析分享后点击「收藏此分享」，或在资源广场中点击星标即可收藏。'}
          </div>
        ) : (
          <ul className="cloud-library-list">
            {visibleFavorites.map((fav) => (
              <li key={fav.id} className="cloud-library-row">
                <div className="cloud-library-info">
                  <div className="cloud-library-title">
                    <span className="badge">{platformLabel(fav.platform, fav.platform_label)}</span>
                    <strong title={fav.title}>{fav.title || fav.url}</strong>
                  </div>
                  <div className="cloud-library-sub mono">
                    <span title={fav.url}>{fav.url}</span>
                    {fav.passcode && <span className="cloud-code-pill">码 {fav.passcode}</span>}
                  </div>
                </div>
                <div className="cloud-library-actions">
                  <button
                    type="button"
                    className="ml-button sm soft"
                    onClick={() => parseLink(fav.url, fav.passcode, { fillInput: true })}
                  >
                    重新解析
                  </button>
                  <button
                    type="button"
                    className="ml-button sm ghost"
                    title="复制链接"
                    aria-label={`复制 ${fav.title} 的链接`}
                    onClick={() => void copyShare(fav.url, fav.passcode)}
                  >
                    <Copy />
                  </button>
                  <button
                    type="button"
                    className="ml-button sm danger-ghost"
                    title="删除收藏"
                    aria-label={`删除收藏 ${fav.title}`}
                    onClick={() => void deleteFavorite(fav)}
                  >
                    <Trash2 />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="ed-card cloud-library-panel" aria-label="最近解析历史">
        <div className="cloud-section-head">
          <strong>
            <History />
            最近解析历史
            <span className="badge mono">{visibleHistory.length}</span>
          </strong>
          <button
            type="button"
            className="ml-button sm danger-ghost"
            disabled={history.length === 0}
            onClick={() => void clearHistory()}
          >
            <Trash2 />
            清空全部历史
          </button>
        </div>
        {visibleHistory.length === 0 ? (
          <div className="cloud-muted-note cloud-library-empty">{libraryNeedle ? '没有匹配的历史记录。' : '暂无解析历史。'}</div>
        ) : (
          <ul className="cloud-library-list">
            {visibleHistory.map((h) => (
              <li key={h.id} className="cloud-library-row">
                <div className="cloud-library-info">
                  <div className="cloud-library-title">
                    <span className="badge">{platformLabel(h.platform, h.platform_label)}</span>
                    <strong title={h.title}>{h.title || h.url}</strong>
                  </div>
                  <div className="cloud-library-sub mono">
                    <span>{formatTime(h.parsed_at)}</span>
                    {h.passcode && <span className="cloud-code-pill">码 {h.passcode}</span>}
                  </div>
                </div>
                <div className="cloud-library-actions">
                  <button
                    type="button"
                    className="ml-button sm soft"
                    onClick={() => parseLink(h.url, h.passcode, { fillInput: true })}
                  >
                    重新解析
                  </button>
                  <button
                    type="button"
                    className="ml-button sm ghost"
                    title="复制链接"
                    aria-label={`复制 ${h.title} 的链接`}
                    onClick={() => void copyShare(h.url, h.passcode)}
                  >
                    <Copy />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div></>
  );

  return (
    <section className="stage-view cloud-stage" aria-label="网盘解析与文析资源广场" data-active={active}>
      <div className="section-bar">
        <div className="segmented-group" role="group" aria-label="网盘工作台视图">
          {VIEW_OPTIONS.map((opt) => (
            <button
              key={opt.key}
              type="button"
              className="pill-btn"
              aria-pressed={view === opt.key}
              onClick={() => setView(opt.key)}
            >
              {opt.label}
              {opt.key === 'library' && favorites.length > 0 && (
                <span className="cloud-tab-count mono">{favorites.length}</span>
              )}
            </button>
          ))}
        </div>
        <span className="cloud-muted-note">文析助手 · 网盘分享解析与公开资源聚合</span>
      </div>

      {view === 'parse' && renderParseView()}
      {view === 'resources' && renderResourcesView()}
      {view === 'library' && renderLibraryView()}
    </section>
  );
}
