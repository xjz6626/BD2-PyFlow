param([switch]$Build, [switch]$Run, [switch]$PreservePve,
      [ValidateSet('receiver','reactive','normal','counter')][string]$Phase='receiver',
      [string]$InputAssembly = '', [string]$OraclePath = '',
      [string]$Base = 'local-validation/2026-11-16/arena-complete/native-parity/action')
$ErrorActionPreference = 'Stop'
$managed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
$installed = Join-Path $managed 'Assembly-CSharp.dll'
$oracle = if($OraclePath){$OraclePath}else{Join-Path $Base 'action-oracle.dll'}
$unityOracle = Join-Path (Split-Path $oracle) 'unity-guaranteed-rng/UnityEngine.CoreModule.dll'
$bootstrapMode = [bool]$InputAssembly
if($PreservePve -and -not $bootstrapMode){throw 'PvE requires the typed-cache bootstrap; a PvP effect oracle is not a PvE runtime'}
$null = New-Item -ItemType Directory -Path $Base -Force
if ($Build) {
    Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
    $inputPath=if($InputAssembly){$InputAssembly}else{'local-validation/2026-11-15/battle-engine/effect-oracle.dll'}
    $module = [dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path $inputPath).Path)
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
        $existing=$type.Fields | Where-Object Name -eq $name | Select-Object -First 1
        if($existing){return $existing}
        $attributes = [dnlib.DotNet.FieldAttributes]::Public
        if ($static) { $attributes = $attributes -bor [dnlib.DotNet.FieldAttributes]::Static }
        $field = [dnlib.DotNet.FieldDefUser]::new($name, [dnlib.DotNet.FieldSig]::new($signature), $attributes)
        $type.Fields.Add($field)
        return $field
    }
    function GetterField([uint32]$token, [string]$name) {
        $method = $module.ResolveToken($token)
        $field = Field $method.DeclaringType $name $method.MethodSig.RetType $method.IsStatic
        if ($method.IsStatic) { Body $method @((I $op::Ldsfld $field),(I $op::Ret)) }
        else { Body $method @((I $op::Ldarg_0),(I $op::Ldfld $field),(I $op::Ret)) }
        return $field
    }
    function NoCctor($type) { $ctor = $type.FindStaticConstructor(); if ($ctor) { Body $ctor @((I $op::Ret)) } }
    if(-not $bootstrapMode){
        $null = GetterField 0x06000D4E 'OfflineCharacterRow'
        $null = GetterField 0x06000D89 'OfflineCostumeRow'
    }
    $null = GetterField 0x06019246 'OfflineUser'
    NoCctor ($module.ResolveToken([uint32]0x06019246).DeclaringType)
    $null = GetterField 0x060005E2 'OfflineInstance'
    $null = GetterField 0x060006BA 'OfflineTotalWar'
    $manager = $module.ResolveToken([uint32]0x060005E2).DeclaringType
    if(-not $bootstrapMode){NoCctor $manager}
    if(-not $PreservePve){Body ($manager.FindMethod('IsPVPMode')) @((I $op::Ldc_I4_1),(I $op::Ret))}
    Body ($manager.FindMethod('IsGuildRaidBoss')) @((I $op::Ldc_I4_0),(I $op::Ret))
    $displayCalls = Field $manager 'OfflineDisplayCalls' $module.CorLibTypes.Int32 $true
    $payload = $module.ResolveToken([uint32]0x06000C53).DeclaringType
    $displayPayload = Field $manager 'OfflineDisplayPayload' ([dnlib.DotNet.ValueTypeSig]::new($payload)) $true
    Body ($module.ResolveToken([uint32]0x060007FC)) @(
        (I $op::Ldsfld $displayCalls),(I $op::Ldc_I4_1),(I $op::Add),(I $op::Stsfld $displayCalls),
        (I $op::Ldarg_2),(I $op::Stsfld $displayPayload),(I $op::Ret))
    Body ($module.ResolveToken([uint32]0x06019CCF)) @((I $op::Ldstr ''),(I $op::Ret))
    Body ($module.ResolveToken([uint32]0x06019BC2)) @((I $op::Ret))
    if($bootstrapMode){
        # BattlePlayGround.OnReleaseBattleCharTarget only clears rendering
        # targets/preview UI. Keep its engine1237 caller unchanged.
        Body ($module.ResolveToken([uint32]0x06000549)) @((I $op::Ret))
        foreach($token in @(0x06000859,0x0600085A)){
            Body ($module.ResolveToken([uint32]$token)) @((I $op::Ret))
        }
        # Observations use the existing external log call sites. No original
        # action, effect or turn-controller instruction is instrumented.
        $actionClass=[dnlib.DotNet.ClassSig]::new($module.CorLibTypes.GetTypeRef('System','Action`1'))
        $actionSig=[dnlib.DotNet.GenericInstSig]::new($actionClass,[dnlib.DotNet.TypeSig[]]@($module.CorLibTypes.Object))
        $actionType=[dnlib.DotNet.TypeSpecUser]::new($actionSig)
        $observer=Field $manager 'OfflineLogObserver' $actionSig $true
        $invoke=[dnlib.DotNet.MemberRefUser]::new($module,'Invoke',
            [dnlib.DotNet.MethodSig]::CreateInstance($module.CorLibTypes.Void,[dnlib.DotNet.GenericVar]::new(0)),$actionType)
        $dispatch=I $op::Ldarg_0
        Body ($module.ResolveToken([uint32]0x06019BA5)) @(
            (I $op::Ldsfld $observer),(I $op::Dup),(I $op::Brtrue_S $dispatch),
            (I $op::Pop),(I $op::Ret),$dispatch,(I $op::Callvirt $invoke),(I $op::Ret))
    }
    if(-not $PreservePve){
        foreach ($token in @(0x06001288,0x06001289)) { Body ($module.ResolveToken([uint32]$token)) @((I $op::Ret)) }
    }
    $null = GetterField 0x06003631 'OfflineGuildRaidDefault'
    NoCctor ($module.ResolveToken([uint32]0x06003631).DeclaringType)
    # 107B unconditionally records a blue-team chain score even in PvP. Its
    # separate score/UI sink is external to HP, damage, counters and chaining.
    if(-not $PreservePve){Body ($module.ResolveToken([uint32]0x0600124E)) @((I $op::Ret))}
    if($PreservePve){
        # IsMaxHpMode consults the tower-mode mapping on every NPC creation.
        # Retain that literal mapping; omit the unrelated timed DB-cache
        # constructors, which start Unity coroutines in the offline process.
        $towerCtor=$module.ResolveToken([uint32]0x0600334F)
        $mapping=[Collections.Generic.List[dnlib.DotNet.Emit.Instruction]]::new()
        foreach($instruction in $towerCtor.Body.Instructions){
            $mapping.Add($instruction)
            if($instruction.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Stsfld){break}
        }
        if(-not $mapping.Count -or $mapping[-1].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Stsfld){throw 'Tower mode mapping initializer shape changed'}
        $mapping.Add((I $op::Ret))
        Body $towerCtor $mapping.ToArray()
    }
    # This generic lookup is a presentation-only service. Return default(T),
    # retaining EnergyGuard's entire stop/removal implementation and callers.
    $ui = $module.ResolveToken([uint32]0x06002A2B)
    if($PreservePve){
        # Keep124E's actual score arithmetic and null-check branches. The
        # runtime supplies a non-rendering BattleUIBase object for this lookup;
        # all other generic UI types still resolve to null.
        $uiSlot=Field $manager 'OfflineUi' $module.CorLibTypes.Object $true
        $uiResult=[dnlib.DotNet.TypeSpecUser]::new($ui.MethodSig.RetType)
        Body $ui @((I $op::Ldsfld $uiSlot),(I $op::Isinst $uiResult),(I $op::Unbox_Any $uiResult),(I $op::Ret))
    }else{
        Body $ui @((I $op::Ldnull),(I $op::Unbox_Any ([dnlib.DotNet.TypeSpecUser]::new($ui.MethodSig.RetType))),(I $op::Ret))
    }
    NoCctor $ui.DeclaringType
    # Inject the explicit BattleDefault row at the constants table lookup only.
    # Preserve the rest of every constant getter, including caps/rounding/math.
    $constants=$module.ResolveToken([uint32]0x06002E08).DeclaringType
    $lookup=$module.ResolveToken([uint32]0x06002E08).Body.Instructions[2].Operand
    $settingsDefinition=@($module.GetTypes()|Where-Object FullName -eq 'Proto.Design.common.BattleDefaultTable')[0]
    $settingsField=if(-not $bootstrapMode){Field $constants 'OfflineBattleDefault' ([dnlib.DotNet.ClassSig]::new($settingsDefinition)) $true}else{$null}
    $constantPatches=@()
    foreach($method in $(if($bootstrapMode){@()}else{$constants.Methods})) {
        if(!$method.HasBody){continue}
        $ins=$method.Body.Instructions
        for($at=2;$at -lt $ins.Count;$at++) {
            if($ins[$at].Operand -is [dnlib.DotNet.IMethod] -and $ins[$at].Operand.FullName -ceq $lookup.FullName) {
                if($ins[$at-2].OpCode -ne $op::Ldsfld -or $ins[$at-1].OpCode -ne $op::Ldc_I4_0){throw 'Unexpected constants lookup shape'}
                $constantPatches+=@{token=('0x{0:X8}' -f $method.MDToken.Raw);lookup_offset=('0x{0:X4}' -f $ins[$at].Offset)}
                $ins[$at-2].OpCode=$op::Ldsfld; $ins[$at-2].Operand=$settingsField
                $ins[$at-1].OpCode=$op::Nop; $ins[$at-1].Operand=$null
                $ins[$at].OpCode=$op::Nop; $ins[$at].Operand=$null
            }
        }
    }
    if(-not $bootstrapMode){NoCctor $constants}
    $unchanged = @{}
    $tokens = @(0x06000EC1,0x06000E52,0x06000E53,0x06000E55,0x06000EB0,0x06000E7B,0x06000E7C,
        0x06000EDA,0x06000C53,0x06000C54,0x06000C57,0x060013F6,0x060013F7,0x060013F8,
        0x0600137E,0x0600137F,0x06000F5A,0x06000F89,0x06000F8A,
        0x0600107B,0x06001080,0x0600115D,0x06000E44,0x06000E95,0x06000E96,0x06000E9A,0x06000E9B,
        0x06000C52,0x06000C4A,0x06000C4B,0x06001091,0x0600108D,0x0600108E,0x06001092,0x06001093,
        0x06001094,0x06001096,0x06000E50,0x06000E51,0x06000E4F,0x06000E97,0x06000E9F,
        0x0600107C,0x0600107D,0x0600121A,0x0600121B,0x06000EC9,0x06000ECB,0x060014ED,0x060014EE)
    if(-not $bootstrapMode){$tokens+=@(0x06001400,0x06001401,0x06001402,0x06001403,0x06001404,0x06001405)}
    if($bootstrapMode){
        # Verify the complete contiguous battle business block, including the
        # action closures/effect subclasses, not merely the public anchors.
        $tokens=@($original.GetTypes()|ForEach-Object {$_.Methods}|Where-Object{
            $_.HasBody -and $_.MDToken.Raw -ge 0x06000C40 -and $_.MDToken.Raw -le 0x060014FF -and
            ($PreservePve -or $_.MDToken.Raw -notin @(0x0600124E,0x06001288,0x06001289))
        }|ForEach-Object {$_.MDToken.Raw})
        # The opening entry is outside the contiguous engine block. Verify
        # the actual priority collector/controller and its nested closures as
        # well; ordinary-action parity alone cannot cover this phase.
        $tokens+=@(0x06000881,0x060008F2,0x060008F3,0x06000779)
        $priorityType=$original.ResolveToken([uint32]0x06000A59).DeclaringType
        foreach($type in @($priorityType)+@($priorityType.NestedTypes)){
            $tokens+=@($type.Methods|Where-Object HasBody|ForEach-Object {$_.MDToken.Raw})
        }
    }
    if($PreservePve){$tokens+=@($manager.FindMethod('IsPVPMode').MDToken.Raw,0x06003324,0x06003327,0x0600332B,0x06003AD6,0x06003AD7)}
    foreach ($token in $tokens) {
        $m = $module.ResolveToken([uint32]$token); $o = $original.ResolveToken([uint32]$token)
        $same = (($m.Body.Instructions | ForEach-Object ToString) -join "`n") -ceq (($o.Body.Instructions | ForEach-Object ToString) -join "`n")
        if (!$same) { throw ('Native method changed: 0x{0:X8}' -f $token) }
        $unchanged[('0x{0:X8}' -f $token)] = @{ unchanged=$same; instructions=$m.Body.Instructions.Count; name=$m.FullName }
    }
    $unityBoundary=$null
    if($bootstrapMode){
        # Retain the entire original battle block, including1045's probability
        # comparison. Only the external Unity native RNG implementation is
        # replaced. The host must first prove every candidate PvP skill has
        # SkillUseRate=1.0, so every integer in [0,100) has the same outcome.
        $unityInput=Join-Path $managed 'UnityEngine.CoreModule.dll'
        $unity=[dnlib.DotNet.ModuleDefMD]::Load($unityInput)
        $random=@($unity.GetTypes()|Where-Object FullName -eq 'UnityEngine.Random')[0]
        $enabled=Field $random 'OfflineGuaranteedRanges' $unity.CorLibTypes.Boolean $true
        $calls=Field $random 'OfflineRangeCalls' $unity.CorLibTypes.Int32 $true
        $range=$unity.ResolveToken([uint32]0x060017C5)
        if($range.Name -ne 'RandomRangeInt'){throw 'Unity native RNG token changed'}
        $fail=I $op::Ldnull
        $range.ImplAttributes=[dnlib.DotNet.MethodImplAttributes]::IL
        Body $range @(
            (I $op::Ldsfld $enabled),(I $op::Brfalse $fail),
            (I $op::Ldarg_0),(I $op::Brtrue $fail),
            (I $op::Ldarg_1),(I $op::Ldc_I4 100),(I $op::Bne_Un $fail),
            (I $op::Ldsfld $calls),(I $op::Ldc_I4_1),(I $op::Add),(I $op::Stsfld $calls),
            (I $op::Ldc_I4 99),(I $op::Ret),$fail,(I $op::Throw))
        # New clients record a prefab diagnostics timestamp in InitBattleCommon.
        # Preserve that original write; the isolated process supplies only the
        # external Unity clock with a monotonic host uptime in seconds.
        $time=@($unity.GetTypes()|Where-Object FullName -eq 'UnityEngine.Time')[0]
        $clock=@($time.Methods|Where-Object Name -eq 'get_realtimeSinceStartup')
        if($clock.Count -ne 1 -or -not $clock[0].IsStatic -or
           $clock[0].MethodSig.Params.Count -ne 0 -or $clock[0].MethodSig.RetType.FullName -ne 'System.Single'){
            throw 'Unity realtime clock boundary changed'
        }
        $ticks=[dnlib.DotNet.MemberRefUser]::new($unity,'get_TickCount64',
            [dnlib.DotNet.MethodSig]::CreateStatic($unity.CorLibTypes.Int64),
            $unity.CorLibTypes.GetTypeRef('System','Environment'))
        $clock[0].ImplAttributes=[dnlib.DotNet.MethodImplAttributes]::IL
        Body $clock[0] @((I $op::Call $ticks),(I $op::Conv_R4),
            (I $op::Ldc_R4 ([single]1000)),(I $op::Div),(I $op::Ret))
        $null=New-Item -ItemType Directory -Path (Split-Path $unityOracle) -Force
        $unityOptions=[dnlib.DotNet.Writer.ModuleWriterOptions]::new($unity)
        $unityOptions.MetadataOptions.Flags=[dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
        $unity.Write($unityOracle,$unityOptions)
        $unityBoundary=@{input_sha256=(Get-FileHash -LiteralPath $unityInput -Algorithm SHA256).Hash;
            oracle_sha256=(Get-FileHash -LiteralPath $unityOracle -Algorithm SHA256).Hash;
            patched_method='0x060017C5 UnityEngine.Random.RandomRangeInt';
            guard='Explicit enabled flag and exact bounds(0,100); host asserts all candidate skillUseRate=1.0';
            supplied_value=99; original_battle_probability_method='0x06001045 unchanged';
            monotonic_clock=@{method='UnityEngine.Time.get_realtimeSinceStartup';implementation='Environment.TickCount64 / 1000f';unit='seconds';gameplay_timestamp_rewrite=$false};
            limitation='Only guaranteed100% PvP auto-skill candidates supported; no probabilistic Unity RNG claim'}
        $unity.Dispose()
    }
    $module.Assembly.Name = if($PreservePve){'BD2OfflinePveActionOracle'}elseif($bootstrapMode){'BD2OfflineBootstrapActionOracle'}else{'BD2OfflineActionOracle'}
    $options = [dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
    $options.MetadataOptions.Flags = [dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $module.Write($oracle,$options)
    @{ kind='Whole original EC1 receiver and original action IL; explicit external state/services'; game_requests=0; settlement_inputs=0
       client_sha256=(Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash; oracle_sha256=(Get-FileHash -LiteralPath $oracle -Algorithm SHA256).Hash; input_assembly=$inputPath; native_bootstrap=$bootstrapMode; preserve_pve_mode_and_statistics=[bool]$PreservePve; unchanged_methods=$unchanged; constant_table_injections=$constantPatches; external_unity_rng=$unityBoundary
       injected_boundaries=@($(if($bootstrapMode){'Inherited bootstrap typed-cache IO bridge; original row/costume/constant getters retained'}else{'D4E explicit character row; D89 explicit costume wrapper;1352 explicit buff row (upstream effect oracle)'}),
        '19246 explicit user object',$(if($PreservePve){'BattlePlayManager Instance / IsTotalWar / ORIGINAL IsPVPMode / IsGuildRaidBoss=false / AddActionDamage display capture'}else{'BattlePlayManager Instance / IsTotalWar / IsPVPMode=true / IsGuildRaidBoss=false / AddActionDamage capture'}),
       $(if($PreservePve){'3631 explicit GuildRaidDefault row; original124E chain-score retained'}else{'3631 explicit GuildRaidDefault row;124E chain-score/UI sink'}),
        '19CCF / 19BC2 logging',$(if($PreservePve){'ORIGINAL 124E / 1288 / 1289 score and statistics retained; generic UI lookup explicit OfflineUi when assignable, otherwise null'}else{'1288 / 1289 statistics sinks;generic UI lookup default(T)'}),'constants explicit BattleDefault row at table lookup; original getter arithmetic/control flow retained',
       $(if($bootstrapMode){'19BA5 external logging callback for observations; action/turn IL unchanged'}else{'No logging observer'}),
       $(if($PreservePve){'334F original literal tower-mode mapping retained; unrelated coroutine-driven tower DB-cache allocation omitted'}else{'Original PvP host boundaries'}),
       $(if($bootstrapMode){'0549 playground target-release / area-preview rendering sink;0859/085A BattleAreaBuffGridEffect rendering sinks'}else{'No playground injection'}),
       $(if($bootstrapMode){'Explicit PackManager Unity host instance with null entered PvP story pack; original singleton and IsHiddenPack retained; cached pointer sentinel only used by managed null checks'}else{'No PackManager injection'}),
       $(if($bootstrapMode){'Independent native display playdata; original1046/1118 auto-skill reservation with null UI; process GetRound references native engine TurnInfo; later turns explicitly clone native machine playdata graph with original F13 roots before auto-selection; full client presentation replay/timing not claimed'}else{'No automatic-skill display preparation'}),
       'numeric cctor retains original decimal arrays; irrelevant external path/log initialization omitted')
       scope='Original method-body audit only; per-phase output files identify actual executed paths and host limitations.' } |
       ConvertTo-Json -Depth 9 | Set-Content -LiteralPath (Join-Path $Base 'source-index.json') -Encoding utf8
    Write-Output ('Built original complete receiver oracle; {0} unchanged methods' -f $unchanged.Count)
    if (!$Run) { return }
}
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class NativeActionResolver {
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
[NativeActionResolver]::DirectoryPath = $managed
[NativeActionResolver]::Register()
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
    $type=if($class -eq 'EnergyGuard'){$shieldType}elseif($class -eq 'WoundedAddBuff'){$module.ResolveMethod(0x06001403).DeclaringType}else{$parentType}
    $effect=New-Raw $type
    $parentType.GetField('OfflineBuffRow',$flags).SetValue($effect,$row)
    Set-Alias $effect 's_6dea6b85' $target
    Set-Alias $effect 's_08c5d9d7' $target
    Set-Alias $effect 's_44850605' 1
    return ,$effect
}
$manager=New-Raw $managerType
$turnManagerField=$managerType.GetField('_battleTurnManager',$flags)
$turnManagerField.SetValue($manager,(New-Raw $turnManagerField.FieldType))
$managerType.GetField('OfflineInstance',$static).SetValue($null,$manager)
$userType=$module.ResolveMethod(0x06019246).ReturnType
$module.ResolveMethod(0x06019246).DeclaringType.GetField('OfflineUser',$static).SetValue($null,[Activator]::CreateInstance($userType))
if($Phase -eq 'receiver') {
$cases=[Collections.Generic.List[object]]::new()
foreach($hp in @(0,30,1000)) { foreach($damage in @(0,25,1200)) { foreach($attack in @(0,1)) {
foreach($immune in @(0,7,8)) { foreach($protection in @($false,$true)) { foreach($bypass in @($false,$true)) {
foreach($shieldValue in @(0,20,2000)) { foreach($reactiveValue in @(0,11)) {
    $engine=New-Engine
    $actor=New-Unit 1000 $attack 1 1 $engine
    $target=New-Unit $hp 0 $(if($protection){8}else{1}) 2 $engine
    Invoke-Token 0x06000E1B $target @([long]7) | Out-Null
    if($immune) { $buff=New-Buff $target 'BuffParent' $immune; (Get-Alias $target 's_d7c5b6d6').Add($buff) }
    $shield=$null
    if($shieldValue) {
        $shield=New-Buff $target 'EnergyGuard' 0
        Invoke-Token 0x060013F0 $shield @([long]$shieldValue) | Out-Null
        (Get-Alias $target 's_2cf49ae8').Add($shield)
        (Get-Alias $target 's_82ad4fce').Add($shield)
        (Get-Alias $target 's_934d5fe1').Add($shield)
    }
    $meta=[Activator]::CreateInstance($metadataType)
    $meta=Update-Struct $meta 's_fd2e4001' $bypass
    $meta=Update-Struct $meta 's_f188369d' 0
    $listField=$metadataType.GetField($aliases.s_50034c19,$flags)
    $list=[Activator]::CreateInstance($listField.FieldType)
    if($reactiveValue) {
        $reactive=New-Raw $listField.FieldType.GetGenericArguments()[0]
        $reactive=Update-Struct $reactive 's_a9bead4e' ([long]$reactiveValue)
        $reactive=Update-Struct $reactive 's_6ee450b0' $actor
        $list.Add($reactive)
    }
    $listField.SetValue($meta,$list)
    $payload=$module.ResolveMethod(0x06000C53).Invoke(@([long]$damage,$actor,[int]101,$false,$target,$meta))
    $managerType.GetField('OfflineDisplayCalls',$static).SetValue($null,0)
    try { Invoke-Token 0x06000EC1 $target @($payload) | Out-Null }
    catch { Write-Output "EC1 failed hp=$hp damage=$damage attack=$attack immune=$immune protection=$protection bypass=$bypass shield=$shieldValue reactive=$reactiveValue"; throw }
    $stored=Get-Alias $target 's_a628d8c2'
    $cases.Add(@{hp=$hp;damage=$damage;attack_type=$attack;immune=$immune;protection=$protection;bypass=$bypass;shield=$shieldValue;reactive=$reactiveValue;
        after_hp=(Invoke-Token 0x06000E52 $target);last_damage=(Invoke-Token 0x06000E1A $target);
        hp_damage=(Get-Alias $stored 's_1a356dd6');absorbed_display=(Get-Alias $stored 's_96090d44');
        shield_after=$(if($shield){Invoke-Token 0x060013EF $shield}else{0});shield_count=(Get-Alias $target 's_2cf49ae8').Count;
        active_shield_count=@((Get-Alias $target 's_82ad4fce')|Where-Object {$_.GetType() -eq $shieldType}).Count;
        maker_zero_shield_count=@((Get-Alias $target 's_934d5fe1')|Where-Object {$_.GetType() -eq $shieldType}).Count;
        actor_total=(Invoke-Token 0x06000E18 $actor);display_calls=$managerType.GetField('OfflineDisplayCalls',$static).GetValue($null)})
} } } } } } } }
@{kind='Complete original EC1 and shield receiver IL';cases=$cases.ToArray();game_requests=0;settlement_inputs=0} |
    ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $Base 'receiver-output.json') -Encoding utf8
Write-Output "Exported $($cases.Count) complete original EC1 cases"
return
}
$settingsInput=Get-Content -LiteralPath (Join-Path $Base 'settings-input.json') -Raw -Encoding utf8 | ConvertFrom-Json
$constantsType=$module.ResolveMethod(0x06002E08).DeclaringType
$settingsField=$constantsType.GetField('OfflineBattleDefault',$static)
$parser=$settingsField.FieldType.GetProperty('Parser').GetValue($null)
$settings=$parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]])).Invoke($parser,(,[Convert]::FromBase64String($settingsInput.row_pb)))
$settingsField.SetValue($null,$settings)
$guildGetter=$module.ResolveMethod(0x06003631)
$guildField=$guildGetter.DeclaringType.GetField('OfflineGuildRaidDefault',$static)
$guildParser=$guildField.FieldType.GetProperty('Parser').GetValue($null)
$guild=$guildParser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]])).Invoke($guildParser,(,[Convert]::FromBase64String($settingsInput.guild_row_pb)))
$guildField.SetValue($null,$guild)
if($Phase -eq 'reactive') {
    $cases=[Collections.Generic.List[object]]::new()
    foreach($primaryAttack in @(0,1)) { foreach($reactiveAttack in @(0,1)) { foreach($immune in @(0,7,8)) {
    foreach($multiplier in @(.25,1.0,1.999)) { foreach($shieldValue in @(0,40)) {
        $engine=New-Engine
        $actor=New-Unit 1000 $primaryAttack 0 1 $engine
        $target=New-Unit 1000 0 0 2 $engine
        $reactiveCreator=New-Unit 1000 $reactiveAttack 0 1 $engine
        Invoke-Token 0x06000E1B $target @([long]7) | Out-Null
        if($immune) { $buff=New-Buff $target 'BuffParent' $immune; (Get-Alias $target 's_d7c5b6d6').Add($buff) }
        $shield=$null
        if($shieldValue) {
            $shield=New-Buff $target 'EnergyGuard'
            Invoke-Token 0x060013F0 $shield @([long]$shieldValue) | Out-Null
            foreach($alias in @('s_2cf49ae8','s_82ad4fce','s_934d5fe1')){(Get-Alias $target $alias).Add($shield)}
        }
        $list=Invoke-Token 0x06000DBB $target
        $reactive=New-Raw $list.GetType().GetGenericArguments()[0]
        $row=[Activator]::CreateInstance($module.ResolveMethod(0x06001352).ReturnType)
        $row.Id=2; $row.ClassType='HitCountReactiveBuff'; $row.StatType=3+$reactiveAttack; $row.BuffValue=$multiplier; $row.OverLapCount=1
        $parentType.GetField('OfflineBuffRow',$flags).SetValue($reactive,$row)
        Set-Alias $reactive 's_08c5d9d7' $reactiveCreator
        Set-Alias $reactive 's_6dea6b85' $target
        Set-Alias $reactive 's_44850605' 1
        Invoke-Token 0x0600133C $reactive @([double]$multiplier) | Out-Null
        $list.Add($reactive)
        $constructor=$module.ResolveMethod(0x06000C52)
        $eventType=[Enum]::ToObject($constructor.GetParameters()[8].ParameterType,0)
        try {$payload=$constructor.Invoke(@([long]25,$actor,[int]101,[int]0,[int]$primaryAttack,$false,$false,$target,$eventType))}
        catch {Write-Output "Reactive payload failed primary=$primaryAttack reactive=$reactiveAttack immune=$immune multiplier=$multiplier";throw}
        $metadata=Get-Alias $payload 's_d8d4f840'
        $reactiveAmounts=@((Get-Alias $metadata 's_50034c19') | ForEach-Object {Get-Alias $_ 's_a9bead4e'})
        Invoke-Token 0x06000EC1 $target @($payload) | Out-Null
        $stored=Get-Alias $target 's_a628d8c2'
        $cases.Add(@{primary_attack=$primaryAttack;reactive_attack=$reactiveAttack;immune=$immune;multiplier=$multiplier;shield=$shieldValue;
            target_defense=(Invoke-Token 0x06000E4F $target @([int]$reactiveAttack));
            default_def_max=$settings.DefMax;default_def_min=$settings.DefMin;
            reactive_amounts=$reactiveAmounts;after_hp=(Invoke-Token 0x06000E52 $target);last_damage=(Invoke-Token 0x06000E1A $target);
            hp_damage=(Get-Alias $stored 's_1a356dd6');shield_after=$(if($shield){Invoke-Token 0x060013EF $shield}else{0});shield_count=(Get-Alias $target 's_2cf49ae8').Count})
    } } } } }
    @{kind='Original C52/C4A/C4B/1091/108D/108E and complete EC1';cases=$cases.ToArray();game_requests=0;settlement_inputs=0} |
        ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $Base 'reactive-output.json') -Encoding utf8
    Write-Output "Exported $($cases.Count) complete original reactive-to-receiver cases"
}
if($Phase -in @('normal','counter')) {
    $cases=[Collections.Generic.List[object]]::new()
    foreach($attack in @(0,1)) { foreach($immune in @(0,7,8)) { foreach($shieldValue in @(0,40,200)) {
    foreach($repeatVisits in @(1,2)) { foreach($counterSubtype in $(if($Phase -eq 'counter'){@(0,10,11,12)}else{@(-1)})) {
        $engine=New-Engine
        $actor=New-Unit 1000 $attack 0 1 $engine
        $target=New-Unit 1000 0 0 2 $engine
        if($immune) { $buff=New-Buff $target 'BuffParent' $immune; (Get-Alias $target 's_d7c5b6d6').Add($buff) }
        if($counterSubtype -ge 0){
            $counter=New-Buff $target 'WoundedAddBuff' $counterSubtype
            $counterRow=$parentType.GetField('OfflineBuffRow',$flags).GetValue($counter)
            $counterRow.Id=3;$counterRow.StatType=3;$counterRow.OwnerType=0;$counterRow.BuffValue=0.25;$counterRow.OverLapCount=1
            Invoke-Token 0x06001343 $counter @($engine)|Out-Null
            (Get-Alias $target 's_4c0c23ec').Add($counter)
            (Get-Alias $target 's_82ad4fce').Add($counter)
            (Get-Alias $target 's_934d5fe1').Add($counter)
        }
        $shield=$null
        if($shieldValue) {
            $shield=New-Buff $target 'EnergyGuard'
            Invoke-Token 0x060013F0 $shield @([long]$shieldValue) | Out-Null
            foreach($alias in @('s_2cf49ae8','s_82ad4fce','s_934d5fe1')){(Get-Alias $target $alias).Add($shield)}
        }
        $normalMethod=$module.ResolveMethod(0x0600107B)
        $targets=[Activator]::CreateInstance($normalMethod.GetParameters()[1].ParameterType)
        for($visit=0;$visit -lt $repeatVisits;$visit++){$targets.Add($target)}
        try {Invoke-Token 0x0600107B $null @($actor,$targets,$engine) | Out-Null}
        catch {Write-Output "Normal action failed attack=$attack immune=$immune shield=$shieldValue visits=$repeatVisits";throw}
        $cases.Add(@{attack_type=$attack;immune=$immune;shield=$shieldValue;visits=$repeatVisits;counter_subtype=$counterSubtype;
            after_hp=(Invoke-Token 0x06000E52 $target);last_damage=(Invoke-Token 0x06000E1A $target);
            actor_hp=(Invoke-Token 0x06000E52 $actor);actor_last_damage=(Invoke-Token 0x06000E1A $actor);
            chain=(Invoke-Token 0x06000D63 $target);shield_after=$(if($shield){Invoke-Token 0x060013EF $shield}else{0});
            shield_count=(Get-Alias $target 's_2cf49ae8').Count;active_shield_count=@((Get-Alias $target 's_82ad4fce')|Where-Object {$_.GetType() -eq $shieldType}).Count})
    } } } } }
    @{kind='Whole original normal action107B with original damage/receiver/counter/hit/chain phases';cases=$cases.ToArray();game_requests=0;settlement_inputs=0} |
        ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $Base ($Phase+'-output.json')) -Encoding utf8
    Write-Output "Exported $($cases.Count) complete original normal action cases"
}
