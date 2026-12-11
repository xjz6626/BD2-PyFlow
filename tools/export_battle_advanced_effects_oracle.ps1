param([string]$Base='local-validation/2026-11-16/arena-complete/graphs')
$ErrorActionPreference='Stop'
# Synthetic source differential only. The generated shell stubs environment,
# application/removal, normal-damage output and exact-value numeric conversion.
# Original extracted methods retain their branches and ordering.
Add-Type -TypeDefinition (Get-Content -LiteralPath "$Base/advanced-source-oracle.cs" -Raw)
$results=[Collections.Generic.List[object]]::new()
foreach($case in (Get-Content -LiteralPath "$Base/advanced-source-input.json" -Raw | ConvertFrom-Json)) {
    $a=$case.args
    switch($case.kind) {
      'Aura' {$events=[AdvancedSourceOracle]::Aura([int]$a[0],[int]$a[1],[int]$a[2],[int]$a[3],[bool]$a[4])}
      'Chain' {$events=[AdvancedSourceOracle]::Chain([int]$a[0],[double]$a[1],[bool]$a[2],[int]$a[3],[bool]$a[4])}
      'Group' {$events=[AdvancedSourceOracle]::Group([double]$a[0],[double]$a[1],[int]$a[2],[int]$a[3],[bool]$a[4],[int]$a[5])}
      'Reactive' {$events=[AdvancedSourceOracle]::Reactive([int]$a[0],[double]$a[1],[double]$a[2])}
      default {throw 'Unknown synthetic case'}
    }
    $results.Add(@($events))
}
@{kind='extracted decompiled client C# methods, explicit environment stubs; NOT original IL or full engine differential';cases=$results.ToArray();network_requests=0} |
    ConvertTo-Json -Depth 6 | Set-Content -LiteralPath "$Base/advanced-source-output.json" -Encoding utf8
Write-Output "Exported $($results.Count) source dispatch vectors"
