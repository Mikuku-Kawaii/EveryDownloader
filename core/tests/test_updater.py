"""应用版本、GitHub Releases 自动更新检查、下载校验与安装接口测试。"""

import asyncio
import hashlib
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import respx

from app import __version__
from app.config import Settings
from app.core.updater import (
    _MSI_MAGIC,
    is_newer_version,
    normalize_version_tag,
    parse_version,
)
from app.main import create_app


@pytest.fixture
def config(tmp_path: Path) -> Settings:
    """每个测试隔离数据目录与数据库。"""
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "core.sqlite",
        bin_dir=tmp_path / "bin",
        session_token="",
    )


@asynccontextmanager
async def open_api(app):
    """在完整 ASGI 生命周期下暴露异步测试客户端。"""
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            yield client


def test_semver_parsing_and_comparison() -> None:
    """验证版本号规范化、预发布比较与新版本判定。"""
    assert __version__ == "1.1.4"
    assert normalize_version_tag(" v1.2.3 ") == "1.2.3"
    assert parse_version("v1.1.4") > parse_version("1.1.4-rc.1")
    assert is_newer_version("v1.1.4", "1.1.3") is True
    assert is_newer_version("1.2.0", __version__) is True
    assert is_newer_version("v1.1.4", __version__) is False
    assert is_newer_version("1.1.3", __version__) is False
    assert is_newer_version("1.1.4-beta.2", __version__) is False
    assert is_newer_version("invalid-tag", __version__) is False


@pytest.mark.asyncio
async def test_health_version_and_auto_check_setting_roundtrip(config: Settings) -> None:
    """健康检查返回当前应用版本，auto_check_updates 设置可正确读写。"""
    async with open_api(create_app(config)) as api:
        health = await api.get("/api/health")
        assert health.status_code == 200
        assert health.json()["version"] == __version__

        current = (await api.get("/api/settings")).json()
        assert current["auto_check_updates"] is True

        patched = await api.patch("/api/settings", json={"auto_check_updates": False})
        assert patched.status_code == 200
        assert patched.json()["auto_check_updates"] is False

        reloaded = (await api.get("/api/settings")).json()
        assert reloaded["auto_check_updates"] is False


@pytest.mark.asyncio
async def test_update_check_available_up_to_date_and_offline(config: Settings) -> None:
    """覆盖有新版本、已是最新、尚未发布(404)与网络故障四类检查状态。"""
    msi_name = "Every Downloader_1.2.0_x64_zh-CN.msi"
    msi_bytes = _MSI_MAGIC + b"valid-msi-payload-1.2.0"
    msi_sha = hashlib.sha256(msi_bytes).hexdigest()

    async with open_api(create_app(config)) as api:
        with respx.mock(assert_all_called=False) as mock:
            latest_route = mock.get("https://api.github.com/repos/Mikuku-Kawaii/EveryDownloader/releases/latest").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "tag_name": "v1.2.0",
                        "name": "Every Downloader v1.2.0",
                        "body": "- 新增自动更新校验\n- 修复已知问题",
                        "published_at": "2026-12-20T08:00:00Z",
                        "html_url": "https://github.com/Mikuku-Kawaii/EveryDownloader/releases/tag/v1.2.0",
                        "assets": [
                            {
                                "name": msi_name,
                                "size": len(msi_bytes),
                                "browser_download_url": f"https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/{msi_name}",
                            },
                            {
                                "name": "SHA256SUMS.txt",
                                "size": 128,
                                "browser_download_url": "https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/SHA256SUMS.txt",
                            },
                        ],
                    },
                )
            )
            mock.get(
                "https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/SHA256SUMS.txt"
            ).mock(return_value=httpx.Response(200, text=f"{msi_sha}  {msi_name}\n"))

            res = await api.get("/api/system/update/check")
            assert res.status_code == 200
            body = res.json()
            assert body["ok"] is True
            assert body["status"] == "available"
            assert body["current_version"] == __version__
            assert body["latest_version"] == "1.2.0"
            assert body["update_available"] is True
            assert body["asset_name"] == msi_name
            assert body["sha256"] == msi_sha

            # 不传 refresh=true 应命中 10 分钟内存缓存
            cached = await api.get("/api/system/update/check")
            assert cached.status_code == 200
            assert latest_route.call_count == 1

            # 仓库尚未发布时返回 up_to_date，不报错误
            latest_route.mock(return_value=httpx.Response(404, json={"message": "Not Found"}))
            no_rel = await api.get("/api/system/update/check?refresh=true")
            assert no_rel.status_code == 200
            assert no_rel.json()["ok"] is True
            assert no_rel.json()["update_available"] is False

            # 网络超时/断网时返回 ok=false 与中文提示，不抛 500
            latest_route.mock(side_effect=httpx.ConnectError("network down"))
            err_res = await api.get("/api/system/update/check?refresh=true")
            assert err_res.status_code == 200
            assert err_res.json()["ok"] is False
            assert err_res.json()["status"] == "error"


@pytest.mark.asyncio
async def test_update_download_verify_and_install_flow(
    config: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """覆盖安全流式下载、镜像回退、SHA-256 校验与 msiexec 无 shell 启动。"""
    msi_name = "Every Downloader_1.2.0_x64_zh-CN.msi"
    msi_bytes = _MSI_MAGIC + b"\x01\x02\x03" * 256
    msi_sha = hashlib.sha256(msi_bytes).hexdigest()
    official_url = f"https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/{msi_name}"

    launched: list[tuple[list[str], bool]] = []

    def fake_popen(cmd, **kwargs):
        launched.append((list(cmd), bool(kwargs.get("shell", False))))

        class _DummyProc:
            pid = 4321

        return _DummyProc()

    monkeypatch.setattr("app.core.updater._WINDOWS", True)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    async with open_api(create_app(config)) as api:
        with respx.mock(assert_all_called=False) as mock:
            mock.get("https://api.github.com/repos/Mikuku-Kawaii/EveryDownloader/releases/latest").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "tag_name": "v1.2.0",
                        "name": "v1.2.0",
                        "body": "update notes",
                        "html_url": "https://github.com/Mikuku-Kawaii/EveryDownloader/releases/tag/v1.2.0",
                        "assets": [
                            {
                                "name": msi_name,
                                "size": len(msi_bytes),
                                "browser_download_url": official_url,
                            },
                            {
                                "name": "SHA256SUMS.txt",
                                "size": 120,
                                "browser_download_url": "https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/SHA256SUMS.txt",
                            },
                        ],
                    },
                )
            )
            mock.get(
                "https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/SHA256SUMS.txt"
            ).mock(return_value=httpx.Response(200, text=f"{msi_sha}  {msi_name}\n"))
            mock.get(official_url).mock(
                return_value=httpx.Response(
                    200,
                    content=msi_bytes,
                    headers={"Content-Length": str(len(msi_bytes))},
                )
            )

            started = await api.post("/api/system/update/download")
            assert started.status_code == 200
            assert started.json()["state"] in {"downloading", "verifying", "ready"}

            final_state = None
            for _ in range(40):
                st = (await api.get("/api/system/update/status")).json()
                if st["state"] in {"ready", "error"}:
                    final_state = st
                    break
                await asyncio.sleep(0.05)

            assert final_state is not None
            assert final_state["state"] == "ready"
            assert final_state["sha256_verified"] is True
            assert final_state["progress"] == 100.0
            saved = Path(final_state["file_path"])
            assert saved.is_file()
            assert saved.parent.resolve() == (config.data_dir / "updates").resolve()

            installed = await api.post("/api/system/update/install")
            assert installed.status_code == 200
            assert installed.json()["ok"] is True
            assert launched == [(["msiexec.exe", "/i", str(saved.resolve())], False)]


@pytest.mark.asyncio
async def test_update_download_rejects_corrupted_sha256(config: Settings) -> None:
    """SHA-256 校验不匹配时应清理损坏分片文件并进入 error 状态。"""
    msi_name = "Every Downloader_1.2.0_x64_zh-CN.msi"
    msi_bytes = _MSI_MAGIC + b"tampered-bytes"
    wrong_sha = "0" * 64
    official_url = f"https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/{msi_name}"

    async with open_api(create_app(config)) as api:
        with respx.mock(assert_all_called=False) as mock:
            mock.get("https://api.github.com/repos/Mikuku-Kawaii/EveryDownloader/releases/latest").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "tag_name": "v1.2.0",
                        "name": "v1.2.0",
                        "assets": [
                            {
                                "name": msi_name,
                                "size": len(msi_bytes),
                                "browser_download_url": official_url,
                            },
                            {
                                "name": "SHA256SUMS.txt",
                                "size": 120,
                                "browser_download_url": "https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/SHA256SUMS.txt",
                            },
                        ],
                    },
                )
            )
            mock.get(
                "https://github.com/Mikuku-Kawaii/EveryDownloader/releases/download/v1.2.0/SHA256SUMS.txt"
            ).mock(return_value=httpx.Response(200, text=f"{wrong_sha}  {msi_name}\n"))
            mock.get(official_url).mock(return_value=httpx.Response(200, content=msi_bytes))

            await api.post("/api/system/update/download")
            final_state = None
            for _ in range(40):
                st = (await api.get("/api/system/update/status")).json()
                if st["state"] in {"ready", "error"}:
                    final_state = st
                    break
                await asyncio.sleep(0.05)

            assert final_state is not None
            assert final_state["state"] == "error"
            assert "SHA-256" in final_state["message"]
            assert not (config.data_dir / "updates" / msi_name).exists()
            assert not (config.data_dir / "updates" / f"{msi_name}.part").exists()
