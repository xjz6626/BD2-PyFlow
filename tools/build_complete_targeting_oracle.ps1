param([string]$OutputDirectory = 'local-validation/2026-11-16/arena-complete')
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$installed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path 'local-validation/2026-11-15/battle-engine/effect-oracle.dll').Path)
$original = [dnlib.DotNet.ModuleDefMD]::Load($installed)
function New-FieldGetter($method, [string]$name, [bool]$static) {
    $attributes = [dnlib.DotNet.FieldAttributes]::Public
    if ($static) { $attributes = $attributes -bor [dnlib.DotNet.FieldAttributes]::Static }
    $field = [dnlib.DotNet.FieldDefUser]::new($name, [dnlib.DotNet.FieldSig]::new($method.MethodSig.RetType), $attributes)
    $method.DeclaringType.Fields.Add($field)
    $method.Body = [dnlib.DotNet.Emit.CilBody]::new()
    if (!$static) { $method.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldarg_0)) }
    $op = if ($static) { [dnlib.DotNet.Emit.OpCodes]::Ldsfld } else { [dnlib.DotNet.Emit.OpCodes]::Ldfld }
    $method.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op,$field))
    $method.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
    $ctor = $method.DeclaringType.FindStaticConstructor()
    if ($ctor) {
        $ctor.Body = [dnlib.DotNet.Emit.CilBody]::new()
        $ctor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
    }
}
$condition = $module.ResolveToken([uint32]0x06001076)
$conditionLookup = @($condition.Body.Instructions | Where-Object {
    $_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.MethodSig.RetType.FullName -eq 'Proto.Design.common.BuffConditionTable'
})[0].Operand
New-FieldGetter $conditionLookup 'OfflineConditionRow' $true
$childLookup = @($condition.Body.Instructions | Where-Object {
    $_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.MethodSig.RetType.FullName -eq 'Proto.Design.common.BuffTable'
})[-1].Operand
New-FieldGetter $childLookup 'OfflineChildRow' $true
New-FieldGetter ($module.ResolveToken([uint32]0x06000D4E)) 'OfflineCharacterRow' $false
New-FieldGetter ($module.ResolveToken([uint32]0x06000D89)) 'OfflineCostumeRow' $false
$select = $module.ResolveToken([uint32]0x060010A2)
$skillGetter = @($select.Body.Instructions | Where-Object {
    $_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.MethodSig.RetType.FullName -eq 'Proto.Design.common.SkillTable'
})[0].Operand
New-FieldGetter $skillGetter 'OfflineSkillRow' $false
# This predicate asks Unity whether a raid-part override is active. Ordinary PvP
# always takes false; condition and selector bodies themselves stay untouched.
$raid = $module.ResolveToken([uint32]0x06000EFB)
$raid.Body = [dnlib.DotNet.Emit.CilBody]::new()
$raid.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldc_I4_0))
$raid.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
# 109D's environment/potential preamble is isolated from its geometry. Retain the
# original object/list setup, Add(main), and ALL original IL from 0206 to return.
# Inject ordinary width=3 and branch directly to the explicit kind/count args.
$range = $module.ResolveToken([uint32]0x0600109D)
$instructions = $range.Body.Instructions
$at = @($instructions | Where-Object Offset -eq 0x001F)[0]
$add = @($instructions | Where-Object Offset -eq 0x00E8)[0]
$skip = @($instructions | Where-Object Offset -eq 0x0104)[0]
$explicit = @($instructions | Where-Object Offset -eq 0x0206)[0]
$width = @($instructions | Where-Object Offset -eq 0x00E3)[0].Operand
$insertAt = $instructions.IndexOf($at)
foreach ($instruction in @(
    [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldloc_0),
    [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldc_I4_3),
    [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Stfld,$width),
    [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Br,$add))) {
    $instructions.Insert($insertAt++,$instruction)
}
$skip.OpCode = [dnlib.DotNet.Emit.OpCodes]::Br
$skip.Operand = $explicit
$range.Body.KeepOldMaxStack = $true
$retained = @($instructions | Where-Object Offset -ge 0x0206)
$originalRetained = @($original.ResolveToken([uint32]0x0600109D).Body.Instructions | Where-Object Offset -ge 0x0206)
$sameGeometry = (($retained | ForEach-Object ToString) -join "`n") -ceq (($originalRetained | ForEach-Object ToString) -join "`n")
if (!$sameGeometry) { throw 'Range geometry IL unexpectedly changed' }
$checks = @{}
foreach ($token in @(0x06001076,0x06001144,0x06001146,0x06001147,0x06001148,0x0600114A,0x06000E9B,0x06000F4B,0x06000F4C,0x06019C2C,0x060010A2,0x060010A3,0x060010A4,0x060010A5,0x060010A6,0x060010A7,0x0600108A,0x060010A1,0x060010DF,0x060010E0,0x060010E1,0x060010E3,0x060010E4)) {
    $a = ($original.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object ToString) -join "`n"
    $b = ($module.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object ToString) -join "`n"
    $checks[('0x{0:X8}' -f $token)] = $a -ceq $b
    if ($a -cne $b) { throw ('Unexpected oracle IL changes: 0x{0:X8}' -f $token) }
}
$module.Assembly.Name = 'BD2OfflineCompleteTargetingOracle'
$options = [dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
$options.MetadataOptions.Flags = [dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
$module.Write("$OutputDirectory/complete-targeting-il-oracle.dll",$options)
@{kind='Original IL oracle with explicit table getters and ordinary PvP environment; installed client untouched';
  installed_sha256=(Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash;
  unmodified_method_il=$checks;range_geometry_0206_to_return_unchanged=$sameGeometry;
  range_geometry_original_instructions=$retained.Count;game_requests=0} | ConvertTo-Json -Depth 7 |
  Set-Content -LiteralPath "$OutputDirectory/complete-targeting-il-source-index.json" -Encoding utf8
Write-Output 'Built complete targeting original-IL oracle with explicit offline context'
