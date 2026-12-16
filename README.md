# Every Downloader v1.0.0

全能桌面媒体下载器（Tauri v2 + React 19 + Python FastAPI Sidecar），整合动画追番、影视与字幕联动、音乐与声库、链接嗅探/网盘解析、公开资源库、任务传输中心与 GitHub Releases 自动更新。

## 核心能力

- **动画与追番**：Mikan / Nyaa / 动漫花园 / 萌番组 / ACG.RIP 等多源检索，支持按周表浏览、番剧详情下钻与 RSS 自动追番。
- **影视与字幕**：TMDB 元数据与双语片名联动，聚合多个公开影视与字幕源并自动绑定下载任务字幕。
- **音乐与声库**：支持专辑、OST、单曲与 ASMR / 播客 / 有声书聚合检索，集成封面代理与元数据标签后处理。
- **链接解析与公开资源库**：智能嗅探网页视频、磁力链接与网盘分享，内置 GitHub / Hugging Face / Internet Archive 等公开资源目录。
- **异构引擎池与传输中心**：统一编排 `aria2c`、qBittorrent、`yt-dlp`、`BBDown`、`FFmpeg` 与内置 Python HTTP 文件树引擎。
- **系统代理与自动更新**：支持直连、跟随 Windows 系统代理与手动代理，支持 GitHub Releases 检查更新、SHA-256 校验与一键启动 MSI 安装器。

## 项目结构

- `apps/desktop/`：Tauri v2 桌面原生壳（Rust）与 React 19 + TypeScript + Vite 前端界面。
- `core/`：Python 3.11+ FastAPI 本地控制面 Sidecar、数据源聚合、下载调度与 SQLite 持久化。
- `docs/`：架构文档与前后端唯一接口契约（`docs/api-contract.md`）。

## 开发与构建

```pwsh
# 启动本地前后端联调环境
pwsh -NoProfile -File dev.ps1

# 后端单元测试
uv run --directory core pytest

# 前端类型检查、单测与构建
pnpm --dir apps/desktop typecheck
pnpm --dir apps/desktop test
pnpm --dir apps/desktop build

# 一键打包独立 Windows MSI 安装包与 SHA256SUMS.txt
pwsh -NoProfile -File build-msi.ps1
```
