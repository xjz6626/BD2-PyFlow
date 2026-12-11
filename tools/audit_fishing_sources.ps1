param([string]$Output = 'local-validation/2026-11-19/fishing/source')
$ErrorActionPreference = 'Stop'
$assembly = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
New-Item -ItemType Directory -Path $Output -Force | Out-Null
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load($assembly)
$types = @($module.GetTypes())
$builders = foreach ($type in $types) {
    if ($type.FullName -match '^Proto\.') { continue }
    foreach ($method in $type.Methods) {
        if (-not $method.HasBody) { continue }
        foreach ($instruction in $method.Body.Instructions) {
            if ($instruction.OpCode.Name -eq 'newobj' -and $instruction.Operand.DeclaringType.Name.String -in @('FishingTrapInfoRequest','FishingTrapCumulativeRewardRequest')) {
                [pscustomobject]@{request=$instruction.Operand.DeclaringType.Name.String;token='0x'+$method.MDToken.ToString();method=$method.FullName}
            }
        }
    }
}
$selected = @($types | Where-Object {$_.Name.String -in @('AvatarFishTrapResultPopupUI','ManagementRewardPopupUI_FishingTrapSettlementInfoItem')})
foreach ($type in $selected) {
    & 'D:\dnSpy-net-win64\dnSpy.Console.exe' --no-color --show-all --no-async --md ('0x'+$type.MDToken.ToString()) $assembly | Set-Content -LiteralPath (Join-Path $Output ($type.Name.String+'.cs')) -Encoding utf8
    if ($LASTEXITCODE -ne 0) { throw 'Source export failed' }
}
foreach ($builder in $builders) {
    & 'D:\dnSpy-net-win64\dnSpy.Console.exe' --no-color --show-all --no-async --md $builder.token $assembly | Set-Content -LiteralPath (Join-Path $Output ($builder.request+'.cs')) -Encoding utf8
    if ($LASTEXITCODE -ne 0) { throw 'Builder export failed' }
}
$manager = $module.ResolveToken([uint32]::Parse(($builders | Where-Object {$_.request -eq 'FishingTrapCumulativeRewardRequest'}).token.Substring(2),[System.Globalization.NumberStyles]::HexNumber)).DeclaringType
& 'D:\dnSpy-net-win64\dnSpy.Console.exe' --no-color --show-all --no-async --md ('0x'+$manager.MDToken.ToString()) $assembly | Set-Content -LiteralPath (Join-Path $Output 'FishingManager.cs') -Encoding utf8
if ($LASTEXITCODE -ne 0) { throw 'Manager export failed' }
@{assembly_sha256=(Get-FileHash -LiteralPath $assembly -Algorithm SHA256).Hash.ToLower();builders=@($builders);types=@($selected | ForEach-Object {@{name=$_.FullName;token='0x'+$_.MDToken.ToString()}})} | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $Output 'index.json') -Encoding utf8
$builders | Format-Table request,token -AutoSize
