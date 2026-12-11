param([switch]$Audit, [switch]$Build, [switch]$Run, [switch]$PassThru, [switch]$BattleReady,
      [switch]$TablesOnly, [uint32[]]$AdditionalBridgeMethods = @(),
      [Alias('AssemblyPath')][string]$OraclePath = '',
      [string]$Base = 'local-validation/2026-11-16/arena-complete/native-parity/bootstrap',
      [string]$InputPath = '')
$ErrorActionPreference = 'Stop'
if($TablesOnly -and (-not $Run -or $BattleReady)){throw 'TablesOnly requires Run and excludes BattleReady'}
$managed = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
$clientPath = Join-Path $managed 'Assembly-CSharp.dll'
$null = New-Item -ItemType Directory -Path $Base -Force
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load($clientPath)
$tokens = @(0x06001278,0x06000F05,0x06000F0C,0x06000F0D,0x06000EBA,0x06000EBB,0x06000CEC,
            0x060030B6,0x0600125C,0x0600125D,0x0600125E,0x0600125F,0x06001260)
$methods = foreach ($token in $tokens) {
    $method = $module.ResolveToken([uint32]$token)
    $calls = foreach ($instruction in $method.Body.Instructions) {
        if ($instruction.Operand -is [dnlib.DotNet.IMethod]) {
            @{ token=('0x{0:X8}' -f $instruction.Operand.MDToken.Raw)
               name=$instruction.Operand.FullName; opcode=$instruction.OpCode.Name }
        }
    }
    @{ token=('0x{0:X8}' -f $token); name=$method.FullName; instructions=$method.Body.Instructions.Count
       calls=@($calls) }
}
$getters = foreach ($type in $module.GetTypes()) {
    foreach ($method in $type.Methods) {
        if (-not $method.IsStatic -or -not $method.HasBody) { continue }
        $return = $method.MethodSig.RetType.FullName
        if ($return -notmatch '^Proto\.Design\..*Table$') { continue }
        if ($method.MethodSig.Params.Count -gt 2) { continue }
        if (@($method.MethodSig.Params | Where-Object { $_.FullName -notin @('System.Int32','System.Int64') }).Count) { continue }
        @{ token=('0x{0:X8}' -f $method.MDToken.Raw); return=$return
           parameters=@($method.MethodSig.Params | ForEach-Object { $_.FullName })
           instruction_count=$method.Body.Instructions.Count
           instructions=@($method.Body.Instructions | ForEach-Object { $_.ToString() }) }
    }
}
$wrapperMethod = $module.ResolveToken([uint32]0x060030B6)
$wrapperType = $wrapperMethod.MethodSig.RetType.TypeDefOrRef
if ($wrapperType -isnot [dnlib.DotNet.TypeDef]) { $wrapperType = $wrapperType.Resolve() }
$wrapper = @{ token=('0x{0:X8}' -f $wrapperType.MDToken.Raw); name=$wrapperType.FullName
    constructors=@($wrapperType.Methods | Where-Object { $_.IsConstructor } | ForEach-Object {
        @{ token=('0x{0:X8}' -f $_.MDToken.Raw); signature=$_.FullName } }) }
$report = @{ kind='Original native battle initialization audit'; game_requests=0; settlement_inputs=0
    client_sha256=(Get-FileHash -LiteralPath $clientPath -Algorithm SHA256).Hash
    methods=@($methods); table_getters=@($getters); costume_wrapper=$wrapper }
if(-not $TablesOnly){$report | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath (Join-Path $Base 'initialization-audit.private.json') -Encoding utf8}
if(-not $PassThru){Write-Output "Audited $($methods.Count) methods and $($getters.Count) typed design getters"}
if ($Build) {
    $cacheType = $module.ResolveToken([uint32]0x020041C4)
    $cacheGetter = $module.ResolveToken([uint32]0x06019FDD)
    $key = [dnlib.DotNet.GenericVar]::new(0)
    $value = [dnlib.DotNet.GenericVar]::new(1)
    $dictClass = [dnlib.DotNet.ClassSig]::new($module.CorLibTypes.GetTypeRef('System.Collections.Generic','Dictionary`2'))
    $dict = [dnlib.DotNet.GenericInstSig]::new($dictClass,[dnlib.DotNet.TypeSig[]]@($key,$value))
    $dictType = [dnlib.DotNet.TypeSpecUser]::new($dict)
    $offlineRows = [dnlib.DotNet.FieldDefUser]::new('OfflineRows',[dnlib.DotNet.FieldSig]::new($dict),[dnlib.DotNet.FieldAttributes]::Public)
    $cacheType.Fields.Add($offlineRows)
    $selfClass = [dnlib.DotNet.ClassSig]::new($cacheType)
    $self = [dnlib.DotNet.TypeSpecUser]::new([dnlib.DotNet.GenericInstSig]::new($selfClass,[dnlib.DotNet.TypeSig[]]@($key,$value)))
    $rowsRef = [dnlib.DotNet.MemberRefUser]::new($module,'OfflineRows',$offlineRows.FieldSig,$self)
    $trySig = [dnlib.DotNet.MethodSig]::CreateInstance($module.CorLibTypes.Boolean,$key,[dnlib.DotNet.ByRefSig]::new($value))
    $tryGet = [dnlib.DotNet.MemberRefUser]::new($module,'TryGetValue',$trySig,$dictType)
    $getterBody = [dnlib.DotNet.Emit.CilBody]::new()
    $result = [dnlib.DotNet.Emit.Local]::new($value)
    $null=$getterBody.Variables.Add($result)
    $getterBody.InitLocals=$true
    foreach($i in @(
        [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldarg_0),
        [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldfld,$rowsRef),
        [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldarg_1),
        [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldloca,$result),
        [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Callvirt,$tryGet),
        [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Pop),
        [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldloc,$result),
        [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))) { $getterBody.Instructions.Add($i) }
    $cacheGetter.Body=$getterBody

    $bridgeTypes = @(0x06002F2B,0x06002F8B,0x060030B6,0x060031C9,0x06002EF9,
                     0x06003EE7,0x06002E08,0x06002DF7,0x060041C9) + $AdditionalBridgeMethods
    $bridgeTypes = @($bridgeTypes | Select-Object -Unique)
    $cacheFields = [Collections.Generic.List[object]]::new()
    foreach($typeToken in $bridgeTypes) {
        $type=$module.ResolveToken([uint32]$typeToken).DeclaringType
        $cctor=$type.FindStaticConstructor()
        if($null -ne $cctor) {
            $cctor.Body=[dnlib.DotNet.Emit.CilBody]::new()
            $cctor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
        }
        foreach($field in $type.Fields) {
            if(-not $field.IsStatic -or $field.FieldSig.Type -isnot [dnlib.DotNet.GenericInstSig]) {continue}
            $g=$field.FieldSig.Type
            if($g.GenericType.TypeDefOrRef.MDToken.Raw -ne $cacheType.MDToken.Raw){continue}
            $field.IsInitOnly=$false
            $consumers = foreach($m in $type.Methods) {
                if(-not $m.HasBody){continue}
                if(@($m.Body.Instructions | Where-Object {$_.Operand -is [dnlib.DotNet.IField] -and $_.Operand.MDToken.Raw -eq $field.MDToken.Raw}).Count) {
                    '0x{0:X8}' -f $m.MDToken.Raw
                }
            }
            $cacheFields.Add(@{token=('0x{0:X8}' -f $field.MDToken.Raw);key=$g.GenericArguments[0].FullName;
                               value=$g.GenericArguments[1].FullName;consumers=@($consumers)})
        }
    }
    # A static explicit-row clone of the original costume wrapper projection.
    # Everything from its original newobj through ret is copied unchanged;
    # only ldloc.1 (the DB row) is replaced by the explicit protobuf argument.
    $projectionSource=$module.ResolveToken([uint32]0x060030F4)
    $projection=[dnlib.DotNet.MethodDefUser]::new('OfflineCostumeWrapper',
        [dnlib.DotNet.MethodSig]::CreateStatic($projectionSource.MethodSig.RetType,$module.ResolveToken([uint32]0x060030BB).MethodSig.RetType))
    $projection.Attributes=[dnlib.DotNet.MethodAttributes]'Public,Static'
    $projection.Body=[dnlib.DotNet.Emit.CilBody]::new()
    foreach($i in @($projectionSource.Body.Instructions | Where-Object {$_.Offset -ge 0x003B})) {
        if($i.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Ldloc_1) {
            $projection.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldarg_0))
        } else { $projection.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::new($i.OpCode,$i.Operand)) }
    }
    $projectionSource.DeclaringType.Methods.Add($projection)
    # Preserve the original numeric arrays; omit unrelated Unity log/path IO.
    $roundCtor=$module.ResolveToken([uint32]0x06019C31).DeclaringType.FindStaticConstructor()
    $keep=@($roundCtor.Body.Instructions | Where-Object {$_.Offset -ge 0x002A -and $_.Offset -le 0x0140})
    $roundCtor.Body=[dnlib.DotNet.Emit.CilBody]::new()
    foreach($i in $keep){$roundCtor.Body.Instructions.Add($i)}
    $roundCtor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
    # The Unity-owned manager singleton is an injected host boundary.
    $managerGet=@($module.ResolveToken([uint32]0x0600147F).Body.Instructions | Where-Object {
        $_.Operand -is [dnlib.DotNet.IMethod] -and $_.Operand.Name -eq 'get_Instance'})[0].Operand
    $managerMethod=$module.ResolveToken([uint32]$managerGet.MDToken.Raw)
    $managerSlot=[dnlib.DotNet.FieldDefUser]::new('OfflineInstance',[dnlib.DotNet.FieldSig]::new($managerMethod.MethodSig.RetType),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $managerMethod.DeclaringType.Fields.Add($managerSlot)
    $managerMethod.Body=[dnlib.DotNet.Emit.CilBody]::new()
    $managerMethod.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldsfld,$managerSlot))
    $managerMethod.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
    $managerCtor=$managerMethod.DeclaringType.FindStaticConstructor()
    foreach($i in @($managerCtor.Body.Instructions)) {
        if($i.Operand -is [dnlib.DotNet.IMethod] -and $i.Operand.DeclaringType.FullName -eq 'UnityEngine.Animator' -and $i.Operand.Name -eq 'StringToHash') {
            $at=$managerCtor.Body.Instructions.IndexOf($i)
            $i.OpCode=[dnlib.DotNet.Emit.OpCodes]::Pop;$i.Operand=$null
            $managerCtor.Body.Instructions.Insert($at+1,[dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldc_I4_0))
        }
    }
    $eventMethod=$module.ResolveToken([uint32]0x060080B3)
    $eventSlot=[dnlib.DotNet.FieldDefUser]::new('OfflineEventSchedule',[dnlib.DotNet.FieldSig]::new($eventMethod.MethodSig.RetType),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $eventMethod.DeclaringType.Fields.Add($eventSlot)
    $eventMethod.Body=[dnlib.DotNet.Emit.CilBody]::new()
    $eventMethod.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldsfld,$eventSlot))
    $eventMethod.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
    $inventoryGroupField=@($module.ResolveToken([uint32]0x06006F1B).Body.Instructions|Where-Object {$_.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Ldsfld})[0].Operand
    $checks=@{}
    $original=[dnlib.DotNet.ModuleDefMD]::Load($clientPath)
    foreach($anchor in @(0x06001278,0x06000F0C,0x06000CEC,0x0600147B,0x060031C9,0x06002F8B,0x06002EF9,0x060030B6)) {
        foreach($method in $original.ResolveToken([uint32]$anchor).DeclaringType.Methods) {
            if(-not $method.HasBody -or $method.IsStaticConstructor){continue}
            $token=$method.MDToken.Raw
            $a=($method.Body.Instructions | ForEach-Object ToString)-join "`n"
            $b=($module.ResolveToken([uint32]$token).Body.Instructions | ForEach-Object ToString)-join "`n"
            if($a -cne $b){throw ('Original battle IL unexpectedly modified: 0x{0:X8}' -f $token)}
            $hashA=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($a)))
            $hashB=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($b)))
            $checks[('0x{0:X8}' -f $token)]=@{original_sha256=$hashA;offline_sha256=$hashB;identical=$true;instructions=$method.Body.Instructions.Count}
        }
    }
    $original.Dispose()
    $module.Assembly.Name='BD2OfflineNativeBootstrap'
    $options=[dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
    $options.MetadataOptions.Flags=[dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
    $module.Write((Join-Path $Base 'bootstrap-native.dll'),$options)
    @{kind='Native initialization host; typed IO caches and Unity singleton are explicit boundaries';
      cache_getter='0x06019FDD';cache_fields=$cacheFields.ToArray();
      manager_getter=('0x{0:X8}' -f $managerMethod.MDToken.Raw);
      own_costume_group_field=('0x{0:X8}' -f $inventoryGroupField.MDToken.Raw);
      event_schedule='Explicit null: frozen allowed messages do not contain EventInfo; no world-buff contribution injected';
      preserved_original_il_sha256=$checks;game_requests=0;settlement_inputs=0} |
      ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $Base 'source-index.private.json') -Encoding utf8
    if(-not $PassThru){Write-Output "Built isolated native initialization host with $($cacheFields.Count) cache slots"}
}
$module.Dispose()
if(-not $Run){return}
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Reflection;
public static class NativeBootstrapResolver {
    public static string DirectoryPath;
    public static void Register() { AppDomain.CurrentDomain.AssemblyResolve += Resolve; }
    static Assembly Resolve(object sender,ResolveEventArgs e) {
        var n=new AssemblyName(e.Name).Name;
        if(n.IndexOfAny(Path.GetInvalidFileNameChars())>=0 || n.StartsWith("System.") || n.StartsWith("Microsoft."))return null;
        var p=Path.Combine(DirectoryPath,n+".dll");return File.Exists(p)?Assembly.LoadFrom(p):null;
    }
}
'@
[NativeBootstrapResolver]::DirectoryPath=$managed
[NativeBootstrapResolver]::Register()
if(-not $OraclePath){$OraclePath=Join-Path $Base 'bootstrap-native.dll'}
$assembly=[Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $OraclePath).Path)
$flags=[Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
$index=Get-Content -LiteralPath (Join-Path $Base 'source-index.private.json') -Raw | ConvertFrom-Json
if(-not $InputPath){$InputPath=Join-Path $Base 'input.private.json'}
$inputData=Get-Content -LiteralPath $InputPath -Raw | ConvertFrom-Json
function Parse-NativeRow($item) {
    $type=$assembly.GetType($item.type,$true)
    $parser=$type.GetProperty('Parser').GetValue($null)
    return $parser.GetType().GetMethod('ParseFrom',[type[]]@([byte[]])).Invoke($parser,(,[Convert]::FromBase64String($item.pb)))
}
function New-NativeList($element,$items) {
    $type=[Collections.Generic.List``1].MakeGenericType([type[]]@($element))
    $list=[Activator]::CreateInstance($type)
    foreach($item in $items){$list.Add((Parse-NativeRow $item))}
    return ,$list
}
$nativeRows=@{}
foreach($property in $inputData.tables.PSObject.Properties) {
    $list=[Collections.Generic.List[object]]::new()
    foreach($row in $property.Value) { $list.Add(@{key=$row.key;row=(Parse-NativeRow $row)}) }
    $nativeRows[$property.Name]=$list
}
$costumeProjection=$assembly.ManifestModule.ResolveMethod(0x060030F4).DeclaringType.GetMethod('OfflineCostumeWrapper',$flags)
$equipmentProjection=$assembly.ManifestModule.ResolveMethod(0x060031C9)
$hydrated=[Collections.Generic.List[object]]::new()
foreach($entry in $index.cache_fields) {
    $field=$assembly.ManifestModule.ResolveField([Convert]::ToInt32($entry.token,16))
    $cache=[Runtime.Serialization.FormatterServices]::GetUninitializedObject($field.FieldType)
    $slot=$field.FieldType.GetField('OfflineRows',$flags)
    $rows=[Activator]::CreateInstance($slot.FieldType)
    $types=$slot.FieldType.GetGenericArguments()
    $rowName=$types[1].Name
    $projection=$null
    $isList=$types[1].IsGenericType -and $types[1].GetGenericTypeDefinition().FullName -eq 'System.Collections.Generic.List`1'
    if($isList){$rowName=$types[1].GetGenericArguments()[0].Name}
    if($entry.token -eq '0x0400249C'){$rowName='CostumeTable';$projection=$costumeProjection}
    if($entry.token -eq '0x0400249D'){$rowName='CostumeTable';$projection=$costumeProjection}
    if($entry.token -eq '0x0400256C'){$rowName='EquipmentTable';$projection=$equipmentProjection}
    if($nativeRows.ContainsKey($rowName)) {
        foreach($source in $nativeRows[$rowName]) {
            $parts=@($source.key)
            # These are original DB cache keys. The first-ID and unique-ID
            # CharTable cache selectors differ from its primary-key accessor.
            if($entry.token -in @('0x04002370','0x04002371')){$parts=@([int]$source.row.UniqueCharId)}
            if($entry.token -eq '0x04002374'){$parts=@([int]$source.row.UniqueCharId)}
            if($entry.token -in @('0x0400249D','0x0400249E')){$parts=@([int]$source.row.UseUniqueCharId)}
            if($entry.token -in @('0x040024A9','0x0400256F','0x04002572')){$parts=@([int]$source.key[0])}
            if($entry.token -eq '0x040024A6'){$parts=@([int]$source.key[0],[int]$source.row.NodeType)}
            if($isList -and $rowName -like 'MonsterHunt*' -and $types[0] -eq [int] -and $parts.Count -gt 1){$parts=@([int]$source.key[0])}
            $keyValue=$null
            if($types[0] -eq [int] -and $parts.Count -eq 1){$keyValue=[int]$parts[0]}
            elseif($types[0] -eq [long] -and $parts.Count -eq 1){$keyValue=[long]$parts[0]}
            elseif($types[0].IsGenericType -and $types[0].GetGenericTypeDefinition().FullName -eq 'System.ValueTuple`2' -and $parts.Count -eq 2) {
                $second=[int]$parts[1]
                if($types[0].GetGenericArguments()[1].IsEnum){$second=[Enum]::ToObject($types[0].GetGenericArguments()[1],$second)}
                $keyValue=[Activator]::CreateInstance($types[0],[object[]]@([int]$parts[0],$second))
            }
            if($null -eq $keyValue -or (-not $isList -and $rows.ContainsKey($keyValue))){continue}
            $rowValue=$source.row
            if($null -ne $projection){$rowValue=$projection.Invoke($null,[object[]]@($rowValue))}
            if($isList){
                if(-not $rows.ContainsKey($keyValue)){$rows.Add($keyValue,[Activator]::CreateInstance($types[1]))}
                $rows[$keyValue].Add($rowValue)
            }else{$rows.Add($keyValue,$rowValue)}
        }
    }
    $slot.SetValue($cache,$rows)
    $field.SetValue($null,$cache)
    $hydrated.Add(@{field=$entry.token;rows=$rows.Count;value=$entry.value})
}
$managerGet=$assembly.ManifestModule.ResolveMethod([Convert]::ToInt32($index.manager_getter,16))
$manager=[Runtime.Serialization.FormatterServices]::GetUninitializedObject($managerGet.ReturnType)
$managerGet.DeclaringType.GetField('OfflineInstance',$flags).SetValue($null,$manager)
$aliases=Get-Content 'local-validation/2026-11-15/battle-engine/aliases.json' -Raw | ConvertFrom-Json
function Set-NativeField($target,[string]$name,$value) {
    $actual=if($aliases.$name){$aliases.$name}else{$name}
    $field=$target.GetType().GetField($actual,$flags)
    if($null -eq $field){$field=$target.GetType().GetField(('<'+$actual+'>k__BackingField'),$flags)}
    if($null -eq $field){
        $property=$target.GetType().GetProperty($actual,$flags)
        if($null -ne $property -and $property.CanWrite){
            if($property.PropertyType.IsEnum){$value=[Enum]::ToObject($property.PropertyType,[int]$value)}
            $property.SetValue($target,$value);return
        }
    }
    if($null -eq $field){throw "Native field absent: $name"}
    if($field.FieldType.IsEnum){$value=[Enum]::ToObject($field.FieldType,[int]$value)}
    $field.SetValue($target,$value)
}
function Get-NativeField($target,[string]$name) {
    $actual=if($aliases.$name){$aliases.$name}else{$name}
    $field=$target.GetType().GetField($actual,$flags)
    if($null -eq $field){$field=$target.GetType().GetField(('<'+$actual+'>k__BackingField'),$flags)}
    if($null -eq $field){return $target.GetType().GetProperty($actual,$flags).GetValue($target)}
    return $field.GetValue($target)
}
if($TablesOnly){
    # A mode-neutral table/Unity IO host. No PvP state, teams or historical
    # match are installed; callers must initialize their actual mode explicitly.
    return [pscustomobject]@{assembly=$assembly;manager=$manager;aliases=$aliases;
        sourceIndex=$index;inputData=$inputData;nativeRows=$nativeRows;cacheHydration=$hydrated.ToArray()}
}
Set-NativeField $manager 's_d5d3da76' 3
$ownCostumes=$assembly.ManifestModule.ResolveMethod(0x06006F17).Invoke($null,[object[]]@())
$ownGroups=$assembly.ManifestModule.ResolveField([Convert]::ToInt32($index.own_costume_group_field,16)).GetValue($null)
foreach($item in $inputData.teams[0].inventory) {
    $costume=Parse-NativeRow $item
    $ownCostumes.Add([long]$costume.InvenIndex,$costume)
    $unique=[int]$nativeRows.CostumeTable.Find([Predicate[object]]{param($x) [int]$x.row.Id -eq [int]$costume.Id}).row.UseUniqueCharId
    if(-not $ownGroups.ContainsKey([long]$unique)){$ownGroups.Add([long]$unique,[Activator]::CreateInstance($ownGroups.GetType().GetGenericArguments()[1]))}
    $ownGroups[[long]$unique].Add($costume)
}
$pvpHolder=$assembly.GetType($aliases.s_0c6bf890,$true)
$pvpField=$pvpHolder.GetField($aliases.s_a99eb0f8,$flags)
if($null -eq $pvpField) {
    $pvpProperty=$pvpHolder.GetProperty($aliases.s_a99eb0f8,$flags)
    $pvpType=$pvpProperty.PropertyType
} else {$pvpType=$pvpField.FieldType}
$pvp=[Activator]::CreateInstance($pvpType)
Set-NativeField $pvp 's_bb45e8e6' (New-NativeList $assembly.GetType('Proto.Net.CostumeDBInfo') $inputData.teams[1].inventory)
if($null -ne $pvpField){$pvpField.SetValue($null,$pvp)}else{$pvpProperty.SetValue($null,$pvp)}
$attempts=[Collections.Generic.List[object]]::new()
foreach($token in @(0x06001278,0x06000F05)) {
    try {
        $ctor=$assembly.ManifestModule.ResolveMethod($token)
        $instance=$ctor.Invoke([object[]]@())
        $attempts.Add(@{token=('0x{0:X8}' -f $token);success=$true;type=$instance.GetType().FullName})
    } catch {
        $attempts.Add(@{token=('0x{0:X8}' -f $token);success=$false;exception=$_.Exception.ToString()})
    }
}
$attempts.ToArray() | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $Base 'constructor-attempts.private.json') -Encoding utf8
if(-not $PassThru){$attempts.ToArray() | ConvertTo-Json -Depth 6}
$hydrated.ToArray() | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $Base 'cache-hydration.private.json') -Encoding utf8
$engine=$assembly.ManifestModule.ResolveMethod(0x06001278).Invoke([object[]]@())
Set-NativeField $engine 's_9ca15eab' 2
$initializer=$assembly.ManifestModule.ResolveMethod(0x06000EBA)
$ctorUnit=$assembly.ManifestModule.ResolveMethod(0x06000F05)
$ctorExplicit=$assembly.ManifestModule.ResolveMethod(0x06000F0C)
$unitResults=[Collections.Generic.List[object]]::new()
$nativeUnits=[Collections.Generic.List[object]]::new()
foreach($team in $inputData.teams) {
    $teamValue=[Enum]::Parse($initializer.DeclaringType.GetProperty($aliases.Team,$flags).PropertyType,('TT_'+$team.name.ToUpperInvariant()))
    $inventory=New-NativeList $initializer.GetParameters()[5].ParameterType.GetGenericArguments()[0] $team.inventory
    $buffs=New-NativeList $initializer.GetParameters()[4].ParameterType.GetGenericArguments()[0] $team.buffs
    $null=$assembly.ManifestModule.ResolveMethod(0x060011D4).Invoke($engine,[object[]]@($teamValue,$buffs))
    foreach($actor in $team.actors) {
        $character=Parse-NativeRow $actor.character
        try {
            $equipment=New-NativeList $initializer.GetParameters()[2].ParameterType.GetGenericArguments()[0] $actor.equipment
            $costume=Parse-NativeRow $actor.costume
            $awake=if($null -ne $actor.awake){Parse-NativeRow $actor.awake}else{$null}
            $null=$assembly.ManifestModule.ResolveMethod(0x060011D8).Invoke($engine,[object[]]@($teamValue,[int]$character.Id,$inventory))
            $unit=$ctorExplicit.Invoke([object[]]@($character,$equipment,$costume,$engine,$teamValue,$inventory,$awake,[int]$actor.connected_potential))
            $deck=Parse-NativeRow $actor.deck
            Set-NativeField $unit 'GridIndex' ([int]$deck.Position)
            $stats=Get-NativeField $unit 's_b4034aee'
            $values=@('s_797e687d','s_947a770d','s_4a8f4939','s_17e583f5','s_5fb22487','s_baff9526','s_2890feb1','s_25a23cdf','s_7f39c7c2') | ForEach-Object {Get-NativeField $stats $_}
            $differences=@()
            for($i=0;$i -lt $values.Count;$i++) {if([double]$values[$i] -ne [double]$actor.comparison_only_python_initial_stats[$i]){$differences+=@{stat=($i+1);native=$values[$i];python=$actor.comparison_only_python_initial_stats[$i]}}}
            $unitResults.Add(@{team=$team.name;character=$character.Id;success=$true;constructor='0x06000F0C';stats=@($values);comparison_only_differences=$differences})
            $nativeUnits.Add([pscustomobject]@{team=$team.name;teamValue=$teamValue;grid=[int]$deck.Position;sequence=[int]$deck.Sequence;
                characterId=[int]$character.Id;inventoryIndex=[long]$character.InvenIndex;costumeId=[int]$costume.Id;
                unit=$unit;character=$character;costume=$costume;equipment=$equipment;inventory=$inventory;buffs=$buffs;awake=$awake;deck=$deck;source=$actor;stats=@($values)})
        } catch {
            $failure=$_.Exception.ToString()
            $frames=@([Diagnostics.StackTrace]::new($_.Exception.GetBaseException(),$true).GetFrames() | ForEach-Object {
                @{method=$_.GetMethod().Name;token=('0x{0:X8}' -f $_.GetMethod().MetadataToken);offset=$_.GetILOffset()}
            })
            $debug=@{}
            foreach($name in @('CharId','Team','CostumeId','s_be53baa4','s_6b4b515e','s_04a9413a','s_5632e2a6','s_2d7e4bf1')) {
                try{$v=Get-NativeField $unit $name;$debug[$name]=if($null -eq $v){'NULL'}else{$v.ToString()}}catch{$debug[$name]=$_.Exception.Message}
            }
            $unitResults.Add(@{team=$team.name;character=$character.Id;success=$false;debug=$debug;frames=$frames;exception=$failure})
            break
        }
    }
}
$unitResults.ToArray() | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath (Join-Path $Base 'unit-initialization.private.json') -Encoding utf8
if(-not $PassThru){$unitResults.ToArray() | ConvertTo-Json -Depth 7}
$summary=@{kind='Original F0C -> EBB -> CEC native initialization from frozen pre-battle protobufs';
    original_client_sha256=$report.client_sha256;oracle=(Resolve-Path -LiteralPath $OraclePath).Path;
    game_requests=0;settlement_inputs=0;seed=$inputData.seed;units=$nativeUnits.Count;
    attributes_compared=9*$nativeUnits.Count;attribute_differences=@($unitResults|ForEach-Object {$_.comparison_only_differences}).Count;
    failures=@($unitResults|Where-Object {-not $_.success}).Count;preserved_il_methods=@($index.preserved_original_il_sha256.PSObject.Properties).Count}
$summary|ConvertTo-Json -Depth 5|Set-Content -LiteralPath (Join-Path $Base 'initialization-summary.json') -Encoding utf8
if($BattleReady){
    # Supply the same cached pre-battle protobuf records that the real network
    # callbacks install. The original 125C -> 1262 -> 738 -> FA6 chain will
    # construct units, select skills and initialize SP itself.
    $nativeModule=$assembly.ManifestModule
    $raw=@{}
    foreach($property in $inputData.raw_messages.PSObject.Properties){$raw[$property.Name]=Parse-NativeRow $property.Value}
    function Set-NativeTokenField([uint32]$token,$target,$value){
        $field=$nativeModule.ResolveField($token)
        $field.SetValue($target,$value)
    }
    function Native-CopyList($type,$items){
        $list=[Activator]::CreateInstance($type)
        foreach($item in $items){$list.Add($item)}
        return ,$list
    }
    # Unity's object null check short-circuits on this host-owned nonzero
    # pointer. It is never dereferenced: all rendering calls are separate IO
    # boundaries. Keep the inventory lookup methods and their branches intact.
    $baseType=$manager.GetType()
    while($baseType){
        $pointer=$baseType.GetField('m_CachedPtr',$flags)
        if($pointer){$pointer.SetValue($manager,[IntPtr]::new(1));break}
        $baseType=$baseType.BaseType
    }
    Set-NativeField $manager 's_32a0af85' $engine
    foreach($mapping in @(
        @{token=0x0400597F;items=$raw.PvpBattleMatching.EnemyCharInfo},
        @{token=0x04005980;items=$raw.PvpBattleMatching.EnemyEquipInfo},
        @{token=0x04005981;items=$raw.PvpBattleMatching.EnemyCostumeInfo},
        @{token=0x04005982;items=$raw.PvpBattleMatching.EnemyDeckInfo},
        @{token=0x04005984;items=$raw.PvpBattleMatching.EnemyAwakeInfo}
    )){
        $field=$nativeModule.ResolveField([uint32]$mapping.token)
        $field.SetValue($pvp,(Native-CopyList $field.FieldType $mapping.items))
    }
    Set-NativeTokenField 0x04005974 $pvp ([long]$raw.PvpBattleMatching.EnemyOwnerIndex)
    $deckField=$nativeModule.ResolveField(0x0400598F)
    $deckField.SetValue($null,(Native-CopyList $deckField.FieldType $raw.PvpBattleDeckInfo.AttackDeckInfo))
    $ownCharactersField=$nativeModule.ResolveField(0x0401388B)
    $ownCharacters=[Activator]::CreateInstance($ownCharactersField.FieldType)
    foreach($character in $raw.CharInfo.CharInfo){$ownCharacters.Add([long]$character.InvenIndex,$character)}
    $ownCharactersField.SetValue($null,$ownCharacters)
    foreach($mapping in @(
        @{token=0x04005998;items=$raw.PvpBattleDeckInfo.AttackDeckItemInfo},
        @{token=0x04005997;items=$raw.PvpBattleDeckInfo.DefenseDeckItemInfo}
    )){
        $field=$nativeModule.ResolveField([uint32]$mapping.token)
        $field.SetValue($null,(Native-CopyList $field.FieldType $mapping.items))
    }
    $equipmentField=$nativeModule.ResolveField(0x040052E0)
    $equipmentGroupsField=$nativeModule.ResolveField(0x040052E2)
    $equipmentById=[Activator]::CreateInstance($equipmentField.FieldType)
    $equipmentByCharacter=[Activator]::CreateInstance($equipmentGroupsField.FieldType)
    # Original 070C8 excludes unequipped rows (UseChar <= 0) and updates
    # an owner's existing inventory row. Grouping the raw inventory directly
    # creates owner 0 and gives summons every unequipped item in the warehouse.
    $equipmentOwnerUpsert=$nativeModule.ResolveMethod(0x060070C8)
    if(-not $equipmentOwnerUpsert.IsStatic -or $equipmentOwnerUpsert.ReturnType -ne [void] -or
       $equipmentOwnerUpsert.GetParameters().Count -ne 1 -or
       $equipmentOwnerUpsert.GetParameters()[0].ParameterType.FullName -ne 'Proto.Net.EquipDBInfo'){
        throw 'Original equipment owner upsert contract changed'
    }
    $equipmentField.SetValue($null,$equipmentById)
    $equipmentGroupsField.SetValue($null,$equipmentByCharacter)
    foreach($equipment in $raw.EquipInfo.EquipInfo){
        $equipmentById.Add([long]$equipment.InvenIndex,$equipment)
        $null=$equipmentOwnerUpsert.Invoke($null,[object[]]@($equipment))
    }
    if(@($equipmentByCharacter.Keys|Where-Object{[long]$_ -le 0}).Count){throw 'Original equipment owner map contains a non-owner'}
    $awakeField=$nativeModule.ResolveField(0x04005084)
    $awakeningByUnique=[Activator]::CreateInstance($awakeField.FieldType)
    foreach($awake in $raw.CharAwakeInfo.CharAwakeInfo){$awakeningByUnique.Add([int]$awake.UniqueCharId,$awake)}
    $awakeField.SetValue($null,$awakeningByUnique)
    # Original PvP callback 881 collects enabled PRIORITY skills separately
    # from the normal costume queue. Omitting this silently removes 12C1's
    # opening phase even though every ordinary action still matches Python.
    foreach($priorityDeck in @($raw.PvpBattleDeckInfo.AttackDeckInfo,$raw.PvpBattleMatching.EnemyDeckInfo)){
        $null=$nativeModule.ResolveMethod(0x06000881).Invoke($manager,[object[]]@(,$priorityDeck))
    }
    $null=$nativeModule.ResolveMethod(0x0600126A).Invoke($engine,@())
    # Machine mode has two independent display playdata objects. The original
    # outer auto-skill controller works on those objects; 1262/127F then copies
    # reservations into freshly rebuilt machine units. Never alias playdata:
    # otherwise reservations either overwrite themselves or SP is deducted twice.
    $null=$nativeModule.ResolveMethod(0x06001264).Invoke($engine,@($true))
    $playType=$nativeModule.ResolveMethod(0x06000FA6).DeclaringType
    $displayPlays=@{}
    foreach($team in @('red','blue')){
        $teamValue=@($nativeUnits|Where-Object team -eq $team)[0].teamValue
        $display=[Activator]::CreateInstance($playType,[object[]]@($teamValue))
        Set-NativeField $manager $(if($team -eq 'blue'){'s_55c705cb'}else{'s_2a79d903'}) $display
        $displayPlays[$team]=$display
    }
    $fieldBuffType=$nativeModule.ResolveField(0x04000573).FieldType
    Set-NativeTokenField 0x04000573 $manager ([Activator]::CreateInstance($fieldBuffType))
    foreach($team in @('red','blue')){
        $teamValue=@($nativeUnits|Where-Object team -eq $team)[0].teamValue
        $null=$nativeModule.ResolveMethod(0x06000737).Invoke($manager,@($teamValue,$false,$true))
    }
    # Invoke the exact unique-ID assignment helper and order used by original
    # initial-team setup 11E3. Only inputs are the just-constructed raw-PB units.
    $uniqueSet=[Collections.Generic.HashSet[int]]::new()
    $assignUnique=$nativeModule.ResolveMethod(0x060011CF)
    foreach($entry in @(@('red',$false),@('blue',$false),@('blue',$true),@('red',$true))){
        $unitsForTeam=$nativeModule.ResolveMethod(0x06000F99).Invoke($displayPlays[$entry[0]],@())
        $null=$assignUnique.Invoke($engine,@($unitsForTeam,[bool]$entry[1],$uniqueSet))
    }
    @{kind='Frozen pre-battle cache hydration for unchanged125C/1262/738/FA6/F0E/EBC/F0C';
      game_requests=0;settlement_inputs=0;seed=$inputData.seed;
      own_characters=$ownCharacters.Count;own_equipment=$equipmentById.Count;own_awakenings=$awakeningByUnique.Count;
      offense_deck_items=$raw.PvpBattleDeckInfo.AttackDeckItemInfo.Count;
      hydrated_static_fields=@('0400598F attack deck','04005998 attack equipment/potential overrides',
        '04005997 defense equipment/potential overrides','0401388B own characters',
        '040052E0 own equipment by inventory index','040052E2 own equipment by character',
        '04005084 own awakenings');
      hydrated_match_fields=@('04005974 enemy owner','0400597F enemy characters','04005980 enemy equipment',
        '04005981 enemy costumes','04005982 enemy deck','04005984 enemy awakenings');
      unchanged_original_configuration='126A derives PvP action/critical/cleanup order from mode';
      display_setup='Independent native ctor(Team) display plays;1264(true);737(red/blue);11CF original unique-ID order';
      display_unique_ids=$uniqueSet.Count;
      unity_host_boundary='m_CachedPtr=1 on injected manager prevents native null-check IO; never dereferenced';
      no_python_decisions_injected=$true} |
        ConvertTo-Json -Depth 5|Set-Content -LiteralPath (Join-Path $Base 'battle-ready-hydration.private.json') -Encoding utf8

    # This is an explicit offline host projection, not the client's UI event
    # replay. The machine roster stays authoritative. F06 reconstruction loses
    # last-action state and rebuilds equipment. Simply sharing units would let
    # display auto-reservations modify the authoritative machine roster. Note
    # D7E/D7F clear then copy, but 131A's D75/D7B getters make defensive copies;
    # those particular original self-copy calls are safe, not a clone defect.
    # Use original F13 MemberwiseClone for each unit, then isolate its complete
    # reachable managed state, preserving aliases and effect owner/creator
    # links across BOTH teams. Only engine/manager, immutable metadata and Unity
    # presentation objects remain explicit shared boundaries. No Python state,
    # action decision, HP, SP or random value is imported by this helper.
    if(-not ('OfflineNativeDisplayProjectionV1' -as [type])){
        Add-Type -TypeDefinition @'
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;

public sealed class OfflineNativeDisplayProjectionV1 {
    private sealed class RefComparer : IEqualityComparer<object> {
        public new bool Equals(object x, object y) { return Object.ReferenceEquals(x, y); }
        public int GetHashCode(object x) { return RuntimeHelpers.GetHashCode(x); }
    }
    private readonly object engine;
    private readonly object manager;
    private readonly MethodInfo unitClone;
    private readonly Type unitType;
    private readonly Dictionary<object,object> copies = new Dictionary<object,object>(new RefComparer());
    private readonly Dictionary<string,int> shared = new Dictionary<string,int>();
    private static readonly MethodInfo memberwise = typeof(object).GetMethod("MemberwiseClone", BindingFlags.Instance | BindingFlags.NonPublic);
    public int ClonedObjects { get { return copies.Count; } }
    public int ClonedUnits { get; private set; }
    public Dictionary<string,int> SharedBoundaries { get { return shared; } }

    public OfflineNativeDisplayProjectionV1(object engine, object manager, MethodInfo unitClone) {
        this.engine = engine; this.manager = manager; this.unitClone = unitClone;
        this.unitType = unitClone.DeclaringType;
    }
    private static FieldInfo[] Fields(Type t) {
        List<FieldInfo> result = new List<FieldInfo>();
        for(Type current=t; current!=null; current=current.BaseType)
            result.AddRange(current.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly));
        result.Sort(delegate(FieldInfo a, FieldInfo b) {
            int c=String.CompareOrdinal(a.DeclaringType.FullName,b.DeclaringType.FullName);
            return c!=0?c:a.MetadataToken.CompareTo(b.MetadataToken);
        });
        return result.ToArray();
    }
    private static bool Atomic(Type t) {
        return t.IsPrimitive || t.IsEnum || t==typeof(string) || t==typeof(decimal) ||
            t==typeof(DateTime) || t==typeof(DateTimeOffset) || t==typeof(TimeSpan) ||
            t==typeof(Guid) || t==typeof(IntPtr) || t==typeof(UIntPtr);
    }
    private string Boundary(object value) {
        Type t=value.GetType();
        if(Object.ReferenceEquals(value,engine)) return "authoritative-engine";
        if(Object.ReferenceEquals(value,manager)) return "external-manager";
        if(value is Type || value is MemberInfo || value is Assembly || value is Module)
            return "immutable-reflection";
        string ns=t.Namespace??"";
        if(ns.StartsWith("Proto.Design",StringComparison.Ordinal)) return "frozen-design-row";
        if(ns.StartsWith("Google.Protobuf.Reflection",StringComparison.Ordinal) ||
           t.FullName=="Google.Protobuf.ByteString") return "immutable-protobuf-metadata";
        for(Type current=t;current!=null;current=current.BaseType)
            if(current.FullName=="UnityEngine.Object") return "external-unity-presentation";
        return null;
    }
    private void RecordBoundary(string kind, Type t) {
        string key=kind+":"+t.FullName;
        int count;shared.TryGetValue(key,out count);shared[key]=count+1;
    }
    public object Clone(object value) {
        if(value==null) return null;
        Type t=value.GetType();
        if(Atomic(t)) return value;
        string boundary=Boundary(value);
        if(boundary!=null) { RecordBoundary(boundary,t);return value; }
        object existing;
        if(!t.IsValueType && copies.TryGetValue(value,out existing)) return existing;
        Delegate callback=value as Delegate;
        if(callback!=null) {
            Delegate combined=null;
            foreach(Delegate item in callback.GetInvocationList()) {
                object target=Clone(item.Target);
                Delegate next=item.Target==null?Delegate.CreateDelegate(t,item.Method,true):Delegate.CreateDelegate(t,target,item.Method,true);
                combined=Delegate.Combine(combined,next);
            }
            copies.Add(value,combined);return combined;
        }
        Array array=value as Array;
        if(array!=null) {
            Array clone=(Array)array.Clone();copies.Add(value,clone);
            if(array.Rank!=1 || array.GetLowerBound(0)!=0) throw new InvalidOperationException("Unsupported native projection array shape");
            if(!Atomic(t.GetElementType()))
                for(int i=0;i<array.Length;i++) clone.SetValue(Clone(array.GetValue(i)),i);
            return clone;
        }
        object result=unitType.IsAssignableFrom(t)?unitClone.Invoke(value,new object[0]):memberwise.Invoke(value,new object[0]);
        if(!t.IsValueType) copies.Add(value,result);
        if(unitType.IsAssignableFrom(t)) ClonedUnits++;
        foreach(FieldInfo field in Fields(t)) {
            object original=field.GetValue(value);
            object projected=Clone(original);
            if(!Object.ReferenceEquals(original,projected)) field.SetValue(result,projected);
        }
        return result;
    }
    public bool AllMutableCopiesAreIndependent() {
        foreach(KeyValuePair<object,object> pair in copies)
            if(Object.ReferenceEquals(pair.Key,pair.Value)) return false;
        return true;
    }
    public int VerifyClonedCollectionLookups() {
        int checks=0;
        // Raw dictionary/HashSet entries cache key hash codes. A native graph
        // keyed by reference identity would need a deliberate rehash rather
        // than a blind field copy. Fail closed if any cloned lookup changes.
        foreach(KeyValuePair<object,object> pair in copies) {
            IDictionary source=pair.Key as IDictionary;
            IDictionary target=pair.Value as IDictionary;
            if(source!=null && target!=null) {
                foreach(DictionaryEntry entry in source) {
                    if(!target.Contains(Clone(entry.Key))) throw new InvalidOperationException("Native projection dictionary key requires rehash: "+source.GetType().FullName);
                    checks++;
                }
                continue;
            }
            Type t=pair.Key.GetType();
            if(t.IsGenericType && t.GetGenericTypeDefinition()==typeof(HashSet<>)) {
                MethodInfo contains=t.GetMethod("Contains",new Type[]{t.GetGenericArguments()[0]});
                foreach(object item in (IEnumerable)pair.Key) {
                    if(!(bool)contains.Invoke(pair.Value,new object[]{Clone(item)}))
                        throw new InvalidOperationException("Native projection HashSet key requires rehash: "+t.FullName);
                    checks++;
                }
            }
        }
        return checks;
    }
    public string Fingerprint(object root) {
        using(MemoryStream memory=new MemoryStream())
        using(BinaryWriter writer=new BinaryWriter(memory,Encoding.UTF8,true)) {
            Dictionary<object,int> seen=new Dictionary<object,int>(new RefComparer());
            WriteState(writer,root,seen,true);
            writer.Flush();
            using(SHA256 sha=SHA256.Create()) {
                return BitConverter.ToString(sha.ComputeHash(memory.ToArray())).Replace("-","");
            }
        }
    }
    private void WriteState(BinaryWriter writer,object value,Dictionary<object,int> seen,bool root) {
        if(value==null) {writer.Write("null");return;}
        Type t=value.GetType();writer.Write(t.FullName??t.Name);
        if(Atomic(t)) {
            if(value is double) writer.Write(BitConverter.DoubleToInt64Bits((double)value));
            else if(value is float) writer.Write(BitConverter.GetBytes((float)value));
            else writer.Write(Convert.ToString(value,CultureInfo.InvariantCulture)??"");
            return;
        }
        int id;
        if(!t.IsValueType && seen.TryGetValue(value,out id)) {writer.Write("ref");writer.Write(id);return;}
        string boundary=Boundary(value);
        if(boundary!=null && !(root && Object.ReferenceEquals(value,engine))) {
            writer.Write("boundary");writer.Write(boundary);
            if(value is MemberInfo) writer.Write(((MemberInfo)value).ToString());
            return;
        }
        if(!t.IsValueType) {id=seen.Count;seen.Add(value,id);writer.Write("id");writer.Write(id);}
        Delegate callback=value as Delegate;
        if(callback!=null) {
            Delegate[] list=callback.GetInvocationList();writer.Write(list.Length);
            foreach(Delegate item in list) {
                writer.Write(item.Method.Module.ModuleVersionId.ToString());writer.Write(item.Method.MetadataToken);
                WriteState(writer,item.Target,seen,false);
            }
            return;
        }
        Array array=value as Array;
        if(array!=null) {
            writer.Write(array.Rank);foreach(int length in GetLengths(array)) writer.Write(length);
            foreach(object item in array) WriteState(writer,item,seen,false);
            return;
        }
        FieldInfo[] fields=Fields(t);writer.Write(fields.Length);
        foreach(FieldInfo field in fields) {
            writer.Write(field.DeclaringType.FullName);writer.Write(field.MetadataToken);
            WriteState(writer,field.GetValue(value),seen,false);
        }
    }
    private static int[] GetLengths(Array array) {
        int[] result=new int[array.Rank];for(int i=0;i<result.Length;i++)result[i]=array.GetLength(i);return result;
    }
}
'@
    }
    $projectDisplay={
        $projection=[OfflineNativeDisplayProjectionV1]::new($engine,$manager,$nativeModule.ResolveMethod(0x06000F13))
        $before=$projection.Fingerprint($engine)
        $sourcePlays=[object[]]@('red','blue'|ForEach-Object{
            $teamValue=@($nativeUnits|Where-Object team -eq $_)[0].teamValue
            $nativeModule.ResolveMethod(0x060011FA).Invoke($engine,@($teamValue))
        })
        $sourceFingerprint=$projection.Fingerprint($sourcePlays)
        $projectedPlays=$projection.Clone($sourcePlays)
        $projectedFingerprint=$projection.Fingerprint($projectedPlays)
        if($sourceFingerprint -ne $projectedFingerprint){throw 'Native display projection did not preserve the complete managed playdata graph'}
        if(-not $projection.AllMutableCopiesAreIndependent()){throw 'Native display projection retained a mutable source reference'}
        $collectionLookups=$projection.VerifyClonedCollectionLookups()
        $autoInputSnapshot={param($play)
            $rows=[Collections.Generic.List[object]]::new()
            foreach($unit in $nativeModule.ResolveMethod(0x06000F99).Invoke($play,@())){
                $charId=[int]$nativeModule.ResolveMethod(0x06000D28).Invoke($unit,@())
                if($charId -le 0){continue}
                $potentials=@{}
                foreach($entry in $nativeModule.ResolveMethod(0x06000D85).Invoke($unit,@()).GetEnumerator()){
                    $potentials[[string]$entry.Key]=@($entry.Value)
                }
                $disabledPotentials=@{}
                foreach($entry in $nativeModule.ResolveMethod(0x06000D87).Invoke($unit,@()).GetEnumerator()){
                    $disabledPotentials[[string]$entry.Key]=@($entry.Value)
                }
                $queue=$unit.GetType().GetField($aliases.s_7ca9c402,$flags).GetValue($unit)
                $rows.Add(@{character=$charId;identity=[long]$nativeModule.ResolveMethod(0x06000D24).Invoke($unit,@());
                    queue_index=[int]$nativeModule.ResolveMethod(0x06000ED3).Invoke($unit,@());
                    queue=@($queue|ForEach-Object{@{costume_inventory=[long]$_.CostumeInvenIndex;burst_level=[int]$_.BurstLevel}});
                    skill_level=[int]$nativeModule.ResolveMethod(0x06000D83).Invoke($unit,@());
                    potentials=$potentials;disabled_potentials=$disabledPotentials})
            }
            return $rows.ToArray()
        }
        $controllerInputAudit=[Collections.Generic.List[object]]::new()
        $controllerCursorAudit=[Collections.Generic.List[object]]::new()
        $spRows=[Collections.Generic.List[object]]::new()
        $teamIndex=0
        foreach($team in @('red','blue')){
            $projected=$projectedPlays[$teamIndex]
            $source=$sourcePlays[$teamIndex]
            $controllerInputAudit.Add(@{team=$team;machine_before=@(& $autoInputSnapshot $source);
                previous_display=@(& $autoInputSnapshot $displayPlays[$team])})
            # Original 1046/1118 advances ED3 only on the display unit. 131A
            # imports reservations but deliberately does not import that UI
            # cursor into the machine unit. Preserve the ORIGINAL controller's
            # previous cursor instead of rolling it back from machine state.
            $previousByIdentity=@{}
            foreach($previous in $nativeModule.ResolveMethod(0x06000F99).Invoke($displayPlays[$team],@())){
                $character=[int]$nativeModule.ResolveMethod(0x06000D28).Invoke($previous,@())
                if($character -le 0){continue}
                $unique=[int]$nativeModule.ResolveMethod(0x06000D22).Invoke($previous,@())
                $previousByIdentity["$unique/$character"]=$previous
            }
            foreach($unit in $nativeModule.ResolveMethod(0x06000F99).Invoke($projected,@())){
                $character=[int]$nativeModule.ResolveMethod(0x06000D28).Invoke($unit,@())
                if($character -le 0){continue}
                $unique=[int]$nativeModule.ResolveMethod(0x06000D22).Invoke($unit,@())
                $previous=$previousByIdentity["$unique/$character"]
                if($null -eq $previous){continue}
                $machineIndex=[int]$nativeModule.ResolveMethod(0x06000ED3).Invoke($unit,@())
                $controllerIndex=[int]$nativeModule.ResolveMethod(0x06000ED3).Invoke($previous,@())
                $null=$nativeModule.ResolveMethod(0x06000ED4).Invoke($unit,@($controllerIndex))
                $controllerCursorAudit.Add(@{team=$team;character=$character;unique=$unique;
                    machine_cursor=$machineIndex;preserved_native_display_cursor=$controllerIndex;
                    source='Previous native1046/1118 display controller; ED3 not imported by131A'})
            }
            $sp=@{}
            foreach($pair in @(@(0x06000F8D,0x06000F8E,'current'),@(0x06000F8F,0x06000F90,'reserved'),
                              @(0x06000F91,0x06000F92,'reserved_burst'),@(0x06000F93,0x06000F94,'last_burst'))){
                $value=$nativeModule.ResolveMethod([int]$pair[0]).Invoke($source,@())
                $null=$nativeModule.ResolveMethod([int]$pair[1]).Invoke($projected,@($value))
                $sp[$pair[2]]=$value
            }
            $spRows.Add(@{team=$team;values=$sp})
            $fieldToken=if($team -eq 'red'){0x04000571}else{0x04000572}
            $nativeModule.ResolveField($fieldToken).SetValue($manager,$projected)
            $displayPlays[$team]=$projected
            $teamIndex++
        }
        $after=$projection.Fingerprint($engine)
        if($before -ne $after){throw 'Native display projection mutated authoritative engine state'}
        return [pscustomobject]@{kind='Offline native battle-state projection with retained native display cursor, not client UI replay';
            authoritative_engine_before=$before;authoritative_engine_after=$after;engine_unchanged=$true;
            source_graph=$sourceFingerprint;display_graph=$projectedFingerprint;complete_graph_equal=$true;
            complete_graph_equal_scope='Exact full managed graph before restoring native display-only ED3 cursor; post-cursor fingerprint is separate';
            independent_mutable_objects=$projection.ClonedObjects;cloned_units=$projection.ClonedUnits;
            all_mutable_copies_independent=$true;shared_boundaries=$projection.SharedBoundaries;
            cloned_collection_lookup_checks=$collectionLookups;
            sp_source='Original engine playdata F8D/F8F/F91/F93, copied using F8E/F90/F92/F94';sp=$spRows.ToArray();
            auto_inputs_before_projection=$controllerInputAudit.ToArray();
            controller_only_cursor_preserved=$controllerCursorAudit.ToArray();
            display_graph_after_controller_state=$projection.Fingerprint($projectedPlays);
            game_requests=0;python_decisions_injected=$false;settlement_inputs=0}
    }.GetNewClosure()
    $fingerprintEngine={
        $projection=[OfflineNativeDisplayProjectionV1]::new($engine,$manager,$nativeModule.ResolveMethod(0x06000F13))
        return $projection.Fingerprint($engine)
    }.GetNewClosure()
}
if($PassThru){
    return [pscustomobject]@{assembly=$assembly;engine=$engine;manager=$manager;units=$nativeUnits.ToArray();aliases=$aliases;
        inputData=$inputData;sourceIndex=$index;summary=$summary;oraclePath=(Resolve-Path -LiteralPath $OraclePath).Path;
        displayPlays=$displayPlays;projectDisplay=$projectDisplay;fingerprintEngine=$fingerprintEngine}
}
