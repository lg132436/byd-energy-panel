# 本机开发启动脚本（Windows PowerShell）
#
# 作用：安装后端依赖到项目内 .pydeps，然后用 uvicorn 启动服务。
# 端口由 -Port 参数控制，默认 25678（可用 WEB_PORT 环境变量覆盖）。
#
# 用法：
#   pwsh -File scripts/run_dev.ps1
#   pwsh -File scripts/run_dev.ps1 -Port 8088

param(
    [int]$Port = 0,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root "backend"
$deps = Join-Path $root ".pydeps"

if ($Port -le 0) {
    $Port = if ($env:WEB_PORT) { [int]$env:WEB_PORT } else { 25678 }
}

# 1. 找 Python
if (-not $Python) {
    if ($env:PYTHON) { $Python = $env:PYTHON }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $Python = "python" }
    else { throw "找不到 python，请用 -Python 指定解释器路径" }
}

# 2. 安装 / 更新依赖（已存在则跳过）
$fastapiMarker = Join-Path $deps "fastapi\__init__.py"
if (-not (Test-Path $fastapiMarker)) {
    Write-Host "安装后端依赖到 $deps ..."
    & $Python (Join-Path $root "scripts\bootstrap_deps.py")
    if ($LASTEXITCODE -ne 0) { throw "依赖安装失败" }
}

# 3. 启动服务
$env:PYTHONPATH = "$deps;$backend"
$env:PYTHONIOENCODING = "utf-8"
Write-Host "启动服务：http://127.0.0.1:$Port"
& $Python -m uvicorn app.main:app --host 0.0.0.0 --port $Port --app-dir $backend
