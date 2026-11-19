<#
.SYNOPSIS
    一键启动 EveryDownloader 本地开发服务（Python FastAPI 后端 + React Vite 前端）
#>
param(
    [int]$BackendPort = 18765,
    [int]$FrontendPort = 1420
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "启动 EveryDownloader 本地控制面 (http://127.0.0.1:$BackendPort)..." -ForegroundColor Cyan
$backend = Start-Process -FilePath "uv" -ArgumentList @("run", "--directory", "$Root\core", "python", "-m", "app.main", "--port", "$BackendPort") -PassThru -NoNewWindow

try {
    Write-Host "启动 EveryDownloader 前端开发服务器 (http://localhost:$FrontendPort)..." -ForegroundColor Green
    & pnpm --dir "$Root\apps\desktop" dev
} finally {
    if ($backend -and -not $backend.HasExited) {
        Write-Host "正在停止本地控制面..." -ForegroundColor Yellow
        Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
    }
}
