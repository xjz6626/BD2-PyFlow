param([switch]$Build,[switch]$Session,[switch]$ValidateOnly,[switch]$PlanDeck,[string]$InputPath='',
      [string]$Base='local-validation/2026-11-17/event-combat/native')
$ErrorActionPreference='Stop'
if($Session -or $ValidateOnly -or $PlanDeck){[Console]::InputEncoding=[Text.UTF8Encoding]::new($false);[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)}
$oracle=Join-Path $Base 'totalwar.dll'
if($Build){
    Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
    $source=Join-Path $Base 'pve-rounds.dll'
    $upstream=Get-Content (Join-Path $Base 'pve-rounds-host.json') -Raw|ConvertFrom-Json
    if((Get-FileHash $source -Algorithm SHA256).Hash -cne $upstream.oracle_sha256){throw 'PvE IO host audit mismatch'}
    $m=[dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path $source).Path)
    $original=[dnlib.DotNet.ModuleDefMD]::Load('E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll')
    $op=[dnlib.DotNet.Emit.OpCodes]
    $preserved=@{}
    # The full TotalWar roster/equipment/potential, cheer arithmetic and the
    # accepted-seed callback are original instructions, not another mode's IL.
    foreach($token in @(0x06000737,0x06000FA8,0x06000F09,0x06014383,0x06014384,
        0x06014397,0x0601439D,0x0601439E,0x060143B1,0x060143B2,0x060143B3,0x060143B6,0x060143BB,0x060143C5,
        0x0600407B,0x0600407C,0x06002D6A,0x06002D6C,0x06002D6E,0x060070C8,
        0x060143EF,0x060143F0,0x060143F1,0x060143F2,0x06001463,0x06001464,
        0x06001466,0x060014AA,0x060014AB,0x060014AF)){
        $a=($original.ResolveToken([uint32]$token).Body.Instructions|ForEach-Object ToString)-join "`n"
        $b=($m.ResolveToken([uint32]$token).Body.Instructions|ForEach-Object ToString)-join "`n"
        if($a -cne $b){throw ('TotalWar gameplay already modified upstream: {0:X8}' -f $token)}
        $preserved[('0x{0:X8}' -f $token)]=@{identical=$true;sha256=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($a)))}
    }
    $presentation=@()
    $common=$m.ResolveToken([uint32]0x06000717)
    $clock=@($common.Body.Instructions|Where-Object{
        $_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.FullName -eq 'System.Single UnityEngine.Time::get_realtimeSinceStartup()'})
    $clockShift=0
    if($clock.Count){
        if($clock.Count -ne 1){throw 'Ambiguous source diagnostics clock'}
        $at=$common.Body.Instructions.IndexOf($clock[0])
        $write=$common.Body.Instructions[$at+1]
        if($common.Body.Instructions[$at-1].Offset -ne 0x005B -or
           $common.Body.Instructions[$at-1].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Ldarg_0 -or
           $write.OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Stfld -or
           $write.Operand.FieldSig.Type.FullName -ne 'System.Single'){
            throw 'Original source diagnostics clock prelude changed'
        }
        $clockShift=[int]$common.Body.Instructions[$at+2].Offset-0x005B
        if($clockShift -ne 11){throw 'Unreviewed source diagnostics clock width'}
        if($upstream.source_terminal -and -not (Get-Content (Join-Path $Base 'source-index.json') -Raw|ConvertFrom-Json).external_unity_rng.monotonic_clock){
            throw 'New source diagnostics clock requires the explicit Unity host clock'
        }
    }
    foreach($spec in @(@(0x06000717,(0x005B+$clockShift),(0x00A5+$clockShift)),@(0x06000717,(0x00EF+$clockShift),(0x0117+$clockShift)),@(0x0600071B,0x003F,0x0050))){
        $method=$m.ResolveToken([uint32]$spec[0])
        foreach($i in $method.Body.Instructions){if($i.Offset -ge $spec[1] -and $i.Offset -lt $spec[2]){$i.OpCode=$op::Nop;$i.Operand=$null}}
        $presentation+=@{token=('0x{0:X8}' -f $spec[0]);start=('0x{0:X4}' -f $spec[1]);end=('0x{0:X4}' -f $spec[2]);kind='Unity grid/camera/skin presentation only'}
    }
    # Recent-battle preset persistence is local IO after the real seed callback.
    $recent=$m.ResolveToken([uint32]0x060143D5)
    $recent.Body=[dnlib.DotNet.Emit.CilBody]::new();$recent.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    # This type's first two original dictionary initializers are the native
    # costume/cheer calculation cache. The remaining constructor only starts
    # Unity lifetime timers for unrelated reward/default UI table caches.
    # No clone/merge/sort/contents/Save path reads those UI cache fields.
    $sortCtor=$m.ResolveToken([uint32]0x0600407F)
    $sortInit=@($sortCtor.Body.Instructions|Where-Object {$_.Offset -lt 0x0014})
    $sortCtor.Body=[dnlib.DotNet.Emit.CilBody]::new()
    foreach($i in $sortInit){$sortCtor.Body.Instructions.Add($i)}
    $sortCtor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    # The UI-stat path's AdventuregroupBuff table list is an explicit typed
    # RawDataManager IO cache. Keep its getter and arithmetic unchanged; omit
    # only its unrelated periodic single-row cache's Unity subscription.
    $adventureCtor=$m.ResolveToken([uint32]0x06002D72)
    $adventureCtor.Body=[dnlib.DotNet.Emit.CilBody]::new();$adventureCtor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
    $adventureList=@($m.ResolveToken([uint32]0x06002D6A).Body.Instructions|Where-Object {$_.OpCode.Name -eq 'ldsfld'})[0].Operand
    $captures=@()
    foreach($spec in @(@(0x060143C3,0x0102,'Proto.Net.TotalWarDeckSaveRequest','OfflineTotalWarDeckSave'),
                       @(0x060143D4,0x00D5,'Proto.Net.TotalWarBattleStartRequest','OfflineTotalWarStart'),
                       @(0x060143D6,0x0068,'Proto.Net.TotalWarBattleEndRequest','OfflineTotalWarEnd'))){
        $builder=$m.ResolveToken([uint32]$spec[0])
        $capture=[dnlib.DotNet.FieldDefUser]::new($spec[3],[dnlib.DotNet.FieldSig]::new([dnlib.DotNet.ClassSig]::new($m.Find($spec[2],$false))),[dnlib.DotNet.FieldAttributes]'Public,Static')
        $builder.DeclaringType.Fields.Add($capture)
        if($spec[0] -ne 0x060143D6){
            $request=@($builder.Body.Instructions|Where-Object {$_.OpCode.Name -eq 'stfld' -and $_.Operand.FieldSig.Type.FullName -eq $spec[2]})[0].Operand
        }
        if($spec[0] -eq 0x060143D4){
            $closure=[dnlib.DotNet.FieldDefUser]::new('OfflineTotalWarStartClosure',[dnlib.DotNet.FieldSig]::new([dnlib.DotNet.ClassSig]::new($builder.Body.Variables[0].Type.TypeDefOrRef)),[dnlib.DotNet.FieldAttributes]'Public,Static')
            $builder.DeclaringType.Fields.Add($closure)
        }
        foreach($i in $builder.Body.Instructions){
            if($i.Operand -is [dnlib.DotNet.IMethod] -and $i.Operand.FullName -match '::set_Seq\('){
                $at=$builder.Body.Instructions.IndexOf($i)-1
                if($builder.Body.Instructions[$at].Operand.MDToken.Raw -ne 0x0601906D){throw 'TotalWar sequence boundary changed'}
                $builder.Body.Instructions[$at].OpCode=$op::Ldc_I4_0;$builder.Body.Instructions[$at].Operand=$null
            }
        }
        # Keep the original end's branch-target instruction at 68 as a nop.
        # Its two paths, including resetting IsTotalWarBattleSkip, stay intact.
        $keep=@($builder.Body.Instructions|Where-Object {$_.Offset -le $spec[1]})
        $keep[-1].OpCode=$op::Nop;$keep[-1].Operand=$null
        while($builder.Body.Instructions.Count -gt $keep.Count){$builder.Body.Instructions.RemoveAt($keep.Count)}
        if($spec[0] -eq 0x060143D4){
            $builder.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ldloc_0))
            $builder.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Stsfld,$closure))
        }
        $builder.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ldloc_0))
        if($spec[0] -ne 0x060143D6){$builder.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ldfld,$request))}
        $builder.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Stsfld,$capture))
        $builder.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create($op::Ret))
        $captures+=@{token=('0x{0:X8}' -f $spec[0]);request=$spec[2];retained_prefix=('0x0000..0x{0:X4}' -f $spec[1]);seq='transport supplies real sequence';gameplay_unchanged=$true}
    }
    $m.Assembly.Name='BD2OfflineTotalWar'
    $options=[dnlib.DotNet.Writer.ModuleWriterOptions]::new($m);$options.MetadataOptions.Flags=[dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $m.Write($oracle,$options)
    @{kind='Original mode 18 TotalWar initialization, cheer and official skip End IO host';
      client_sha256=(Get-FileHash 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll' -Algorithm SHA256).Hash;
      input_sha256=(Get-FileHash $source -Algorithm SHA256).Hash;oracle_sha256=(Get-FileHash $oracle -Algorithm SHA256).Hash;
      preserved_original=$preserved;presentation=$presentation;packet_captures=$captures;
      source_diagnostics_clock=@{preserved=[bool]$clock.Count;presentation_offset_shift=$clockShift;external_clock='UnityEngine.Time.get_realtimeSinceStartup';gameplay_instructions_preserved=$true};
      sort_cache_io=@{token='0x0600407F';retained='original dictionaries0x0000..0x0013';omitted='unreferenced UI reward/default cache lifetime timers0x0014..0x005D'};
      adventure_list_field=('0x{0:X8}' -f $adventureList.MDToken.Raw);
      explicit_io=@('Current physical pack3005 deck1, not a colliding common deck','Current TotalWarDeckInfo setters retain independent contents equipment and connected potential','OfflineTotalWar=true alongside original mode18','BattlePower singleton row at cachekey0 follows original2E3B which ignores key; row ID unchanged','143D5 local recent-preset persistence omitted; original143F2 accepted-seed IL retained');
      game_requests=0;settlement_inputs=0}|ConvertTo-Json -Depth 7|Set-Content (Join-Path $Base 'totalwar-host.json') -Encoding utf8
    $original.Dispose();$m.Dispose()
}
if(-not $Session -and -not $ValidateOnly -and -not $PlanDeck){return}
if(-not $InputPath){throw 'Explicit current TotalWar input is required'}
$unity=[Reflection.Assembly]::LoadFrom((Resolve-Path (Join-Path $Base 'unity-guaranteed-rng/UnityEngine.CoreModule.dll')).Path)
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
    $nativeBase=$type
    while($nativeBase){
        $pointer=$nativeBase.GetField('m_CachedPtr',$flags)
        if($pointer){$pointer.SetValue($obj,[IntPtr]::new(1));break}
        $nativeBase=$nativeBase.BaseType
    }
    return ,$obj
}
function Encode-NativeMessage($message){
    $message=$message.psobject.BaseObject
    $protobuf=@([AppDomain]::CurrentDomain.GetAssemblies()|Where-Object{$_.GetName().Name -eq 'Google.Protobuf'})[0]
    $extension=$protobuf.GetType('Google.Protobuf.MessageExtensions',$true)
    $serialize=$extension.GetMethod('ToByteArray',[type[]]@($protobuf.GetType('Google.Protobuf.IMessage',$true)))
    return @{type=$message.GetType().FullName;pb=[Convert]::ToBase64String($serialize.Invoke($null,@($message)))}
}
function Write-Session($data){
    [Console]::Out.WriteLine(($data|ConvertTo-Json -Depth 14 -Compress));[Console]::Out.Flush()
}
function Read-Session([string]$expected){
    $line=[Console]::In.ReadLine()
    if($null -eq $line){throw 'Session transport closed; native host sent no game request'}
    $command=$line|ConvertFrom-Json
    if($command.command -cne $expected){throw ('Unexpected TotalWar command; expected '+$expected)}
    return $command
}
function Fill-Collections($target){
    foreach($field in $target.GetType().GetFields($flags)){
        $type=$field.FieldType
        if($field.IsStatic -or -not $type.IsGenericType -or $null -ne $field.GetValue($target)){continue}
        if($type.GetGenericTypeDefinition().FullName -in @('System.Collections.Generic.List`1','System.Collections.Generic.Dictionary`2','System.Collections.Generic.HashSet`1')){$field.SetValue($target,[Activator]::CreateInstance($type))}
    }
}
function TotalWar-State{
    $teams=@{}
    foreach($name in @('red','blue')){
        $units=@()
        foreach($u in $module.ResolveMethod(0x0600078E).Invoke($manager,@($teamsEnum[$name]))){
            if((Value $u 'CharId') -le 0){continue}
            $units+=@{char=[int](Value $u 'CharId');inventory=[long](Value $u 's_bcd7f5cc');costume=[int](Value $u 'CostumeId');
                position=[int](Value $u 'GridIndex');unique_index=[int](Value $u 'UniqueIndex');hp=[long]$module.ResolveMethod(0x06000E52).Invoke($u,@())}
        }
        $teams[$name]=$units
    }
    return @{mode=[int](Value $engine 's_9ca15eab');teams=$teams;cheer_bonus=[double]$module.ResolveMethod(0x060011A9).Invoke($engine,@())}
}
try{
    $inputData=$hostData.inputData
    if($inputData.runtime.mode -ne 18 -or $inputData.runtime.pack_id -ne 3005 -or $inputData.cases.Count -ne 1){throw 'TotalWar requires actual mode18 physical pack3005'}
    $selected=$inputData.cases[0];$deck=Parse-NativeRow $selected.deck
    if($selected.mode -cne 'TotalWar' -or $deck.Id -ne 1 -or $deck.CharId.Count -ne 1 -or $deck.CharId[0] -ne 96000 -or $deck.CostumeId[0] -ne 960000){throw 'Current TotalWar boss/deck changed; rebuild the mode audit'}
    $raw=@{};foreach($p in $inputData.party.raw_messages.PSObject.Properties){$raw[$p.Name]=Parse-NativeRow $p.Value}
    $total=Parse-NativeRow $inputData.runtime.totalwar_deck
    $manager=$hostData.manager;$managerType=$manager.GetType();Fill-Collections $manager
    $managerType.GetField('OfflineTotalWar',$flags).SetValue($manager,$true)
    $engine=$module.ResolveMethod(0x06001278).Invoke([object[]]@())
    Set-NativeField $manager 's_32a0af85' $engine
    $playState=$managerType.GetProperty($aliases.s_d5d3da76,$flags).PropertyType
    Set-NativeField $manager 's_d5d3da76' ([Enum]::Parse($playState,'BMT_NORMAL'))
    $baseType=$managerType;while($baseType){$f=$baseType.GetField('m_CachedPtr',$flags);if($f){$f.SetValue($manager,[IntPtr]::new(1));break};$baseType=$baseType.BaseType}
    $packType=$module.ResolveMethod(0x06002068).DeclaringType
    $pack=New-HostObject $packType;$packType.BaseType.GetField('m_Instance',$flags).SetValue($null,$pack)
    $packType.GetField('OfflinePackId',$flags).SetValue($null,3005)
    $packRow=Parse-NativeRow $inputData.runtime.pack
    if($packRow.Id -ne 3005 -or $packRow.PackType -ne 7){throw 'TotalWar actual pack design changed'}
    $module.ResolveField(0x0400191E).SetValue($pack,$packRow)
    $gfmGet=$module.ResolveMethod(0x06004ED0);$gfm=New-HostObject $gfmGet.ReturnType
    $gfmGet.DeclaringType.GetField('OfflineInstance',$flags).SetValue($null,$gfm)
    $deckIdIL=$module.ResolveMethod(0x06004F5E).GetMethodBody().GetILAsByteArray()
    $module.ResolveField([BitConverter]::ToInt32($deckIdIL,2)).SetValue($gfm,1)
    $module.ResolveMethod(0x06002DF5).DeclaringType.GetField('OfflineBattleDeck',$flags).SetValue($null,$deck)
    $guild=$module.ResolveMethod(0x06003631).DeclaringType.GetField('OfflineGuildRaidDefault',$flags)
    $guild.SetValue($null,$hostData.nativeRows.GuildRaidDefaultTable[0].row)
    if($inputData.runtime.world_buff){$module.ResolveMethod(0x060080B3).DeclaringType.GetField('OfflineEventSchedule',$flags).SetValue($null,(Parse-NativeRow $inputData.runtime.world_buff))}
    $ui=New-HostObject ($assembly.GetType('BattleUI_TotalWar',$true));Fill-Collections $ui
    $managerType.GetField('OfflineUi',$flags).SetValue($null,$ui);$managerType.GetField('_battleUI',$flags).SetValue($manager,$ui)
    $settingGet=$module.ResolveMethod(0x06000637);$settings=New-HostObject $settingGet.ReturnType;Fill-Collections $settings
    $settingIL=$settingGet.GetMethodBody().GetILAsByteArray()
    $module.ResolveField([BitConverter]::ToInt32($settingIL,2)).SetValue($manager,$settings)
    $ownChar=$module.ResolveField(0x0401388B);$chars=[Activator]::CreateInstance($ownChar.FieldType)
    foreach($c in $raw.CharInfo.CharInfo){$chars.Add([long]$c.InvenIndex,$c)};$ownChar.SetValue($null,$chars)
    $inventory=$module.ResolveMethod(0x06006F17).Invoke($null,@())
    $groups=$module.ResolveField([Convert]::ToInt32($hostData.sourceIndex.own_costume_group_field,16)).GetValue($null)
    foreach($c in $raw.CostumeInfo.CostumeInfo){
        $inventory.Add([long]$c.InvenIndex,$c)
        $row=$hostData.nativeRows.CostumeTable.Find([Predicate[object]]{param($x)[int]$x.row.Id -eq [int]$c.Id}).row
        if(-not $row){throw 'Owned costume design missing'}
        $unique=[long]$row.UseUniqueCharId
        if(-not $groups.ContainsKey($unique)){$groups.Add($unique,[Activator]::CreateInstance($groups.GetType().GetGenericArguments()[1]))};$groups[$unique].Add($c)
    }
    $equipField=$module.ResolveField(0x040052E0);$groupField=$module.ResolveField(0x040052E2)
    $equips=[Activator]::CreateInstance($equipField.FieldType);$equipGroups=[Activator]::CreateInstance($groupField.FieldType)
    # Keep the complete inventory, but hydrate the owner index through the
    # original callback helper. Owner 0 is not a character or a summon owner.
    $equipOwnerUpsert=$module.ResolveMethod(0x060070C8)
    if(-not $equipOwnerUpsert.IsStatic -or $equipOwnerUpsert.ReturnType -ne [void] -or
       $equipOwnerUpsert.GetParameters().Count -ne 1 -or
       $equipOwnerUpsert.GetParameters()[0].ParameterType.FullName -ne 'Proto.Net.EquipDBInfo'){
        throw 'Original equipment owner upsert contract changed'
    }
    $equipField.SetValue($null,$equips);$groupField.SetValue($null,$equipGroups)
    foreach($e in $raw.EquipInfo.EquipInfo){
        $equips.Add([long]$e.InvenIndex,$e)
        $null=$equipOwnerUpsert.Invoke($null,[object[]]@($e))
    }
    if(@($equipGroups.Keys|Where-Object{[long]$_ -le 0}).Count){throw 'Original equipment owner map contains a non-owner'}
    $awakeField=$module.ResolveField(0x04005084);$awake=[Activator]::CreateInstance($awakeField.FieldType)
    foreach($a in $raw.CharAwakeInfo.CharAwakeInfo){$awake.Add([int]$a.UniqueCharId,$a)};$awakeField.SetValue($null,$awake)
    # Original setters rebuild both contents-index maps used by the F09
    # EGT_TOTAL_WAR equipment lookup and by the active/cheer Start closures.
    $null=$module.ResolveMethod(0x060143B1).Invoke($null,(,$total.DeckInfo))
    $null=$module.ResolveMethod(0x060143B2).Invoke($null,(,$total.ContentsItemInfo))
    if($PlanDeck){
        # Original TotalWarUI14425 clones/sorts1439D, then1439E merges every
        # newly owned costume as cheer and creates missing per-character
        # contents with original143C5 (normal equipment, duplicate exclusion,
        # current connected potential). Capture original143C3 at network IO.
        $null=$module.ResolveMethod(0x06014396).Invoke($null,@($true))
        $totalwarAudit=Get-Content (Join-Path $Base 'totalwar-host.json') -Raw|ConvertFrom-Json
        $field=$module.ResolveField([Convert]::ToInt32($totalwarAudit.adventure_list_field,16))
        $rows=[Activator]::CreateInstance($field.FieldType)
        if(-not $hostData.nativeRows.ContainsKey('AdventuregroupBuffTable')){throw 'Current AdventuregroupBuffTable required for original UI-stat sorting'}
        foreach($entry in @($hostData.nativeRows.AdventuregroupBuffTable|Sort-Object {$_.row.Id})){$rows.Add($entry.row)}
        $field.SetValue($null,$rows)
        $current=$module.ResolveMethod(0x06014381).Invoke($null,@())
        $derived=$module.ResolveMethod(0x0601439D).Invoke($null,@($current,$true))
        $needed=[bool]$module.ResolveMethod(0x0601439E).Invoke($null,(,$derived))
        $request=$null;$desired=$total
        if($needed){
            $method=$module.ResolveMethod(0x060143C3);$null=$method.Invoke($null,@($derived,$null,$null))
            $request=$method.DeclaringType.GetField('OfflineTotalWarDeckSave',$flags).GetValue($null)
            $desired=[Activator]::CreateInstance($total.GetType())
            $desired.DeckInfo.AddRange($request.DeckInfo);$desired.ContentsItemInfo.AddRange($request.ContentsItemInfo)
        }
        Write-Session @{kind='deck_plan';needed=$needed;source='TotalWarUI14425/1439D/1439E/143C5/143C3';
            saved=(Encode-NativeMessage $total);desired=(Encode-NativeMessage $desired);
            request=$(if($request){Encode-NativeMessage $request}else{$null})}
        return
    }
    $userGet=$module.ResolveMethod(0x06019246);$userGet.DeclaringType.GetField('OfflineUser',$flags).SetValue($null,[Activator]::CreateInstance($userGet.ReturnType))
    $queue=$managerType.GetField('OfflineCostumeQueues',$flags);$queue.SetValue($null,[Activator]::CreateInstance($queue.FieldType))
    # Unity normally constructs the separate display grid used by 103C(null)
    # in original InitBattleCommon when engine V2 is active. Use its original
    # constructor; it is not the authoritative engine grid or a rule patch.
    $gridType=$module.ResolveMethod(0x06000C70).DeclaringType
    foreach($f in $managerType.GetFields($flags)){
        if(-not $f.IsStatic -and $f.FieldType -eq $gridType -and $null -eq $f.GetValue($manager)){$f.SetValue($manager,[Activator]::CreateInstance($gridType))}
    }
    $teamType=$module.ResolveMethod(0x06000F08).GetParameters()[3].ParameterType
    $teamsEnum=@{red=[Enum]::Parse($teamType,'TT_RED');blue=[Enum]::Parse($teamType,'TT_BLUE')}
    $playType=$module.ResolveMethod(0x06000FA6).DeclaringType
    foreach($name in @('red','blue')){
        $play=[Activator]::CreateInstance($playType,[object[]]@($teamsEnum[$name]))
        Set-NativeField $manager $(if($name -eq 'red'){'s_2a79d903'}else{'s_55c705cb'}) $play
    }
    $info=Parse-NativeRow $inputData.runtime.totalwar_info
    if($info.GetType().FullName -cne 'Proto.Net.TotalWarInfoResponse' -or [int]$info.EngineType -ne 1){throw 'Current TotalWarInfo original V2 engine version is required'}
    $collection=$null
    if($Session){
        Write-Session @{kind='prepared';mode=18;pack_id=3005;battle_deck=1;collection_buffs_deferred=$true}
        $command=Read-Session 'collection_refreshed';$collection=Parse-NativeRow $command.response
        if($collection.GetType().FullName -cne 'Proto.Net.AllCharRefreshResponse'){throw 'A real current AllCharRefresh response is required'}
    }
    # TotalWarInfo's original143A1 chooses V1/V2; this mode never BattleEnters.
    $null=$module.ResolveMethod(0x06001264).Invoke($engine,@([int]$info.EngineType -eq 1))
    $null=$module.ResolveMethod(0x0600126A).Invoke($engine,@())
    $null=$module.ResolveMethod(0x0600071B).Invoke($manager,@())
    if(-not $module.ResolveMethod(0x060006BA).Invoke($manager,@())){throw 'Original TotalWar dispatch inactive'}
    foreach($name in @('red','blue')){
        $buffType=$module.ResolveMethod(0x060011D4).GetParameters()[1].ParameterType
        $buffs=[Activator]::CreateInstance([Collections.Generic.List``1].MakeGenericType($buffType.GetGenericArguments()))
        # Original6EF4/6F12 populate collection stats;0755 installs the list.
        if($Session -and $name -eq 'blue'){foreach($b in $collection.BuffStatInfo){$buffs.Add($b)}}
        $null=$module.ResolveMethod(0x060011D4).Invoke($engine,@($teamsEnum[$name],$buffs))
    }
    # Original0755 clears the TotalWar current attack unit before play data.
    $attack=$module.ResolveMethod(0x0600119A).Invoke($engine,@())
    $null=$module.ResolveMethod(0x06000C96).Invoke($attack,@($null))
    $extra=$module.ResolveField(0x04000573);$extra.SetValue($manager,[Activator]::CreateInstance($extra.FieldType))
    foreach($name in @('red','blue')){$null=$module.ResolveMethod(0x06000737).Invoke($manager,@($teamsEnum[$name],$false,$true))}
    $startMethod=$module.ResolveMethod(0x060143D4);$null=$startMethod.Invoke($null,@($null))
    $request=$startMethod.DeclaringType.GetField('OfflineTotalWarStart',$flags).GetValue($null)
    $active=@($total.DeckInfo|Where-Object PlayType -eq 0);$cheer=@($total.DeckInfo|Where-Object PlayType -eq 1)
    $activeRequest=@($request.BlueCharInfo|Where-Object TotalWarPlayType -eq 0);$cheerRequest=@($request.BlueCharInfo|Where-Object TotalWarPlayType -eq 1)
    if($request.Seq -ne 0 -or $request.BattleIndex -ne 1 -or $activeRequest.Count -ne $active.Count -or $cheerRequest.Count -ne $cheer.Count){throw 'Original TotalWar Start roster differs from current independent deck'}
    $state=TotalWar-State
    if($state.mode -ne 18 -or $state.teams.red.Count -ne 1 -or $state.teams.red[0].hp -ne 1000000 -or $state.teams.blue.Count -ne $active.Count){throw 'Original TotalWar boss HP or active roster initialization failed'}
    $ready=@{kind='ready';mode=18;pack_id=3005;battle_deck=1;initialized=$true;active=$active.Count;cheer=$cheer.Count;cheer_bonus=$state.cheer_bonus;request=(Encode-NativeMessage $request);state=$state;collection_buffs_applied=[bool]$Session;buff_count=$(if($Session){$collection.BuffStatInfo.Count}else{0});engine_type=[int]$info.EngineType;engine_source='TotalWarInfo';collection=$(if($Session){Encode-NativeMessage $collection}else{$null})}
    Write-Session $ready
    if($ValidateOnly){return}
    $command=Read-Session 'start_accepted';$response=Parse-NativeRow $command.response
    if($response.GetType().FullName -cne 'Proto.Net.TotalWarBattleStartResponse'){throw 'Real typed TotalWar Start response required'}
    $closure=$startMethod.DeclaringType.GetField('OfflineTotalWarStartClosure',$flags).GetValue($null)
    $bytes=[Convert]::FromBase64String($command.response.pb)
    if(-not $module.ResolveMethod(0x060143F2).Invoke($closure,@($bytes,0,0))){throw 'Original TotalWar Start callback rejected response'}
    $actualSeed=[ulong]$module.ResolveMethod(0x060006F7).Invoke($manager,@())
    $expectedSeed=[BitConverter]::ToUInt64([BitConverter]::GetBytes([long]$response.BattleRandomSeed),0)
    if($actualSeed -ne $expectedSeed){throw 'Original TotalWar signed seed conversion differs from response'}
    Write-Session @{kind='wait_server';mode=18;seed_applied=$true;seed=[long]$response.BattleRandomSeed;seed_u64=$actualSeed.ToString()}
    $command=Read-Session 'verified_skip';$verified=Parse-NativeRow $command.response
    if($verified.GetType().FullName -cne 'Proto.Net.BattleVerifyStateResponse' -or $verified.State -notin @(2,3) -or [int]$verified.TeamType -ne 1){throw 'A terminal server-verified TotalWar blue-win is required before official skip End'}
    $null=$module.ResolveMethod(0x06000636).Invoke($manager,@($true))
    $endMethod=$module.ResolveMethod(0x060143D6);$null=$endMethod.Invoke($null,@())
    $finish=$endMethod.DeclaringType.GetField('OfflineTotalWarEnd',$flags).GetValue($null)
    if($finish.Seq -ne 0 -or $finish.ScoreInfo.Count -ne 0 -or $module.ResolveMethod(0x06000635).Invoke($manager,@())){throw 'Original official-skip End branch did not reset flag or emitted local scores'}
    Write-Session @{kind='terminal';mode=18;official_skip=$true;server_state=[int]$verified.State;request=(Encode-NativeMessage $finish)}
}catch{
    Write-Session @{kind='failure';error='Original TotalWar host failed; inspect private evidence'}
    @{exception=$_.Exception.ToString();script_stack=$_.ScriptStackTrace;state=$state;frames=@([Diagnostics.StackTrace]::new($_.Exception.GetBaseException(),$true).GetFrames()|ForEach-Object{@{token=('0x{0:X8}' -f $_.GetMethod().MetadataToken);offset=$_.GetILOffset();method=$_.GetMethod().Name}})}|ConvertTo-Json -Depth 12|Set-Content (Join-Path (Split-Path -Parent $InputPath) 'totalwar-failure.private.json') -Encoding utf8
    throw
}
