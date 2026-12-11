param([string]$Output = 'local-validation/2026-11-15/battle-engine/math-oracle.dll')
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$source = 'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll'
$module = [dnlib.DotNet.ModuleDefMD]::Load($source)
$type = $module.ResolveToken([uint32]0x06019C31).DeclaringType
$ctor = $type.FindStaticConstructor()
# Keep the client's two decimal-array initializers byte-for-byte. Only unrelated
# Unity persistent-path/logging initialization is omitted in this offline copy.
$keep = @($ctor.Body.Instructions | Where-Object {$_.Offset -ge 0x002A -and $_.Offset -le 0x0140})
$body = [dnlib.DotNet.Emit.CilBody]::new()
foreach ($instruction in $keep) { $body.Instructions.Add($instruction) }
$body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
$ctor.Body = $body
# The base-attribute overload takes explicit protobuf rows and never consults
# its static table accessor. Omit that unrelated database accessor initializer.
$baseType = $module.ResolveToken([uint32]0x06002F8B).DeclaringType
$baseCtor = $baseType.FindStaticConstructor()
if ($null -ne $baseCtor) {
    $baseCtor.Body = [dnlib.DotNet.Emit.CilBody]::new()
    $baseCtor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
}
# Expose the original equipment option formula with an explicit table row.
# Its only database lookup is replaced by loading a final argument. All
# arithmetic, rank selection and truncation instructions stay unchanged.
$originalOption = $module.ResolveToken([uint32]0x060031F0)
$signature = $originalOption.MethodSig.Clone()
$option = [dnlib.DotNet.MethodDefUser]::new('OfflineEquipmentOption', $signature)
$option.Attributes = [dnlib.DotNet.MethodAttributes]::Public -bor [dnlib.DotNet.MethodAttributes]::Static
$option.Body = [dnlib.DotNet.Emit.CilBody]::new()
$instructions = [Collections.Generic.Dictionary[object,object]]::new()
foreach ($local in $originalOption.Body.Variables) {
    $option.Body.Variables.Add([dnlib.DotNet.Emit.Local]::new($local.Type))
}
foreach ($instruction in $originalOption.Body.Instructions) {
    $copy = [dnlib.DotNet.Emit.Instruction]::new($instruction.OpCode, $instruction.Operand)
    $instructions.Add($instruction, $copy)
    $option.Body.Instructions.Add($copy)
}
foreach ($instruction in $option.Body.Instructions) {
    if ($instruction.Operand -is [dnlib.DotNet.Emit.Local]) {
        $instruction.Operand = $option.Body.Variables[$instruction.Operand.Index]
    } elseif ($instruction.Operand -is [dnlib.DotNet.Parameter]) {
        $instruction.Operand = $option.Parameters[$instruction.Operand.Index]
    } elseif ($instruction.Operand -is [dnlib.DotNet.Emit.Instruction]) {
        $instruction.Operand = $instructions[$instruction.Operand]
    }
}
$option.Body.InitLocals = $originalOption.Body.InitLocals
$originalOption.DeclaringType.Methods.Add($option)
$lookup = @($option.Body.Instructions | Where-Object {
    $_.Operand -is [dnlib.DotNet.IMethod] -and
    $_.Operand.MethodSig.RetType.FullName -eq 'Proto.Design.common.EquipmentOptionTable' -and
    $_.Operand.MethodSig.Params.Count -eq 2
})
if ($lookup.Count -ne 1) { throw 'Unexpected equipment option IL shape' }
$rowType = $lookup[0].Operand.MethodSig.RetType
$option.MethodSig.Params.Add($rowType)
$option.Parameters.UpdateParameterTypes()
$at = $option.Body.Instructions.IndexOf($lookup[0])
$option.Body.Instructions.Insert($at,[dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Pop))
$option.Body.Instructions.Insert($at+1,[dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Pop))
$lookup[0].OpCode = [dnlib.DotNet.Emit.OpCodes]::Ldarg_S
$lookup[0].Operand = $option.Parameters[5]
$optionCtor = $option.DeclaringType.FindStaticConstructor()
if ($null -ne $optionCtor) {
    $optionCtor.Body = [dnlib.DotNet.Emit.CilBody]::new()
    $optionCtor.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
}
$module.Assembly.Name = 'BD2OfflineMathOracle'
$options = [dnlib.DotNet.Writer.ModuleWriterOptions]::new($module)
$options.MetadataOptions.Flags = [dnlib.DotNet.Writer.MetadataFlags]::PreserveAll
$module.Write($Output, $options)
Write-Output 'Wrote isolated offline oracle copy; installed client untouched'
