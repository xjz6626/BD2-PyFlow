param([switch]$Build,
      [string]$Base = 'local-validation/2026-11-16/arena-complete/graphs')
$ErrorActionPreference = 'Stop'
$managed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
if ($Build) {
    Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
    $module = [dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path 'local-validation/2026-11-15/battle-engine/math-oracle.dll').Path)
    foreach ($token in @(0x06003EED,0x060030C6,0x060030D4,0x06002DF7)) {
        $method = $module.ResolveToken([uint32]$token)
        $type = $method.DeclaringType
        $row = $method.MethodSig.RetType
        $dictClass=[dnlib.DotNet.ClassSig]::new($module.CorLibTypes.GetTypeRef('System.Collections.Generic','Dictionary`2'))
        $dict = [dnlib.DotNet.GenericInstSig]::new($dictClass,[dnlib.DotNet.TypeSig[]]@($module.CorLibTypes.Int64,$row))
        $dictType = [dnlib.DotNet.TypeSpecUser]::new($dict)
        $containsSig = [dnlib.DotNet.MethodSig]::CreateInstance($module.CorLibTypes.Boolean,[dnlib.DotNet.GenericVar]::new(0))
        $getSig = [dnlib.DotNet.MethodSig]::CreateInstance([dnlib.DotNet.GenericVar]::new(1),[dnlib.DotNet.GenericVar]::new(0))
        $contains = [dnlib.DotNet.MemberRefUser]::new($module,'ContainsKey',$containsSig,$dictType)
        $get = [dnlib.DotNet.MemberRefUser]::new($module,'get_Item',$getSig,$dictType)
        $field = [dnlib.DotNet.FieldDefUser]::new(('OfflineRows'+$token.ToString('X8')),[dnlib.DotNet.FieldSig]::new($dict),[dnlib.DotNet.FieldAttributes]'Public,Static')
        $type.Fields.Add($field)
        $body = [dnlib.DotNet.Emit.CilBody]::new()
        $key = [dnlib.DotNet.Emit.Local]::new($module.CorLibTypes.Int64)
        $body.Variables.Add($key)
        $body.InitLocals=$true
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldarg_0))
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Conv_I8))
        if ($method.MethodSig.Params.Count -eq 2) {
            $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldc_I4,32))
            $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Shl))
            $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldarg_1))
            $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Conv_U8))
            $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Or))
        }
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Stloc,$key))
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldsfld,$field))
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldloc,$key))
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Callvirt,$contains))
        $found=[dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldsfld,$field)
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Brtrue,$found))
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldnull))
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
        $body.Instructions.Add($found)
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldloc,$key))
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Callvirt,$get))
        $body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
        $method.Body=$body
        $cctor=$type.FindStaticConstructor()
        if($null -ne $cctor) {
            $cctor.Body=[dnlib.DotNet.Emit.CilBody]::new()
            $cctor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
        }
    }
    # All configuration, node conversion, counter arithmetic and ordering IL
    # remains original; only four design accessors and unrelated DB cctors are
    # replaced. The installed DLL is never written or loaded by the game.
    $installed = Join-Path $managed 'Assembly-CSharp.dll'
    $original = [dnlib.DotNet.ModuleDefMD]::Load($installed)
    $checks = @{}
    foreach ($token in @(0x06003EF2,0x06003EF3,0x06003EF5,0x06003F09,0x060030DF,0x0600312D)) {
        $a = ($original.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object ToString) -join "`n"
        $b = ($module.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object ToString) -join "`n"
        $checks[('0x{0:X8}' -f $token)] = $a -ceq $b
        if ($a -cne $b) { throw ('Configuration oracle IL unexpectedly changed: 0x{0:X8}' -f $token) }
    }
    $module.Assembly.Name='BD2OfflineConfigurationOracle'
    $options=[dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
    $options.MetadataOptions.Flags=[dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $module.Write("$Base/configuration-oracle.dll",$options)
    @{kind='Original configuration IL with four explicit design accessors; unrelated DB cctors skipped';
      installed_sha256=(Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash;
      unmodified_method_il=$checks;network_requests=0} | ConvertTo-Json -Depth 5 |
      Set-Content -LiteralPath "$Base/configuration-source-index.json" -Encoding utf8
    Write-Output 'Built isolated original-IL configuration oracle'
    return
}
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class ConfigurationAssemblyResolver {
    public static string DirectoryPath;
    public static void Register() { AppDomain.CurrentDomain.AssemblyResolve += Resolve; }
    private static Assembly Resolve(object sender, ResolveEventArgs e) {
        var name=new AssemblyName(e.Name).Name;
        if(name.IndexOfAny(Path.GetInvalidFileNameChars())>=0 || name.StartsWith("System.") || name.StartsWith("Microsoft.")) return null;
        var path=Path.Combine(DirectoryPath,name+".dll");
        return File.Exists(path) ? Assembly.LoadFrom(path) : null;
    }
}
'@
[ConfigurationAssemblyResolver]::DirectoryPath=$managed
[ConfigurationAssemblyResolver]::Register()
$assembly=[Reflection.Assembly]::LoadFrom((Resolve-Path "$Base/configuration-oracle.dll").Path)
$aliases=Get-Content 'local-validation/2026-11-15/battle-engine/aliases.json' -Raw | ConvertFrom-Json
$inputData=Get-Content "$Base/configuration-input.json" -Raw | ConvertFrom-Json
$flags=[Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
function Parse-Row($type,$value) {
    $parser=$type.GetProperty('Parser').GetValue($null)
    return $parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]])).Invoke($parser,(,[Convert]::FromBase64String($value)))
}
foreach($item in @(@(0x06003EED,'buffs'),@(0x060030C6,'nodes'),@(0x060030D4,'bursts'),@(0x06002DF7,'areas'))) {
    $method=$assembly.ManifestModule.ResolveMethod($item[0])
    $field=$method.DeclaringType.GetField(('OfflineRows'+$item[0].ToString('X8')),$flags)
    $rows=[Activator]::CreateInstance($field.FieldType)
    foreach($entry in $inputData.($item[1])) {
        $key=[long]$entry.key[0]
        if($entry.key.Count -eq 2) {$key=($key -shl 32) -bor [long]$entry.key[1]}
        $rows.Add($key,(Parse-Row $method.ReturnType $entry.pb))
    }
    $field.SetValue($null,$rows)
}
$cd=$assembly.ManifestModule.ResolveMethod(0x06003EF2)
$sp=$assembly.ManifestModule.ResolveMethod(0x06003EF5)
$range=$assembly.ManifestModule.ResolveMethod(0x06003F09)
$burstNodes=$assembly.ManifestModule.ResolveMethod(0x060030DF)
$nodeFields=@('s_128a8d02','s_fd12af96','s_9ebef2b2','s_ea111527','s_d243f392','s_0865bb81',
              's_b3e9c93d','s_3a5ba220','s_60d5639b','s_51423f9e','s_4e3d4b2f','s_91043e8a',
              's_166e8cef','s_942f640f','s_cd25b0d6','s_c912743b','s_4a30f12a','s_07d0bd40')
$nodeOrders=@('s_a4fee7db','s_ef5d499a','s_b060e193')
$results=[Collections.Generic.List[object]]::new()
foreach($case in $inputData.cases) {
    $skill=Parse-Row $cd.GetParameters()[0].ParameterType $case.skill
    $active=[Collections.Generic.List[int]]::new()
    foreach($n in $case.active){$active.Add([int]$n)}
    $values=@()
    $values+=$cd.Invoke($null,[object[]]@($skill,[int]$case.costume,$active,$null,0,[int]$case.dynamic_cd))
    $values+=$sp.Invoke($null,[object[]]@($skill,[int]$case.costume,$active,0,$null))
    $values+=$sp.Invoke($null,[object[]]@($skill,[int]$case.costume,$active,[int]$case.burst,$null))
    $geometry=$range.Invoke($null,[object[]]@($skill,[int]$case.costume,$active,$null,[int]$case.burst))
    $values+=$geometry.Item1
    $values+=$geometry.Item2
    $modifiers=[Collections.Generic.List[object]]::new()
    foreach($node in $burstNodes.Invoke($null,[object[]]@([int]$case.costume,[int]$case.burst))) {
        $orderValues=@();$dataValues=@()
        foreach($name in $nodeOrders){$orderValues+=$node.GetType().GetField($aliases.$name,$flags).GetValue($node)}
        foreach($name in $nodeFields){$dataValues+=$node.GetType().GetField($aliases.$name,$flags).GetValue($node)}
        $modifiers.Add(@{orders=$orderValues;values=$dataValues})
    }
    $results.Add(@{id=$case.id;values=$values;modifiers=$modifiers.ToArray()})
}
@{oracle='original client IL 3EF2/3EF5/3F09/30DF/312D; four design getters injected; no game network';cases=$results.ToArray()} | ConvertTo-Json -Depth 8 | Set-Content "$Base/configuration-output.json" -Encoding utf8
Write-Output "Exported $($results.Count) original-IL skill configurations"
