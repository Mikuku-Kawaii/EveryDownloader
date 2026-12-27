import { useEffect, useState } from 'react';
import { Check, Settings2 } from 'lucide-react';
import { api, type MusicAccount } from '@/api/client';
import { AsmrTreeDrawer } from '@/components/AsmrTreeDrawer';
import { BrowseTools, useBrowse } from '@/components/BrowseTools';
import { MediaResults } from '@/components/MediaResults';
import { permittedSources } from '@/utils/resourceOrder';
import { FilterPopoverButton, changeOption } from '@/components/FilterPopover';
import { FilterSummary, applyFilters } from '@/components/FilterSummary';
import { PODCAST_SOURCES } from '@/components/filterSchema';
import { selectAsmrSource, usesAsmrIndex } from '@/store/stageFilters';
import { Refresh, SourcePicker, QueryNotice } from '@/components/MediaTools';
import { SearchPages } from '@/components/SearchPages';
import { GridSkeleton } from '@/components/Skeleton';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { StageToolbar } from '@/components/StageToolbar';
import { useAppStore, type AudioBranch } from '@/store/useAppStore';
import { downloadMedia } from '@/utils/media';
import { ASMR_SOURCES, BROWSE_ONLY_MUSIC_SOURCES, MUSIC_SOURCES, useMediaSearch } from '@/utils/useMediaSearch';

const albums = [...MUSIC_SOURCES, 'slskd'];
const sources = { albums, asmr: ASMR_SOURCES, podcasts: PODCAST_SOURCES };
const titles = { albums: '音乐 · 专辑 · OST', asmr: 'ASMR 音声', podcasts: '播客与有声书' };

export function AudioStage({ active = true }: { active?: boolean }) {
  const branch = useAppStore((s) => s.audioBranch);
  const key = branch === 'albums' ? 'audio' : branch;
  const { compare } = useBrowse(key);
  const q = useAppStore((s) => s.stageSubmittedQueries[key]);
  const nonce = useAppStore((s) => s.stageSearchNonces[key]);
  const { audio, asmr, podcasts } = useAppStore((s) => s.stageFilters);
  const enabled = useAppStore((s) => s.backendOnline) && active;
  const work = useAppStore((s) => s.asmrWorkId);
  const missingYtDlp = useAppStore(
    (s) => s.engines.length > 0 && !s.engines.some((e) => e.name === 'yt-dlp' && e.installed),
  );
  const missingFfmpeg = useAppStore((s) => s.engines.some((e) => e.name === 'ffmpeg' && !e.installed));
  const ready = useAppStore(
    (s) =>
      s.settings.has_slskd_api_key &&
      s.engines.some(
        (e) =>
          e.name === 'slskd' &&
          e.installed &&
          !/(未启动|未运行|未连接|未配置|不可用|离线|认证)/.test(e.status_text || ''),
      ),
  );
  const { setAudioBranch, setStageFilter, openSettings } = useAppStore.getState();
  const [account, setAccount] = useState<MusicAccount | null>(null);
  const [failed, setFailed] = useState(false);
  const [refresh, reload] = useState(0);
  const [picked, setPicked] = useState('');
  const { facets } = compare.filters;
  const subset = facets?.sources || facets?.omitSources ? permittedSources(sources[branch], facets) : undefined;
  const singleMusicSource = branch !== 'albums' ? '' :
    subset == null ? audio.source : subset.length === 1 ? subset[0] : '';
  const netease = singleMusicSource === 'netease';
  useEffect(() => {
    if (!enabled || !netease) return;
    let gone = false;
    void api
      .musicAccount()
      .then((res) => {
        if (!gone) {
          setAccount(res);
          setFailed(false);
        }
      })
      .catch(() => {
        if (!gone) setFailed(true);
      });
    return () => {
      gone = true;
    };
  }, [enabled, netease, refresh]);
  const music = branch === 'albums';
  const spoken = branch === 'podcasts' ? podcasts : asmr;
  const japaneseLink = branch === 'asmr' && /^https:\/\/japaneseasmr\.com\/\d+\/$/.test(q);
  const provider = music ? audio.source : spoken.source;
  const directOnly = music && audio.downloadableOnly !== '包含仅外链曲库';
  const browseOnlySource = music && BROWSE_ONLY_MUSIC_SOURCES.has(provider);
  const effectiveDirectOnly = directOnly && !browseOnlySource;
  const lrc = branch === 'asmr' && asmr.lrcOnly.startsWith('仅看');
  const indexed = branch === 'asmr' && usesAsmrIndex(asmr);
  const selectedSources = indexed
    ? 'asmr_one'
    : provider === 'all'
      ? permittedSources(sources[branch], compare.filters.facets)
          .filter((id) => id !== 'slskd' || ready)
          .filter((id) => !(music && effectiveDirectOnly && BROWSE_ONLY_MUSIC_SOURCES.has(id)))
          .filter((id) => !(branch === 'asmr' && id === 'youtube' && missingYtDlp))
          .filter((id) => id !== 'japanese_asmr' || !(missingYtDlp || missingFfmpeg))
          .join(',')
      : provider;
  const query = useMediaSearch(
    {
      category: 'audio',
      q,
      subtype: music ? audio.kind : 'asmr',
      quality: music && audio.audioQuality !== '全部音质' ? audio.audioQuality : undefined,
      genre: music && audio.genre !== '全部风格' ? audio.genre : undefined,
      sort: music ? audio.sort : spoken.sort,
      has_lrc_only: lrc || undefined,
      asmr_tag: branch === 'asmr' && asmr.tags.length ? asmr.tags.map((tag) => tag.name).sort() : undefined,
      asmr_age: branch === 'asmr' && asmr.age ? asmr.age : undefined,
      direct_only: effectiveDirectOnly || undefined,
    },
    selectedSources,
    { enabled, retryKey: nonce, browse: compare,
      pageSize: provider === 'japanese_asmr' && !!q ? undefined : 20 },
  );
  const items = query.data?.items || [];
  const japaneseStatus = query.data?.provider_status.japanese_asmr;
  // 当前几页未匹配到关键词时，仍允许继续检索下一组目录。
  const searchMore = provider === 'japanese_asmr' && !!q && japaneseStatus?.ok;
  const connected = !failed && account?.status === 'connected';
  const accountStatus = failed || !account ? '未连接' : connected ? '已登录' : account.status === 'expired' ? '已过期' : '未登录';
  const loadingEmpty = query.loading && !items.length;
  return (
    <section className="workbench">
      <StageToolbar label="音频分类" value={branch} onChange={setAudioBranch}
        tabs={(Object.keys(titles) as AudioBranch[]).map(value => ({ value, label: titles[value] }))}>
        <SourcePicker
          value={indexed ? 'asmr_one' : provider}
          showStatus={!indexed || provider === 'asmr_one'}
          change={(name) => {
            if (branch === 'asmr') applyFilters('asmr', selectAsmrSource(asmr, name));
            else applyFilters(key, changeOption(compare.filters, 'source', name));
          }}
          sources={sources[branch]}
          subset={subset}
          statuses={query.data?.provider_status}
        />
        <FilterPopoverButton stage={key} items={query.data?.candidates} />
        <Refresh
          busy={query.loading}
          onClick={() => {
            query.refresh();
            reload(refresh + 1);
          }}
        />
      </StageToolbar>
      <BrowseTools key={key} stage={key} scope={q} title={titles[branch]} data={query.data}>
        {music && !browseOnlySource && (
          <button className="ml-button sm ghost download-quick" aria-pressed={directOnly}
            title={directOnly ? '点击包含仅外链曲库' : '点击仅显示可直接下载的结果'}
            onClick={() => setStageFilter('audio', {
              ...audio, downloadableOnly: directOnly ? '包含仅外链曲库' : '仅看可下载',
            })}>
            {directOnly && <Check />}仅看可下载
          </button>
        )}
        {netease && <button className="ml-button sm ghost" onClick={() => openSettings('cloud')}>
          <Settings2 />网易云 · {accountStatus}
        </button>}
        {singleMusicSource === 'slskd' && <button className="ml-button sm ghost" onClick={() => openSettings('engines')}>
          <Settings2 />Soulseek {ready ? '就绪' : '未就绪'}
        </button>}
      </BrowseTools>
      <FilterSummary stage={key} />
      <div className="split-view">
        <div className="work-body stack view-swap-enter" key={branch}>
          {!selectedSources && <InlineAlert level="warn" actions={[{
            label: '恢复全部来源', onClick: () => applyFilters(key, changeOption(compare.filters, 'source', 'all')),
          }]}>所选来源均被当前下载条件或引擎配置排除。请调整来源或下载方式。</InlineAlert>}
          {provider === 'japanese_asmr' && !lrc && !japaneseLink && (
            <small className="muted-text">浏览全年龄作品。关键词每次匹配三页目录，也可粘贴作品链接直接定位。
              {japaneseStatus?.ok && japaneseStatus.message && ' 部分目录未能加载，当前只显示已获取的结果。'}
            </small>
          )}
          {provider === 'japanese_asmr' && !lrc && (missingYtDlp || missingFfmpeg) && (
            <InlineAlert level="warn" actions={[{ label: '核心引擎池', onClick: () => openSettings('engines') }]}>
              下载 Japanese ASMR 音频需要安装 yt-dlp 和 FFmpeg。
            </InlineAlert>
          )}
          {netease && failed && !loadingEmpty && (
            <InlineAlert level="warn" actions={[{ label: '重试', onClick: () => reload(refresh + 1) }]}>
              暂时无法读取音乐账号
            </InlineAlert>
          )}
          {browseOnlySource && (
            <InlineAlert
              level="info"
              actions={[
                {
                  label: '搜可下载源',
                  onClick: () => setStageFilter('audio', { ...audio, source: 'all', downloadableOnly: '仅看可下载' }),
                },
              ]}
            >
              当前来源以曲库浏览为主，点击卡片上的「搜可下载源」可一键在可下载来源中匹配同曲。
            </InlineAlert>
          )}
          {music && provider === 'netease' && directOnly && !items.length && !query.loading && (
            <InlineAlert
              level="info"
              actions={[
                {
                  label: '显示全部外链曲目',
                  onClick: () => setStageFilter('audio', { ...audio, downloadableOnly: '包含仅外链曲库' }),
                },
                {
                  label: '搜可下载源',
                  onClick: () => setStageFilter('audio', { ...audio, source: 'all', downloadableOnly: '仅看可下载' }),
                },
                { label: '登录网易云', onClick: () => openSettings('cloud') },
              ]}
            >
              网易云当前未发现免费或已授权可下载曲目，可登录账号、切换全部可下载源或放宽至外链曲库。
            </InlineAlert>
          )}
          {loadingEmpty ? <GridSkeleton /> : <QueryNotice query={query} empty={!items.length} />}
          {!!items.length && query.data && <MediaResults stage={key} data={query.data} selected={work || picked}
            onSelect={(item) => { setPicked(item.provider + ':' + item.id); if (item.provider === 'asmr_one') downloadMedia(item); }} />}
          {!japaneseLink && <SearchPages {...query} count={items.length} total={query.poolTotal}
            hasNext={searchMore || query.hasNext} />}
        </div>
        {branch === 'asmr' && work && <AsmrTreeDrawer key={work} id={work} active={enabled} />}
      </div>
    </section>
  );
}
