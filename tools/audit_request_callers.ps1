param([string]$Output = 'local-validation/2026-11-15/client-audit/caller-index.json')
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load('E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll')
$inventory = Get-Content -LiteralPath 'docs/interfaces/client-inventory.json' -Raw | ConvertFrom-Json
$targets = [Collections.Generic.HashSet[uint32]]::new()
foreach ($route in $inventory.interfaces) {
    foreach ($builder in $route.evidence) { [void]$targets.Add([Convert]::ToUInt32($builder.token.Substring(2), 16)) }
}
$callers = [Collections.Generic.List[object]]::new()
foreach ($type in $module.GetTypes()) {
    if ($type.FullName.StartsWith('Proto.') -or $type.FullName.StartsWith('Network.TCP.')) { continue }
    foreach ($method in $type.Methods) {
        if (-not $method.HasBody) { continue }
        foreach ($instruction in $method.Body.Instructions) {
            if ($instruction.Operand -isnot [dnlib.DotNet.IMethod]) { continue }
            $target = $instruction.Operand
            if ($target -isnot [dnlib.DotNet.MethodDef]) { continue }
            if ($targets.Contains($target.MDToken.Raw)) {
                $callers.Add([pscustomobject]@{builder_token=('0x{0:X8}' -f $target.MDToken.Raw);type=$type.FullName;method=$method.Name.String;token=('0x{0:X8}' -f $method.MDToken.Raw);il_offset=$instruction.Offset})
            }
        }
    }
}
$callers.ToArray() | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $Output -Encoding utf8
Write-Output "Indexed $($callers.Count) incoming call sites"
