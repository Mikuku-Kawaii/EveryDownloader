# Every Downloader 工程协同规范 (`AGENTS.md`)

本项目为 **Every Downloader 全能媒体下载器桌面端**，采用三层架构：
- `apps/desktop/`：Tauri v2 + React 19 + TypeScript + Vite 前端与极薄 Rust 原生壳（由主控负责设计与前端实现）。
- `core/`：Python 3.11+ FastAPI 本地业务控制面 Sidecar（聚合数据源插件、异构下载引擎池、任务调度器、后处理管线、RSS 追番与 SQLite 持久化）。
- `docs/`：架构设计、UI/UX 设计规范与前后端接口契约（`docs/api-contract.md` 为前后端唯一真源）。

## 核心工程规则

1. **简体中文注释与文档**：所有新增函数 Docstring、核心行内注释及面向用户的文案均使用清晰准确的简体中文；代码关键字、标准缩写（API / HTTP / URL / JSON / RSS / BT / FLAC / LRC / ASS / UTF-8）和产品专有名词（Nyaa / Mikan / SubHD / Zimuku / OpenSubtitles / TMDB / KHInsider / Bandcamp / Soulseek / slskd / aria2c / qBittorrent / yt-dlp / BBDown / FFmpeg / Tauri / FastAPI）保持原样。
2. **契约先行**：所有 REST API 路径、请求/响应字段名、WebSocket 事件格式必须严格遵循 `docs/api-contract.md`，不得擅自更改字段名。
3. **安全与合规边界**：
   - 严禁绕过或破解验证码/人机校验；站点触发反爬时返回明确状态并降级到备用源或提示用户配置 Cookie/代理。
   - 严禁使用 `shell=True` 执行外部下载命令；所有子进程调用（`aria2c` / `yt-dlp` / `BBDown` / `ffmpeg`）均使用参数列表传递。
   - 严禁出现路径穿越（`..`），所有归档与文件树落盘路径必须经过安全归一化并校验在下载根目录内。
4. **Windows 兼容与优雅降级**：
   - 运行环境为 Windows 11（Python 3.13 / `uv`），处理文件路径与文件名时必须清理 Windows 非法字符（`<>:"/\|?*`）。
   - 外部二进制引擎（`aria2c` / `yt-dlp` / `BBDown` / `ffmpeg`）若未安装，引擎适配器不得崩溃，应准确上报可用状态，并在任务执行时提供清晰可恢复错误或内置 Python HTTP 引擎兜底（HTTP/文件树任务纯 Python `httpx` 原生可下）。
5. **模块边界与测试**：
   - 后端单元测试位于 `core/tests/`，验收命令为：`uv run --directory core pytest`（或 `core/.venv/Scripts/pytest.exe`）。
   - 前端类型检查与构建命令为：`pnpm --dir apps/desktop typecheck` 与 `pnpm --dir apps/desktop build`。
   - **Browser Support Policy (Desktop WebView2 / Chromium)**：目标运行环境为 Tauri v2 Windows WebView2（现代 Chromium）与现代浏览器，允许使用 Newly Available 特性（如 Popover API、`<dialog closedby="any">`、CSS Anchor Positioning），同时保留轻量（<= 20 行）特性检测兜底以确保零报错。
