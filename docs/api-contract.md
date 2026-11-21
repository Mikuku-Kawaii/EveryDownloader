# EveryDownloader 前后端接口契约 (`docs/api-contract.md`)

> 本文档为 `apps/desktop`（前端）与 `core`（Python FastAPI 后端）的**唯一接口真源**。所有字段均使用 `snake_case`（JSON）。

## 1. 服务约定与鉴权

- 默认开发地址：`http://127.0.0.1:18765`（生产 Tauri Sidecar 启动时可通过 `--port` 与 `--token` 注入随机端口和会话 Token）。
- 若后端启动时配置了 `ED_SESSION_TOKEN`（非空），请求需携带头 `X-ED-Token: <token>`，WebSocket 携带 `?token=<token>`；默认开发模式 `ED_SESSION_TOKEN` 为空则免鉴权。
- 统一错误响应：`{ "detail": "可读中文错误说明", "code": "ERROR_CODE" }`。

---

## 2. 核心数据模型

### 2.1 `MediaItem`
```json
{
  "id": "nyaa-1920182",
  "provider": "nyaa",
  "category": "anime",
  "subtype": null,
  "title": "[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01-28 [WebRip 1080p HEVC-10bit 简繁内封]",
  "subtitle": "LoliHouse · 简繁双语内封",
  "cover_url": null,
  "cover_theme": "sage",
  "cover_word": "KESSOKU",
  "size_bytes": 15676630630,
  "size_text": "14.6 GiB",
  "seeders": 428,
  "quality_tags": ["LoliHouse", "1080P HEVC", "简繁双语"],
  "day_of_week": "fri",
  "published_at": "2026-10-18T12:00:00Z",
  "preferred_engine": "aria2",
  "metadata": {
    "subgroup": "LoliHouse",
    "rj_code": null,
    "circle": null,
    "cv_list": [],
    "duration_text": null,
    "has_lrc": false,
    "artist": null,
    "disc_info": null,
    "formats": []
  },
  "download_payload": {
    "magnet": "magnet:?xt=urn:btih:...",
    "torrent_url": null,
    "url": null,
    "work_id": null
  }
}
```
- `category`: `"anime" | "movie" | "audio" | "streaming"`
- `subtype`: `null | "album" | "ost" | "single" | "asmr"`
- `preferred_engine`: `"aria2" | "qbit" | "http_tree" | "ytdlp" | "bbdown" | "slskd"`

### 2.2 `SubtitleItem`
```json
{
  "id": "subhd-98211",
  "provider": "subhd",
  "title": "沙丘2.BluRay.简英双语特效.ass",
  "language": "简英双语",
  "format": "ASS",
  "match_score": 98,
  "download_url": "https://subhd.tv/...",
  "requires_manual_verify": false
}
```

### 2.3 `AsmrTrackNode` & `AsmrWorkDetail`
```json
{
  "work_id": "RJ01184290",
  "title": "雨夜咖啡馆与温柔耳语 · 立体声助眠体验",
  "circle": "白露音声社",
  "cv_list": ["花泽", "茅野"],
  "duration_text": "02:14:30",
  "has_lrc": true,
  "cover_url": null,
  "archive_target": "Audio/ASMR/",
  "groups": [
    {
      "id": "grp-wav",
      "kind": "wav",
      "label": "WAV 无损原盘目录 (12 文件)",
      "file_count": 12,
      "size_bytes": 1975684956,
      "size_text": "1.84 GB",
      "default_selected": false,
      "files": [
        { "path": "WAV/Track01.wav", "url": "https://...", "size_bytes": 164640413, "kind": "wav" }
      ]
    }
  ]
}
```
`kind`: `"wav" | "flac" | "mp3" | "lrc" | "img" | "other"`

### 2.4 `StreamParseResult`
```json
{
  "url": "https://www.bilibili.com/video/BV1xx411c7mD",
  "provider": "bilibili",
  "engine": "bbdown",
  "engine_label": "BBDown · B站",
  "platform_tag": "BILIBILI · BV1xx411c7mD",
  "duration_text": "14:28",
  "title": "【4K60帧杜比视界】日本秋日京都漫步实拍 · 沉浸白噪音",
  "author": "映像研究所",
  "publish_date": "2026-10-18",
  "archive_dir": "Streaming/Bilibili/",
  "cover_url": null,
  "cover_theme": "slate",
  "codec_badge": "HEVC 10bit · 60fps",
  "audio_badge": "杜比全景声",
  "cookie_hint": "大会员 Cookie 有效 · 支持 4K / 杜比 / 无水印",
  "is_asmr_hint": false,
  "episodes": [
    { "id": "p1", "index_label": "P01", "title": "岚山竹林清晨雨声实拍", "duration_text": "05:12", "default_selected": true }
  ],
  "quality_options": [
    { "id": "4k_hdr", "label": "4K HDR", "tag": "60fps", "desc": "HEVC 10bit · 约 1.42 GB", "est_size_text": "约 1.42 GB", "est_size_bytes": 1524713390, "audio_only": false }
  ]
}
```

### 2.5 `DownloadTask`
```json
{
  "id": "tsk-a1b2c3d4",
  "title": "Dune.Part.Two.2024.1080p.BluRay + SubHD 简英双语.ass",
  "category": "movie",
  "subtype": null,
  "provider": "tpb",
  "engine": "aria2",
  "engine_badge": "aria2c + SubHD",
  "status": "downloading",
  "progress": 62.0,
  "speed_bps": 14889779,
  "speed_text": "14.2 MB/s",
  "total_bytes": 6871947673,
  "downloaded_bytes": 4260607557,
  "files_done": 1,
  "files_total": 2,
  "eta_seconds": 175,
  "detail_text": "3.97 / 6.40 GiB · 配套字幕已就绪，完成后自动同名绑定",
  "save_path": "Downloads/Movies/Dune Part Two (2024)",
  "error_message": null,
  "created_at": "2026-11-19T08:00:00Z",
  "updated_at": "2026-11-19T08:05:00Z"
}
```
- `status`: `"queued" | "resolving" | "downloading" | "paused" | "postprocessing" | "completed" | "failed" | "cancelled"`

### 2.6 `RssSubscription`
```json
{
  "id": "rss-1",
  "title": "胆大党 · ANi 1080P",
  "subgroup": "ANi",
  "feed_url": "https://mikanani.me/RSS/Bangumi?bangumiId=3456&subgroupid=583",
  "include_regex": "1080P",
  "exclude_regex": "",
  "latest_episode": "EP08",
  "schedule_hint": "周四更新",
  "status_text": "已拉取至 EP08 · 周四更新",
  "enabled": true,
  "last_synced_at": "2026-11-19T08:00:00Z"
}
```

### 2.7 `AppSettings`
```json
{
  "theme": "light",
  "accent": "mono",
  "proxy_enabled": true,
  "proxy_url": "http://127.0.0.1:7897",
  "download_dir": "Downloads",
  "max_concurrent_tasks": 3,
  "clipboard_sniff_enabled": true,
  "bt_engine": "aria2",
  "aria2_rpc_url": "http://127.0.0.1:6800/jsonrpc",
  "aria2_rpc_secret": "",
  "qbit_url": "http://127.0.0.1:8080",
  "qbit_username": "",
  "qbit_password": "",
  "slskd_url": "http://127.0.0.1:5030",
  "slskd_api_key": "",
  "tmdb_api_key": "",
  "bilibili_cookie": "",
  "subhd_cookie": "",
  "rss_interval_minutes": 30
}
```

### 2.8 `EngineStatus`
```json
{
  "name": "aria2c",
  "display_name": "aria2c",
  "role": "BT / Magnet / HTTP 默认内核",
  "installed": false,
  "version": null,
  "path": null,
  "latest_version": "1.37.0",
  "update_available": false,
  "hot_updatable": true,
  "status_text": "未安装（可点击更新拉取或使用内置 HTTP 引擎）"
}
```

---

## 3. REST API 端点清单

### 系统与健康
- `GET /api/health` → `{ "status": "ok", "version": "0.1.0", "uptime_sec": 12.3, "free_disk_bytes": 448824082432, "free_disk_text": "418 GB" }`
- `POST /api/system/shutdown` → `{ "ok": true }`

### 万能嗅探
- `POST /api/sniff`
  - Body: `{ "text": "https://www.bilibili.com/video/BV1xx411c7mD" }`
  - Response:
    ```json
    {
      "matched": true,
      "kind": "stream",
      "provider": "bilibili",
      "engine": "bbdown",
      "engine_badge": "BBDown · B站专精",
      "title": "已嗅探 B站链接：BV1xx411c7mD",
      "action": "bili",
      "normalized_url": "https://www.bilibili.com/video/BV1xx411c7mD",
      "code": "BV1xx411c7mD"
    }
    ```

### 聚合搜索
- `GET /api/search`
  - Query: `category` (`anime|movie|audio`), `subtype` (`album|ost|single|asmr`, 可选), `provider` (`all|nyaa|mikan|tpb|nyaa_audio|khinsider|bandcamp|asmr_one|slskd`), `q` (可选), `day` (可选), `quality` (可选), `subtitle_lang` (可选), `sort` (可选), `min_seeders` (可选 int), `has_lrc_only` (可选 bool), `page` (默认 1)
  - Response:
    ```json
    {
      "items": [ ...MediaItem ],
      "total": 4,
      "page": 1,
      "is_fallback": false,
      "provider_status": {
        "nyaa": { "ok": true, "count": 2, "message": null }
      }
    }
    ```

### 电影元数据与字幕联动
- `GET /api/movies/meta?q=Dune+Part+Two`
  - Response: `{ "title": "沙丘 2 · Dune: Part Two (2024)", "original_title": "Dune: Part Two", "year": 2024, "imdb_id": "tt15239678", "tmdb_rating": 8.5, "poster_code": "DUNE II", "poster_url": null, "overview": "...", "is_fallback": false }`
- `GET /api/subtitles/search?q=Dune+Part+Two&imdb_id=tt15239678&source=all&lang=zh_en`
  - Response: `{ "items": [ ...SubtitleItem ], "total": 3, "primary_source": "SubHD", "is_fallback": false, "provider_status": {} }`

### ASMR 文件树
- `GET /api/asmr/{work_id}/tracks`
  - Response: `AsmrWorkDetail`

### 流媒体解析
- `POST /api/streaming/parse`
  - Body: `{ "url": "https://...", "prefer_codec": "hevc", "prefer_audio": "dolby", "proxy_policy": "auto" }`
  - Response: `StreamParseResult`

### 任务队列
- `GET /api/tasks` → `{ "tasks": [ ...DownloadTask ], "summary": { "active_count": 3, "total_speed_bps": 26004684, "total_speed_text": "24.8 MB/s", "free_disk_bytes": 448824082432, "free_disk_text": "418 GB" } }`
- `POST /api/tasks`
  - Body:
    ```json
    {
      "title": "...",
      "category": "anime|movie|audio|streaming",
      "subtype": null,
      "provider": "nyaa",
      "engine": "aria2|qbit|http_tree|ytdlp|bbdown|slskd",
      "engine_badge": "aria2c · BT",
      "payload": {},
      "options": {}
    }
    ```
  - Response: `DownloadTask` (HTTP 201)
- `POST /api/tasks/{task_id}/pause` → `DownloadTask`
- `POST /api/tasks/{task_id}/resume` → `DownloadTask`
- `POST /api/tasks/{task_id}/retry` → `DownloadTask`
- `DELETE /api/tasks/{task_id}` → `{ "ok": true, "id": "..." }`
- `POST /api/tasks/pause-all` → `{ "affected": 2 }`
- `POST /api/tasks/resume-all` → `{ "affected": 2 }`

### Mikan RSS 追番
- `GET /api/rss/subscriptions` → `{ "items": [ ...RssSubscription ], "interval_minutes": 30 }`
- `POST /api/rss/subscriptions` → `RssSubscription` (HTTP 201)
- `PATCH /api/rss/subscriptions/{sub_id}` → `RssSubscription`
- `DELETE /api/rss/subscriptions/{sub_id}` → `{ "ok": true }`
- `POST /api/rss/sync` → `{ "synced_count": 2, "new_tasks": 0, "message": "已同步 2 条 Mikan RSS 订阅" }`

### 设置与引擎中心
- `GET /api/settings` → `AppSettings`
- `PUT /api/settings` → `AppSettings`
- `GET /api/engines` → `{ "engines": [ ...EngineStatus ] }`
- `POST /api/engines/check-updates` → `{ "engines": [ ...EngineStatus ], "message": "..." }`
- `POST /api/engines/{engine_name}/update` → `{ "ok": true, "engine": EngineStatus, "message": "..." }`

---

## 4. WebSocket 实时事件协议 (`/ws/tasks`)

连接后服务端推送 JSON 消息：
1. **初始快照**：
   ```json
   { "type": "snapshot", "tasks": [...], "summary": { "active_count": 3, "total_speed_bps": 0, "total_speed_text": "0 B/s", "free_disk_bytes": 0, "free_disk_text": "418 GB" } }
   ```
2. **单任务更新**：
   ```json
   { "type": "task_update", "task": { ...DownloadTask }, "summary": { ... } }
   ```
3. **任务删除**：
   ```json
   { "type": "task_deleted", "task_id": "tsk-xxx", "summary": { ... } }
   ```
4. **系统通知 Toast**：
   ```json
   { "type": "toast", "level": "info|success|warn|error", "message": "..." }
   ```

---

## 5. 扩展契约：核心引擎一键安装配置 & Mikan 番剧封面墙

### 5.1 核心引擎一键安装与配置
- `POST /api/engines/install-all`
  - 功能：一键安装全部缺失的基础核心引擎（`aria2c`, `yt-dlp`, `BBDown`, `ffmpeg`）。
  - Response: `{ "ok": true, "installed": ["yt-dlp"], "failed": {}, "engines": [ ...EngineStatus ], "message": "..." }`
- `POST /api/engines/{engine_name}/configure`
  - Body: `{ "settings_patch": { ...AppSettings 局部字段 }, "set_as_default_bt": false, "test_connection": true }`
  - Response: `{ "ok": true, "connected": true, "engine": EngineStatus, "settings": AppSettings, "message": "..." }`

### 5.2 动画番剧封面墙（仿 Mikan）
- `GET /api/anime/bangumi`
  - Query: `day` (`all|mon|tue|wed|thu|fri|sat|sun|movie|ova`), `q` (可选关键词)
  - Response:
    ```json
    {
      "items": [
        {
          "bangumi_id": "3456",
          "title": "胆大党",
          "cover_url": "https://mikanani.me/images/Bangumi/...",
          "day_of_week": "fri",
          "day_label": "星期五",
          "update_text": "2026/11/20 更新",
          "updated_today": true,
          "rss_url": "https://mikanani.me/RSS/Bangumi?bangumiId=3456",
          "cover_theme": "slate"
        }
      ],
      "total": 12,
      "is_fallback": false,
      "message": null
    }
    ```
- `GET /api/anime/bangumi/{bangumi_id}`
  - Response:
    ```json
    {
      "bangumi_id": "3456",
      "title": "胆大党",
      "cover_url": "https://mikanani.me/images/Bangumi/...",
      "day_of_week": "fri",
      "day_label": "星期五",
      "rss_url": "https://mikanani.me/RSS/Bangumi?bangumiId=3456",
      "subgroups": [
        { "id": "583", "name": "ANi", "rss_url": "https://mikanani.me/RSS/Bangumi?bangumiId=3456&subgroupid=583", "count": 8 }
      ],
      "torrents": [ ...MediaItem ],
      "is_fallback": false,
      "message": null
    }
    ```
