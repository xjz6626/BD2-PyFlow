param([string]$OutputDirectory = 'local-validation/2026-11-16/arena-complete')
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class CompleteTargetingResolver {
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
[CompleteTargetingResolver]::DirectoryPath = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
[CompleteTargetingResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path "$OutputDirectory/complete-targeting-il-oracle.dll").Path)
$module = $assembly.ManifestModule
$aliases = Get-Content 'local-validation/2026-11-15/battle-engine/aliases.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$flags = [Reflection.BindingFlags]'Instance,Public,NonPublic'
$staticFlags = [Reflection.BindingFlags]'Static,Public,NonPublic'
$unitType = $module.ResolveMethod(0x06000D29).DeclaringType
$parent = $module.ResolveMethod(0x06001352).DeclaringType
$buffType = $module.ResolveMethod(0x06001352).ReturnType
$lookupType = $assembly.GetType($aliases.s_a9127e9a,$true)
$conditionField = $lookupType.GetField('OfflineConditionRow',$staticFlags)
$childField = $lookupType.GetField('OfflineChildRow',$staticFlags)
$conditionType = $conditionField.FieldType
$charField = $unitType.GetField('OfflineCharacterRow',$flags)
$costumeField = $unitType.GetField('OfflineCostumeRow',$flags)
$skillField = $unitType.GetField('OfflineSkillRow',$flags)
$effectField = $unitType.GetField($aliases.s_d7c5b6d6,$flags)
$rowField = $parent.GetField('OfflineBuffRow',$flags)
$attackField = $costumeField.FieldType.GetField($aliases.s_f188369d,$flags)
$buffParser = $buffType.GetProperty('Parser').GetValue($null)
$parseBuff = $buffParser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]]))
$conditionParser = $conditionType.GetProperty('Parser').GetValue($null)
$parseCondition = $conditionParser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]]))
function New-Unit([int]$position, [int]$sequence, [bool]$alive) {
    $unit = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($unitType)
    $module.ResolveMethod(0x06000D29).Invoke($unit,[object[]]@([int]$alive)) | Out-Null
    $module.ResolveMethod(0x06000D2B).Invoke($unit,[object[]]@($position)) | Out-Null
    $module.ResolveMethod(0x06000D2F).Invoke($unit,[object[]]@($sequence)) | Out-Null
    # Protected living units avoid irrelevant HP-table setup. IsDead itself is
    # unchanged: CharId=0 is still dead even with protection set.
    $module.ResolveMethod(0x06000D11).Invoke($unit,[object[]]@($true)) | Out-Null
    $effectField.SetValue($unit,[Activator]::CreateInstance($effectField.FieldType))
    $chainProperty = $unitType.GetProperty($aliases.s_837f1ce6,$flags)
    $chainProperty.SetValue($unit,[Activator]::CreateInstance($chainProperty.PropertyType))
    return ,$unit
}
function New-Buff($row) {
    $type = if ($row.ClassType -eq 'ChainBuff') {$assembly.GetType($aliases.s_b097f206,$true)} else {$parent}
    $buff = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
    $rowField.SetValue($buff,$row)
    $parent.GetField($aliases.s_4b436f61,$flags).SetValue($buff,[int]$row.Id)
    $parent.GetField($aliases.s_44850605,$flags).SetValue($buff,1)
    $module.ResolveMethod(0x0600133C).Invoke($buff,[object[]]@([double]1)) | Out-Null
    return ,$buff
}
function New-Grid {
    $listType = [Collections.Generic.List``1].MakeGenericType($unitType)
    return ,([Activator]::CreateInstance($listType))
}
$inputRows = Get-Content "$OutputDirectory/complete-targeting-il-input.json" -Raw | ConvertFrom-Json
$childField.SetValue($null,[Activator]::CreateInstance($buffType))
$conditionRows = [Collections.Generic.List[object]]::new()
$attacker = New-Unit 0 1 $true
foreach ($case in $inputRows.conditions) {
    $attacker = New-Unit 0 1 $true
    $row = $parseCondition.Invoke($conditionParser,(,[Convert]::FromBase64String($case.row_pb)))
    $conditionField.SetValue($null,$row)
    $target = New-Unit 0 1 $true
    $module.ResolveMethod(0x06000D29).Invoke($target,[object[]]@([int]$case.char_id)) | Out-Null
    $character = [Activator]::CreateInstance($charField.FieldType)
    $character.Element = [int]$case.element
    $charField.SetValue($target,$character)
    $costume = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($costumeField.FieldType)
    $attackField.SetValue($costume,[int]$case.attack_type)
    $costumeField.SetValue($target,$costume)
    $module.ResolveMethod(0x06000D74).Invoke($target,[object[]]@([int]$case.costume_id)) | Out-Null
    $unitType.GetField($aliases.s_e16faf68,$flags).SetValue($target,[int]$case.chain)
    $roleSetter = $module.ResolveMethod(0x06000D35)
    $role = switch ($case.role) { 'main' {2} 'sub' {1} default {0} }
    $roleSetter.Invoke($target,[object[]]@([Enum]::ToObject($roleSetter.GetParameters()[0].ParameterType,$role))) | Out-Null
    $effectList = $effectField.GetValue($target)
    foreach ($data in $case.effects) {
        $buffRow = $parseBuff.Invoke($buffParser,(,[Convert]::FromBase64String($data)))
        $buff = New-Buff $buffRow
        $effectList.Add($buff)
        if ($buffRow.ClassType -eq 'ChainBuff') {
            $unitType.GetProperty($aliases.s_837f1ce6,$flags).GetValue($target).Add($buff)
        }
    }
    foreach ($data in $case.attacker_effects) {
        $buffRow = $parseBuff.Invoke($buffParser,(,[Convert]::FromBase64String($data)))
        $buff = New-Buff $buffRow
        $unitType.GetProperty($aliases.s_837f1ce6,$flags).GetValue($attacker).Add($buff)
    }
    $call = [object[]]@($attacker,$target,$childField.GetValue($null),$false,[bool]$case.suppress_chain)
    $module.ResolveMethod(0x06001076).Invoke($null,$call) | Out-Null
    $conditionRows.Add(@{id=$case.id;matches=[bool]$call[3]})
}
$rangeRows = [Collections.Generic.List[object]]::new()
$grid = New-Grid
foreach ($position in 0..11) { $grid.Add((New-Unit $position ($position+1) $true)) }
$rangeMethod = $module.ResolveMethod(0x0600109D)
$mode = [Enum]::ToObject($rangeMethod.GetParameters()[0].ParameterType,0)
$teamSetter = $module.ResolveMethod(0x06000D4A)
foreach ($case in (Get-Content "$OutputDirectory/complete-targeting-source-vectors.json" -Raw | ConvertFrom-Json).cases) {
    $team = if ($case.red) {2} else {1}
    $teamSetter.Invoke($attacker,[object[]]@([Enum]::ToObject($teamSetter.GetParameters()[0].ParameterType,$team))) | Out-Null
    try {
        $targets = $rangeMethod.Invoke($null,[object[]]@($mode,$attacker,$grid,[int]$case.main,$false,$null,[int]$case.kind,[int]$case.count,$false))
        $indices = @($targets | ForEach-Object {$module.ResolveMethod(0x06000D2A).Invoke($_,@())})
        $rangeRows.Add(@{kind=$case.kind;main=$case.main;count=$case.count;red=$case.red;indices=$indices})
    } catch {
        $rangeRows.Add(@{kind=$case.kind;main=$case.main;count=$case.count;red=$case.red;exception=$_.Exception.InnerException.GetType().Name})
    }
}
$selectMethod = $module.ResolveMethod(0x060010A2)
$selectorRows = [Collections.Generic.List[object]]::new()
foreach ($case in $inputRows.selectors) {
    $grid = New-Grid
    $position = 0
    foreach ($entry in $case.units) {
        $unit = New-Unit $position ([int]$entry.sequence) ([bool]$entry.alive)
        foreach ($subtype in $entry.subtypes) {
            $row = [Activator]::CreateInstance($buffType)
            $row.ClassType = 'BuffParent'; $row.SubType = [int]$subtype
            $effectField.GetValue($unit).Add((New-Buff $row))
        }
        $grid.Add($unit); $position++
    }
    $skill = [Activator]::CreateInstance($skillField.FieldType)
    $skill.MainTargetType = [int]$case.main_target_type
    $skill.MainTargetValue = [int]$case.main_target_value
    $actor = $grid[[int]$case.actor_index]
    $skillField.SetValue($actor,$skill)
    $targetType = [Enum]::ToObject($selectMethod.GetParameters()[4].ParameterType,[int]$case.target_type)
    $main = $selectMethod.Invoke($null,[object[]]@($mode,$actor,$grid,[int]$case.column,$targetType,[int]$case.sequence_limit))
    $owner = $module.ResolveMethod(0x0600108A).Invoke($null,[object[]]@($grid,$actor))
    $selectorRows.Add(@{id=$case.id;main=$main;owner=$module.ResolveMethod(0x06000D2A).Invoke($owner,@())})
}
@{kind='Original client condition/selector IL and original range geometry IL; explicit offline design/context harness';
  conditions=$conditionRows.ToArray();ranges=$rangeRows.ToArray();selectors=$selectorRows.ToArray();game_requests=0} |
    ConvertTo-Json -Depth 9 | Set-Content -LiteralPath "$OutputDirectory/complete-targeting-il-output.json" -Encoding utf8
Write-Output "Exported $($conditionRows.Count) condition, $($rangeRows.Count) geometry, and $($selectorRows.Count) selector/owner original-IL cases"
