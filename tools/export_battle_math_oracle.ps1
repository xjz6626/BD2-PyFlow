param([string]$Oracle = 'local-validation/2026-11-15/battle-engine/math-oracle.dll', [string]$Output = 'local-validation/2026-11-15/battle-engine/math-oracle.json', [ValidateSet('math','base-stats','equipment')][string]$Mode = 'math')
$ErrorActionPreference = 'Stop'
$managed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class OfflineBattleAssemblyResolver {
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
[OfflineBattleAssemblyResolver]::DirectoryPath = $managed
[OfflineBattleAssemblyResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $Oracle).Path)
if ($Mode -eq 'equipment') {
    $method = $assembly.ManifestModule.ResolveMethod(0x060031F0).DeclaringType.GetMethod('OfflineEquipmentOption')
    $optionType = $method.GetParameters()[0].ParameterType
    $tableType = $method.GetParameters()[5].ParameterType
    $parser = $tableType.GetProperty('Parser').GetValue($null)
    $parseTable = $parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]]))
    $inputs = Get-Content -LiteralPath 'local-validation/2026-11-15/battle-engine/equipment-input.json' -Raw | ConvertFrom-Json
    $rows = [Collections.Generic.List[object]]::new()
    foreach ($case in $inputs) {
        $option = [Activator]::CreateInstance($optionType)
        $option.Id = [int]$case.id
        $option.GroupId = [int]$case.group_id
        $table = $parseTable.Invoke($parser,(,[Convert]::FromBase64String($case.table_pb)))
        $value = $method.Invoke($null,[object[]]@($option,[int]$case.level,[int]$case.ranks[0],[int]$case.ranks[1],[int]$case.ranks[2],$table))
        $rows.Add(@{group_id=$case.group_id;id=$case.id;level=$case.level;ranks=$case.ranks;result=$value.ToString('R',[Globalization.CultureInfo]::InvariantCulture)})
    }
    @{oracle='copied original equipment option IL; only table lookup replaced by explicit protobuf argument';cases=$rows.ToArray()} | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $Output -Encoding utf8
    Write-Output "Exported $($rows.Count) equipment option cases"
    return
}
if ($Mode -eq 'base-stats') {
    $method = $assembly.ManifestModule.ResolveMethod(0x06002F8B)
    $enumType = $method.GetParameters()[0].ParameterType
    $charType = $method.GetParameters()[1].ParameterType
    $levelType = $method.GetParameters()[2].ParameterType
    $charParser = $charType.GetProperty('Parser').GetValue($null)
    $levelParser = $levelType.GetProperty('Parser').GetValue($null)
    $parseChar = $charParser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]]))
    $parseLevel = $levelParser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]]))
    $inputs = Get-Content -LiteralPath 'local-validation/2026-11-15/battle-engine/base-stat-input.json' -Raw | ConvertFrom-Json
    $rows = [Collections.Generic.List[object]]::new()
    foreach ($case in $inputs) {
        $character = $parseChar.Invoke($charParser,(,[Convert]::FromBase64String($case.character_pb)))
        $level = $parseLevel.Invoke($levelParser,(,[Convert]::FromBase64String($case.level_pb)))
        $results = @()
        foreach ($stat in 1..9) {
            $value = $method.Invoke($null,[object[]]@([Enum]::ToObject($enumType,$stat),$character,$level))
            $results += $value.ToString('R',[Globalization.CultureInfo]::InvariantCulture)
        }
        $rows.Add(@{character_id=$case.character_id;level=$case.level;results=$results})
    }
    @{oracle='original base-stat method IL with explicit original table protobufs; unused database static initializer omitted';cases=$rows.ToArray()} | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $Output -Encoding utf8
    Write-Output "Exported $($rows.Count) base-attribute profiles"
    return
}
$method = $assembly.ManifestModule.ResolveMethod(0x06019C31)
$values = @([double]0,[double]::NaN,[double]0.1,[double]-0.1,[double]1.99999999999999,[double]-1.99999999999999,[double]2.675,[double]123.455,[double]99999999.9999999,[double]1.0000000000000002,[double]1e-29)
$random = [Random]::new(231115)
for ($i=0; $i -lt 1000; $i++) { $values += ($random.NextDouble()-0.5)*[Math]::Pow(10,$random.Next(-8,15)) }
$rows = [Collections.Generic.List[object]]::new()
foreach ($value in $values) {
    foreach ($digits in 0..6) {
        try {
            $result = $method.Invoke($null,[object[]]@($value,[int]$digits))
            $rows.Add(@{value=$value.ToString('R',[Globalization.CultureInfo]::InvariantCulture);digits=$digits;result=$result.ToString('R',[Globalization.CultureInfo]::InvariantCulture)})
        } catch {
            $rows.Add(@{value=$value.ToString('R');digits=$digits;exception=$_.Exception.InnerException.GetType().Name})
        }
    }
}
@{oracle='original round-method IL + original decimal array initialization; unrelated Unity-path initializer omitted';cases=$rows.ToArray()} | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $Output -Encoding utf8
Write-Output "Exported $($rows.Count) original-IL numeric cases"
