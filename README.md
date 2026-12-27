<div align="center">

<img src="apps/desktop/src-tauri/icons/128x128@2x.png" width="112" height="112" alt="Every Downloader Icon" />

# Every Downloader

**全能桌面媒体下载器** · 动画追番 · 影视字幕 · 音乐声库 · 游戏资源库 · 链接嗅探与网盘解析 · 公开资源库

<p>
  <a href="https://github.com/Mikuku-Kawaii/EveryDownloader/releases/latest">
    <img src="https://img.shields.io/github/v/release/Mikuku-Kawaii/EveryDownloader?label=Release&color=F087AC&style=flat-square" alt="Latest Release" />
  </a>
  <img src="https://img.shields.io/badge/Platform-Windows%20x64-F087AC?style=flat-square&logo=windows" alt="Windows x64" />
  <img src="https://img.shields.io/badge/Tauri-v2-24C8DB?style=flat-square&logo=tauri&logoColor=white" alt="Tauri v2" />
  <img src="https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black" alt="React 19" />
  <img src="https://img.shields.io/badge/Python-3.11%2B%20%7C%20FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
</p>

<p>
  <a href="#下载安装">下载安装</a> ·
  <a href="#核心特性">核心特性</a> ·
  <a href="#游戏资源库">游戏资源库</a> ·
  <a href="#下载引擎矩阵">下载引擎矩阵</a> ·
  <a href="#项目架构">项目架构</a> ·
  <a href="#本地开发与打包">本地开发与打包</a>
</p>

</div>

---

**Every Downloader** 是一款面向 Windows 桌面的多源媒体聚合与异构下载工作台（**Tauri v2 + React 19 + Python FastAPI Sidecar**），将资源检索、元信息补全、链接嗅探、网盘目录浏览、多引擎下载编排与自动化后处理整合在同一界面中。

---

## 下载安装

前往 [**GitHub Releases**](https://github.com/Mikuku-Kawaii/EveryDownloader/releases/latest) 下载 Windows 安装包（`Every.Downloader_1.1.6_x64_zh-CN.msi`）和校验文件 `SHA256SUMS.txt`。

1. 双击 `.msi` 安装包按中文向导安装，内嵌独立 Python Sidecar，**开箱即用，无需本机预装 Python 环境**。
2. 支持 **应用内自动更新**：进入 `系统设置 → 外观与常规 → 应用版本与自动更新`，支持一键检查 GitHub Releases、代理/镜像自动回退、SHA-256 完整性校验与无锁 MSI 升级。

---

## 核心特性

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>📺 动画与追番</h3>
      <ul>
        <li>聚合 Mikan、Nyaa、动漫花园、萌番组、ACG.RIP 等多站数据源</li>
        <li>支持番剧周表浏览、按季筛选与高清海报墙展示</li>
        <li>独立番剧详情二级页 + RSS 订阅自动追番与正则筛选</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h3>🎬 影视与字幕联动</h3>
      <ul>
        <li>整合 TMDB 元数据与双语片名匹配</li>
        <li>联合检索公开影视资源与多语种字幕站</li>
        <li>支持下载任务自动绑定匹配字幕并按结构归档</li>
      </ul>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🎵 音乐、OST 与声库</h3>
      <ul>
        <li>覆盖专辑、原声带、单曲、ASMR、播客与公开有声书</li>
        <li>支持 Japanese ASMR 和 asmr.one，可搜索音轨，按标签筛选 asmr.one 作品</li>
        <li>支持封面代理缓存、音轨树展开与 LRC 歌词筛选</li>
        <li>自动写入音乐标签元数据并整理输出目录</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h3>🔗 链接解析与公开资源库</h3>
      <ul>
        <li>剪贴板智能嗅探磁力链、网页视频流与网盘分享文案</li>
        <li>支持 GitHub Releases、Hugging Face、Internet Archive 等公开库浏览</li>
        <li>支持多账号管理，可下载整个网盘分享目录或勾选文件和子目录</li>
      </ul>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>⚡ 传输中心与健康监控</h3>
      <ul>
        <li>WebSocket 实时速率曲线、暂停/恢复与失败精准归因</li>
        <li>可按状态、分类和下载引擎筛选任务，按速度、进度或剩余时间排序</li>
        <li>一键移除任务并可选同步清理本地源文件</li>
        <li>实时源健康面板与单源熔断重置诊断</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h3>🌸 桌面体验与代理自适应</h3>
      <ul>
        <li>默认 Sakura 樱粉调配多款强调色，支持深色 / 浅色 / 跟随系统切换</li>
        <li>支持直连、跟随 Windows 系统代理、手动代理与 GitHub 镜像加速</li>
        <li>原生系统托盘常驻与窗口尺寸记忆</li>
      </ul>
    </td>
  </tr>
</table>

---

## 游戏资源库

[各来源实测和网盘导入步骤](docs/game-sources.md)

从侧边栏或 `Ctrl+0` 打开。「发现」展示近 180 天发行的作品。「资源更新」汇集各站最近更新的本体和补丁，包括刚有新资源的老游戏。「发售日历」可按月回看，「人气榜」和「国产游戏」默认展示近一年发行的作品。

在「发现」搜索中文名、原名或别名可以查找历年作品，也可以粘贴 TouchGal 作品页或煌星次元站帖子地址。筛选支持平台、语言、类型、时长、评分和标签。来源和版本筛选以当前页已匹配的数据为准，打开详情会把核对结果同步到列表。

| 入口 | 使用方式 |
| --- | --- |
| 公开目录 | NextMoe 聚合作品，VNDB、Bangumi 和 Steam 补充搜索或资料。CnGal、鲲 Galgame、NovelGame 等显示公开条目。 |
| 可用资源 | 按作品归并本体、补丁与存档。点击对应来源直达具体作品或资源页，商店和资料独立展示。如需登录或验证，在原站完成。 |
| 导入链接 | 粘贴网盘分享和提取码，选择整个目录或部分文件。也可导入有权下载的 HTTPS 压缩包链接。 |
| 开发者接口 | 右上角的「游戏来源设置」可保存 TouchGal 和 NextMoe 密钥。TouchGal 提供作品和版本资料。LetMoe 的托管文件和外部分享需要对应权限，Moyu 可关联补丁。 |
| 试玩版 | 有公开文件直链的版本显示「直接下载」，其余版本打开官方页面。 |
| 我的游戏 | 收藏、添加本地作品或查看下载记录。手动选择可信的 Windows 程序，确认后启动。只统计由此启动的进程在下载器运行期间的时长。 |

游戏文件保存在下载根目录的 `Games` 下，按作品、资源类型和任务分开。分卷检查可以发现断号和目录中漏选的卷，无法推断来源没有列出的末卷。「下载后解压」默认关闭，普通 ZIP 使用内置解压，7z、RAR 和部分加密 ZIP 需要安装 7-Zip。下载和解压均不会自动启动游戏。移出游戏库会删除本地记录和保存的密码，保留游戏文件。

## 下载引擎矩阵

| 引擎 | 主要职责 | 说明 |
| --- | --- | --- |
| `aria2c` | BT / Magnet / HTTP | 默认 BT 与高速直链核心，支持一键下载或导入本地程序 |
| `qBittorrent` | BT / Magnet | 支持对接本地 qBittorrent WebUI 协同调度 |
| `yt-dlp` | 流媒体 / 音视频轨道 | 自动注入可用 JS 运行时与 FFmpeg，支持画质/纯音频提取 |
| `BBDown` | B站视频与音频提取 | 支持多 P 选集、画质切换与 Cookie 会话登录 |
| `FFmpeg` | 混流、封装与转码 | 配合流媒体与音频管线完成无损封装与标签处理 |
| `HTTP Tree` | 文件树与公开库直下 | **内置纯 Python `httpx` 引擎**，零外部二进制依赖原生可用 |

---

## 项目架构

```text
EveryDownloader/
├── apps/
│   └── desktop/           # Tauri v2 (Rust 原生壳 + WiX MSI) 与 React 19 + TypeScript + Vite 前端
├── core/                  # Python 3.11+ FastAPI 本地控制面、数据源插件、引擎池调度与 SQLite 持久化
├── docs/                  # 系统设计规范与前后端唯一接口契约 (api-contract.md)
├── dev.ps1                # 一键启动本地联调环境
└── build-msi.ps1          # 一键打包独立 Sidecar、MSI 安装包与 SHA256SUMS.txt
```

---

## 本地开发与打包

```pwsh
# 1. 启动本地前后端联调环境
pwsh -NoProfile -File dev.ps1

# 2. 运行后端单元测试
uv run --directory core pytest

# 3. 运行前端类型检查、单元测试与构建
pnpm --dir apps/desktop typecheck
pnpm --dir apps/desktop test
pnpm --dir apps/desktop build

# 4. 打包独立 Windows MSI 安装包与 SHA256SUMS.txt
pwsh -NoProfile -File build-msi.ps1
```

---

<div align="center">
  <sub>Every Downloader · 本地控制面仅监听回环地址 127.0.0.1 并受会话 Token 保护 · 请合理合规使用公开网络资源</sub>
</div>
