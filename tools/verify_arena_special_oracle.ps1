$ErrorActionPreference = 'Stop'
$base = 'local-validation/2026-11-16/arena-complete/special'
New-Item -ItemType Directory -Path $base -Force | Out-Null
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$installed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$oracle = (Resolve-Path 'local-validation/2026-11-15/battle-engine/math-oracle.dll').Path
$originalModule = [dnlib.DotNet.ModuleDefMD]::Load($installed)
$oracleModule = [dnlib.DotNet.ModuleDefMD]::Load($oracle)
$checks = @{}
foreach ($token in @(0x060010A9, 0x060010AA, 0x0600103D, 0x0600103E, 0x0600103F)) {
    $originalIL = ($originalModule.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object { $_.ToString() }) -join "`n"
    $oracleIL = ($oracleModule.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object { $_.ToString() }) -join "`n"
    $checks[('0x{0:X8}' -f $token)] = $originalIL -ceq $oracleIL
    if ($originalIL -cne $oracleIL) { throw ('Geometry method differs from installed IL: 0x{0:X8}' -f $token) }
}
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class SpecialEffectResolver {
    public static string DirectoryPath;
    public static void Register() { AppDomain.CurrentDomain.AssemblyResolve += Resolve; }
    private static Assembly Resolve(object sender, ResolveEventArgs e) {
        var name = new AssemblyName(e.Name).Name;
        if (name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) return null;
        if (name.StartsWith("System.") || name.StartsWith("Microsoft.")) return null;
        var path = Path.Combine(DirectoryPath, name + ".dll");
        return File.Exists(path) ? Assembly.LoadFrom(path) : null;
    }
}
'@
[SpecialEffectResolver]::DirectoryPath = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
[SpecialEffectResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom($oracle)
$move = $assembly.ManifestModule.ResolveMethod(0x060010A9)
$valid = $assembly.ManifestModule.ResolveMethod(0x060010AA)
$mode = [Enum]::Parse($valid.GetParameters()[4].ParameterType, 'Pvp')
$cases = [Collections.Generic.List[object]]::new()
foreach ($start in 0..11) {
    foreach ($direction in 1..8) {
        foreach ($distance in 0..4) {
            $destination = $move.Invoke($null, [object[]]@([int]$start, [int]$direction, [int]$distance, [int]3))
            $isValid = $valid.Invoke($null, [object[]]@([int]$start, [int]$destination, [int]$direction, [int]$distance, $mode))
            $cases.Add(@{start=$start;direction=$direction;distance=$distance;destination=$destination;valid=$isValid})
        }
    }
}
$result = @{kind='unmodified original client geometry IL';unmodified_method_il=$checks;cases=$cases.ToArray();game_requests_sent=0}
$result | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath 'backend/tests/fixtures/special-geometry-vectors.json' -Encoding utf8
@{installed_sha256=(Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash;
  oracle_sha256=(Get-FileHash -LiteralPath $oracle -Algorithm SHA256).Hash;
  unmodified_method_il=$checks;case_count=$cases.Count;game_requests_sent=0} |
    ConvertTo-Json -Depth 5 | Set-Content -LiteralPath "$base/geometry-original-il-proof.json" -Encoding utf8
Write-Output "Exported $($cases.Count) original client geometry IL vectors"
