param([string]$Base='local-validation/2026-11-17/event-combat/native',
      [string]$OraclePath='', [int]$Limit=0)
$ErrorActionPreference='Stop'
if(-not $OraclePath){$OraclePath=Join-Path $Base 'pve-action-oracle.dll'}
# This process is strictly offline. It loads current design rows, not account
# state, captured round packets, outcomes, or presumed surviving units.
$hostData=. "$PSScriptRoot/native_battle_bootstrap.ps1" -Run -TablesOnly -PassThru -Base $Base -OraclePath $OraclePath
$assembly=$hostData.assembly
$manager=$hostData.manager
$module=$assembly.ManifestModule
$flags=[Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
function Get-NativeField($target,[string]$name){
    $actual=if($aliases.$name){$aliases.$name}else{$name}
    $field=$target.GetType().GetField($actual,$flags)
    if(-not $field){$field=$target.GetType().GetField(('<'+$actual+'>k__BackingField'),$flags)}
    if($field){return ,$field.GetValue($target)}
    return ,$target.GetType().GetProperty($actual,$flags).GetValue($target)
}
$packType=$module.ResolveMethod(0x06002068).DeclaringType
$pack=[Runtime.Serialization.FormatterServices]::GetUninitializedObject($packType)
$baseType=$packType
while($baseType){
    $pointer=$baseType.GetField('m_CachedPtr',$flags)
    if($pointer){$pointer.SetValue($pack,[IntPtr]::new(1));break}
    $baseType=$baseType.BaseType
}
# Common event/MH decks are outside hidden story packs. This is an explicit
# host singleton; the original IsHiddenPack getter runs against its null DTO.
$packType.BaseType.GetField('m_Instance',$flags).SetValue($null,$pack)
$guildField=$module.ResolveMethod(0x06003631).DeclaringType.GetField('OfflineGuildRaidDefault',$flags)
$guildRows=$hostData.nativeRows.GuildRaidDefaultTable
if($guildRows.Count -ne 1){throw 'Expected the current unique GuildRaidDefault row'}
$guildField.SetValue($null,$guildRows[0].row)
$ctor=$module.ResolveMethod(0x06000F08)
$team=[Enum]::Parse($ctor.GetParameters()[3].ParameterType,'TT_RED')
$statsNames=@('s_797e687d','s_947a770d','s_4a8f4939','s_17e583f5','s_5fb22487','s_baff9526','s_2890feb1','s_25a23cdf','s_7f39c7c2')
$results=[Collections.Generic.List[object]]::new()
$number=0
foreach($case in $hostData.inputData.cases){
    if($Limit -gt 0 -and $number -ge $Limit){break}
    $number++
    $result=@{case=$number;mode=$case.mode;hunt_id=$case.hunt_id;level=$case.level;success=$false;differences=@()}
    try{
        $deck=Parse-NativeRow $case.deck
        $result.deck=$deck.Id
        $engine=$module.ResolveMethod(0x06001278).Invoke([object[]]@())
        $modeType=$engine.GetType().GetProperty($aliases.s_9ca15eab,$flags).PropertyType
        $mode=[Enum]::Parse($modeType,$case.mode)
        Set-NativeField $engine 's_9ca15eab' $mode
        $playStateType=$manager.GetType().GetProperty($aliases.s_d5d3da76,$flags).PropertyType
        Set-NativeField $manager 's_d5d3da76' ([Enum]::Parse($playStateType,'BMT_NORMAL'))
        Set-NativeField $manager 's_32a0af85' $engine
        $unitList=[Activator]::CreateInstance([Collections.Generic.List``1].MakeGenericType([type[]]@($ctor.DeclaringType)))
        for($i=0;$i -lt $deck.CharId.Count;$i++){
            $unit=$ctor.Invoke([object[]]@([int]$deck.CharId[$i],[int]$deck.Level[$i],$engine,$team))
            Set-NativeField $unit 'GridIndex' ([int]$deck.Position[$i])
            Set-NativeField $unit 's_1258162d' ([int]$deck.Sequence[$i])
            $null=$module.ResolveMethod(0x06000E57).Invoke($unit,@([double]$deck.DamageRate,[double]$deck.HealthRate))
            $unitList.Add($unit)
        }
        if($case.mode -eq 'MonsterHunt'){
            $body=@($unitList | Where-Object {(Get-NativeField $_ 'GridIndex') -eq $case.body_position})
            if($body.Count -ne 1){throw 'Current design must select exactly one body'}
            # Execute the whole original part/body initializer, including its
            # skill roster, level scaling, links and shared attribute clones.
            $null=$module.ResolveMethod(0x06001168).Invoke($engine,@($unitList,[int]$case.hunt_id,[int]$case.level,$false))
        }
        $units=@($unitList);$expected=@($case.comparison_only)
        $compared=0;$differences=@();$attributes=@()
        for($i=0;$i -lt $units.Count;$i++){
            $stats=Get-NativeField $units[$i] 's_5c2861b9'
            $values=@($statsNames | ForEach-Object {Get-NativeField $stats $_})
            $attributes+=,@{position=(Get-NativeField $units[$i] 'GridIndex');values=$values}
            for($j=0;$j -lt 9;$j++){
                $compared++
                if([double]$values[$j] -ne [double]$expected[$i][$j]){
                    $differences+=@{unit=$i;stat=($j+1);native=$values[$j];python=$expected[$i][$j]}
                }
            }
        }
        if($case.change_steps){
            Set-NativeField $engine 's_4b8016dc' ([int]$case.hunt_id)
            $null=$module.ResolveMethod(0x06001264).Invoke($engine,@($true))
            # Original125C's first instruction selects authoritative machine
            # state, rather than the separate presentation projection.
            Set-NativeField $engine 's_a43e1e47' $false
            $redPlay=Get-NativeField $engine 's_21ce86f3'
            $redRoster=Get-NativeField $redPlay 's_4b1306d7'
            $redRoster.Clear()
            foreach($u in $unitList){$redRoster.Add($u.psobject.BaseObject)}
            $turnInfo=Get-NativeField $engine 's_e6098b94'
            $changeResults=@()
            foreach($step in $case.change_steps){
                Set-NativeField $turnInfo 's_5a850e66' ([int]$step.turn)
                Set-NativeField $turnInfo 's_f55176cb' ([int]$step.action)
                foreach($u in $unitList){Set-NativeField $u 's_e91642e4' ([int]$step.chain)}
                $triggered=$null
                switch($step.op){
                    'action' {$triggered=[bool]$module.ResolveMethod(0x06001214).Invoke($engine,@($false))}
                    'end' {$null=$module.ResolveMethod(0x06001194).Invoke($engine,@())}
                    'begin' {
                        (Get-NativeField $engine 's_33617c88').Clear()
                        $triggered=[bool]$module.ResolveMethod(0x06001215).Invoke($engine,@())
                    }
                    default {throw 'Unknown MH change input operation'}
                }
                $observed=@{count=[int](Get-NativeField $engine 's_06823ff6');
                    armed=[bool](Get-NativeField $engine 's_36805da5');
                    action_indices=@((Get-NativeField $engine 's_33617c88'));
                    triggered=$triggered;damage_multiplier=$module.ResolveMethod(0x06000EFA).Invoke($body[0].psobject.BaseObject,@())}
                foreach($name in @('count','armed','triggered','damage_multiplier','action_indices')){
                    $compared++
                    $native=ConvertTo-Json -InputObject $observed[$name] -Compress
                    $python=ConvertTo-Json -InputObject $step.comparison_only.$name -Compress
                    if($native -cne $python){$differences+=@{step=$step.op;turn=$step.turn;field=$name;native=$observed[$name];python=$step.comparison_only.$name}}
                }
                $changeResults+=@{op=$step.op;turn=$step.turn;state=$observed}
            }
            $result.change_steps=$changeResults
        }
        $result.attributes=$attributes;$result.compared=$compared;$result.differences=$differences
        $result.success=$differences.Count -eq 0
    }catch{
        $result.exception=$_.Exception.ToString()
        $result.script_stack=$_.ScriptStackTrace
        $result.frames=@([Diagnostics.StackTrace]::new($_.Exception.GetBaseException(),$true).GetFrames() | ForEach-Object {
            @{method=$_.GetMethod().Name;token=('0x{0:X8}' -f $_.GetMethod().MetadataToken);offset=$_.GetILOffset()}
        })
    }
    $results.Add($result)
}
$results.ToArray() | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath (Join-Path $Base 'pve-attributes.private.json') -Encoding utf8
$summary=@{kind='Offline current-design original F08/E57/1168/3AD6 attribute differential';
    cases=$results.Count;failures=@($results|Where-Object {-not $_.success}).Count;
    compared=($results|Measure-Object compared -Sum).Sum;
    differences=@($results|ForEach-Object {$_.differences}).Count;
    game_requests=0;settlement_inputs=0;full_combat_verified=$false}
$summary|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $Base 'pve-attributes-summary.json') -Encoding utf8
$summary|ConvertTo-Json -Compress
if($summary.failures){exit 1}
