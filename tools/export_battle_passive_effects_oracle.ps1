param([string]$Base='local-validation/2026-11-16/arena-complete/graphs')
$ErrorActionPreference='Stop'
# Source differential only. Shell provides explicit data and counters; the
# extracted branch/arithmetic bodies are compiled from the preserved source.
Add-Type -TypeDefinition (Get-Content -LiteralPath "$Base/passive-source-oracle.cs" -Raw)
$results=[Collections.Generic.List[object]]::new()
foreach($case in (Get-Content -LiteralPath "$Base/passive-source-input.json" -Raw | ConvertFrom-Json)) {
 $a=$case.args
 switch($case.kind) {
  'Pressure' {$values=@([PassiveSourceOracle]::Pressure([string]$a[0],[int]$a[1],[int]$a[2],[double]$a[3],[double]$a[4],[double]$a[5],[int]$a[6],[bool]$a[7],[int]$a[8],[int]$a[9],[int]$a[10],[int]$a[11]))}
  'Immune' {$values=@([PassiveSourceOracle]::Immune([string]$a[0],[int]$a[1],[int]$a[2],[int]$a[3],[string]$a[4],[int]$a[5],[int]$a[6],[bool]$a[7]))}
  'Duration' {$values=@([PassiveSourceOracle]::Duration([int]$a[0],[int]$a[1],[int]$a[2],[int]$a[3],[int]$a[4]))}
  'Chain' {$values=@([PassiveSourceOracle]::Chain([double]$a[0],[double]$a[1],[int]$a[2]))}
  'Cooldown' {$values=@([PassiveSourceOracle]::Cooldown([int]$a[0],[int]$a[1],[int]$a[2],[int]$a[3],[bool]$a[4]))}
  default {throw 'Unknown passive synthetic case'}
 }
 $results.Add($values)
}
@{kind='extracted decompiled client C# passive methods with explicit environment data; NOT original IL or full engine differential';cases=$results.ToArray();network_requests=0} |
 ConvertTo-Json -Depth 6 | Set-Content -LiteralPath "$Base/passive-source-output.json" -Encoding utf8
Write-Output "Exported $($results.Count) passive source vectors"
