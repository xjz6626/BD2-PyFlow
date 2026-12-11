param([Parameter(Mandatory=$true)][string]$InputPath,
      [Parameter(Mandatory=$true)][string]$OutputDirectory,
      [string]$Base='local-validation/2026-11-17/event-combat/native',
      [string]$OracleName='pve-rounds.dll')
$ErrorActionPreference='Stop'
$null=New-Item -ItemType Directory -Path $OutputDirectory -Force
# Always isolate the input. Even future loader diagnostics must not touch the
# original combat directory supplied to this audit.
$auditSource=(Resolve-Path -LiteralPath $InputPath).Path
$auditCopy=Join-Path $OutputDirectory 'native-input.private.json'
if([IO.Path]::GetFullPath($auditCopy) -eq $auditSource){throw 'Audit input must be a separate copy'}
$auditBefore=(Get-FileHash -LiteralPath $auditSource -Algorithm SHA256).Hash
Copy-Item -LiteralPath $auditSource -Destination $auditCopy -ErrorAction Stop
$auditOracle=Join-Path $Base $OracleName
$hostData=. "$PSScriptRoot/native_battle_bootstrap.ps1" -Run -TablesOnly -PassThru -Base $Base -OraclePath $auditOracle -InputPath $auditCopy
$native=$hostData.assembly.ManifestModule
$idField=$native.ResolveField(0x040052E0)
$groupField=$native.ResolveField(0x040052E2)
$byId=[Activator]::CreateInstance($idField.FieldType)
$groups=[Activator]::CreateInstance($groupField.FieldType)
$idField.SetValue($null,$byId);$groupField.SetValue($null,$groups)
$upsert=$native.ResolveMethod(0x060070C8)
if(-not $upsert.IsStatic -or $upsert.GetParameters().Count -ne 1 -or $upsert.ReturnType -ne [void]){throw 'Original equipment upsert signature changed'}
$inputValue=$hostData.inputData
$messages=if($inputValue.party){$inputValue.party.raw_messages}else{$inputValue.raw_messages}
$equipment=Parse-NativeRow $messages.EquipInfo
foreach($row in $equipment.EquipInfo){
    $byId.Add([long]$row.InvenIndex,$row)
    $null=$upsert.Invoke($null,[object[]]@($row))
}
if($byId.Count -ne $equipment.EquipInfo.Count){throw 'Complete inventory was truncated'}
if(@($groups.Keys|Where-Object{[long]$_ -le 0}).Count){throw 'A summon/non-owner received unequipped inventory'}
$owned=@($equipment.EquipInfo|Where-Object{$_.UseChar -gt 0})
if((@($groups.Values|ForEach-Object{$_.Count})|Measure-Object -Sum).Sum -ne $owned.Count){throw 'Equipped inventory count changed'}
foreach($row in $owned){
    $found=@($groups[[long]$row.UseChar]|Where-Object{$_.InvenIndex -eq $row.InvenIndex})
    if($found.Count -ne 1 -or -not [object]::ReferenceEquals($found[0],$row)){throw 'An actual owner equipment row changed'}
}
$sample=@($equipment.EquipInfo)[0]
if(-not $sample){throw 'A nonempty explicit equipment input is required'}
$zero=$sample.Clone();$zero.UseChar=0
$negative=$sample.Clone();$negative.UseChar=-1
$null=$upsert.Invoke($null,[object[]]@($zero));$null=$upsert.Invoke($null,[object[]]@($negative))
if(@($groups.Keys|Where-Object{[long]$_ -le 0}).Count){throw 'Original zero/negative owner rule failed'}
$duplicate=@($owned)[0]
if(-not $duplicate){throw 'An actual positive-owner fixture is required'}
$replacement=$duplicate.Clone();$replacement.SortId=$replacement.SortId+1
$count=$groups[[long]$duplicate.UseChar].Count
$null=$upsert.Invoke($null,[object[]]@($replacement))
$found=@($groups[[long]$duplicate.UseChar]|Where-Object{$_.InvenIndex -eq $duplicate.InvenIndex})
if($groups[[long]$duplicate.UseChar].Count -ne $count -or $found.Count -ne 1 -or -not [object]::ReferenceEquals($found[0],$replacement)){throw 'Original replacement created duplicate equipment'}
$original=[dnlib.DotNet.ModuleDefMD]::Load('E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll')
$compiled=[dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path $auditOracle).Path)
$checks=@{}
foreach($token in @(0x060070C8,0x060070C9,0x060070D7)){
    $left=($original.ResolveToken([uint32]$token).Body.Instructions|ForEach-Object ToString)-join "`n"
    $right=($compiled.ResolveToken([uint32]$token).Body.Instructions|ForEach-Object ToString)-join "`n"
    if($left -cne $right){throw ('Original equipment IL changed: {0:X8}' -f $token)}
    $checks[('{0:X8}' -f $token)]=$true
}
$original.Dispose();$compiled.Dispose()
if((Get-FileHash -LiteralPath $auditSource -Algorithm SHA256).Hash -cne $auditBefore){throw 'Original audit input changed'}
$result=@{source_input_sha256=$auditBefore;original_input_unchanged=$true;inventory_rows=$byId.Count;
    equipped_rows=$owned.Count;owner_groups=$groups.Count;owner_zero_absent=$true;negative_owner_absent=$true;
    actual_owner_rows_unchanged=$true;original_duplicate_replacement=$true;original_il=$checks;
    game_requests=0;mutations=0;synthetic_duplicate_and_nonowner_checks=$true;oracle=$OracleName}
$result|ConvertTo-Json -Depth 6|Set-Content (Join-Path $OutputDirectory 'owner-map-audit.private.json') -Encoding utf8
$result|ConvertTo-Json -Compress -Depth 6
