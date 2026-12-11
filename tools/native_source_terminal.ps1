# Observe the original red-effect completion boundary without changing battle
# arithmetic, death/revival handlers, control flow, or the source End builder.
function Add-OfflineSourceTerminalObserver($Module) {
    $op=[dnlib.DotNet.Emit.OpCodes]
    $method=$Module.ResolveToken([uint32]0x060011EF)
    if($method.MethodSig.RetType.FullName -ne 'System.Void' -or $method.MethodSig.Params.Count -ne 1){throw 'Original red-effect source signature changed'}
    if($method.DeclaringType.Fields.Name -contains 'OfflineSourceTerminalObserver'){throw 'Duplicate source terminal observer'}
    $instructions=@($method.Body.Instructions)
    $first=@($instructions|Where-Object{$_.Offset -eq 0x0017})
    $second=@($instructions|Where-Object{$_.Offset -eq 0x002F})
    $boundary=@($instructions|Where-Object{$_.Offset -eq 0x0034})
    $result=@($instructions|Where-Object{$_.Offset -eq 0x003A})
    if($first.Count -ne 1 -or $second.Count -ne 1 -or $boundary.Count -ne 1 -or $result.Count -ne 1 -or
       $first[0].Operand.MDToken.Raw -ne 0x2B00001E -or $second[0].Operand.MDToken.Raw -ne 0x2B00001E -or
       $boundary[0].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Ldarg_0 -or $result[0].Operand.MDToken.Raw -ne 0x06000CB4 -or
       -not @($instructions|Where-Object{$_.Offset -eq 0x000C -and $_.Operand.MDToken.Raw -eq 0x06001279}).Count -or
       -not @($instructions|Where-Object{$_.Offset -eq 0x0024 -and $_.Operand.MDToken.Raw -eq 0x0600127A}).Count){throw 'Original two-pass red-effect completion boundary changed'}
    $signature=[dnlib.DotNet.GenericInstSig]::new(
        [dnlib.DotNet.ClassSig]::new($Module.CorLibTypes.GetTypeRef('System','Action`2')),
        [dnlib.DotNet.TypeSig[]]@($Module.CorLibTypes.Object,$Module.CorLibTypes.Int32))
    $observer=[dnlib.DotNet.FieldDefUser]::new('OfflineSourceTerminalObserver',[dnlib.DotNet.FieldSig]::new($signature),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $method.DeclaringType.Fields.Add($observer)
    $invoke=[dnlib.DotNet.MemberRefUser]::new($Module,'Invoke',
        [dnlib.DotNet.MethodSig]::CreateInstance($Module.CorLibTypes.Void,[dnlib.DotNet.GenericVar]::new(0),[dnlib.DotNet.GenericVar]::new(1)),
        [dnlib.DotNet.TypeSpecUser]::new($signature))
    # Keep the original instruction object as the target of the TT_BLUE jump.
    # The callback receives the original argument and rejects that skipped-red
    # path; only the complete TT_NONE end-turn path can produce a witness.
    $at=$method.Body.Instructions.IndexOf($boundary[0])+1
    $boundary[0].OpCode=$op::Nop
    $dispatch=[dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_0)
    $resume=[dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_0)
    $prefix=@([dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$observer),[dnlib.DotNet.Emit.Instruction]::Create($op::Dup),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Brtrue,$dispatch),[dnlib.DotNet.Emit.Instruction]::Create($op::Pop),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Br,$resume),$dispatch,[dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_1),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Conv_I4),[dnlib.DotNet.Emit.Instruction]::Create($op::Callvirt,$invoke),$resume)
    for($i=$prefix.Count-1;$i -ge 0;$i--){$method.Body.Instructions.Insert($at,$prefix[$i])}
    $method.Body.KeepOldMaxStack=$false
    return @{schema=1;contract='original_11EF_red_complete_isolated_AB9_v1';observer='0x060011EF@0x0034';
        source_check='0x06000AB9 unchanged';source_mode=17;original_red_passes=@('0x06001279','0x0600127A');
        runtime_sha256=(Get-FileHash -LiteralPath "$PSScriptRoot/native_source_terminal.cs" -Algorithm SHA256).Hash.ToLowerInvariant();
        build_sha256=(Get-FileHash -LiteralPath "$PSScriptRoot/native_source_terminal.ps1" -Algorithm SHA256).Hash.ToLowerInvariant();
        projection_sha256=(Get-FileHash -LiteralPath "$PSScriptRoot/native_display_projection.cs" -Algorithm SHA256).Hash.ToLowerInvariant()}
}
