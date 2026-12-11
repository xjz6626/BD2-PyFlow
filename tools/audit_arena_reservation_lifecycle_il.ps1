param(
    [string]$InstalledAssembly = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll',
    [string]$Dnlib = 'D:\dnSpy-net-win64\bin\dnlib.dll',
    [string]$OutputPath = 'local-validation/2026-11-16/arena-complete/special/reservation-lifecycle-original-il.json'
)
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath $Dnlib
$module = [dnlib.DotNet.ModuleDefMD]::Load($InstalledAssembly)
$tokens = @(
    0x06000738, 0x060007E9, 0x06000843, 0x0600084D,
    0x06000E65, 0x06000E68, 0x06000E69, 0x06000E7C, 0x06000EF4,
    0x06001045, 0x06001046, 0x0600104C, 0x0600104D, 0x0600104E,
    0x0600104F, 0x06001060, 0x06001118, 0x06001167, 0x060011EB,
    0x060011F3, 0x060011F4, 0x060011F5, 0x0600125C, 0x0600125D,
    0x06001262, 0x0600127F, 0x060012C7, 0x060012CC, 0x0600131A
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
function Test-CallSubsequence([string]$methodToken, [string[]]$expected) {
    $actual = @($methods[$methodToken].calls | ForEach-Object { $_.token })
    $index = 0
    foreach ($token in $actual) {
        if ($index -lt $expected.Count -and $token -eq $expected[$index]) { $index++ }
    }
    return $index -eq $expected.Count
}
$checks = [ordered]@{
    machine_turn_imports_display_before_prepare = (Test-CallSubsequence '0x0600125C' @('0x06001262', '0x0600125D'))
    prepare_starts_before_turn_execution = (Test-CallSubsequence '0x0600125D' @('0x06001167'))
    machine_prepare_dual_charge_dual_flush_dual_remaining_sp = (Test-CallSubsequence '0x06001167' @(
        '0x060011EB', '0x060011EB', '0x060011F5', '0x060011F5', '0x060011F3', '0x060011F3'))
    reservation_charge_skips_stun_then_revalidates_blue_then_flushes_each_unit = (Test-CallSubsequence '0x060012C7' @(
        '0x06001060', '0x0600104C', '0x06000E65', '0x060011F4', '0x060011F5'))
    charge_iterator_uses_native_callback = (Test-CallSubsequence '0x060011EB' @('0x060012C7'))
    ordinary_readiness_calls_readiness_and_unity_use_rate = (Test-CallSubsequence '0x0600104E' @('0x0600104F', '0x06001045'))
    readiness_has_stun_and_silence_predicate = (Test-CallSubsequence '0x06000E69' @('0x06000E7C', '0x06000E7C'))
    charge_stun_gate_is_buff_parent_check = (Test-CallSubsequence '0x06001060' @('0x06000E7C'))
    turn_refresh_visits_both_teams = (Test-CallSubsequence '0x06001262' @('0x0600127F', '0x0600127F'))
    remaining_sp_uses_native_first_match_callback = (Test-CallSubsequence '0x060011F3' @('0x060012CC'))
}
foreach ($entry in $checks.GetEnumerator()) {
    if (-not $entry.Value) { throw "Installed reservation IL check failed: $($entry.Key)" }
}
$result = [ordered]@{
    kind = 'read-only audit of unmodified installed client reservation and machine preparation IL'
    installed_sha256 = (Get-FileHash -LiteralPath $InstalledAssembly -Algorithm SHA256).Hash
    copied_or_executed_game_methods = $false
    game_requests_sent = 0
    all_checks_passed = $true
    checks = $checks
    limitations = @(
        'Static call/control-flow evidence only; no full native turn or machine-display synchronization equivalence is implied.',
        'The dual charge/flush/remaining-SP subsequence is the PvP branch; colosseum and other modes have separate guards.',
        'Queue selection is manager-side; full auto-preprocess and playback paths must maintain display state between machine turns.'
    )
    methods = $methods
}
$parent = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $parent | Out-Null
$result | ConvertTo-Json -Depth 14 | Set-Content -LiteralPath $OutputPath -Encoding utf8
[ordered]@{ output = $OutputPath; method_count = $methods.Count; check_count = $checks.Count; all_checks_passed = $true } | ConvertTo-Json
