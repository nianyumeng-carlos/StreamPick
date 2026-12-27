param(
    [switch]$BundleFfmpeg
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$VersionFile = Join-Path $Root "stream_pick\__init__.py"
$Version = (Select-String -LiteralPath $VersionFile -Pattern '^__version__ = "([0-9.]+)"').Matches.Groups[1].Value
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "无法读取版本号" }
$ReleaseName = "StreamPick-$Version-win64"
$ReleaseDir = Join-Path $Root "release\StreamPick-$Version"
$ZipPath = Join-Path $Root "release\$ReleaseName.zip"

# Only ship reviewed documentation. Local QA reports and old diagnostic images stay out.
function Copy-StreamPickPublicDocs([string]$Destination) {
    $images = Join-Path $Destination 'screenshots'
    New-Item -ItemType Directory -Force -Path $images | Out-Null
    Copy-Item -LiteralPath 'docs/2.0.md' -Destination $Destination -Force
    foreach ($image in @('review-2', 'pins-2', 'danmaku-2', 'web-chat-2', 'workbench',
                         'workbench-dark', 'studio', 'library', 'preferences', 'dance-settings')) {
        Copy-Item -LiteralPath "docs/screenshots/$image.png" -Destination $images -Force
    }
}

Push-Location $Root
try {
    Write-Host "==> 检查构建依赖" -ForegroundColor Cyan
    python -c "import PyInstaller, PIL, pystray, numpy, mediapipe, requests, websocket, playwright.sync_api, streamlink, yt_dlp, xhshow" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "缺少构建依赖，请先运行：python -m pip install -r requirements-build.txt"
    }

    python -c "import tkinter; root = tkinter.Tk(); root.withdraw(); print('Tk', root.tk.eval('info patchlevel')); root.destroy()"
    if ($LASTEXITCODE -ne 0) { throw "Tcl/Tk 初始化失败，无法构建图形界面" }

    Write-Host "==> 构建图形界面 StreamPick.exe" -ForegroundColor Cyan
    python -m PyInstaller --noconfirm --clean --onefile --windowed `
        --name StreamPick `
        --runtime-tmpdir "C:\Users\Public\StreamPick\runtime" `
        --icon "assets\icon.ico" `
        --add-data "assets\icon.ico;assets" `
        --add-data "assets\icon.png;assets" `
        --hidden-import pystray `
        --hidden-import pystray._win32 `
        --collect-data playwright `
        --collect-all streamlink `
        --collect-all yt_dlp `
        --collect-all xhshow `
        --collect-data mediapipe `
        --collect-binaries mediapipe `
        --collect-submodules mediapipe.python.solutions `
        --exclude-module jax `
        --exclude-module jaxlib `
        --exclude-module scipy `
        --exclude-module pandas `
        --exclude-module tensorflow `
        --exclude-module torch `
        --exclude-module sklearn `
        --collect-all cv2 `
        "gui_entry.py"
    if ($LASTEXITCODE -ne 0) { throw "GUI 构建失败（退出码 $LASTEXITCODE）" }

    Write-Host "==> 构建命令行 stream-pick.exe" -ForegroundColor Cyan
    python -m PyInstaller --noconfirm --clean --onefile --console `
        --name stream-pick `
        --runtime-tmpdir "C:\Users\Public\StreamPick\runtime" `
        --icon "assets\icon.ico" `
        --collect-data playwright `
        --collect-all streamlink `
        --collect-all yt_dlp `
        --collect-all xhshow `
        --collect-data mediapipe `
        --collect-binaries mediapipe `
        --collect-submodules mediapipe.python.solutions `
        --exclude-module jax `
        --exclude-module jaxlib `
        --exclude-module scipy `
        --exclude-module pandas `
        --exclude-module tensorflow `
        --exclude-module torch `
        --exclude-module sklearn `
        --collect-all cv2 `
        "cli_entry.py"
    if ($LASTEXITCODE -ne 0) { throw "CLI 构建失败（退出码 $LASTEXITCODE）" }

    Write-Host "==> 组装发布目录" -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
    # 只覆盖程序文件与文档，保留发布目录里的 recordings/、config.json
    # 和日志，避免重新打包时误删用户数据。
    Copy-Item -LiteralPath "dist\StreamPick.exe" -Destination $ReleaseDir -Force
    Copy-Item -LiteralPath "dist\stream-pick.exe" -Destination $ReleaseDir -Force
    Copy-Item -LiteralPath "README.md" -Destination $ReleaseDir -Force
    Copy-Item -LiteralPath "LICENSE" -Destination $ReleaseDir -Force
    $DocsTarget = Join-Path $ReleaseDir "docs"
    New-Item -ItemType Directory -Force -Path $DocsTarget | Out-Null
    Copy-StreamPickPublicDocs $DocsTarget
    New-Item -ItemType Directory -Force -Path (Join-Path $ReleaseDir "logs") | Out-Null

    if ($BundleFfmpeg) {
        $ffmpeg = python -c "from stream_pick.ffmpeg_utils import find_ffmpeg; print(find_ffmpeg() or '')"
        $ffmpeg = ($ffmpeg | Out-String).Trim()
        if (-not $ffmpeg -or -not (Test-Path -LiteralPath $ffmpeg)) {
            throw "未找到 FFmpeg，无法使用 -BundleFfmpeg。"
        }
        Copy-Item -LiteralPath $ffmpeg -Destination (Join-Path $ReleaseDir "ffmpeg.exe")
        foreach ($tool in @("ffprobe.exe", "ffplay.exe")) {
            $toolPath = Join-Path (Split-Path $ffmpeg -Parent) $tool
            if (Test-Path -LiteralPath $toolPath) {
                Copy-Item -LiteralPath $toolPath -Destination $ReleaseDir -Force
            } elseif ($tool -eq "ffprobe.exe") {
                throw "智能切片需要同目录下的 ffprobe.exe"
            }
        }
        Write-Host "已附带 FFmpeg：$ffmpeg"
    }

    # 压缩包使用干净的临时目录，避免把发布目录里保留的用户 config/recordings 打进发布包。
    $StageRoot = Join-Path $Root ("build\package-" + [Guid]::NewGuid().ToString("N"))
    $StageDir = Join-Path $StageRoot "StreamPick"
    New-Item -ItemType Directory -Force -Path $StageDir | Out-Null
    Copy-Item -LiteralPath "dist\StreamPick.exe" -Destination $StageDir
    Copy-Item -LiteralPath "dist\stream-pick.exe" -Destination $StageDir
    Copy-Item -LiteralPath "README.md" -Destination $StageDir
    Copy-Item -LiteralPath "LICENSE" -Destination $StageDir
    Copy-StreamPickPublicDocs (Join-Path $StageDir 'docs')
    New-Item -ItemType Directory -Force -Path (Join-Path $StageDir "logs") | Out-Null
    if ($BundleFfmpeg -and (Test-Path -LiteralPath (Join-Path $ReleaseDir "ffmpeg.exe"))) {
        foreach ($tool in @("ffmpeg.exe", "ffprobe.exe", "ffplay.exe")) {
            $toolPath = Join-Path $ReleaseDir $tool
            if (Test-Path -LiteralPath $toolPath) {
                Copy-Item -LiteralPath $toolPath -Destination $StageDir
            }
        }
    }
    $TempZip = Join-Path $StageRoot "package.zip"
    Compress-Archive -Path $StageDir -DestinationPath $TempZip -CompressionLevel Fastest
    Move-Item -LiteralPath $TempZip -Destination $ZipPath -Force
    if ((Resolve-Path -LiteralPath $StageRoot).Path.StartsWith((Join-Path $Root "build\package-"))) {
        Remove-Item -LiteralPath $StageRoot -Recurse -Force
    }
    Write-Host "==> 构建完成" -ForegroundColor Green
    Write-Host "发布目录：$ReleaseDir"
    Write-Host "压缩包：$ZipPath"
}
finally {
    Pop-Location
}
