param([switch]$Build)
$ErrorActionPreference = 'Stop'
$base = 'local-validation/2026-11-15/battle-engine'
if ($Build) {
    Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
    $module = [dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path "$base/math-oracle.dll").Path)
    $getter = $module.ResolveToken([uint32]0x06001352)
    $type = $getter.DeclaringType
    $field = [dnlib.DotNet.FieldDefUser]::new('OfflineBuffRow', [dnlib.DotNet.FieldSig]::new($getter.MethodSig.RetType), [dnlib.DotNet.FieldAttributes]::Public)
    $type.Fields.Add($field)
    $getter.Body = [dnlib.DotNet.Emit.CilBody]::new()
    $getter.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldarg_0))
    $getter.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldfld,$field))
    $getter.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
    # Only the database getter is replaced. All counter/expiry/stack IL stays
    # original, including its signed/unsigned branching. Installed DLL untouched.
    $module.Assembly.Name = 'BD2OfflineEffectOracle'
    $options = [dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
    $options.MetadataOptions.Flags = [dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $module.Write("$base/effect-oracle.dll",$options)
    Write-Output 'Built isolated effect oracle; original counter IL retained'
    return
}
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class EffectAssemblyResolver {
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
[EffectAssemblyResolver]::DirectoryPath = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
[EffectAssemblyResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path "$base/effect-oracle.dll").Path)
$aliases = Get-Content "$base/aliases.json" -Raw | ConvertFrom-Json
$rowGetter = $assembly.ManifestModule.ResolveMethod(0x06001352)
$type = $rowGetter.DeclaringType
$rowType = $rowGetter.ReturnType
$parser = $rowType.GetProperty('Parser').GetValue($null)
$parse = $parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]]))
$flags = [Reflection.BindingFlags]'Instance,Public,NonPublic'
$methods = @{}
foreach($token in @(0x0600135A,0x0600135B,0x06001359,0x0600137F,0x06001384,0x06001385,0x06001344,0x0600134D,0x0600134F,0x0600138B,0x06001377,0x0600137C,0x0600137D,0x0600134E,0x06001378)) {
    $methods[$token] = $assembly.ManifestModule.ResolveMethod($token)
}
$rows = [Collections.Generic.List[object]]::new()
foreach($case in (Get-Content "$base/effect-oracle-input.json" -Raw | ConvertFrom-Json)) {
    $buff = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
    $type.GetField('OfflineBuffRow',$flags).SetValue($buff,$parse.Invoke($parser,(,[Convert]::FromBase64String($case.row_pb))))
    $type.GetField($aliases.s_44850605,$flags).SetValue($buff,1)
    $assembly.ManifestModule.ResolveMethod(0x0600133C).Invoke($buff,[object[]]@([double]1)) | Out-Null
    $sequence = [Collections.Generic.List[object]]::new()
    foreach($op in $case.operations) {
        switch($op) {
            'tick' {$methods[0x06001377].Invoke($buff,@()) | Out-Null}
            'hit' {$methods[0x0600137C].Invoke($buff,@()) | Out-Null}
            'normal' {$methods[0x0600137D].Invoke($buff,@()) | Out-Null}
            'consume' {$methods[0x06001378].Invoke($buff,@()) | Out-Null}
            'refresh' {$methods[0x0600134E].Invoke($buff,[object[]]@([int]2)) | Out-Null}
        }
        $values = @()
        foreach($token in @(0x0600135A,0x0600135B,0x06001359,0x0600137F,0x06001384,0x06001385,0x06001344,0x0600134D,0x0600134F,0x0600138B)) {
            $values += $methods[$token].Invoke($buff,@())
        }
        $sequence.Add(@{op=$op;values=$values})
    }
    $rows.Add(@{id=$case.id;sequence=$sequence.ToArray()})
}
@{kind='original effect counter IL, database getter explicitly injected';cases=$rows.ToArray()} | ConvertTo-Json -Depth 8 | Set-Content "$base/effect-oracle-output.json" -Encoding utf8
Write-Output "Exported $($rows.Count) original IL counter sequences"
