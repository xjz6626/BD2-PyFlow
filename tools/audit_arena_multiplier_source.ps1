param([string]$Output = 'local-validation/2026-11-16/arena-complete/multiplier-source')
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Path $Output -Force | Out-Null
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$dll = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load($dll)
function Alias([string]$Value) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Value)
    return 's_' + [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).Substring(0,8).ToLowerInvariant()
}
$targets = @(0x06007B98,0x06007B99,0x06007BE3,0x06007BE4,0x0604D86C,0x0604D87C,0x0604D895)
$hits = [Collections.Generic.List[object]]::new()
$tableFields = [Collections.Generic.List[object]]::new()
foreach($type in $module.GetTypes()) {
    if ($type.Name.String -in @('BattleAutoSettingPopupUI','ChargeCostInfo') -or (Alias $type.Name.String) -in @('s_bc7b68c2','s_c7f92d42','s_392fc477','s_0b5b1a94')) {
        [pscustomobject]@{name=$type.FullName;alias=(Alias $type.Name.String);token=('0x{0:X8}' -f $type.MDToken.Raw);methods=@($type.Methods | ForEach-Object {[pscustomobject]@{name=$_.Name.String;alias=(Alias $_.Name.String);token=('0x{0:X8}' -f $_.MDToken.Raw);signature=$_.MethodSig.ToString()}});fields=@($type.Fields | ForEach-Object {[pscustomobject]@{name=$_.Name.String;token=('0x{0:X8}' -f $_.MDToken.Raw);value=if($_.Constant){$_.Constant.Value}else{$null}}})} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $Output ((Alias $type.Name.String)+'.metadata.private.json')) -Encoding utf8
    }
    foreach($field in $type.Fields) {
        if ($field.Name.String -match 'apBoostMaxCount|battleSkipWaitTurn|repeatBattleInterval') {
            $tableFields.Add([pscustomobject]@{type=$type.FullName;typeToken=('0x{0:X8}' -f $type.MDToken.Raw);name=$field.Name.String;fieldToken=('0x{0:X8}' -f $field.MDToken.Raw)})
        }
    }
    foreach($method in $type.Methods) {
        if(-not $method.HasBody) {continue}
        $instructions=$method.Body.Instructions
        for($i=0;$i -lt $instructions.Count;$i++) {
            $operand=$instructions[$i].Operand
            $matched=($operand -is [dnlib.DotNet.IMethod] -and $operand.MDToken.Raw -in $targets) -or ($operand -is [dnlib.DotNet.IField] -and $operand.Name.String -match 'apBoostMaxCount|battleSkipWaitTurn|repeatBattleInterval')
            if($matched) {
                $hits.Add([pscustomobject]@{type=$type.FullName;typeAlias=(Alias $type.Name.String);typeToken=('0x{0:X8}' -f $type.MDToken.Raw);methodAlias=(Alias $method.Name.String);methodToken=('0x{0:X8}' -f $method.MDToken.Raw);target=$operand.FullName;context=@($instructions[[Math]::Max(0,$i-12)..([Math]::Min($instructions.Count-1,$i+10))] | ForEach-Object {$_.ToString()})})
            }
        }
    }
}
[pscustomobject]@{tableFields=$tableFields.ToArray();hits=$hits.ToArray()} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $Output 'callers.private.json') -Encoding utf8
$hits | ForEach-Object { '{0} {1} {2} => {3}' -f $_.methodToken,$_.type,$_.methodAlias,$_.target }
