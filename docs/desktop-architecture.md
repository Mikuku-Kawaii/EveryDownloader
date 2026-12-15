# Every Downloader 桌面客户端 —— 细化技术架构设计

> 本文档基于已确认的路线：**桌面客户端 + 自研薄壳编排**，细化桌面端进程模型、技术栈选型、目录结构、核心交互界面规范（供 Paper MCP 设计使用）及工程落地方案。

---

## 1. 最优桌面端架构选型：Tauri v2 + React/Tailwind + FastAPI Sidecar

经过综合权衡**内存占用、打包体积、爬虫/流媒体生态效率、Paper 设计稿还原度**四个维度，确定采用 **「三层进程解耦」架构**：

```mermaid
flowchart TB
    subgraph UIProcess["Layer 1: 桌面壳与前端 (Tauri v2 + React + TypeScript + Tailwind CSS)"]
        WebView["WebView2 渲染界面\n(与 Paper 原生 HTML/CSS 无缝映射)"]
        RustShell["Rust 极薄原生壳\n系统托盘 | 剪贴板 URL 嗅探 | 单实例锁\n全局快捷键 | 原生文件选择器 | 子进程保活与清理"]
    end

    subgraph SidecarProcess["Layer 2: 本地业务控制面 (Python FastAPI Sidecar)"]
        HTTPAPI["Localhost HTTP + WebSocket (随机可用端口 + Token 鉴权)"]
        PluginMgr["数据源插件中心 (Providers)\nNyaa | Mikan | TPB | SubHD | asmr.one | KHInsider | Bandcamp"]
        TaskEngine["统一任务调度与状态机 (SQLite 持久化)"]
        PostProc["后处理管线\n字幕解压改名 | Mutagen 音频打标签 | 硬链接整理"]
    end

    subgraph BinaryEngines["Layer 3: 可热更新下载引擎池 (AppData/bin/)"]
        Aria2["aria2c (内置默认)\nBT / Magnet / HTTP 断点续传"]
        QB["qBittorrent (可选外接)\n给重度做种玩家"]
        YTDLP["yt-dlp\nYouTube / Bandcamp / 1000+ 站点"]
        BBDown["BBDown\nB站 4K/杜比/无水印/弹幕/合集"]
        FFmpeg["FFmpeg\n音视频混流 / 音频提取转码"]
        Slskd["slskd (可选插件)\nSoulseek 无损专辑 P2P"]
    end

    WebView <-->|"Tauri IPC (系统能力)"| RustShell
    WebView <-->|"HTTP REST / WebSocket (业务与进度)"| HTTPAPI
    RustShell -.->|"拉起 / 监控 / 优雅关闭"| SidecarProcess
    SidecarProcess -->|"RPC / CLI 管道 / 异步协程"| BinaryEngines
```

### 为什么这套架构最适合 Every Downloader？
1. **常驻后台极省资源**：下载器经常最小化到系统托盘挂机下载。Tauri v2 复用 Windows 原生 WebView2，空载内存约 40~80MB，安装包仅十余 MB，远优于 Electron。
2. **与 Paper MCP 设计工作流 100% 契合**：Paper 画布底层直接基于 HTML & CSS，前端选用 **React + Tailwind CSS** 后，通过 Paper MCP 设计的界面可以直接按结构与 Token 精准落地为组件代码。
3. **爬虫与媒体生态无短板**：`yt-dlp`、网站抓取、字幕编码转换（GBK/Big5 → UTF-8）、音频元数据写入（`mutagen`）在 Python 中开发与维护成本最低；将业务核心放在 Python Sidecar，避免用 Rust 硬啃繁琐的站点反爬。
4. **核心引擎可独立热更新**：B站、YouTube 频繁变动接口。将 `yt-dlp`、`BBDown`、`aria2c`、`FFmpeg` 存放在 `%APPDATA%/EveryDownloader/bin/`，在客户端设置页内置**“引擎中心”**，支持一键下载/升级二进制文件，无需重装客户端。
5. **开箱即用 + 进阶扩展两不误**：默认内置 `aria2c` 处理 BT/Magnet/HTTP，小白装好就能下；同时在设置里开放 **外接 qBittorrent / Prowlarr / slskd** 配置，满足硬核玩家需求。

> **备选退路**：如果开发期不想配置 Rust 工具链，Layer 1 可平滑替换为 **Electron**（Layer 2 和 Layer 3 完全零改动）。

---

## 2. 进程生命周期与通信安全

1. **启动流程**：
   - Tauri 启动 → 抢占单实例锁（防止重复多开）→ 检查 `%APPDATA%/EveryDownloader/bin/` 引擎完整性 → 分配本机空闲端口并生成随机 `session_token` → 启动 Python FastAPI Sidecar。
   - Sidecar 就绪后输出 `READY:<port>`，Tauri 注入端口和 Token 给前端 WebView，前端建立 WebSocket 长连接。
2. **关闭与托盘驻留**：
   - 点击窗口关闭按钮默认**最小化到系统托盘**（后台继续 BT/大文件下载）。
   - 右键托盘点击“完全退出” → Tauri 向 Sidecar 发送 `POST /system/shutdown` → 暂停/保存所有 `aria2c` 与子进程会话 → 强制回收子进程树（Windows Job Object 兜底，杜绝残留僵尸进程）。
3. **剪贴板智能嗅探（桌面端杀手级体验）**：
   - 可选开启剪贴板监听：当用户复制 `bilibili.com`、`youtube.com`、`magnet:?xt=...`、`RJ123456`、`asmr.one/work/...` 时，桌面右下角弹出极简悬浮气泡或直接唤醒「快速解析下载弹窗」。

---

## 3. 推荐 Monorepo 工程目录结构

```text
EveryDwonloader/
├── docs/
│   ├── architecture-and-plan.md     # 总体规划与数据源调研
│   └── desktop-architecture.md      # 桌面端细化架构（本文档）
├── apps/
│   └── desktop/                     # Tauri v2 + React 前端工程
│       ├── src/
│       │   ├── components/          # 通用组件 (TitleBar, MediaCard, FileTreeModal...)
│       │   ├── pages/               # 五大核心视图 (Explore, Streaming, Queue, Library, Settings)
│       │   ├── stores/              # Zustand 状态管理 (任务进度、设置、搜索缓存)
│       │   └── api/                 # 与 FastAPI 通信的 REST + WebSocket 客户端
│       └── src-tauri/               # Rust 薄壳 (托盘、Sidecar 进程管理、剪贴板、窗口控制)
└── core/                            # Python FastAPI 业务核心 (Sidecar)
    ├── app/
    │   ├── main.py                  # FastAPI 入口与生命周期钩子
    │   ├── api/                     # REST 路由与 WebSocket 进度广播
    │   ├── core/
    │   │   ├── models.py            # 统一 MediaItem / DownloadTask / SubtitleItem 模型
    │   │   ├── orchestrator.py      # 任务调度器与状态机
    │   │   └── postprocessor.py     # FFmpeg / 字幕绑定 / Mutagen / 归档整理
    │   ├── engines/                 # 异构下载引擎适配层
    │   │   ├── aria2_engine.py
    │   │   ├── qbit_engine.py
    │   │   ├── ytdlp_engine.py
    │   │   ├── bbdown_engine.py
    │   │   ├── http_tree_engine.py  # 专为 asmr.one / KHInsider 多文件目录树设计
    │   │   └── slskd_engine.py
    │   └── providers/               # 数据源插件层（每个站点独立目录，便于热修复）
    │       ├── anime/               # nyaa.py, mikan.py
    │       ├── movie/               # tpb.py, tmdb.py, subhd.py, zimuku.py
    │       ├── audio/               # nyaa_audio.py, khinsider.py, bandcamp.py, asmr_one.py
    │       └── streaming/           # sniffer.py (URL 路由与元数据预解析)
    └── tests/                       # 自动化单元测试与契约测试
```

---

## 4. UI 信息架构与页面规划（供 Paper MCP 设计输入）

为了接下来直接用 **Paper MCP** 产出高保真 UI 设计稿，先冻结核心画板清单（建议 1440×900 桌面端深色/浅色双主题，主打深色沉浸媒体质感）：

### 画板 1：主框架与「动画探索」视图 (Anime Hub)
- **自定义无边框标题栏**：极简 Logo + 全局万能搜索/粘贴框 (`Ctrl+K`) + 代理开关指示灯 + 窗口控制按钮。
- **左侧导航栏（220px）**：
  - 发现与搜索：`动画`、`电影与字幕`、`专辑与音频`（可折叠展开子项：`↳ ASMR`）、`流媒体解析`
  - 任务管理：`下载队列`（带进行中角标）、`自动追番 (RSS)`、`本地库`
  - 底部：`引擎状态`、`设置`
- **主内容区**：数据源切换 Tab（Mikan / Nyaa）、季度新番卡片墙 / 种子列表（显示字幕组、分辨率、做种数、体积、一键下载）。

### 画板 2：「电影 + 配套字幕」联动视图 (Movie & Subtitles)
- 上方搜索栏支持中英文片名 / IMDb ID；
- 左侧电影海报与 TPB 种子列表（按画质 4K/1080P/BluRay、体积、做种数筛选）；
- 右侧滑出**配套字幕抽屉**：自动匹配 SubHD / 备用源字幕列表（标注双语/简中/ASS/SRT/匹配度），勾选后支持“**视频 + 字幕合并下单**”。

### 画板 3：「专辑 / 音频 & ASMR」双态视图 (Audio & ASMR)
- 顶部二级 Tab：`无损专辑 / OST`（Nyaa Audio / KHInsider / Bandcamp / Soulseek）与 `ASMR 音声`（`asmr.one` / YouTube）。
- **ASMR 专属卡片与详情弹窗**：展示封面、RJ 号、社团、声优（CV）标签、时长、字幕标识；点击进入**文件树选择器 Modal**（支持一键快捷勾选：“仅无损 FLAC”、“仅 MP3+LRC”、“排除 WAV”）。

### 画板 4：「流媒体一键解析」面板 (Streaming Sniffer)
- 居中 URL 输入区（支持批量多行粘贴 B站 / YouTube / 播放列表链接）；
- 解析结果预览卡：封面、标题、UP主/频道、画质下拉（8K/4K/1080P60/杜比）、音轨选择、额外勾选（封面/字幕/B站弹幕/仅提取音频），一键入队。

### 画板 5：「统一下载队列」仪表盘 (Download Queue)
- 顶部总览条：总下行速度波形微图、活动任务数、限速开关、全部暂停/开始；
- 任务卡片：统一展示来自 **BT / HTTP 文件树 / yt-dlp / BBDown** 的任务，明确标注协议徽章、进度条、实时速度、剩余时间、子文件展开进度（如 ASMR 12/24 文件、电影+字幕绑定状态）。
