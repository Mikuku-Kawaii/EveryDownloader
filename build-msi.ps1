<#
.SYNOPSIS
    一键构建 Every Downloader 独立 Windows MSI 安装包（含免 Python 后端 Sidecar）
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"

$BinDir = Join-Path $Root "apps\desktop\src-tauri\binaries"
New-Item -ItemType Directory -Path $BinDir -Force | Out-Null

Write-Host "[1/2] 正在使用 PyInstaller 打包独立后端 Sidecar..." -ForegroundColor Cyan
uv run --directory "$Root\core" --with pyinstaller pyinstaller `
  --onefile `
  --clean `
  --noconfirm `
  --name everydownloader-core-x86_64-pc-windows-msvc `
  --distpath $BinDir `
  --workpath "$Root\.tmp\pyinstaller-build" `
  --specpath "$Root\.tmp" `
  --collect-submodules app `
  --collect-submodules uvicorn `
  --collect-submodules apscheduler `
  --collect-submodules aiosqlite `
  --collect-submodules lxml `
  --collect-submodules socksio `
  --collect-data tzdata `
  --collect-data certifi `
  sidecar_entry.py

Write-Host "[2/2] 正在使用 Tauri v2 构建前端、Rust 壳并生成 Windows MSI 安装包..." -ForegroundColor Green
pnpm --dir "$Root\apps\desktop" tauri build --bundles msi

$Msi = Get-ChildItem "$Root\apps\desktop\src-tauri\target\release\bundle\msi\*.msi" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($Msi) {
    $Hash = (Get-FileHash -LiteralPath $Msi.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $SumPath = Join-Path $Msi.DirectoryName "SHA256SUMS.txt"
    $GhName = $Msi.Name -replace ' ', '.'
    $SumLines = if ($GhName -ne $Msi.Name) {
        "$Hash  $GhName`n$Hash  $($Msi.Name)`n"
    } else {
        "$Hash  $($Msi.Name)`n"
    }
    [System.IO.File]::WriteAllText($SumPath, $SumLines, [System.Text.UTF8Encoding]::new($false))
    Write-Host "`n构建完成：$($Msi.FullName) ($([math]::Round($Msi.Length / 1MB, 2)) MB)" -ForegroundColor Yellow
    Write-Host "SHA-256 ($($Msi.Name))：$Hash" -ForegroundColor Cyan
    Write-Host "校验和文件：$SumPath" -ForegroundColor Cyan
}
