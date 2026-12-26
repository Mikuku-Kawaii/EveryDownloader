import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '@/api/client';
import { HomeStage } from '@/stages/HomeStage';
import { AnimeStage } from '@/stages/AnimeStage';
import { MovieStage } from '@/stages/MovieStage';
import { AudioStage } from '@/stages/AudioStage';
import { LinkSnifferStage } from '@/stages/LinkSnifferStage';
import { PublicArchivesStage } from '@/stages/PublicArchivesStage';
import { SettingsStage } from '@/stages/SettingsStage';
import { TransferCenterStage } from '@/stages/TransferCenterStage';
import { DEFAULT_SETTINGS, useAppStore } from '@/store/useAppStore';
import type { MediaItem, SearchResponse, DownloadTask } from '@/types/api';
import { clearAllViewCache } from '@/utils/viewCache';

const movie: MediaItem = {
  id: '1',
  provider: 'yts',
  category: 'movie',
  subtype: null,
  title: '测试影片',
  subtitle: null,
  cover_url: null,
  cover_theme: 'slate',
  cover_word: null,
  size_bytes: 1024,
  size_text: '1 KB',
  seeders: 8,
  quality_tags: ['4K'],
  day_of_week: null,
  published_at: null,
  preferred_engine: 'aria2',
  metadata: {},
  download_payload: { magnet: 'magnet:?xt=urn:btih:test' },
};
const searchResult: SearchResponse = { items: [movie], total: 1, page: 1, is_fallback: false, provider_status: {} };
const initial = useAppStore.getInitialState();
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
beforeEach(() => {
  clearAllViewCache();
  useAppStore.setState({ ...initial, backendOnline: true, enqueueTask: vi.fn().mockResolvedValue(null) }, true);
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('测试不访问外部服务')));
});

it('旧服务缺少融合搜索时并行搜索，单一来源失败不影响其他资源', async () => {
  const unified = vi.spyOn(api, 'unifiedSearch').mockRejectedValue(new ApiError('旧服务', 404));
  const search = vi.spyOn(api, 'search').mockImplementation(async ({ category }) => {
    if (category !== 'movie') throw Error('单源离线');
    return searchResult;
  });
  vi.spyOn(api, 'searchCloudResources').mockResolvedValue({
    items: [],
    total: 0,
    is_fallback: false,
    message: null,
  });
  initial.submitStageSearch('home', '测试');
  render(<HomeStage active />);
  expect(await screen.findByText(movie.title)).toBeVisible();
  expect(unified).toHaveBeenCalledWith({ q: '测试', limit_per_category: 4 });
  expect(search).toHaveBeenCalledTimes(3);
  click('下载');
  expect(useAppStore.getState().enqueueTask).toHaveBeenCalledWith(expect.objectContaining({ category: 'movie' }));
});

it('P1-08：首页融合搜索返回后端云盘 MediaItem 时可正常跳转到网盘详情解析页', async () => {
  const cloudMedia: MediaItem = {
    id: 'cl-1',
    provider: 'quark',
    category: 'cloud',
    subtype: null,
    title: '剧场版全集（120GB）',
    subtitle: '夸克网盘',
    cover_url: null,
    cover_theme: 'slate',
    cover_word: null,
    size_bytes: null,
    size_text: '',
    seeders: null,
    quality_tags: [],
    day_of_week: null,
    published_at: null,
    preferred_engine: 'http_tree',
    metadata: { platform: 'quark', platform_label: '夸克网盘', validity: '有效' },
    download_payload: { url: 'https://pan.quark.cn/s/demo123', passcode: 'abcd' },
  };
  vi.spyOn(api, 'unifiedSearch').mockResolvedValue({
    query: '剧场版',
    elapsed_ms: 12,
    total_count: 1,
    groups: { anime: [], movie: [], audio: [], public_library: [cloudMedia] },
    provider_status: {},
  });
  initial.submitStageSearch('home', '剧场版');
  render(<HomeStage active />);
  expect(await screen.findByText('剧场版全集（120GB）')).toBeVisible();
  click('查看详情');
  const state = useAppStore.getState();
  expect(state.activeStage).toBe('sniffer');
  expect(state.pendingCloudShare).toEqual({ url: 'https://pan.quark.cn/s/demo123', passcode: 'abcd' });
});

it('删除 RSS 必须二次确认，取消后保留订阅', () => {
  const remove = vi.fn();
  useAppStore.setState({
    deleteRss: remove,
    rssList: [
      {
        id: 'rss',
        title: '追番规则',
        subgroup: '字幕组',
        feed_url: '',
        include_regex: '1080',
        exclude_regex: '',
        latest_episode: null,
        schedule_hint: '',
        status_text: '等待同步',
        enabled: true,
        last_synced_at: null,
      },
    ],
  });
  render(<AnimeStage />);
  click('RSS 自动追番 (1)');
  click('删除订阅 追番规则');
  expect(remove).not.toHaveBeenCalled();
  click('取消');
  expect(remove).not.toHaveBeenCalled();
  click('删除订阅 追番规则');
  click('确认删除');
  expect(remove).toHaveBeenCalledWith('rss');
});

it('键盘选片后可取消挂载，外链字幕不进入下载选项', async () => {
  vi.spyOn(api, 'search').mockResolvedValue(searchResult);
  vi.spyOn(api, 'movieMeta').mockResolvedValue({
    title: movie.title,
    original_title: null,
    year: null,
    imdb_id: null,
    tmdb_rating: 8,
    poster_code: '',
    poster_url: null,
    overview: '',
    is_fallback: false,
  });
  const direct = {
    id: 'direct',
    title: '直链',
    language: '简体中文',
    format: 'ASS',
    provider: 'opensubtitles_v3',
    match_score: 97,
    direct_download: true,
    external_url: null,
    download_url: 'https://test.invalid/sub',
    requires_manual_verify: false,
  };
  vi.spyOn(api, 'subtitles').mockResolvedValue({
    items: [
      direct,
      { ...direct, id: 'web', provider: 'subhd', direct_download: false, external_url: 'https://test.invalid/web' },
      { ...direct, id: 'manual', requires_manual_verify: true, external_url: 'https://test.invalid/manual' },
    ],
    total: 3,
    primary_source: null,
    is_fallback: false,
    provider_status: {},
  });
  render(<MovieStage />);
  fireEvent.keyDown((await screen.findByText(movie.title)).closest('[role=row]')!, { key: 'Enter' });
  await screen.findByText('97%');
  const radios = screen.getAllByRole('radio');
  expect(radios).toHaveLength(2);
  expect(radios[0]).toHaveAccessibleName('不挂载字幕（仅下载正片）');
  expect(radios[0]).toBeChecked();
  expect(screen.getAllByText('前往原页')).toHaveLength(2);
  fireEvent.click(radios[1]);
  click('正片 + 字幕合并下载');
  const enqueue = useAppStore.getState().enqueueTask;
  expect(enqueue).toHaveBeenLastCalledWith(
    expect.objectContaining({
      options: expect.objectContaining({ subtitle_url: direct.download_url, auto_bind_subtitle: true }),
    }),
  );
  fireEvent.click(radios[0]);
  click('仅下载正片');
  expect(enqueue).toHaveBeenLastCalledWith(
    expect.objectContaining({
      options: expect.objectContaining({ subtitle_url: null, auto_bind_subtitle: false }),
    }),
  );
});

it('音声目录展开与逐曲选择相互独立，提交精确路径和分组', async () => {
  initial.setAudioBranch('asmr');
  vi.spyOn(api, 'musicAccount').mockResolvedValue({ status: 'signed_out', nickname: '', persistent: false });
  vi.spyOn(api, 'search').mockResolvedValue({
    ...searchResult,
    items: [
      {
        ...movie,
        provider: 'asmr_one',
        category: 'audio',
        subtype: 'asmr',
        title: '测试音声',
        metadata: { rj_code: 'RJ100001' },
      },
    ],
  });
  const files = ['第一轨', '第二轨'].map((name, i) => ({
    path: '原声/' + name + '.flac',
    url: 'https://test.invalid/' + i,
    size_bytes: 1024,
    kind: 'flac' as const,
  }));
  vi.spyOn(api, 'asmrTracks').mockResolvedValue({
    work_id: 'RJ100001',
    title: '测试音声',
    circle: '社团',
    cv_list: [],
    duration_text: '',
    has_lrc: false,
    cover_url: null,
    archive_target: 'Audio/ASMR',
    is_fallback: false,
    message: null,
    groups: [
      {
        id: 'lossless',
        label: '无损音轨',
        kind: 'flac',
        file_count: 2,
        size_bytes: 2048,
        size_text: '2 KB',
        default_selected: true,
        files,
      },
    ],
  });
  render(<AudioStage />);
  expect(screen.getByRole('button', { name: 'ASMR 音声' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(await screen.findByText('测试音声'));
  fireEvent.click(await screen.findByRole('button', { name: /无损音轨/ }));
  const track = screen.getByRole('checkbox', { name: /第一轨/ });
  expect(screen.getByText('已选 2 个文件 · 2 KB')).toBeVisible();
  fireEvent.click(track);
  expect(screen.getByText('已选 1 个文件 · 1 KB')).toBeVisible();
  fireEvent.click(track);
  const searchTrack = screen.getByLabelText('搜索音轨');
  click('音轨改为降序');
  expect(screen.getAllByRole('checkbox', { name: /第.轨/ })[0]).toHaveAccessibleName(/第二轨/);
  fireEvent.change(searchTrack, { target: { value: 'ＦＬＡＣ 第二 原声' } });
  expect(screen.getByText('匹配 1 项，另有 1 项已选但未显示')).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: /第一轨/ })).toBeNull();
  fireEvent.click(screen.getByRole('checkbox', { name: '全选 无损音轨' }));
  expect(screen.getByText('已选 1 个文件 · 1 KB')).toBeVisible();
  click('全选含 WAV');
  expect(screen.getByText('已选 2 个文件 · 2 KB')).toBeVisible();
  const presets = within(screen.getByRole('group', { name: '格式预设' }));
  expect(presets.getByRole('button', { pressed: true })).toHaveTextContent('全选含 WAV');
  fireEvent.click(screen.getByRole('checkbox', { name: /第二轨/ }));
  expect(presets.queryByRole('button', { pressed: true })).toBeNull();
  fireEvent.change(searchTrack, { target: { value: '' } });
  expect(screen.getByRole('checkbox', { name: /第一轨/ })).toBeChecked();
  click('加入 HTTP 文件树队列');
  expect(useAppStore.getState().enqueueTask).toHaveBeenCalledWith(
    expect.objectContaining({
      payload: expect.objectContaining({ files: [files[0]] }),
      options: { selected_files: [files[0].path], selected_groups: ['lossless'] },
    }),
  );
});

it('分享文案提取 B站链接，重扫带英文枚举并累计分集大小', async () => {
  const url = 'https://www.bilibili.com/video/BV1234567890';
  const parse = vi
    .spyOn(api, 'parseStreaming')
    .mockResolvedValue({
      url,
      provider: 'bilibili',
      engine: 'bbdown',
      engine_label: 'BBDown',
      platform_tag: '',
      duration_text: '',
      title: '分享视频',
      author: '',
      publish_date: '',
      archive_dir: '',
      cover_url: null,
      cover_theme: '',
      codec_badge: '',
      audio_badge: '',
      cookie_hint: '',
      is_asmr_hint: false,
      episodes: ['1', '2'].map((id) => ({
        id,
        index_label: id,
        title: '分集' + id,
        duration_text: '',
        default_selected: true,
      })),
      quality_options: [
        {
          id: 'hd',
          label: '高清',
          tag: '',
          desc: '',
          est_size_bytes: 1024,
          est_size_text: '1 KB',
          audio_only: false,
        },
      ],
    });
  initial.setStageFilter('streaming', { tracks: '全部轨道', codec: 'av1', audio: 'dolby', proxyPolicy: 'direct' });
  render(<LinkSnifferStage />);
  const field = screen.getByLabelText('流媒体链接');
  expect(field.tagName).toBe('TEXTAREA');
  fireEvent.change(field, { target: { value: '【视频分享】请看这个\n' + url } });
  click('跳过缓存重扫');
  expect(parse).toHaveBeenCalledWith({
    url,
    refresh: true,
    prefer_codec: 'av1',
    prefer_audio: 'dolby',
    proxy_policy: 'direct',
  });
  expect(await screen.findByText('2 KB')).toBeVisible();
  click('合集改为降序');
  expect(screen.getAllByRole('checkbox', { name: /分集/ })[0]).toHaveAccessibleName(/分集2/);
  fireEvent.click(screen.getByText('分集1'));
  expect(screen.getByText('1 KB')).toBeVisible();
  expect(screen.getByText('B站弹幕转 ASS')).toBeVisible();
});

it('识别网盘时只在当前解析页给出切换入口，不用重复通知遮挡其他页的工具栏', async () => {
  vi.spyOn(api, 'discoverStreaming').mockResolvedValue({ source: 'bilibili', items: [], total: 0, provider_status: {} });
  render(<LinkSnifferStage />);
  fireEvent.change(screen.getByLabelText('流媒体链接'), { target: { value: 'https://pan.quark.cn/s/demo' } });
  expect(screen.getByRole('button', { name: '切换到网盘解析' })).toBeVisible();
  click('站内流媒体发现');
  await screen.findByText('暂无匹配的视频');
  expect(screen.getByLabelText('站内关键词')).toBeVisible();
  expect(useAppStore.getState().toasts).toHaveLength(0);
});

it('资源库首次进入即分别请求收藏与历史，二次确认后才会清空', async () => {
  const favorite = vi.spyOn(api, 'listCloudFavorites').mockResolvedValue({ items: [] });
  const history = vi
    .spyOn(api, 'listCloudHistory')
    .mockResolvedValue({ items: [{ id: '1', platform: 'quark', title: '解析记录', url: '', passcode: '' }] });
  const clear = vi.spyOn(api, 'clearCloudHistory').mockResolvedValue({ ok: true });
  vi.spyOn(api, 'cloudCatalog').mockResolvedValue({
    categories: [],
    popular: [],
    message: null,
    is_fallback: false,
  });
  render(<PublicArchivesStage />);
  await screen.findByText('解析历史 (1)');
  expect(favorite).toHaveBeenCalledOnce();
  expect(history).toHaveBeenCalledOnce();
  click('解析历史 (1)');
  expect(screen.getByText('解析记录')).toBeVisible();
  click('清空历史');
  expect(clear).not.toHaveBeenCalled();
  expect(screen.getByText(/不删除本地文件/)).toBeVisible();
  click('确认清空');
  await waitFor(() => expect(clear).toHaveBeenCalledOnce());
});

it('收藏和历史按各自时间排序，切换时保留排序方向和平台关键词，缺失时间始终置底', async () => {
  const key = 'everydownloader.order.v1.收藏与历史';
  localStorage.removeItem(key);
  const base = { platform: 'quark', url: '', passcode: '' };
  vi.spyOn(api, 'listCloudFavorites').mockResolvedValue({ items: [
    { ...base, id: 'a', title: '收藏甲', created_at: '2026-01-01' },
    { ...base, id: 'b', title: '收藏乙', created_at: '2026-02-01' },
  ] });
  vi.spyOn(api, 'listCloudHistory').mockResolvedValue({ items: [
    { ...base, id: 'c', title: '记录丙' },
    { ...base, id: 'd', title: '记录乙', parsed_at: '2026-02-01' },
    { ...base, id: 'e', title: '记录甲', parsed_at: '2026-01-01' },
    { ...base, id: 'f', title: '记录丁', platform: 'baidu' },
  ] });
  vi.spyOn(api, 'cloudCatalog').mockResolvedValue({ categories: [], popular: [], message: null, is_fallback: false });
  render(<PublicArchivesStage />);
  await screen.findByText('收藏乙');
  const titles = () => screen.getAllByText(/^(收藏|记录)[甲乙丙丁]$/).map((node) => node.textContent);
  expect(titles()).toEqual(['收藏乙', '收藏甲']);
  click('收藏与历史改为升序');
  expect(titles()).toEqual(['收藏甲', '收藏乙']);
  fireEvent.change(screen.getByLabelText('搜索收藏或历史'), { target: { value: '夸克' } });
  click('解析历史 (4)');
  expect(titles()).toEqual(['记录甲', '记录乙', '记录丙']);
  click('收藏与历史改为降序');
  expect(titles()).toEqual(['记录乙', '记录甲', '记录丙']);
  fireEvent.click(screen.getByRole('combobox', { name: '收藏与历史排序' }));
  fireEvent.click(screen.getByRole('option', { name: '标题' }));
  expect(screen.getByRole('button', { name: '收藏与历史改为降序' })).toBeVisible();
  expect(screen.queryByText('记录丁')).toBeNull();
  localStorage.removeItem(key);
});

it('七套配色默认首选樱粉，收起网盘账号表单时清理原生窗口并销毁凭据输入框', async () => {
  vi.spyOn(api, 'listCloudPlatforms').mockResolvedValue({
    platforms: [
      {
        key: 'quark',
        label: '夸克',
        short_name: '夸克',
        requires_account: true,
        supports_share_parse: true,
        auth_hint: '',
        account_count: 0,
      },
    ],
  });
  vi.spyOn(api, 'listCloudAccounts').mockResolvedValue({ items: [] });
  vi.stubGlobal('__TAURI_INTERNALS__', { invoke: vi.fn() });
  const open = vi.spyOn(api, 'openCloudLogin').mockResolvedValue();
  const cancel = vi.spyOn(api, 'cancelCloudLogin').mockResolvedValue();
  const { container } = render(<SettingsStage />);
  const swatches = container.querySelectorAll('.swatch');
  expect(swatches).toHaveLength(7);
  expect(swatches[0]).toHaveAccessibleName('Sakura 樱粉');
  expect(swatches[0]).toHaveAttribute('aria-pressed', 'true');
  click('账号中心（音乐 & 网盘）');
  const add = await screen.findByText('添加网盘账号');
  await waitFor(() => expect(add.closest('button')).toBeEnabled());
  fireEvent.click(add);
  const form = container.querySelector('#cloud-account-form') as HTMLElement;
  fireEvent.click(within(form).getByText('打开登录页'));
  await screen.findByText('重新打开登录页');
  click('收起表单');
  expect(form.isConnected).toBe(false);
  expect(cancel).toHaveBeenCalledWith('quark', open.mock.calls[0][1]);
});

it('已存凭证留空不提交，确认清除仅提交指定字段的 null', async () => {
  initial.setSettingsSection('integrations');
  useAppStore.setState({ settings: { ...DEFAULT_SETTINGS, has_tmdb_api_key: true } });
  const patch = vi.spyOn(api, 'patchSettings').mockResolvedValue(DEFAULT_SETTINGS);
  render(<SettingsStage />);
  expect(screen.getByText(/DPAPI/)).toBeVisible();
  click('清除密钥');
  expect(patch).not.toHaveBeenCalled();
  click('确认清除');
  await waitFor(() => expect(patch).toHaveBeenCalledWith({ tmdb_api_key: null }));
});

it('传输失败可定位代理设置，批量操作默认保留本地文件', () => {
  const clear = vi.fn();
  useAppStore.setState({
    clearInactiveTasks: clear,
    tasks: [
      {
        id: '1',
        title: '任务',
        status: 'failed',
        category: 'movie',
        recovery_action: 'open_settings:proxy',
        error_code: 'E_PROXY',
        error_message: '网络异常',
        progress: 35,
      } as DownloadTask,
    ],
  });
  render(<TransferCenterStage />);
  expect(screen.getByRole('alert')).toHaveTextContent('E_PROXY · 网络异常');
  click('检查代理');
  expect(useAppStore.getState().settingsSection).toBe('network');
  click('清空非活动');
  expect(clear).not.toHaveBeenCalled();
  click('仅移除记录');
  expect(clear).toHaveBeenCalledWith(false);
});

it('音声接口返回离线快照时只提示重试，禁止创建无效任务', async () => {
  const work_id = 'RJ100002';
  initial.openAsmrDrawer(work_id);
  vi.spyOn(api, 'asmrTracks').mockResolvedValue({
    work_id,
    title: '音声作品',
    is_fallback: true,
    message: '音声源暂不可用',
    circle: '',
    cv_list: [],
    cover_url: null,
    has_lrc: false,
    duration_text: '',
    archive_target: '',
    groups: [],
  });
  render(<AudioStage />);
  expect(await screen.findByText('音声源暂不可用')).toBeVisible();
  expect(screen.queryByText('加入 HTTP 文件树队列')).not.toBeInTheDocument();
  expect(useAppStore.getState().enqueueTask).not.toHaveBeenCalled();
});

it('站内搜索按所选平台和关键词请求，点击结果转入轨道解析', async () => {
  const url = 'https://test.invalid/video/abc';
  const discover = vi
    .spyOn(api, 'discoverStreaming')
    .mockImplementation(async ({ source = 'bilibili', q } = {}) => ({
      source,
      items:
        source === 'niconico' && q === '音乐会'
          ? [{ ...movie, category: 'streaming', title: '音乐会录像', download_payload: { url } }]
          : [],
      total: q ? 1 : 0,
      provider_status: {},
    }));
  const parse = vi.spyOn(api, 'parseStreaming').mockRejectedValue(new Error('测试轨道暂不可用'));
  render(<LinkSnifferStage />);
  fireEvent.click(screen.getAllByRole('button', { name: '站内流媒体发现' })[0]);
  click('NicoNico');
  fireEvent.change(screen.getByLabelText('站内关键词'), { target: { value: '音乐会' } });
  click('站内搜索');
  fireEvent.click(await screen.findByText('音乐会录像'));
  expect(discover).toHaveBeenCalledWith(expect.objectContaining({ source: 'niconico', q: '音乐会', page: 1 }));
  expect(parse).toHaveBeenCalledWith(expect.objectContaining({ url }));
  expect(await screen.findByText('测试轨道暂不可用')).toBeVisible();
});

it('从资源库进入网盘目录自动携带提取码，批量解析只提交所选文件', async () => {
  const url = 'https://test.invalid/share',
    passcode = '42ab';
  initial.setPendingCloudShare({ url, passcode });
  const accounts = vi.spyOn(api, 'listCloudAccounts').mockResolvedValue({ items: [] });
  const items = ['一', '二', '三'].map((id) => ({
    id,
    name: id + '.pdf',
    size_bytes: 1024,
    size_text: '1 KB',
    download_url: null,
    headers: {},
    extra: {},
    updated_at: null,
    file_type: 'document',
    is_dir: false,
  }));
  const parse = vi
    .spyOn(api, 'parseCloudShare')
    .mockResolvedValue({
      ok: true,
      share_title: '分享资料',
      folder_id: '',
      share_url: url,
      platform: 'quark',
      platform_label: '夸克网盘',
      passcode,
      requires_account: false,
      breadcrumbs: [],
      message: null,
      items,
    });
  const resolve = vi.spyOn(api, 'resolveCloudDownload').mockImplementation(async ({ item }) => ({
    ok: true,
    download_url: url + '/' + item.id,
    filename: item.name,
    size_bytes: item.size_bytes,
    headers: {},
    message: null,
  }));
  render(<LinkSnifferStage />);
  expect(await screen.findByText('分享资料')).toBeVisible();
  expect(parse).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ url, passcode, save_history: true }));
  click('全选');
  fireEvent.click(screen.getByRole('checkbox', { name: '二.pdf' }));
  click('下载所选 (2)');
  await waitFor(() =>
    expect(useAppStore.getState().enqueueTask).toHaveBeenCalledWith(
      expect.objectContaining({
        engine: 'http_tree',
        category: 'cloud',
        options: { selected_files: ['一.pdf', '三.pdf'] },
        payload: expect.objectContaining({
          share_url: url,
          passcode,
          account_id: null,
          files: [expect.objectContaining({ url: url + '/一' }), expect.objectContaining({ url: url + '/三' })],
        }),
      }),
    ),
  );
  expect(resolve).toHaveBeenCalledTimes(2);
  const field = screen.getByLabelText('网盘分享文案');
  fireEvent.change(field, { target: { value: '新的分享文案' } });
  fireEvent.change(field, { target: { value: url } });
  await waitFor(() => expect(screen.queryByText('分享资料')).not.toBeInTheDocument());
  expect(accounts).toHaveBeenCalledOnce();
});

it('番剧封面墙点击进入全宽二级详情页，支持字幕组筛选、返回与 Escape 退回', async () => {
  const card = {
    bangumi_id: 'bg-101',
    title: '转生就是剑 第二季',
    cover_url: null,
    day_of_week: 'wed',
    day_label: '周三',
    update_text: '更新至第 4 话',
    updated_today: true,
    rss_url: 'https://mikan.test/rss/101',
    cover_theme: 'plum',
  };
  vi.spyOn(api, 'listBangumi').mockResolvedValue({
    source: 'mikan',
    season: '2026-Q4',
    seasons: ['2026-Q4'],
    items: [card],
    total: 1,
    is_fallback: false,
    message: null,
  });
  vi.spyOn(api, 'bangumiDetail').mockResolvedValue({
    bangumi_id: 'bg-101',
    source: 'mikan',
    title: '转生就是剑 第二季',
    cover_url: null,
    day_of_week: 'wed',
    day_label: '周三',
    rss_url: 'https://mikan.test/rss/101',
    subgroups: [{ id: 'sg-1', name: '喵萌奶茶屋', rss_url: 'https://mikan.test/rss/101/sg-1', count: 1 }],
    torrents: [
      {
        ...movie,
        id: 't-101',
        provider: 'mikan',
        category: 'anime',
        title: '[喵萌奶茶屋] 转生就是剑 第二季 - 04 [1080P][简日双语]',
        quality_tags: ['1080P', '简日双语'],
        metadata: { subgroup: '喵萌奶茶屋', subgroup_id: 'sg-1' },
      },
    ],
    is_fallback: false,
    message: null,
  });

  render(<AnimeStage active />);
  fireEvent.click(await screen.findByText('转生就是剑 第二季'));
  expect(await screen.findByRole('button', { name: '返回番剧放送墙' })).toBeVisible();
  expect(await screen.findByText('[喵萌奶茶屋] 转生就是剑 第二季 - 04 [1080P][简日双语]')).toBeVisible();
  expect(screen.getByRole('button', { name: '喵萌奶茶屋 (1)' })).toBeVisible();

  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByRole('button', { name: '返回番剧放送墙' })).toBeNull();
  expect(await screen.findByText('番剧放送')).toBeVisible();

  fireEvent.click(screen.getByText('转生就是剑 第二季'));
  fireEvent.click(await screen.findByRole('button', { name: '返回番剧放送墙' }));
  expect(screen.queryByRole('button', { name: '返回番剧放送墙' })).toBeNull();
});

it('首页今日放送点击番剧卡片时携带卡片信息跳转到动画二级详情页', async () => {
  const card = {
    bangumi_id: 'bg-202',
    title: '魔法骑士雷阿斯',
    cover_url: null,
    day_of_week: 'thu',
    day_label: '周四',
    update_text: '更新至第 2 话',
    updated_today: true,
    rss_url: 'https://mikan.test/rss/202',
    cover_theme: 'slate',
  };
  vi.spyOn(api, 'listBangumi').mockResolvedValue({
    source: 'bangumi',
    season: '2026-Q4',
    seasons: ['2026-Q4'],
    items: [card],
    total: 1,
    is_fallback: false,
    message: null,
  });

  render(<HomeStage active />);
  fireEvent.click(await screen.findByTitle('魔法骑士雷阿斯'));
  const state = useAppStore.getState();
  expect(state.activeStage).toBe('anime');
  expect(state.animeMode).toBe('wall');
  expect(state.pendingBangumi).toEqual({ card, source: 'bangumi' });
});

it('网盘目录页渲染去重后的层级面包屑，当前目录置为不可重复点击状态且上级可跳转', async () => {
  const url = 'https://pan.quark.cn/s/demo-crumbs';
  initial.setPendingCloudShare({ url, passcode: '' });
  vi.spyOn(api, 'listCloudAccounts').mockResolvedValue({ items: [] });
  const parse = vi
    .spyOn(api, 'parseCloudShare')
    .mockResolvedValue({
      ok: true,
      share_title: 'GTA6 PC版本(2)',
      folder_id: 'sub-1',
      share_url: url,
      platform: 'quark',
      platform_label: '夸克网盘',
      passcode: '',
      requires_account: false,
      breadcrumbs: [
        { id: '0', name: 'GTA6 PC版本(2)' },
        { id: 'sub-1', name: 'GTA6PC启动器' },
      ],
      message: null,
      items: [],
    });

  render(<LinkSnifferStage />);
  const nav = await screen.findByRole('navigation', { name: '目录层级' });
  expect(within(nav).queryAllByText('GTA6 PC版本(2)')).toHaveLength(0);
  const rootBtn = within(nav).getByRole('button', { name: '根目录' });
  const currentSpan = within(nav).getByText('GTA6PC启动器').closest('[aria-current="page"]');
  expect(currentSpan).toBeTruthy();

  fireEvent.click(rootBtn);
  await waitFor(() => expect(parse).toHaveBeenCalledWith(expect.objectContaining({ folder_id: '', save_history: false })));
});

it('按下番剧卡片提前预取详情，点击进入后直接复用在途/缓存请求不重复发包', async () => {
  const card = {
    bangumi_id: 'bg-prefetch',
    title: '预取测试番剧',
    cover_url: null,
    day_of_week: 'fri',
    day_label: '周五',
    update_text: '更新至第 1 话',
    updated_today: true,
    rss_url: 'https://mikan.test/rss/prefetch',
    cover_theme: 'plum',
  };
  vi.spyOn(api, 'listBangumi').mockResolvedValue({
    source: 'mikan',
    season: '2026-Q4',
    seasons: ['2026-Q4'],
    items: [card],
    total: 1,
    is_fallback: false,
    message: null,
  });
  const detailSpy = vi.spyOn(api, 'bangumiDetail').mockResolvedValue({
    bangumi_id: 'bg-prefetch',
    source: 'mikan',
    title: '预取测试番剧',
    cover_url: null,
    day_of_week: 'fri',
    day_label: '周五',
    rss_url: 'https://mikan.test/rss/prefetch',
    subgroups: [],
    torrents: [],
    is_fallback: false,
    message: null,
  });

  render(<AnimeStage active />);
  const tile = (await screen.findByText('预取测试番剧')).closest('button')!;
  fireEvent.pointerDown(tile);
  fireEvent.click(tile);
  expect(await screen.findByRole('button', { name: '返回番剧放送墙' })).toBeVisible();
  await waitFor(() => expect(detailSpy).toHaveBeenCalledOnce());
});

it('系统设置常规页支持检查更新、下载并触发立即安装', async () => {
  vi.spyOn(api, 'cacheStats').mockResolvedValue({
    total_bytes: 0,
    total_text: '0 B',
    image_count: 0,
    image_bytes: 0,
    api_entries: 0,
    cache_dir: 'C:\\Users\\demo\\AppData\\Roaming\\EveryDownloader\\cache',
  });
  const checkSpy = vi.spyOn(api, 'checkAppUpdate').mockResolvedValue({
    ok: true,
    status: 'available',
    current_version: '1.1.3',
    latest_version: '1.2.0',
    update_available: true,
    repo: 'Mikuku-Kawaii/EveryDownloader',
    release_name: 'Every Downloader v1.2.0',
    release_notes: '- 新增自动更新支持',
    published_at: '2026-12-20T08:00:00Z',
    release_url: 'https://github.com/Mikuku-Kawaii/EveryDownloader/releases/tag/v1.2.0',
    asset_name: 'Every Downloader_1.2.0_x64_zh-CN.msi',
    asset_size: 28 * 1024 * 1024,
    download_url: 'https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/EveryDownloader.msi',
    sha256: 'a'.repeat(64),
    downloaded_path: null,
    checked_at: '2026-12-20T08:01:00Z',
    message: '发现新版本 v1.2.0',
  });
  vi.spyOn(api, 'downloadAppUpdate').mockResolvedValue({
    state: 'ready',
    version: '1.2.0',
    asset_name: 'Every Downloader_1.2.0_x64_zh-CN.msi',
    downloaded_bytes: 28 * 1024 * 1024,
    total_bytes: 28 * 1024 * 1024,
    progress: 100,
    speed_bps: 0,
    file_path: 'C:\\Users\\demo\\AppData\\Roaming\\EveryDownloader\\updates\\Every Downloader_1.2.0_x64_zh-CN.msi',
    sha256_verified: true,
    message: '安装包已就绪，点击「立即安装并重启」即可完成更新',
  });
  const installSpy = vi.spyOn(api, 'installAppUpdate').mockResolvedValue({
    ok: true,
    msi_path: 'C:\\Users\\demo\\AppData\\Roaming\\EveryDownloader\\updates\\Every Downloader_1.2.0_x64_zh-CN.msi',
    message: '已启动更新安装向导，请按向导提示完成升级',
  });

  render(<SettingsStage active />);
  expect(screen.getByText('v1.1.3')).toBeVisible();

  click('检查更新');
  await waitFor(() => expect(checkSpy).toHaveBeenCalledWith(true));
  expect(await screen.findByText('Every Downloader v1.2.0')).toBeVisible();
  expect(screen.getByText('- 新增自动更新支持')).toBeVisible();

  click('下载更新');
  expect(await screen.findByRole('button', { name: '立即安装并重启' })).toBeVisible();

  click('立即安装并重启');
  await waitFor(() => expect(installSpy).toHaveBeenCalledOnce());
});

it('删除失败任务默认清理临时文件并防迟到 WS 复活，且支持一键清理失败任务', async () => {
  const deleteSpy = vi.spyOn(api, 'deleteTask').mockResolvedValue({ ok: true, id: 't-fail' });
  useAppStore.setState({
    tasks: [
      {
        id: 't-fail',
        title: '失败下载视频',
        status: 'failed',
        category: 'streaming',
        provider: 'youtube',
        engine: 'ytdlp',
        engine_badge: 'yt-dlp',
        progress: 0,
        downloaded_bytes: 0,
        detail_text: '',
        error_code: 'DOWNLOAD_FAILED',
        error_message: '下载失败',
        created_at: '2026-12-16T08:00:00Z',
        updated_at: '2026-12-16T08:00:00Z',
        speed_bps: 0,
        speed_text: '0 B/s',
        files_done: 0,
      } as DownloadTask,
    ],
  });

  render(<TransferCenterStage active />);
  fireEvent.click(screen.getByRole('button', { name: '移除任务 失败下载视频' }));
  click('确认移除');

  await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('t-fail', true));
  expect(screen.queryByText('失败下载视频')).toBeNull();

  // 迟到的 WebSocket task_update 不得将刚删除的任务复活回队列
  useAppStore.getState().upsertTask(
    { id: 't-fail', title: '失败下载视频', status: 'failed' } as DownloadTask,
    { active_count: 0, total_speed_bps: 0, total_speed_text: '0 B/s', free_disk_bytes: 0, free_disk_text: '--' },
  );
  expect(useAppStore.getState().tasks).toEqual([]);
});

it('影视页支持 4K 快捷筛选并按每页固定 20 条聚合分页', async () => {
  const makeMovie = (idx: number): MediaItem => ({
    ...movie,
    id: `m-${idx}`,
    provider: 'knaben',
    title: `4K.Film.${idx}.2160p.REMUX`,
    quality_tags: ['4K REMUX'],
  });
  const searchSpy = vi.spyOn(api, 'search').mockImplementation(async (params): Promise<SearchResponse> => {
    if (params.provider === 'knaben') {
      const page = Number(params.page || 1);
      if (page === 1) {
        return {
          items: Array.from({ length: 25 }, (_, i) => makeMovie(i + 1)),
          total: 25,
          page: 1,
          is_fallback: false,
          provider_status: { knaben: { ok: true, count: 25, status: 'healthy', error_code: null, message: null, latency_ms: 10, cached: false, is_fallback: false, cooldown_until: null } },
        };
      }
      if (page === 2) {
        return {
          items: Array.from({ length: 20 }, (_, i) => makeMovie(26 + i)),
          total: 20,
          page: 2,
          is_fallback: false,
          provider_status: { knaben: { ok: true, count: 20, status: 'healthy', error_code: null, message: null, latency_ms: 10, cached: false, is_fallback: false, cooldown_until: null } },
        };
      }
    }
    return { items: [], total: 0, page: Number(params.page || 1), is_fallback: false, provider_status: {} };
  });

  render(<MovieStage active />);
  click('4K');
  await waitFor(() => expect(searchSpy).toHaveBeenCalledWith(expect.objectContaining({ quality: '4K' })));
  await waitFor(() => expect(screen.getAllByRole('button', { name: '下载' })).toHaveLength(20));

  click('下一页');
  await waitFor(() => expect(screen.getByText('4K.Film.21.2160p.REMUX')).toBeVisible());
  expect(screen.getAllByRole('button', { name: '下载' })).toHaveLength(20);

  click('下一页');
  await waitFor(() => expect(screen.getByText('4K.Film.41.2160p.REMUX')).toBeVisible());
  expect(screen.getAllByRole('button', { name: '下载' })).toHaveLength(5);
  expect(screen.getByRole('button', { name: '下一页' })).toBeDisabled();
});

it('账号中心展示网易云、QQ音乐与YouTube Music并支持Cookie与cookies.txt配置', async () => {
  const { MusicAccounts } = await import('@/components/MusicAccounts');
  vi.spyOn(api, 'musicAccounts').mockResolvedValue({
    netease: { status: 'signed_out', nickname: '', persistent: true },
    qqmusic: { status: 'signed_out', nickname: '', persistent: true },
    youtube_music: { status: 'signed_out', nickname: '', persistent: true },
  });
  const qqLogin = vi.spyOn(api, 'loginQqmusicCookie').mockResolvedValue({
    status: 'connected',
    nickname: 'QQ演示账号',
    persistent: true,
    auth_mode: 'cookie',
    detail: '',
  });
  const ytSave = vi.spyOn(api, 'saveYoutubeMusicConfig').mockResolvedValue({
    status: 'connected',
    nickname: 'cookies.txt 会话',
    persistent: true,
    auth_mode: 'cookies_txt',
    detail: 'YouTube Music 登录状态有效',
  });

  render(<MusicAccounts />);
  expect(await screen.findByText('网易云音乐')).toBeVisible();
  expect(screen.getByText('QQ 音乐')).toBeVisible();
  expect(screen.getByText('YouTube Music')).toBeVisible();

  const qqRow = screen.getByText('QQ 音乐').closest('.flat-row') as HTMLElement;
  fireEvent.click(within(qqRow).getByRole('button', { name: '导入 Cookie' }));
  fireEvent.change(screen.getByLabelText(/QQ 音乐登录 Cookie/), {
    target: { value: 'uin=o123456; qqmusic_key=testkey' },
  });
  fireEvent.click(screen.getByRole('button', { name: '验证并登录' }));
  await waitFor(() => expect(qqLogin).toHaveBeenCalledWith('uin=o123456; qqmusic_key=testkey'));

  const ytRow = screen.getByText('YouTube Music').closest('.flat-row') as HTMLElement;
  fireEvent.click(within(ytRow).getByRole('button', { name: '配置认证' }));
  fireEvent.click(screen.getByRole('button', { name: '导入 cookies.txt' }));
  fireEvent.change(screen.getByLabelText(/Netscape 格式 cookies.txt/), {
    target: { value: '# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1900000000\tSAPISID\txxx' },
  });
  fireEvent.click(screen.getByRole('button', { name: '验证并保存' }));
  await waitFor(() =>
    expect(ytSave).toHaveBeenCalledWith(expect.objectContaining({ mode: 'cookies_txt', verify: true })),
  );
});

it('格式转换工作台、传输中心入口与链接解析兼容预设协同工作', async () => {
  const { ConverterStage } = await import('@/stages/ConverterStage');
  vi.spyOn(api, 'convertPresets').mockResolvedValue({
    ffmpeg_available: true,
    ffprobe_available: true,
    hw_encoders: ['h264_nvenc'],
    presets: [
      {
        id: 'ae_mp4',
        name: 'AE / PR 剪辑兼容 MP4',
        subtitle: 'H.264 + AAC + CFR',
        container: 'mp4',
        video_codec: 'H.264',
        audio_codec: 'AAC 256k',
        audio_only: false,
        recommended: true,
        suffix: '_ae',
      },
      {
        id: 'ae_prores',
        name: 'AE / PR 中间帧 MOV',
        subtitle: 'ProRes 422 LT + PCM',
        container: 'mov',
        video_codec: 'ProRes 422 LT',
        audio_codec: 'PCM 16-bit',
        audio_only: false,
        recommended: false,
        suffix: '_prores',
      },
    ],
  });
  const probeSpy = vi.spyOn(api, 'probeMedia').mockResolvedValue({
    path: 'D:\\Videos\\ytb_demo.mp4',
    filename: 'ytb_demo.mp4',
    container: 'mp4',
    size_bytes: 1024 * 1024,
    duration_seconds: 12.5,
    duration_text: '00:13',
    has_video: true,
    has_audio: true,
    video_codec: 'av1',
    width: 1920,
    height: 1080,
    fps: 60,
    fps_text: '60 fps (VFR)',
    is_vfr: true,
    pixel_format: 'yuv420p',
    audio_codec: 'opus',
    audio_sample_rate: 48000,
    audio_channels: 2,
    ae_compatible: false,
    ae_issues: ['视频为 AV1 编码，AE/剪辑软件常见直接导入失败', '音频为 Opus 编码，封装进 MP4 后在 AE/PR 中极易无声或报错'],
    recommended_preset: 'ae_mp4',
  });
  const convertSpy = vi.spyOn(api, 'createConvertTasks').mockResolvedValue({ tasks: [], count: 1 });

  initial.openConverterWithPaths(['D:\\Videos\\ytb_demo.mp4']);
  useAppStore.setState({ backendOnline: true });
  const conv = render(<ConverterStage active />);
  await waitFor(() => expect(probeSpy).toHaveBeenCalledWith('D:\\Videos\\ytb_demo.mp4'));
  expect(await screen.findByText('AE 需转码')).toBeVisible();
  expect(screen.getByText(/视频为 AV1 编码/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /开始转换（1 项）/ }));
  await waitFor(() =>
    expect(convertSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        preset: 'ae_mp4',
        items: [expect.objectContaining({ source_path: 'D:\\Videos\\ytb_demo.mp4' })],
      }),
    ),
  );
  conv.unmount();

  // 传输中心已完成任务可一键跳转格式转换
  useAppStore.setState({
    tasks: [
      {
        id: 't-done',
        title: 'YouTube Demo',
        category: 'streaming',
        subtype: null,
        provider: 'youtube',
        engine: 'ytdlp',
        engine_badge: 'yt-dlp',
        status: 'completed',
        progress: 100,
        speed_bps: 0,
        speed_text: '0 B/s',
        total_bytes: 1024,
        downloaded_bytes: 1024,
        files_done: 1,
        files_total: 1,
        eta_seconds: null,
        detail_text: '完成',
        save_path: 'D:\\Downloads\\ytb_done.mp4',
        error_message: null,
        error_code: null,
        recovery_action: null,
        sub_files: [],
        created_at: '2026-12-17T00:00:00Z',
        updated_at: '2026-12-17T00:00:00Z',
      },
    ],
  });
  const { unmount } = render(<TransferCenterStage active />);
  fireEvent.click(screen.getByRole('button', { name: '格式转换… YouTube Demo' }));
  expect(useAppStore.getState().activeStage).toBe('converter');
  expect(useAppStore.getState().pendingConvertPaths).toContain('D:\\Downloads\\ytb_done.mp4');
  unmount();

  // 链接解析台可选择输出兼容模式并随任务 options 提交
  vi.spyOn(api, 'parseStreaming').mockResolvedValue({
    url: 'https://www.youtube.com/watch?v=demo',
    provider: 'youtube',
    engine: 'ytdlp',
    engine_label: 'yt-dlp · YouTube',
    platform_tag: 'YouTube',
    title: 'AE 素材样本',
    author: 'Tester',
    publish_date: '2026-12-17',
    duration_text: '01:00',
    archive_dir: 'Streaming/Tester',
    cover_url: null,
    cover_theme: 'slate',
    codec_badge: 'AV1',
    audio_badge: 'Opus',
    cookie_hint: '',
    is_asmr_hint: false,
    episodes: [],
    quality_options: [
      { id: 'best', label: '1080P', tag: 'AV1', desc: '1080P', est_size_text: '10 MB', est_size_bytes: 10485760, audio_only: false },
    ],
  });
  const enqueueSpy = vi.spyOn(useAppStore.getState(), 'enqueueTask').mockResolvedValue(null);
  initial.setPendingStreamUrl('https://www.youtube.com/watch?v=demo');
  render(<LinkSnifferStage active />);
  await screen.findByText('AE 素材样本');
  fireEvent.click(screen.getByRole('combobox', { name: '输出兼容模式' }));
  fireEvent.click(screen.getByRole('option', { name: /AE \/ PR 剪辑兼容 MP4/ }));
  fireEvent.click(screen.getByRole('button', { name: '加入队列' }));
  await waitFor(() =>
    expect(enqueueSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        options: expect.objectContaining({ convert_preset: 'ae_mp4' }),
      }),
    ),
  );
});

it('格式转换工作台支持 Tauri 原生拖拽与 HTML5 拖放导入及重复/不支持提示', async () => {
  const { ConverterStage } = await import('@/stages/ConverterStage');
  const listeners = new Map<string, (msg: { payload: unknown }) => void>();
  let nextCb = 1;
  const invoke = vi.fn(async (cmd: string, args?: { event?: string; handler?: number }) => {
    if (cmd === 'plugin:event|listen' && args?.event && typeof args.handler === 'number') {
      return args.handler;
    }
    return undefined;
  });
  const callbacks = new Map<number, (msg: { payload: unknown }) => void>();
  vi.stubGlobal('__TAURI_INTERNALS__', {
    invoke: vi.fn(async (cmd: string, args?: { event?: string; handler?: number }) => {
      if (cmd === 'plugin:event|listen' && args?.event && typeof args.handler === 'number') {
        const cb = callbacks.get(args.handler);
        if (cb) listeners.set(args.event, cb);
        return args.handler;
      }
      if (cmd === 'plugin:event|unlisten' && args?.event) {
        listeners.delete(args.event);
      }
      return invoke(cmd, args);
    }),
    transformCallback: (fn: (msg: { payload: unknown }) => void) => {
      const id = nextCb++;
      callbacks.set(id, fn);
      return id;
    },
    unregisterCallback: (id: number) => callbacks.delete(id),
  });

  vi.spyOn(api, 'convertPresets').mockResolvedValue({
    ffmpeg_available: true,
    ffprobe_available: true,
    hw_encoders: [],
    presets: [],
  });
  const probeSpy = vi.spyOn(api, 'probeMedia').mockResolvedValue({
    path: 'D:\\Videos\\drop_a.mp4',
    filename: 'drop_a.mp4',
    container: 'mp4',
    size_bytes: 1024,
    duration_seconds: 10,
    duration_text: '00:10',
    has_video: true,
    has_audio: true,
    video_codec: 'h264',
    width: 1920,
    height: 1080,
    fps: 30,
    fps_text: '30 fps',
    is_vfr: false,
    pixel_format: 'yuv420p',
    audio_codec: 'aac',
    audio_sample_rate: 48000,
    audio_channels: 2,
    ae_compatible: true,
    ae_issues: [],
    recommended_preset: 'ae_mp4',
  });
  const toastSpy = vi.spyOn(useAppStore.getState(), 'showToast');

  useAppStore.setState({ backendOnline: true });
  const { container, rerender } = render(<ConverterStage active />);
  await act(async () => {
    await Promise.resolve();
  });

  // 1) 原生拖拽进入显示悬浮遮罩
  act(() => {
    listeners.get('desktop://file-drag-enter')?.({ payload: { count: 2 } });
  });
  expect(screen.getByText('松开鼠标，将 2 个项目加入待转换列表')).toBeVisible();

  // 2) 原生拖放放下触发探测与成功提示（带 skipped 统计）
  act(() => {
    listeners.get('desktop://file-drop')?.({ payload: { paths: ['D:\\Videos\\drop_a.mp4'], ignored: 1 } });
  });
  await waitFor(() => expect(probeSpy).toHaveBeenCalledWith('D:\\Videos\\drop_a.mp4'));
  expect(toastSpy).toHaveBeenCalledWith('已拖入 1 个媒体文件（跳过 1 个重复或不支持项）', 'success');
  expect(screen.queryByText(/松开鼠标/)).toBeNull();
  expect(screen.getByRole('button', { name: /继续拖入音视频文件或文件夹/ })).toBeVisible();

  // 3) 重复拖入提示已在列表
  act(() => {
    listeners.get('desktop://file-drop')?.({ payload: { paths: ['D:\\Videos\\drop_a.mp4'], ignored: 0 } });
  });
  expect(toastSpy).toHaveBeenCalledWith('拖入的文件已在待转换列表中', 'info');

  // 4) HTML5 drop 支持 file:/// URI 解码
  const workbench = container.querySelector('.workbench')!;
  fireEvent.drop(workbench, {
    dataTransfer: {
      files: [],
      types: ['text/uri-list'],
      getData: (type: string) => (type === 'text/uri-list' ? 'file:///D:/My%20Clips/drop_b.mkv' : ''),
    },
  });
  await waitFor(() => expect(probeSpy).toHaveBeenCalledWith('D:\\My Clips\\drop_b.mkv'));

  // 5) 纯浏览器无路径 File 弹出引导提示
  fireEvent.drop(workbench, {
    dataTransfer: {
      files: [new File(['x'], 'no-path.mp4', { type: 'video/mp4' })],
      types: ['Files'],
      getData: () => '',
    },
  });
  expect(toastSpy).toHaveBeenCalledWith(
    '浏览器预览模式无法读取本地完整路径，请在桌面端直接拖入或点击「添加本地文件」',
    'info',
  );

  // 6) 切换为非激活状态后注销监听，不再误接收拖入
  rerender(<ConverterStage active={false} />);
  await act(async () => {
    await Promise.resolve();
  });
  expect(listeners.size).toBe(0);
  vi.unstubAllGlobals();
});
