param([string]$Output = 'local-validation/2026-11-15/battle-engine/random-oracle.json', [int]$Count = 512)
$ErrorActionPreference = 'Stop'
$path = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$assembly = [Reflection.Assembly]::LoadFrom($path)
$type = $assembly.GetType('ὭὤὩὠὢὧὨὧὢὥὠ', $true)
$raw = $assembly.ManifestModule.ResolveMethod(0x06019EA1)
$int = $assembly.ManifestModule.ResolveMethod(0x06019E9D)
$long = $assembly.ManifestModule.ResolveMethod(0x06019E9E)
$rows = [Collections.Generic.List[object]]::new()
foreach ($seed in @([uint64]0,[uint64]1,[uint64]13631,[uint64]4294967295,[uint64]9223372036854775808,[uint64]::MaxValue)) {
    $object = [Activator]::CreateInstance($type, [object[]]@($seed))
    $values = for ($i=0; $i -lt $Count; $i++) { $raw.Invoke($object,@()).ToString() }
    $rows.Add(@{seed=$seed.ToString();kind='raw';values=@($values)})
    foreach ($bounds in @(@(0,100),@(-10,20),@(1,1),@(100,0),@(16777217,2000000000),@([int]::MinValue,[int]::MaxValue))) {
        $object = [Activator]::CreateInstance($type, [object[]]@($seed))
        $values = for ($i=0; $i -lt $Count; $i++) { $int.Invoke($object,[object[]]@([int]$bounds[0],[int]$bounds[1])) }
        $rows.Add(@{seed=$seed.ToString();kind='int32';lower=$bounds[0].ToString();upper=$bounds[1].ToString();values=@($values)})
    }
    foreach ($bounds in @(@([long]0,[long]100),@([long]-1000000000000,[long]1000000000000),@([long]::MinValue,[long]::MaxValue))) {
        $object = [Activator]::CreateInstance($type, [object[]]@($seed))
        $values = for ($i=0; $i -lt $Count; $i++) { $long.Invoke($object,[object[]]@([long]$bounds[0],[long]$bounds[1])).ToString() }
        $rows.Add(@{seed=$seed.ToString();kind='int64';lower=$bounds[0].ToString();upper=$bounds[1].ToString();values=@($values)})
    }
}
@{assembly_sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash;oracle='original client IL invoked by reflection, no game process or network';cases=$rows.ToArray()} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $Output -Encoding utf8
Write-Output "Exported $($rows.Count) original-client PRNG cases"
