"""验收字幕、音频标签、媒体归档、FFmpeg 处理与 RSS 调度。"""

import asyncio
import base64
import errno
import os
import shutil
import subprocess
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

import httpx
import mutagen
import pytest
import respx
from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MP3

from app.core.audio_tagger import AudioTagger
from app.core.events import EventBroadcaster
from app.core.models import AppSettings, DownloadTask, RssSubscription
from app.core.orchestrator import TaskOrchestrator
from app.core.organizer import MediaOrganizer, parse_anime
from app.core.postprocessor import PostProcessorPipeline
from app.core.rss_scheduler import RssScheduler
from app.core.subtitle_binder import SubtitleBinder
from app.db import Database
from app.engines.base import EngineRegistry


def task(category, title, *, subtype=None, provider="mikan", engine="aria2"):
    """构造与编排器回调一致的下载任务。"""
    now = datetime.now(UTC)
    return DownloadTask(id="task-2d", category=category, title=title, subtype=subtype,
                        provider=provider, engine=engine, created_at=now, updated_at=now)


def flac_sample():
    """生成一个包含 192 个静音采样的单声道 FLAC 帧及其 STREAMINFO。"""
    info = bytes.fromhex("00c0 00c0 00000b 00000b 0ac440f0000000c0") + bytes(16)
    return b"fLaC" + bytes.fromhex("80000022") + info + bytes.fromhex("fff8190800ba00000030b2")


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWZkAAAAASUVORK5CYII="
)


@pytest.mark.parametrize(("encoding", "line", "archive"), [
    ("gbk", "这是电影的简体中文字幕", False), ("big5", "這是電影的繁體中文字幕", True),
    ("gbk", "测试对白", True), ("big5", "開場對白", False),
    ("gb18030", "扩展字𠀀", False), ("utf-8-sig", "字幕", False),
    ("utf-16", "对白", False), ("utf-16-be", "对白", False), ("utf-8", "字幕", False),
])
def test_bind_subtitles(tmp_path, encoding, line, archive):
    """从原文件与嵌套压缩包安全绑定字幕，逐字节验证无 BOM 的 UTF-8。"""
    video = tmp_path / "Inception (2010).mkv"
    video.touch()
    content = "[Events]\r\nDialogue: 0,0:00:01.00,0:00:03.00," + line
    subtitle = tmp_path / ("pack.zip" if archive else "dialogue.ass")
    if archive:
        with ZipFile(subtitle, "w") as package:
            for name in ("../outside.srt", r"..\outside.ssa", "/absolute.vtt", "C:/root.srt"):
                package.writestr(name, "无效路径")
            package.writestr("subs/dialogue.ass", content.encode(encoding))
    else:
        subtitle.write_bytes(content.encode(encoding))
    expected = video.with_suffix(".zh.ass")
    assert SubtitleBinder().bind(video, subtitle, "zh") == [expected]
    assert expected.read_bytes() == content.encode()
    assert set(tmp_path.iterdir()) == {subtitle, video, expected}


@pytest.mark.parametrize(("media", "options", "relative"), [
    (task("anime", "[ANi] 星之旅 - 08 [1080P]"), {}, "Anime/星之旅/Season 01"),
    (task("anime", "[ANi] 星之旅 S02E08 [1080P]"), {}, "Anime/星之旅/Season 02"),
    (task("movie", "Inception.2010.1080p"), {}, "Movies/Inception (2010)"),
    (task("movie", "Blade Runner 2049"), {"movie_title": "Blade Runner 2049", "year": 2017},
     "Movies/Blade Runner 2049 (2017)"),
    (task("audio", "星空", subtype="ost"), {"artist": "A:B", "album": "星空 (2020) [FLAC]"},
     "Audio/Albums/A_B/星空 (2020) [FLAC]"),
    (task("audio", "RJ01234567 - 雨夜 [仅 FLAC + LRC]", subtype="asmr"), {"circle": "白露"},
     "Audio/ASMR/RJ01234567 - 雨夜 [白露]"),
    (task("streaming", "旅途", provider="bilibili"), {"author": "作者"}, "Streaming/Bilibili/作者"),
    (task("streaming", "旅途", provider="youtube"), {"author": "作者"}, "Streaming/YouTube/作者"),
    (task("audio", "旅途", provider="youtube", subtype="asmr"), {"author": "作者", "route_to_asmr": True},
     "Audio/ASMR/YouTube/作者"),
])
def test_organize_categories(tmp_path, media, options, relative):
    """各分类使用规范目录，重复归档返回同一硬链接。"""
    source = tmp_path / "下载" / "作品.mkv"
    source.parent.mkdir()
    source.write_bytes(b"media")
    settings = AppSettings(download_dir=str(tmp_path))
    organizer = MediaOrganizer()
    target = organizer.organize(media, source, options, settings)
    assert target == tmp_path / relative / source.name
    assert source.samefile(target)
    assert organizer.organize(media, source, options, settings) == target
    assert parse_anime("[组] 星之旅 Season 2 - 08 [1080P]") == ("星之旅", 2, 8)
    assert parse_anime("[组] 星之旅 第2季 第08话") == ("星之旅", 2, 8)


@pytest.mark.asyncio
async def test_asmr_tree_copy_fallback(tmp_path, monkeypatch):
    """跨盘回退完整复制音频、歌词和封面，冲突时保留双方文件。"""
    source = tmp_path / "下载"
    files = {"FLAC/01.flac": b"audio", "LRC/01.lrc": b"lyrics", "cover.png": PNG}
    for name, content in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def cross_volume(*args):
        raise OSError(errno.EXDEV, "跨盘硬链接")

    monkeypatch.setattr(os, "link", cross_volume)
    pipeline = PostProcessorPipeline()
    args = (task("audio", "RJ01 - 雨夜", subtype="asmr"), source, {"circle": "社团"},
            AppSettings(download_dir=str(tmp_path)))
    directory = await pipeline.run(*args)
    assert directory == tmp_path / "Audio/ASMR/RJ01 - 雨夜 [社团]"
    assert await pipeline.run(*args) == directory
    for name, content in files.items():
        assert (directory / name).read_bytes() == (source / name).read_bytes() == content
        assert not (directory / name).samefile(source / name)
    (directory / "cover.png").write_bytes(b"other")
    with pytest.raises(FileExistsError):
        await pipeline.run(*args)
    assert (directory / "cover.png").read_bytes() == b"other"


@pytest.mark.asyncio
async def test_album_tags_keep_seeding_files(tmp_path, caplog):
    """回读真实 FLAC 和 MPEG 音频标签及封面，验证做种文件内容完整。"""
    album = tmp_path / "下载/歌手/原声 (2020)"
    album.mkdir(parents=True)
    flac = album / "01 - 主题.flac"
    flac.write_bytes(flac_sample())
    mp3 = album / "02 - 片尾.mp3"
    mp3_bytes = (bytes.fromhex("fffb9064") + bytes(413)) * 5
    mp3.write_bytes(mp3_bytes)
    (album / "cover.png").write_bytes(PNG)
    (album / "03 - 损坏.opus").write_bytes(b"broken")
    pipeline = PostProcessorPipeline()
    args = (task("audio", "原声", subtype="album"), album, {}, AppSettings(download_dir=str(tmp_path)))
    directory = await pipeline.run(*args)
    assert directory == tmp_path / "Audio/Albums/歌手/原声 (2020)"
    tags = FLAC(directory / flac.name)
    assert [tags[key][0] for key in ("artist", "album", "title", "tracknumber", "date")] == [
        "歌手", "原声 (2020)", "主题", "01", "2020"
    ]
    assert tags.pictures[0].data == PNG
    id3 = MP3(directory / mp3.name).tags
    assert id3.version == (2, 4, 0)
    assert [str(id3[k]) for k in ("TPE1", "TALB", "TIT2", "TRCK", "TDRC")] == [
        "歌手", "原声 (2020)", "片尾", "02", "2020"
    ]
    assert id3.getall("APIC")[0].data == PNG
    assert await pipeline.run(*args) == directory
    assert flac.read_bytes() == flac_sample() and mp3.read_bytes() == mp3_bytes
    assert (directory / "03 - 损坏.opus").read_bytes() == b"broken"
    assert "无法写入音频标签" in caplog.text


@pytest.mark.asyncio
async def test_movie_payload_submission(tmp_path):
    """模拟电影页面的实际提交，验证字幕下载、同名绑定与归档。"""
    source = tmp_path / "下载" / "Inception (2010).mkv"
    source.parent.mkdir()
    source.touch()
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        archive.writestr("a/dialogue.srt", "電影字幕".encode("big5"))
    url = "https://subs.example/download/12"
    db = Database(tmp_path / "library.sqlite")
    await db.open()
    try:
        movie = task("movie", "Inception")
        options = {"auto_bind_subtitle": True, "movie_title": "Inception", "year": 2010}
        await db.insert_task(movie, {"subtitle": {"download_url": url, "format": "SRT", "language": "繁体"}},
                             options)
        with respx.mock:
            respx.get(url).mock(return_value=httpx.Response(200, content=payload.getvalue()))
            target = await PostProcessorPipeline(db).run(movie, source, options, AppSettings(download_dir=str(tmp_path)))
        assert target == tmp_path / "Movies/Inception (2010)" / source.name
        assert target.samefile(source)
        assert target.with_suffix(".zh.srt").read_text("utf-8") == "電影字幕"
        assert target.with_suffix(".zh.srt").samefile(source.with_suffix(".zh.srt"))
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_bound_subtitle_keeps_original_torrent(tmp_path):
    """同名字幕已在种子目录内时，同时保留原始字节和规范的归档副本。"""
    folder = tmp_path / "下载"
    folder.mkdir()
    (folder / "电影.mkv").touch()
    subtitle = folder / "电影.zh.ass"
    original = "这是电影的字幕".encode("gbk")
    subtitle.write_bytes(original)
    args = (task("movie", "电影"), folder, {"auto_bind_subtitle": True}, AppSettings(download_dir=str(tmp_path)))
    progress = AsyncMock()
    archive = await PostProcessorPipeline().run(*args, on_progress=progress)
    assert progress.await_args.args[0].detail_text
    assert (archive / subtitle.name).read_text("utf-8") == "这是电影的字幕"
    assert subtitle.read_bytes() == original


@pytest.mark.asyncio
async def test_retry_movie_from_downloaded_subtitle_package(tmp_path):
    """重试时仍识别原字幕包，并复用前一次生成的同名字幕。"""
    folder = tmp_path / "下载"
    folder.mkdir()
    (folder / "电影.mkv").touch()
    with ZipFile(folder / "字幕.zip", "w") as archive:
        archive.writestr("片源.ass", "字幕".encode())
    args = (task("movie", "电影"), folder, {"auto_bind_subtitle": True}, AppSettings(download_dir=str(tmp_path)))
    pipeline = PostProcessorPipeline()
    result = await pipeline.run(*args)
    assert await pipeline.run(*args) == result
    assert (result / "电影.zh.ass").read_text("utf-8") == "字幕"


@pytest.mark.asyncio
async def test_stream_ffmpeg_and_missing_binary(tmp_path, monkeypatch):
    """捕获 FFmpeg 的独立参数，验证分轨映射、音频提取、路由与缺失引擎回执。"""
    base = tmp_path / "下载"
    base.mkdir()
    video = base / "A & B.mp4"
    video.touch()
    audio = base / "audio.m4a"
    audio.touch()
    settings = AppSettings(download_dir=str(tmp_path))
    media = task("streaming", "A & B", provider="youtube")
    options = {"audio_path": audio.name, "author": "频道"}
    pipeline = PostProcessorPipeline()
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="安装 FFmpeg"):
        await pipeline.run(media, video, options, settings)
    monkeypatch.setattr(shutil, "which", lambda _: "ffmpeg")
    calls = []

    async def create(*args, **kwargs):
        calls.append(args)
        Path(args[-1]).write_bytes(b"processed")
        return AsyncMock(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    target = await pipeline.run(media, video, options, settings)
    assert target == tmp_path / "Streaming/YouTube/频道/A & B.mkv"
    assert str(video) in calls[0] and str(audio) in calls[0] and "1:a:0" in calls[0]
    asmr = task("audio", "A & B", subtype="asmr", provider="youtube")
    target = await pipeline.run(asmr, video, {**options, "audio_only": True, "route_to_asmr": True}, settings)
    assert "-vn" in calls[1] and "libopus" in calls[1]
    assert target == tmp_path / "Audio/ASMR/YouTube/频道/A & B.opus"
    assert target.read_bytes() == b"processed" and video.read_bytes() == audio.read_bytes() == b""


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="未安装 FFmpeg")
@pytest.mark.asyncio
async def test_real_stream_mux_and_extract(tmp_path):
    """混流真实分轨并再次提取音频，确认结果可解码且支持重试。"""
    exe = shutil.which("ffmpeg")
    video = tmp_path / "片段.mp4"
    subprocess.run([exe, "-v", "error", "-f", "lavfi", "-i", "color=s=16x16:d=0.2",
                    "-an", "-c:v", "mpeg4", str(video)], check=True)
    audio = tmp_path / "音轨.flac"
    audio.write_bytes(flac_sample())
    pipeline = PostProcessorPipeline()
    settings = AppSettings(download_dir=str(tmp_path))
    media = task("streaming", "片段", provider="bilibili")
    mux_options = {"author": "频道", "audio_path": audio.name}
    muxed = await pipeline.run(media, video, mux_options, settings)
    assert await pipeline.run(media, video, mux_options, settings) == muxed
    subprocess.run([exe, "-v", "error", "-i", str(muxed), "-map", "0:v:0", "-map", "0:a:0",
                    "-f", "null", "-"], check=True)
    options = {"audio_only": True, "route_to_asmr": True, "author": "频道"}
    output = await pipeline.run(media, muxed, options, settings)
    assert output == tmp_path / "Audio/ASMR/YouTube/频道/片段.opus"
    assert mutagen.File(output).info.length > 0
    assert await pipeline.run(media, muxed, options, settings) == output


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="未安装 FFmpeg")
@pytest.mark.parametrize("ext", ["m4a", "opus"])
def test_m4a_opus_roundtrip(tmp_path, ext):
    """使用 FFmpeg 编码短曲目，验证 MP4 原子及 Opus 图片数据块。"""
    sample = tmp_path / "sample.flac"
    sample.write_bytes(flac_sample())
    output = tmp_path / f"01 - 测试.{ext}"
    subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-i", str(sample), str(output)], check=True)
    (tmp_path / "cover.png").write_bytes(PNG)
    assert AudioTagger().tag(output, {"artist": "艺术家", "tracknumber": "1/2"})
    tags = mutagen.File(output)
    if ext == "m4a":
        assert tags["©ART"] == ["艺术家"] and tags["trkn"] == [(1, 2)]
        assert tags["covr"][0] == PNG
    else:
        assert tags["artist"] == ["艺术家"] and tags["tracknumber"] == ["1/2"]
        assert Picture(base64.b64decode(tags["metadata_block_picture"][0])).data == PNG


FEED = """<rss><channel>
<item><title>[ANi] 星之旅 - 08 [1080P]</title><guid>8</guid><enclosure url="/8.torrent"/></item>
<item><title>[ANi] 星之旅 - 08 [1080P]</title><guid>8</guid><enclosure url="/8.torrent"/></item>
<item><title>[ANi] 星之旅 - 07 [1080P]</title><link>magnet:?xt=urn:btih:abc</link></item>
<item><title>[ANi] 星之旅 - 09 [720P]</title><enclosure url="/9.torrent"/></item>
<item><title>[ANi] 星之旅 - 10 合集 [1080P]</title><enclosure url="/10.torrent"/></item>
</channel></rss>"""


@pytest.mark.asyncio
async def test_rss_sync_filters_dispatch_history_and_schedule(tmp_path):
    """通过真实 SQLite 和编排器验证筛选、并发与重启去重、状态和调度周期。"""
    db = Database(tmp_path / "rss.sqlite")
    await db.open()
    orchestrator = TaskOrchestrator(db, EngineRegistry(), EventBroadcaster())
    scheduler = RssScheduler(db, orchestrator)
    settings = AppSettings(download_dir=str(tmp_path), bt_engine="qbit")
    url = "https://mikan.example/RSS/Bangumi"
    try:
        await db.save_settings(settings)
        sub = RssSubscription(id="s1", title="星之旅", subgroup="ANi", feed_url=url,
                              include_regex="1080p", exclude_regex="合集", schedule_hint="周四更新")
        await db.insert_subscription(sub)
        await db.insert_subscription(sub.model_copy(update={"id": "off", "enabled": False, "feed_url": url + "/off"}))
        await scheduler.start()
        job = scheduler._scheduler.get_job("mikan-rss")
        assert job.trigger.interval.total_seconds() == 1800
        settings.rss_interval_minutes = 7
        with respx.mock:
            route = respx.get(url).mock(return_value=httpx.Response(200, text=FEED))
            first, second = await asyncio.gather(scheduler.sync_all(settings),
                                                   scheduler.sync_now(settings, db, orchestrator))
            assert first.synced_count == second.synced_count == 1
            assert first.new_tasks + second.new_tasks == 2
            assert job.trigger.interval.total_seconds() == 420
            queued = await db.list_tasks()
            assert len(queued) == 2 and all(t.engine == "qbit" and t.category == "anime" for t in queued)
            inputs = [await db.get_task_inputs(t.id) for t in queued]
            assert [p for p, _ in inputs] == [{"torrent_url": "https://mikan.example/8.torrent"},
                                               {"magnet": "magnet:?xt=urn:btih:abc"}]
            status = await db.get_subscription("s1")
            assert status.latest_episode == "EP08" and "周四更新" in status.status_text and status.last_synced_at
            assert (await db.get_subscription("off")).last_synced_at is None
            await db.delete_task(queued[0].id)
            # 模拟已入队但尚未写入去重缓存的中断。
            await db.set_cache(inputs[1][1]["rss_entry_key"], "pending", 60)
            await scheduler.stop()
            await db.close()
            await db.open()
            result = await RssScheduler().sync_now(settings, db, orchestrator)
            assert result.new_tasks == 0 and len(await db.list_tasks()) == 1
            assert route.call_count == 3
    finally:
        await scheduler.stop()
        await db.close()


@pytest.mark.asyncio
async def test_first_successful_rss_sync_after_outage_skips_backlog(tmp_path):
    """首次联网失败后重启，恢复时只下载最新一集，之后的新集正常入队。"""
    db = Database(tmp_path / "rss.sqlite")
    await db.open()
    settings = AppSettings(download_dir=str(tmp_path))
    url = "https://mikan.example/season"
    scheduler = RssScheduler(db, TaskOrchestrator(db, EngineRegistry(), EventBroadcaster()))

    def feed(latest):
        """按最新到最旧生成不同的单集。"""
        items = "".join(
            f'<item><title>本季 - {n:02}</title><enclosure url="/{n}.torrent"/></item>'
            for n in range(latest, 0, -1)
        )
        return f"<rss><channel>{items}</channel></rss>"

    try:
        await db.insert_subscription(RssSubscription(id="s", title="本季", feed_url=url))
        with respx.mock:
            route = respx.get(url).mock(return_value=httpx.Response(503))
            assert (await scheduler.sync_all(settings)).new_tasks == 0
            assert "失败" in (await db.get_subscription("s")).status_text
            await db.close()
            await db.open()
            route.mock(return_value=httpx.Response(200, text=feed(6)))
            assert (await scheduler.sync_all(settings)).new_tasks == 1
            success = (await db.get_subscription("s")).last_synced_at
            assert success is not None
            route.mock(return_value=httpx.Response(503))
            await scheduler.sync_all(settings)
            assert (await db.get_subscription("s")).last_synced_at == success
            route.mock(return_value=httpx.Response(200, text=feed(8)))
            assert (await scheduler.sync_all(settings)).new_tasks == 2
            assert {t.title for t in await db.list_tasks()} == {"本季 - 06", "本季 - 07", "本季 - 08"}
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_rss_failure_isolation_and_retry(tmp_path):
    """无效正则和 XML 实体按订阅报告失败，派发失败的条目可再次同步。"""
    db = Database(tmp_path / "rss.sqlite")
    await db.open()
    settings = AppSettings(download_dir=str(tmp_path))
    orchestrator = TaskOrchestrator(db, EngineRegistry(), EventBroadcaster())
    scheduler = RssScheduler(db, orchestrator)
    try:
        for name in ("regex", "xml", "valid"):
            await db.insert_subscription(RssSubscription(
                id=name, title=name, feed_url=f"https://mikan.example/{name}",
                include_regex="[" if name == "regex" else "1080P", exclude_regex="合集",
            ))
        with respx.mock:
            for name in ("regex", "xml", "valid"):
                xml = '<!DOCTYPE rss [<!ENTITY a "test">]>' + FEED if name == "xml" else FEED
                respx.get(f"https://mikan.example/{name}").mock(return_value=httpx.Response(200, text=xml))
            with patch.object(orchestrator, "create_task", side_effect=RuntimeError("暂停接收")):
                result = await scheduler.sync_all(settings)
                assert result.new_tasks == result.synced_count == 0
            result = await scheduler.sync_all(settings)
            assert result.synced_count == 1 and result.new_tasks == 2 and "2 条失败" in result.message
            assert "正则" in (await db.get_subscription("regex")).status_text
            assert "同步失败" in (await db.get_subscription("xml")).status_text
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_postprocessor_uses_engine_manager_bin_dir_ffmpeg(tmp_path, monkeypatch):
    """P1-1：PostProcessorPipeline 注入 EngineManager 时优先使用 bin_dir 内置 FFmpeg，无需系统 PATH。"""
    from app.engines.manager import EngineManager

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ffmpeg_bin = bin_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    ffmpeg_bin.write_bytes(b"MZ")
    ffmpeg_bin.chmod(0o755)
    monkeypatch.setattr(shutil, "which", lambda _: None)

    base = tmp_path / "下载"
    base.mkdir()
    video = base / "clip.mp4"
    video.touch()
    audio = base / "track.m4a"
    audio.touch()
    calls = []

    async def create(*args, **kwargs):
        calls.append(args)
        Path(args[-1]).write_bytes(b"muxed")
        return AsyncMock(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    pipeline = PostProcessorPipeline(engine_manager=EngineManager(bin_dir))
    target = await pipeline.run(
        task("streaming", "clip", provider="youtube"),
        video,
        {"audio_path": audio.name, "author": "作者"},
        AppSettings(download_dir=str(tmp_path)),
    )
    assert Path(calls[0][0]) == ffmpeg_bin
    assert target == tmp_path / "Streaming/YouTube/作者/clip.mkv"


@pytest.mark.asyncio
async def test_clear_inactive_does_not_delete_preexisting_identical_library_file(tmp_path):
    """P0-01：归档目标已存在相同文件时不得登记为任务独占产物，避免清理任务时误删既有库文件。"""
    from app.core.models import TaskStatus

    db = Database(tmp_path / "artifacts.sqlite")
    await db.open()
    try:
        settings = AppSettings(download_dir=str(tmp_path))
        await db.save_settings(settings)
        existing_dir = tmp_path / "Anime" / "测试作品" / "Season 01"
        existing_dir.mkdir(parents=True)
        existing_file = existing_dir / "ep01.mkv"
        existing_file.write_bytes(b"same-video-payload")

        task_src_dir = tmp_path / "src-a1"
        task_src_dir.mkdir()
        src_file = task_src_dir / "ep01.mkv"
        src_file.write_bytes(b"same-video-payload")

        pipeline = PostProcessorPipeline(db=db)
        t = task("anime", "测试作品", provider="mikan", engine="http_tree").model_copy(
            update={"id": "t-preexist", "status": TaskStatus.COMPLETED}
        )
        await db.insert_task(t, {}, {})
        result_path = await pipeline.run(t, src_file, {"series": "测试作品"}, settings)
        assert result_path == existing_file
        assert await db.list_task_artifacts(t.id, kind="archived") == []
        await db.update_task(t.model_copy(update={"save_path": str(result_path)}))

        orchestrator = TaskOrchestrator(db, EngineRegistry(), EventBroadcaster())
        await orchestrator.clear_inactive(delete_files=True)
        assert existing_file.exists()

        # 新增共享引用保护：任务 A 新建归档文件 F，任务 B 复用归档 F 后登记 referenced；
        # 仅删除任务 A 时 F 仍保留给任务 B，待任务 B 也清除后 F 仍保护，随后验证先删 B 再删 A 可正确回收。
        src_a = tmp_path / "src-create-a"
        src_b = tmp_path / "src-reuse-b"
        src_a.mkdir()
        src_b.mkdir()
        file_a = src_a / "ep02.mkv"
        file_b = src_b / "ep02.mkv"
        file_a.write_bytes(b"shared-episode-2")
        file_b.write_bytes(b"shared-episode-2")
        task_a = task("anime", "测试作品", provider="mikan", engine="http_tree").model_copy(
            update={"id": "t-create-a", "status": TaskStatus.COMPLETED}
        )
        task_b = task("anime", "测试作品", provider="mikan", engine="http_tree").model_copy(
            update={"id": "t-reuse-b", "status": TaskStatus.COMPLETED}
        )
        await db.insert_task(task_a, {}, {})
        await db.insert_task(task_b, {}, {})
        shared_lib = await pipeline.run(task_a, file_a, {"series": "测试作品"}, settings)
        assert await pipeline.run(task_b, file_b, {"series": "测试作品"}, settings) == shared_lib
        assert (str(shared_lib), "archived") in await db.list_task_artifacts(task_a.id)
        assert (str(shared_lib), "referenced") in await db.list_task_artifacts(task_b.id)

        await orchestrator.delete_task(task_a.id, delete_files=True)
        assert shared_lib.exists()
        await orchestrator.delete_task(task_b.id, delete_files=True)
        assert shared_lib.exists()
        assert existing_file.exists()

        # 并发保护：任务 C 创建 ep03.mkv，任务 D 正在批量归档中复用 ep03.mkv（持有内存保护引用，尚未写库）时删除 C，ep03.mkv 绝不被删
        src_c = tmp_path / "src-create-c"
        src_d = tmp_path / "src-reuse-d"
        src_c.mkdir()
        src_d.mkdir()
        file_c = src_c / "ep03.mkv"
        file_d = src_d / "ep03.mkv"
        file_c.write_bytes(b"concurrent-episode-3")
        file_d.write_bytes(b"concurrent-episode-3")
        task_c = task("anime", "测试作品", provider="mikan", engine="http_tree").model_copy(
            update={"id": "t-create-c", "status": TaskStatus.COMPLETED}
        )
        await db.insert_task(task_c, {}, {})
        conc_lib = await pipeline.run(task_c, file_c, {"series": "测试作品"}, settings)
        reserved: list[Path] = []
        try:
            reused_path, created = MediaOrganizer.archive_file_status(file_d, conc_lib, reserve_paths=reserved)
            assert reused_path == conc_lib and not created
            await orchestrator.delete_task(task_c.id, delete_files=True)
            assert conc_lib.exists()
        finally:
            MediaOrganizer.release_inflight_refs(reserved)

        # 序列代次竞态防护：若 A 查完数据库（无 B）后、删盘前 B 刚落库并释放内存引用，A 必须检测到代次变化并返回 retry_needed=True，绝不误删
        from app.core.organizer import current_ref_epoch

        src_c2 = tmp_path / "src-create-c2"
        src_c2.mkdir()
        file_c2 = src_c2 / "ep04.mkv"
        file_d2 = src_d / "ep04.mkv"
        file_c2.write_bytes(b"concurrent-episode-4")
        file_d2.write_bytes(b"concurrent-episode-4")
        task_c2 = task("anime", "测试作品", provider="mikan", engine="http_tree").model_copy(
            update={"id": "t-create-c2", "status": TaskStatus.COMPLETED}
        )
        await db.insert_task(task_c2, {}, {})
        conc_lib_2 = await pipeline.run(task_c2, file_c2, {"series": "测试作品"}, settings)
        epoch_before = current_ref_epoch()
        reserved2: list[Path] = []
        MediaOrganizer.archive_file_status(file_d2, conc_lib_2, reserve_paths=reserved2)
        MediaOrganizer.release_inflight_refs(reserved2)
        deleted_race, retry_needed = orchestrator._delete_task_files_sync(
            task_c2.id, [(str(conc_lib_2), "archived")], None, settings_root := Path(settings.download_dir),
            since_epoch=epoch_before,
        )
        assert settings_root.exists() and not deleted_race and retry_needed and conc_lib_2.exists()

        # 容量淘汰安全：4096 条历史代次淘汰时，既有路径更新代次移至队尾不被误删，且超限水位兜底触发重查
        from app.core import organizer as organizer_mod

        with organizer_mod._PUBLISH_LOCK:
            for idx in range(4095):
                p = tmp_path / f"lru-{idx}.mkv"
                organizer_mod._INFLIGHT_REFS[p.resolve()] = 1
                organizer_mod._reserve_inflight_locked(p, None)
        organizer_mod.release_inflight_refs(
            [tmp_path / f"lru-{idx}.mkv" for idx in range(4095)]
        )
        epoch_lru = current_ref_epoch()
        reserved3: list[Path] = []
        MediaOrganizer.archive_file_status(file_d2, conc_lib_2, reserve_paths=reserved3)
        MediaOrganizer.release_inflight_refs(reserved3)
        deleted_lru, retry_lru = orchestrator._delete_task_files_sync(
            task_c2.id, [(str(conc_lib_2), "archived")], None, settings_root,
            since_epoch=epoch_lru,
        )
        assert not deleted_lru and retry_lru and conc_lib_2.exists()

        # 历史迁移：旧数据库未标记 _artifacts_tracked 的 archived 行重启后自动降级为 referenced，删除任务时不删既有文件
        legacy_file = existing_dir / "legacy.mkv"
        legacy_file.write_bytes(b"legacy-lib")
        legacy_task = task("anime", "测试作品", provider="mikan", engine="http_tree").model_copy(
            update={"id": "t-legacy-archived", "status": TaskStatus.COMPLETED, "save_path": str(legacy_file)}
        )
        await db.insert_task(legacy_task, {}, {})
        await db.add_task_artifact(legacy_task.id, legacy_file, "archived")
    finally:
        await db.close()

    await db.open()
    try:
        assert await db.list_task_artifacts("t-legacy-archived") == [(str(legacy_file), "referenced")]
        orchestrator2 = TaskOrchestrator(db, EngineRegistry(), EventBroadcaster())
        await orchestrator2.delete_task("t-legacy-archived", delete_files=True)
        assert legacy_file.exists()
    finally:
        await db.close()

