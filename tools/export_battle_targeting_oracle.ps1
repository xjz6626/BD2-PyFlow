$ErrorActionPreference = 'Stop'
# Compile the actual decompiled switch, without translating its branches.
# This is a source differential oracle, NOT original-IL differential validation.
$base = 'local-validation/2026-11-15/battle-engine'
$source = Get-Content -Raw "$base/calculations.readable.cs"
$start = $source.IndexOf("`tswitch (num)", $source.IndexOf('public static List<BattleUnit> s_1e472ce5'))
$end = $source.IndexOf("`t`tcase 26:", $start)
if ($start -lt 0 -or $end -lt 0) { throw 'Range switch not found' }
$switch = $source.Substring($start, $end - $start) + "`n}`nreturn result.ToArray();"
$replace = @{
 's_e9e4ef57.mainTargetIndex'='main'; 's_e9e4ef57.maxWidthCount'='3';
 's_e9e4ef57.maxGrid'='12'; 's_e9e4ef57.gridList.Count'='12';
 's_e9e4ef57.gridID'='column'; 's_e9e4ef57.returnTargetList'='result'
}
foreach ($key in $replace.Keys) { $switch = $switch.Replace($key,$replace[$key]) }
$switch = [regex]::Replace($switch, 's_e9e4ef57\.gridList\[([^\]]+)\]', '$1')
$code = 'using System; using System.Collections.Generic; public static class TargetSourceOracle { public static int[] Range(int main,int num,int num2) { int i=0; int column=main%3; var result=new List<int>(); result.Add(main);' + $switch + '}}'
Set-Content -LiteralPath "$base/targeting-source-oracle.cs" -Value $code -Encoding utf8
Add-Type -TypeDefinition $code -IgnoreWarnings -WarningAction SilentlyContinue
$rows = [Collections.Generic.List[object]]::new()
foreach ($kind in (@(0..13) + @(25))) {
 foreach ($main in 0..11) {
  foreach ($count in 0..3) {
   $rows.Add(@{kind=$kind; main=$main; count=$count; indices=@([TargetSourceOracle]::Range($main,$kind,$count))})
  }
 }
}
ConvertTo-Json -Depth 5 -InputObject @($rows.ToArray()) | Set-Content "$base/targeting-source-vectors.json" -Encoding utf8
Write-Output "Exported $($rows.Count) source differential cases"

