param([switch]$Run,
    [string]$BootstrapBase='local-validation/2026-11-16/arena-complete/native-parity/bootstrap',
    [int]$FocusRedCharacter=0,
    [string]$Base='local-validation/2026-11-16/arena-complete/special/existing-reservation-selection')
$ErrorActionPreference='Stop'
if(-not $Run){return}
$null=New-Item -ItemType Directory -Force -Path $Base
$localBootstrap=Join-Path $Base 'bootstrap'
$null=New-Item -ItemType Directory -Force -Path $localBootstrap
foreach($file in @('input.private.json','source-index.private.json')){
    Copy-Item -LiteralPath (Join-Path $BootstrapBase $file) -Destination (Join-Path $localBootstrap $file) -Force
}
$state=& ./tools/native_battle_frozen_actions.ps1 -Run -Phase turn -HostOnly -BootstrapBase $localBootstrap -Base (Join-Path $Base 'host')
$module=$state.assembly.ManifestModule;$engine=$state.engine;$aliases=$state.aliases
$flags=[Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
function Original([uint32]$token,$target,[object[]]$arguments=@()){
    return ,$module.ResolveMethod($token).Invoke($target,$arguments)
}
function Get-Native($target,[string]$name){
    $actual=if($aliases.$name){$aliases.$name}else{$name}
    $type=$target.GetType()
    while($type){$field=$type.GetField($actual,$flags);if($field){return ,$field.GetValue($target)};$type=$type.BaseType}
    $property=$target.GetType().GetProperty($actual,$flags)
    if($property){return ,$property.GetValue($target)}
    throw "Missing native value $name on $($target.GetType().FullName)"
}
function Set-Native($target,[string]$name,$value){
    $actual=if($aliases.$name){$aliases.$name}else{$name}
    $type=$target.GetType()
    while($type){
        $field=$type.GetField($actual,$flags)
        if($field){if($field.FieldType.IsEnum){$value=[Enum]::ToObject($field.FieldType,[int]$value)};$field.SetValue($target,$value);return}
        $type=$type.BaseType
    }
    $property=$target.GetType().GetProperty($actual,$flags)
    if($property -and $property.CanWrite){
        if($property.PropertyType.IsEnum){$value=[Enum]::ToObject($property.PropertyType,[int]$value)}
        $property.SetValue($target,$value);return
    }
    throw "Missing native setter $name"
}
function Parse-Row($item){
    $type=$state.assembly.GetType($item.type,$true);$parser=$type.GetProperty('Parser').GetValue($null)
    return ,$parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]])).Invoke($parser,(,[Convert]::FromBase64String($item.pb)))
}
function Snapshot($unit,$play){
    return @{reserved_costume=[int](Get-Native $unit 'CostumeId');current_costume=[int](Get-Native $unit 's_be53baa4');
        queue_index=[int](Get-Native $unit 's_481cedf9');current_sp=[int](Original 0x06000F8D $play);
        regular_reserved=[int](Original 0x06000F8F $play);burst_reserved=[int](Original 0x06000F91 $play);
        current_burst=[int](Original 0x06000D76 $unit);
        current_charged_cost=[int](Original 0x06000E65 $unit @((Get-Native $unit 's_04a9413a'),$true))}
}
$original=[dnlib.DotNet.ModuleDefMD]::Load('E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll')
$oracle=[dnlib.DotNet.ModuleDefMD]::Load($state.oraclePath)
$retained=[ordered]@{}
foreach($token in @(0x06001046,0x06001118,0x0600104C,0x0600104E,0x0600104F,0x06000E69,0x06000ED5,0x060007E9,0x0600084D)){
    $a=$original.ResolveToken([uint32]$token);$b=$oracle.ResolveToken([uint32]$token)
    if((($a.Body.Instructions|ForEach-Object ToString)-join "`n") -cne (($b.Body.Instructions|ForEach-Object ToString)-join "`n")){throw ('Original selection IL changed:0x{0:X8}'-f $token)}
    $retained[('0x{0:X8}'-f $token)]=@{unchanged=$true;instructions=$a.Body.Instructions.Count}
}
$original.Dispose();$oracle.Dispose()
$gateRows=@{}
foreach($item in $state.inputData.tables.BuffTable){
    $row=Parse-Row $item
    if($row.ClassType -eq 'BuffParent' -and $row.SubType -in @(1,4) -and -not $gateRows[[int]$row.SubType]){$gateRows[[int]$row.SubType]=$row}
}
$vectors=[Collections.Generic.List[object]]::new()
foreach($team in @('blue','red')){
    $play=$state.displayPlays[$team]
    $teamValue=@($state.units|Where-Object team -eq $team)[0].teamValue
    $sequence=Get-Native $play 's_292100db'
    $ordered=@($sequence|Where-Object{[int](Get-Native $_ 'CharId') -gt 0})
    $focus=@($ordered|Where-Object{(Get-Native $_ 's_7ca9c402').Count -gt 1})[0]
    if($team -eq 'red' -and $FocusRedCharacter){$focus=@($ordered|Where-Object{[int](Get-Native $_ 'CharId') -eq $FocusRedCharacter})[0]}
    if(-not $focus){$focus=$ordered[0]}
    $originalCostume=[int](Get-Native $focus 's_be53baa4')
    $originalDesign=[int](Get-Native $focus 's_6cfcc304')
    $inventory=@{}
    foreach($item in @($state.inputData.teams|Where-Object name -eq $team)[0].inventory){$row=Parse-Row $item;$inventory[[long]$row.InvenIndex]=$row}
    foreach($hasReservation in @($false,$true)){
        foreach($condition in @('alive','stunned','silenced','cooldown','insufficient_sp')){
            foreach($unit in $ordered){
                $null=Original 0x06000DF3 $unit @($true)
                $null=Original 0x06000DF5 $unit @([int]0)
                (Get-Native $unit 's_d7c5b6d6').Clear()
                (Get-Native $unit 's_eba34e50').Clear()
            }
            $null=Original 0x06000DF3 $focus @($false)
            $null=Original 0x06000EB3 $focus @($originalCostume,$originalDesign,$false)
            Set-Native $focus 's_481cedf9' ([int]0)
            $candidateIndex=[long](Original 0x06000ED5 $focus)
            $candidate=$inventory[$candidateIndex]
            if($candidateIndex -le 0){$candidate=@($inventory.Values|Where-Object{[int]$_.Id -eq $originalCostume})[0]}
            if(-not $candidate){throw "Original queued costume absent for team=$team current=$originalCostume positive_queue=$($candidateIndex -gt 0)"}
            $turn=if($team -eq 'blue'){1}else{2}
            $info=Get-Native $engine 's_e6098b94'
            Set-Native $info 's_5a850e66' ([int]$turn)
            Set-Native $info 's_b2b2cb4e' $teamValue
            Set-Native $engine 's_a43e1e47' $true
            foreach($pair in @(@(0x06000F8E,$(if($condition -eq 'insufficient_sp'){0}else{20})),@(0x06000F90,0),@(0x06000F92,0))){$null=Original $pair[0] $play @([int]$pair[1])}
            if($hasReservation){$null=Original 0x06000DF5 $focus @($originalCostume)}
            if($condition -in @('stunned','silenced')){
                $subtype=if($condition -eq 'stunned'){1}else{4}
                $effect=[Runtime.Serialization.FormatterServices]::GetUninitializedObject($module.ResolveMethod(0x06001352).DeclaringType)
                Set-Native $effect 's_4b436f61' ([int]$gateRows[$subtype].Id)
                (Get-Native $focus 's_d7c5b6d6').Add($effect)
            }
            if($condition -eq 'cooldown'){(Get-Native $focus 's_eba34e50').Add([int]$candidate.Id,[int]$turn)}
            $before=Snapshot $focus $play
            $engineBefore=& $state.fingerprintEngine
            try{
                $null=Original 0x06001046 $null @($teamValue,$null)
                $after=Snapshot $focus $play
                $engineAfter=& $state.fingerprintEngine
                $vectors.Add(@{team=$team;condition=$condition;has_reservation=$hasReservation;
                    old_costume=$originalCostume;queued_costume=[int]$candidate.Id;
                    queue_inventory_positive=($candidateIndex -gt 0);queue_count=(Get-Native $focus 's_7ca9c402').Count;
                    candidate_owned_burst=[int]$candidate.BurstLevel;
                    before=$before;after=$after;machine_unchanged=($engineBefore -eq $engineAfter);success=$true})
            }catch{
                $vectors.Add(@{team=$team;condition=$condition;has_reservation=$hasReservation;success=$false;
                    exception=$_.Exception.ToString();frames=@([Diagnostics.StackTrace]::new($_.Exception.GetBaseException(),$true).GetFrames()|ForEach-Object{@{token=('0x{0:X8}'-f $_.GetMethod().MetadataToken);offset=$_.GetILOffset()}})})
            }
        }
    }
}
$report=@{kind='Whole original1046/1118 on original independent manager display playdata';vectors=$vectors.ToArray();
    retained_original_methods=$retained;oracle_sha256=(Get-FileHash -LiteralPath $state.oraclePath -Algorithm SHA256).Hash;
    game_requests=0;settlement_inputs=0;failures=@($vectors|Where-Object{-not $_.success}).Count;
    explicit_inputs=@('Existing reserve absent/present','One enabled focus unit; other auto-selection disabled','BuffParent1/4 real row IDs',
        'Queued costume used this turn for cooldown input','Current SP0/20','Actual team turn and machine/display selector true');
    boundaries=@('HostOnly supplies original native initialization, original design/cache/protobuf state and independent manager display plays',
        'This invokes1046 directly; no outer preprocess/clear/UI event loop is claimed')}
$report|ConvertTo-Json -Depth 14|Set-Content -LiteralPath (Join-Path $Base 'selection-vectors.private.json') -Encoding utf8
@{vectors=$vectors.Count;failures=$report.failures;output=(Join-Path $Base 'selection-vectors.private.json')}|ConvertTo-Json
if($report.failures){exit 1}
