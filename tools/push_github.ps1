# 把仓库推到 GitHub（一次做完：建库 → 推 main → 传 Release 资产）
#
# 用法（PowerShell）：
#   $env:GH_TOKEN = "ghp_你的token"          # 需要 repo 权限（classic 或 fine-grained 均可）
#   powershell -ExecutionPolicy Bypass -File tools\push_github.ps1 -Owner 你的用户名 -Repo fishsub
#
# 可选：
#   -Description "GTA6 实时中文字幕"
#   -Tag v1.5.0                 Release 标签
#   -Asset dist\FishSub-v1.5.0-win64.zip
#   -Private                   建私有库
#
param(
    [Parameter(Mandatory=$true)][string]$Owner,
    [Parameter(Mandatory=$true)][string]$Repo,
    [string]$Description = "GTA6 实时中文字幕：电台 / 歌词 / 路人 / 警情 / 电台名，五条字幕叠在画面上",
    [string]$Tag = "v1.5.0",
    [string]$Asset = "",
    [switch]$Private
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$token = $env:GH_TOKEN
if (-not $token) { throw "先设置环境变量 GH_TOKEN（GitHub → Settings → Developer settings → Personal access tokens）" }

$api = "https://api.github.com"
$headers = @{
    Authorization          = "Bearer $token"
    Accept                 = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
    "User-Agent"           = "FishSub-release-script"
}

function Invoke-Api {
    param([string]$Method, [string]$Uri, $Body)
    if ($null -ne $Body) {
        return Invoke-RestMethod -Method $Method -Uri $Uri -Headers $headers -Body ($Body | ConvertTo-Json -Depth 6) -ContentType "application/json"
    }
    return Invoke-RestMethod -Method $Method -Uri $Uri -Headers $headers
}

Write-Host "1/5 确认账号："
$me = Invoke-Api -Method GET -Uri "$api/user"
Write-Host "   $($me.login)"

Write-Host "2/5 建库 $Owner/$Repo …"
try {
    $body = @{ name = $Repo; description = $Description; private = [bool]$Private; has_issues = $true; has_wiki = $false }
    $null = Invoke-Api -Method POST -Uri "$api/user/repos" -Body $body
    Write-Host "   已创建"
} catch {
    if ($_.Exception.Response.StatusCode.value__ -eq 422) { Write-Host "   仓库已存在，继续" }
    else { throw }
}

Write-Host "3/5 推送 main …"
Push-Location $root
try {
    $remote = "https://x-access-token:$token@github.com/$Owner/$Repo.git"
    git remote remove origin 2>$null
    git remote add origin $remote
    git branch -M main
    git push -u origin main --force
} finally {
    Pop-Location
    # 别把 token 留在 .git/config 里
    Push-Location $root
    git remote set-url origin "https://github.com/$Owner/$Repo.git"
    Pop-Location
}

if (-not $Asset) {
    $cand = Get-ChildItem (Join-Path $root "dist\*.zip") -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($cand) { $Asset = $cand.FullName }
}

if ($Asset -and (Test-Path $Asset)) {
    Write-Host "4/5 建 Release $Tag …"
    try {
        $rel = Invoke-Api -Method POST -Uri "$api/repos/$Owner/$Repo/releases" -Body @{
            tag_name         = $Tag
            target_commitish = "main"
            name             = "FishSub $Tag"
            body             = "发行包含运行时，**不含字幕数据库**；首次打开启动器点【下载】即可补齐四个资源包。"
            draft            = $false
            prerelease       = $false
        }
    } catch {
        $rel = Invoke-Api -Method GET -Uri "$api/repos/$Owner/$Repo/releases/tags/$Tag"
    }
    Write-Host "5/5 上传 $(Split-Path -Leaf $Asset) …"
    $upload = ($rel.upload_url -replace "\{.*\}$", "") + "?name=" + [uri]::EscapeDataString((Split-Path -Leaf $Asset))
    Invoke-RestMethod -Method POST -Uri $upload -Headers $headers `
        -ContentType "application/zip" -InFile $Asset -TimeoutSec 1800 | Out-Null
    Write-Host "   完成：$($rel.html_url)"
} else {
    Write-Host "4/5 没有找到 dist\*.zip，跳过 Release（可用 tools\build_release.ps1 先打包）"
}

Write-Host ""
Write-Host "完成。仓库：https://github.com/$Owner/$Repo"
