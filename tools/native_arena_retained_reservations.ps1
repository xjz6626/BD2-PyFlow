param(
    [switch]$Run,
    [string]$OraclePath = 'local-validation/2026-11-16/arena-complete/native-parity/action/bootstrap-action-oracle.dll',
    [string]$BootstrapBase = 'local-validation/2026-11-16/arena-complete/native-parity/bootstrap',
    [string]$Base = 'local-validation/2026-11-16/arena-complete/special/reservation-native'
)
$ErrorActionPreference = 'Stop'
$null = New-Item -ItemType Directory -Force -Path $Base
if (-not $Run) { return }
$localBootstrap = Join-Path $Base 'bootstrap'
$null = New-Item -ItemType Directory -Force -Path $localBootstrap
foreach ($file in @('input.private.json', 'source-index.private.json')) {
    Copy-Item -LiteralPath (Join-Path $BootstrapBase $file) -Destination (Join-Path $localBootstrap $file) -Force
}
$localOracle = Join-Path $Base 'reservation-oracle.dll'
Copy-Item -LiteralPath $OraclePath -Destination $localOracle -Force
$unityPath = Join-Path (Split-Path $OraclePath) 'unity-guaranteed-rng/UnityEngine.CoreModule.dll'
$unity = [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $unityPath).Path)
$flags = [Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
$unity.GetType('UnityEngine.Random', $true).GetField('OfflineGuaranteedRanges', $flags).SetValue($null, $true)
$state = & ./tools/native_battle_bootstrap.ps1 -Run -PassThru -BattleReady -OraclePath $localOracle -Base $localBootstrap
if ($state.summary.failures) { throw 'Native bootstrap failed' }
$assembly = $state.assembly
$module = $assembly.ManifestModule
$aliases = $state.aliases
$engine = $state.engine
$originalIl = [dnlib.DotNet.ModuleDefMD]::Load('E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll')
$oracleIl = [dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path -LiteralPath $localOracle).Path)
$retained = [ordered]@{}
foreach ($token in @(0x060011EB, 0x060012C7, 0x060011F4, 0x060011F5, 0x0600104C,
        0x0600104E, 0x0600104F, 0x06001045, 0x06001060, 0x06000E65, 0x06000E69,
        0x06000E7C, 0x06000E7D, 0x06000EA2, 0x06001442, 0x06001447,
        0x060011F3, 0x060012CC, 0x06000EE3, 0x06000D77, 0x06000D76,
        0x06000E67, 0x060030D7)) {
    $originalMethod = $originalIl.ResolveToken([uint32]$token)
    $oracleMethod = $oracleIl.ResolveToken([uint32]$token)
    $originalText = ($originalMethod.Body.Instructions | ForEach-Object ToString) -join "`n"
    $oracleText = ($oracleMethod.Body.Instructions | ForEach-Object ToString) -join "`n"
    if ($originalText -cne $oracleText) { throw ('Reservation native IL changed: 0x{0:X8}' -f $token) }
    $retained[('0x{0:X8}' -f $token)] = @{ unchanged = $true; instructions = $originalMethod.Body.Instructions.Count }
}
$originalIl.Dispose()
$oracleIl.Dispose()
function Invoke-Original([uint32]$token, $target, [object[]]$arguments = @()) {
    return ,$module.ResolveMethod($token).Invoke($target, $arguments)
}
function Get-State($target, [string]$name) {
    $actual = if ($aliases.$name) { $aliases.$name } else { $name }
    $type = $target.GetType()
    while ($type) {
        $field = $type.GetField($actual, $flags)
        if ($field) { return ,$field.GetValue($target) }
        $type = $type.BaseType
    }
    $property = $target.GetType().GetProperty($actual, $flags)
    if ($property) { return ,$property.GetValue($target) }
    throw "Native state absent: $name on $($target.GetType().FullName)"
}
function Set-State($target, [string]$name, $value) {
    $actual = if ($aliases.$name) { $aliases.$name } else { $name }
    $type = $target.GetType()
    while ($type) {
        $field = $type.GetField($actual, $flags)
        if ($field) {
            if ($field.FieldType.IsEnum) { $value = [Enum]::ToObject($field.FieldType, [int]$value) }
            $field.SetValue($target, $value)
            return
        }
        $type = $type.BaseType
    }
    $property = $target.GetType().GetProperty($actual, $flags)
    if ($property -and $property.CanWrite) {
        if ($property.PropertyType.IsEnum) { $value = [Enum]::ToObject($property.PropertyType, [int]$value) }
        $property.SetValue($target, $value)
        return
    }
    throw "Native state setter absent: $name"
}
function Snapshot-SP($teamValue) {
    $play = Invoke-Original 0x060011FA $engine @($teamValue)
    return @{
        current = [int](Invoke-Original 0x06000F8D $play)
        reserved = [int](Invoke-Original 0x06000F8F $play)
        reserved_burst = [int](Invoke-Original 0x06000F91 $play)
        last_burst = [int](Invoke-Original 0x06000F93 $play)
    }
}
function Reset-SP($teamValue, [int]$current) {
    $play = Invoke-Original 0x060011FA $engine @($teamValue)
    $null = Invoke-Original 0x06000F8E $play @($current)
    $null = Invoke-Original 0x06000F90 $play @([int]0)
    $null = Invoke-Original 0x06000F92 $play @([int]0)
    $null = Invoke-Original 0x06000F94 $play @([int]7)
}
$null = Invoke-Original 0x06001262 $engine @($true)
#125C explicitly sets this machine/display selector false before1262.
#1264 is a separate flag and must not be mistaken for the selector.
Set-State $engine 's_a43e1e47' $false
$teamValues = @{}
$units = @{}
foreach ($team in @('blue', 'red')) {
    $teamValues[$team] = @($state.units | Where-Object team -eq $team)[0].teamValue
    $roster = Invoke-Original 0x060011FC $engine @($teamValues[$team])
    $units[$team] = @($roster | Where-Object { [int](Get-State $_ 'CharId') -gt 0 })
}
$nativeBuffRows = @()
$buffType = $module.ResolveMethod(0x06001352).ReturnType
$parser = $buffType.GetProperty('Parser').GetValue($null)
foreach ($item in $state.inputData.tables.BuffTable) {
    $nativeBuffRows += $parser.GetType().GetMethod('ParseFrom', [type[]]@([byte[]])).Invoke($parser, (,[Convert]::FromBase64String($item.pb)))
}
$gateRows = @{}
foreach ($subtype in @(1, 4)) {
    $gateRows[$subtype] = @($nativeBuffRows | Where-Object { $_.ClassType -eq 'BuffParent' -and $_.SubType -eq $subtype })[0]
    if ($null -eq $gateRows[$subtype]) { throw "Frozen design lacks BuffParent subtype $subtype" }
}
$dynamicRow = @($nativeBuffRows | Where-Object { $_.ClassType -eq 'SpReduction' -and $_.BuffValue -ne 0 })[0]
if ($null -eq $dynamicRow) { throw 'Frozen design lacks a nonzero SpReduction program' }
$selections = @{}
$hp = @{}
foreach ($team in @('blue', 'red')) {
    foreach ($unit in $units[$team]) {
        $hp[[int](Get-State $unit 'CharId')] = [long](Invoke-Original 0x06000E52 $unit)
        $skill = Get-State $unit 's_04a9413a'
        if ($skill.SkillUseRate -ne 1.0) { throw 'Only guaranteed skill use rates supported by external Unity boundary' }
        $cost = [int](Invoke-Original 0x06000E65 $unit @($skill, $true))
        if (-not $selections[$team] -and $cost -gt 0) { $selections[$team] = $unit }
    }
    if (-not $selections[$team]) { throw "No positive-cost original initialized unit for $team" }
}
function Add-Gate($unit, [int]$subtype) {
    $effect = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($module.ResolveMethod(0x06001352).DeclaringType)
    Set-State $effect 's_4b436f61' ([int]$gateRows[$subtype].Id)
    (Get-State $unit 's_d7c5b6d6').Add($effect)
}
function Add-DynamicCost($unit, $row=$dynamicRow) {
    $effect = $module.ResolveMethod(0x06001442).Invoke([object[]]@($row.PSObject.BaseObject,
        $unit.PSObject.BaseObject, $unit.PSObject.BaseObject, $engine.PSObject.BaseObject, [int]0, [int]-1))
    $null = Invoke-Original 0x06001446 $effect @([int]0)
    (Get-State $unit 's_4409ec70').Add($effect)
}
$vectors = [Collections.Generic.List[object]]::new()
foreach ($team in @('blue', 'red')) {
    foreach ($active in @('blue', 'red')) {
        foreach ($condition in @('alive', 'stunned', 'dead', 'silenced', 'insufficient_sp', 'dynamic_cost')) {
            foreach ($resetTeam in @('blue', 'red')) {
                Reset-SP $teamValues[$resetTeam] 20
                foreach ($unit in $units[$resetTeam]) {
                    $null = Invoke-Original 0x06000DF5 $unit @([int]0)
                    $null = Invoke-Original 0x06000E55 $unit @($hp[[int](Get-State $unit 'CharId')])
                    (Get-State $unit 's_d7c5b6d6').Clear()
                    (Get-State $unit 's_4409ec70').Clear()
                }
            }
            $unit = $selections[$team]
            $costume = [int](Get-State $unit 's_be53baa4')
            $null = Invoke-Original 0x06000DF5 $unit @($costume)
            Set-State (Get-State $engine 's_e6098b94') 's_b2b2cb4e' $teamValues[$active]
            if ($condition -eq 'stunned') { Add-Gate $unit 1 }
            if ($condition -eq 'silenced') { Add-Gate $unit 4 }
            if ($condition -eq 'dead') { $null = Invoke-Original 0x06000E55 $unit @([long]0) }
            if ($condition -eq 'insufficient_sp') { Reset-SP $teamValues[$team] 0 }
            $baselineCost = [int](Invoke-Original 0x06000E65 $unit @((Get-State $unit 's_04a9413a'), $true))
            if ($condition -eq 'dynamic_cost') { Add-DynamicCost $unit }
            $before = Snapshot-SP $teamValues[$team]
            try {
                $null = Invoke-Original 0x060011EB $engine @($teamValues[$team])
                $charged = Snapshot-SP $teamValues[$team]
                $null = Invoke-Original 0x060011F5 $engine @($teamValues[$team])
                $final = Snapshot-SP $teamValues[$team]
                $vectors.Add(@{
                    team = $team; active_team = $active; condition = $condition
                    character = [int](Get-State $unit 'CharId'); input_reserved_costume = $costume
                    output_reserved_costume = [int](Get-State $unit 'CostumeId')
                    current_cost = [int](Invoke-Original 0x06000E65 $unit @((Get-State $unit 's_04a9413a'), $true))
                    baseline_cost = $baselineCost
                    before = $before; after_per_unit_charge = $charged; after_final_empty_flush = $final
                    success = $true
                })
            } catch {
                $vectors.Add(@{ team = $team; active_team = $active; condition = $condition; success = $false
                    exception = $_.Exception.ToString()
                    frames = @([Diagnostics.StackTrace]::new($_.Exception.GetBaseException(), $true).GetFrames() | ForEach-Object {
                        @{ token = ('0x{0:X8}' -f $_.GetMethod().MetadataToken); offset = $_.GetILOffset() }
                    }) })
            }
        }
    }
}
$report = @{
    kind = 'Whole original11EB/12C7 retained-reservation charging vectors on original initialized units'
    game_requests = 0; settlement_inputs = 0; native_vectors = $vectors.ToArray()
    failed_vectors = @($vectors | Where-Object { -not $_.success }).Count
    original_client_sha256 = $state.summary.original_client_sha256
    oracle_sha256 = (Get-FileHash -LiteralPath $localOracle -Algorithm SHA256).Hash
    retained_original_methods = $retained
    machine_display_selector = [bool](Get-State $engine 's_a43e1e47')
    dynamic_cost_row = @{ id = $dynamicRow.Id; value = $dynamicRow.BuffValue }
    explicit_inputs = @('One current-costume reservation', 'Active team', 'SP20 or SP0',
        'HP0 for dead gate or original HP', 'Existing real-design BuffParent1/4 in original parent list')
    boundaries = @('Inherited original native bootstrap cache IO and presentation boundaries',
        'Unity use-rate host fixed99 only after all selected skills proved rate1.0',
        'No queue choice, whole1167, display replay, hit, counter or battle result is claimed')
}
$remainingRow = @($nativeBuffRows | Where-Object { $_.ClassType -eq 'DotDamage' -and $_.SubType -eq 40 })[0]
if ($null -eq $remainingRow) { throw 'Frozen design lacks remaining-SP DotDamage40' }
$remainingVectors = [Collections.Generic.List[object]]::new()
foreach ($team in @('blue', 'red')) {
    foreach ($active in @('blue', 'red')) {
        foreach ($balance in @(0, 8)) {
            foreach ($firstDead in @($false, $true)) {
                Reset-SP $teamValues[$team] $balance
                $play = Invoke-Original 0x060011FA $engine @($teamValues[$team])
                $sequence = Get-State $play 's_292100db'
                $ordered = @($sequence | Where-Object { [int](Get-State $_ 'CharId') -gt 0 })
                if ($ordered.Count -lt 2) { throw 'Native action order has fewer than two units' }
                foreach ($unit in $ordered) {
                    $null = Invoke-Original 0x06000DF5 $unit @([int]0)
                    $null = Invoke-Original 0x06000E55 $unit @($hp[[int](Get-State $unit 'CharId')])
                    (Get-State $unit 's_cc400dfb').Clear()
                }
                $first, $second = $ordered[0], $ordered[1]
                foreach ($unit in @($first, $second)) {
                    $null = Invoke-Original 0x06000DF5 $unit @([int](Get-State $unit 's_be53baa4'))
                    (Get-State $unit 's_cc400dfb').Add([int]$remainingRow.Id)
                }
                $null = Invoke-Original 0x06000DF9 $first @([int]9)
                $null = Invoke-Original 0x06000DF9 $second @([int]7)
                if ($firstDead) { $null = Invoke-Original 0x06000E55 $first @([long]0) }
                Set-State (Get-State $engine 's_e6098b94') 's_b2b2cb4e' $teamValues[$active]
                try {
                    $spent = [int](Invoke-Original 0x060011F3 $engine @($teamValues[$team], $false))
                    $after = Snapshot-SP $teamValues[$team]
                    $firstAssigned = [int](Invoke-Original 0x06000DF8 $first)
                    $secondAssigned = [int](Invoke-Original 0x06000DF8 $second)
                    $passed = $spent -eq $balance -and $after.current -eq 0 -and $firstAssigned -eq $balance -and $secondAssigned -eq 7
                    $remainingVectors.Add(@{team=$team;active_team=$active;balance=$balance;first_dead=$firstDead;
                        first_character=[int](Get-State $first 'CharId');second_character=[int](Get-State $second 'CharId');
                        first_assigned=$firstAssigned;second_assigned=$secondAssigned;spent=$spent;after=$after;success=$passed})
                } catch {
                    $remainingVectors.Add(@{team=$team;active_team=$active;balance=$balance;first_dead=$firstDead;
                        success=$false;exception=$_.Exception.ToString()})
                }
            }
        }
    }
}
$report.remaining_sp_vectors = $remainingVectors.ToArray()
$report.remaining_sp_row = [int]$remainingRow.Id
$report.failed_remaining_sp_vectors = @($remainingVectors | Where-Object { -not $_.success }).Count
$report.explicit_inputs += @('For remaining-SP-only vectors: actual action order, explicit DotDamage40 root IDs on the first two reserved units')
$burstUnit = @($units.blue | Where-Object { [int](Get-State $_ 's_be53baa4') -eq 3802 })[0]
if ($null -eq $burstUnit) { throw 'Frozen blue fixture lacks real costume3802 burst design' }
$negativeCostRows = @($nativeBuffRows | Where-Object { $_.ClassType -eq 'SpReduction' -and $_.BuffValue -lt 0 } | Sort-Object BuffValue)
$negativeCostRow = $negativeCostRows[0]
if ($null -eq $negativeCostRow) { throw 'Frozen design lacks negative SpReduction input' }
if ($negativeCostRows.Count -lt 3) { throw 'Frozen design lacks three distinct negative SpReduction inputs' }
$burstVectors = [Collections.Generic.List[object]]::new()
foreach ($active in @('blue','red')) {
    foreach ($level in @(1,3)) {
        foreach ($dynamicCount in @(0,1,3)) {
            foreach ($balanceKind in @('zero','under_eligibility','exact_eligibility','full')) {
                foreach ($unit in $units.blue) {
                    $null = Invoke-Original 0x06000DF5 $unit @([int]0)
                    $null = Invoke-Original 0x06000E55 $unit @($hp[[int](Get-State $unit 'CharId')])
                    (Get-State $unit 's_d7c5b6d6').Clear()
                    (Get-State $unit 's_4409ec70').Clear()
                }
                $null = Invoke-Original 0x06000D77 $burstUnit @([int]3802,[int]$level)
                for($i=0;$i -lt $dynamicCount;$i++){Add-DynamicCost $burstUnit $negativeCostRows[$i]}
                $null = Invoke-Original 0x06000DF5 $burstUnit @([int]3802)
                $skill=Get-State $burstUnit 's_04a9413a'
                $actualLevel=[int](Invoke-Original 0x06000D76 $burstUnit)
                $surcharge=[int](Invoke-Original 0x060030D7 $null @([int]$skill.GroupId,$actualLevel))
                $cost=[int](Invoke-Original 0x06000E65 $burstUnit @($skill,$true))
                $eligibility=[int](Invoke-Original 0x06000E67 $burstUnit @($skill,$true))+$surcharge
                $balance=switch($balanceKind){'zero'{0};'under_eligibility'{[Math]::Max(0,$eligibility-1)};'exact_eligibility'{$eligibility};'full'{20}}
                Reset-SP $teamValues.blue $balance
                Set-State (Get-State $engine 's_e6098b94') 's_b2b2cb4e' $teamValues[$active]
                try {
                    $null=Invoke-Original 0x060011EB $engine @($teamValues.blue)
                    $charged=Snapshot-SP $teamValues.blue
                    $reserved=[int](Get-State $burstUnit 'CostumeId')
                    $null=Invoke-Original 0x060011F5 $engine @($teamValues.blue)
                    $final=Snapshot-SP $teamValues.blue
                    $allowed=$balance -ge $eligibility
                    $expectedCharge=if($allowed){[Math]::Max(0,$cost-$surcharge)+$surcharge}else{0}
                    $passed=$actualLevel -eq $level -and $surcharge -gt 0 -and
                        $charged.current -eq [Math]::Max(0,$balance-$expectedCharge) -and
                        $reserved -eq $(if($allowed){3802}else{0}) -and $final.last_burst -eq 0
                    $burstVectors.Add(@{active_team=$active;burst_level=$actualLevel;requested_level=$level;
                        negative_adjustment_count=$dynamicCount;native_dynamic_adjustment=[int](Invoke-Original 0x06000EA2 $burstUnit);
                        balance_kind=$balanceKind;balance=$balance;surcharge=$surcharge;
                        charged_cost=$cost;eligibility=$eligibility;allowed=$allowed;expected_charge=$expectedCharge;
                        output_reserved_costume=$reserved;after_per_unit_charge=$charged;after_final_empty_flush=$final;success=$passed})
                } catch {
                    $burstVectors.Add(@{active_team=$active;requested_level=$level;negative_adjustment_count=$dynamicCount;
                        balance_kind=$balanceKind;success=$false;exception=$_.Exception.ToString()})
                }
            }
        }
    }
}
$report.burst_vectors=$burstVectors.ToArray()
$report.failed_burst_vectors=@($burstVectors|Where-Object{-not $_.success}).Count
$report.burst_negative_row=@{id=$negativeCostRow.Id;value=$negativeCostRow.BuffValue}
$report.burst_negative_rows=@($negativeCostRows|Select-Object -First 3|ForEach-Object{@{id=$_.Id;value=$_.BuffValue}})
$report.explicit_inputs += @('Nonzero burst: real3802 levels1/3 via originalD77; original existing negative-cost design activation0; zero/under/exact/full SP')
$report | ConvertTo-Json -Depth 16 | Set-Content -LiteralPath (Join-Path $Base 'retained-reservations.private.json') -Encoding utf8
@{ vectors = $vectors.Count; failures = $report.failed_vectors; remaining_sp_vectors=$remainingVectors.Count;
    remaining_sp_failures=$report.failed_remaining_sp_vectors;burst_vectors=$burstVectors.Count;burst_failures=$report.failed_burst_vectors;
    output = (Join-Path $Base 'retained-reservations.private.json') } | ConvertTo-Json
if ($report.failed_vectors -or $report.failed_remaining_sp_vectors -or $report.failed_burst_vectors) { exit 1 }
