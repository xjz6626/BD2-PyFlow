param(
    [switch]$Build,
    [switch]$Run,
    [string]$OutputDirectory = 'local-validation/2026-11-16/arena-complete/native-parity/damage'
)
$ErrorActionPreference = 'Stop'
$managed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
$installed = Join-Path $managed 'Assembly-CSharp.dll'
$null = New-Item -ItemType Directory -Path $OutputDirectory -Force
$oracle = Join-Path $OutputDirectory 'damage-oracle.dll'
if ($Build) {
    Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
    # The numeric helper copy retains the original decimal-array initializer.
    $module = [dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path 'local-validation/2026-11-15/battle-engine/math-oracle.dll').Path)
    $original = [dnlib.DotNet.ModuleDefMD]::Load($installed)
    $op = [dnlib.DotNet.Emit.OpCodes]
    function I($opcode, $operand = $null) {
        if ($null -eq $operand) { return [dnlib.DotNet.Emit.Instruction]::Create($opcode) }
        return [dnlib.DotNet.Emit.Instruction]::Create($opcode, $operand)
    }
    function Body($method, $instructions) {
        $method.Body = [dnlib.DotNet.Emit.CilBody]::new()
        foreach ($instruction in $instructions) { $method.Body.Instructions.Add($instruction) }
    }
    $unitType = $module.ResolveToken([uint32]0x06000D89).DeclaringType
    function Field($type, [string]$name, $signature, [bool]$static = $false) {
        $attributes = [dnlib.DotNet.FieldAttributes]::Public
        if ($static) { $attributes = $attributes -bor [dnlib.DotNet.FieldAttributes]::Static }
        $field = [dnlib.DotNet.FieldDefUser]::new($name, [dnlib.DotNet.FieldSig]::new($signature), $attributes)
        $type.Fields.Add($field)
        return $field
    }
    $injections = [Collections.Generic.List[object]]::new()
    function Factor([uint32]$token, [string]$name, [bool]$count = $false) {
        $method = $module.ResolveToken($token)
        # Both instance getters and static1097 receive the explicit unit in
        # argument0. The full damage methods and1094 choose when to call them.
        $field = Field $unitType $name $method.MethodSig.RetType
        $instructions = @()
        if ($count) {
            $counter = Field $unitType ($name + 'Calls') $module.CorLibTypes.Int32 $true
            $instructions += @((I $op::Ldsfld $counter),(I $op::Ldc_I4_1),(I $op::Add),(I $op::Stsfld $counter))
        }
        $instructions += @((I $op::Ldarg_0),(I $op::Ldfld $field),(I $op::Ret))
        Body $method $instructions
        $injections.Add(@{token=('0x{0:X8}' -f $token);field=$name;kind='explicit resolved factor'})
        return $field
    }
    $null = Factor 0x06000D89 'OfflineCostume'
    $null = Factor 0x06000E4F 'OfflineDefense'
    $null = Factor 0x06000E97 'OfflineBarrier'
    $null = Factor 0x06000E98 'OfflineVulnerability' $true
    $null = Factor 0x06000EA1 'OfflineEnhanced' $true
    $null = Factor 0x06000E50 'OfflineCriticalDamage'
    $null = Factor 0x06001097 'OfflineElement'
    $null = Factor 0x06000E9F 'OfflineChain'
    $null = Factor 0x06000E5D 'OfflineDeathTime'
    $null = Factor 0x06000D63 'OfflineChainCount'
    # These predicates are false in the ordinary PvP arithmetic scope. Their
    # branches remain intact in108E/108F/1090 and are not claimed as exercised.
    foreach ($token in @(0x06000E15, 0x06000EF4, 0x06000EF8)) {
        Body ($module.ResolveToken([uint32]$token)) @((I $op::Ldc_I4_0),(I $op::Ret))
        $injections.Add(@{token=('0x{0:X8}' -f $token);kind='ordinary-PvP false predicate'})
    }
    $minimum = $module.ResolveToken([uint32]0x06002E08)
    $minimumField = Field $minimum.DeclaringType 'OfflineMinimum' $module.CorLibTypes.Int32 $true
    Body $minimum @((I $op::Ldsfld $minimumField),(I $op::Ret))
    $constantCtor = $minimum.DeclaringType.FindStaticConstructor()
    if ($constantCtor) { Body $constantCtor @((I $op::Ret)) }
    $injections.Add(@{token='0x06002E08';kind='explicit design minimum; unrelated table initializer omitted'})
    $checks = @{}
    foreach ($token in @(0x0600108E,0x0600108F,0x06001090,0x06001093,0x06001094,0x06019C31,0x06019C2E)) {
        $method = $module.ResolveToken([uint32]$token)
        $a = ($method.Body.Instructions | ForEach-Object ToString) -join "`n"
        $b = ($original.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object ToString) -join "`n"
        if ($a -cne $b) { throw ('Original method differs: 0x{0:X8}' -f $token) }
        $checks[('0x{0:X8}' -f $token)] = @{unchanged=$true;instructions=$method.Body.Instructions.Count}
    }
    $module.Assembly.Name = 'BD2OfflineDamageOracle'
    $options = [dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
    $options.MetadataOptions.Flags = [dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $module.Write($oracle, $options)
    @{kind='Complete original damage arithmetic methods; explicit resolved-factor boundary';
        installed_sha256=(Get-FileHash $installed -Algorithm SHA256).Hash;
        original_methods=$checks;injections=$injections.ToArray();
        excludes=@('PRNG critical decision1092: callers force explicit critical using original parameter',
            'factor resolution, skill/action execution, special-mode predicates and complete-battle equivalence')
    } | ConvertTo-Json -Depth 9 | Set-Content (Join-Path $OutputDirectory 'source-index.json') -Encoding utf8
    Write-Output 'Built isolated original-IL damage oracle; installed client untouched'
}
if (!$Run) { return }
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class NativeDamageAssemblyResolver {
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
[NativeDamageAssemblyResolver]::DirectoryPath = $managed
[NativeDamageAssemblyResolver]::Register()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path $oracle).Path)
$nativeModule = $assembly.ManifestModule
$normal = $nativeModule.ResolveMethod(0x0600108E)
$trueDamage = $nativeModule.ResolveMethod(0x0600108F)
$pure = $nativeModule.ResolveMethod(0x06001090)
$unit = $normal.GetParameters()[1].ParameterType
$flags = [Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
$fields = @{}
foreach ($name in @('OfflineCostume','OfflineDefense','OfflineBarrier','OfflineVulnerability','OfflineEnhanced',
    'OfflineCriticalDamage','OfflineElement','OfflineChain','OfflineDeathTime','OfflineChainCount',
    'OfflineVulnerabilityCalls','OfflineEnhancedCalls')) { $fields[$name] = $unit.GetField($name,$flags) }
$actor = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($unit)
$target = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($unit)
$costume = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($fields.OfflineCostume.FieldType)
$attackType = $nativeModule.ResolveField(0x04002488)
$fields.OfflineCostume.SetValue($actor,$costume)
$minimumField = $nativeModule.ResolveMethod(0x06002E08).DeclaringType.GetField('OfflineMinimum',$flags)
$normalCategory = [Enum]::ToObject($normal.GetParameters()[10].ParameterType,0)
$pureCategory = [Enum]::ToObject($pure.GetParameters()[8].ParameterType,0)
$trueCategory = [Enum]::ToObject($trueDamage.GetParameters()[3].ParameterType,0)
$inputRows = Get-Content (Join-Path $OutputDirectory 'input.json') -Raw | ConvertFrom-Json
$rows = [Collections.Generic.List[object]]::new()
$culture = [Globalization.CultureInfo]::InvariantCulture
foreach ($case in $inputRows) {
    $attackType.SetValue($costume,[int]$case.attack_type)
    $minimumField.SetValue($null,[int]$case.minimum)
    foreach ($entry in @(@($actor,'OfflineCriticalDamage','critical_damage'),@($actor,'OfflineElement','element'),
        @($actor,'OfflineEnhanced','enhanced'),@($target,'OfflineDefense','defense'),
        @($target,'OfflineBarrier','barrier'),@($target,'OfflineVulnerability','vulnerability'),
        @($target,'OfflineChain','chain'),@($target,'OfflineDeathTime','death_time'))) {
        $fields[$entry[1]].SetValue($entry[0],[double]$case.($entry[2]))
    }
    foreach ($dtype in @('normal','true','pure')) {
        $fields.OfflineVulnerabilityCalls.SetValue($null,0)
        $fields.OfflineEnhancedCalls.SetValue($null,0)
        $element = $null
        $critical = $false
        if ($dtype -eq 'normal') {
            $arguments = [object[]]@([double]$case.raw,$actor,$target,[double]0,$false,$false,[bool]$case.critical,$true,$false,$null,$normalCategory)
            $value = $normal.Invoke($null,$arguments)
            $element = ([double]$arguments[3]).ToString('R',$culture)
            $critical = [bool]$arguments[4]
        } elseif ($dtype -eq 'pure') {
            $arguments = [object[]]@([double]$case.raw,$actor,$target,$false,$false,[bool]$case.critical,$true,$null,$pureCategory)
            $value = $pure.Invoke($null,$arguments)
            $critical = [bool]$arguments[3]
        } else {
            $value = $trueDamage.Invoke($null,[object[]]@([double]$case.raw,$actor,$target,$trueCategory))
        }
        $rows.Add(@{id=$case.id;dtype=$dtype;damage=$value.ToString('R',$culture);critical=$critical;
            element_component=$element;vulnerability_calls=$fields.OfflineVulnerabilityCalls.GetValue($null);
            enhanced_calls=$fields.OfflineEnhancedCalls.GetValue($null)})
    }
}
@{scope='original108E/108F/1090/1093/1094 arithmetic, explicit factors and forced critical';
    count=$rows.Count;cases=$rows.ToArray()} | ConvertTo-Json -Depth 6 |
    Set-Content (Join-Path $OutputDirectory 'output.json') -Encoding utf8
Write-Output "Executed $($rows.Count) complete original damage-IL vectors"
