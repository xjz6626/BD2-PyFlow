param([string]$OutputDirectory = 'local-validation/2026-11-16/arena-complete')
$ErrorActionPreference = 'Stop'
# A decompiled-SOURCE differential oracle, deliberately not labelled original IL.
$source = Get-Content -Raw 'local-validation/2026-11-15/battle-engine/calculations.readable.cs'
function Get-Block([string]$needle) {
    $start = $source.IndexOf($needle)
    if ($start -lt 0) { throw "Source block missing: $needle" }
    $open = $source.IndexOf('{', $start)
    $depth = 1; $end = $open + 1
    while ($depth -gt 0) {
        if ($source[$end] -eq '{') { $depth++ }
        if ($source[$end] -eq '}') { $depth-- }
        $end++
    }
    return $source.Substring($start, $end - $start)
}
$method = Get-Block 'public static List<BattleUnit> s_1e472ce5'
$switch = $method.Substring($method.IndexOf('switch (num)'))
$switch = $switch.Substring(0, $switch.LastIndexOf('return s_e9e4ef57.returnTargetList;'))
$state = Get-Block 'private sealed class s_e9e4ef57'
$diagonal = Get-Block 'private sealed class s_cb30b0ed'
$mirror = Get-Block 'private static int s_570e17b4'
$mirror = $mirror.Replace('s_570e17b4', 'Mirror')
$code = @'
using System;
using System.Collections.Generic;
public static class CompleteTargetSourceOracle {
  public static void Each<T>(IEnumerable<T> values, Action<T> action) { foreach (var v in values) action(v); }
  public static void EachIndexed<T>(IEnumerable<T> values, Action<int,T> action) { int i=0; foreach (var v in values) action(i++,v); }
  public static int[] Range(int main, int num, int num2, bool red) {
    var s_e9e4ef57 = new s_e9e4ef57();
    s_e9e4ef57.mainTargetIndex=main;
    s_e9e4ef57.gridList=new List<int>();
    for(int j=0;j<12;j++) s_e9e4ef57.gridList.Add(j);
    s_e9e4ef57.returnTargetList=new List<int>();
    s_e9e4ef57.returnTargetList.Add(main);
    s_e9e4ef57.maxWidthCount=3;
    s_e9e4ef57.maxGrid=12;
    s_e9e4ef57.gridID=main%3;
    if(red) num=Mirror(num);
    int i=0;
'@ + $switch + 'return s_e9e4ef57.returnTargetList.ToArray(); }' + $mirror + $state + $diagonal + '}'
$code = $code.Replace('BattleMath.', 'CompleteTargetSourceOracle.').Replace('BattleUnit', 'int').Replace('CS$<>8__locals1', 'outer')
$code = $code.Replace('s_e9e4ef57.gridList.s_ed91b2cd(', 'EachIndexed(s_e9e4ef57.gridList, ')
$code = $code.Replace('array.s_39c8f2f5(', 'Each(array, ').Replace('array2.s_39c8f2f5(', 'Each(array2, ')
Set-Content -LiteralPath "$OutputDirectory/complete-targeting-source-oracle.cs" -Value $code -Encoding utf8
Add-Type -TypeDefinition $code -IgnoreWarnings -WarningAction SilentlyContinue
$rows = [Collections.Generic.List[object]]::new()
foreach ($red in @($false,$true)) {
    foreach ($kind in 0..36) {
        foreach ($main in 0..11) {
            foreach ($count in 0..5) {
                try {
                    $indices = @([CompleteTargetSourceOracle]::Range($main,$kind,$count,$red))
                    $rows.Add(@{kind=$kind;main=$main;count=$count;red=$red;indices=$indices})
                } catch {
                    $rows.Add(@{kind=$kind;main=$main;count=$count;red=$red;exception=$_.Exception.InnerException.GetType().Name})
                }
            }
        }
    }
}
@{kind='decompiled source differential, NOT original IL';source_tokens=@('0x0600109D','0x060010A1','0x060010DF','0x060010E0','0x060010E1','0x060010E3','0x060010E4');cases=$rows.ToArray();game_requests=0} |
    ConvertTo-Json -Depth 7 | Set-Content -LiteralPath "$OutputDirectory/complete-targeting-source-vectors.json" -Encoding utf8
Write-Output "Exported $($rows.Count) full-range source cases"
