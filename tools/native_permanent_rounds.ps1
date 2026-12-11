param([switch]$Build,[switch]$Run,[switch]$ReuseActionHost,[switch]$Session,[switch]$ValidateOnly,[string]$InputPath='',
      [int]$Case=1,[int]$MaxTurns=200,
      [ValidateRange(1,2147483647)][int]$Seed=13631,
      [ValidateRange(0,1000)][int]$HuntLevel=0,[ValidateRange(1,5)][int]$PartySize=5,
      [ValidateRange(1,2147483647)][int]$PackId=1,
      [int[]]$TeamSizes=@(),
      [string]$Base='local-validation/2026-11-17/event-combat/native')
$ErrorActionPreference='Stop'
if($Session -or $ValidateOnly){[Console]::InputEncoding=[Text.UTF8Encoding]::new($false);[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)}
$oracle=Join-Path $Base 'permanent-rounds.dll'
if($Build){
    # First build the mode-preserving action host with its complete IL audit.
    if($ReuseActionHost){
        $audit=Get-Content (Join-Path $Base 'source-index.json') -Raw|ConvertFrom-Json
        $actual=(Get-FileHash (Join-Path $Base 'pve-action-oracle.dll') -Algorithm SHA256).Hash
        if(-not $audit.preserve_pve_mode_and_statistics -or $actual -cne $audit.oracle_sha256){throw 'The reused PvE action host does not match its IL audit'}
        Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
    }else{
        & "$PSScriptRoot/native_battle_actions.ps1" -Build -PreservePve -InputAssembly (Join-Path $Base 'bootstrap-native.dll') -OraclePath (Join-Path $Base 'pve-action-oracle.dll') -Base $Base
    }
    $m=[dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path (Join-Path $Base 'pve-action-oracle.dll')).Path)
    $op=[dnlib.DotNet.Emit.OpCodes]
    $deckGetter=$m.ResolveToken([uint32]0x06002DF5)
    if($deckGetter.MethodSig.RetType.FullName -ne 'Proto.Design.pack1.BattleDeckTable'){throw 'BattleDeck IO return type changed'}
    $slot=[dnlib.DotNet.FieldDefUser]::new('OfflineBattleDeck',[dnlib.DotNet.FieldSig]::new($deckGetter.MethodSig.RetType),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $deckGetter.DeclaringType.Fields.Add($slot)
    $id=@($m.Find('Proto.Design.pack1.BattleDeckTable',$false).Properties|Where-Object Name -eq 'Id')[0].GetMethod
    $body=[dnlib.DotNet.Emit.CilBody]::new()
    $fail=[dnlib.DotNet.Emit.Instruction]::Create($op::Ldnull)
    foreach($i in @(
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$slot),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Callvirt,$id),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_0),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Bne_Un,$fail),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$slot),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ret),$fail,
        [dnlib.DotNet.Emit.Instruction]::Create($op::Throw))){$body.Instructions.Add($i)}
    $deckGetter.Body=$body
    $fieldGetter=$m.ResolveToken([uint32]0x06004ED0)
    $fieldSlot=[dnlib.DotNet.FieldDefUser]::new('OfflineInstance',[dnlib.DotNet.FieldSig]::new($fieldGetter.MethodSig.RetType),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $fieldGetter.DeclaringType.Fields.Add($fieldSlot)
    $fieldGetter.Body=[dnlib.DotNet.Emit.CilBody]::new()
    $fieldGetter.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$fieldSlot))
    $fieldGetter.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    # 19782 is the persisted/local deck IO boundary, outside battle rules.
    # Supply an explicit per-team dictionary instead of reading Unity prefs.
    $huntDeck=$m.ResolveToken([uint32]0x06019782)
    $deckMapSig=[dnlib.DotNet.GenericInstSig]::new(
        [dnlib.DotNet.ClassSig]::new($m.CorLibTypes.GetTypeRef('System.Collections.Generic','Dictionary`2')),
        [dnlib.DotNet.TypeSig[]]@($m.CorLibTypes.Int32,$huntDeck.MethodSig.RetType))
    $deckMap=[dnlib.DotNet.FieldDefUser]::new('OfflineHuntDecks',[dnlib.DotNet.FieldSig]::new($deckMapSig),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $huntDeck.DeclaringType.Fields.Add($deckMap)
    $deckMapType=[dnlib.DotNet.TypeSpecUser]::new($deckMapSig)
    $itemSig=[dnlib.DotNet.MethodSig]::CreateInstance([dnlib.DotNet.GenericVar]::new(1),[dnlib.DotNet.GenericVar]::new(0))
    $itemGet=[dnlib.DotNet.MemberRefUser]::new($m,'get_Item',$itemSig,$deckMapType)
    $huntDeck.Body=[dnlib.DotNet.Emit.CilBody]::new()
    foreach($i in @(
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$deckMap),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_1),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Callvirt,$itemGet),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ret))){$huntDeck.Body.Instructions.Add($i)}
    # This IO slot contains the current mode's selected, ban-filtered saved
    # queues. Original ED7 validates levels and the original ED3 cursor and
    # auto-skill logic still consume them. No attack/selection IL is replaced.
    $queueGet=$m.ResolveToken([uint32]0x060007DF)
    $queueSlot=[dnlib.DotNet.FieldDefUser]::new('OfflineCostumeQueues',[dnlib.DotNet.FieldSig]::new($queueGet.MethodSig.RetType),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $queueGet.DeclaringType.Fields.Add($queueSlot)
    $queueGet.Body=[dnlib.DotNet.Emit.CilBody]::new()
    $queueGet.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$queueSlot))
    $queueGet.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    $huntCacheCtor=$huntDeck.DeclaringType.FindStaticConstructor()
    if($huntCacheCtor){
        $huntCacheCtor.Body=[dnlib.DotNet.Emit.CilBody]::new()
        $huntCacheCtor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    }
    $packetCaptures=@()
    $endBuilder=$m.ResolveToken([uint32]0x06019129)
    $packGet=@($endBuilder.Body.Instructions|Where-Object{
        $_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.DeclaringType.FullName -eq 'PackManager' -and
        $_.Operand.MethodSig.RetType.FullName -eq 'System.Int32'})[0].Operand
    if($packGet){$packGet=$m.ResolveToken([uint32]$packGet.MDToken.Raw)}
    if(-not $packGet){throw 'Packet pack ID IO getter absent'}
    $packIdSlot=[dnlib.DotNet.FieldDefUser]::new('OfflinePackId',[dnlib.DotNet.FieldSig]::new($m.CorLibTypes.Int32),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $packGet.DeclaringType.Fields.Add($packIdSlot)
    $packGet.Body=[dnlib.DotNet.Emit.CilBody]::new()
    $packGet.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$packIdSlot))
    $packGet.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    foreach($spec in @(@(0x06019124,0x0205,'BattleStartRequest','OfflineBattleStart'),
                       @(0x06019129,0x01CA,'BattleEndRequest','OfflineBattleEnd'))){
        $builder=$m.ResolveToken([uint32]$spec[0])
        $requestField=@($builder.Body.Instructions|Where-Object{
            $_.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Stfld -and
            $_.Operand.FieldSig.Type.FullName -eq ('Proto.Net.'+$spec[2])})[0].Operand
        if(-not $requestField){throw ('Packet request field absent: '+$spec[2])}
        foreach($handler in $builder.Body.ExceptionHandlers){
            foreach($bound in @($handler.TryStart,$handler.TryEnd,$handler.HandlerStart,$handler.HandlerEnd,$handler.FilterStart)){
                if($null -ne $bound -and $bound.Offset -ge $spec[1]){throw 'Packet handler crosses the transport boundary'}
            }
        }
        $capture=[dnlib.DotNet.FieldDefUser]::new($spec[3],[dnlib.DotNet.FieldSig]::new($requestField.FieldSig.Type),[dnlib.DotNet.FieldAttributes]'Public,Static')
        $builder.DeclaringType.Fields.Add($capture)
        $prefix=@($builder.Body.Instructions|Where-Object{$_.Offset -lt $spec[1]})
        if(-not $prefix.Count){
            throw 'Packet transport boundary absent'
        }
        $transport=$builder.Body.Instructions[$prefix.Count]
        if($transport.Operand.MethodSig.RetType.FullName -ne 'BDNetwork.NetworkManager'){throw 'Packet transport boundary changed'}
        for($i=0;$i -lt $prefix.Count;$i++){
            $ins=$prefix[$i]
            if($ins.Operand -is [dnlib.DotNet.IMethod] -and $ins.Operand.MDToken.Raw -eq 0x06019CD6){
                # Two pure warning-string callbacks in the start builder.
                if($prefix[$i-4].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Ldc_I4_2 -or
                   $prefix[$i-3].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Ldloc_0 -or
                   $prefix[$i-2].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Ldftn -or
                   $prefix[$i-1].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Newobj){throw 'Packet warning log shape changed'}
                for($j=$i-4;$j -le $i;$j++){$prefix[$j].OpCode=$op::Nop;$prefix[$j].Operand=$null}
            }
            # Original seq construction is left to the real transport. No
            # offline builder accesses the global network/session sequence.
            if($ins.Operand -is [dnlib.DotNet.IMethod] -and $ins.Operand.FullName -match '::set_Seq\('){
                if($prefix[$i-1].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Call){throw 'Unexpected sequence getter'}
                $prefix[$i-1].OpCode=$op::Ldc_I4_0;$prefix[$i-1].Operand=$null
            }
            # Telemetry and string logs have no gameplay inputs or outputs.
            $presentation=if($spec[0] -eq 0x06019124){
                ($ins.Offset -ge 0x0006 -and $ins.Offset -lt 0x002F) -or ($ins.Offset -ge 0x01EE)
            }else{($ins.Offset -ge 0x0194 -and $ins.Offset -lt 0x01AB)}
            if($presentation){$ins.OpCode=$op::Nop;$ins.Operand=$null}
        }
        while($builder.Body.Instructions.Count -gt $prefix.Count){$builder.Body.Instructions.RemoveAt($prefix.Count)}
        foreach($i in @(
            [dnlib.DotNet.Emit.Instruction]::Create($op::Ldloc_0),
            [dnlib.DotNet.Emit.Instruction]::Create($op::Ldfld,$requestField),
            [dnlib.DotNet.Emit.Instruction]::Create($op::Stsfld,$capture),
            [dnlib.DotNet.Emit.Instruction]::Create($op::Ret))){$builder.Body.Instructions.Add($i)}
        $packetCaptures+=@{token=('0x{0:X8}' -f $spec[0]);request=$spec[2];boundary=('0x{0:X4}' -f $spec[1]);original_gameplay_prefix=$true}
    }
    $displaySinks=@()
    # Observe the original confirmed-death branch, after1081 and after all
    # original auto-resurrection early returns. No HP/result/RNG IL changes.
    # Snapshot HP alone loses units revived or removed later in the battle.
    $die=$m.ResolveToken([uint32]0x06000ECB)
    $deathCalls=@($die.Body.Instructions|Where-Object{$_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.MDToken.Raw -eq 0x06001081})
    if($deathCalls.Count -ne 1 -or $deathCalls[0].Offset -ne 0x00DF){throw 'Original confirmed-death event branch changed'}
    $observerSig=[dnlib.DotNet.GenericInstSig]::new([dnlib.DotNet.ClassSig]::new($m.CorLibTypes.GetTypeRef('System','Action`1')),[dnlib.DotNet.TypeSig[]]@($m.CorLibTypes.Object))
    $observer=[dnlib.DotNet.FieldDefUser]::new('OfflineDeathObserver',[dnlib.DotNet.FieldSig]::new($observerSig),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $die.DeclaringType.Fields.Add($observer)
    $invoke=[dnlib.DotNet.MemberRefUser]::new($m,'Invoke',[dnlib.DotNet.MethodSig]::CreateInstance($m.CorLibTypes.Void,[dnlib.DotNet.GenericVar]::new(0)),[dnlib.DotNet.TypeSpecUser]::new($observerSig))
    $at=$die.Body.Instructions.IndexOf($deathCalls[0])+1
    foreach($i in @([dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$observer),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_0),[dnlib.DotNet.Emit.Instruction]::Create($op::Callvirt,$invoke))){$die.Body.Instructions.Insert($at++,$i)}
    # 1260 is exactly one original actor/action including its post-action
    # effects. Original display AB8 clears the death dictionary between
    # actor actions; an observer-only marker preserves that dedup boundary.
    $actor=$m.ResolveToken([uint32]0x06001260)
    $actionSig=[dnlib.DotNet.ClassSig]::new($m.CorLibTypes.GetTypeRef('System','Action'))
    $actionObserver=[dnlib.DotNet.FieldDefUser]::new('OfflineActionObserver',[dnlib.DotNet.FieldSig]::new($actionSig),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $actor.DeclaringType.Fields.Add($actionObserver)
    $actionInvoke=[dnlib.DotNet.MemberRefUser]::new($m,'Invoke',[dnlib.DotNet.MethodSig]::CreateInstance($m.CorLibTypes.Void),$actionSig.TypeDefOrRef)
    $actor.Body.Instructions.Insert(0,[dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$actionObserver))
    $actor.Body.Instructions.Insert(1,[dnlib.DotNet.Emit.Instruction]::Create($op::Callvirt,$actionInvoke))
    $warning=$m.ResolveToken([uint32]0x06019BA8)
    if($warning.Body.Instructions.Count -ne 3 -or $warning.Body.Instructions[1].Operand.FullName -ne 'System.Void UnityEngine.Debug::LogWarning(System.Object)'){
        throw 'Unity warning sink changed'
    }
    $warning.Body=[dnlib.DotNet.Emit.CilBody]::new()
    $warning.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    $displaySinks+='0x06019BA8'
    # E9C's original dodge decision/RNG is already complete before this
    # Action<StringBuilder> diagnostic logger. Its Unity/file-log static
    # constructor is deliberately absent offline; do not acquire its null
    # logging lock. Keep E9C, its return value and all battle IL unchanged.
    $diagnostic=$m.ResolveToken([uint32]0x06019CD6)
    if($diagnostic.MethodSig.RetType.FullName -ne 'System.Void' -or
       $diagnostic.MethodSig.Params.Count -ne 2 -or
       $diagnostic.MethodSig.Params[1].FullName -ne 'System.Action`1<System.Text.StringBuilder>' -or
       -not @($diagnostic.Body.Instructions|Where-Object{$_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.FullName -eq 'System.Void System.Threading.Monitor::Enter(System.Object,System.Boolean&)'}).Count){
        throw 'Original StringBuilder diagnostic logger changed'
    }
    $diagnostic.Body=[dnlib.DotNet.Emit.CilBody]::new()
    $diagnostic.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    $displaySinks+='0x06019CD6'
    # Keep OnBattleStartRequestComplete's full preparation/corrections. Its
    # final UI activation/DoTurnStart schedules the same125C entry that this
    # host invokes explicitly after preparation, without Unity coroutines.
    $accepted=$m.ResolveToken([uint32]0x060006F8)
    $tail=@($accepted.Body.Instructions|Where-Object{$_.Offset -ge 0x02AE -and $_.Offset -lt 0x02D2})
    if($tail.Count -ne 11 -or $tail[-1].Operand.Name -ne 'DoTurnStart'){throw 'Battle-start UI scheduler tail changed'}
    foreach($instruction in $tail){$instruction.OpCode=$op::Nop;$instruction.Operand=$null}
    foreach($type in $m.GetTypes()){
        if($type.FullName -notin @('BattleUI_FieldBattle','BattleUI_EvilCastle','BattleUI_EventBattle','BattleUI_MonsterHunt','BattleUIBase')){continue}
        foreach($method in $type.Methods){
            # 090B7 only dispatches RefreshMy/EnemyCharInfoCard. The battle
            # reservation has already been applied by E68 before this UI sink.
            if($method.Name -notin @('SetBubble','RefreshCharInfoCard','RefreshEnemyCharInfoList','RefreshMyCharInfoList','RefreshHUDUI') -or -not $method.HasBody){continue}
            if($method.MethodSig.RetType.FullName -ne 'System.Void'){throw 'Unexpected presentation sink return type'}
            $displaySinks+=('0x{0:X8}' -f $method.MDToken.Raw)
            $method.Body=[dnlib.DotNet.Emit.CilBody]::new()
            $method.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
        }
    }
    . "$PSScriptRoot/native_source_statistics.ps1"
    $statisticsAudit=Add-OfflineSourceStatisticsObserver $m
    $m.Assembly.Name='BD2OfflinePermanentRounds'
    $options=[dnlib.DotNet.Writer.ModuleWriterOptions]::new($m)
    $options.MetadataOptions.Flags=[dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $m.Write($oracle,$options)
    # Only the pre-request local auto-selection entropy crosses this IO
    # boundary. Original1045 retains its inclusive probability comparison;
    # the battle engine still uses each real BattleStart server seed.
    $unitySource='E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\UnityEngine.CoreModule.dll'
    $unitySourceHash=(Get-FileHash $unitySource -Algorithm SHA256).Hash
    $sourceAudit=Get-Content (Join-Path $Base 'source-index.json') -Raw|ConvertFrom-Json
    if($unitySourceHash -cne $sourceAudit.external_unity_rng.input_sha256){throw 'Installed Unity selection boundary changed'}
    $u=[dnlib.DotNet.ModuleDefMD]::Load($unitySource)
    $random=$u.Find('UnityEngine.Random',$false);$range=$u.ResolveToken([uint32]0x060017C5)
    if($range.Name -ne 'RandomRangeInt'){throw 'Original local selection IO changed'}
    $rangeSig=[dnlib.DotNet.GenericInstSig]::new([dnlib.DotNet.ClassSig]::new($u.CorLibTypes.GetTypeRef('System','Func`3')),
        [dnlib.DotNet.TypeSig[]]@($u.CorLibTypes.Int32,$u.CorLibTypes.Int32,$u.CorLibTypes.Int32))
    $rangeSlot=[dnlib.DotNet.FieldDefUser]::new('OfflineFieldRange',[dnlib.DotNet.FieldSig]::new($rangeSig),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $random.Fields.Add($rangeSlot)
    $rangeInvoke=[dnlib.DotNet.MemberRefUser]::new($u,'Invoke',[dnlib.DotNet.MethodSig]::CreateInstance([dnlib.DotNet.GenericVar]::new(2),
        [dnlib.DotNet.GenericVar]::new(0),[dnlib.DotNet.GenericVar]::new(1)),[dnlib.DotNet.TypeSpecUser]::new($rangeSig))
    $range.ImplAttributes=[dnlib.DotNet.MethodImplAttributes]::IL;$range.Body=[dnlib.DotNet.Emit.CilBody]::new()
    foreach($i in @([dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$rangeSlot),[dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_0),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_1),[dnlib.DotNet.Emit.Instruction]::Create($op::Callvirt,$rangeInvoke),[dnlib.DotNet.Emit.Instruction]::Create($op::Ret))){$range.Body.Instructions.Add($i)}
    $fieldUnity=Join-Path $Base 'unity-field-rng/UnityEngine.CoreModule.dll'
    $null=New-Item -ItemType Directory -Force (Split-Path $fieldUnity)
    $u.Write($fieldUnity);$u.Dispose()
    @{kind='Original field/tower IO host layered on audited action IL';
      input_sha256=(Get-FileHash (Join-Path $Base 'pve-action-oracle.dll') -Algorithm SHA256).Hash;
      oracle_sha256=(Get-FileHash $oracle -Algorithm SHA256).Hash;
      explicit_io=@('2DF5 supplied current common BattleDeck, checked deck ID','4ED0 supplied GameFieldManager singleton',
          '19782 supplied explicit per-team hunt decks; local-prefs holder initializer omitted',
          '7DF supplied current mode saved costume queues; original ED7 and cursor retained','Current real pack preserved; field/tower-specific UI display sinks only');
      source_statistics=$statisticsAudit;presentation_sinks=$displaySinks;packet_captures=$packetCaptures;
      death_event_observer=@{schema=1;confirmed_death='06000ECB:00DF after 06001081';action_boundary='06001260 entry';
          gameplay_instructions_preserved=$true;source_dictionary='06000AB5/06000AB8';getter_tokens=@('06000D22','06000D28','06000D49')};
      local_selection_io=@{source_sha256=$unitySourceHash;oracle_sha256=(Get-FileHash $fieldUnity -Algorithm SHA256).Hash;
          original_probability='06001045 unchanged';bounds=@(0,100);entropy='RandomNumberGenerator.GetInt32';replay='immutable original local selection draws';battle_seed='original BattleStart.BattleRandomSeed unchanged'};
      game_requests=0;settlement_inputs=0}|
        ConvertTo-Json -Depth 5|Set-Content (Join-Path $Base 'permanent-rounds-host.json') -Encoding utf8
    $m.Dispose()
}
if(-not $Run -and -not $Session -and -not $ValidateOnly){return}
if(($Session -or $ValidateOnly) -and -not $InputPath){throw 'A session requires explicit current input; frozen inputs are not a runtime fallback'}
$unity=[Reflection.Assembly]::LoadFrom((Resolve-Path (Join-Path $Base 'unity-field-rng/UnityEngine.CoreModule.dll')).Path)
$hostData=. "$PSScriptRoot/native_battle_bootstrap.ps1" -Run -TablesOnly -PassThru -Base $Base -OraclePath $oracle -InputPath $InputPath
$assembly=$hostData.assembly;$module=$assembly.ManifestModule;$aliases=$hostData.aliases
$flags=[Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
function Value($target,[string]$name){
    $actual=if($aliases.$name){$aliases.$name}else{$name}
    $field=$target.GetType().GetField($actual,$flags)
    if(-not $field){$field=$target.GetType().GetField(('<'+$actual+'>k__BackingField'),$flags)}
    if($field){return ,$field.GetValue($target)}
    return ,$target.GetType().GetProperty($actual,$flags).GetValue($target)
}
function New-HostObject($type){
    $obj=[Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
    $nativeBaseType=$type
    while($nativeBaseType){
        $pointer=$nativeBaseType.GetField('m_CachedPtr',$flags)
        if($pointer){$pointer.SetValue($obj,[IntPtr]::new(1));break}
        $nativeBaseType=$nativeBaseType.BaseType
    }
    return ,$obj
}
function Static-Backing([uint32]$token){
    $il=$module.ResolveMethod($token).GetMethodBody().GetILAsByteArray()
    if($il.Length -ne 6 -or $il[0] -ne 0x7e -or $il[5] -ne 0x2a){throw 'Expected a pure static backing getter'}
    return $module.ResolveField([BitConverter]::ToInt32($il,1))
}
function Copy-List($type,$items){
    $list=[Activator]::CreateInstance($type)
    foreach($item in $items){$list.Add($item.psobject.BaseObject)}
    return ,$list
}
function Encode-NativeMessage($message){
    $message=$message.psobject.BaseObject
    $protobuf=@([AppDomain]::CurrentDomain.GetAssemblies()|Where-Object{$_.GetName().Name -eq 'Google.Protobuf'})[0]
    $extension=$protobuf.GetType('Google.Protobuf.MessageExtensions',$true)
    $serialize=$extension.GetMethod('ToByteArray',[type[]]@($protobuf.GetType('Google.Protobuf.IMessage',$true)))
    return @{type=$message.GetType().FullName;pb=[Convert]::ToBase64String($serialize.Invoke($null,@($message)))}
}
function Source-Initialization {
    $playing=[bool]$module.ResolveMethod(0x060005E4).Invoke($manager,@())
    if(-not $playing){throw 'Original IsBattlePlaying initialization was lost'}
    return @{contract='original_playing_005E5_before_BMT_NORMAL_v1';is_battle_playing=$playing;getter_il=$sourceGetterIL;setter_il=$sourceSetterIL}
}
$script:sourceStatistics=$null
function Write-Session($data){
    if($null -ne $script:sourceStatistics -and $data.kind -in @('round','terminal','change_team')){$data.source_statistics=$script:sourceStatistics.Proof}
    if($data.kind -in @('ready','round','terminal','change_team')){$data.source_initialization=Source-Initialization}
    [Console]::Out.WriteLine(($data|ConvertTo-Json -Depth 14 -Compress))
    [Console]::Out.Flush()
}
function Read-Session([string]$expected){
    $line=[Console]::In.ReadLine()
    if($null -eq $line){throw 'Session transport closed; no game request was sent by the native host'}
    $command=$line|ConvertFrom-Json
    if($command.command -cne $expected){throw ('Unexpected session command; expected '+$expected)}
    return $command
}
function Assert-CandidateSkills{
    $candidateIds=[Collections.Generic.HashSet[int]]::new()
    $ownUnique=[Collections.Generic.HashSet[int]]::new()
    if($inputData.runtime){
        $inBattle=[Collections.Generic.HashSet[long]]::new()
        foreach($entry in $inputData.runtime.teams){foreach($member in (Parse-NativeRow $entry).DeckInfo){$null=$inBattle.Add([long]$member.CharInvenIndex)}}
        $designIds=[Collections.Generic.HashSet[int]]::new()
        foreach($char in $raw.CharInfo.CharInfo){if($inBattle.Contains([long]$char.InvenIndex)){$null=$designIds.Add([int]$char.Id)}}
        foreach($row in $hostData.nativeRows.CharTable){if($designIds.Contains([int]$row.row.Id)){$null=$ownUnique.Add([int]$row.row.UniqueCharId)}}
    }
    foreach($costume in $raw.CostumeInfo.CostumeInfo){
        if(-not $inputData.runtime){$null=$candidateIds.Add([int]$costume.Id);continue}
        $design=$hostData.nativeRows.CostumeTable.Find([Predicate[object]]{param($x)[int]$x.row.Id -eq [int]$costume.Id}).row
        if($null -eq $design){throw 'Owned costume design missing'}
        if($ownUnique.Contains([int]$design.UseUniqueCharId)){$null=$candidateIds.Add([int]$costume.Id)}
    }
    $selectedDeck=Parse-NativeRow $selected.deck
    foreach($id in @($selectedDeck.CostumeId)+@($selectedDeck.CostumeId2)){if($id -gt 0){$null=$candidateIds.Add([int]$id)}}
    foreach($row in $hostData.nativeRows.CharTable){if($selectedDeck.CharId.Contains([int]$row.row.Id)){$null=$candidateIds.Add([int]$row.row.DefaultCostumeId)}}
    $skillGroups=[Collections.Generic.HashSet[int]]::new()
    $found=[Collections.Generic.HashSet[int]]::new()
    foreach($row in $hostData.nativeRows.CostumeTable){if($candidateIds.Contains([int]$row.row.Id)){$null=$skillGroups.Add([int]$row.row.SkillGroupId);$null=$found.Add([int]$row.row.Id)}}
    if($found.Count -ne $candidateIds.Count){throw 'Missing current candidate costume design'}
    $count=0
    foreach($row in $hostData.nativeRows.SkillTable){if($skillGroups.Contains([int]$row.row.GroupId)){
        if([double]$row.row.SkillUseRate -ne 1.0 -and [int]$inputData.runtime.mode -notin @(1,2,4,5)){throw 'Non-guaranteed Unity auto-skill RNG requires a separate exact runtime'}
        $count++
    }}
    if(-not $count){throw 'No current candidate skills validated'}
    return $count
}
function Snapshot([switch]$Display){
    $turn=Value $engine 's_e6098b94'
    $teams=@{}
    foreach($name in @('red','blue')){
        $play=if($Display){$displayPlays[$name]}else{$module.ResolveMethod(0x060011FA).Invoke($engine,@($teamsEnum[$name]))}
        $roster=Value $play 's_4b1306d7'
        $units=@()
        foreach($u in $roster){
            if((Value $u 'CharId') -le 0){continue}
            $units+=@{char=[int](Value $u 'CharId');position=[int](Value $u 'GridIndex');
                unique_index=[int](Value $u 'UniqueIndex');inventory=[long](Value $u 's_bcd7f5cc');
                hp=$module.ResolveMethod(0x06000E52).Invoke($u,@());
                costume=[int](Value $u 'CostumeId');current=[int](Value $u 's_be53baa4')}
        }
        $teams[$name]=@{sp=$module.ResolveMethod(0x06000F8D).Invoke($play,@());units=$units}
    }
    return @{turn=[int](Value $turn 's_5a850e66');result=[int](Value $turn 's_aa2710e8');teams=$teams;
        hunt_team=[int](Value $engine 's_4731dcf3');hunt_teams=[int](Value $engine 's_3c691612');
        hunt_weak_state=[int](Value $engine 's_1ebd0497')}
}
function Project-Display{
    $projection=[OfflineNativeDisplayProjectionV1]::new($engine,$manager,$module.ResolveMethod(0x06000F13))
    $before=$projection.Fingerprint($engine)
    $plays=[object[]]@('red','blue'|ForEach-Object{$module.ResolveMethod(0x060011FA).Invoke($engine,@($teamsEnum[$_]))})
    $copied=$projection.Clone($plays)
    if($projection.Fingerprint($plays) -ne $projection.Fingerprint($copied) -or -not $projection.AllMutableCopiesAreIndependent()){
        throw 'PvE display projection did not preserve an independent complete managed graph'
    }
    $null=$projection.VerifyClonedCollectionLookups()
    for($i=0;$i -lt 2;$i++){
        $name=@('red','blue')[$i]
        $previousByInventory=@{}
        foreach($u in (Value $displayPlays[$name] 's_4b1306d7')){
            $inventoryIndex=[long](Value $u 's_bcd7f5cc')
            if($inventoryIndex -gt 0){$previousByInventory[$inventoryIndex]=$u}
        }
        foreach($u in (Value $copied[$i] 's_4b1306d7')){
            $inventoryIndex=[long](Value $u 's_bcd7f5cc')
            $previous=$previousByInventory[$inventoryIndex]
            if($null -ne $previous){
                $cursor=$module.ResolveMethod(0x06000ED3).Invoke($previous,@())
                $null=$module.ResolveMethod(0x06000ED4).Invoke($u,@($cursor))
            }
        }
        $module.ResolveField($(if($name -eq 'red'){0x04000571}else{0x04000572})).SetValue($manager,$copied[$i])
        $displayPlays[$name]=$copied[$i]
    }
    if($before -ne $projection.Fingerprint($engine)){throw 'Display projection mutated authoritative PvE state'}
    return @{cloned_units=$projection.ClonedUnits;independent_mutable_objects=$projection.ClonedObjects;engine_unchanged=$true}
}
$observations=[Collections.Generic.List[object]]::new()
$packets=[Collections.Generic.List[object]]::new()
$deathEvents=[Collections.Generic.List[object]]::new()
$script:deathRound=0;$script:deathBatch=0
$selectionDraws=[Collections.Generic.List[int]]::new();$script:selectionCursor=0;$script:selectionReplay=@()
try{
    $inputData=$hostData.inputData
    if(-not $inputData.party){throw 'Supply an explicit party source'}
    if($Case -lt 1 -or $Case -gt $inputData.cases.Count){throw 'Case outside exported input'}
    $selected=$inputData.cases[$Case-1]
    if($HuntLevel){
        if($selected.mode -ne 'MonsterHunt'){throw 'HuntLevel requires a hunt case'}
        $selected.level=$HuntLevel
    }
    $manager=$hostData.manager
    $managerType=$manager.GetType()
    # Unity owns construction of this MonoBehaviour. Recreate only its empty
    # managed collection storage; gameplay initialization remains original IL.
    foreach($field in $managerType.GetFields($flags)){
        $type=$field.FieldType
        if($field.IsStatic -or -not $type.IsGenericType -or $null -ne $field.GetValue($manager)){continue}
        if($type.GetGenericTypeDefinition().FullName -in @('System.Collections.Generic.List`1','System.Collections.Generic.Dictionary`2','System.Collections.Generic.HashSet`1')){
            $field.SetValue($manager,[Activator]::CreateInstance($type))
        }
    }
    $engine=$module.ResolveMethod(0x06001278).Invoke([object[]]@())
    $deathObserver=[Action[object]]{
        param($unit)
        $side=[int]$module.ResolveMethod(0x06000D49).Invoke($unit,@())
        $unique=[int]$module.ResolveMethod(0x06000D22).Invoke($unit,@())
        $char=[int]$module.ResolveMethod(0x06000D28).Invoke($unit,@())
        if($side -notin @(1,2) -or $unique -le 0 -or $char -le 0){throw 'Original death event lacks real unit identity'}
        $deathEvents.Add(@{ordinal=$deathEvents.Count+1;turn=$script:deathRound;batch=$script:deathBatch;
            unique_index=$unique;char=$char;team=$side})
    }
    $module.ResolveMethod(0x06000ECB).DeclaringType.GetField('OfflineDeathObserver',$flags).SetValue($null,$deathObserver)
    $actionObserver=[Action]{$script:deathBatch++}
    $engine.GetType().GetField('OfflineActionObserver',$flags).SetValue($null,$actionObserver)
    $modeType=$engine.GetType().GetProperty($aliases.s_9ca15eab,$flags).PropertyType
    $mode=[Enum]::Parse($modeType,$selected.mode)
    Set-NativeField $engine 's_9ca15eab' $mode
    Set-NativeField $engine 's_6c799d87' ([int](Parse-NativeRow $selected.deck).Id)
    $towerStage=0
    if([int]$mode -in @(16,19,20)){
        $towerStage=[int]$inputData.runtime.battle_enter_stage_id
        if($towerStage -le 0){throw 'Current tower stage is required before native initialization'}
        # Original06007220 stores its second argument with this setter.
        # Keep it separate from the engine/network BattleIndex (deck ID).
        $null=$module.ResolveMethod(0x0600068B).Invoke($manager,@($towerStage))
        if([int]$module.ResolveMethod(0x0600068A).Invoke($manager,@()) -ne $towerStage){throw 'Original manager tower stage differs from input'}
    }
    # The manager play-state enum is NOT Define_BattleModeType. In particular,
    # hunt's numeric mode would mean COLOSSEUM_START in this separate enum.
    $playStateType=$managerType.GetProperty($aliases.s_d5d3da76,$flags).PropertyType
    # Exact field/tower GFM53B8 order, before NORMAL and original InitBattle.
    $sourceGetterIL=[Convert]::ToHexString($module.ResolveMethod(0x060005E4).GetMethodBody().GetILAsByteArray())
    $sourceSetterIL=[Convert]::ToHexString($module.ResolveMethod(0x060005E5).GetMethodBody().GetILAsByteArray())
    if($sourceGetterIL -cne '027B0E0500042A' -or $sourceSetterIL -cne '02037D0E0500042A'){throw 'Original playing flag IL changed'}
    $null=$module.ResolveMethod(0x060005E5).Invoke($manager,@($true))
    $null=Source-Initialization
    Set-NativeField $manager 's_d5d3da76' ([Enum]::Parse($playStateType,'BMT_NORMAL'))
    Set-NativeField $manager 's_32a0af85' $engine
    if($inputData.runtime){
        Set-NativeField $manager 's_cfa6da77' ([bool]$inputData.runtime.practice)
        if($inputData.runtime.world_buff){
            $worldSlot=$module.ResolveMethod(0x060080B3).DeclaringType.GetField('OfflineEventSchedule',$flags)
            $worldSlot.SetValue($null,(Parse-NativeRow $inputData.runtime.world_buff))
        }
        foreach($spec in @(@('s_d8361017','costume_ban'),@('s_87b9018d','burst_ban'))){
            $set=[Collections.Generic.HashSet[int]]::new()
            foreach($id in $inputData.runtime.($spec[1])){$null=$set.Add([int]$id)}
            Set-NativeField $manager $spec[0] $set
        }
    }
    # Only copy the Unity managed-null sentinel, never replace manager state.
    $nativeBaseType=$managerType
    while($nativeBaseType){$f=$nativeBaseType.GetField('m_CachedPtr',$flags);if($f){$f.SetValue($manager,[IntPtr]::new(1));break};$nativeBaseType=$nativeBaseType.BaseType}
    $packType=$module.ResolveMethod(0x06002068).DeclaringType
    $packType.BaseType.GetField('m_Instance',$flags).SetValue($null,(New-HostObject $packType))
    $packType.GetField('OfflinePackId',$flags).SetValue($null,$PackId)
    if($inputData.runtime){
        if(-not $inputData.runtime.pack){throw 'Current pack design is required for original hidden-pack HP rules'}
        $packRow=Parse-NativeRow $inputData.runtime.pack
        if($packRow.Id -ne $PackId){throw 'Current field pack identity mismatch'}
        $packObject=$packType.BaseType.GetField('m_Instance',$flags).GetValue($null)
        $module.ResolveField(0x0400191E).SetValue($packObject,$packRow)
    }
    $gfmGet=$module.ResolveMethod(0x06004ED0)
    $gfm=New-HostObject $gfmGet.ReturnType
    $gfmGet.DeclaringType.GetField('OfflineInstance',$flags).SetValue($null,$gfm)
    $deckIdIL=$module.ResolveMethod(0x06004F5E).GetMethodBody().GetILAsByteArray()
    $module.ResolveField([BitConverter]::ToInt32($deckIdIL,2)).SetValue($gfm,[int](Parse-NativeRow $selected.deck).Id)
    $deckSlot=$module.ResolveMethod(0x06002DF5).DeclaringType.GetField('OfflineBattleDeck',$flags)
    $deckData=[pscustomobject]@{type='Proto.Design.pack1.BattleDeckTable';pb=$selected.deck.pb}
    $deckSlot.SetValue($null,(Parse-NativeRow $deckData))
    $guild=$module.ResolveMethod(0x06003631).DeclaringType.GetField('OfflineGuildRaidDefault',$flags)
    $guild.SetValue($null,$hostData.nativeRows.GuildRaidDefaultTable[0].row)
    # Original 2A14 uses FieldBattle for ordinary pack NormalHunt/TodayQuest/
    # HuntingGround; their gameplay mode stays on the original manager/engine.
    $uiType=$assembly.GetType($(if($selected.mode -eq 'MonsterHunt'){'BattleUI_MonsterHunt'}elseif($selected.mode -match '^EvilCastle'){'BattleUI_EvilCastle'}elseif($selected.mode -in @('Quest','NormalHunt','TodayQuest','HuntingGround')){'BattleUI_FieldBattle'}else{'BattleUI_EventBattle'}),$true)
    $offlineUi=New-HostObject $uiType
    $managerType.GetField('OfflineUi',$flags).SetValue($null,$offlineUi)
    $managerType.GetField('_battleUI',$flags).SetValue($manager,$offlineUi)
    foreach($name in @('_battlePlayGround','_battleTurnManager','_battleProcessManager')){
        $field=$managerType.GetField($name,$flags)
        $obj=New-HostObject $field.FieldType
        foreach($f in $obj.GetType().GetFields($flags)){
            if($f.FieldType.IsGenericType -and -not $f.FieldType.IsAbstract -and -not $f.FieldType.IsInterface){
                try{$f.SetValue($obj,[Activator]::CreateInstance($f.FieldType))}catch{}
            }
        }
        $field.SetValue($manager,$obj)
    }
    $raw=@{}
    foreach($p in $inputData.party.raw_messages.PSObject.Properties){$raw[$p.Name]=Parse-NativeRow $p.Value}
    $ownCharField=$module.ResolveField(0x0401388B)
    $ownChars=[Activator]::CreateInstance($ownCharField.FieldType)
    foreach($char in $raw.CharInfo.CharInfo){$ownChars.Add([long]$char.InvenIndex,$char)}
    $ownCharField.SetValue($null,$ownChars)
    $inventory=$module.ResolveMethod(0x06006F17).Invoke($null,@())
    $groups=$module.ResolveField([Convert]::ToInt32($hostData.sourceIndex.own_costume_group_field,16)).GetValue($null)
    foreach($costume in $raw.CostumeInfo.CostumeInfo){
        $inventory.Add([long]$costume.InvenIndex,$costume)
        $row=$hostData.nativeRows.CostumeTable.Find([Predicate[object]]{param($x)[int]$x.row.Id -eq [int]$costume.Id}).row
        $unique=[long]$row.UseUniqueCharId
        if(-not $groups.ContainsKey($unique)){$groups.Add($unique,[Activator]::CreateInstance($groups.GetType().GetGenericArguments()[1]))}
        $groups[$unique].Add($costume)
    }
    $equipField=$module.ResolveField(0x040052E0);$groupField=$module.ResolveField(0x040052E2)
    $equips=[Activator]::CreateInstance($equipField.FieldType);$equipGroups=[Activator]::CreateInstance($groupField.FieldType)
    # Original 070C8 owns equipment grouping. In particular, unassigned
    # inventory must never create owner 0 or leak into summon equipment.
    $equipmentOwnerUpsert=$module.ResolveMethod(0x060070C8)
    if(-not $equipmentOwnerUpsert.IsStatic -or $equipmentOwnerUpsert.ReturnType -ne [void] -or
       $equipmentOwnerUpsert.GetParameters().Count -ne 1 -or
       $equipmentOwnerUpsert.GetParameters()[0].ParameterType.FullName -ne 'Proto.Net.EquipDBInfo'){
        throw 'Original equipment owner upsert contract changed'
    }
    $equipField.SetValue($null,$equips);$groupField.SetValue($null,$equipGroups)
    foreach($e in $raw.EquipInfo.EquipInfo){
        $equips.Add([long]$e.InvenIndex,$e)
        $null=$equipmentOwnerUpsert.Invoke($null,[object[]]@($e))
    }
    if(@($equipGroups.Keys|Where-Object{[long]$_ -le 0}).Count){throw 'Original equipment owner map contains a non-owner'}
    $awakeField=$module.ResolveField(0x04005084);$awake=[Activator]::CreateInstance($awakeField.FieldType)
    foreach($a in $raw.CharAwakeInfo.CharAwakeInfo){$awake.Add([int]$a.UniqueCharId,$a)}
    $awakeField.SetValue($null,$awake)
    $deckField=Static-Backing 0x06019252
    if($inputData.runtime){
        $ownTeamDecks=@{}
        foreach($team in $inputData.runtime.teams){
            $parsed=Parse-NativeRow $team
            $ownTeamDecks[[int]$parsed.Team]=Copy-List $deckField.FieldType $parsed.DeckInfo
        }
        if(-not $ownTeamDecks.ContainsKey(1)){throw 'The explicit runtime party has no first team'}
        $TeamSizes=@($ownTeamDecks.Keys|Sort-Object|ForEach-Object{$ownTeamDecks[$_].Count})
    }elseif($TeamSizes.Count){
        if($selected.mode -ne 'MonsterHunt' -or $TeamSizes.Count -gt 3 -or
           @($TeamSizes|Where-Object{$_ -lt 1 -or $_ -gt 5}).Count -or
           ($TeamSizes|Measure-Object -Sum).Sum -gt $inputData.party.actors.Count){throw 'Explicit offline teams must use distinct supplied own actors'}
    }else{$TeamSizes=@($PartySize)}
    if(-not $inputData.runtime){
    $ownTeamDecks=@{};$actorOffset=0
    for($teamIndex=0;$teamIndex -lt $TeamSizes.Count;$teamIndex++){
        $teamDeck=[Activator]::CreateInstance($deckField.FieldType)
        for($j=0;$j -lt $TeamSizes[$teamIndex];$j++){
            $actor=$inputData.party.actors[$actorOffset++]
            $source=Parse-NativeRow $actor.deck
            $entry=[Activator]::CreateInstance($assembly.GetType('Proto.Net.DeckDBInfo'))
            $entry.CharInvenIndex=[long]$source.CharInvenIndex;$entry.Position=[int]$source.Position;$entry.Sequence=$j+1
            $teamDeck.Add($entry)
        }
        $ownTeamDecks[$teamIndex+1]=$teamDeck
    }
    }
    $queueField=$managerType.GetField('OfflineCostumeQueues',$flags)
    $queues=[Activator]::CreateInstance($queueField.FieldType)
    if($inputData.runtime){foreach($q in $inputData.runtime.costume_queues){$queues.Add((Parse-NativeRow $q))}}
    $queueField.SetValue($null,$queues)
    $ownDeck=$ownTeamDecks[1]
    $deckField.SetValue($null,$ownDeck)
    if($selected.mode -eq 'MonsterHunt'){
        $huntDeckField=$module.ResolveMethod(0x06019782).DeclaringType.GetField('OfflineHuntDecks',$flags)
        $huntDecks=[Activator]::CreateInstance($huntDeckField.FieldType)
        foreach($teamNumber in ($ownTeamDecks.Keys|Sort-Object)){$huntDecks.Add([int]$teamNumber,$ownTeamDecks[$teamNumber])}
        $huntDeckField.SetValue($null,$huntDecks)
    }
    $userGetter=$module.ResolveMethod(0x06019246)
    $userGetter.DeclaringType.GetField('OfflineUser',$flags).SetValue($null,[Activator]::CreateInstance($userGetter.ReturnType))
    $skillRows=Assert-CandidateSkills
    $range=[Func[int,int,int]]{
        param($minimum,$maximum)
        if($minimum -ne 0 -or $maximum -ne 100){throw 'Unreviewed local selection entropy bounds'}
        if([int]$inputData.runtime.mode -notin @(1,2,4,5)){return 99}
        if($script:selectionCursor -lt $script:selectionReplay.Count){$draw=[int]$script:selectionReplay[$script:selectionCursor]}
        else{$draw=[Security.Cryptography.RandomNumberGenerator]::GetInt32(0,100)}
        if($draw -lt 0 -or $draw -ge 100){throw 'Original local selection draw out of bounds'}
        $selectionDraws.Add($draw);$script:selectionCursor++
        return $draw
    }
    $unity.GetType('UnityEngine.Random',$true).GetField('OfflineFieldRange',$flags).SetValue($null,$range)
    $entryWorldBuff=$null
    if($Session){
        Write-Session @{kind='ready';mode=[int]$inputData.runtime.mode;battle_deck=[int](Parse-NativeRow $selected.deck).Id;battle_enter_stage_id=$towerStage;candidate_skills=$skillRows;team_sizes=$TeamSizes}
        $command=Read-Session 'begin'
        if([int]$inputData.runtime.mode -in @(1,2,4,5)){$script:selectionReplay=@($command.selection_draws)}
        $entered=Parse-NativeRow $command.entered
        if($entered.BattleDeck -ne (Parse-NativeRow $selected.deck).Id){throw 'Entered deck changed after preflight'}
        $inputData.party.buffs=@($entered.BuffStatInfo|ForEach-Object{Encode-NativeMessage $_})
        # Original07223 ->195FA imports the successful Enter schedule before
        # 080B3 selects the current pack's world buff. It is not presentation
        # data and cannot be replaced by the earlier preflight snapshot.
        $schedule=$entered.EventScheduleInfo
        if($null -ne $schedule -and [int]$schedule.EventType -eq 3 -and [int]$schedule.EventSubId -eq $PackId){
            $worldSlot=$module.ResolveMethod(0x060080B3).DeclaringType.GetField('OfflineEventSchedule',$flags)
            $worldSlot.SetValue($null,$schedule)
            $entryWorldBuff=Encode-NativeMessage $schedule
        }
        if($selected.mode -eq 'MonsterHunt' -and $entered.MonsterHuntUserInfo.Level -ne [int]$selected.level){throw 'Entered hunt level changed after preflight'}
    }
    $teamType=$module.ResolveMethod(0x06000F08).GetParameters()[3].ParameterType
    $teamsEnum=@{red=[Enum]::Parse($teamType,'TT_RED');blue=[Enum]::Parse($teamType,'TT_BLUE')}
    $null=$module.ResolveMethod(0x06001264).Invoke($engine,@($true))
    $null=$module.ResolveMethod(0x0600126A).Invoke($engine,@())
    $playType=$module.ResolveMethod(0x06000FA6).DeclaringType
    $displayPlays=@{}
    foreach($name in @('red','blue')){
        $play=[Activator]::CreateInstance($playType,[object[]]@($teamsEnum[$name]))
        $displayPlays[$name]=$play
        Set-NativeField $manager $(if($name -eq 'blue'){'s_55c705cb'}else{'s_2a79d903'}) $play
        $buffType=$module.ResolveMethod(0x060011D4).GetParameters()[1].ParameterType
        $buffs=[Activator]::CreateInstance([Collections.Generic.List``1].MakeGenericType($buffType.GetGenericArguments()))
        if($name -eq 'blue'){foreach($b in $inputData.party.buffs){$buffs.Add((Parse-NativeRow $b))}}
        $null=$module.ResolveMethod(0x060011D4).Invoke($engine,@($teamsEnum[$name],$buffs))
    }
    $field=$module.ResolveField(0x04000573);$field.SetValue($manager,[Activator]::CreateInstance($field.FieldType))
    if($selected.mode -eq 'MonsterHunt'){
        Set-NativeField $engine 's_4b8016dc' ([int]$selected.hunt_id)
        # Manager623 reads the engine hunt ID; manager626 reads this level.
        Set-NativeField $engine 's_4731dcf3' 1
        $null=$module.ResolveMethod(0x06001207).Invoke($engine,@([int]$ownTeamDecks.Count))
        Set-NativeField $manager 's_7e7df3d3' ([int]$selected.level)
    }
    foreach($name in @('red','blue')){$null=$module.ResolveMethod(0x06000737).Invoke($manager,@($teamsEnum[$name],$false,$true))}
    $initial=Snapshot -Display
    if($initial.teams.blue.units.Count -ne $ownDeck.Count -or -not $initial.teams.blue.units.Count){throw 'Initialized own party does not match explicit input'}
    if($initial.teams.red.units.Count -ne (Parse-NativeRow $selected.deck).CharId.Count){throw 'Initialized enemy roster does not match current deck'}
    if($ValidateOnly){
        # This process is discarded before Enter. Every selected team is
        # initialized by original IL; no preflight machine/RNG survives into
        # the actual session, whose collection buffs come from BattleEnter.
        foreach($teamNumber in @($ownTeamDecks.Keys|Sort-Object|Select-Object -Skip 1)){
            $null=$module.ResolveMethod(0x06001206).Invoke($engine,@())
            foreach($unit in (Value $displayPlays.blue 's_4b1306d7')){
                if((Value $unit 'CharId') -gt 0){$null=$unit.GetType().GetMethod($aliases.s_350a88a6,$flags).Invoke($unit,@())}
            }
            $null=$displayPlays.blue.GetType().GetMethod($aliases.s_570151fc,$flags).Invoke($displayPlays.blue,@())
            Set-NativeField $manager 's_1e96ea25' $true
            Set-NativeField $engine 's_76651d11' $true
            Set-NativeField $engine 's_4975aad0' 0
            $null=$module.ResolveMethod(0x06000737).Invoke($manager,@($teamsEnum.blue,$true,$true))
            if((Snapshot -Display).teams.blue.units.Count -ne $ownTeamDecks[$teamNumber].Count){throw 'Preflight team initialization changed roster size'}
        }
        Write-Session @{kind='ready';mode=[int]$inputData.runtime.mode;battle_deck=[int](Parse-NativeRow $selected.deck).Id;battle_enter_stage_id=$towerStage;initialized=$true;candidate_skills=$skillRows;team_sizes=$TeamSizes}
        return
    }
    $observations.Add(@{phase='display_initialized';state=$initial})
    $process=$managerType.GetField('_battleProcessManager',$flags).GetValue($manager)
    foreach($f in $process.GetType().GetFields($flags)){
        if($f.FieldType -eq $module.ResolveMethod(0x0600119C).ReturnType){$f.SetValue($process,$module.ResolveMethod(0x0600119C).Invoke($engine,@()))}
    }
    Add-Type -LiteralPath @("$PSScriptRoot/native_display_projection.cs","$PSScriptRoot/native_source_statistics.cs")
    $script:sourceStatistics=[OfflineNativeSourceStatisticsV1]::new($module,$engine,$manager)
    $script:sourceStatistics.ExternalStateFingerprint=[Func[string]]{@($observations.Count,$script:selectionCursor,$selectionDraws.Count,$deathEvents.Count,$script:deathRound,$script:deathBatch) -join ':'}
    $null=$module.ResolveMethod(0x060011C6).Invoke($engine,@([ulong]$Seed))
    $ended=$false
    $needTeamChange=$false
    for($turn=0;$turn -lt $MaxTurns;$turn++){
        $projection=if($turn){Project-Display}else{$null}
        if($needTeamChange){
            if($Session){
                $nextTeam=([int](Value $engine 's_4731dcf3'))+1
                $change=[Activator]::CreateInstance($assembly.GetType('Proto.Net.MonsterHuntChangeTeamRequest'))
                $change.BattleMode=[int]$inputData.runtime.mode
                $change.IsChangeManual=$false
                $change.MonsterHuntDeckInfo=[Activator]::CreateInstance($assembly.GetType('Proto.Net.MonsterHuntDeckDBInfo'))
                $change.MonsterHuntDeckInfo.Team=$nextTeam
                $change.MonsterHuntDeckInfo.DeckInfo.AddRange($ownTeamDecks[$nextTeam])
                Write-Session @{kind='change_team';team=$nextTeam;request=(Encode-NativeMessage $change);state=(Snapshot)}
                $command=Read-Session 'team_accepted'
                $null=Parse-NativeRow $command.response
            }
            # Original1206 performs team-limited skill resets, weak-state and
            # chain handling. Original626/738 handles the machine replacement.
            $null=$module.ResolveMethod(0x06001206).Invoke($engine,@())
            foreach($unit in (Value $displayPlays.blue 's_4b1306d7')){
                if((Value $unit 'CharId') -gt 0){$null=$unit.GetType().GetMethod($aliases.s_350a88a6,$flags).Invoke($unit,@())}
            }
            $null=$displayPlays.blue.GetType().GetMethod($aliases.s_570151fc,$flags).Invoke($displayPlays.blue,@())
            Set-NativeField $manager 's_1e96ea25' $true
            Set-NativeField $engine 's_76651d11' $true
            Set-NativeField $engine 's_4975aad0' 0
            $null=$module.ResolveMethod(0x06000737).Invoke($manager,@($teamsEnum.blue,$true,$true))
            $null=$module.ResolveMethod(0x06000793).Invoke($manager,@($teamsEnum.blue,$true))
            $observations.Add(@{phase='team_changed';state=(Snapshot -Display)})
            $needTeamChange=$false
        }
        $fingerprint=[OfflineNativeDisplayProjectionV1]::new($engine,$manager,$module.ResolveMethod(0x06000F13))
        $before=$fingerprint.Fingerprint($engine)
        foreach($name in @('blue','red')){$null=$module.ResolveMethod(0x06001046).Invoke($null,@($teamsEnum[$name],$null))}
        if($before -ne $fingerprint.Fingerprint($engine)){throw 'Auto-skill display selection mutated authoritative PvE state'}
        $null=$module.ResolveMethod(0x06019124).Invoke($null,@())
        $request=$module.ResolveMethod(0x06019124).DeclaringType.GetField('OfflineBattleStart',$flags).GetValue($null)
        if($request.Seq -ne 0 -or $request.BattleIndex -ne (Parse-NativeRow $selected.deck).Id){throw 'Original round request identity mismatch'}
        $packets.Add((Encode-NativeMessage $request))
        $script:deathRound=[int](Snapshot -Display).turn;$script:deathBatch++
        if($Session){
            Write-Session @{kind='round';turn=(Snapshot -Display).turn;request=(Encode-NativeMessage $request);state=(Snapshot -Display);entry_world_buff=$entryWorldBuff;
                death_event_schema=1;death_events=$deathEvents.ToArray();selection_draws=$selectionDraws.ToArray()}
            $command=Read-Session 'round_accepted'
            $response=Parse-NativeRow $command.response
            # Original19125 sign-extends the signed int32 server seed before
            # casting to ulong. Do not replace it with a locally chosen seed.
            $bytes=[BitConverter]::GetBytes([long]$response.BattleRandomSeed)
            $roundSeed=[BitConverter]::ToUInt64($bytes,0)
            Set-NativeField $manager 's_169301dc' $roundSeed
            $null=$module.ResolveMethod(0x060011C6).Invoke($engine,@($roundSeed))
            $null=$module.ResolveMethod(0x060006F8).Invoke($manager,@($response.BlueCharInfo,$response.RedCharInfo))
        }else{
            # Only offline fixtures use an identity response.
            $null=$module.ResolveMethod(0x060006F8).Invoke($manager,@($request.BlueCharInfo,$request.RedCharInfo))
        }
        $script:sourceStatistics.Arm()
        try{
        $ended=[bool]$module.ResolveMethod(0x0600125C).Invoke($engine,@())
            $script:sourceStatistics.VerifyRecordedRound()
        }finally{$script:sourceStatistics.Disarm()}
        Set-NativeField $manager 's_1e96ea25' $false
        $observations.Add(@{phase='turn_return';ended=$ended;projection=$projection;state=(Snapshot)})
        if($ended){break}
        if($selected.mode -eq 'MonsterHunt'){
            $state=Snapshot
            if(-not @($state.teams.blue.units|Where-Object{$_.hp -gt 0}).Count){
                if($state.hunt_team -ge $state.hunt_teams){throw 'Original controller did not finish after final-team defeat'}
                $needTeamChange=$true
            }
        }
    }
    if(-not $ended){throw 'Original PvE controller watchdog exceeded without a computed terminal result'}
    $terminal=Snapshot
    if($terminal.result -notin @(1,2,3)){throw 'Original controller ended without a battle result'}
    $null=Project-Display
    Set-NativeField $manager 's_325b70ba' $terminal.result
    $endMethod=$module.ResolveMethod(0x06019129)
    if([int]$inputData.runtime.mode -in @(1,2,4,5,7)){
        # 078C is a display summary (Level=1, includes zero-inventory summons),
        # not the original settlement party. Invoke unmodified 0ACA so it uses
        # each owner unit's actual CharDBInfo, ignores transient summons and
        # applies original IsMaxHpMode (EvilCastle preserves the owned HP;
        # ordinary field modes2/4/5 carry their actual calculated HP).
        $sourceEnd=$module.ResolveMethod(0x06000ACA)
        $null=$sourceEnd.Invoke((New-HostObject $sourceEnd.DeclaringType),@($false,$null))
    }else{
        $charInfo=$module.ResolveMethod(0x0600078C).Invoke($manager,@())
        $indices=[Activator]::CreateInstance($endMethod.GetParameters()[1].ParameterType)
        $null=$endMethod.Invoke($null,@($charInfo,$indices,$false,$null,$false))
    }
    $finish=$endMethod.DeclaringType.GetField('OfflineBattleEnd',$flags).GetValue($null)
    if($finish.Seq -ne 0 -or $finish.PackId -ne $PackId -or $finish.BattleResult -notin @(1,2)){throw 'Original settlement identity/result mismatch'}
    if($script:selectionCursor -lt $script:selectionReplay.Count){throw 'Original local selection draws were not fully replayed'}
    if($Session){Write-Session @{kind='terminal';request=(Encode-NativeMessage $finish);state=$terminal;entry_world_buff=$entryWorldBuff;
        death_event_schema=1;death_events=$deathEvents.ToArray();selection_draws=$selectionDraws.ToArray()};return}
    @{kind='Offline PvE original controller execution; frozen own loadout';game_requests=0;settlement_inputs=0;
        case=$Case;mode=$selected.mode;hunt_id=$selected.hunt_id;level=$selected.level;seed=$Seed;party_size=$PartySize;
        explicit_team_sizes=$TeamSizes;
        full_combat_verified=$false;offline_terminal_calculated=$true;candidate_skills=$skillRows;
        original_round_requests=$packets.ToArray();original_settlement=(Encode-NativeMessage $finish);
        death_event_schema=1;death_events=$deathEvents.ToArray();selection_draws=$selectionDraws.ToArray();
        observations=$observations.ToArray()}|ConvertTo-Json -Depth 12|
        Set-Content (Join-Path $Base 'pve-rounds.private.json') -Encoding utf8
    Write-Output ('Executed original PvE machine to terminal; turns={0}' -f ($observations.Count-1))
}catch{
    if($Session -or $ValidateOnly){Write-Session @{kind='failure';error='Native battle execution failed; inspect the private native stderr evidence'}}
    @{exception=$_.Exception.ToString();script_stack=$_.ScriptStackTrace;observations=$observations.ToArray();
        frames=@([Diagnostics.StackTrace]::new($_.Exception.GetBaseException(),$true).GetFrames()|ForEach-Object{
            @{token=('0x{0:X8}' -f $_.GetMethod().MetadataToken);offset=$_.GetILOffset();method=$_.GetMethod().Name}})}|
        ConvertTo-Json -Depth 14|Set-Content (Join-Path $(if($Session -or $ValidateOnly){Split-Path -Parent $InputPath}else{$Base}) 'pve-rounds-failure.private.json') -Encoding utf8
    throw
}
