param([string]$Output = 'local-validation/2026-11-16/webui-logic-replan/wallet-dispatch')
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Path $Output -Force | Out-Null
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$dll = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load($dll)
function Alias([string]$Value) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Value)
    return 's_' + [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).Substring(0,8).ToLowerInvariant()
}
$wanted = @('s_bc7b68c2','s_3691a62b')
$types = @()
$callers = [Collections.Generic.List[object]]::new()
$stateCallers = [Collections.Generic.List[object]]::new()
$targetTokens = @(0x06019385,0x0601A87D,0x06019383,0x06019384)
foreach($type in $module.GetTypes()) {
    $alias = Alias $type.Name.String
    if($alias -in $wanted -or $type.Name.String -eq 'TalentSkillManager') {
        $types += [pscustomobject]@{alias=$alias; token=('0x{0:X8}' -f $type.MDToken.Raw); fields=@($type.Fields | ForEach-Object {[pscustomobject]@{name=$_.Name.String;token=('0x{0:X8}' -f $_.MDToken.Raw);type=$_.FieldSig.Type.FullName}}); methods=@($type.Methods | ForEach-Object { [pscustomobject]@{alias=(Alias $_.Name.String);name=$_.Name.String;token=('0x{0:X8}' -f $_.MDToken.Raw);signature=$_.MethodSig.ToString()} })}
    }
    if($type.FullName.StartsWith('Proto.')) {continue}
    foreach($method in $type.Methods) {
        if(-not $method.HasBody) {continue}
        $calls=@($method.Body.Instructions | Where-Object { $_.Operand -is [dnlib.DotNet.IMethod] -and ($_.Operand.FullName -match 'Proto.Net.UserDBInfo::(get|set)_Catalyst' -or $_.Operand.FullName -match 'UserDBInfo.*get_Parser') } | ForEach-Object { $_.Operand.FullName })
        if($calls.Count) {$callers.Add([pscustomobject]@{type=$type.FullName;token=('0x{0:X8}' -f $method.MDToken.Raw);method=$method.Name.String;calls=$calls})}
        $instructions=$method.Body.Instructions
        for($i=0;$i -lt $instructions.Count;$i++) {
            $operand=$instructions[$i].Operand
            $target=$null
            if($operand -is [dnlib.DotNet.MethodDef] -and $operand.MDToken.Raw -in $targetTokens){$target='0x{0:X8}' -f $operand.MDToken.Raw}
            if($operand -is [dnlib.DotNet.IField] -and $operand.Name.String -eq 'ὣὧὭὯὢὦὬὫὬὠὬ'){$target='dispatch_excluded_prefabs'}
            if($target){$stateCallers.Add([pscustomobject]@{type=$type.FullName;token=('0x{0:X8}' -f $method.MDToken.Raw);target=$target;context=@($instructions[[Math]::Max(0,$i-10)..([Math]::Min($instructions.Count-1,$i+2))] | ForEach-Object {$_.ToString()})})}
        }
    }
}
[pscustomobject]@{assembly_sha256=(Get-FileHash -LiteralPath $dll -Algorithm SHA256).Hash;types=$types;wallet_callers=$callers.ToArray();state_callers=$stateCallers.ToArray()} | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath (Join-Path $Output 'client-index.private.json') -Encoding utf8
Write-Output ('Indexed types: {0}; catalyst callers: {1}' -f $types.Count,$callers.Count)
$callers | ForEach-Object { '{0} {1} {2}' -f $_.token,$_.type,($_.calls -join ' | ') }
