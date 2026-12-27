# Every Downloader 前后端接口契约 (`docs/api-contract.md`)

## 游戏资源库

以下接口沿用 X-ED-Token 会话校验。密钥、分享口令、临时地址和解压密码不进入搜索缓存或任务标题。游戏与普通网盘任务共用传输中心，不新增媒体类别。搜索可直接识别 TouchGal 条目地址和煌星次元站帖子地址。仅保留公开编号和固定域名，不将网址转交其他聚合检索服务。

- `GET /api/games` 接受 `q`、`section`（all / updates / hot / new / translated / domestic / free / demo / patches）、`source`、`adult`、`cursor`、`platform`、`sort` 和可选的 `month`（YYYY-MM，用于 new 发售日历），返回 `{items: Game[], next_cursor, notices: string[], links: GameLink[]}`。发现页优先近期发行的游戏，updates 聚合各站公开更新，按作品去重。搜索按名称跨年代查找。目录层的 links 兼容保留为空数组，不返回通用站点入口。
- `Game` 包含 key、title、original、cover、banner、intro、date、company、tags、platforms、languages、ratings、minutes、adult、free、refs、links、related。banner 为作品横图，缺失时为空。key 是来源和编号，refs 保存跨站作品编号。GameLink 包含 source、label、kind、action（page / direct / resolve）、url、resource_id、platform、language、size、count。count 是原站明确标出的资源数量，未知时为空。page 只指向对应的作品、版本、商店或资料页。direct 用于公开压缩包，resolve 仅在用户点击时取下载方式。资料和商店与下载资源分开展示。
- `POST /api/games/detail` 请求 `{game: Game, adult: boolean}`，返回 `{game, notices}`。按关联编号合并本体、补丁与相关作品。
- `POST /api/games/resolve` 请求 `{resource_id, adult}`，返回 `{mirrors: [{id,label,url,passcode,password,hosted}]}`。托管镜像不下发临时地址，加入队列只传资源和镜像编号。响应禁止缓存。
- `GET /api/games/access` 返回 `{nextmoe:boolean,touchgal:boolean}`，仅表示是否已配置。
- `PATCH /api/games/access` 请求仅含待修改的同名密钥字符串，空值清除。凭证由本地保险库保存，返回更新后的配置状态。
- `GET /api/games/library` 返回 `{items: GameRecord[]}`。GameRecord 为 `{game, favorite, executable, seconds, folder, running, has_password, note, archives}`。archives 按任务列出已归档文件夹，每条包含 `{folder, kind, method, provider}`。method 取网盘、直链或授权取链，不含临时下载地址。
- `POST /api/games/library` 请求 `{game, favorite?, password?}`，空密码表示清除。返回更新后的记录。
- `POST /api/games/library/{key}/pick` 在本机选择程序，返回记录。
- `POST /api/games/library/{key}/launch` 只启动先前明确选定且未改动的程序，返回记录。
- `POST /api/games/library/{key}/password` 仅在用户请求查看时返回 `{password}`。
- `DELETE /api/games/library/{key}` 仅移除记录及对应密码，返回 `{ok}`。
- `POST /api/tasks` 仍使用 cloud 与 http_tree，options 可附加 `game_id`、`game_title`、`game_kind`、`game_extract`。payload 使用既有 files 或单个 url、filename，LetMoe 托管资源使用 `{resource_id,mirror_id,adult}`。游戏归档在下载根目录 Games 下按作品与本体、补丁等类别分开，保留任务隔离。检测分卷，按需解压，不自动运行。

> 本文档为 `apps/desktop`（前端）与 `core`（Python FastAPI 后端）的**唯一接口真源**。所有字段均使用 `snake_case`（JSON）。

## 1. 服务约定与鉴权

- 默认开发地址：`http://127.0.0.1:18765`（生产 Tauri Sidecar 启动时可通过 `--port` 与 `--token` 注入随机端口和会话 Token）。
- 在工程根目录运行 `.\dev.ps1` 会启动 Sidecar 和 Vite。前端默认端口为 `1420`。例如 `.\dev.ps1 -BackendPort 0 -FrontendPort 1421` 会为后端分配空闲端口，前端的 `/api` 和 `/ws` 代理都使用 Sidecar 报告的实际端口。
- 若后端启动时配置了 `ED_SESSION_TOKEN`（非空），请求需携带头 `X-ED-Token: <token>`，WebSocket 携带 `?token=<token>`；默认开发模式 `ED_SESSION_TOKEN` 为空则免鉴权。
- 浏览器开发模式使用 `VITE_ED_TOKEN` 发送会话 Token。启用开发鉴权时，将它设为与 `ED_SESSION_TOKEN` 相同的值。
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
- `category`: `"anime" | "movie" | "audio" | "streaming" | "cloud"`
- `subtype`: `null | "album" | "ost" | "single" | "asmr"`
- `preferred_engine`: `"aria2" | "qbit" | "http_tree" | "ytdlp" | "bbdown" | "slskd"`

资源比较使用 `metadata` 可选扩展字段。无可信数据时省略或返回 null，客户端不得把未知数据当成零参与筛选和排序。

- `work_tags` 为音声标签数组，元素包含检索原名 `name` 和显示名 `label`。未提供标签目录的来源不参与按标签包含或排除的检索。
- `rating` 为原站评分，asmr.one 满分 5，影视满分 10。`rating_count` 为评价人数，`sales` 为站点公布的销量，均为非负整数。asmr.one 的 `published_at` 取上架日期，缺失时使用发行日期。`release_date` 保留原发行日期。
- `release_year` 为影片上映年份。`language` 为节目语言，`episode` 为节目序号，`subtitle_known` 表示来源明确提供了字幕状态。
- 标签“满足任一”由客户端分别按单标签请求相同页码并合并去重。排除、范围、声优和社团等条件在已取得的数据上先筛选再分页，支持分批补取，计数只覆盖已获取资源。

### 2.2 `SubtitleItem`
```json
{
  "id": "osv3-98211",
  "provider": "opensubtitles_v3",
  "title": "沙丘2.BluRay.简英双语特效.ass",
  "language": "简英双语",
  "format": "ASS",
  "match_score": 98,
  "download_url": "https://opensubtitles-v3.strem.io/...",
  "direct_download": true,
  "external_url": null,
  "requires_manual_verify": false
}
```
- `direct_download`: `true` 表示可直接随正片下载绑定；`false` 表示仅作网页外链参考（需通过 `external_url` 前往原页获取）。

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
  "is_fallback": false,
  "message": null,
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
`kind`: `"wav" | "flac" | "mp3" | "lrc" | "img" | "other"`；上游离线或不可达时返回 `is_fallback: true` 与可读 `message`（不伪造假下载链接）。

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

### 2.5 `DownloadTask` & `ProviderHealth`
```json
{
  "id": "tsk-a1b2c3d4",
  "title": "Dune.Part.Two.2024.1080p.BluRay + OpenSubtitles 简英双语.ass",
  "category": "movie",
  "subtype": null,
  "provider": "tpb",
  "engine": "aria2",
  "engine_badge": "aria2c + OpenSubtitles v3",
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
  "error_code": null,
  "recovery_action": null,
  "sub_files": [
    { "name": "Dune.Part.Two.2024.mkv", "total_bytes": 6871800000, "downloaded_bytes": 4260500000, "progress": 62.0, "status": "downloading" }
  ],
  "created_at": "2026-11-19T08:00:00Z",
  "updated_at": "2026-11-19T08:05:00Z"
}
```
- `status`: `"queued" | "resolving" | "downloading" | "paused" | "postprocessing" | "completed" | "failed" | "cancelled"`
- `category`: `"anime" | "movie" | "audio" | "streaming" | "cloud" | "convert"`
- `engine`: `"aria2" | "qbit" | "http_tree" | "ytdlp" | "bbdown" | "slskd" | "ffmpeg"`
- `recovery_action`: `null | "retry" | "open_settings:engines" | "open_settings:proxy" | "relogin:bilibili" | "relogin:cloud" | "relogin:music" | "manual_verify"`
- `ProviderHealth`: `{ "ok": true, "count": 25, "status": "healthy", "error_code": null, "message": null, "latency_ms": 320, "cached": false, "is_fallback": false, "cooldown_until": null }`；其中 `status` 取 `"healthy" | "degraded" | "proxy_required" | "auth_required" | "blocked" | "offline" | "circuit_open"`。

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

以下为新配置的默认值。`PUT /api/settings` 支持仅提交变更字段。`qbit_path` 记录导入的 qBittorrent 路径，已保存的路径在提交空字符串时会保留。`cloud_github_mirror` 用于无鉴权请求头和签名参数的公开 GitHub 文件地址。

`proxy_enabled=false` 使用直连。开启代理后，`proxy_follow_system=true` 会在每次新的列表查询或下载任务开始时读取 Windows 当前启用的代理服务器，系统关闭代理时直连。分协议配置优先取 HTTPS 的代理地址。此模式读取显式服务器地址，暂不解析 PAC 脚本。`proxy_follow_system=false` 使用手动地址 `proxy_url`。切换模式保留手动地址，旧配置沿用原有的直连或手动模式。

```json
{
  "theme": "dark",
  "accent": "sakura",
  "proxy_enabled": false,
  "proxy_url": "",
  "proxy_follow_system": false,
  "download_dir": "Downloads",
  "max_concurrent_tasks": 3,
  "clipboard_sniff_enabled": true,
  "bt_engine": "aria2",
  "aria2_rpc_url": "http://127.0.0.1:6800/jsonrpc",
  "aria2_rpc_secret": "",
  "qbit_url": "http://127.0.0.1:8080",
  "qbit_username": "",
  "qbit_password": "",
  "qbit_path": "",
  "slskd_url": "http://127.0.0.1:5030",
  "slskd_api_key": "",
  "tmdb_api_key": "",
  "bilibili_cookie": "",
  "subhd_cookie": "",
  "rss_interval_minutes": 30,
  "cloud_search_endpoint": "https://pan.dr7786.top",
  "cloud_github_mirror": "",
  "cloud_auto_sniff": true,
  "auto_check_updates": true,
  "has_aria2_rpc_secret": false,
  "has_qbit_password": false,
  "has_slskd_api_key": false,
  "has_tmdb_api_key": false,
  "has_bilibili_cookie": false,
  "has_subhd_cookie": false
}
```
`accent` 默认值为 `"sakura"`，支持 `"sakura" | "mono" | "cobalt" | "emerald" | "amber" | "violet" | "slate"`。敏感凭证在数据库中经 Windows DPAPI 加密保存，`GET /api/settings` 默认返回脱敏空串与 `has_*` 布尔配置状态（且导出至 `settings.json` 时绝不包含明文凭证）；提交空字符串保留原密钥，提交非空值覆写，通过 `PATCH /api/settings` 传 `null` 或显式清空标记可清除密钥。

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

- `GET /api/health` → `{ "status": "ok", "version": "1.1.6", "uptime_sec": 12.3, "free_disk_bytes": 448824082432, "free_disk_text": "418 GB" }`
- `POST /api/system/shutdown` → `{ "ok": true }`
- `GET /api/system/clipboard` 返回 `{ "text": "…" }`。读取 Windows 剪贴板的 Unicode 纯文本，最多 8192 个字符。剪贴板为空、暂时无法读取或运行在其他平台时返回 `{ "text": "" }`。
- `GET /api/system/update/check`：检查 GitHub Releases（`Mikuku-Kawaii/EveryDownloader`）最新正式版本。可选查询参数 `refresh`（布尔值，默认 `false`，`true` 忽略 10 分钟内存缓存）。响应字段：`ok`、`status`（`up_to_date|available|error`）、`current_version`、`latest_version`、`update_available`、`repo`、`release_name`、`release_notes`、`published_at`、`release_url`、`asset_name`、`asset_size`、`download_url`、`sha256`、`downloaded_path`、`checked_at`、`message`。网络错误或限流时返回 `ok=false`、`status="error"` 与中文提示，不抛出 HTTP 500。
- `GET /api/system/update/status`：查询当前安装包下载与校验状态，返回 `state`（`idle|downloading|verifying|ready|error`）、`version`、`asset_name`、`downloaded_bytes`、`total_bytes`、`progress`、`speed_bps`、`file_path`、`sha256_verified`、`message`。
- `POST /api/system/update/download`：后台流式下载最新 Windows `.msi` 安装包至应用数据目录 `updates/`，自动应用系统/手动代理及 `cloud_github_mirror`（镜像失败时自动回退官方直连），校验 OLE MSI 文件头与 SHA-256（若发布页附带 `SHA256SUMS.txt` 或 `.sha256`）。返回当前 `AppUpdateDownloadState`。无可用更新或缺少安装包时返回 HTTP 409。
- `POST /api/system/update/install`：后端兜底安装入口（桌面端优先通过原生 Tauri 命令 `install_update_msi` 拉起 `msiexec /i` 并退出应用解除文件占用）。校验就绪安装包严格位于 `updates/` 目录且为合法 MSI 后启动安装程序，返回 `{ "ok": true, "msi_path": "...", "message": "..." }`。
- `GET /api/proxy/image` 接收必填查询参数 `url`，其值为 URL 编码后的公网 HTTP(S) 图片地址。配置会话 Token 时可以使用 `X-ED-Token` 请求头，或供 `<img>` 使用的 `token` 查询参数。成功响应为原始图片字节，`Content-Type` 为对应的 `image/*`，正常缓存时长为 86400 秒。上游临时不可达时可复用已保存的封面，浏览器对该回执缓存 60 秒。Mikan 官方静态封面在有效 IPv4 旁收到缺少服务器的 Teredo IPv6 记录时，固定连接校验过的 IPv4 地址并保留原域名 TLS 校验。地址无效返回 400，禁止访问的主机返回 403，图片超过 8 MiB 返回 413，媒体类型错误返回 415，上游获取失败返回 502。

### 万能嗅探

- `POST /api/sniff`
  - 识别 `https://japaneseasmr.com/{数字编号}/` 为 `kind=asmr`、`provider=japanese_asmr`、`action=asmr`、`engine=ytdlp`。`code` 是站内文章编号，`normalized_url` 是作品链接。通过该来源的搜索获取单部作品，无需请求 asmr.one 文件树。站点首页使用 `code=null`，仅打开目录。
  - 启用 `cloud_auto_sniff` 后，匹配到网盘分享时返回 `kind="cloud"`、`action="cloud"`、`engine="http_tree"`。`provider` 为平台标识，`normalized_url` 为分享地址，`code` 为提取码或 `null`。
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

### 聚合搜索与来源健康诊断
- `GET /api/providers/health`
  - 返回全部数据源的实时健康快照与分类汇总：`{ "ok": true, "summary": { "online": 20, "degraded": 2, "proxy_required": 0, "auth_required": 3, "blocked": 2, "offline": 0, "total": 27 }, "providers": [ { "id": "nyaa", "name": "Nyaa", "category": "anime", "access_mode": "direct", "channel": "proxy_or_direct", "fallback_alternatives": ["dmhy", "acgrip"], "ok": true, "count": 25, "status": "healthy", "error_code": null, "message": null, "latency_ms": 1800, "cached": false, "is_fallback": false, "cooldown_until": null } ] }`。
- `POST /api/providers/{provider_id}/probe`
  - 重置对应数据源熔断状态并执行单源探测，返回最新单源诊断项 `{ "ok": true, "provider": { ... } }`。
- `GET /api/search/unified`
  - 首页融合搜索：接受必填 `q` 与可选 `limit_per_category`（默认 4）、`refresh`（默认 false），并行检索 `anime`、`movie`、`audio`、`public_library`，返回 `{ "query": "...", "elapsed_ms": 950, "total_count": 16, "groups": { "anime": [...], "movie": [...], "audio": [...], "public_library": [...] }, "provider_status": { ... } }`。
- `GET /api/search`
  - 必填查询参数 `category` 取 `anime`、`movie` 或 `audio`。可选参数为 `subtype`（`album|ost|single|asmr`）、`provider`（默认 `all`）、`q`、`day`、`quality`、`genre`、`subtitle_lang`、`sort`、`min_seeders`（非负整数）、`has_lrc_only`（布尔值）、`direct_only`（布尔值，默认 `false`；音频检索设为 `true` 时仅返回具备真实可下载载荷的条目，并自动跳过无登录不可直下的纯浏览源）、`page`（从 1 开始，默认 1）与 `refresh`（默认 `false`）。
  - **严格 `is_fallback` 语义**：仅当当前请求所有有效参与源均未命中真实数据而退回离线快照时 `is_fallback=true`；单个未配置（如 `slskd`）或反爬熔断源绝不连坐污染整页 `is_fallback`。
  - 电影检索接受中文译名、原片名和 IMDb 影片编号，可用括号附上发行年份。资源检索和影片资料共用片名匹配缓存。可确认译名时按来源使用原片名或 IMDb 编号，保留按用户原词检索的路径，并剔除与查询无关的榜单回包。明确指定编号或年份时排除已知冲突的版本。电影及动画种子的 `min_seeders` 在截取本地候选页前应用。
  - 电影关键词结果的 `metadata.search_relevance` 为匹配等级，3 表示 IMDb 编号一致，2 表示完整片名一致，1 表示关键词命中。默认和 `sort=相关度` 按此等级排列。音频明确指定 `subtype=single` 或 `ost` 时只返回对应类型的作品。
  - 动画种子源为 `nyaa`、`mikan`、`dmhy`、`bangumi_moe`、`acgrip`、`tokyotosho`、`subsplease`、`acgnx`、`kisssub`、`comicat`、`knaben_anime`。电影/剧集源为 `tpb`、`yts`、`knaben`、`eztv`、`torrents_csv`、`knaben_tv`、`archive_movies`、`blender`、`nyaa_live`（真人影视）、`nasa`（航天纪录影像）。专辑和原声源为 `bilibili_music`、`youtube_music`、`nyaa_audio`、`bandcamp`、`slskd`、`dmhy_music`、`zophar`、`ocremix`、`archive_audio`、`deezer`、`openverse_audio`、`hearthis`、`knaben_audio`（`khinsider` 因 CF 403 熔断降级，保留诊断标识）。ASMR/播客/有声书源为 `asmr_one`、`japanese_asmr`、`ximalaya_asmr`、`firstory_asmr`、`asmr_jp`、`asmr_en`、`youtube`、`youtube_channels`、`podcasts`、`librivox`。
- 音乐目录 `netease`、`qqmusic`、`youtube_music` 在综合音频视图（`album`）和单曲视图（`single`）返回 `subtype="single"`。空关键词读取平台榜单，关键词检索曲名及艺人。每首包含 `metadata.source_url` 原站地址。`metadata.access_mode` 为 `download`、`account_download`、`preview` 或 `platform`。仅提供试听或官网访问时下载载荷为空。网易云和 QQ 音乐公开可下载曲目的 `http_tree` 任务载荷为 `{"music_id":"歌曲标识"}`，执行和重试时重新校验权限、获取当时的音频地址。YouTube Music 的公开曲目提交原始音乐链接给 `ytdlp`，使用 `audio_only=true`。平台将曲目标为不可用且仍提供编号时，返回 `platform` 并保留准确的歌曲原页。
  - 流媒体嗅探与解析支持 `youtube_music`、`vimeo`、`dailymotion`、`nicovideo`、`soundcloud`、`peertube`、`archive_video`，复用 `ytdlp` 或 `bbdown`。YouTube Music 保留歌曲或歌单原链接。
  - 聚合结果按磁链的 BT 信息哈希或同一视频去重，`provider_status` 保留各来源原始回执。BT 条目可在 `metadata.info_hash` 中提供规范的十六进制哈希。HTTP 影片、播客和游戏原声提供可交给 `http_tree` 的单文件或 `files` 载荷。一个来源失败时仍返回其他来源的条目。
  - `youtube_channels` 读取创作者公开的频道订阅，按作品元数据筛选 ASMR，并与关键词检索共用视频主键。`podcasts` 通过 iTunes Podcasts API 动态检索全网播客 RSS 音频附件。`librivox` 提供有声书 ZIP 直下。三者在仅看 LRC 时跳过。
  - `audio/asmr` 另支持 `ximalaya_asmr`（喜马拉雅）、`firstory_asmr`（Firstory）、`asmr_jp`（日语节目）、`asmr_en`（英语节目）。四个来源按标题和节目名筛选公开 RSS，每页 24 期。提供时长时填写 `metadata.duration_text`。使用 `http_tree` 下载 `download_payload.url`，文件大小以实际 HTTP 响应为准。喜马拉雅的 MP3 和 M4A 按实际文件头归档。
  - 在 `category=audio&subtype=asmr` 时，`provider=asmr_one` 或 `all` 可重复传入 `asmr_tag`（标签原名，最多 5 个不同值）和可选 `asmr_age=general|adult`。指定任一条件后仅查询支持它们的 asmr.one，在分页之前同时匹配关键词、全部标签、分级和 `has_lrc_only`。分级和字幕不计入标签数。标签名限 1 至 100 字，组合检索的关键词限 200 字，均不可含控制字符或 `$`。组合条件无效返回 400。
  - `japanese_asmr`（Japanese ASMR）默认分页浏览全年龄目录。站内搜索需要验证，关键词、RJ 编号和声优在公开目录中本地匹配，每次检索连续三页。`q` 也可直接传入作品链接。结果的 `download_payload.url` 保留作品页地址。下载时重新读取公开播放器，以 `ytdlp` 和 FFmpeg 将完整 HLS 音频保存为 M4A。没有可用播放器的详情只提供原页入口。上述五个来源在仅看 LRC 时都跳过。
  - 在 `audio/asmr` 分类中，`youtube` 查询前 8 个候选视频，返回有 ASMR 元数据线索的作品。每个条目的 `download_payload.url` 是固定的视频原链接，`metadata.artist` 和 `metadata.duration_text` 在来源提供时填写。该来源仅提供第一页，启用 `has_lrc_only` 时跳过。引擎缺失或上游不可用时返回空列表及对应的 `provider_status.youtube` 故障原因。
  - Response:
    ```json
    {
      "items": [ ...MediaItem ],
      "total": 4,
      "page": 1,
      "is_fallback": false,
      "provider_status": {
        "nyaa": { "ok": true, "count": 2, "status": "healthy", "message": null }
      }
    }
    ```

### 电影元数据与字幕联动
- `GET /api/movies/meta?q=Dune+Part+Two`
  - Response: `{ "title": "沙丘 2 · Dune: Part Two (2024)", "original_title": "Dune: Part Two", "year": 2024, "imdb_id": "tt15239678", "tmdb_rating": 8.5, "poster_code": "DUNE II", "poster_url": null, "overview": "...", "is_fallback": false }`
- `GET /api/subtitles/search?q=Dune+Part+Two&imdb_id=tt15239678&source=all&lang=zh_en`
  - Response: `{ "items": [ ...SubtitleItem ], "total": 3, "primary_source": "SubHD", "is_fallback": false, "provider_status": {} }`

### ASMR 文件树
- `GET /api/asmr/tags`
  - 返回 asmr.one 公开标签数组，每项包含字符串 `id`、原名 `name`、中文显示名 `label`、其他语言名称数组 `aliases` 和非负整数 `count`（站点作品总数）。按代理配置缓存 30 分钟，`refresh=true` 重新读取。上游不可用时返回 502，仍可使用其他筛选。
- `GET /api/asmr/{work_id}/tracks`
  - Response: `AsmrWorkDetail`

### 流媒体解析与站内发现
- `POST /api/streaming/parse`
  - Body: `{ "url": "https://...", "prefer_codec": "hevc", "prefer_audio": "dolby", "proxy_policy": "auto", "refresh": false }`
  - `prefer_codec` 规范枚举为 `"auto" | "av1" | "hevc" | "h264" | "vp9"`，`prefer_audio` 为 `"auto" | "flac" | "opus" | "aac" | "dolby"`，`proxy_policy` 为 `"auto" | "proxy" | "direct"`（后端同时兼容旧中文文案归一化）；`refresh: true` 时绕过缓存强制重扫。
  - Response: `StreamParseResult`
  - YouTube 单视频分享链接（含 `/live/{id}`）按视频 ID 归一化。根据实际标题、频道、标签或简介话题设置 `is_asmr_hint`，供用户确认是否提取音频和归档。`platform_tag` 按平台元数据标明正在直播、预约直播或直播回放。仅有分享路径时使用普通平台标签。
- `GET /api/streaming/discover`
  - 站内流媒体发现：参数 `source=bilibili|niconico|peertube`（默认 `bilibili`）、`q`（可选关键词，空时返回热门榜单）、`page`（默认 1）、`refresh`（默认 false），返回 `{ "source": "bilibili", "items": [ ...MediaItem ], "total": 20, "provider_status": { ... } }`。

### 任务队列
- `GET /api/tasks` → `{ "tasks": [ ...DownloadTask ], "summary": { "active_count": 3, "total_speed_bps": 26004684, "total_speed_text": "24.8 MB/s", "free_disk_bytes": 448824082432, "free_disk_text": "418 GB" } }`
- `POST /api/tasks`
  - Body:
    ```json
    {
      "title": "...",
      "category": "anime|movie|audio|streaming|cloud",
      "subtype": null,
      "provider": "nyaa",
      "engine": "aria2|qbit|http_tree|ytdlp|bbdown|slskd",
      "engine_badge": "aria2c · BT",
      "payload": {},
      "options": {
        "subtitle_url": null,
        "selected_files": [],
        "selected_groups": []
      }
    }
    ```
    电影任务允许 `options.subtitle_url = null`（不挂载字幕、仅下载正片）；ASMR 与公开树任务同时支持 `options.selected_files`（逐曲/逐文件路径精准勾选）与 `options.selected_groups`。
  - Response: `DownloadTask` (HTTP 201)
- `POST /api/tasks/{task_id}/pause` → `DownloadTask`
- `POST /api/tasks/{task_id}/resume` → `DownloadTask`
- `POST /api/tasks/{task_id}/retry` → `DownloadTask`
  电影下载已完成、后处理失败时，重试会核对并复用 `save_path` 内的正片。旧记录选择了无直链或需手动验证的字幕时，正片单独归档，`detail_text` 说明字幕未绑定的原因。
- `DELETE /api/tasks/{task_id}` → `{ "ok": true, "id": "..." }`
- `POST /api/tasks/pause-all` → `{ "affected": 2 }`
- `POST /api/tasks/resume-all` → `{ "affected": 2 }`
- `POST /api/tasks/clear-completed` 省略请求体，清理 `completed`、`cancelled` 两种状态的任务记录。响应 `{ "removed": 2 }` 给出移除的记录数，下载文件保留。
- `POST /api/tasks/clear-inactive` 接受可选请求体 `{ "delete_files": false }`。默认只移除 `queued`、`paused`、`completed`、`failed`、`cancelled` 记录。传入 `true` 时仅依据 `task_artifacts` 清单删除该任务独占的临时/归档文件并按需清理空目录，**严禁删除共享媒体库目录内其他任务的产物**。响应示例为 `{ "removed": 3, "deleted_files": 1, "skipped_active": 2 }`。`skipped_active` 是保留的 `resolving`、`downloading`、`postprocessing` 任务数。

两种批量清理完成后，`/ws/tasks` 都会推送新的 `snapshot`。

在 qBittorrent 或 aria2 RPC 中暂停下载，队列会同步为 `paused` 并释放并发槽位。从软件恢复任务时继续使用原种子或 GID。网盘任务按 `Cloud/<平台>/<标题>-<任务编号>/` 归档，文件或文件树的具体位置以 `save_path` 为准。

### Mikan RSS 追番
- `GET /api/rss/subscriptions` → `{ "items": [ ...RssSubscription ], "interval_minutes": 30 }`
- `POST /api/rss/subscriptions` → `RssSubscription` (HTTP 201)
- `PATCH /api/rss/subscriptions/{sub_id}` → `RssSubscription`
- `DELETE /api/rss/subscriptions/{sub_id}` → `{ "ok": true }`
- `POST /api/rss/sync` → `{ "synced_count": 2, "new_tasks": 0, "message": "已同步 2 条 Mikan RSS 订阅" }`

`last_synced_at` 记录最近一次成功同步的时间。失败原因写入 `status_text`。首次成功同步命中超过三条历史条目时，只将最新一条加入队列。

### 设置与引擎中心

音乐账号位于设置的「账号中心（音乐 & 网盘）」页。网易云与 QQ 音乐支持登录状态校验，可返回 `metadata.access_mode="account_download"`，表示当前账号对这首歌具有下载权限。YouTube Music 支持绑定本机浏览器或 `cookies.txt` 给 `yt-dlp` 鉴权。下列端点使用同一会话 Token，回执禁止缓存。

| 接口 | 回执与行为 |
| --- | --- |
| `GET /api/music/accounts` | 返回 `{ netease, qqmusic, youtube_music }` 三平台统一状态（含 `status`, `nickname`, `persistent`, `auth_mode`, `detail`）。 |
| `GET /api/music/accounts/netease` | `{status, nickname, persistent}`。状态为 `signed_out`、`connected` 或 `expired`。 |
| `POST /api/music/accounts/netease/verify` | 在网易云官方重新核对已连接的账号（国内接口优先直连并携带 PC 环境头），网络错误保留现有连接。 |
| `POST /api/music/accounts/netease/cookie` | 请求 `{credential}`（支持 `MUSIC_U` 或整段 Cookie），验证通过后 DPAPI 加密保存，返回 `{status, nickname, persistent}`。 |
| `POST /api/music/accounts/netease/login` | 生成官方扫码会话（优先 `type=3`，回退 `type=1`），返回 `{id, qr_image, expires_in}`，二维码由本机生成。 |
| `GET /api/music/accounts/netease/login/{login_id}` | 返回 `{status}`（`waiting`、`scanned`、`expired` 或 `connected`）；遇风控拦截返回 `409 MUSIC_LOGIN_RISK`。 |
| `DELETE /api/music/accounts/netease/login/{login_id}` | 取消该二维码，返回 `{ok:true}`。 |
| `DELETE /api/music/accounts/netease` | 断开本机网易云账号并取消待确认的二维码，返回退出后的账号状态。 |
| `GET /api/music/accounts/qqmusic` | 返回 QQ 音乐平台状态 `MusicPlatformStatus`。 |
| `POST /api/music/accounts/qqmusic/cookie` | 请求 `{credential}`（校验 `uin`/`wxuin` 与 `qqmusic_key`/`qm_keyst`），验证登录态并加密保存。 |
| `POST /api/music/accounts/qqmusic/verify` | 实时核验 QQ 音乐本机会话，明确未登录时标记失效。 |
| `DELETE /api/music/accounts/qqmusic` | 清除本机 QQ 音乐凭证，返回最新状态。 |
| `GET /api/music/accounts/youtube_music` | 返回 YouTube Music 会话接入方式与状态。 |
| `POST /api/music/accounts/youtube_music/config` | 请求 `{mode: "browser" \| "cookies_txt", browser?, cookies_txt?, verify?}`，校验并加密保存（`verify=true` 时调用只读 `yt-dlp` 检测）。 |
| `POST /api/music/accounts/youtube_music/verify` | 重新验证已保存的本机浏览器或 `cookies.txt` YouTube Music 会话。 |
| `DELETE /api/music/accounts/youtube_music` | 清除本机 YouTube Music 会话配置。 |

Windows 使用当前系统用户的 DPAPI 加密保存全部音乐凭证，其他系统仅在本次运行内使用；桌面端 Tauri 壳另提供 `open_music_login`、`finish_music_login`、`cancel_music_login` 无痕内置网页登录命令。设置导出、搜索结果和任务载荷均不含任何账号凭据。
- `GET /api/settings` → `AppSettings`
- `GET /api/settings/system-proxy` → `{ "address": "http://127.0.0.1:7890" }`。返回系统当前代理的协议、主机和端口，直连时返回空字符串，地址省略认证信息。
- `PUT /api/settings` → `AppSettings`
  - 全量/局部兼容更新配置（不再误吞用户的 qBittorrent 清空重置操作）。
- `PATCH /api/settings` → `AppSettings`
  - 显式局部更新配置字段，支持单字段更新与明确清空密钥。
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
5. **心跳保活 (`ping` / `pong`)**：
   - 服务端每 20 秒发送 `{ "type": "ping", "ts": 1734200000 }`，客户端回复 `{ "type": "pong", "ts": 1734200000 }`；连续 3 次未应答（或未发送任意客户端消息）将按 `1001` 断开连接。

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
  - 可选查询参数 `day` 取 `all|mon|tue|wed|thu|fri|sat|sun|weekend|movie|ova`，默认为 `all`。`q` 为搜索词，`refresh` 和 `wait_for_refresh` 默认为 `false`。
  - 可选 `season` 形如 `2026-Q3`（第一季度为冬季），与关键词搜索互斥。省略时读取首页。返回的 `season` 为本页所属季度，首页的 `seasons` 按从新到旧列出站点实际提供的季度。每季度的星期和分页共用同一份目录。往季无法获取时优先返回那一季自己的快照。
  - 同一搜索词及代理配置下的所有星期共用一份周表。桌面端启动时在后台刷新首页。普通查询可立即读取上次成功保存的周表并在后台更新，强制刷新会等待本次更新。数据源暂时不可用时优先返回最近成功的周表并标记 `is_fallback`。
  - 若返回的是后台更新期间的磁盘快照，`refresh_pending` 为 `true`。客户端先展示快照，再用相同条件和 `wait_for_refresh=true` 取得本次刷新结果。后台更新已经完成时直接返回最新的内存结果。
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
      "refresh_pending": false,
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

### 5.3 一键自动配置与系统软件/文件交互

探测到可用的系统代理时会开启“跟随系统”，已有的可达手动代理仍沿用手动模式。已在跟随系统时，探测只报告当前生效的地址或直连状态。
- `POST /api/settings/auto-configure`
  - Body: `{ "detect_proxy": true, "start_local_services": true, "install_missing_engines": false }`
  - 功能：一键自动探测本机代理（Windows 系统代理及常见本地端口如 `7897`/`7890`/`10809`/`10808`）、规范并确保下载目录存在、扫描本机已装引擎与外部软件（`aria2c`/`qBittorrent`/`slskd`/`yt-dlp`/`BBDown`/`ffmpeg`），若已装 `aria2c.exe` 且 RPC 未起则自动拉起本地 RPC 服务。用户选定的 qBittorrent 在 WebUI 离线时仍为默认 BT 引擎。
  - Response:
    ```json
    {
      "ok": true,
      "actions": [
        { "key": "proxy", "label": "网络代理", "status": "applied", "detail": "已探测到本机代理 http://127.0.0.1:7897 并自动开启" },
        { "key": "download_dir", "label": "下载目录", "status": "ok", "detail": "已确认目录可写：C:\\Users\\...\\Downloads\\EveryDownloader" },
        { "key": "aria2c", "label": "aria2c 内核", "status": "applied", "detail": "已自动拉起本地 aria2c RPC 服务" }
      ],
      "settings": { ...AppSettings },
      "engines": [ ...EngineStatus ],
      "message": "一键自动配置完成：..."
    }
    ```
  - `status` 取值：`"applied" | "ok" | "skipped" | "warn"`
- `POST /api/system/open`
  - Body:
    ```json
    {
      "target_type": "download_dir | bin_dir | data_dir | config_file | engine_dir | engine_file | app | url | path",
      "target": "aria2c | qbittorrent | slskd | bbdown_login | https://... | C:\\..."
    }
    ```
  - 功能：安全请求系统打开对应软件、文件夹、配置文件或外部网页（绝不使用 `shell=True`；`url` 仅允许 `http://`/`https://`；`config_file` 同步导出最新 `settings.json` 至数据目录后打开；`engine_file` 在资源管理器定位高亮对应 `.exe`；`app` 支持拉起 `aria2c` RPC、`qbittorrent`、`slskd` 或独立终端运行 `BBDown login` 扫码登录）。
  - Response: `{ "ok": true, "opened_path": "...", "message": "已打开..." }`
- `POST /api/system/pick`
  - Body: `{ "mode": "directory | executable | file | media_files", "title": "选择下载目录", "initial_dir": null }`
  - 功能：呼起 Windows 原生文件夹/文件（支持 `media_files` 多选音视频）选择对话框并返回用户选中的路径。
  - Response: `{ "ok": true, "cancelled": false, "path": "D:\\Downloads", "paths": ["D:\\Downloads"], "message": "已选择路径" }`
- `POST /api/engines/{engine_name}/import`
  - Body: `{ "executable_path": "C:\\Tools\\aria2c.exe", "launch_after_import": true }`
  - 功能：将用户通过原生文件选择框挑选的本机可执行文件（校验 PE `MZ` 头与对应引擎标识）导入至核心引擎目录（对于 `qBittorrent` 则校验后直接启动并探测 WebUI 连通性），返回最新引擎状态与中文提示。
  - Response: `{ "ok": true, "engine": EngineStatus, "message": "已导入并验证 aria2c" }`

### 5.4 本地持久化缓存管理与刷新参数
- `GET /api/cache/stats`
  - 功能：返回本地磁盘图片缓存与接口 TTL 缓存占用统计。
  - Response:
    ```json
    {
      "image_count": 42,
      "image_bytes": 12582912,
      "api_entries": 6,
      "total_bytes": 12582912,
      "total_text": "12.0 MB",
      "cache_dir": "C:\\Users\\...\\EveryDownloader\\cache"
    }
    ```
- `POST /api/cache/clear`
  - 功能：清理本地磁盘图片、内存接口缓存及持久化的番剧周表。
  - Response: `{ "ok": true, "cleared_files": 42, "freed_bytes": 12582912, "message": "已清理 42 项缓存，释放 12.0 MB 空间" }`
- 查询刷新参数：`GET /api/search`、`GET /api/anime/bangumi`、`GET /api/anime/bangumi/{bangumi_id}`、`GET /api/movies/meta` 均支持可选参数 `refresh: bool = false`（为 `true` 时绕过服务端短期 TTL 缓存实时拉取并覆写缓存）。

### 5.5 格式转换与兼容体检（FFmpeg）
- `GET /api/convert/presets`
  - 功能：返回内置 6 套格式转换预设（含 `ae_mp4`、`ae_prores`、`smart_mp4`、`web_mp4`、`audio_wav`、`audio_flac`）及本机 `ffmpeg_available`、`ffprobe_available`、`hw_encoders`（`h264_nvenc` / `h264_qsv` / `h264_amf`）探测结果。
- `POST /api/convert/probe`
  - Body: `{ "path": "D:\\Videos\\sample.mp4" }`
  - 功能：通过 `ffprobe`（缺失时自动回退 `ffmpeg -i`）解析容器、音视频编码、分辨率、帧率与可变帧率（VFR），并诊断是否可直接导入 AE/PR（`ae_compatible`、`ae_issues`、`recommended_preset`）。
- `POST /api/convert/tasks`
  - Body: `{ "items": [{ "source_path": "...", "title": "" }], "preset": "ae_mp4", "hw_accel": "auto", "fps": null, "quality": "high", "resolution": "original", "audio_format": null, "output_dir": null, "same_dir": true }`
  - 功能：批量提交本地/已下载媒体格式转换任务至统一调度队列（`category: "convert"`、`engine: "ffmpeg"`），返回 `201 { "tasks": [...DownloadTask], "count": N }`。
- 流媒体下载前兼容选项：`POST /api/tasks` 的 `options.convert_preset` 支持传入 `"ae_mp4" | "ae_prores" | "smart_mp4"`，下载后由 `PostProcessorPipeline` 自动调用 FFmpeg 转码并按常规媒体目录归档。

## 6. 网盘分享与资源搜索

以下接口均使用第 1 节的会话鉴权，正常响应的 HTTP 状态码为 200，包括创建账号和收藏。分享解析、获取直链和账号测试会在响应体中报告业务结果，调用方应读取 `ok` 和 `message`。

### 6.1 平台、目录与直链

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `GET /api/cloud/platforms` | 无参数 | `platforms` 为 `CloudPlatformInfo` 列表。`supports_accounts` 表示可添加账号，旧响应缺省视为 `true`。 |
| `POST /api/cloud/extract` | JSON 必填 `text`，可传整段分享文案 | `links` 为 `ExtractedCloudLink` 列表，未识别到链接时为空数组。 |
| `POST /api/cloud/parse` | JSON 必填 `url`。`passcode`、`folder_id` 默认均为 `""`，`account_id` 默认 `null`，`save_history` 默认 `true`。 | `CloudParseResponse`，每次返回一层目录。 |
| `POST /api/cloud/resolve-download` | JSON 必填 `platform`、`share_url`、`item`。可选 `passcode`（默认 `""`）与 `account_id`（默认 `null`）。`item` 传回目录响应中的完整文件条目。 | `ok`、`download_url`、`filename`、`headers`、`size_bytes`、`message`。`download_url`、`size_bytes`、`message` 可为 `null`。 |

| 对象 | 字段与含义 |
| --- | --- |
| `CloudPlatformInfo` | `key` 为后续请求使用的平台标识。`label`、`short_name` 为显示名称，`supports_share_parse`、`requires_account` 为平台能力标记。`auth_hint` 说明账号要求，`account_count` 为本地已保存账号数。 |
| `ExtractedCloudLink` | `platform`、`platform_label`、`url`、`passcode`、`share_id`、`supports_parse`。`url` 为规范化后的分享地址，`passcode` 和 `share_id` 可以为 `null`。 |
| `CloudParseResponse` | `ok`、`platform`、`platform_label`、`share_url`、`passcode`、`share_title`、`folder_id`、`breadcrumbs`、`items`、`requires_account`、`message`。`breadcrumbs` 按从根到当前目录的顺序返回 `{id, name}`，`items` 为 `CloudFileEntry` 数组。业务失败时 `ok=false` 并给出原因，需要补充或重选账号时 `requires_account=true`。 |
| `CloudFileEntry` | 必有字符串 `id`、`name` 与布尔值 `is_dir`。另外返回 `size_bytes`（非负整数或 `null`）、`size_text`、`updated_at`（字符串或 `null`）、`file_type`、`download_url`（字符串或 `null`）、`headers`（字符串键值对）、`extra`（平台专有对象）。`file_type` 可取 `folder`、`video`、`audio`、`image`、`archive`、`document`、`other`。 |

例如，向提取接口发送 `{"text":"https://pan.quark.cn/s/abc123 提取码：a1b2"}` 会得到以下响应。提取文案在本地完成，可用作联调样例。

```json
{
  "links": [
    {
      "platform": "quark",
      "platform_label": "夸克网盘",
      "url": "https://pan.quark.cn/s/abc123",
      "passcode": "a1b2",
      "share_id": "abc123",
      "supports_parse": true
    }
  ]
}
```

浏览分享时，`url` 可传分享地址或包含它的文案，解析使用首条匹配链接。显式传入的非空 `passcode` 优先。首次打开使用默认 `folder_id`，进入子目录时传所选目录的 `id`，可设 `save_history=false` 避免重复记入历史。省略 `account_id` 时优先选用同平台默认账号，其次选用该平台最早保存的账号。

下载文件夹或当前目录时，客户端递归调用 `/api/cloud/parse` 展开子目录。每次沿用原分享地址、提取码和账号，传入子目录的 `folder_id` 并设置 `save_history=false`。仅对文件调用 `/api/cloud/resolve-download`。全部文件解析成功后，通过第 3 节的任务创建接口一次入队。空目录不生成文件条目，整批为空或任一目录、文件解析失败时不创建任务。

任务设置 `category="cloud"`、`provider` 为平台标识、`engine="http_tree"`。`payload` 保留 `share_url`、`passcode`、`account_id`。每个 `files[]` 条目保留文件的 `id` 和 `extra`，用直链响应的 `filename` 和上级目录名组成安全相对路径 `path`，用 `download_url` 填 `url`，并传递 `headers` 和已知的 `size_bytes`。桌面端移除 Cookie、Authorization、Proxy-Authorization 等敏感请求头，移除时设 `requires_runtime_auth=true`，由引擎在下载时重新鉴权。`options.selected_files` 与文件路径清单一致。仅下载单个文件时 `path` 为文件名，下载目录时保留目录层级，即使目录中只有一个文件。

公开文件库 `internet_archive`、`huggingface`（Datasets & Models）、`modelscope`、`github_search`、`gutendex`、`openlibrary`、`standard_ebooks`、`arxiv`、`wikimedia`、`openverse`、`fdroid` 支持资源广场目录与搜索。可粘贴 `https://archive.org/details/{identifier}` 查看馆藏文件，或粘贴 `https://huggingface.co/datasets/{所有者}/{名称}` 与 `https://huggingface.co/{所有者}/{模型名}` 浏览目录。文件库只列出公开条目，下载时复核所选文件。

### 6.2 聚合公开网盘目录与搜索

| 接口 | 查询参数 | 响应 |
| --- | --- | --- |
| `GET /api/cloud/resources/catalog` | 可选 `refresh`，默认 `false` | `categories` 为 `{id, name, items}` 数组，每组 `items` 和顶层 `popular` 均为 `CloudResourceHit` 数组。另含 `is_fallback`、`message`。 |
| `GET /api/cloud/resources/search` | `q` 为必填非空关键词。`platform` 默认 `all`，可传平台标识或 `other`。`refresh` 默认 `false`。 | `items` 为 `CloudResourceHit` 数组，`total` 为匹配数量，另含 `is_fallback`、`message`。 |

`CloudResourceHit` 含 `id`、`title`、`platform`、`platform_label`、`url`、`passcode`、`category`、`cover_url`、`updated_at`、`validity`。`cover_url` 和 `updated_at` 可为 `null`。`validity` 取 `valid`、`unknown` 或 `invalid`。`cloud_search_endpoint` 指定资源服务根地址。

`refresh=true` 会重新向上游查询。结果不完整或上游出错时，`is_fallback=true`，`message` 说明原因。上游请求失败时可返回相同查询的最近成功结果，缺少缓存时返回空集合。无效搜索词或平台返回 HTTP 422。

### 6.3 网盘账号

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `GET /api/cloud/accounts` | 无参数 | `items` 为 `CloudAccountView` 数组。 |
| `POST /api/cloud/accounts` | JSON 必填 `platform`、`name`、`credential`。可选布尔值 `is_default`，默认 `false`。 | 新建的 `CloudAccountView`。 |
| `POST /api/cloud/accounts/login` | JSON 必填 `login_id`（本次登录的 UUID）、`platform`、`credential`。可选 `name`（账号别名）与 `is_default`（默认 `false`）。 | 经平台验证后保存并返回脱敏的 `CloudAccountView`。验证失败返回 HTTP 422，上游网络异常返回 HTTP 502，原账号及默认选择保留。同平台重试同一 `login_id` 返回先前已保存的账号。 |
| `PATCH /api/cloud/accounts/{account_id}` | JSON 可选 `name`、`credential`、`is_default`。省略或传 `null` 的字段沿用原值，凭证传空字符串也沿用原值。 | 更新后的 `CloudAccountView`，账号不存在时返回 HTTP 404。 |
| `POST /api/cloud/accounts/{account_id}/test` | 无请求体 | `ok`、`connected`、`account_info`、`message`。验证失败时前两项为 `false`，`account_info` 为 `null`。账号不存在时返回 HTTP 404。 |
| `DELETE /api/cloud/accounts/{account_id}` | 无请求体 | `{"ok": true}` 表示删除成功，账号不存在时返回 `{"ok": false}`。 |

`CloudAccountView` 含 `id`、`platform`、`platform_label`、`name`、`is_default`、`credential_preview`、`created_at`、`updated_at`。`credential_preview` 为固定掩码 `••••••••`，时间使用 ISO 8601。将一个账号设为默认时会取消同平台其他账号的默认标记。

桌面端可为支持网页会话的网盘打开专用登录窗口。用户在官网完成登录，回到设置点击「一键登录」后，原生端才把该窗口中适用于所选网盘的会话提交给本机服务验证。使用独立令牌的平台提供官网登录入口及凭证验证表单。公开文件库无需添加账号。

### 6.4 收藏与历史

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `GET /api/cloud/favorites` | 无参数 | `items` 为 `CloudFavorite` 数组，最近添加的在前。 |
| `POST /api/cloud/favorites` | JSON 必填 `title`、`platform`、`url`。`passcode` 默认为 `""`。分享地址须与平台匹配。 | 新建的 `CloudFavorite`。 |
| `DELETE /api/cloud/favorites/{fav_id}` | 无请求体 | `{"ok": true}` 表示删除成功，收藏不存在时返回 `{"ok": false}`。 |
| `GET /api/cloud/history` | 无参数 | `items` 为 `CloudHistoryEntry` 数组，按最近解析顺序返回，最多 50 条。 |
| `DELETE /api/cloud/history` | 无请求体 | 清空解析历史，返回 `{"ok": true}`。 |

收藏与历史共有字段为 `id`、`title`、`platform`、`platform_label`、`url`、`passcode`。`CloudFavorite` 另含 `created_at`，`CloudHistoryEntry` 另含 `parsed_at`，均为 ISO 8601 时间。成功解析且 `save_history=true` 时会写入历史。
