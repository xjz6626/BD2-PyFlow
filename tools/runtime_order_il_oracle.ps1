param([switch]$Build, [string]$OutputDirectory = 'local-validation/2026-11-16/arena-complete')
$ErrorActionPreference = 'Stop'
$installed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$oracle = "$OutputDirectory/runtime-order-il-oracle.dll"
if ($Build) {
    Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
    $module = [dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path 'local-validation/2026-11-16/arena-complete/complete-targeting-il-oracle.dll').Path)
    $original = [dnlib.DotNet.ModuleDefMD]::Load($installed)
    $op = [dnlib.DotNet.Emit.OpCodes]
    function I($opcode, $operand = $null) {
        if ($null -eq $operand) { return [dnlib.DotNet.Emit.Instruction]::Create($opcode) }
        return [dnlib.DotNet.Emit.Instruction]::Create($opcode, $operand)
    }
    function Body($method, $instructions) {
        $method.Body = [dnlib.DotNet.Emit.CilBody]::new()
        foreach ($instruction in $instructions) { $method.Body.Instructions.Add($instruction) }
    }
    function Field($type, [string]$name, $signature, [bool]$static = $false) {
        $attributes = [dnlib.DotNet.FieldAttributes]::Public
        if ($static) { $attributes = $attributes -bor [dnlib.DotNet.FieldAttributes]::Static }
        $field = [dnlib.DotNet.FieldDefUser]::new($name, [dnlib.DotNet.FieldSig]::new($signature), $attributes)
        $type.Fields.Add($field)
        return $field
    }
    function GetterField($method, [string]$name) {
        $field = Field $method.DeclaringType $name $method.MethodSig.RetType $method.IsStatic
        if ($method.IsStatic) { Body $method @((I $op::Ldsfld $field),(I $op::Ret)) }
        else { Body $method @((I $op::Ldarg_0),(I $op::Ldfld $field),(I $op::Ret)) }
        return $field
    }
    $prefixChecks = @{}
    function Retain-Prefix([uint32]$token, [uint32]$last) {
        $method = $module.ResolveToken($token)
        $kept = @($method.Body.Instructions | Where-Object Offset -le $last)
        $source = @($original.ResolveToken($token).Body.Instructions | Where-Object Offset -le $last)
        $same = (($kept | ForEach-Object ToString) -join "`n") -ceq (($source | ForEach-Object ToString) -join "`n")
        if (!$same) { throw ('Original prefix differs: 0x{0:X8}' -f $token) }
        $prefixChecks[('0x{0:X8}' -f $token)] = @{start='0x0000';last=('0x{0:X4}' -f $last);instructions=$kept.Count;unchanged=$same}
        $locals = @($method.Body.Variables)
        $maxStack = $method.Body.MaxStack
        Body $method @($kept + (I $op::Ret))
        foreach ($local in $locals) { $null = $method.Body.Variables.Add($local) }
        $method.Body.InitLocals = $true
        $method.Body.MaxStack = $maxStack
        $method.Body.KeepOldMaxStack = $true
    }
    # Keep every original cancellation instruction through reservation assignment.
    # Only the following logging, status icons, aura UI, and card refresh are omitted.
    Retain-Prefix 0x06000E68 0x004A
    # Keep the subtype2 dispatch, creator record, skip flag, and recipient shift.
    # Only the following wounded-action display/UI bookkeeping is omitted.
    Retain-Prefix 0x06001450 0x0056
    $unitType = $module.ResolveToken([uint32]0x06000D29).DeclaringType
    $costGetter = $module.ResolveToken([uint32]0x06000E64)
    $null = GetterField $costGetter 'OfflineLiveCost'
    $instance = $module.ResolveToken([uint32]0x060005E2)
    $managerField = GetterField $instance 'OfflineInstance'
    $manager = $instance.DeclaringType
    $cctor = $manager.FindStaticConstructor()
    if ($cctor) { Body $cctor @((I $op::Ret)) }
    Body ($module.ResolveToken([uint32]0x060006BA)) @((I $op::Ldc_I4_0),(I $op::Ret))
    $bubble = @($module.ResolveToken([uint32]0x06000E68).Body.Instructions | Where-Object {
        $_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.Name -eq 'SetSkillBubble'
    })[0].Operand
    $refund = Field $manager 'OfflineRefund' $module.CorLibTypes.Int32 $true
    $calls = Field $manager 'OfflineRefundCalls' $module.CorLibTypes.Int32 $true
    $observedRemaining = Field $manager 'OfflineRemainingAtRefund' $module.CorLibTypes.Int32 $true
    $observedUnit = Field $manager 'OfflineRefundUnit' ([dnlib.DotNet.ClassSig]::new($unitType)) $true
    Body $bubble @((I $op::Ldarg_2),(I $op::Stsfld $refund),
        (I $op::Ldsfld $calls),(I $op::Ldc_I4_1),(I $op::Add),(I $op::Stsfld $calls),
        (I $op::Ldsfld $observedUnit),(I $op::Call ($module.ResolveToken([uint32]0x06000DF8))),
        (I $op::Stsfld $observedRemaining),(I $op::Ret))
    # EAB is the explicitly injected external boundary: record a fixed current
    # turn through the client's unchanged EAC history setter. 1450 remains IL.
    $recordTurn = Field $unitType 'OfflineRecordTurn' $module.CorLibTypes.Int32 $true
    Body ($module.ResolveToken([uint32]0x06000EAB)) @((I $op::Ldarg_0),
        (I $op::Ldarg_0),(I $op::Call ($module.ResolveToken([uint32]0x06000D73))),
        (I $op::Ldsfld $recordTurn),(I $op::Ldc_I4_1),
        (I $op::Call ($module.ResolveToken([uint32]0x06000EAC))),(I $op::Ret))
    $baseExecute = @($module.ResolveToken([uint32]0x06001450).Body.Instructions | Where-Object Offset -eq 0x0009)[0].Operand
    $baseCalls = Field $baseExecute.DeclaringType 'OfflineBaseExecuteCalls' $module.CorLibTypes.Int32 $true
    Body $baseExecute @((I $op::Ldsfld $baseCalls),(I $op::Ldc_I4_1),(I $op::Add),(I $op::Stsfld $baseCalls),(I $op::Ret))
    $checks = @{}
    foreach ($token in @(0x06000E8C,0x06000F17,0x06000EAC,0x06000DED,0x06001453)) {
        $method = $module.ResolveToken([uint32]$token)
        if ($null -eq $method) { throw ('Missing native helper 0x{0:X8}' -f $token) }
        $a = ($method.Body.Instructions | ForEach-Object ToString) -join "`n"
        $b = ($original.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object ToString) -join "`n"
        $checks[('0x{0:X8}' -f $token)] = $a -ceq $b
        if ($a -cne $b) { throw ('Native helper differs: 0x{0:X8}' -f $token) }
    }
    $module.Assembly.Name = 'BD2OfflineRuntimeOrderOracle'
    # The upstream oracle intentionally isolates 109D's geometry window; retain
    # its original max-stack declaration when serializing this derivative copy.
    $module.ResolveToken([uint32]0x0600109D).Body.KeepOldMaxStack = $true
    $options = [dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
    $options.MetadataOptions.Flags = [dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $module.Write($oracle, $options)
    @{kind='Original business-prefix IL with explicit dependency injection; installed DLL untouched';
        installed_sha256=(Get-FileHash $installed -Algorithm SHA256).Hash;
        original_prefixes=$prefixChecks;unchanged_helpers=$checks;
        injected_boundaries=@('E64 live cost getter','BattlePlayManager Instance / IsTotalWar=false / SetSkillBubble capture',
            'EAB fixed turn through unchanged EAC','base execute delegation counter');game_requests=0} |
        ConvertTo-Json -Depth 7 | Set-Content "$OutputDirectory/runtime-order-il-source-index.json" -Encoding utf8
    Write-Output 'Built original cancellation and cooldown business-prefix IL oracle'
    return
}
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class RuntimeOrderResolver {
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
[RuntimeOrderResolver]::DirectoryPath = Split-Path $installed -Parent
[RuntimeOrderResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path $oracle).Path)
$module = $assembly.ManifestModule
$aliases = Get-Content 'local-validation/2026-11-15/battle-engine/aliases.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$flags = [Reflection.BindingFlags]'Instance,Public,NonPublic'
$static = [Reflection.BindingFlags]'Static,Public,NonPublic'
$unitType = $module.ResolveMethod(0x06000D29).DeclaringType
$parentType = $module.ResolveMethod(0x06001352).DeclaringType
$coolType = $module.ResolveMethod(0x06001450).DeclaringType
$managerType = $module.ResolveMethod(0x060005E2).DeclaringType
$effectField = $unitType.GetField($aliases.s_d7c5b6d6,$flags)
$historyField = $unitType.GetField($aliases.s_eba34e50,$flags)
$peakField = $unitType.GetField($aliases.s_1cacc591,$flags)
$rowField = $parentType.GetField('OfflineBuffRow',$flags)
$rowType = $module.ResolveMethod(0x06001352).ReturnType
function New-Unit([int]$reserve = 0) {
    $unit = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($unitType)
    $effectField.SetValue($unit,[Activator]::CreateInstance($effectField.FieldType))
    $historyField.SetValue($unit,[Activator]::CreateInstance($historyField.FieldType))
    $peakField.SetValue($unit,[Activator]::CreateInstance($peakField.FieldType))
    $module.ResolveMethod(0x06000D74).Invoke($unit,[object[]]@(1)) | Out-Null
    $module.ResolveMethod(0x06000DF5).Invoke($unit,[object[]]@($reserve)) | Out-Null
    return ,$unit
}
function Get-UnitHistory($unit) {
    $result = @{}
    foreach ($entry in $historyField.GetValue($unit).GetEnumerator()) { $result[[string]$entry.Key] = $entry.Value }
    return $result
}
$managerType.GetField('OfflineInstance',$static).SetValue($null,[Runtime.Serialization.FormatterServices]::GetUninitializedObject($managerType))
$unitType.GetField('OfflineRecordTurn',$static).SetValue($null,10)
$cancelRows = [Collections.Generic.List[object]]::new()
foreach ($reserve in @(0,201)) { foreach ($cost in @(0,3,8)) { foreach ($remaining in @(0,4,14)) {
    $unit = New-Unit $reserve
    $unitType.GetField('OfflineLiveCost',$flags).SetValue($unit,$cost)
    $module.ResolveMethod(0x06000DF9).Invoke($unit,[object[]]@($remaining)) | Out-Null
    $managerType.GetField('OfflineRefundUnit',$static).SetValue($null,$unit)
    foreach ($field in @('OfflineRefund','OfflineRefundCalls','OfflineRemainingAtRefund')) { $managerType.GetField($field,$static).SetValue($null,-99) }
    $managerType.GetField('OfflineRefundCalls',$static).SetValue($null,0)
    $module.ResolveMethod(0x06000E68).Invoke($unit,[object[]]@(0,$true)) | Out-Null
    $cancelRows.Add(@{reserve=$reserve;cost=$cost;remaining=$remaining;
        current=$module.ResolveMethod(0x06000D73).Invoke($unit,@());
        after_reserve=$module.ResolveMethod(0x06000DF4).Invoke($unit,@());
        after_remaining=$module.ResolveMethod(0x06000DF8).Invoke($unit,@());
        calls=$managerType.GetField('OfflineRefundCalls',$static).GetValue($null);
        refund=$managerType.GetField('OfflineRefund',$static).GetValue($null);
        remaining_at_refund=$managerType.GetField('OfflineRemainingAtRefund',$static).GetValue($null)})
} } }
$coolRows = [Collections.Generic.List[object]]::new()
foreach ($subtype in @(0,1,2,10,11)) { foreach ($value in @(-2,0,3)) { foreach ($count in @(0,1,3)) {
foreach ($reserved in @($false,$true)) { foreach ($self in @($false,$true)) {
    $actor = New-Unit $(if ($reserved) {1} else {0})
    $target = if ($self) {$actor} else {New-Unit}
    $historyField.GetValue($actor)[1] = 5
    if (!$self) { $historyField.GetValue($target)[1] = 7 }
    $historyField.GetValue($target)[2] = 4
    $peakField.GetValue($target)[1] = 3
    $module.ResolveMethod(0x06000D39).Invoke($target,[object[]]@($count)) | Out-Null
    $row = [Activator]::CreateInstance($rowType)
    $row.Id=1; $row.ClassType='CoolTimeChange'; $row.SubType=$subtype; $row.BuffValue=$value
    $buff = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($coolType)
    $rowField.SetValue($buff,$row)
    $parentType.GetField($aliases.s_08c5d9d7,$flags).SetValue($buff,$actor)
    $parentType.GetField($aliases.s_6dea6b85,$flags).SetValue($buff,$target)
    $parentType.GetField($aliases.s_44850605,$flags).SetValue($buff,1)
    $module.ResolveMethod(0x0600133C).Invoke($buff,[object[]]@([double]1)) | Out-Null
    $parentType.GetField('OfflineBaseExecuteCalls',$static).SetValue($null,0)
    $module.ResolveMethod(0x06001450).Invoke($buff,@()) | Out-Null
    $coolRows.Add(@{subtype=$subtype;value=$value;count=$count;reserved=$reserved;self=$self;
        actor_history=(Get-UnitHistory $actor);target_history=(Get-UnitHistory $target);
        skip_final=$unitType.GetField($aliases.s_1b43c52c,$flags).GetValue($actor);
        base_calls=$parentType.GetField('OfflineBaseExecuteCalls',$static).GetValue($null)})
} } } } }
@{kind='Original E68 and1450 business-prefix IL, native cooldown helper IL, explicit external boundaries';
    cancellation=$cancelRows.ToArray();cooldown=$coolRows.ToArray();game_requests=0} |
    ConvertTo-Json -Depth 8 | Set-Content "$OutputDirectory/runtime-order-il-output.json" -Encoding utf8
Write-Output "Exported $($cancelRows.Count) cancellation and $($coolRows.Count) cooldown original-IL cases"
