$ErrorActionPreference = 'Stop'
$base = 'local-validation/2026-11-16/webui-logic-replan/arena-engine'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$installed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$oraclePath = (Resolve-Path 'local-validation/2026-11-15/battle-engine/effect-oracle.dll').Path
$originalModule = [dnlib.DotNet.ModuleDefMD]::Load($installed)
$oracleModule = [dnlib.DotNet.ModuleDefMD]::Load($oraclePath)
$checks = @{}
foreach ($token in @(0x060013E2,0x060013E5,0x06000CE6,0x060013F8,0x06001403)) {
    $originalIL = ($originalModule.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object { $_.ToString() }) -join "`n"
    $oracleIL = ($oracleModule.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object { $_.ToString() }) -join "`n"
    $checks[('0x{0:X8}' -f $token)] = $originalIL -ceq $oracleIL
    if ($originalIL -cne $oracleIL) { throw ('Oracle method differs from installed IL: 0x{0:X8}' -f $token) }
}
@{installed_sha256=(Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash;
  oracle_sha256=(Get-FileHash -LiteralPath $oraclePath -Algorithm SHA256).Hash;
  unmodified_method_il=$checks; game_requests=0} | ConvertTo-Json -Depth 5 |
    Set-Content "$base/original-il-source-index.private.json" -Encoding utf8
# The pre-existing isolated DLL replaces only unrelated initialization and
# the design-row getter. DeathTime 13E2/13E5 and stat accumulator CE6 are original.
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class DeathTimeResolver {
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
[DeathTimeResolver]::DirectoryPath = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
[DeathTimeResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path 'local-validation/2026-11-15/battle-engine/effect-oracle.dll').Path)
$aliases = Get-Content 'local-validation/2026-11-15/battle-engine/aliases.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$module = $assembly.ManifestModule
$rowGetter = $module.ResolveMethod(0x06001352)
$parent = $rowGetter.DeclaringType
$type = $module.ResolveMethod(0x060013E5).DeclaringType
$unitType = $module.ResolveMethod(0x06000DE8).DeclaringType
$statType = $module.ResolveMethod(0x06000CE6).DeclaringType
$parser = $rowGetter.ReturnType.GetProperty('Parser').GetValue($null)
$parse = $parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]]))
$flags = [Reflection.BindingFlags]'Instance,Public,NonPublic'
$all = [Collections.Generic.List[object]]::new()
foreach ($case in (Get-Content "$base/death-time-input.private.json" -Raw | ConvertFrom-Json)) {
    $buff = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
    $unit = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($unitType)
    $additive = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($statType)
    $relative = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($statType)
    $module.ResolveMethod(0x06000DE8).Invoke($unit, [object[]]@($additive)) | Out-Null
    $module.ResolveMethod(0x06000DEA).Invoke($unit, [object[]]@($relative)) | Out-Null
    $parent.GetField('OfflineBuffRow',$flags).SetValue($buff,$parse.Invoke($parser,(,[Convert]::FromBase64String($case.row_pb))))
    $parent.GetField($aliases.s_6dea6b85,$flags).SetValue($buff,$unit)
    $parent.GetField($aliases.s_44850605,$flags).SetValue($buff,1)
    $parent.GetField($aliases.s_0cdfd96f,$flags).SetValue($buff,[int]$case.initial_elapsed)
    $module.ResolveMethod(0x0600133C).Invoke($buff,[object[]]@([double]1)) | Out-Null
    $steps = [Collections.Generic.List[object]]::new()
    foreach ($op in $case.operations) {
        if ($op -eq 'initial') {
            $module.ResolveMethod(0x060013E5).Invoke($buff,[object[]]@([int]$case.initial_level)) | Out-Null
        } else {
            $module.ResolveMethod(0x060013E2).Invoke($buff,@()) | Out-Null
        }
        $steps.Add(@{op=$op; elapsed=$module.ResolveMethod(0x06001344).Invoke($buff,@());
            attack=$module.ResolveMethod(0x06000CD3).Invoke($relative,@());
            magic=$module.ResolveMethod(0x06000CD5).Invoke($relative,@());
            defense=$module.ResolveMethod(0x06000CD7).Invoke($additive,@());
            magic_defense=$module.ResolveMethod(0x06000CD9).Invoke($additive,@())})
    }
    $all.Add(@{id=$case.id;value=$case.value;initial_level=$case.initial_level;
        initial_elapsed=$case.initial_elapsed;steps=$steps.ToArray()})
}
$shieldCases = [Collections.Generic.List[object]]::new()
$shieldType = $module.ResolveMethod(0x060013F8).DeclaringType
foreach ($energy in @(0,1,30,100)) {
    foreach ($damage in @(0,1,29,30,31,100,101)) {
        $shield = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($shieldType)
        $module.ResolveMethod(0x060013F0).Invoke($shield,[object[]]@([long]$energy)) | Out-Null
        $left = $module.ResolveMethod(0x060013F8).Invoke($shield,[object[]]@([long]$damage))
        $remaining = $module.ResolveMethod(0x060013EF).Invoke($shield,@())
        $shieldCases.Add(@{energy=$energy;damage=$damage;unabsorbed=$left;remaining=$remaining})
    }
}
# 1403's zero-value branch must return without accessing attacker, owner or RNG.
$counterType = $module.ResolveMethod(0x06001403).DeclaringType
$counter = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($counterType)
$counterRow = $parse.Invoke($parser,(,[Convert]::FromBase64String($case.row_pb)))
$counterRow.ClassType = 'WoundedAddBuff'; $counterRow.SubType = 0
$counterRow.BuffValue = 0; $counterRow.MagicValue = 0
$parent.GetField('OfflineBuffRow',$flags).SetValue($counter,$counterRow)
$module.ResolveMethod(0x06001403).Invoke($counter,[object[]]@($null)) | Out-Null
@{kind='Original client DeathTime 13E2/13E5 and stat accumulator CE6; design getter injected, initial level/parity explicit';
  cases=$all.ToArray();shield_cases=$shieldCases.ToArray();zero_counter_no_context=$true;game_requests=0} | ConvertTo-Json -Depth 9 | Set-Content "$base/death-time-output.private.json" -Encoding utf8
Write-Output "Exported original DeathTime IL for $($all.Count) vectors"
