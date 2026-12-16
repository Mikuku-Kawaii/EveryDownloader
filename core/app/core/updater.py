"""基于 GitHub Releases 的应用版本检查、安全下载与安装调度服务。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app import __version__
from app.config import safe_join, sanitize_filename
from app.core.models import (
    AppSettings,
    AppUpdateCheckResponse,
    AppUpdateDownloadState,
    AppUpdateInstallResponse,
)
from app.providers.base import build_http_client
from app.providers.cloud.github import github_download_url
from app.providers.cloud.link_parser import http_url

logger = logging.getLogger(__name__)

DEFAULT_UPDATE_REPO = "Mikuku-Kawaii/EveryDownloader"
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SEMVER_RE = re.compile(
    r"^\s*v?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)(?:\.(?P<patch>0|[1-9]\d*))?"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?\s*$"
)
_SHA256_LINE_RE = re.compile(r"^\s*([0-9a-fA-F]{64})(?:\s+\*?(.+?))?\s*$")

_CHECK_CACHE_TTL_SEC = 600.0
_MAX_CHECKSUM_BYTES = 64 * 1024
_MAX_INSTALLER_BYTES = 512 * 1024 * 1024
_MAX_REDIRECTS = 6
_MSI_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_ALLOWED_RELEASE_HOSTS = frozenset({
    "github.com",
    "www.github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
})

_WINDOWS = os.name == "nt"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def resolve_update_repo() -> str:
    """解析更新仓库 slug，允许环境变量覆盖并做格式校验。"""
    candidate = os.environ.get("ED_UPDATE_REPO", "").strip()
    if candidate and _REPO_SLUG_RE.fullmatch(candidate):
        return candidate
    return DEFAULT_UPDATE_REPO


def normalize_version_tag(raw: str | None) -> str:
    """去除版本前缀并裁剪空白，返回规范版本号文本。"""
    text = (raw or "").strip()
    if text.lower().startswith("v") and len(text) > 1 and text[1].isdigit():
        return text[1:]
    return text


def parse_version(
    raw: str | None,
) -> tuple[int, int, int, int, tuple[tuple[int, int | str], ...]] | None:
    """解析 SemVer 版本字符串为可安全比较的元组（正式版高于同号预发布版）。"""
    if not raw:
        return None
    match = _SEMVER_RE.fullmatch(raw)
    if match is None:
        return None
    major = int(match.group("major"))
    minor = int(match.group("minor"))
    patch = int(match.group("patch") or 0)
    pre_raw = match.group("pre")
    if not pre_raw:
        return (major, minor, patch, 1, ())
    pre_parts: list[tuple[int, int | str]] = []
    for part in pre_raw.split("."):
        if part.isdigit():
            pre_parts.append((0, int(part)))
        else:
            pre_parts.append((1, part.lower()))
    return (major, minor, patch, 0, tuple(pre_parts))


def is_newer_version(latest: str | None, current: str | None) -> bool:
    """判断远端版本是否严格高于当前本地版本。"""
    parsed_latest = parse_version(latest)
    parsed_current = parse_version(current)
    if parsed_latest is None or parsed_current is None:
        return False
    return parsed_latest > parsed_current


def _is_valid_msi_file(path: Path, expected_sha256: str | None = None) -> tuple[bool, bool]:
    """校验磁盘上的文件是否为有效 MSI 安装包及可选 SHA-256 校验结果。"""
    try:
        if not path.is_file():
            return False, False
        size = path.stat().st_size
        if size <= len(_MSI_MAGIC) or size > _MAX_INSTALLER_BYTES:
            return False, False
        with path.open("rb") as fh:
            header = fh.read(len(_MSI_MAGIC))
            if header != _MSI_MAGIC:
                return False, False
            if expected_sha256:
                digest = hashlib.sha256()
                digest.update(header)
                while chunk := fh.read(1024 * 1024):
                    digest.update(chunk)
                if digest.hexdigest().casefold() != expected_sha256.casefold():
                    return False, False
                return True, True
        return True, False
    except OSError:
        return False, False


def _pick_msi_asset(assets: list[Any]) -> dict[str, Any] | None:
    """从 GitHub Release 附件列表中挑选 Windows x64 MSI 安装包。"""
    candidates: list[dict[str, Any]] = []
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        if not name.lower().endswith(".msi"):
            continue
        parsed = urlsplit(url)
        if parsed.scheme.lower() != "https" or parsed.hostname not in _ALLOWED_RELEASE_HOSTS:
            continue
        candidates.append(item)
    if not candidates:
        return None
    for item in candidates:
        lowered = str(item.get("name") or "").lower()
        if "x64" in lowered or "amd64" in lowered:
            return item
    return candidates[0]


def _pick_checksum_asset(assets: list[Any], msi_name: str) -> dict[str, Any] | None:
    """查找与 MSI 安装包配套的 SHA256 校验文件。"""
    exact_name = f"{msi_name}.sha256".lower()
    fallback: dict[str, Any] | None = None
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        size = item.get("size")
        url = str(item.get("browser_download_url") or "").strip()
        parsed = urlsplit(url)
        if parsed.scheme.lower() != "https" or parsed.hostname not in _ALLOWED_RELEASE_HOSTS:
            continue
        if isinstance(size, int) and size > _MAX_CHECKSUM_BYTES:
            continue
        lowered = name.lower()
        if lowered == exact_name:
            return item
        if lowered in {"sha256sums.txt", "sha256sums", "checksums.txt"}:
            fallback = item
    return fallback


def _parse_checksum_text(text: str, target_name: str) -> str | None:
    """从校验文本中提取对应目标文件名的 64 位 SHA-256 十六进制串（兼容 GitHub 将空格替换为点号）。"""
    target_lower = target_name.lower()
    target_norm = re.sub(r"[\s.]+", ".", target_lower)
    bare_candidate: str | None = None
    lines = text.splitlines()
    for line in lines:
        match = _SHA256_LINE_RE.match(line)
        if not match:
            continue
        digest = match.group(1).lower()
        filename = (match.group(2) or "").strip()
        if not filename:
            if len(lines) == 1:
                bare_candidate = digest
            continue
        basename = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower()
        if basename == target_lower or re.sub(r"[\s.]+", ".", basename) == target_norm:
            return digest
    return bare_candidate


def _mirror_download_url(raw_url: str, mirror: str) -> str:
    """根据用户配置的 GitHub 加速镜像生成备用下载链接。"""
    trimmed = mirror.strip()
    if not trimmed:
        return raw_url
    via_helper = github_download_url(raw_url, trimmed, {})
    if via_helper != raw_url:
        return via_helper
    mirror_url = http_url(trimmed)
    if not mirror_url:
        return raw_url
    parts = urlsplit(mirror_url)
    if parts.scheme.lower() != "https" or parts.query or parts.fragment:
        return raw_url
    return mirror_url.rstrip("/") + "/" + raw_url


def _allowed_download_hosts(settings: AppSettings) -> set[str]:
    """返回允许下载与跟随重定向的 HTTPS 主机白名单。"""
    hosts = set(_ALLOWED_RELEASE_HOSTS)
    mirror_url = http_url(settings.cloud_github_mirror.strip())
    if mirror_url:
        parsed = urlsplit(mirror_url)
        if parsed.scheme.lower() == "https" and parsed.hostname:
            hosts.add(parsed.hostname.lower())
    return hosts


class AppUpdater:
    """管理 GitHub Releases 更新检查、安装包流式下载校验与启动安装。"""

    def __init__(self, updates_dir: Path, *, repo: str | None = None) -> None:
        self.updates_dir = updates_dir
        self._explicit_repo = repo
        self._check_lock = asyncio.Lock()
        self._download_lock = asyncio.Lock()
        self._cached_check: tuple[float, str, AppUpdateCheckResponse] | None = None
        self._download_task: asyncio.Task[None] | None = None
        self._state = AppUpdateDownloadState()

    @property
    def repo(self) -> str:
        """返回当前配置的 GitHub 仓库 slug。"""
        if self._explicit_repo and _REPO_SLUG_RE.fullmatch(self._explicit_repo):
            return self._explicit_repo
        return resolve_update_repo()

    def get_status(self) -> AppUpdateDownloadState:
        """返回当前下载/校验状态快照。"""
        return self._state.model_copy()

    def _safe_msi_target(self, asset_name: str) -> Path:
        """校验并生成限定在 updates_dir 目录内的 MSI 落盘路径。"""
        clean_name = sanitize_filename(asset_name)
        if not clean_name.lower().endswith(".msi"):
            clean_name = f"{clean_name}.msi"
        return safe_join(self.updates_dir, clean_name)

    async def _fetch_checksum(
        self, client: httpx.AsyncClient, asset: dict[str, Any], target_name: str
    ) -> str | None:
        """拉取可选 SHA256 校验文件并解析目标文件指纹。"""
        url = str(asset.get("browser_download_url") or "").strip()
        if not url:
            return None
        try:
            resp = await client.get(url, timeout=8.0)
            if not resp.is_success:
                return None
            if len(resp.content) > _MAX_CHECKSUM_BYTES:
                return None
            return _parse_checksum_text(resp.text, target_name)
        except (httpx.HTTPError, ValueError):
            logger.debug("读取更新校验文件失败：%s", url, exc_info=True)
            return None

    async def check_update(
        self, settings: AppSettings, *, refresh: bool = False
    ) -> AppUpdateCheckResponse:
        """查询 GitHub Releases 最新版本并返回结构化更新信息。"""
        current = normalize_version_tag(__version__) or __version__
        repo = self.repo

        if not refresh and self._cached_check is not None:
            cached_at, cached_repo, cached_resp = self._cached_check
            if cached_repo == repo and (time.monotonic() - cached_at) < _CHECK_CACHE_TTL_SEC:
                return await self._attach_local_file_state(cached_resp)

        async with self._check_lock:
            if not refresh and self._cached_check is not None:
                cached_at, cached_repo, cached_resp = self._cached_check
                if cached_repo == repo and (time.monotonic() - cached_at) < _CHECK_CACHE_TTL_SEC:
                    return await self._attach_local_file_state(cached_resp)

            checked_at = datetime.now(UTC).isoformat()
            api_url = f"https://api.github.com/repos/{repo}/releases/latest"
            headers = {"Accept": "application/vnd.github+json"}

            try:
                async with build_http_client(settings, timeout=12.0) as client:
                    resp = await client.get(api_url, headers=headers)
                    if resp.status_code == 404:
                        result = AppUpdateCheckResponse(
                            ok=True,
                            status="up_to_date",
                            current_version=current,
                            latest_version=current,
                            update_available=False,
                            repo=repo,
                            release_url=f"https://github.com/{repo}/releases",
                            checked_at=checked_at,
                            message=f"仓库尚未发布更新，当前运行 v{current}",
                        )
                        self._cached_check = (time.monotonic(), repo, result)
                        return result

                    if resp.status_code == 403:
                        return AppUpdateCheckResponse(
                            ok=False,
                            status="error",
                            current_version=current,
                            repo=repo,
                            release_url=f"https://github.com/{repo}/releases",
                            checked_at=checked_at,
                            message="GitHub API 请求受限（HTTP 403），请稍后重试或检查代理设置",
                        )

                    if not resp.is_success:
                        return AppUpdateCheckResponse(
                            ok=False,
                            status="error",
                            current_version=current,
                            repo=repo,
                            release_url=f"https://github.com/{repo}/releases",
                            checked_at=checked_at,
                            message=f"检查更新失败（HTTP {resp.status_code}），请稍后重试",
                        )

                    payload = resp.json()
                    if not isinstance(payload, dict):
                        raise ValueError("GitHub Release 响应不是 JSON 对象")

                    tag_name = str(payload.get("tag_name") or "").strip()
                    latest_ver = normalize_version_tag(tag_name)
                    release_name = str(payload.get("name") or tag_name).strip() or None
                    release_notes = str(payload.get("body") or "").strip()
                    published_at = str(payload.get("published_at") or "").strip() or None
                    release_url = http_url(str(payload.get("html_url") or "")) or f"https://github.com/{repo}/releases"

                    assets = payload.get("assets")
                    asset = _pick_msi_asset(assets if isinstance(assets, list) else [])
                    asset_name = str(asset.get("name") or "").strip() if asset else None
                    asset_size = int(asset["size"]) if asset and isinstance(asset.get("size"), int) else None
                    download_url = str(asset.get("browser_download_url") or "").strip() if asset else None

                    sha256: str | None = None
                    if asset and asset_name:
                        checksum_asset = _pick_checksum_asset(assets if isinstance(assets, list) else [], asset_name)
                        if checksum_asset is not None:
                            sha256 = await self._fetch_checksum(client, checksum_asset, asset_name)

            except httpx.TimeoutException:
                return AppUpdateCheckResponse(
                    ok=False,
                    status="error",
                    current_version=current,
                    repo=repo,
                    release_url=f"https://github.com/{repo}/releases",
                    checked_at=checked_at,
                    message="连接 GitHub 超时，请在「网络与代理」检查代理或稍后重试",
                )
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("检查应用更新失败：%s", exc)
                return AppUpdateCheckResponse(
                    ok=False,
                    status="error",
                    current_version=current,
                    repo=repo,
                    release_url=f"https://github.com/{repo}/releases",
                    checked_at=checked_at,
                    message="检查更新失败，请检查网络连接或代理配置后重试",
                )

            if not latest_ver or parse_version(latest_ver) is None:
                return AppUpdateCheckResponse(
                    ok=False,
                    status="error",
                    current_version=current,
                    repo=repo,
                    release_url=release_url,
                    checked_at=checked_at,
                    message="未识别到有效的发布版本号",
                )

            available = is_newer_version(latest_ver, current)
            message = (
                f"发现新版本 v{latest_ver}"
                if available
                else f"当前已是最新版本 v{current}"
            )
            result = AppUpdateCheckResponse(
                ok=True,
                status="available" if available else "up_to_date",
                current_version=current,
                latest_version=latest_ver,
                update_available=available,
                repo=repo,
                release_name=release_name,
                release_notes=release_notes,
                published_at=published_at,
                release_url=release_url,
                asset_name=asset_name,
                asset_size=asset_size,
                download_url=download_url,
                sha256=sha256,
                checked_at=checked_at,
                message=message,
            )
            result = await self._attach_local_file_state(result)
            self._cached_check = (time.monotonic(), repo, result)
            return result

    async def _attach_local_file_state(
        self, resp: AppUpdateCheckResponse
    ) -> AppUpdateCheckResponse:
        """若目标 MSI 已在本地缓存且校验有效，自动回填路径与就绪状态。"""
        if not resp.update_available or not resp.asset_name:
            return resp
        try:
            target = self._safe_msi_target(resp.asset_name)
        except ValueError:
            return resp
        valid, sha_ok = await asyncio.to_thread(_is_valid_msi_file, target, resp.sha256)
        if not valid:
            return resp
        target_str = str(target)
        size = await asyncio.to_thread(lambda: target.stat().st_size if target.is_file() else 0)
        if self._state.state not in {"downloading", "verifying"}:
            self._state = AppUpdateDownloadState(
                state="ready",
                version=resp.latest_version,
                asset_name=resp.asset_name,
                downloaded_bytes=size,
                total_bytes=size,
                progress=100.0,
                speed_bps=0,
                file_path=target_str,
                sha256_verified=sha_ok,
                message="安装包已就绪，点击「立即安装并重启」即可完成更新",
            )
        return resp.model_copy(update={"downloaded_path": target_str})

    async def start_download(self, settings: AppSettings) -> AppUpdateDownloadState:
        """校验更新元数据后在后台流式下载最新 MSI 安装包。"""
        async with self._download_lock:
            if self._download_task is not None and not self._download_task.done():
                return self.get_status()

            check = await self.check_update(settings, refresh=False)
            if not check.ok:
                raise ValueError(check.message)
            if not check.update_available:
                raise RuntimeError("当前已是最新版本，无需下载更新")
            if not check.download_url or not check.asset_name:
                raise RuntimeError("当前版本暂未附带 Windows MSI 安装包，请前往 GitHub Releases 页面查看")

            target_path = self._safe_msi_target(check.asset_name)
            valid, sha_ok = await asyncio.to_thread(_is_valid_msi_file, target_path, check.sha256)
            if valid:
                size = await asyncio.to_thread(lambda: target_path.stat().st_size)
                self._state = AppUpdateDownloadState(
                    state="ready",
                    version=check.latest_version,
                    asset_name=check.asset_name,
                    downloaded_bytes=size,
                    total_bytes=size,
                    progress=100.0,
                    speed_bps=0,
                    file_path=str(target_path),
                    sha256_verified=sha_ok,
                    message="安装包已就绪，点击「立即安装并重启」即可完成更新",
                )
                return self.get_status()

            self._state = AppUpdateDownloadState(
                state="downloading",
                version=check.latest_version,
                asset_name=check.asset_name,
                downloaded_bytes=0,
                total_bytes=check.asset_size or 0,
                progress=0.0,
                speed_bps=0,
                file_path=None,
                sha256_verified=False,
                message=f"正在下载 v{check.latest_version} 安装包…",
            )
            self._download_task = asyncio.create_task(
                self._download_worker(settings, check, target_path),
                name=f"ed-app-update-{check.latest_version or 'latest'}",
            )
            return self.get_status()

    async def _stream_once(
        self,
        settings: AppSettings,
        url: str,
        part_path: Path,
        allowed_hosts: set[str],
    ) -> tuple[int, str]:
        """执行单次安全 HTTPS 流式下载并同步进度与增量 SHA-256。"""
        current_url = url
        digest = hashlib.sha256()
        downloaded = 0

        async with build_http_client(settings, timeout=60.0) as client:
            for _ in range(_MAX_REDIRECTS + 1):
                parsed = urlsplit(current_url)
                if parsed.scheme.lower() != "https" or not parsed.hostname:
                    raise ValueError("更新下载地址必须为安全的 HTTPS 地址")
                if parsed.hostname.lower() not in allowed_hosts:
                    raise ValueError(f"更新下载地址域名不在允许范围内：{parsed.hostname}")

                async with client.stream("GET", current_url, follow_redirects=False) as resp:
                    if resp.is_redirect:
                        location = resp.headers.get("location", "").strip()
                        if not location:
                            raise ValueError("更新服务器返回了空的重定向地址")
                        next_url = urljoin(current_url, location)
                        next_parts = urlsplit(next_url)
                        # GitHub CDN 跳转（如 release-assets.githubusercontent.com）允许跟随
                        if (
                            next_parts.scheme.lower() == "https"
                            and next_parts.hostname
                            and (
                                next_parts.hostname.lower() in allowed_hosts
                                or next_parts.hostname.lower().endswith(".githubusercontent.com")
                            )
                        ):
                            allowed_hosts.add(next_parts.hostname.lower())
                            current_url = next_url
                            continue
                        raise ValueError("更新重定向目标不受信任，已中止下载")

                    if not resp.is_success:
                        raise httpx.HTTPStatusError(
                            f"HTTP {resp.status_code}",
                            request=resp.request,
                            response=resp,
                        )

                    content_len = resp.headers.get("content-length")
                    declared_total = int(content_len) if content_len and content_len.isdigit() else self._state.total_bytes
                    if declared_total > _MAX_INSTALLER_BYTES:
                        raise ValueError("更新安装包体积超出安全限制（512 MiB）")
                    if declared_total > 0:
                        self._state.total_bytes = declared_total

                    await asyncio.to_thread(part_path.parent.mkdir, parents=True, exist_ok=True)
                    started_at = time.monotonic()
                    last_tick = started_at
                    last_bytes = 0

                    with part_path.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=128 * 1024):
                            if not chunk:
                                continue
                            downloaded += len(chunk)
                            if downloaded > _MAX_INSTALLER_BYTES:
                                raise ValueError("更新安装包体积超出安全限制（512 MiB）")
                            fh.write(chunk)
                            digest.update(chunk)

                            now = time.monotonic()
                            self._state.downloaded_bytes = downloaded
                            total = max(self._state.total_bytes, downloaded)
                            if total > 0:
                                self._state.progress = round(min(99.0, downloaded * 100.0 / total), 1)
                            if now - last_tick >= 0.35:
                                delta_bytes = downloaded - last_bytes
                                delta_sec = max(now - last_tick, 0.001)
                                self._state.speed_bps = int(delta_bytes / delta_sec)
                                last_tick = now
                                last_bytes = downloaded
                    return downloaded, digest.hexdigest().lower()

        raise ValueError("更新下载地址重定向次数过多")

    async def _download_worker(
        self,
        settings: AppSettings,
        check: AppUpdateCheckResponse,
        target_path: Path,
    ) -> None:
        """后台下载更新安装包、支持镜像自动回退与完整性校验。"""
        assert check.download_url and check.asset_name
        part_path = target_path.with_name(f"{target_path.name}.part")
        official_url = check.download_url
        mirrored_url = _mirror_download_url(official_url, settings.cloud_github_mirror)
        candidates = [mirrored_url]
        if mirrored_url != official_url:
            candidates.append(official_url)

        allowed_hosts = _allowed_download_hosts(settings)
        last_error = "下载更新失败"

        try:
            downloaded = 0
            actual_sha256 = ""
            succeeded = False

            for idx, candidate in enumerate(candidates):
                try:
                    if part_path.exists():
                        part_path.unlink(missing_ok=True)
                    self._state.downloaded_bytes = 0
                    self._state.progress = 0.0
                    self._state.speed_bps = 0
                    downloaded, actual_sha256 = await self._stream_once(
                        settings, candidate, part_path, set(allowed_hosts)
                    )
                    succeeded = True
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    last_error = str(exc) or "网络传输中断"
                    if idx == 0 and len(candidates) > 1:
                        logger.warning("GitHub 镜像下载失败，自动回退官方直连：%s", last_error)
                        self._state.message = "镜像下载受阻，正在回退官方源重试…"
                    else:
                        logger.warning("更新安装包下载失败：%s", last_error)

            if not succeeded:
                part_path.unlink(missing_ok=True)
                self._state = AppUpdateDownloadState(
                    state="error",
                    version=check.latest_version,
                    asset_name=check.asset_name,
                    downloaded_bytes=0,
                    total_bytes=check.asset_size or 0,
                    progress=0.0,
                    speed_bps=0,
                    file_path=None,
                    sha256_verified=False,
                    message=f"下载更新失败：{last_error}",
                )
                return

            self._state.state = "verifying"
            self._state.progress = 99.5
            self._state.speed_bps = 0
            self._state.message = "正在校验安装包完整性…"

            def _verify_and_promote() -> tuple[bool, bool, str]:
                if not part_path.is_file() or downloaded <= len(_MSI_MAGIC):
                    return False, False, "下载的安装包为空或损坏，已自动清理"
                with part_path.open("rb") as fh:
                    if fh.read(len(_MSI_MAGIC)) != _MSI_MAGIC:
                        return False, False, "下载文件不是有效的 Windows MSI 安装包，已自动清理"
                sha_verified = False
                if check.sha256:
                    if actual_sha256.casefold() != check.sha256.casefold():
                        return False, False, "安装包 SHA-256 校验失败，已自动清除损坏文件"
                    sha_verified = True
                os.replace(part_path, target_path)
                return True, sha_verified, "安装包已就绪，点击「立即安装并重启」即可完成更新"

            ok, sha_verified, msg = await asyncio.to_thread(_verify_and_promote)
            if not ok:
                part_path.unlink(missing_ok=True)
                self._state = AppUpdateDownloadState(
                    state="error",
                    version=check.latest_version,
                    asset_name=check.asset_name,
                    downloaded_bytes=0,
                    total_bytes=check.asset_size or 0,
                    progress=0.0,
                    speed_bps=0,
                    file_path=None,
                    sha256_verified=False,
                    message=msg,
                )
                return

            self._state = AppUpdateDownloadState(
                state="ready",
                version=check.latest_version,
                asset_name=check.asset_name,
                downloaded_bytes=downloaded,
                total_bytes=downloaded,
                progress=100.0,
                speed_bps=0,
                file_path=str(target_path),
                sha256_verified=sha_verified,
                message=msg,
            )
            if self._cached_check is not None:
                cached_at, cached_repo, cached_resp = self._cached_check
                self._cached_check = (
                    cached_at,
                    cached_repo,
                    cached_resp.model_copy(update={"downloaded_path": str(target_path)}),
                )
        except asyncio.CancelledError:
            part_path.unlink(missing_ok=True)
            self._state = AppUpdateDownloadState(message="已取消更新下载")
            raise

    def resolve_ready_msi(self) -> Path:
        """校验当前已下载就绪的 MSI 安装包仍位于 updates_dir 且格式合法。"""
        raw_path = self._state.file_path or (
            self._cached_check[2].downloaded_path if self._cached_check else None
        )
        if not raw_path:
            raise FileNotFoundError("尚未下载任何更新安装包")
        allowed_root = self.updates_dir.resolve()
        candidate = Path(raw_path).resolve()
        if not candidate.is_relative_to(allowed_root) or candidate.suffix.lower() != ".msi":
            raise ValueError("更新安装包路径超出安全目录范围")
        expected_sha = self._cached_check[2].sha256 if self._cached_check else None
        valid, _ = _is_valid_msi_file(candidate, expected_sha)
        if not valid:
            raise ValueError("更新安装包不存在或校验未通过，请重新下载")
        return candidate

    def launch_installer(self) -> AppUpdateInstallResponse:
        """后端兜底启动 Windows MSI 安装程序（不使用 shell=True）。"""
        msi_path = self.resolve_ready_msi()
        if not _WINDOWS:
            raise RuntimeError("当前系统不支持自动启动 Windows MSI 安装包")
        subprocess.Popen(
            ["msiexec.exe", "/i", str(msi_path)],
            shell=False,
            creationflags=_NO_WINDOW,
        )
        return AppUpdateInstallResponse(
            ok=True,
            msi_path=str(msi_path),
            message="已启动更新安装向导，请按向导提示完成升级",
        )

    async def stop(self) -> None:
        """退出时取消正在进行的后台更新下载任务。"""
        task = self._download_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._download_task = None
