<#
  build_release.ps1 — 用仓库里的源码 + 一份装好资源的目录，打出发行 zip

  用法：
    powershell -ExecutionPolicy Bypass -File tools\build_release.ps1
    powershell -ExecutionPolicy Bypass -File tools\build_release.ps1 -Src "D:\fishsub正式版" -Version 1.5.1

  结果：dist\FishSub-v<版本>-win64.zip
        dist\<版本>-md5.txt
#>
param(
    [string]$Src     = "E:\fishsub正式版",
    [string]$Version = "1.5.0",
    [string]$OutDir  = "dist"
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $repo $OutDir
$stage = Join-Path $env:TEMP ("fishsub-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$zipName = "FishSub-v$Version-win64.zip"
$zipPath = Join-Path $dist $zipName

if (-not (Test-Path $Src))   { throw "找不到资源目录：$Src" }
foreach ($need in @("runtime", "app", "libs", "GameSub")) {
    if (-not (Test-Path (Join-Path $Src $need))) { throw "$Src 里缺 $need，这份目录不完整" }
}

Write-Host "准备暂存目录：$stage"
New-Item -ItemType Directory -Path $stage -Force | Out-Null

# 1. 源码与文档以仓库为准
Copy-Item (Join-Path $repo "src\*")                 $stage -Recurse -Force
Copy-Item (Join-Path $repo "使用说明.txt")          $stage -Force
# 台名中文映射 / 曲名→台对照：没有这两个，电台名会退回英文
foreach ($js in @("stations_zh.json", "song_station_web.json")) {
    $p = Join-Path $Src $js
    if (Test-Path $p) { Copy-Item $p $stage -Force } else { Write-Warning "缺 $js（电台中文名会失效）" }
}
Copy-Item (Join-Path $repo "LICENSE")               $stage -Force
Copy-Item (Join-Path $repo "README.md")             $stage -Force
# 架构文档不进发行包
Remove-Item (Join-Path $stage "docs") -Recurse -Force -ErrorAction SilentlyContinue

# 2. 运行时与资源从源目录搬
foreach ($dir in @("runtime", "app", "libs")) {
    Write-Host "  复制 $dir …"
    Copy-Item (Join-Path $Src $dir) (Join-Path $stage $dir) -Recurse -Force
}

# GameSub 只带清单骨架：真库动辄几个 G，既超 Release 单资产上限，也不该随包分发
New-Item -ItemType Directory (Join-Path $stage "GameSub") -Force | Out-Null
Get-ChildItem (Join-Path $Src "GameSub") -Filter *.json -File |
    Copy-Item -Destination (Join-Path $stage "GameSub") -Force

# 3. 启动器 exe 从源目录取（由 csc 编译好的产物）
$exe = Join-Path $Src "FishSub启动器.exe"
if (Test-Path $exe) {
    Copy-Item $exe $stage -Force
} else {
    Write-Warning "没有找�� FishSub启动器.exe，发行包将缺启动器。先按 README 里的 csc 命令编译。"
}

# 4. 清掉个人痕迹
foreach ($junk in @("launcher.log", "fishsub.log", "stop.flag", "_md5.txt",
                    "stations_zh.json.bak", "song_station_web.json.bak")) {
    Remove-Item (Join-Path $stage $junk) -Force -ErrorAction SilentlyContinue
}
# 默认配置以仓库为准：不打本机 config（里面有 gta 路径、拖好的坐标）
# 对照用的 default 与首跑的 config 用同一份，五条全开、位置交给程序自动排
Copy-Item (Join-Path $repo "config.default.json") (Join-Path $stage "config.default.json") -Force
Copy-Item (Join-Path $repo "config.default.json") (Join-Path $stage "config.json") -Force

# 5. 打包
New-Item -ItemType Directory -Path $dist -Force | Out-Null
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
Write-Host "打包 → $zipPath"
# 走 tools\pack_zip.py：.NET 的 CreateFromDirectory 不设 zip 的 UTF-8 文件名标志，
# 中文文件名在资源管理器里解压会乱码。没有 Python 才退回 .NET。
$py = Get-Command python -ErrorAction SilentlyContinue
if ($py) {
    & python (Join-Path $repo "tools\pack_zip.py") $stage $zipPath
    if ($LASTEXITCODE -ne 0) { throw "pack_zip.py 失败（$LASTEXITCODE）" }
} else {
    Write-Warning "没有 Python，改用 .NET 打包（中文文件名可能乱码）"
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $stage, $zipPath, [System.IO.Compression.CompressionLevel]::Optimal, $false)
}

# 6. 校验
$hash = (Get-FileHash $zipPath -Algorithm MD5).Hash.ToLower()
$size = [math]::Round((Get-Item $zipPath).Length / 1MB, 1)
"$hash  $zipName" | Set-Content (Join-Path $dist "$Version-md5.txt") -Encoding UTF8
Write-Host ""
Write-Host "完成：$zipName  ($size MB)"
Write-Host "MD5：$hash"

# 7. 收尾
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
