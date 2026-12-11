param([switch]$Build,[switch]$Run,[switch]$HostOnly,[ValidateSet('normal','turn')][string]$Phase='normal',
      [string]$BootstrapBase='local-validation/2026-11-16/arena-complete/native-parity/bootstrap',
      [string]$BootstrapAssembly='local-validation/2026-11-16/arena-complete/native-parity/bootstrap/bootstrap-native.dll',
      [string]$OraclePath='local-validation/2026-11-16/arena-complete/native-parity/action/bootstrap-action-oracle.dll',
      [string]$Base='local-validation/2026-11-16/arena-complete/native-parity/action/frozen')
$ErrorActionPreference='Stop'
$null=New-Item -ItemType Directory -Path $Base -Force
$oracle=$OraclePath
$unityOracle=Join-Path (Split-Path $oracle) 'unity-guaranteed-rng/UnityEngine.CoreModule.dll'
if($Build){
    & ./tools/native_battle_actions.ps1 -Build -InputAssembly $BootstrapAssembly -OraclePath $oracle -Base $Base
}
if(-not $Run){return}
$unityAssembly=if($Phase -eq 'turn'){
    if(-not(Test-Path -LiteralPath $unityOracle)){throw 'Build the external Unity RNG host before running turn mode'}
    [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $unityOracle).Path)
}else{$null}
$state=if($Phase -eq 'turn'){
    & ./tools/native_battle_bootstrap.ps1 -Run -PassThru -BattleReady -OraclePath $oracle -Base $BootstrapBase
}else{& ./tools/native_battle_bootstrap.ps1 -Run -PassThru -OraclePath $oracle -Base $BootstrapBase}
if($state.units.Count -ne 10 -or $state.summary.failures){throw 'Native constructor initialization failed'}
$assembly=$state.assembly;$module=$assembly.ManifestModule;$aliases=$state.aliases
$flags=[Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
function Get-Value($object,[string]$name){
    $actual=if($aliases.$name){$aliases.$name}else{$name}
    $type=$object.GetType()
    while($type){
        $field=$type.GetField($actual,$flags)
        if($field){return ,$field.GetValue($object)}
        $type=$type.BaseType
    }
    $property=$object.GetType().GetProperty($actual,$flags)
    if($property){return ,$property.GetValue($object)}
    throw "Missing native value $name"
}
function New-Empty($type){
    $object=[Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
    foreach($field in $type.GetFields($flags)){
        if($field.FieldType.IsGenericType -and -not $field.FieldType.IsAbstract -and -not $field.FieldType.IsInterface){
            try{$field.SetValue($object,[Activator]::CreateInstance($field.FieldType))}catch{}
        }
    }
    return ,$object
}
function Parse-FrozenRow($item){
    $type=$assembly.GetType($item.type,$true)
    $parser=$type.GetProperty('Parser').GetValue($null)
    return $parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]])).Invoke($parser,(,[Convert]::FromBase64String($item.pb)))
}
function Assert-GuaranteedAutoSkills{
    $ids=[Collections.Generic.HashSet[int]]::new()
    foreach($team in $state.inputData.teams){foreach($item in $team.inventory){$null=$ids.Add([int](Parse-FrozenRow $item).Id)}}
    $groups=[Collections.Generic.HashSet[int]]::new()
    $found=[Collections.Generic.HashSet[int]]::new()
    foreach($item in $state.inputData.tables.CostumeTable){
        $row=Parse-FrozenRow $item
        if($ids.Contains([int]$row.Id)){$null=$found.Add([int]$row.Id);$null=$groups.Add([int]$row.SkillGroupId)}
    }
    if($found.Count -ne $ids.Count){throw 'Candidate costume design missing from frozen input'}
    $checked=0
    foreach($item in $state.inputData.tables.SkillTable){
        $row=Parse-FrozenRow $item
        if($groups.Contains([int]$row.GroupId)){
            if([double]$row.SkillUseRate -ne 1.0){throw "Unsupported probabilistic Unity skillUseRate at skill group $($row.GroupId)"}
            $checked++
        }
    }
    if(-not $checked){throw 'No guaranteed auto-skill candidates verified'}
    $random=$unityAssembly.GetType('UnityEngine.Random',$true)
    $random.GetField('OfflineGuaranteedRanges',$flags).SetValue($null,$true)
    return @{costumes=$found.Count;skill_groups=$groups.Count;skill_rows=$checked;required_skill_use_rate=1.0}
}
function Snapshot-Units{
    $entries=[Collections.Generic.List[object]]::new()
    foreach($team in @('blue','red')){
        $sources=@($state.units|Where-Object team -eq $team)
        $roster=$module.ResolveMethod(0x060011FC).Invoke($engine,@($sources[0].teamValue))
        $active=@($roster|Where-Object{[int](Get-Value $_ 'CharId') -gt 0})
        if($active.Count -or ($Phase -eq 'turn' -and $script:controllerStarted)){
            foreach($u in $active){$entries.Add(@{unit=$u;team=$team;characterId=[int](Get-Value $u 'CharId');
                grid=[int](Get-Value $u 'GridIndex');sequence=$module.ResolveMethod(0x06000D2E).Invoke($u,@());
                inventoryIndex=[long](Get-Value $u 's_bcd7f5cc')})}
        }else{foreach($source in $sources){$entries.Add($source)}}
    }
    return @($entries|ForEach-Object{
        $u=$_.unit
        @{team=$_.team;character=$_.characterId;grid=$_.grid;sequence=$_.sequence;
          identity=$_.inventoryIndex;
          hp=$module.ResolveMethod(0x06000E52).Invoke($u,@());
          reserved_costume=[int](Get-Value $u 'CostumeId');current_costume=[int](Get-Value $u 's_be53baa4');
          last_action_turn=[int](Get-Value $u 's_5a850e66');critical_mode=[int](Get-Value $u 's_127b1678');
          stats=@($module.ResolveMethod(0x06000E53).Invoke($u,@()))+@(1..9|ForEach-Object{
              $m=$module.ResolveMethod(0x06000E50);$stat=[Enum]::ToObject($m.GetParameters()[0].ParameterType,$_)
              $m.Invoke($u,@($stat,$false))
          });
          chain=$module.ResolveMethod(0x06000D63).Invoke($u,@());
          last_damage=$module.ResolveMethod(0x06000E1A).Invoke($u,@());
          effects=@((Get-Value $u 's_82ad4fce')|ForEach-Object{
              $effect=$_
              @{id=$module.ResolveMethod(0x06001352).Invoke($effect,@()).Id;type=$effect.GetType().FullName;
                creator_character=[int](Get-Value (Get-Value $effect 's_1b4e40ca') 'CharId');
                creator_team=$(if([int](Get-Value (Get-Value $effect 's_1b4e40ca') 'Team') -eq 1){'blue'}else{'red'});
                value=$module.ResolveMethod(0x06001357).Invoke($effect,@());
                magic=$module.ResolveMethod(0x06001358).Invoke($effect,@());
                turns=$module.ResolveMethod(0x06001359).Invoke($effect,@());
                elapsed=[int](Get-Value $effect 's_0cdfd96f');added=[int](Get-Value $effect 's_0ef64678');
                consumed=[int](Get-Value $effect 's_92c0c69a');duration_adjustment=[int](Get-Value $effect 's_c8cfc2d3')}
          })}
    })
}
function Snapshot-Battle{
    $turnInfo=Get-Value $engine 's_e6098b94'
    $sp=@{}
    foreach($team in @('blue','red')){
        $teamValue=@($state.units|Where-Object team -eq $team)[0].teamValue
        $play=$module.ResolveMethod(0x060011FA).Invoke($engine,@($teamValue))
        $sp[$team]=@{current=$module.ResolveMethod(0x06000F8D).Invoke($play,@());
            reserved=$module.ResolveMethod(0x06000F8F).Invoke($play,@());
            reserved_burst=$module.ResolveMethod(0x06000F91).Invoke($play,@());
            last_burst=$module.ResolveMethod(0x06000F93).Invoke($play,@())}
    }
    $rng=Get-Value $engine 's_59ce09c9'
    $rngFields=@($rng.GetType().GetFields($flags))
    $words=@($rngFields|Where-Object {$_.FieldType -eq [ulong[]]})[0].GetValue($rng)
    $index=@($rngFields|Where-Object {$_.FieldType -eq [uint32]})[0].GetValue($rng)
    return @{turn=[int](Get-Value $turnInfo 's_5a850e66');result=[int](Get-Value $turnInfo 's_aa2710e8');
        sp=$sp;units=(Snapshot-Units);rng=@{words=@($words);index=$index}}
}
$manager=$state.manager;$engine=$state.engine
$managerType=$manager.GetType()
# PackManager is an external Unity host singleton. PvP has no entered story
# pack; leave its actual EnterPackDTO null and execute its original IsHiddenPack
# getter. The sentinel only supports Unity's managed null comparison.
$packType=$module.ResolveMethod(0x06002068).DeclaringType
$pack=New-Empty $packType
$baseType=$packType
while($baseType){
    $pointer=$baseType.GetField('m_CachedPtr',$flags)
    if($pointer){$pointer.SetValue($pack,[IntPtr]::new(1));break}
    $baseType=$baseType.BaseType
}
$packType.BaseType.GetField('m_Instance',$flags).SetValue($null,$pack)
$playgroundField=$managerType.GetField('_battlePlayGround',$flags)
if($playgroundField -and $null -eq $playgroundField.GetValue($manager)){
    $playgroundField.SetValue($manager,(New-Empty $playgroundField.FieldType))
}
$turnField=$managerType.GetField('_battleTurnManager',$flags)
if($null -eq $turnField.GetValue($manager)){$turnField.SetValue($manager,(New-Empty $turnField.FieldType))}
$processField=$managerType.GetField('_battleProcessManager',$flags)
if($null -eq $processField.GetValue($manager)){$processField.SetValue($manager,(New-Empty $processField.FieldType))}
$process=$processField.GetValue($manager)
foreach($field in $process.GetType().GetFields($flags)){
    if($field.FieldType -eq $module.ResolveMethod(0x0600119C).ReturnType){
        $field.SetValue($process,$module.ResolveMethod(0x0600119C).Invoke($engine,@()))
    }
}
$userGetter=$module.ResolveMethod(0x06019246)
$userGetter.DeclaringType.GetField('OfflineUser',$flags).SetValue($null,[Activator]::CreateInstance($userGetter.ReturnType))
$casterType=$module.ResolveMethod(0x060014ED).DeclaringType
foreach($field in $engine.GetType().GetFields($flags)){
    if($field.FieldType -eq $casterType -and $null -eq $field.GetValue($engine)){$field.SetValue($engine,[Activator]::CreateInstance($casterType))}
}
$settingsInput=Get-Content 'local-validation/2026-11-16/arena-complete/native-parity/action/settings-input.json' -Raw|ConvertFrom-Json
$guildField=$module.ResolveMethod(0x06003631).DeclaringType.GetField('OfflineGuildRaidDefault',$flags)
$parser=$guildField.FieldType.GetProperty('Parser').GetValue($null)
$guild=$parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]])).Invoke($parser,(,[Convert]::FromBase64String($settingsInput.guild_row_pb)))
$guildField.SetValue($null,$guild)
$module.ResolveMethod(0x060011C6).Invoke($engine,@([ulong]$state.inputData.seed))|Out-Null
if($Phase -eq 'turn'){
    $guaranteedAuto=Assert-GuaranteedAutoSkills
    if($HostOnly){return $state}
    # BattleStart 703 invokes A59(BLUE/RED) before ordinary 1046 selection.
    # A59/A68/A6B record priority cooldowns and reserve display SP; the native
    # machine independently creates effects and charges SP in 1167 -> 12C1.
    # No animation coroutine or Python-generated decision is substituted.
    $priorityController=New-Empty ($module.ResolveMethod(0x06000A59).DeclaringType)
    foreach($team in @('blue','red')){
        $teamValue=@($state.units|Where-Object team -eq $team)[0].teamValue
        $null=$module.ResolveMethod(0x06000A59).Invoke($priorityController,@($teamValue,$false))
    }
    $script:observations=[Collections.Generic.List[object]]::new()
    $script:logTail=[Collections.Generic.List[string]]::new()
    $displayAudits=[Collections.Generic.List[object]]::new()
    $initial=Snapshot-Battle
    $callback=[Action[object]]{
        param($message)
        $line=[string]$message
        if($script:logTail.Count -gt 100){$script:logTail.RemoveAt(0)}
        $script:logTail.Add($line)
        if($line.StartsWith('[ProcessBattle ProcessAction_Machine]')){
            $script:observations.Add(@{phase='before_action';log=$line;state=(Snapshot-Battle)})
        }
    }
    $managerType.GetField('OfflineLogObserver',$flags).SetValue($null,$callback)
    try{
        for($watchdog=0;$watchdog -lt 200;$watchdog++){
            $projected=if($watchdog -gt 0){& $state.projectDisplay}else{$null}
            $engineBeforeAuto=& $state.fingerprintEngine
            foreach($team in @('blue','red')){
                $teamValue=@($state.units|Where-Object team -eq $team)[0].teamValue
                $null=$module.ResolveMethod(0x06001046).Invoke($null,@($teamValue,$null))
            }
            $engineAfterAuto=& $state.fingerprintEngine
            if($engineBeforeAuto -ne $engineAfterAuto){throw 'Native display auto-selection mutated the authoritative machine graph'}
            $displayAudits.Add(@{turn_index=$watchdog;projection=$projected;
                before_auto=$engineBeforeAuto;after_auto=$engineAfterAuto;auto_left_machine_unchanged=$true})
            $script:controllerStarted=$true
            $ended=$module.ResolveMethod(0x0600125C).Invoke($engine,@())
            # BattlePlayManager restores reserve/display mode immediately
            # after each125C call, before the next1046 selection. Without it,
            # later auto checks read machine SP while reserving display SP.
            $null=$module.ResolveMethod(0x06001258).Invoke($engine,@($true))
            $script:observations.Add(@{phase='turn_return';ended=[bool]$ended;state=(Snapshot-Battle)})
            if($ended){break}
        }
    }catch{
        @{exception=$_.Exception.ToString();logs=$script:logTail.ToArray();observations=$script:observations.ToArray();
          frames=@([Diagnostics.StackTrace]::new($_.Exception.GetBaseException(),$true).GetFrames()|ForEach-Object{
            @{token=('0x{0:X8}' -f $_.GetMethod().MetadataToken);offset=$_.GetILOffset();method=$_.GetMethod().Name}})}|
            ConvertTo-Json -Depth 16|Set-Content (Join-Path $Base 'turn-failure.private.json') -Encoding utf8
        throw
    }finally{$managerType.GetField('OfflineLogObserver',$flags).SetValue($null,$null)}
    @{kind='Complete original125C/125D/125E/1260 machine turn and original actions from frozen pre-battle inputs';
      game_requests=0;settlement_inputs=0;initial=$initial;observations=$script:observations.ToArray();
      logs=$script:logTail.ToArray();watchdog_limit=200;ended=[bool]$ended;
      oracle_sha256=(Get-FileHash -LiteralPath $oracle -Algorithm SHA256).Hash;
      host_bridge=@{preparation='Independent original ctor/737/FA6 display records; original881 priority hydration; originalA59/A68/A6B priority reservations; original1046/1118 auto reservations; original1262/127F import and1167/12C1 priority effects';
          view_time='BattleProcessManager current TurnInfo references actual native engine119C TurnInfo before controller';
          reserve_mode='Original1258(true), matching BattlePlayManager after each125C and before subsequent1046';
          null_ui=$true;presentation_replay_used=$false;second_turn_display_projection_used=($displayAudits.Count -gt 1);
          projections=$displayAudits.ToArray();
          limitation='Later turns use an explicit native machine-to-independent-display managed graph projection; full client presentation event replay and its timing are not claimed'};
      external_unity_rng=@{guaranteed_candidates=$guaranteedAuto;calls=$unityAssembly.GetType('UnityEngine.Random').GetField('OfflineRangeCalls',$flags).GetValue($null)}}|
        ConvertTo-Json -Depth 16|Set-Content (Join-Path $Base 'turn-output.private.json') -Encoding utf8
    Write-Output "Executed original machine controller; observations=$($script:observations.Count);ended=$ended"
    return
}
$actor=@($state.units|Where-Object team -eq blue|Sort-Object sequence)[0]
$target=@($state.units|Where-Object team -eq red|Sort-Object sequence)[0]
$normal=$module.ResolveMethod(0x0600107B)
$targets=[Activator]::CreateInstance($normal.GetParameters()[1].ParameterType)
$targets.Add($target.unit)
$before=Snapshot-Units
try{$normal.Invoke($null,@($actor.unit,$targets,$engine))|Out-Null}
catch{
    $failure=@{exception=$_.Exception.ToString();frames=@([Diagnostics.StackTrace]::new($_.Exception.GetBaseException(),$true).GetFrames()|ForEach-Object{
        @{token=('0x{0:X8}' -f $_.GetMethod().MetadataToken);offset=$_.GetILOffset();method=$_.GetMethod().Name}
    })}
    $failure|ConvertTo-Json -Depth 8|Set-Content (Join-Path $Base 'failure.private.json') -Encoding utf8
    throw
}
$rng=Get-Value $engine 's_59ce09c9'
$rngFields=@($rng.GetType().GetFields($flags)|ForEach-Object{@{name=$_.Name;type=$_.FieldType.FullName;value=$_.GetValue($rng)}})
$report=@{kind='Original F0C initialization and whole107B normal action, frozen pre-battle inputs';
    game_requests=0;settlement_inputs=0;seed=$state.inputData.seed;initialization=$state.summary;
    actor=@{team=$actor.team;character=$actor.characterId};targets=@(@{team=$target.team;character=$target.characterId});
    before=$before;after=(Snapshot-Units);rng=$rngFields;
    limitations=@('Explicit first red recipient input supplied; native target selection and turn preparation not claimed.',
                  'Normal action intentionally selected without skill reservation; no full battle claim.',
                  'Original cached row getters, constructor/stat math,107B/math/receiver/death/counter/hit/chain retained; external display/statistics sinks documented in source-index.json.')}
$report|ConvertTo-Json -Depth 12|Set-Content (Join-Path $Base 'normal-output.private.json') -Encoding utf8
Write-Output 'Executed whole original107B on constructor-initialized frozen teams'
