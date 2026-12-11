[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $taskPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $taskPython -PathType Leaf)) {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            & py -3 -m venv (Join-Path $PSScriptRoot '.venv')
        } elseif (Get-Command python -ErrorAction SilentlyContinue) {
            & python -m venv (Join-Path $PSScriptRoot '.venv')
        } else { throw '未找到 Python。请安装 Python 3.11 或更新版本（建议 3.13），安装时启用 Python Launcher，然后重新运行。' }
        if ($LASTEXITCODE -ne 0) { throw '创建 Python 环境失败，请检查 Python 安装与当前目录写入权限。' }
    }
    & $taskPython -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"
    if ($LASTEXITCODE -ne 0) { throw '需要 Python 3.11 或更新版本，请重新建立项目虚拟环境。' }
    & $taskPython -m pip install -r (Join-Path $PSScriptRoot 'requirements-webui.txt')
    if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，请检查网络、代理和系统证书后重新运行；不要关闭 TLS 校验。' }
    $taskConfig = Join-Path $PSScriptRoot 'backend\config.py'
    if (-not (Test-Path -LiteralPath $taskConfig)) { Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'backend\config.example.py') -Destination $taskConfig }
    & $taskPython -c "import flask,requests,Crypto,google.protobuf,PIL,numpy"
    if ($LASTEXITCODE -ne 0) { throw '依赖导入检查失败，请检查安装结果。' }
    Write-Host '安装完成。双击 start-webui.cmd；网页登录不要求先安装游戏。'
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'backend\login_protocol.private.json'))) {
        Write-Warning '当前源码缺少应用级协议参数。请使用维护者准备的完整发行包；不要填写个人 Access Token。'
    }
} finally { Pop-Location }
