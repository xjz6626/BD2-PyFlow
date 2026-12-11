param(
    [string]$InstalledAssembly = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll',
    [string]$Dnlib = 'D:\dnSpy-net-win64\bin\dnlib.dll',
    [string]$OutputPath = 'local-validation/2026-11-16/arena-complete/special/turn-lifecycle-original-il.json'
)
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath $Dnlib
$module = [dnlib.DotNet.ModuleDefMD]::Load($InstalledAssembly)
$tokens = @(
    0x060006C5, 0x06000AB9, 0x06000B1F, 0x06000CB0, 0x06000CB1, 0x06000D0D, 0x06000D3C,
    0x06000D3D, 0x06000D50,
    0x06000E75, 0x06000E76, 0x06000E92, 0x06000E94, 0x06000EA4,
    0x06000EAE, 0x06000EC4, 0x06000EC8, 0x06000ECB, 0x06000F05,
    0x06000F06, 0x06000F0D, 0x06001080, 0x06001158, 0x06001166, 0x06001167,
    0x060011E6, 0x060011EE, 0x060011EF, 0x060011F2, 0x0600123B,
    0x0600123C, 0x0600123E, 0x0600123F, 0x06001241, 0x06001242, 0x06001243,
    0x06001244, 0x06001255, 0x0600125C, 0x0600125D, 0x0600125E,
    0x0600125F, 0x06001260, 0x06001279, 0x0600127A, 0x0600127B,
    0x060012AA, 0x060012AB, 0x0600130A, 0x0600130B, 0x06001398, 0x0600139A,
    0x060013A2, 0x060013E2, 0x060013E5
)
$methods = [ordered]@{}
foreach ($token in $tokens) {
    $method = $module.ResolveToken([uint32]$token)
    $calls = @()
    foreach ($instruction in $method.Body.Instructions) {
        if ($instruction.OpCode.Code.ToString() -in @('Call', 'Callvirt', 'Ldftn', 'Newobj')) {
            $calls += [ordered]@{
                offset = ('IL_{0:X4}' -f $instruction.Offset)
                opcode = $instruction.OpCode.ToString()
                token = ('0x{0:X8}' -f $instruction.Operand.MDToken.Raw)
                target = $instruction.Operand.FullName
            }
        }
    }
    $methods[('0x{0:X8}' -f $token)] = [ordered]@{
        name = $method.FullName
        calls = $calls
        instructions = @($method.Body.Instructions | ForEach-Object { $_.ToString() })
    }
}

function Assert-CallSubsequence([string]$methodToken, [string[]]$expected) {
    $actual = @($methods[$methodToken].calls | ForEach-Object { $_.token })
    $index = 0
    foreach ($token in $actual) {
        if ($index -lt $expected.Count -and $token -eq $expected[$index]) { $index++ }
    }
    if ($index -ne $expected.Count) { throw "Installed IL call order differs: $methodToken" }
    return $true
}

$checks = [ordered]@{
    end_effects_exact_call_order = ((@($methods['0x0600125F'].calls | ForEach-Object { $_.token }) -join ',') -eq
        '0x060011EE,0x060011EF,0x0600123B,0x0600123C,0x060011ED,0x06001243')
    machine_boundary_order = (Assert-CallSubsequence '0x0600125E' @(
        '0x06001260', '0x0600125F', '0x06001166', '0x0600123F', '0x0600123F',
        '0x060006C5', '0x060006C5', '0x06001255', '0x06001255', '0x06000CB0',
        '0x06000CB1', '0x06000CB3', '0x060011E6', '0x060011F2'))
    machine_has_one_return_at_end = (@($module.ResolveToken([uint32]0x0600125E).Body.Instructions |
        Where-Object { $_.OpCode.Code.ToString() -eq 'Ret' }).Count -eq 1 -and
        $module.ResolveToken([uint32]0x0600125E).Body.Instructions[-1].OpCode.Code.ToString() -eq 'Ret')
    action_cleanup_aura_and_victory_order = (Assert-CallSubsequence '0x06001260' @(
        '0x06001241', '0x0600123E', '0x0600123F', '0x0600123E', '0x060011F2', '0x060011F0'))
    dead_spawn_release_checks = (Assert-CallSubsequence '0x06001244' @(
        '0x06000D28', '0x06000D50', '0x06000EB0', '0x06000EAE'))
    deferred_flush_calls_unit_e75 = (Assert-CallSubsequence '0x060012AA' @('0x06000D28', '0x06000E75'))
    aura_expiry_queues_children = (Assert-CallSubsequence '0x060013A2' @('0x06000D28', '0x06000E76'))
    dead_unit_cleanup_calls_clear_all = (Assert-CallSubsequence '0x06000EC4' @(
        '0x06000D3C', '0x06000EB0', '0x06000EA4'))
    action_cleanup_visits_both_teams = (Assert-CallSubsequence '0x06001241' @(
        '0x06001242', '0x06001242', '0x06001243'))
    cleanup_delegate_calls_ec4 = (Assert-CallSubsequence '0x060012AB' @('0x06000D28', '0x06000EC4'))
    owner_root_flushes_acting_team = (Assert-CallSubsequence '0x06001158' @('0x0600103B', '0x0600123F'))
}
$clearFlag = @($module.ResolveToken([uint32]0x06000D3C).Body.Instructions |
    Where-Object { $_.OpCode.Code.ToString() -eq 'Ldfld' })[0].Operand
$constructorDefaults = [ordered]@{}
foreach ($constructorToken in @(0x06000F05, 0x06000F06, 0x06000F0D)) {
    $instructions = $module.ResolveToken([uint32]$constructorToken).Body.Instructions
    $found = $false
    for ($i = 1; $i -lt $instructions.Count; $i++) {
        if ($instructions[$i].OpCode.Code.ToString() -eq 'Stfld' -and
            $instructions[$i].Operand.MDToken.Raw -eq $clearFlag.MDToken.Raw -and
            $instructions[$i - 1].OpCode.Code.ToString() -eq 'Ldc_I4_1') { $found = $true }
    }
    $constructorDefaults[('0x{0:X8}' -f $constructorToken)] = $found
}
$checks.dead_effect_clear_flag_defaults_true = -not ($constructorDefaults.Values -contains $false)
foreach ($entry in $checks.GetEnumerator()) {
    if (-not $entry.Value) { throw "Installed lifecycle IL check failed: $($entry.Key)" }
}

$result = [ordered]@{
    kind = 'read-only audit of unmodified installed client lifecycle IL'
    installed_sha256 = (Get-FileHash -LiteralPath $InstalledAssembly -Algorithm SHA256).Hash
    copied_or_executed_game_methods = $false
    game_requests_sent = 0
    all_checks_passed = $true
    checks = $checks
    dead_effect_clear_flag = [ordered]@{
        getter = '0x06000D3C'
        backing_field = ('0x{0:X8}' -f $clearFlag.MDToken.Raw)
        constructor_defaults_true = $constructorDefaults
    }
    limitations = @('Static control-flow and call-order evidence; not a full native battle execution oracle.')
    methods = $methods
}
$parent = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $parent | Out-Null
$result | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $OutputPath -Encoding utf8
Write-Output "Verified $($checks.Count) installed IL lifecycle checks across $($methods.Count) methods; zero game requests."
