[CmdletBinding()]
param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8772,
    [ValidateSet('0.0.0.0', '127.0.0.1')]
    [string]$ListenAddress = '0.0.0.0',
    [ValidateRange(5, 180)]
    [int]$TimeoutSeconds = 45,
    [switch]$CheckOnly,
    [switch]$StopOnly,
    [int]$ExpectedProcessId = 0
)

$ErrorActionPreference = 'Stop'
$taskRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
$taskEntry = Join-Path $taskRoot 'backend\webui.py'
$taskUrl = "http://127.0.0.1:$Port"
$taskMutex = $null
$taskLocked = $false

function Get-TaskServiceProcesses {
    $taskConnections = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    foreach ($taskOwner in @($taskConnections.OwningProcess | Sort-Object -Unique)) {
        if (-not $taskOwner) { continue }
        $taskCandidate = Get-CimInstance Win32_Process -Filter "ProcessId = $taskOwner" -ErrorAction Stop
        if (-not $taskCandidate -or -not $taskCandidate.CommandLine) {
            throw "无法核实占用端口 $Port 的进程 $taskOwner，未结束任何进程。"
        }
        $taskCommand = $taskCandidate.CommandLine
        if ($taskCandidate.Name -notin @('python.exe', 'pythonw.exe')) {
            throw "端口 $Port 不属于 Python 服务（PID $taskOwner），未结束该进程。"
        }
        $taskUsesVenv = $taskCommand -match ('(?i)(?:^|[\s\x22])' + [regex]::Escape($taskPython) + '(?=[\s\x22]|$)')
        $taskUsesAbsoluteEntry = $taskCommand -match ('(?i)(?:^|[\s\x22])' + [regex]::Escape($taskEntry) + '(?=[\s\x22]|$)')
        $taskUsesRelativeEntry = $taskCommand -match '(?i)(?:^|[\s\x22])(?:\.\\)?backend[\\/]webui\.py(?=[\s\x22]|$)'
        if (-not ($taskUsesAbsoluteEntry -or ($taskUsesVenv -and $taskUsesRelativeEntry))) {
            throw "端口 $Port 被其他程序占用（PID $taskOwner），未结束该进程。"
        }
        $taskCandidate
    }
}

function Get-TaskServiceState {
    Invoke-RestMethod -Uri "$taskUrl/api/state" -TimeoutSec 5 -ErrorAction Stop
}

try {
    if (-not (Test-Path -LiteralPath $taskPython -PathType Leaf)) { throw "找不到 Python：$taskPython" }
    if (-not (Test-Path -LiteralPath $taskEntry -PathType Leaf)) { throw "找不到服务入口：$taskEntry" }
    $taskMutex = [Threading.Mutex]::new($false, "Local\BD2PyFlow-WebUI-Restart-$Port")
    try { $taskLocked = $taskMutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $taskLocked = $true }
    if (-not $taskLocked) { throw "端口 $Port 已有另一个重启脚本运行，请稍后再试。" }

    $taskServices = @(Get-TaskServiceProcesses)
    if ($taskServices.Count -gt 0) {
        $taskServiceIds = @($taskServices | ForEach-Object { $_.ProcessId })
        if ($ExpectedProcessId -and $taskServiceIds -notcontains $ExpectedProcessId) {
            throw '服务进程已被替换，取消本次自动重启，未结束任何进程。'
        }
        Write-Host "已确认本项目服务：PID $($taskServiceIds -join ', ')，端口 $Port。"
        $taskState = Get-TaskServiceState
        if ($CheckOnly) {
            $taskMeta = Invoke-RestMethod -Uri "$taskUrl/api/meta" -TimeoutSec 10 -ErrorAction Stop
            Write-Host "只读检查通过。运行版本：$($taskMeta.build_id)；源码有更新：$($taskMeta.source_changed)。"
            Write-Host "监听地址：$($taskMeta.listen_host):$Port。"
            Write-Host "当前任务：$($taskState.active)；后台查询：$($taskState.background_active)。"
            Write-Host '未停止、启动服务，也未发送游戏操作。'
            exit 0
        }

        $taskIdleDeadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
        if ($taskState.active -or $taskState.background_active -or $taskState.auth_busy -or $taskState.queued_queries) { Write-Host '等待当前任务、授权或后台查询完成……' }
        while ($taskState.active -or $taskState.background_active -or $taskState.auth_busy -or $taskState.queued_queries) {
            if ([DateTime]::UtcNow -ge $taskIdleDeadline) {
                throw '仍有任务运行，已取消重启；请等当前任务完成后再次运行。'
            }
            Start-Sleep -Milliseconds 500
            $taskState = Get-TaskServiceState
        }

        # Recheck ownership immediately before stopping; never terminate all Python processes.
        $taskConfirmed = @(Get-TaskServiceProcesses)
        foreach ($taskService in $taskConfirmed) {
            if ($taskServiceIds -notcontains $taskService.ProcessId) { throw '端口进程已变化，已取消重启，请重新运行脚本。' }
        }
        foreach ($taskService in $taskConfirmed) {
            Stop-Process -Id $taskService.ProcessId -ErrorAction Stop
        }
        $taskStopDeadline = [DateTime]::UtcNow.AddSeconds(10)
        while (@(Get-TaskServiceProcesses).Count -gt 0) {
            if ([DateTime]::UtcNow -ge $taskStopDeadline) { throw "旧服务未释放端口 $Port，未重复启动。" }
            Start-Sleep -Milliseconds 200
        }
        Write-Host '旧服务已停止。'
    }
    if ($StopOnly) { Write-Host '本项目服务已停止；账号授权和原操作证据已保留。'; exit 0 }
    elseif ($CheckOnly) {
        Write-Host "检查通过：端口 $Port 空闲，Python 与服务入口均存在；未启动服务。"
        exit 0
    }

    $taskLogDirectory = Join-Path $taskRoot 'local-validation\webui-service'
    New-Item -ItemType Directory -Path $taskLogDirectory -Force | Out-Null
    $taskStamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $taskOutputLog = Join-Path $taskLogDirectory "$taskStamp.stdout.private.log"
    $taskErrorLog = Join-Path $taskLogDirectory "$taskStamp.stderr.private.log"
    $taskArguments = @('-X', 'utf8', ('"' + $taskEntry + '"'), '--port', [string]$Port, '--host', $ListenAddress)
    $taskStarted = Start-Process -FilePath $taskPython -ArgumentList $taskArguments `
        -WorkingDirectory $taskRoot -WindowStyle Hidden `
        -RedirectStandardOutput $taskOutputLog -RedirectStandardError $taskErrorLog -PassThru
    Write-Host '新版服务正在后台启动……'

    $taskReadyDeadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    while ([DateTime]::UtcNow -lt $taskReadyDeadline) {
        $taskNewServices = @(Get-TaskServiceProcesses)
        if ($taskNewServices.Count -gt 0) {
            $taskMeta = $null
            try { $taskMeta = Invoke-RestMethod -Uri "$taskUrl/api/meta" -TimeoutSec 3 -ErrorAction Stop }
            catch { $taskMeta = $null }
            if ($null -ne $taskMeta -and $taskMeta.build_id) {
                if ($taskMeta.source_changed -ne $false) { throw '服务启动后源码又发生变化，请等待文件写入结束后再次运行。' }
                if ($taskMeta.listen_host -ne $ListenAddress) { throw '服务监听地址与本次启动参数不一致，请检查启动日志。' }
                Write-Host ''
                Write-Host "重启成功：$taskUrl" -ForegroundColor Green
                Write-Host "监听地址：${ListenAddress}:$Port；局域网设备使用本机 IP 访问。"
                Write-Host "运行版本：$($taskMeta.build_id)；已加载磁盘最新代码。"
                Write-Host "服务 PID：$(($taskNewServices | ForEach-Object { $_.ProcessId }) -join ', ')。"
                Write-Host '服务在后台运行，关闭此窗口不会停止服务；浏览器按 Ctrl + F5 刷新。'
                Write-Host "日志目录：$taskLogDirectory"
                exit 0
            }
        }
        $taskStarted.Refresh()
        if ($taskStarted.HasExited -and $taskNewServices.Count -eq 0) { throw "服务进程提前退出。错误日志：$taskErrorLog" }
        Start-Sleep -Milliseconds 500
    }
    throw "启动超时。请查看错误日志：$taskErrorLog"
}
catch {
    Write-Host "重启未完成：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
finally {
    if ($taskLocked -and $null -ne $taskMutex) { $taskMutex.ReleaseMutex() }
    if ($null -ne $taskMutex) { $taskMutex.Dispose() }
}
