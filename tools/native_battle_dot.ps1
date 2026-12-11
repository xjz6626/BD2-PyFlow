param([switch]$Build, [switch]$Run,
      [string]$Base='local-validation/2026-11-16/arena-complete/native-parity/dot',
      [int]$Limit=0)
$ErrorActionPreference='Stop'
$managed='E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
$installed=Join-Path $managed 'Assembly-CSharp.dll'
$upstream='local-validation/2026-11-16/arena-complete/native-parity/action/action-oracle.dll'
$oracle=Join-Path $Base 'dot-oracle.dll'
$null=New-Item -ItemType Directory -Path $Base -Force
if($Build) {
    Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
    $module=[dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path $upstream).Path)
    $original=[dnlib.DotNet.ModuleDefMD]::Load($installed)
    $op=[dnlib.DotNet.Emit.OpCodes]
    function I($opcode,$operand=$null) {
        if($null -eq $operand){return [dnlib.DotNet.Emit.Instruction]::Create($opcode)}
        return [dnlib.DotNet.Emit.Instruction]::Create($opcode,$operand)
    }
    function Body($method,$instructions) {
        $method.Body=[dnlib.DotNet.Emit.CilBody]::new()
        foreach($ins in $instructions){$method.Body.Instructions.Add($ins)}
    }
    function Field($type,[string]$name,$signature,[bool]$static=$false) {
        $attributes=[dnlib.DotNet.FieldAttributes]::Public
        if($static){$attributes=$attributes -bor [dnlib.DotNet.FieldAttributes]::Static}
        $field=[dnlib.DotNet.FieldDefUser]::new($name,[dnlib.DotNet.FieldSig]::new($signature),$attributes)
        $type.Fields.Add($field);return $field
    }
    function GetterField([uint32]$token,[string]$name) {
        $method=$module.ResolveToken($token)
        $field=Field $method.DeclaringType $name $method.MethodSig.RetType $method.IsStatic
        if($method.IsStatic){Body $method @((I $op::Ldsfld $field),(I $op::Ret))}
        else{Body $method @((I $op::Ldarg_0),(I $op::Ldfld $field),(I $op::Ret))}
        return $field
    }
    function Instructions($method,[int]$skip=0) {
        $items=$method.Body.Instructions
        $map=@{};for($i=0;$i -lt $items.Count;$i++){$map[$items[$i]]=$i-$skip}
        for($i=$skip;$i -lt $items.Count;$i++) {
            $operand=$items[$i].Operand
            if($operand -is [dnlib.DotNet.Emit.Instruction]){$value='branch:'+ $map[$operand]}
            elseif($operand -is [System.Collections.Generic.IList[dnlib.DotNet.Emit.Instruction]]){$value='switch:'+(@($operand|ForEach-Object {$map[$_]}) -join ',')}
            elseif($null -eq $operand){$value=''}
            elseif($operand -is [dnlib.DotNet.Emit.Local]){$value='local:'+ $operand.Index}
            elseif($operand -is [dnlib.DotNet.Parameter]){$value='parameter:'+ $operand.Index}
            else{$value=$operand.ToString()}
            '{0:D4}|{1}|{2}' -f ($i-$skip),$items[$i].OpCode.Name,$value
        }
    }
    function BodyMetadata($method) {
        return @{max_stack=[int]$method.Body.MaxStack;init_locals=$method.Body.InitLocals;
            locals=@($method.Body.Variables|ForEach-Object {$_.Type.FullName});
            exception_handlers=$method.Body.ExceptionHandlers.Count}
    }
    $manager=$module.ResolveToken([uint32]0x060005E2).DeclaringType
    $engine=$module.ResolveToken([uint32]0x06001268).DeclaringType
    $math=$module.ResolveToken([uint32]0x0600108D).DeclaringType
    # State/presentation boundaries only. The complete 13D9 body is untouched.
    $null=GetterField 0x06000615 'OfflineDotEngine'
    Body ($module.ResolveToken([uint32]0x06000855)) @((I $op::Ldc_I4_0),(I $op::Ret))
    $null=GetterField 0x06000E64 'OfflineDotSpCost'
    $calls=Field $engine 'OfflineDotCalls' $module.CorLibTypes.Int32 $true
    $amount=Field $engine 'OfflineDotAmount' $module.CorLibTypes.Int64 $true
    $event=Field $engine 'OfflineDotEvent' $module.CorLibTypes.Int32 $true
    $pure=Field $engine 'OfflineDotPure' $module.CorLibTypes.Boolean $true
    $critical=Field $engine 'OfflineDotCritical' $module.CorLibTypes.Boolean $true
    $present=$module.ResolveToken([uint32]0x06001268)
    Body $present @(
        (I $op::Ldsfld $calls),(I $op::Ldc_I4_1),(I $op::Add),(I $op::Stsfld $calls),
        (I $op::Ldarg $present.Parameters[4]),(I $op::Stsfld $amount),
        (I $op::Ldarg $present.Parameters[3]),(I $op::Stsfld $event),
        (I $op::Ldarg $present.Parameters[13]),(I $op::Stsfld $pure),
        (I $op::Ldarg $present.Parameters[7]),(I $op::Stsfld $critical),(I $op::Ret))
    # A transparent entry observer records the actual 13D9 ->108D input.
    # Every original 108D instruction, local, handler and branch remains.
    $raw=Field $math 'OfflineDotRaw' $module.CorLibTypes.Double $true
    $dtype=Field $math 'OfflineDotDtype' $module.CorLibTypes.Int32 $true
    $inputCtor=$module.ResolveToken([uint32]0x06000C48)
    $setters=@($inputCtor.Body.Instructions|Where-Object {$_.OpCode -eq $op::Call})
    $dtypeGetter=@($inputCtor.DeclaringType.Properties|Where-Object {$_.SetMethod -eq $setters[0].Operand})[0].GetMethod
    $rawGetter=@($inputCtor.DeclaringType.Properties|Where-Object {$_.SetMethod -eq $setters[1].Operand})[0].GetMethod
    $dispatch=$module.ResolveToken([uint32]0x0600108D)
    $observer=@((I $op::Ldarga $dispatch.Parameters[0]),(I $op::Call $rawGetter),(I $op::Stsfld $raw),
                (I $op::Ldarga $dispatch.Parameters[0]),(I $op::Call $dtypeGetter),(I $op::Stsfld $dtype))
    for($i=$observer.Count-1;$i -ge 0;$i--){$dispatch.Body.Instructions.Insert(0,$observer[$i])}
    $tokens=@(0x060013D9,0x06001377,0x06001378,0x0600133D,0x0600133F,0x06001340,
        0x06001344,0x06001345,0x06001346,0x06001357,0x06001358,0x06001359,0x0600135A,0x0600135B,
        0x06001353,0x06001354,0x06001355,0x06001356,0x06001367,0x06001370,
        0x06001382,0x06001384,0x06001385,0x06001388,0x060013DC,0x0600105F,0x060010A0,
        0x06000DF8,0x06000ED8,0x06000C48,0x06000C52,0x06000C4A,0x06000C4B,
        0x0600108E,0x0600108F,0x06001090,0x06001092,0x06001093,0x06001094,0x06001096,0x06000EC1,
        0x06000E4F,0x06000E50,0x06000E51,0x06000E97,0x06000E9F,
        0x06000E52,0x06000E53,0x06000E55,0x06000EDA,0x060013F6,0x060013F7,0x060013F8)
    $evidence=@{};$fullIL=@{}
    foreach($token in $tokens) {
        $m=$module.ResolveToken([uint32]$token);$o=$original.ResolveToken([uint32]$token)
        $expected=@(Instructions $o);$actual=@(Instructions $m)
        if(($expected -join "`n") -cne ($actual -join "`n")){throw ('Changed retained IL 0x{0:X8}' -f $token)}
        $key='0x{0:X8}' -f $token
        $evidence[$key]=@{unchanged=$true;instructions=$expected.Count;name=$o.FullName;body_metadata=(BodyMetadata $o)}
        if($token -eq 0x060013D9){$fullIL[$key]=@{original=$expected;in_memory=$actual}}
    }
    $nativeDispatch=@(Instructions ($original.ResolveToken([uint32]0x0600108D)))
    $retainedDispatch=@(Instructions $dispatch $observer.Count)
    if(($nativeDispatch -join "`n") -cne ($retainedDispatch -join "`n")){throw '108D original instruction sequence changed'}
    $module.Assembly.Name='BD2OfflineDotOracle'
    $options=[dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
    $options.MetadataOptions.Flags=[dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $module.Write($oracle,$options)
    $written=[dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path $oracle).Path)
    foreach($token in $tokens) {
        $expected=@(Instructions ($original.ResolveToken([uint32]$token)))
        $actual=@(Instructions ($written.ResolveToken([uint32]$token)))
        if(($expected -join "`n") -cne ($actual -join "`n")){throw ('Serialized retained IL changed 0x{0:X8}' -f $token)}
        $expectedMeta=BodyMetadata ($original.ResolveToken([uint32]$token))
        $actualMeta=BodyMetadata ($written.ResolveToken([uint32]$token))
        if(($expectedMeta|ConvertTo-Json -Compress) -cne ($actualMeta|ConvertTo-Json -Compress)){throw ('Serialized IL metadata changed 0x{0:X8}' -f $token)}
        $evidence[('0x{0:X8}' -f $token)].serialized_unchanged=$true
        if($token -eq 0x060013D9){$fullIL['0x060013D9'].serialized=$actual}
    }
    $serializedDispatch=@(Instructions ($written.ResolveToken([uint32]0x0600108D)) $observer.Count)
    if(($nativeDispatch -join "`n") -cne ($serializedDispatch -join "`n")){throw 'Serialized 108D original sequence changed'}
    $fullIL|ConvertTo-Json -Depth 7|Set-Content -LiteralPath (Join-Path $Base 'dot-original-il.json') -Encoding utf8
    $upstreamIndex=Get-Content 'local-validation/2026-11-16/arena-complete/native-parity/action/source-index.json' -Raw|ConvertFrom-Json
    @{kind='Complete original DotDamage13D9 with original damage and receiver execution';game_requests=0;settlement_inputs=0
      client_sha256=(Get-FileHash $installed -Algorithm SHA256).Hash;upstream_sha256=(Get-FileHash $upstream -Algorithm SHA256).Hash
      oracle_sha256=(Get-FileHash $oracle -Algorithm SHA256).Hash;unchanged_methods=$evidence
      damage_dispatch=@{token='0x0600108D';original_instructions=$nativeDispatch.Count;observer_instructions=$observer.Count;retained_sequence_unchanged=$true;serialized_sequence_unchanged=$true;body_metadata=(BodyMetadata $dispatch)}
      boundaries=@('1352 explicit BuffTable row inherited from effect oracle',
          '0615 explicit BattleEngine instance','0855 IsActiveBattleMachine=false: no death settlement',
          'E64 explicit current skill SP cost: skill-program resolution excluded',
          '1268 presentation sink captures amount/event/pure/critical',
          '108D transparent six-instruction input observer; full original dispatch and damage math retained')
      inherited_boundaries=$upstreamIndex.injected_boundaries
      scope='Full 13D9, not a prefix. Base1377/1378 are retained and executed. AddBuffId=0, display=false, null BattleChar. Ordinary nonlethal receivers; no battle-machine orchestration or whole-battle claim.'}|
      ConvertTo-Json -Depth 10|Set-Content -LiteralPath (Join-Path $Base 'source-index.json') -Encoding utf8
    Write-Output "Built complete 13D9; $($tokens.Count) serialized whole-method comparisons and original108D sequence PASS"
    if(!$Run){return}
}

Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class NativeDotResolver {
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
[NativeDotResolver]::DirectoryPath = $managed
[NativeDotResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path $oracle).Path)
$module = $assembly.ManifestModule
$aliases = Get-Content 'local-validation/2026-11-15/battle-engine/aliases.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$flags = [Reflection.BindingFlags]'Instance,Public,NonPublic'
$static = [Reflection.BindingFlags]'Static,Public,NonPublic'
$unitType = $module.ResolveMethod(0x06000D29).DeclaringType
$engineType = $module.ResolveMethod(0x060011FA).DeclaringType
$managerType = $module.ResolveMethod(0x060005E2).DeclaringType
$parentType = $module.ResolveMethod(0x06001352).DeclaringType
$shieldType = $module.ResolveMethod(0x060013F8).DeclaringType
$payloadType = $module.ResolveMethod(0x06000C53).DeclaringType
$metadataType = $module.ResolveMethod(0x06000C4A).DeclaringType
function Invoke-Token([uint32]$token,$instance,[object[]]$arguments=@()) { return ,$module.ResolveMethod($token).Invoke($instance,$arguments) }
function New-Raw($type) {
    $object = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
    foreach ($field in $type.GetFields($flags)) {
        if ($field.FieldType.IsGenericType -and !$field.FieldType.IsAbstract -and !$field.FieldType.IsInterface) {
            try { $field.SetValue($object,[Activator]::CreateInstance($field.FieldType)) } catch { }
        }
    }
    return ,$object
}
function Set-Alias($object,[string]$alias,$value) {
    $field=$object.GetType().GetField($aliases.$alias,$flags)
    if($field) { $field.SetValue($object,$value); return }
    $property=$object.GetType().GetProperty($aliases.$alias,$flags)
    if($property) { $property.SetValue($object,$value); return }
    throw "Missing field/property $alias on $($object.GetType().FullName)"
}
function Get-Alias($object,[string]$alias) {
    $field=$object.GetType().GetField($aliases.$alias,$flags)
    if($field) { return ,$field.GetValue($object) }
    $property=$object.GetType().GetProperty($aliases.$alias,$flags)
    if($property) { return ,$property.GetValue($object) }
    throw "Missing field/property $alias on $($object.GetType().FullName)"
}
function Update-Struct($object,[string]$alias,$value) {
    $object.GetType().GetField($aliases.$alias,$flags).SetValue($object,$value)
    return ,$object
}
function New-Engine {
    $engine = New-Raw $engineType
    # Initialize actual blue/red playdata and the statistics collector objects.
    foreach ($field in $engineType.GetFields($flags)) {
        if ($field.FieldType -eq $module.ResolveMethod(0x060011FA).ReturnType -or $field.Name -eq $aliases.s_51baf1ce) {
            $field.SetValue($engine,(New-Raw $field.FieldType))
        }
    }
    # Actual empty relic casters are the no-equipped-relic PvP state. Keep
    # original 121B live/dead classification and 14ED/14EE early-return bodies.
    $casterType=$module.ResolveMethod(0x060014ED).DeclaringType
    foreach($field in $engineType.GetFields($flags)) {
        if($field.FieldType -eq $casterType){$field.SetValue($engine,[Activator]::CreateInstance($casterType))}
    }
    return ,$engine
}
function New-Unit([long]$hp,[int]$attackType=0,[int]$characterType=1,[int]$team=1,$engine=$null) {
    $unit = New-Raw $unitType
    Invoke-Token 0x06000D29 $unit @([int]1) | Out-Null
    Invoke-Token 0x06000D74 $unit @([int]101) | Out-Null
    $unitType.GetField('OfflineCharacterRow',$flags).SetValue($unit,[Activator]::CreateInstance($module.ResolveMethod(0x06000D4E).ReturnType))
    $row = $unitType.GetField('OfflineCharacterRow',$flags).GetValue($unit); $row.Type=$characterType
    $costume = New-Raw $module.ResolveMethod(0x06000D89).ReturnType
    Set-Alias $costume 's_f188369d' $attackType
    $unitType.GetField('OfflineCostumeRow',$flags).SetValue($unit,$costume)
    $attributes = New-Raw $module.ResolveMethod(0x06000DE5).ReturnType
    Invoke-Token 0x06000CCE $attributes @([double][Math]::Max(1000,$hp)) | Out-Null
    Invoke-Token 0x06000CD0 $attributes @([double]$hp) | Out-Null
    Set-Alias $unit 's_5c2861b9' $attributes
    Set-Alias $unit 's_75a7d4a2' (New-Raw $attributes.GetType())
    Set-Alias $unit 's_5f9cce6c' (New-Raw $attributes.GetType())
    Invoke-Token 0x06000CD4 $attributes @([double]120) | Out-Null
    Invoke-Token 0x06000CD6 $attributes @([double]150) | Out-Null
    Invoke-Token 0x06000CD8 $attributes @([double]0.25) | Out-Null
    Invoke-Token 0x06000CDA $attributes @([double]0.3) | Out-Null
    Invoke-Token 0x06000CDC $attributes @([double]0) | Out-Null
    Invoke-Token 0x06000CDE $attributes @([double]1) | Out-Null
    Invoke-Token 0x06000D21 $unit @($engine) | Out-Null
    $teamType=$module.ResolveMethod(0x06000D4A).GetParameters()[0].ParameterType
    Invoke-Token 0x06000D4A $unit @([Enum]::ToObject($teamType,$team)) | Out-Null
    return ,$unit
}
function New-Buff($target,[string]$class,[int]$subtype=0) {
    $row=[Activator]::CreateInstance($module.ResolveMethod(0x06001352).ReturnType)
    $row.Id=1; $row.ClassType=$class; $row.SubType=$subtype; $row.BuffCountType=2
    $type=if($class -eq 'EnergyGuard'){$shieldType}else{$parentType}
    $effect=New-Raw $type
    $parentType.GetField('OfflineBuffRow',$flags).SetValue($effect,$row)
    Set-Alias $effect 's_6dea6b85' $target
    Set-Alias $effect 's_08c5d9d7' $target
    return ,$effect
}

function Initialize-Effect($effect,$row,$actor,$target) {
    $parentType.GetField('OfflineBuffRow',$flags).SetValue($effect,$row)
    Set-Alias $effect 's_6dea6b85' $target
    Set-Alias $effect 's_08c5d9d7' $actor
    Set-Alias $effect 's_44850605' ([int]1)
    Set-Alias $effect 's_7c5cbaf5' ([int]101)
    Set-Alias $effect 's_4b436f61' ([int]$row.Id)
    Invoke-Token 0x0600133C $effect @([double]1) | Out-Null
}
function Add-Shield($owner,[long]$energy) {
    if(!$energy){return $null}
    $shield=New-Buff $owner 'EnergyGuard'
    $shieldRow=$parentType.GetField('OfflineBuffRow',$flags).GetValue($shield)
    $shieldRow.Id=200; $shieldRow.OverLapCount=1
    Initialize-Effect $shield $shieldRow $owner $owner
    Invoke-Token 0x060013F0 $shield @($energy) | Out-Null
    foreach($alias in @('s_2cf49ae8','s_82ad4fce','s_934d5fe1')){(Get-Alias $owner $alias).Add($shield)}
    return ,$shield
}
function Add-ContextBuff($owner,$spec) {
    $effect=New-Buff $owner 'BuffParent'
    $row=$parentType.GetField('OfflineBuffRow',$flags).GetValue($effect)
    $row.Id=[int]$spec.id;$row.BuffMakerType=[int]$spec.maker;$row.BuffType=[int]$spec.buff_type
    $row.OverLapCount=[int]$spec.stacks;$row.OverLapMax=[int]$spec.stacks
    foreach($group in $spec.groups){$row.BuffGroup.Add([int]$group)}
    Initialize-Effect $effect $row $owner $owner
    (Get-Alias $owner 's_82ad4fce').Add($effect)
}
$manager=New-Raw $managerType
$turnManagerField=$managerType.GetField('_battleTurnManager',$flags)
$turnManagerField.SetValue($manager,(New-Raw $turnManagerField.FieldType))
$managerType.GetField('OfflineInstance',$static).SetValue($null,$manager)
$userType=$module.ResolveMethod(0x06019246).ReturnType
$module.ResolveMethod(0x06019246).DeclaringType.GetField('OfflineUser',$static).SetValue($null,[Activator]::CreateInstance($userType))
$input=Get-Content -LiteralPath (Join-Path $Base 'dot-input.json') -Raw -Encoding utf8|ConvertFrom-Json
$constantsType=$module.ResolveMethod(0x06002E08).DeclaringType
foreach($definition in @(@('OfflineBattleDefault',$constantsType,$input.row_pb),
                         @('OfflineGuildRaidDefault',$module.ResolveMethod(0x06003631).DeclaringType,$input.guild_row_pb))) {
    $field=$definition[1].GetField($definition[0],$static)
    $parser=$field.FieldType.GetProperty('Parser').GetValue($null)
    $row=$parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]])).Invoke($parser,(,[Convert]::FromBase64String($definition[2])))
    $field.SetValue($null,$row)
}
$dotType=$module.ResolveMethod(0x060013D9).DeclaringType
$mathType=$module.ResolveMethod(0x0600108D).DeclaringType
$cases=[Collections.Generic.List[object]]::new()
foreach($case in $input.cases) {
    if($Limit -gt 0 -and $cases.Count -ge $Limit){break}
    $engine=New-Engine
    $managerType.GetField('OfflineDotEngine',$flags).SetValue($manager,$engine)
    $actor=New-Unit ([long]$case.actor_hp) ([int]$case.attack_type) 0 1 $engine
    $target=New-Unit ([long]$case.target_hp) 0 0 2 $engine
    $unitType.GetField('OfflineDotSpCost',$flags).SetValue($actor,[int]$case.sp_cost)
    Invoke-Token 0x06000DF9 $actor @([int]$case.remaining_sp) | Out-Null
    Invoke-Token 0x06000E1B $target @([long]7) | Out-Null
    $actorShield=Add-Shield $actor ([long]$case.actor_shield)
    $targetShield=Add-Shield $target ([long]$case.target_shield)
    foreach($spec in $case.actor_buffs){Add-ContextBuff $actor $spec}
    foreach($spec in $case.target_buffs){Add-ContextBuff $target $spec}
    if($case.immune) {
        $immune=New-Buff $target 'BuffParent' ([int]$case.immune)
        (Get-Alias $target 's_d7c5b6d6').Add($immune)
    }
    $effect=New-Raw $dotType
    $row=[Activator]::CreateInstance($module.ResolveMethod(0x06001352).ReturnType)
    $row.Id=100;$row.ClassType='DotDamage';$row.SubType=[int]$case.subtype
    $row.StatType=[int]$case.stat_type;$row.OwnerType=[int]$case.owner_type
    $row.BuffValue=[double]$case.value;$row.MagicValue=[double]$case.magic
    $row.BuffTurn=[int]$case.duration;$row.BuffCountType=[int]$case.count_type
    $row.OverLapCount=[int]$case.stacks;$row.OverLapMax=[int]$case.maximum
    $row.OverLapRedeucePerTurn=[int]$case.reduce
    Initialize-Effect $effect $row $actor $target
    Invoke-Token 0x06001343 $effect @($engine) | Out-Null
    Invoke-Token 0x06001369 $effect @([int]$case.target_count) | Out-Null
    Invoke-Token 0x06001368 $effect @([int]$case.creator_buff_count) | Out-Null
    Invoke-Token 0x0600136A $effect @([int]$case.elapsed) | Out-Null
    $engineType.GetField('OfflineDotCalls',$static).SetValue($null,0)
    try {Invoke-Token 0x060013D9 $effect | Out-Null}
    catch {Write-Output "Dot13D9 failed id=$($case.id) subtype=$($case.subtype)";throw}
    $stored=Get-Alias $target 's_a628d8c2'
    $cases.Add(@{id=$case.id;subtype=$case.subtype;
        raw=$mathType.GetField('OfflineDotRaw',$static).GetValue($null)
        dtype=$mathType.GetField('OfflineDotDtype',$static).GetValue($null)
        damage=$engineType.GetField('OfflineDotAmount',$static).GetValue($null)
        event_type=$engineType.GetField('OfflineDotEvent',$static).GetValue($null)
        bypass=$engineType.GetField('OfflineDotPure',$static).GetValue($null)
        critical=$engineType.GetField('OfflineDotCritical',$static).GetValue($null)
        presentation_calls=$engineType.GetField('OfflineDotCalls',$static).GetValue($null)
        after_hp=(Invoke-Token 0x06000E52 $target)
        last_damage=(Invoke-Token 0x06000E1A $target)
        hp_damage=(Get-Alias $stored 's_1a356dd6')
        shield_after=$(if($targetShield){Invoke-Token 0x060013EF $targetShield}else{0})
        shield_count=(Get-Alias $target 's_2cf49ae8').Count
        elapsed=(Invoke-Token 0x06001344 $effect)
        consumed=(Get-Alias $effect 's_92c0c69a')})
}
@{kind='Complete original DotDamage13D9 executed through original native damage and EC1';cases=$cases.ToArray();game_requests=0;settlement_inputs=0}|
    ConvertTo-Json -Depth 9|Set-Content -LiteralPath (Join-Path $Base 'dot-output.json') -Encoding utf8
Write-Output "Exported $($cases.Count) complete original Dot13D9 cases"

