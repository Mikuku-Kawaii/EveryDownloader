import { useEffect, useState } from 'react';
import { api, type MusicAccount } from '@/api/client';
import { AsmrTreeDrawer } from '@/components/AsmrTreeDrawer';
import { CoverImage } from '@/components/CoverImage';
import { FilterPopoverButton } from '@/components/FilterPopover';
import { Refresh, SourcePicker, QueryNotice } from '@/components/MediaTools';
import { SearchPages } from '@/components/SearchPages';
import { GridSkeleton } from '@/components/Skeleton';
import { openContextMenu } from '@/components/ui/ContextMenu';
import { InlineAlert } from '@/components/ui/InlineAlert';
import { Segments } from '@/components/ui/Segments';
import { useAppStore, type AudioBranch } from '@/store/useAppStore';
import { accessLabel, copyText, downloadMedia, findDownloadableAudio, isDownloadableMedia, mediaLink } from '@/utils/media';
import { BROWSE_ONLY_MUSIC_SOURCES, MUSIC_SOURCES, SOURCE_NAMES, useMediaSearch } from '@/utils/useMediaSearch';

function matchesDuration(text: string | null | undefined, range: string) {
  if (range === '不限时长') return true;
  if (!text || !/^\d+:\d{2}(:\d{2})?$/.test(text)) return false;
  const seconds = text.split(':').reduce((sum, part) => sum * 60 + Number(part), 0);
  if (range === '不足 30 分钟') return seconds < 1800;
  if (range === '30–60 分钟') return seconds >= 1800 && seconds < 3600;
  return seconds >= 3600;
}

const albums = [...MUSIC_SOURCES, 'slskd'];
const sources = { albums, asmr: ['asmr_one', 'youtube_channels', 'youtube'], podcasts: ['podcasts', 'librivox'] };
const titles = { albums: '音乐 · 专辑 · OST', asmr: 'ASMR 音声', podcasts: '播客与有声书' };

export function AudioStage({ active = true }: { active?: boolean }) {
  const branch = useAppStore((s) => s.audioBranch);
  const key = branch === 'albums' ? 'audio' : branch;
  const q = useAppStore((s) => s.stageSubmittedQueries[key]);
  const nonce = useAppStore((s) => s.stageSearchNonces[key]);
  const { audio, asmr, podcasts } = useAppStore((s) => s.stageFilters);
  const enabled = useAppStore((s) => s.backendOnline) && active;
  const work = useAppStore((s) => s.asmrWorkId);
  const missingYtDlp = useAppStore(
    (s) => s.engines.length > 0 && !s.engines.some((e) => e.name === 'yt-dlp' && e.installed),
  );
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
  const [source, setSource] = useState('all');
  const [account, setAccount] = useState<MusicAccount | null>(null);
  const [failed, setFailed] = useState(false);
  const [refresh, reload] = useState(0);
  const [picked, setPicked] = useState('');
  useEffect(() => {
    if (!enabled) return;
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
  }, [enabled, refresh]);
  const music = branch === 'albums';
  const spoken = branch === 'podcasts' ? podcasts : asmr;
  const provider = music ? audio.source : sources[branch].includes(source) ? source : 'all';
  const directOnly = music && audio.downloadableOnly !== '包含仅外链曲库';
  const browseOnlySource = music && BROWSE_ONLY_MUSIC_SOURCES.has(provider);
  const effectiveDirectOnly = directOnly && !browseOnlySource;
  const lrc = branch === 'asmr' && asmr.lrcOnly !== '全部作品';
  const selectedSources = lrc
    ? 'asmr_one'
    : provider === 'all'
      ? sources[branch]
          .filter((id) => id !== 'slskd' || ready)
          .filter((id) => !(music && effectiveDirectOnly && BROWSE_ONLY_MUSIC_SOURCES.has(id)))
          .filter((id) => !(branch === 'asmr' && id === 'youtube' && missingYtDlp))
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
      direct_only: effectiveDirectOnly || undefined,
    },
    selectedSources,
    { enabled, retryKey: nonce },
  );
  const rows = query.data?.items || [];
  const items = music ? rows : rows.filter((item) => matchesDuration(item.metadata.duration_text, spoken.duration));
  const connected = !failed && account?.status === 'connected';
  const accountStatus = failed || !account ? '未连接' : connected ? '已登录' : account.status === 'expired' ? '已过期' : '未登录';
  const loadingEmpty = query.loading && !items.length;
  return (
    <section className="workbench">
      <div className="stage-toolbar audio-tools">
        <Segments variant="tabs" ariaLabel="音频分类">
          {(Object.keys(titles) as AudioBranch[]).map((name) => (
            <button
              aria-pressed={branch === name}
              key={name}
              onClick={() => {
                setAudioBranch(name);
                setSource('all');
              }}
            >
              {titles[name]}
            </button>
          ))}
        </Segments>
        <SourcePicker
          value={lrc ? 'asmr_one' : provider}
          change={(name) => {
            if (music) setStageFilter('audio', { ...audio, source: name });
            else {
              setSource(name);
              if (lrc && name !== 'asmr_one') setStageFilter('asmr', { ...asmr, lrcOnly: '全部作品' });
            }
          }}
          sources={sources[branch]}
          statuses={query.data?.provider_status}
        />
        <button className={'badge dot ' + (connected ? 'success' : '')} onClick={() => openSettings('cloud')}>
          网易云 · {accountStatus}
        </button>
        {music && (
          <button
            className={'badge dot ' + (directOnly ? 'success' : '')}
            aria-pressed={directOnly}
            title={
              directOnly
                ? '当前仅显示可直接下载的音频结果，点击可包含仅外链曲库'
                : '当前包含仅外链试听/官网结果，点击切换为仅看可下载'
            }
            onClick={() =>
              setStageFilter('audio', {
                ...audio,
                downloadableOnly: directOnly ? '包含仅外链曲库' : '仅看可下载',
              })
            }
          >
            仅看可下载
          </button>
        )}
        <button className={'badge dot soul ' + (ready ? 'success' : '')} onClick={() => openSettings('engines')}>
          Soulseek {ready ? '就绪' : '未就绪'}
        </button>
        <FilterPopoverButton stage={key} />
        <Refresh
          busy={query.loading}
          onClick={() => {
            query.refresh();
            reload(refresh + 1);
          }}
        />
      </div>
      <div className="split-view">
        <div className="work-body stack view-swap-enter" key={branch}>
          <div className="line">
            <h2>{titles[branch]}</h2>
            <small>{items.length} 部作品</small>
          </div>
          {failed && !loadingEmpty && (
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
          {!!items.length && <div className="audio-grid">
            {items.map((item) => {
              const meta = item.metadata;
              const label = accessLabel(item);
              const downloadable = isDownloadableMedia(item);
              const externalAudio = music && !downloadable;
              const actionText = externalAudio ? '搜可下载源' : label;
              const link = mediaLink(item);
              const tree = item.provider === 'asmr_one';
              const runPrimary = () => (externalAudio ? findDownloadableAudio(item) : downloadMedia(item));
              const selected = tree
                ? work === String(meta.rj_code || item.download_payload.work_id || item.id)
                : picked === item.id;
              const choose = () => {
                setPicked(item.id);
                if (tree) downloadMedia(item);
              };
              return (
                <article
                  key={item.id}
                  className="ed-card media-tile"
                  tabIndex={0}
                  data-picked={selected}
                  onClick={choose}
                  onKeyDown={(e) => {
                    if (e.target === e.currentTarget && ['Enter', ' '].includes(e.key)) {
                      e.preventDefault();
                      choose();
                    }
                  }}
                  onContextMenu={(e) =>
                    openContextMenu(e, [
                      ...(externalAudio
                        ? [
                            { label: '搜可下载源', onClick: () => findDownloadableAudio(item) },
                            { label, onClick: () => downloadMedia(item) },
                          ]
                        : [{ label: label === '可直下' ? '下载' : label, onClick: () => downloadMedia(item) }]),
                      { label: '复制链接', disabled: !link, onClick: () => void copyText(link) },
                      { label: '复制标题', onClick: () => void copyText(item.title) },
                    ])
                  }
                >
                  <div className="tile-art">
                    <CoverImage
                      src={item.cover_url}
                      alt={item.title}
                      kind={branch === 'asmr' ? 'asmr' : 'audio'}
                      withScrim={false}
                    />
                    <span className="overlay-label">
                      {meta.rj_code || SOURCE_NAMES[item.provider] || item.provider}
                    </span>
                    {meta.duration_text && (
                      <span className="overlay-label bottom numeric">{meta.duration_text}</span>
                    )}
                  </div>
                  <div className="tile-caption">
                    <strong className="ellipsis" title={item.title}>
                      {item.title}
                    </strong>
                    <small className="ellipsis">
                      {[meta.circle || meta.artist || item.subtitle, meta.cv_list?.join('、')]
                        .filter(Boolean)
                        .join(' · ') || item.size_text}
                    </small>
                    <div className="line">
                      <span className="mini-tag">
                        {meta.formats?.[0] || item.quality_tags[0] || SOURCE_NAMES[item.provider] || item.provider}
                      </span>
                      {meta.has_lrc && <small className="success-text">含 LRC</small>}
                      {externalAudio && <small className="muted-text">仅外链</small>}
                      <button
                        className="ml-button ghost sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          runPrimary();
                        }}
                      >
                        {actionText}
                      </button>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>}
          <SearchPages {...query} count={rows.length} />
        </div>
        {branch === 'asmr' && work && <AsmrTreeDrawer key={work} id={work} active={enabled} />}
      </div>
    </section>
  );
}
