param([string]$Output = 'local-validation/2026-11-16/arena-complete/graphs/dormant-class-constructors.json')
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$path = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load($path)
$wanted = @{ 0x060013E7 = 'ChangeChar'; 0x060013E9 = 'ElementBuff' }
$references = [System.Collections.Generic.List[object]]::new()
foreach ($type in $module.GetTypes()) {
    foreach ($method in $type.Methods) {
        if (-not $method.HasBody) { continue }
        foreach ($instruction in $method.Body.Instructions) {
            if ($instruction.OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Newobj) { continue }
            if ($instruction.Operand -isnot [dnlib.DotNet.IMethod]) { continue }
            $token = [int]$instruction.Operand.MDToken.Raw
            if ($wanted.ContainsKey($token)) {
                $references.Add(@{ class = $wanted[$token]; constructor = ('0x{0:X8}' -f $token)
                    caller = ('0x{0:X8}' -f $method.MDToken.Raw); method = $method.FullName
                    offset = [int]$instruction.Offset })
            }
        }
    }
}
$report = @{ kind = 'Read-only original DLL constructor references'; modified_installed_dll = $false
    client_sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
    references = @($references.ToArray()) }
$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $Output -Encoding utf8
$report | ConvertTo-Json -Depth 6
$module.Dispose()
