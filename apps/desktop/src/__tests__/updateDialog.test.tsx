import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '@/App';
import { api } from '@/api/client';
import { Segments } from '@/components/ui/Segments';
import { DEFAULT_SETTINGS, useAppStore } from '@/store/useAppStore';

const initial = useAppStore.getInitialState();

const sampleUpdate = {
  ok: true,
  status: 'available' as const,
  current_version: '1.1.3',
  latest_version: '1.2.0',
  update_available: true,
  repo: 'Mikuku-Kawaii/EveryDownloader',
  release_name: 'Every Downloader v1.2.0',
  release_notes: '## 本次更新\n- 新增自动更新二级弹窗\n- 优化分段切换控件动效',
  published_at: '2026-12-20T08:00:00Z',
  release_url: 'https://github.com/Mikuku-Kawaii/EveryDownloader/releases/tag/v1.2.0',
  asset_name: 'Every Downloader_1.2.0_x64_zh-CN.msi',
  asset_size: 28 * 1024 * 1024,
  download_url: 'https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/EveryDownloader.msi',
  sha256: 'a'.repeat(64),
  downloaded_path: null,
  checked_at: '2026-12-20T08:01:00Z',
  message: '发现新版本 v1.2.0',
};

beforeEach(() => {
  window.localStorage.clear();
  useAppStore.setState({ ...initial, dismissedUpdateVersion: null }, true);
  vi.spyOn(api, 'health').mockImplementation(() => new Promise(() => {}));
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('测试中未连接本地服务')));
});

describe('自动更新二级弹窗与分段控制器', () => {
  it('启动检测发现新版本时自动弹出二级界面，支持跳过与侧栏重新唤起及完整下载安装流程', async () => {
    const checkSpy = vi.spyOn(api, 'checkAppUpdate').mockResolvedValue(sampleUpdate);
    const downloadSpy = vi.spyOn(api, 'downloadAppUpdate').mockResolvedValue({
      state: 'ready',
      version: '1.2.0',
      asset_name: sampleUpdate.asset_name,
      downloaded_bytes: sampleUpdate.asset_size,
      total_bytes: sampleUpdate.asset_size,
      progress: 100,
      speed_bps: 0,
      file_path: 'C:\\Users\\demo\\AppData\\Roaming\\EveryDownloader\\updates\\EveryDownloader.msi',
      sha256_verified: true,
      message: '安装包已就绪，点击「立即安装并重启」即可完成更新',
    });
    const installSpy = vi.spyOn(api, 'installAppUpdate').mockResolvedValue({
      ok: true,
      msi_path: 'C:\\Users\\demo\\AppData\\Roaming\\EveryDownloader\\updates\\EveryDownloader.msi',
      message: '已启动更新安装向导，请按向导提示完成升级',
    });

    render(<App />);
    await act(async () => {
      await useAppStore.getState().checkAppUpdate({
        refresh: false,
        silent: true,
        openModalOnAvailable: true,
      });
    });

    expect(checkSpy).toHaveBeenCalledWith(false);
    const dialog = await screen.findByRole('dialog', { name: '发现新版本' });
    expect(dialog).toHaveAttribute('open');
    expect(within(dialog).getByText('v1.1.3')).toBeVisible();
    expect(within(dialog).getByText('v1.2.0')).toBeVisible();
    expect(within(dialog).getByText('本次更新')).toBeVisible();
    expect(within(dialog).getByText('新增自动更新二级弹窗')).toBeVisible();
    expect(within(dialog).getByText('SHA-256 校验')).toBeVisible();

    // 稍后提醒关闭弹窗，侧栏底部仍保留可重新唤起的更新入口
    fireEvent.click(within(dialog).getByRole('button', { name: '稍后提醒' }));
    await waitFor(() => expect(useAppStore.getState().updateDialogOpen).toBe(false));
    const sidebarTrigger = screen.getByRole('button', { name: '发现新版本 v1.2.0' });
    expect(sidebarTrigger).toBeVisible();

    // 再次点击侧栏入口打开弹窗，测试跳过此版本持久化
    fireEvent.click(sidebarTrigger);
    const reopened = await screen.findByRole('dialog', { name: '发现新版本' });
    fireEvent.click(within(reopened).getByRole('button', { name: '跳过此版本' }));
    expect(window.localStorage.getItem('ed-dismissed-update-version')).toBe('1.2.0');
    expect(useAppStore.getState().updateDialogOpen).toBe(false);

    // 再次静默检查同版本时不自动打扰弹窗
    await act(async () => {
      await useAppStore.getState().checkAppUpdate({
        refresh: false,
        silent: true,
        openModalOnAvailable: true,
      });
    });
    expect(useAppStore.getState().updateDialogOpen).toBe(false);

    // 手动检查更新即使此前跳过仍可正常弹出，并执行下载与安装
    await act(async () => {
      await useAppStore.getState().checkAppUpdate({
        refresh: true,
        silent: false,
        openModalOnAvailable: true,
      });
    });
    const activeDialog = await screen.findByRole('dialog', { name: '发现新版本' });
    fireEvent.click(within(activeDialog).getByRole('button', { name: '立即下载更新' }));
    await waitFor(() => expect(downloadSpy).toHaveBeenCalledOnce());

    const installBtn = await within(activeDialog).findByRole('button', { name: '立即安装并重启' });
    fireEvent.click(installBtn);
    await waitFor(() => expect(installSpy).toHaveBeenCalledOnce());
    expect(DEFAULT_SETTINGS.auto_check_updates).toBe(true);
  });

  it('Segments 支持方向键、Home 与 End 键盘导航并更新激活态', () => {
    function Demo() {
      const [tab, setTab] = useState<'a' | 'b' | 'c'>('a');
      return (
        <Segments ariaLabel="示例切换">
          <button type="button" aria-pressed={tab === 'a'} onClick={() => setTab('a')}>
            第一项
          </button>
          <button type="button" aria-pressed={tab === 'b'} onClick={() => setTab('b')}>
            第二项
          </button>
          <button type="button" aria-pressed={tab === 'c'} onClick={() => setTab('c')}>
            第三项
          </button>
        </Segments>
      );
    }

    render(<Demo />);
    const first = screen.getByRole('button', { name: '第一项' });
    const second = screen.getByRole('button', { name: '第二项' });
    const third = screen.getByRole('button', { name: '第三项' });

    first.focus();
    fireEvent.keyDown(first, { key: 'ArrowRight' });
    expect(second).toHaveAttribute('aria-pressed', 'true');
    expect(second).toHaveFocus();

    fireEvent.keyDown(second, { key: 'End' });
    expect(third).toHaveAttribute('aria-pressed', 'true');
    expect(third).toHaveFocus();

    fireEvent.keyDown(third, { key: 'Home' });
    expect(first).toHaveAttribute('aria-pressed', 'true');
    expect(first).toHaveFocus();

    fireEvent.keyDown(first, { key: 'ArrowLeft' });
    expect(third).toHaveAttribute('aria-pressed', 'true');
    expect(third).toHaveFocus();
  });
});
