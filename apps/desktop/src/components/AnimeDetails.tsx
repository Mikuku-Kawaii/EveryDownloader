import { useCallback, useState } from 'react';
import { Copy, Plus, Rss, Trash2 } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import { useViewQuery } from '@/utils/useViewQuery';
import { copyText } from '@/utils/media';
import { formatDateTime } from '@/utils/format';
import { CoverImage } from './CoverImage';
import { DenseTorrentRow } from './MediaTools';
import { BangumiDetailSkeleton } from './Skeleton';
import { InspectorPanel } from './ui/InspectorPanel';
import { Select } from './ui/Select';
import { InlineAlert } from './ui/InlineAlert';
import { ConfirmDialog } from './ui/ConfirmDialog';
import { EmptyState } from './ui/EmptyState';

export function AnimeDetails({
  id,
  source,
  active,
  close,
}: {
  id: string;
  source?: string;
  active: boolean;
  close: () => void;
}) {
  const query = useViewQuery(
    'anime:detail:' + (source || 'auto') + ':' + id,
    useCallback((refresh) => api.bangumiDetail(id, refresh, source), [id, source]),
    { enabled: active },
  );
  const detail = query.data;
  const interval = useAppStore((s) => s.settings.rss_interval_minutes);
  const rss = useAppStore((s) => s.rssList);
  const [group, setGroup] = useState('');
  const [term, setTerm] = useState('');
  const [quality, setQuality] = useState('');
  const [lang, setLang] = useState('');
  const [busy, setBusy] = useState(false);
  const chosen = detail?.subgroups.find((g) => g.id === group);
  const feed = chosen?.rss_url || (!chosen && detail?.rss_url);
  const subscribed = rss.some((s) => s.feed_url === feed);
  const include = [quality, lang]
    .filter(Boolean)
    .map((v) => '(?=.*' + v + ')')
    .join('');
  const rows =
    detail?.torrents.filter((item) => {
      const text = [item.title, ...item.quality_tags, item.metadata.subgroup].join(' ');
      return (
        (!chosen || chosen.name === item.metadata.subgroup || String(item.metadata.subgroup_id) === group) &&
        text.toLowerCase().includes(term.trim().toLowerCase()) &&
        new RegExp(include, 'i').test(text)
      );
    }) || [];
  async function subscribe() {
    if (!detail || !feed) return;
    const { refreshRss, showToast } = useAppStore.getState();
    setBusy(true);
    try {
      await api.createRss({
        title: detail.title,
        subgroup: chosen?.name || '全部字幕组',
        feed_url: feed,
        include_regex: include,
        exclude_regex: '',
        schedule_hint: detail.day_label,
      });
      await refreshRss();
      showToast('已订阅 ' + detail.title, 'success');
    } catch (error) {
      showToast(error instanceof Error ? error.message : '订阅失败', 'error');
    } finally {
      setBusy(false);
    }
  }
  return (
    <InspectorPanel
      title="番剧详情"
      onClose={close}
      footer={
        detail && (
          <div className="stack-sm">
            <div className="line">
              <Rss size={15} className="warning-text" />
              <strong className="grow">RSS 自动追番</strong>
              <small>每 {interval} 分钟同步</small>
            </div>
            <small>
              包含规则　<code>{include || '不限'}</code>
            </small>
            <button disabled={!feed || subscribed || busy} className="ml-button primary" onClick={subscribe}>
              {subscribed ? '已订阅' : chosen ? '一键订阅该字幕组 RSS' : '订阅全部字幕组 RSS'}
            </button>
          </div>
        )
      }
    >
      {query.loading && !detail && <BangumiDetailSkeleton />}
      {(query.error || detail?.is_fallback) && (
        <InlineAlert level="warn" actions={[{ label: '重试', onClick: query.refresh }]}>
          {query.error?.message || detail?.message || '当前为离线快照'}
        </InlineAlert>
      )}
      {detail && (
        <div className="stack">
          <div className="meta-block">
            <span className="detail-art">
              <CoverImage alt={detail.title} src={detail.cover_url} withScrim={false} />
            </span>
            <div className="stack-sm">
              <h2>{detail.title}</h2>
              <small>{detail.day_label}</small>
              <span className="badge">Mikan</span>
            </div>
          </div>
          <div className="panel-heading">
            <strong>字幕组</strong>
            <small>共 {detail.subgroups.length} 组</small>
          </div>
          <div className="chips">
            <button aria-pressed={!chosen} onClick={() => setGroup('')}>
              全部
            </button>
            {detail.subgroups.map((g) => (
              <button key={g.id} aria-pressed={g.id === group} onClick={() => setGroup(g.id)}>
                {g.name} ({g.count})
              </button>
            ))}
          </div>
          <div className="line">
            <Select size="sm" ariaLabel="分集画质" value={quality} onChange={setQuality} options={[
              { value: '', label: '全部画质' },
              { value: '(2160[Pp]|4[Kk])', label: '4K' },
              { value: '1080[Pp]', label: '1080P' },
              { value: '720[Pp]', label: '720P' },
            ]} />
            <Select size="sm" ariaLabel="分集语言" value={lang} onChange={setLang} options={[
              { value: '', label: '全部语言' },
              { value: '(简|CHS|GB)', label: '简体中文' },
              { value: '(繁|CHT|BIG5)', label: '繁体中文' },
              { value: '(双语|雙語|简日|繁日)', label: '双语' },
              { value: '(英|ENG)', label: '英文' },
            ]} />
            <button
              className="ml-button sm ghost"
              onClick={() => {
                setLang('');
                setQuality('');
                setTerm('');
                setGroup('');
              }}
            >
              重置
            </button>
          </div>
          <input
            type="search"
            aria-label="搜索分集"
            placeholder="搜索分集或发布标题"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
          />
          <strong>匹配资源 {rows.length}</strong>
          <div role="table">
            {rows.map((item) => (
              <DenseTorrentRow key={item.id} item={item} compact />
            ))}
          </div>
        </div>
      )}
    </InspectorPanel>
  );
}

export function RssList() {
  const items = useAppStore((s) => s.rssList);
  const interval = useAppStore((s) => s.settings.rss_interval_minutes);
  const { toggleRssEnabled, deleteRss, syncRssNow, setRssAddDialogOpen } = useAppStore.getState();
  const [confirm, setConfirm] = useState('');
  const [syncing, setSyncing] = useState(false);
  const confirmTarget = items.find((s) => s.id === confirm) ?? null;
  return (
    <div className="work-body stack">
      <div className="line">
        <h2>自动追番</h2>
        <small className="grow">每 {interval} 分钟检查一次</small>
        <button
          className="ml-button sm"
          disabled={syncing}
          onClick={async () => {
            setSyncing(true);
            await syncRssNow();
            setSyncing(false);
          }}
        >
          {syncing ? '正在同步' : '立即同步'}
        </button>
        <button className="ml-button primary sm" onClick={() => setRssAddDialogOpen(true)}>
          <Plus />
          新增订阅
        </button>
      </div>
      <div className="ed-card">
        {!items.length && (
          <EmptyState title="还没有追番订阅" icon={Rss} description="从番剧详情订阅字幕组，或直接添加 RSS 链接。" />
        )}
        {items.map((s) => (
          <article className="list-entry stack-sm" key={s.id}>
            <div className="line">
              <div className="grow stack-xs">
                <strong>{s.title}</strong>
                <small>
                  {s.subgroup} · 最新集 {s.latest_episode || '—'} · {s.status_text}
                </small>
              </div>
              <label>
                <input
                  type="checkbox"
                  role="switch"
                  checked={s.enabled}
                  onChange={() => void toggleRssEnabled(s.id, !s.enabled)}
                />
                启用
              </label>
              <button className="ml-button sm" onClick={() => void copyText(s.feed_url)}>
                <Copy />
                复制 RSS
              </button>
              <button className="icon-btn-30" aria-label={'删除订阅 ' + s.title} onClick={() => setConfirm(s.id)}>
                <Trash2 />
              </button>
            </div>
            <div className="chips">
              <span className="mini-tag">包含 {s.include_regex || '不限'}</span>
              <span className="mini-tag">排除 {s.exclude_regex || '无'}</span>
              <small>上次同步 {formatDateTime(s.last_synced_at)}</small>
            </div>
          </article>
        ))}
      </div>
      <ConfirmDialog
        open={Boolean(confirmTarget)}
        title="删除追番订阅"
        description={confirmTarget ? `删除「${confirmTarget.title}」的订阅？已下载文件会保留。` : ''}
        confirmLabel="确认删除"
        tone="danger"
        onCancel={() => setConfirm('')}
        onConfirm={() => {
          const targetId = confirmTarget?.id;
          setConfirm('');
          if (targetId) void deleteRss(targetId);
        }}
      />
    </div>
  );
}
