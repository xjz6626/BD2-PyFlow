param([string]$Output = 'local-validation/2026-11-16/event-adaptation/source-builders.private.json')
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load('E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll')
$names = @('GachaLogRequest','PackEventStoryClearRequest','EventRewardRequest','CashShopBuyRequest','CashShopPurchaseCountInfoRequest','MiniGameBingoPlayRequest','MiniPuzzleInfoRequest','MiniPuzzleOpenRequest','MiniPuzzleAllOpenRequest','MiniPuzzleRenewRequest','CafeteriaRegularCostumeNoteAllRewardRequest')
$found = foreach ($type in $module.GetTypes()) {
    if ($type.FullName -match '^Proto\.') { continue }
    foreach ($method in $type.Methods) {
        if (-not $method.HasBody) { continue }
        foreach ($instruction in $method.Body.Instructions) {
            if ($instruction.OpCode.Name -eq 'newobj' -and $instruction.Operand.DeclaringType.Name.String -in $names) {
                [pscustomobject]@{ request = $instruction.Operand.DeclaringType.Name.String; token = '0x' + $method.MDToken.ToString(); type_token = '0x' + $type.MDToken.ToString(); method = $method.FullName }
            }
        }
    }
}
$found | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $Output -Encoding utf8
$found | Select-Object request,token,type_token | Format-Table
