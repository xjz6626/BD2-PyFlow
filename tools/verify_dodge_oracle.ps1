$ErrorActionPreference = 'Stop'
# Uses the existing isolated effect oracle. Only its design-row getter is
# injected; 13A8, 13AC and expiry/counter IL are retained from installed client.
$base = 'local-validation/2026-11-16/webui-usability'
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class DodgeAssemblyResolver {
    public static string DirectoryPath;
    public static void Register() { AppDomain.CurrentDomain.AssemblyResolve += Resolve; }
    private static Assembly Resolve(object sender, ResolveEventArgs e) {
        var name = new AssemblyName(e.Name).Name;
        if (name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) return null;
        if (name.StartsWith("System.") || name.StartsWith("Microsoft.")) return null;
        var path = Path.Combine(DirectoryPath, name + ".dll");
        return File.Exists(path) ? Assembly.LoadFrom(path) : null;
    }
}
'@
[DodgeAssemblyResolver]::DirectoryPath = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
[DodgeAssemblyResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path 'local-validation/2026-11-15/battle-engine/effect-oracle.dll').Path)
$aliases = Get-Content 'local-validation/2026-11-15/battle-engine/aliases.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$rowGetter = $assembly.ManifestModule.ResolveMethod(0x06001352)
$parent = $rowGetter.DeclaringType
$type = $assembly.ManifestModule.ResolveMethod(0x060013A8).DeclaringType
$parser = $rowGetter.ReturnType.GetProperty('Parser').GetValue($null)
$parse = $parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]]))
$flags = [Reflection.BindingFlags]'Instance,Public,NonPublic'
$all = [Collections.Generic.List[object]]::new()
foreach ($case in (Get-Content "$base/dodge-oracle-input.private.json" -Raw | ConvertFrom-Json)) {
    $buff = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
    $parent.GetField('OfflineBuffRow',$flags).SetValue($buff,$parse.Invoke($parser,(,[Convert]::FromBase64String($case.row_pb))))
    $parent.GetField($aliases.s_44850605,$flags).SetValue($buff,1)
    $assembly.ManifestModule.ResolveMethod(0x0600133C).Invoke($buff,[object[]]@([double]1)) | Out-Null
    $steps = [Collections.Generic.List[object]]::new()
    foreach ($op in $case.operations) {
        switch ($op) {
            'success' { $assembly.ManifestModule.ResolveMethod(0x060013A8).Invoke($buff,[object[]]@($true)) | Out-Null }
            'processed' { $assembly.ManifestModule.ResolveMethod(0x060013A8).Invoke($buff,[object[]]@($false)) | Out-Null }
            'tick' { $assembly.ManifestModule.ResolveMethod(0x06001377).Invoke($buff,@()) | Out-Null }
        }
        $rate = $assembly.ManifestModule.ResolveMethod(0x060013AC).Invoke($buff,@())
        $elapsed = $assembly.ManifestModule.ResolveMethod(0x06001344).Invoke($buff,@())
        $expired = $assembly.ManifestModule.ResolveMethod(0x0600137F).Invoke($buff,@())
        $steps.Add(@{op=$op;rate=$rate;elapsed=$elapsed;expired=$expired})
    }
    $all.Add(@{id=$case.id;steps=$steps.ToArray()})
}
@{kind='original client Dodge IL; design-row getter injected';cases=$all.ToArray()} | ConvertTo-Json -Depth 9 | Set-Content "$base/dodge-oracle-output.private.json" -Encoding utf8
Write-Output "Verified original Dodge IL for $($all.Count) vectors"
