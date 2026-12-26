import { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { api } from '@/api/client';
import { useAppStore } from '@/store/useAppStore';
import { attachDialogLightDismissFallback } from '@/utils/dialogFallback';

const quality = '1080P';
const language = '简|CHS|简繁';
const combined = '^(?=.*' + quality + ')(?=.*(?:' + language + '))';
const excludePreset = '繁体|CHT|BIG5|720P';

function includePreset(withQuality: boolean, withLanguage: boolean) {
  if (withQuality && withLanguage) return combined;
  if (withQuality) return quality;
  return withLanguage ? language : '';
}

export function RssAddDialog() {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const interval = useAppStore((s) => s.settings.rss_interval_minutes);
  const open = useAppStore((s) => s.rssAddDialogOpen);
  const setOpen = useAppStore((s) => s.setRssAddDialogOpen);
  const refreshRss = useAppStore((s) => s.refreshRss);
  const showToast = useAppStore((s) => s.showToast);

  const [title, setTitle] = useState('');
  const [subgroup, setSubgroup] = useState('LoliHouse');
  const [feedUrl, setFeedUrl] = useState('');
  const [includeRegex, setIncludeRegex] = useState(quality);
  const [excludeRegex, setExcludeRegex] = useState('');
  const hasQuality = includeRegex === quality || includeRegex === combined;
  const hasLanguage = includeRegex === language || includeRegex === combined;
  const [scheduleHint, setScheduleHint] = useState('每周更新');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    return attachDialogLightDismissFallback(dlg);
  }, []);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open) {
      if (!dlg.open) {
        dlg.showModal();
        dlg.focus({ preventScroll: true });
      }
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || !feedUrl.trim()) {
      showToast('请填写番剧标题和 Mikan RSS 地址', 'warn');
      return;
    }
    setSaving(true);
    try {
      await api.createRss({
        title: title.trim(),
        subgroup: subgroup.trim() || '全部字幕组',
        feed_url: feedUrl.trim(),
        include_regex: includeRegex.trim(),
        exclude_regex: excludeRegex.trim(),
        schedule_hint: scheduleHint.trim() || '定时同步',
      });
      await refreshRss();
      showToast(`已添加追番订阅：${title.trim()}`, 'success');
      setTitle('');
      setFeedUrl('');
      setExcludeRegex('');
      setOpen(false);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '添加订阅失败', 'error');
    } finally {
      setSaving(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      tabIndex={-1}
      className="ml-dialog"
      style={{ inlineSize: 'min(34rem, calc(100% - 2rem))' }}
      {...({ closedby: 'any' } as Record<string, unknown>)}
      aria-labelledby="rssAddTitle"
      onClose={() => setOpen(false)}
    >
      <div className="ml-dialog-head">
        <h2 id="rssAddTitle" style={{ fontSize: 15 }}>
          添加 Mikan RSS 自动追番
        </h2>
        <button type="button" className="icon-btn-30" aria-label="关闭" onClick={() => setOpen(false)}>
          <X />
        </button>
      </div>

      <form onSubmit={(e) => void handleSubmit(e)}>
        <div className="ml-dialog-body">
          <label className="ml-field">
            <span>番剧与规则名称</span>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="例如：胆大党 · ANi 1080P"
              required
            />
          </label>

          <label className="ml-field">
            <span>Mikan RSS Feed URL</span>
            <input
              type="url"
              value={feedUrl}
              onChange={(e) => setFeedUrl(e.target.value)}
              placeholder="https://mikanani.me/RSS/Bangumi?bangumiId=..."
              required
            />
          </label>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <label className="ml-field">
              <span>字幕组</span>
              <input
                type="text"
                value={subgroup}
                onChange={(e) => setSubgroup(e.target.value)}
                placeholder="LoliHouse / ANi"
              />
            </label>
            <label className="ml-field">
              <span>更新周期标注</span>
              <input
                type="text"
                value={scheduleHint}
                onChange={(e) => setScheduleHint(e.target.value)}
                placeholder="周四更新"
              />
            </label>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <label className="ml-field">
              <span>包含关键词 / 正则（可选）</span>
              <input
                type="text"
                value={includeRegex}
                onChange={(e) => setIncludeRegex(e.target.value)}
                placeholder="1080P|HEVC"
              />
            </label>
            <label className="ml-field">
              <span>排除关键词 / 正则（可选）</span>
              <input
                type="text"
                value={excludeRegex}
                onChange={(e) => setExcludeRegex(e.target.value)}
                placeholder="繁体|CHT|720P"
              />
            </label>
          </div>

          <div className="browse-quick rss-quick" role="group" aria-label="快捷筛选">
            <strong>快捷筛选</strong>
            <button
              type="button"
              className="ml-button sm ghost"
              aria-pressed={hasQuality}
              onClick={() => setIncludeRegex(includePreset(!hasQuality, hasLanguage))}
            >
              仅 1080P
            </button>
            <button
              type="button"
              className="ml-button sm ghost"
              aria-pressed={hasLanguage}
              onClick={() => setIncludeRegex(includePreset(hasQuality, !hasLanguage))}
            >
              仅简中/双语
            </button>
            <button
              type="button"
              className="ml-button sm ghost"
              aria-pressed={excludeRegex === excludePreset}
              onClick={() => setExcludeRegex(excludeRegex === excludePreset ? '' : excludePreset)}
            >
              排除繁体与 720P
            </button>
            <button type="button" className="ml-button sm ghost push" disabled={!includeRegex && !excludeRegex}
              onClick={() => { setIncludeRegex(''); setExcludeRegex(''); }}>清空筛选</button>
          </div>
        </div>

        <div className="ml-dialog-footer">
          <span style={{ fontSize: 12, color: 'var(--ed-text-muted)' }}>每 {interval} 分钟检查一次更新</span>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="ml-button" onClick={() => setOpen(false)}>
              取消
            </button>
            <button type="submit" className="ml-button primary" disabled={saving}>
              {saving ? '添加中…' : '保存订阅'}
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
