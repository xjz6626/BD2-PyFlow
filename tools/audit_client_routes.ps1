param([string]$Output = 'local-validation/2026-11-15/client-audit/il-index.json')
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$assembly = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load($assembly)
$records = [Collections.Generic.List[object]]::new()
foreach ($type in $module.GetTypes()) {
    if ($type.Namespace -like 'Proto*') { continue }
    foreach ($method in $type.Methods) {
        if (-not $method.HasBody) { continue }
        $calls = @($method.Body.Instructions | Where-Object { $_.Operand -is [dnlib.DotNet.IMethod] } | ForEach-Object { $_.Operand.FullName } | Select-Object -Unique)
        $strings = @($method.Body.Instructions | Where-Object { $_.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Ldstr } | ForEach-Object { [string]$_.Operand })
        if (($calls -match 'Proto.Net..*Request|Network.*::|Http.*::|UnityWebRequest::') -or ($strings -match '^/|https?://')) {
            $records.Add([pscustomobject]@{type=$type.FullName;method=$method.Name.String;token=('0x{0:X8}' -f $method.MDToken.Raw);calls=$calls;strings=$strings})
        }
    }
}
@{sha256=(Get-FileHash -LiteralPath $assembly -Algorithm SHA256).Hash;methods=$records.ToArray()} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $Output -Encoding utf8
Write-Output "Indexed $($records.Count) methods"
