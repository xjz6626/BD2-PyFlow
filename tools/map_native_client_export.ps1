param([Parameter(Mandatory)][string]$Assembly,[Parameter(Mandatory)][string]$Output)
$ErrorActionPreference='Stop'
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
Add-Type -LiteralPath "$PSScriptRoot/map_native_client_export.cs" -ReferencedAssemblies (@('D:\dnSpy-net-win64\bin\dnlib.dll')+@(Get-ChildItem "$PSHOME/ref/*.dll" | ForEach-Object FullName)) -CompilerOptions '/nowarn:1701'
[NativeClientStructureExport]::Run((Resolve-Path $Assembly).Path,[IO.Path]::GetFullPath($Output))
