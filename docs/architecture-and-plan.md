# Every Downloader 全能媒体下载器 —— 架构设计与实施计划

## 1. 项目愿景与范围定义

**Every Downloader** 旨在构建一个统一入口的**聚合搜索 + 异构协议下载 + 自动化后处理整理**的全能下载平台，覆盖五大内容场景：

| 媒体大类 | 子分类 | 指定/推荐数据源 | 核心协议/下载方式 | 专属后处理需求 |
| :--- | :--- | :--- | :--- | :--- |
| **动画 (Anime)** | 新番 / 完结番 / 剧场版 | `nyaa.si`、`mikanani.me`（可扩展 `dmhy`、`acgnx`） | BitTorrent / Magnet / RSS 自动追番 | 字幕组名称解析、季/集提取、重命名、刮削 |
| **电影 (Movie)** | 电影正片 + 配套字幕 | `thepiratebay.org` (API)、`subhd.tv`（备用 `zimuku`、`OpenSubtitles`、`Assrt`） | BitTorrent / Magnet + HTTP 字幕包 | TMDB 识别、压缩包自动解压、字幕重命名绑定 |
| **专辑 / 音频 (Audio)** | 通用音乐 / 无损专辑 / ACG OST | `nyaa.si` (Audio)、`Soulseek (slskd)`、`RuTracker`、`Bandcamp`、`KHInsider`、`YouTube Music` | BT / Soulseek P2P / HTTP / `yt-dlp` | ID3/FLAC 标签补全、封面嵌入、CUE 分轨、目录归档 |
| ↳ **ASMR (音频下属)** | 同人音声 / 助眠音频 | `asmr.one` (Kikoeru API)、`YouTube` | 多文件目录树 HTTP 并发 / `yt-dlp` | RJ 号元数据、CV/社团分类、LRC 字幕与封面保留 |
| **流媒体 (Streaming)** | 长视频 / 合集 / 音频提取 | `Bilibili`、`YouTube`、Twitch、X/Twitter 等 1000+ 站点 | `yt-dlp`、`BBDown` (B站特化) | 音视频混流 (FFmpeg)、弹幕/字幕/封面下载、合集归档 |

---

## 2. 专辑 / 音频（含 ASMR）数据源全景调研

由于音频资源的分散度远高于影视，建议按“二次元/游戏原声”、“通用无损专辑”、“流媒体/独立音乐”、“ASMR”四个维度分层接入：

### 2.1 二次元 / ACG / 游戏原声 (OST)
1. **Nyaa (`nyaa.si`) Audio 分类**：
   - `c=2_1`（无损 Audio - Lossless，多为 FLAC/WAV+CUE/Hi-Res）
   - `c=2_2`（有损 Audio - Lossy，MP3/AAC）
   - 支持直接 RSS 与关键词搜索，是二次元音乐最稳定的公开 BT 源。
2. **KHInsider (`downloads.khinsider.com`)**：老牌游戏原声 OST 直链库，按专辑组织，HTML 结构清晰，支持 FLAC/MP3 直链解析。
3. **Sitting on Clouds**：动漫与游戏 OST 聚合站（多为网盘/直链，适合作为扩展插件）。
4. **元数据补充**：**VGMdb**（ACG 与游戏音乐最权威的曲目表、发售日、唱片编号数据库）。

### 2.2 通用音乐 / 无损专辑（欧美、华语、古典等）
1. **Soulseek P2P 网络（强烈推荐，通过 `slskd` 接入）**：
   - 全球音乐发烧友最大的 P2P 共享网络，拥有海量公开站搜不到的冷门、绝版、FLAC 无损专辑。
   - 开源服务端 **`slskd/slskd`** 提供完整的 REST API，非常适合作为 Every Downloader 的无损专辑检索与下载后端。
2. **公开 BT 索引站（通过 Prowlarr 统一代理）**：
   - **RuTracker**：全球规模最大、做种最稳的无损音乐（FLAC/DSD/黑胶抓轨）公开/注册站之一。
   - **1337x / TorrentGalaxy**：主流欧美专辑补充。
3. **独立音乐与流媒体**：
   - **Bandcamp**：独立音乐人、同人社团与独立游戏原声聚集地，`yt-dlp` 原生支持整张专辑解析。
   - **YouTube Music / SoundCloud**：通过 `yt-dlp` 获取最高码率 Opus/M4A 音频流。
   - **Spotify 歌单/专辑映射模式（参考 `spotDL`）**：通过 Spotify/MusicBrainz 获取精准曲目单与封面，再从 YouTube Music / Soulseek 匹配音频源并自动写入标签。
4. **元数据标准**：**MusicBrainz**（开源音乐百科，支持通过 MBID 精确匹配专辑与曲目）+ **Discogs**。

### 2.3 ASMR（作为“专辑/音频”的子分类 `category=audio, subtype=asmr`）
1. **`asmr.one`（Kikoeru 生态）**：
   - 无需复杂网页爬虫，其前端本身通过公开 REST API 获取作品列表与目录树（如 `/api/search/...`、`/api/work/{id}`、`/api/tracks/{id}`）。
   - 返回的 JSON 包含完整的文件夹树、MP3/WAV/FLAC 直链、LRC/VTT 字幕文件与封面图，最适合用异步 HTTP 下载器按原目录树落盘。
2. **YouTube ASMR**：
   - 通过 `yt-dlp` 按频道/播放列表/单视频抓取，支持“仅提取音频”或“保留视频”两种预设。

> **合规提示**：实际抓取商业流媒体或受版权保护内容时，系统应坚持**插件化数据源配置**（由用户自行配置站点/Cookie/API Key），项目本体仅提供通用的聚合协议框架与元数据管理工具。

---

## 3. 开源项目 Fork 魔改评估与选型建议

市面上不存在一个单仓项目同时完美覆盖“BT 追番 + 电影/SubHD 字幕 + 无损专辑 + ASMR + B站/YouTube 流媒体”，但有几类极佳的开源底座可供选择：

### 3.1 四大候选路线对比

| 路线 | 候选开源项目 | 技术栈 | 核心优势 | 短板与魔改成本 | 适用人群 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **方案 1：桌面全能底座 Fork** | **[GopeedLab/gopeed](https://github.com/GopeedLab/gopeed)** | Go + Flutter + JS 扩展引擎 | 跨平台（Win/Mac/Linux/移动端/Web）；原生 HTTP 多线程 + BT 引擎；**内置 JS 插件沙箱和 WebView 过盾能力** | 缺少“资源聚合搜索大厅” UI；不支持原生流媒体混流（需桥接 `yt-dlp`/`BBDown`/`FFmpeg`） | 想要**轻量、高颜值、跨平台桌面客户端** |
| **方案 2：影视自动化底座 Fork** | **[jxxghp/MoviePilot](https://github.com/jxxghp/MoviePilot)** | Python (FastAPI) + Vue 3 | 极度成熟的插件市场体系、站点抓取、订阅、qBittorrent 对接、TMDB 识别、刮削整理与 Web UI | 架构重且强绑定影视/PT 概念；缺少音频/ASMR 数据模型与流媒体下载器抽象 | 主要部署在 **NAS / Docker**，偏重影视追番自动化 |
| **方案 3：单机多站点桌面 Fork** | **[KurtBestor/Hitomi-Downloader](https://github.com/KurtBestor/Hitomi-Downloader)** | Python + PyQt | 原生集成了 `yt-dlp`、BT 与数百个网站解析器，支持自定义脚本扩展 | 架构偏老旧、UI 体验传统、缺乏现代 Web/API 架构与字幕/专辑库管理 | 只在 Windows 单机快速魔改个人脚本 |
| **方案 4：自研薄壳编排架构（推荐）** | **自研统一控制面 + 复用成熟引擎** | Python (FastAPI) + React/Vue (+ Tauri 可选) | 架构最干净，领域模型天然统一五大场景；底层直接复用最强的开源引擎，避免在别人的历史包袱里硬改 | 需要自己写聚合搜索 UI 与任务调度控制层（约 1~2 周 MVP） | 追求**架构清晰、长期可维护、全场景优雅融合** |

### 3.2 各垂直领域“直接抄作业/复用”的开源参考库

无论选择 Fork 还是自研薄壳，以下模块的业务逻辑**严禁从零造轮子**，建议直接集成或借鉴其实现：

- **BT 站统一代理与过盾**：`Prowlarr/Prowlarr`（原生支持 Nyaa、TPB、RuTracker、1337x 等数百个站点，搭配 `FlareSolverr` 解决 Cloudflare 拦截）。
- **动画 RSS 与番剧解析**：`EstrellaXD/Auto_Bangumi`、`wushuo894/ani-rss`（Mikan 解析与字幕组正则非常成熟）。
- **电影中文字幕刮削**：`ChineseSubFinder/ChineseSubFinder`、`morpheus65535/bazarr`（中文字幕源适配与时间轴/命名匹配逻辑）。
- **ASMR (`asmr.one`) 解析**：`fireinrain/asmr-downloader` (Go)、`takoyune/asmr.one-downloader` (Python 异步，适合 Python 后端直接参考)。
- **流媒体下载内核**：`yt-dlp/yt-dlp`（全球 1000+ 站点）、`nilaoda/BBDown`（B站 4K/杜比/无水印/弹幕最强专精工具）。
- **无损音频下载**：`slskd/slskd`（Soulseek API 服务）、`spotDL/spotify-downloader`（音频标签与封面自动写入）。
- **BT/HTTP 底层下载器**：`qBittorrent`（WebUI API 极稳）或 `aria2`（轻量 HTTP+BT RPC）。

### 3.3 综合选型建议
- **如果你更看重“像一款独立桌面软件，开箱即用”**：推荐 **方案 4（Tauri/Electron + FastAPI Sidecar）** 或 **方案 1（Fork Gopeed + 扩展聚合搜索模块）**。
- **如果你更看重“部署在电脑/NAS 上，浏览器随时访问 + 定时追番”**：强烈推荐 **方案 4（FastAPI + Vue3/React + Docker Compose）**，底层直接挂载 `yt-dlp`、`BBDown`、`aria2/qBittorrent`、`FFmpeg`，既可控又没有魔改 MoviePilot 的历史包袱。

---

## 4. 系统总体架构设计

采用**分层 + 插件化微内核架构（Microkernel Architecture）**，将“资源发现”、“任务调度”、“下载执行”、“后处理”彻底解耦。

```mermaid
flowchart TD
    UI["统一前端界面 (Web / Tauri Desktop)\n搜索大厅 | 订阅追番 | 下载队列 | 媒体库与字幕"]

    subgraph ControlPlane["核心控制面 (FastAPI / Go)"]
        API["REST API & WebSocket 实时进度推送"]
        SearchHub["聚合搜索与元数据服务 (Search & Metadata Hub)"]
        TaskMgr["统一任务状态机与调度队列 (Task Orchestrator)"]
        SubMgr["RSS / 定时订阅调度器 (APScheduler)"]
        PostProc["后处理管道 (Post-Processor Pipeline)"]
        DB[("SQLite / PostgreSQL\n任务/订阅/索引缓存/配置")]
    end

    subgraph Providers["数据源插件层 (Provider Plugins)"]
        P_Anime["动画源: Nyaa / Mikan"]
        P_Movie["电影与字幕源: TPB (apibay) / SubHD / Zimuku / TMDB"]
        P_Audio["专辑源: Nyaa Audio / slskd / Bandcamp / KHInsider / MusicBrainz"]
        P_ASMR["ASMR 源 (Audio 子类): asmr.one API / YouTube"]
        P_Stream["流媒体解析: yt-dlp InfoExtractor / Bilibili API"]
    end

    subgraph Engines["异构下载引擎适配层 (Engine Adapters)"]
        E_BT["BT 引擎: qBittorrent / aria2"]
        E_HTTP["HTTP 并发引擎: httpx/aria2 (支持文件树)"]
        E_YTDLP["流媒体引擎: yt-dlp"]
        E_BB["B站专精引擎: BBDown"]
        E_SLSK["P2P 音频引擎: slskd (可选)"]
    end

    subgraph Pipeline["后处理工具链"]
        T_FF["FFmpeg 混流/转码/提取音频"]
        T_SUB["字幕解压/编码转 UTF-8/同名绑定"]
        T_TAG["Mutagen 写入音频元数据与封面"]
        T_ORG["按媒体类型自动归档与硬链接整理"]
    end

    UI <--> API
    API --> SearchHub
    API --> TaskMgr
    SubMgr --> SearchHub
    SubMgr --> TaskMgr
    SearchHub --> Providers
    TaskMgr <--> DB
    TaskMgr --> Engines
    Engines -- "下载完成事件" --> PostProc
    PostProc --> Pipeline
```

---

## 5. 核心抽象与模块详细设计

### 5.1 统一领域模型（Unified Media Model）

为了把 5 种差异巨大的资源收口到同一套 UI 和任务系统中，定义统一的资源抽象 `MediaItem` 与 `DownloadTask`：

```text
MediaCategory (主分类):
  - anime       (动画)
  - movie       (电影)
  - audio       (专辑 / 音频)
      └── subtype: "album" | "ost" | "single" | "asmr"
  - streaming   (流媒体视频)

MediaItem (搜索结果统一结构):
  - id: string                  # 插件内唯一 ID (如 RJ01234567 / magnet hash / BV号)
  - provider: string            # 来源插件名 (mikan / nyaa / tpb / asmr_one / bilibili / youtube)
  - category: MediaCategory
  - subtype: string | null      # 如 asmr / lossless / movie_sub
  - title: string               # 展示标题
  - cover_url: string | null    # 封面图
  - size_bytes: int | null      # 文件总大小
  - quality_tags: list[string]  # 如 ["1080P", "FLAC", "繁日双语", "4K"]
  - metadata: dict              # 扩展元数据 (seeders, rj_code, cv_list, tmdb_id, artist, duration)
  - download_payload: dict      # 传递给下载引擎的载荷 (magnet / torrent_url / file_tree / stream_url)
```

### 5.2 数据源插件接口规范 (`BaseProvider`)

每个站点独立为一个插件目录，遵循统一契约，方便热插拔和针对反爬快速修复：

```python
class BaseProvider(ABC):
    name: str
    supported_categories: list[str]
    preferred_engine: str  # "bt" | "http_tree" | "ytdlp" | "bbdown" | "slskd"

    async def search(self, query: str, filters: dict, page: int = 1) -> SearchResult: ...
    async def get_detail(self, item_id: str) -> MediaDetail: ...
    async def resolve_download(self, item_id: str, options: dict) -> DownloadPayload: ...
```

#### 关键站点抓取与反爬应对策略
1. **Nyaa (`nyaa.si`)**：
   - 使用标准页面查询参数或 RSS (`https://nyaa.si/?page=rss&q=...&c=...`) 解析，支持按分类精确过滤（动画 `1_2` / `1_4`，无损音频 `2_1`，有损音频 `2_2`），支持代理配置。
2. **Mikan (`mikanani.me`)**：
   - 支持番剧季度表抓取、Bangumi 搜索、以及直接解析 Mikan RSS Feed 实现每周新番自动追更。
3. **The Pirate Bay (`thepiratebay.org`)**：
   - **不要直接爬 HTML**，优先对接公开 JSON 接口 `apibay.org/q.php?q=...`（或经由 Prowlarr 代理），稳定且零 DOM 解析成本，返回直接包含 `info_hash`（拼装 Magnet + 公共 Tracker 列表）。
4. **SubHD (`subhd.tv`)**：
   - SubHD 存在反爬验证与限流机制，需实现：
     - 独立 Cookie / User-Agent / 限频配置；
     - 字幕搜索支持**“电影标题 / IMDb ID / 豆瓣 ID”**联动匹配；
     - **多字幕源降级策略**：SubHD 触发验证或未命中时，自动回退至 `Zimuku`、`OpenSubtitles API`、`Assrt` 或手动触发浏览器辅助取件（不绕过验证码，若遇人机验证则提示用户在前端内嵌/弹窗处理或切换备用源）。
5. **`asmr.one`**：
   - 直接请求 Kikoeru 后端 API 获取作品详情与 `/tracks/{id}` 文件树；
   - 支持**文件树勾选过滤**（例如用户可一键排除 `.wav` 只下 `.flac/.mp3`，或跳过体积过大的无损版只保留带字幕版）。
6. **流媒体（B站 / YouTube 等）**：
   - URL 粘贴自动识别路由器（URL Sniffer）：
     - 命中 `bilibili.com` / `b23.tv` → 优先路由至 **BBDown**（支持扫码登录保存 Cookie，拉取 4K/HDR/杜比/无水印/多 P/弹幕）。
     - 命中 `youtube.com` / `youtu.be` / `bandcamp.com` / 其他 1000+ 站点 → 路由至 **yt-dlp**（支持先 `--dump-json` 预览清晰度、音轨、字幕列表，再选择下载）。

### 5.3 异构下载引擎统一调度器 (`Task Orchestrator`)

所有任务进入同一套有限状态机（FSM）：

```mermaid
stateDiagram-v2
    [*] --> Queued: 创建任务
    Queued --> Resolving: 解析真实链接/文件树/格式
    Resolving --> Downloading: 派发至对应引擎
    Downloading --> Paused: 用户暂停
    Paused --> Downloading: 恢复下载
    Downloading --> PostProcessing: 下载完成
    PostProcessing --> Completed: 混流/字幕匹配/打标签/归档完成
    Resolving --> Failed: 解析失败
    Downloading --> Failed: 网络/引擎异常
    PostProcessing --> Failed: 后处理异常
    Failed --> Queued: 重试
```

- **进度统一归一化**：
  - BT 引擎（qBittorrent/aria2）通过轮询 RPC 获取进度、速度、做种数；
  - `yt-dlp` / `BBDown` 通过子进程异步读取标准输出正则解析进度与网速；
  - HTTP 文件树下载器（用于 `asmr.one` / `KHInsider` / 字幕）内置异步协程池 + 断点续传（`Range` 请求头），按文件数和总字节数汇总进度；
  - 所有进度通过 **WebSocket** 统一推送给前端。

### 5.4 后处理与目录归档规范

下载完成后按分类自动整理，兼容 Emby / Jellyfin / Navidrome / Kikoeru 等播放器直接挂载：

```text
Downloads/
├── Anime/
│   └── 葬送的芙莉莲 (2023)/
│       └── Season 01/
│           └── S01E01.mkv
├── Movies/
│   └── Inception (2010)/
│       ├── Inception (2010).mkv
│       └── Inception (2010).zh.ass      # 自动从 SubHD 匹配解压并同名绑定
├── Audio/
│   ├── Albums/
│   │   └── ArtistName/
│   │       └── AlbumName (Year) [FLAC]/
│   │           ├── cover.jpg
│   │           └── 01 - TrackName.flac  # 自动补全 ID3/Vorbis 标签
│   └── ASMR/                            # ASMR 作为 Audio 下属分类
│       ├── RJ01234567 - 作品标题 [社团名]/
│       │   ├── cover.jpg
│       │   ├── Track01.flac
│       │   └── Track01.lrc
│       └── YouTube/
│           └── ChannelName/
│               └── VideoTitle.opus
└── Streaming/
    ├── Bilibili/
    │   └── UP主名/合集名/P01 - 标题.mp4
    └── YouTube/
        └── ChannelName/VideoTitle.mp4
```

---

## 6. 推荐技术栈

为兼顾开发效率、生态丰富度（`yt-dlp`、爬虫、音频标签库均为 Python 一等公民）和现代 UI 体验，推荐以下栈：

- **后端控制面**：Python 3.11+ + **FastAPI** + `httpx` (异步抓取) + `SQLAlchemy 2.0` (SQLite 起步) + `APScheduler` (定时追番)
- **外部引擎 Sidecar / 容器编排**：
  - `aria2c` 或 `qBittorrent`（BT / Magnet / HTTP）
  - `yt-dlp`（Python 库直接调用或 CLI）
  - `BBDown`（二进制调用）
  - `FFmpeg`（音视频混流/转码）
  - `Prowlarr` + `slskd`（可选增强模块，Docker Compose 一键拉起）
- **前端界面**：**Vue 3 / React + TypeScript + Tailwind CSS + Vite**
- **分发形态**：
  - **Web / NAS 版**：Docker Compose 一键部署；
  - **桌面单机版**：用 **Tauri** 包装前端 + 随包拉起后端服务，跨 Windows / macOS / Linux。

---

## 7. 分阶段实施路线图 (Roadmap)

### Phase 1：最小可行骨架与流媒体引擎（第 1~2 周）
- [ ] 初始化前后端工程结构与 SQLite 数据模型（`tasks`, `settings`, `media_cache`）。
- [ ] 实现统一任务调度器 + WebSocket 实时进度推送。
- [ ] 接入 **yt-dlp** 与 **BBDown** 适配器，支持粘贴 B站 / YouTube 链接自动嗅探清晰度、音轨、字幕与合集下载。
- [ ] 实现基础设置页（代理配置、下载目录、Cookie/B站扫码登录、并发数限制）。

### Phase 2：BT 引擎与动画 / 电影 + 字幕闭环（第 3~4 周）
- [ ] 接入 BT 下载引擎适配器（优先支持 **qBittorrent Web API** 与轻量内置 **aria2 RPC**）。
- [ ] 实现 **Nyaa** 与 **Mikan** 搜索插件，支持分类筛选、按做种数排序与一键推送下载。
- [ ] 实现 **The Pirate Bay (`apibay`)** 电影搜索插件 + TMDB 元数据联想（显示海报、评分、年份、IMDb ID）。
- [ ] 实现 **字幕配套下载模块**：接入 SubHD（附带 Zimuku / OpenSubtitles 备用源），支持“下载电影时一键搜字幕”与下载后自动解压、转 UTF-8、按视频名重命名绑定。

### Phase 3：专辑 / 音频与 ASMR 完整生态（第 5~6 周）
- [ ] 实现 **Audio 媒体分类架构**，在 UI 中建立「专辑 / 音频」主栏及下属「ASMR」子视图。
- [ ] 实现 **`asmr.one` 插件**：支持关键词 / RJ 号 / CV / 标签检索、文件树可视化勾选过滤、异步 HTTP 并发按原目录下载并保留封面与 LRC 字幕。
- [ ] 实现 **YouTube ASMR 快捷入口**（预设仅音频/高质量提取模板）。
- [ ] 接入通用专辑源：**Nyaa Audio**、**Bandcamp**、**KHInsider**；预留 **slskd (Soulseek)** 与 **Prowlarr (RuTracker)** 配置接口。
- [ ] 接入音频后处理：`mutagen` 自动写入封面与元数据标签。

### Phase 4：自动化订阅与体验打磨（第 7~8 周）
- [ ] 动画 RSS 自动追番（对接 Mikan RSS + 正则/关键词过滤器）。
- [ ] 媒体库视图与本地文件整理（支持硬链接，不破坏 BT 做种）。
- [ ] 完善 Docker Compose 镜像打包与可选 Tauri 桌面客户端打包。
- [ ] 补充单元测试、插件健康状态检测与错误重试机制。

---

## 8. 风险点与应对策略

| 风险点 | 具体表现 | 应对策略 |
| :--- | :--- | :--- |
| **站点域名漂移与反爬** | `nyaa.si` 地区阻断、`tpb` 镜像频繁变化、`subhd.tv` 验证拦截 | 内置可配置代理（HTTP/SOCKS5）；站点域名支持后台自定义覆写；BT 站支持一键切 Prowlarr 代理；SubHD 必须配备备用字幕源。 |
| **反爬人机校验** | 部分字幕站或资源站弹出 Cloudflare/验证码 | 不强行破解验证码；优先使用官方/公开 JSON 接口（如 `apibay`、`asmr.one` API、Mikan RSS）；遇到强人机验证提供手动导入 Cookie 或切换备用源。 |
| **大体积 BT 与流媒体 IO 冲突** | 多任务并发读写拖慢磁盘、视频混流卡顿 | 引擎层支持独立并发限流与限速；下载中目录（`temp/`）与归档目录分离；同盘整理优先使用硬链接。 |
| **B站/YouTube 接口频繁更新** | `yt-dlp` / `BBDown` 解析失效 | 将 `yt-dlp` 与 `BBDown` 设为独立可热更新组件，在设置页提供“一键检查更新核心引擎”按钮。 |
