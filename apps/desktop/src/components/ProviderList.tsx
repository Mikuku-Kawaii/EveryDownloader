import { useState } from 'react';
import { Activity, ChevronRight, RefreshCw } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import { ANIME_SOURCES, MOVIE_SOURCES, SOURCE_NAMES } from '@/utils/useMediaSearch';
import type { ProviderDiagnosticItem } from '@/types/api';
import { InlineAlert } from './ui/InlineAlert';
import { SourceHealthPill } from './ui/SourceHealthPill';

const channels: Record<string, string> = {
  direct: '直连',
  proxy: '代理',
  proxy_or_direct: '自动',
  system: '系统代理',
  local: '本机',
};

export function ProviderList({ compact = false }: { compact?: boolean }) {
  const health = useAppStore((s) => s.providerHealthSnapshot);
  const reports = useAppStore((s) => s.sourceReports);
  const { refreshProviders: refresh, openSettings, showToast } = useAppStore.getState();
  const [pending, setPending] = useState('');
  const [detail, setDetail] = useState('');
  const all: ProviderDiagnosticItem[] = health?.providers.length
    ? health.providers
    : Object.entries(reports).map(([id, status]) => ({
        ...status,
        status: status.status || (status.ok ? 'healthy' : 'offline'),
        id,
        name: SOURCE_NAMES[id] || id,
        category: '',
        channel: '',
        access_mode: '',
        fallback_alternatives: [],
      }));
  const items = compact ? all.slice(0, 8) : all;
  const count = (...keys: string[]) => all.filter((item) => keys.includes(item.status)).length;
  async function probe(id: string) {
    if (pending) return;
    setPending(id);
    try {
      if (!health?.providers.length) {
        const category = ANIME_SOURCES.includes(id) ? 'anime' : MOVIE_SOURCES.includes(id) ? 'movie' : 'audio';
        const subtype = ['asmr_one', 'youtube_channels', 'youtube', 'podcasts', 'librivox'].includes(id)
          ? 'asmr'
          : undefined;
        const result = await api.search({ category, subtype, provider: id, q: '', refresh: true });
        useAppStore.getState().recordSources(result.provider_status);
      } else {
        const { provider } = await api.probeProvider(id);
        useAppStore.setState((s) => ({
          providerHealthSnapshot: s.providerHealthSnapshot && {
            ...s.providerHealthSnapshot,
            providers: s.providerHealthSnapshot.providers.map((p) => (p.id === id ? provider : p)),
          },
        }));
        showToast(
          provider.message || (provider.ok ? '来源探测成功' : '来源暂不可用'),
          provider.ok ? 'success' : 'warn',
        );
      }
    } catch (e) {
      showToast(e instanceof Error ? e.message : '复测失败', 'warn');
    } finally {
      setPending('');
    }
  }
  const name = (p: ProviderDiagnosticItem) => SOURCE_NAMES[p.id] || p.name || p.id;
  const issue =
    items.find(
      (p) => !p.ok && !['slskd', 'khinsider', 'zimuku', 'opensubtitles'].includes(p.id) && p.status !== 'auth_required',
    ) ||
    all.find(
      (p) =>
        !p.ok &&
        !['slskd', 'khinsider', 'zimuku', 'opensubtitles'].includes(p.id) &&
        !['auth_required', 'proxy_required'].includes(p.status),
    );
  const alternatives = items.find((p) => p.id === detail);
  return (
    <section className={compact ? 'ed-card dashboard-panel' : 'stack'}>
      <header className="line wrap">
        <h2>
          <Activity size={16} />
          数据源实时健康
        </h2>
        {compact ? (
          <button className="ml-button sm ghost push" onClick={() => openSettings('engines')}>
            查看全部
            <ChevronRight />
          </button>
        ) : (
          <>
            <small>
              {count('healthy')} 在线 · {count('degraded')} 慢速 · {count('auth_required')} 需账号 ·{' '}
              {count('blocked', 'circuit_open')} 受限
            </small>
            <button className="ml-button sm push" onClick={refresh}>
              <RefreshCw />
              刷新状态
            </button>
          </>
        )}
      </header>
      {items.length ? (
        <div className={compact ? 'provider-grid' : 'ed-card diagnostics'}>
          {items.map((p) => (
            <div key={p.id} data-status={p.status} title={p.message || name(p)}>
              <span className="ellipsis">{name(p)}</span>
              {!compact && <SourceHealthPill status={p.status} message={p.message} />}
              <span className="numeric">{p.latency_ms == null ? '—' : p.latency_ms + ' ms'}</span>
              {!compact && (
                <>
                  <small className="ellipsis">{channels[p.channel] || p.channel || '—'}</small>
                  <div className="actions">
                    <button className="ml-button sm ghost" disabled={!!pending} onClick={() => void probe(p.id)}>
                      {pending === p.id ? '复测中' : '复测'}
                    </button>
                    {p.status === 'auth_required' && (
                      <button
                        className="ml-button sm"
                        onClick={() =>
                          openSettings(
                            ['tmdb', 'bilibili', 'subhd'].includes(p.id)
                              ? 'integrations'
                              : p.id === 'slskd'
                                ? 'engines'
                                : 'cloud',
                          )
                        }
                      >
                        去配置
                      </button>
                    )}
                    {['degraded', 'proxy_required'].includes(p.status) && (
                      <button className="ml-button sm" onClick={() => openSettings('network')}>
                        切代理
                      </button>
                    )}
                    {['blocked', 'circuit_open', 'offline'].includes(p.status) && (
                      <button className="ml-button sm" onClick={() => setDetail(detail === p.id ? '' : p.id)}>
                        看替代源
                      </button>
                    )}
                  </div>
                </>
              )}
            </div>
          ))}
        </div>
      ) : (
        <InlineAlert actions={[{ label: '刷新', onClick: refresh }]}>尚未取得来源回执</InlineAlert>
      )}
      {compact && issue && (
        <InlineAlert level="warn" actions={[{ label: '重试', onClick: () => void probe(issue.id) }]}>
          {name(issue)} · {issue.message || '暂不可用'}
        </InlineAlert>
      )}
      {alternatives && (
        <InlineAlert>
          {name(alternatives)} ·{' '}
          {alternatives.fallback_alternatives?.map((id) => SOURCE_NAMES[id] || id).join('、') ||
            '暂无已配置的替代源'}
        </InlineAlert>
      )}
      {!compact && (
        <small>
          受限来源可切换到其他来源。KHInsider → Zophar、OC ReMix　·　Zimuku → OpenSubtitles v3、迅雷字幕
        </small>
      )}
    </section>
  );
}
