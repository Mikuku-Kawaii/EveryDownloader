<#
.SYNOPSIS
    一键启动 Every Downloader 本地开发服务（Python FastAPI 后端 + React Vite 前端）
#>
param(
    [ValidateRange(0, 65535)]
    [int]$BackendPort = 18765,
    [ValidateRange(1, 65535)]
    [int]$FrontendPort = 1420
)

$ErrorActionPreference = "Stop"
$previousPort = $env:ED_PORT
$readyPort = $null
# 工程路径单独作为工作目录传入，只有固定参数和整型端口进入命令行。
$startInfo = [System.Diagnostics.ProcessStartInfo]::new("uv", "run python -m app.main --port $BackendPort")
$startInfo.WorkingDirectory = Join-Path $PSScriptRoot "core"
$startInfo.UseShellExecute = $false
$startInfo.CreateNoWindow = $true
$startInfo.RedirectStandardOutput = $true

Write-Host "正在启动 Every Downloader 本地控制面..." -ForegroundColor Cyan
$backend = [System.Diagnostics.Process]::Start($startInfo)
try {
    # Sidecar 绑定端口后才发送 READY，避免前端连到占用同一端口的其他实例。
    $readyLine = $backend.StandardOutput.ReadLineAsync()
    while (-not $readyLine.IsCompleted) { Start-Sleep -Milliseconds 100 }
    if ($readyLine.GetAwaiter().GetResult() -notmatch '^READY:([0-9]+)$') {
        throw "本地控制面启动失败，请检查上方的 uv 或 Python 错误及后端端口占用情况。"
    }
    $readyPort = $Matches[1]
    $env:ED_PORT = $readyPort
    Write-Host "本地控制面已就绪 (http://127.0.0.1:$readyPort)" -ForegroundColor Cyan
    Write-Host "启动前端开发服务器 (http://localhost:$FrontendPort)..." -ForegroundColor Green
    & pnpm --dir (Join-Path $PSScriptRoot "apps\desktop") dev --port $FrontendPort
    if ($LASTEXITCODE -ne 0) { throw "前端开发服务器异常退出，退出码为 $LASTEXITCODE。" }
} finally {
    $env:ED_PORT = $previousPort
    if ($readyPort -and -not $backend.HasExited) {
        $headers = @{}
        if ($env:ED_SESSION_TOKEN) { $headers['X-ED-Token'] = $env:ED_SESSION_TOKEN }
        try {
            Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$readyPort/api/system/shutdown" -Headers $headers -TimeoutSec 3 | Out-Null
            $null = $backend.WaitForExit(5000)
        } catch {
            Write-Warning "本地控制面未响应关闭请求，正在回收本次启动的进程。"
        }
    }
    if (-not $backend.HasExited) {
        & taskkill.exe /PID $backend.Id /T /F | Out-Null
    }
    $backend.Dispose()
}
