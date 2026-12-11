param(
    [int]$Port = 8772,
    [ValidateSet('0.0.0.0', '127.0.0.1')]
    [string]$ListenAddress = '0.0.0.0'
)
$ErrorActionPreference = 'Stop'
$taskPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    & (Join-Path $PSScriptRoot 'install-webui.ps1')
    if (-not (Test-Path -LiteralPath $taskPython)) { throw '自动安装未完成，请先运行 install-webui.ps1。' }
}
Push-Location -LiteralPath $PSScriptRoot
try {
    Write-Host "登录与账号管理：http://localhost:$Port/login"
    Write-Host '停止：关闭此控制台（先等待任务完成），或双击 stop-webui.cmd。重启：restart-webui.cmd。'
    Write-Host '局域网访问默认需要独立网页密码；配置 BD2_WEB_PASSWORD 后重启。Google/Apple 授权使用本机 localhost。'
    & $taskPython -X utf8 (Join-Path $PSScriptRoot 'backend\webui.py') --port $Port --host $ListenAddress
} finally {
    Pop-Location
}
