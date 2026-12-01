<#
.SYNOPSIS
    应届生智能简历系统 - PowerShell 启动脚本
.DESCRIPTION
    与 start.bat 等价：优先用系统 Python；缺依赖时才创建/修复 .venv 并安装。
    安装时把 pip 临时目录放在 backend 本地并在结束后清理，不会留下空文件夹。

    可选环境变量：
        PORT=5001      指定端口
        NO_BROWSER=1   不自动打开浏览器

.NOTES
    Version: 1.2
    Usage: powershell -ExecutionPolicy Bypass -File start.ps1
#>

$ErrorActionPreference = "Stop"

$ListenPort = if ($env:PORT) { [int]$env:PORT } else { 5001 }
$OpenBrowser = $env:NO_BROWSER -ne "1"
$Script = "server.py"
$BackendDir = Join-Path $PSScriptRoot "backend"

try { $host.ui.RawUI.WindowTitle = "应届生智能简历系统" } catch { }

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  应届生智能简历系统 - 启动中..." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

Set-Location $BackendDir
if (-not (Test-Path $Script)) {
    Write-Host "[X] 未找到 backend\$Script，请确认目录结构完整" -ForegroundColor Red
    Read-Host "按 Enter 键退出..."
    exit 1
}

# --- 清理上次中断安装留下的 pip 临时目录（不碰项目文件） ---
Get-ChildItem -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^pip-(build-tracker|ephem-wheel-cache|install|unpack)-' } |
    ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }

# --- 检查 Python ---
try {
    $pythonVersion = python --version 2>&1
    if ($LASTEXITCODE -ne 0) { throw "Python 未安装" }
    Write-Host "[OK] Python 已安装: $pythonVersion" -ForegroundColor Green
}
catch {
    Write-Host "[X] 未检测到 Python！请先安装 Python 3.8+" -ForegroundColor Red
    Write-Host "    下载地址：https://www.python.org/downloads/" -ForegroundColor Yellow
    Read-Host "按 Enter 键退出..."
    exit 1
}

$deps = 'import flask, flask_cors, jwt, openai, dotenv'
$venvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$selected = $null

# --- 1) 系统 Python 依赖齐全：直接用 ---
& python -c $deps 2>$null
if ($LASTEXITCODE -eq 0) { $selected = "python" }

# --- 2) 已有 venv 且真正可用 ---
if (-not $selected -and (Test-Path $venvPython)) {
    & $venvPython -c $deps 2>$null
    if ($LASTEXITCODE -eq 0) { $selected = $venvPython }
}

# --- 3) 安装依赖 ---
if (-not $selected) {
    Write-Host "系统 Python 缺少依赖，正在准备安装（仅首次需要，需要联网）..." -ForegroundColor Cyan

    if (-not (Test-Path $venvPython)) {
        python -m venv .venv
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPython)) {
            Write-Host "[X] 虚拟环境创建失败，请检查网络与目录权限" -ForegroundColor Red
            Read-Host "按 Enter 键退出..."
            exit 1
        }
    }
    $selected = $venvPython

    $pipTmp = Join-Path $BackendDir ".pip-tmp"
    New-Item -ItemType Directory -Force -Path $pipTmp | Out-Null
    $oldTmp = $env:TMP
    $oldTemp = $env:TEMP
    $env:TMP = $pipTmp
    $env:TEMP = $pipTmp
    try {
        & $selected -m pip install --no-cache-dir -q -r requirements.txt
        & $selected -c $deps 2>$null
        if ($LASTEXITCODE -ne 0) { throw "依赖安装失败" }
    }
    catch {
        Write-Host "[X] 依赖安装失败，常见原因是网络问题或没有写入权限" -ForegroundColor Red
        Write-Host "    手动安装：" -ForegroundColor Yellow
        Write-Host "      .venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple" -ForegroundColor Yellow
        Read-Host "按 Enter 键退出..."
        exit 1
    }
    finally {
        $env:TMP = $oldTmp
        $env:TEMP = $oldTemp
        Remove-Item $pipTmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# --- 启动前再清一次 pip 残留 ---
Get-ChildItem -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'pip-*' } |
    ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }

# --- 端口占用处理（只结束 LISTENING 进程） ---
Write-Host "检测端口 $ListenPort ..." -ForegroundColor Cyan
$connections = Get-NetTCPConnection -LocalPort $ListenPort -State Listen -ErrorAction SilentlyContinue
foreach ($conn in $connections) {
    # 注意：$pid 是 PowerShell 内置只读变量，这里必须换名字
    $ownerPid = $conn.OwningProcess
    Write-Host "    端口 $ListenPort 被进程 $ownerPid 占用，正在结束..." -ForegroundColor Yellow
    try { Stop-Process -Id $ownerPid -Force; Start-Sleep -Seconds 1 } catch { }
}
Write-Host "[OK] 端口 $ListenPort 已就绪" -ForegroundColor Green

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "   访问地址：http://127.0.0.1:$ListenPort" -ForegroundColor Cyan
Write-Host "   关闭此窗口即停止服务" -ForegroundColor Yellow
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

if ($OpenBrowser) { Start-Process "http://127.0.0.1:$ListenPort" }

# 不生成 __pycache__，保持目录干净（对功能没有影响）
$env:PYTHONDONTWRITEBYTECODE = "1"

& $selected $Script

Read-Host "按 Enter 键退出..."
