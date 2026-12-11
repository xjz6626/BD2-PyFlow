param([string]$Output = 'local-validation/2026-11-17/event-daily/source')
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$assembly = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load($assembly)
$names = @('EventBattleUI', 'BattleSkipPopupUI', 'PackEventBattleTable', 'PackEventBattleGroupTable', 'PackEventHubTable')
New-Item -ItemType Directory -Path $Output -Force | Out-Null
$records = foreach ($type in $module.GetTypes()) {
    if ($type.Name.String -notin $names) { continue }
    $token = '0x' + $type.MDToken.ToString()
    $path = Join-Path $Output ($type.Name.String + '.cs')
    & 'D:\dnSpy-net-win64\dnSpy.Console.exe' --no-color --show-all --no-async --md $token $assembly | Set-Content -LiteralPath $path -Encoding utf8
    if ($LASTEXITCODE -ne 0) { throw 'Source export failed' }
    [pscustomobject]@{ name=$type.FullName; token=$token; path=$path }
}
$methodTokens = @('0x06019140','0x060191EC','0x060195D6')
foreach ($token in $methodTokens) {
    $path = Join-Path $Output ($token + '.cs')
    & 'D:\dnSpy-net-win64\dnSpy.Console.exe' --no-color --show-all --no-async --md $token $assembly | Set-Content -LiteralPath $path -Encoding utf8
    if ($LASTEXITCODE -ne 0) { throw 'Method export failed' }
}
$ui = $module.GetTypes() | Where-Object {$_.Name.String -eq 'EventBattleUI'}
$kind = ($ui.Methods | Where-Object {$_.Name.String -eq 'InitEventBattleData'}).MethodSig.Params[0].TypeDefOrRef
$enum = foreach ($field in $kind.Fields) { if ($field.HasConstant) { [pscustomobject]@{name=$field.Name.String; value=$field.Constant.Value} } }
@{assembly_sha256=(Get-FileHash -LiteralPath $assembly -Algorithm SHA256).Hash.ToLower(); types=@($records); methods=$methodTokens; hub_content_kind=@($enum)} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $Output 'index.json') -Encoding utf8
$records | Format-Table -AutoSize
