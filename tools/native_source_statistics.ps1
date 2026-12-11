# Build-only observer at the already isolated presentation007FC boundary.
# Every combat/statistics receiver instruction, including EC1, remains original.
function Add-OfflineSourceStatisticsObserver($Module) {
    $op=[dnlib.DotNet.Emit.OpCodes]
    $method=$Module.ResolveToken([uint32]0x060007FC);$manager=$method.DeclaringType
    if($manager.Fields.Name -contains 'OfflineReceiverObserver'){throw 'Duplicate source-statistics observer'}
    $body=$method.Body
    if($method.MethodSig.RetType.FullName -ne 'System.Void' -or $method.MethodSig.Params.Count -ne 2 -or
       $body.Instructions.Count -ne 7 -or $body.Instructions[0].Operand.Name -ne 'OfflineDisplayCalls' -or
       $body.Instructions[3].Operand.Name -ne 'OfflineDisplayCalls' -or
       $body.Instructions[5].Operand.Name -ne 'OfflineDisplayPayload' -or
       $body.Instructions[6].OpCode.Code -ne [dnlib.DotNet.Emit.Code]::Ret){throw 'Original managed presentation capture shape changed'}
    $sig=[dnlib.DotNet.GenericInstSig]::new([dnlib.DotNet.ClassSig]::new($Module.CorLibTypes.GetTypeRef('System','Action`2')),[dnlib.DotNet.TypeSig[]]@($Module.CorLibTypes.Object,$Module.CorLibTypes.Object))
    $observer=[dnlib.DotNet.FieldDefUser]::new('OfflineReceiverObserver',[dnlib.DotNet.FieldSig]::new($sig),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $skip=[dnlib.DotNet.FieldDefUser]::new('OfflineReceiverSkipCapture',[dnlib.DotNet.FieldSig]::new($Module.CorLibTypes.Boolean),[dnlib.DotNet.FieldAttributes]'Public,Static')
    $manager.Fields.Add($observer);$manager.Fields.Add($skip)
    $invoke=[dnlib.DotNet.MemberRefUser]::new($Module,'Invoke',[dnlib.DotNet.MethodSig]::CreateInstance($Module.CorLibTypes.Void,[dnlib.DotNet.GenericVar]::new(0),[dnlib.DotNet.GenericVar]::new(1)),[dnlib.DotNet.TypeSpecUser]::new($sig))
    $ret=$body.Instructions[6]
    $body.Instructions.Insert(0,[dnlib.DotNet.Emit.Instruction]::Create($op::Brtrue,$ret))
    $body.Instructions.Insert(0,[dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$skip))
    $dispatch=[dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_1)
    foreach($ins in @([dnlib.DotNet.Emit.Instruction]::Create($op::Ldsfld,$observer),[dnlib.DotNet.Emit.Instruction]::Create($op::Dup),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Brtrue,$dispatch),[dnlib.DotNet.Emit.Instruction]::Create($op::Pop),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Ret),$dispatch,[dnlib.DotNet.Emit.Instruction]::Create($op::Ldarg_2),
        [dnlib.DotNet.Emit.Instruction]::Create($op::Box,$method.MethodSig.Params[1].TypeDefOrRef),[dnlib.DotNet.Emit.Instruction]::Create($op::Callvirt,$invoke))){
        $body.Instructions.Insert($body.Instructions.Count-1,$ins)
    }
    return @{schema=1;contract='original_EC1_isolated_CB7_confirmed_1287_v1';observer='0x060007FC';
        source_receiver='0x06000EC1 unchanged';source_import='0x06001287 unchanged';
        runtime_sha256=(Get-FileHash -LiteralPath "$PSScriptRoot/native_source_statistics.cs" -Algorithm SHA256).Hash.ToLowerInvariant();
        build_sha256=(Get-FileHash -LiteralPath "$PSScriptRoot/native_source_statistics.ps1" -Algorithm SHA256).Hash.ToLowerInvariant();
        projection_sha256=(Get-FileHash -LiteralPath "$PSScriptRoot/native_display_projection.cs" -Algorithm SHA256).Hash.ToLowerInvariant()}
}
