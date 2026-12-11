[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Assembly,
    [Parameter(Mandatory=$true)][string]$Output,
    [Parameter(Mandatory=$true)][string]$Dnlib
)
# Metadata only. Never load/execute the game's managed assembly or contact a server.
$ErrorActionPreference = 'Stop'
Add-Type -LiteralPath $Dnlib
$module = [dnlib.DotNet.ModuleDefMD]::Load($Assembly)
try {
    $descriptors = [Collections.Generic.List[object]]::new()
    $seeds = [Collections.Generic.List[string]]::new()
    $salts = [Collections.Generic.List[string]]::new()
    $naming = [Collections.Generic.List[object]]::new()
    foreach ($type in $module.GetTypes()) {
        if ($type.FullName -like 'Proto.*Reflection') {
            $init = $type.FindStaticConstructor()
            if (-not $init -or -not $init.HasBody) { continue }
            $parts = [Collections.Generic.List[string]]::new()
            $found = $false
            foreach ($instruction in $init.Body.Instructions) {
                if ($instruction.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Ldstr) {
                    $parts.Add([string]$instruction.Operand)
                }
                if ($instruction.Operand -is [dnlib.DotNet.IMethod] -and
                    $instruction.Operand.FullName -like '*System.Convert::FromBase64String*') {
                    $found = $true
                    break
                }
            }
            if ($found) { $descriptors.Add(@{type=$type.FullName;data=($parts -join '')}) }
            continue
        }
        if ($type.FullName -like 'Proto.*') { continue }
        $shaMethods = @($type.Methods | Where-Object {
            $_.HasBody -and @($_.Body.Instructions | Where-Object {
                $_.Operand -is [dnlib.DotNet.IMethod] -and
                $_.Operand.FullName -like '*SHA1CryptoServiceProvider::.ctor*'
            }).Count -gt 0
        })
        foreach ($method in $type.Methods) {
            if (-not $method.HasBody) { continue }
            $calls = @($method.Body.Instructions | Where-Object {
                $_.Operand -is [dnlib.DotNet.IMethod]
            } | ForEach-Object { $_.Operand.FullName })
            if ($method.IsGetter -and @($shaMethods | Where-Object { $calls -contains $_.FullName }).Count -gt 0) {
                $strings = @($method.Body.Instructions | Where-Object {
                    $_.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Ldstr
                } | ForEach-Object { [string]$_.Operand })
                if ($strings.Count -eq 1) { $seeds.Add($strings[0]) }
            }
            if ($shaMethods.Count -gt 0 -and ($calls -match 'System.String::Format\(')) {
                $formats = @($method.Body.Instructions | Where-Object {
                    $_.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Ldstr -and
                    [string]$_.Operand -match '\{0\}.*\{1\}'
                } | ForEach-Object { [string]$_.Operand })
                $fields = @($method.Body.Instructions | Where-Object {
                    $_.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Ldsfld
                } | ForEach-Object { $_.Operand.FullName })
                $init = $type.FindStaticConstructor()
                if ($formats.Count -eq 1 -and $fields.Count -eq 1 -and $init -and $init.HasBody) {
                    $ins = $init.Body.Instructions
                    for ($i=1; $i -lt $ins.Count; $i++) {
                        if ($ins[$i].OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Stsfld -and
                            $ins[$i].Operand.FullName -eq $fields[0] -and $ins[$i-1].IsLdcI4()) {
                            $naming.Add(@{format=$formats[0];version=$ins[$i-1].GetLdcI4Value()})
                        }
                    }
                }
            }
            if (($calls -match '::set_Padding\(') -and ($calls -match 'System.Buffer::BlockCopy\(')) {
                $lastString = $null
                foreach ($instruction in $method.Body.Instructions) {
                    if ($instruction.OpCode.Code -eq [dnlib.DotNet.Emit.Code]::Ldstr) {
                        $lastString = [string]$instruction.Operand
                    }
                    if ($instruction.Operand -is [dnlib.DotNet.IMethod] -and
                        $instruction.Operand.FullName -like '*System.Text.Encoding::GetBytes(System.String)*' -and
                        $lastString -and $lastString.Length -ge 16) { $salts.Add($lastString) }
                }
            }
        }
    }
    $result = @{schema=1;assembly_sha256=(Get-FileHash -LiteralPath $Assembly -Algorithm SHA256).Hash.ToLower();
        descriptors=$descriptors.ToArray();cipher_seeds=@($seeds | Select-Object -Unique);
        cipher_salts=@($salts | Select-Object -Unique);database_naming=$naming.ToArray()}
    # Contains local static design-cipher material, never return this JSON to a browser/log.
    $result | ConvertTo-Json -Depth 5 -Compress | Set-Content -LiteralPath $Output -Encoding utf8
    Write-Output "Extracted $($descriptors.Count) descriptor records from local metadata."
} finally { $module.Dispose() }
