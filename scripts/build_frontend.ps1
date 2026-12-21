# 前端构建脚本（Windows PowerShell）
#
# 作用：安装依赖并把产物直接输出到 backend/app/static，由 FastAPI 托管。
#
# 用法：
#   pwsh -File scripts/build_frontend.ps1
#
# 说明：
#   * .npmrc 已设置 node-linker=hoisted。pnpm 默认的软链接布局下 vite 会解析不到
#     依赖（Cannot find package 'picomatch'），必须用 hoisted。
#   * pnpm 安装完成时可能以非 0 退出码结束（ERR_PNPM_IGNORED_BUILDS 只是警告），
#     因此这里用产物是否存在来判断成功，而不是只看退出码。

param(
    [string]$Node = "",
    [string]$Pnpm = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$frontend = Join-Path $root "frontend"
$backend = Join-Path $root "backend"

if (-not $Node) {
    if ($env:NODE_EXE) { $Node = $env:NODE_EXE }
    elseif (Get-Command node -ErrorAction SilentlyContinue) { $Node = "node" }
    else { throw "找不到 node，请用 -Node 指定可执行文件路径" }
}

if (-not $Pnpm) {
    if ($env:PNPM_JS) { $Pnpm = $env:PNPM_JS }
    else { $Pnpm = "pnpm" }
}

Push-Location $frontend
try {
    $env:CI = "true"
    Write-Host "安装前端依赖 ..."
    if ($Pnpm -like "*.mjs" -or $Pnpm -like "*.js") {
        & $Node $Pnpm install --config.node-linker=hoisted
    } else {
        & $Pnpm install --config.node-linker=hoisted
    }
    if (-not (Test-Path (Join-Path $frontend "node_modules\vite"))) {
        throw "前端依赖安装失败：node_modules\vite 不存在"
    }

    Write-Host "构建前端 ..."
    & $Node (Join-Path $frontend "node_modules\vite\bin\vite.js") build
    if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
    Write-Host "构建产物已输出到 backend\app\static"
} finally {
    Pop-Location
}
