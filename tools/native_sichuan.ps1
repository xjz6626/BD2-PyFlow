param([string]$OraclePath='local-validation/2026-11-17/event-combat/native/pve-rounds.dll')
$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
[Threading.Thread]::CurrentThread.CurrentCulture=[Globalization.CultureInfo]::InvariantCulture
$managed='E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed'
# Audit the entire Sichuan model/factory cluster against the installed source.
# The shared host's unrelated battle IO patches must never alter these rules.
Add-Type -LiteralPath 'D:\dnSpy-net-win64\bin\dnlib.dll'
$original=[dnlib.DotNet.ModuleDefMD]::Load((Join-Path $managed 'Assembly-CSharp.dll'))
$hostModule=[dnlib.DotNet.ModuleDefMD]::Load((Resolve-Path -LiteralPath $OraclePath).Path)
$preserved=0
try {
 for($token=0x0200390A;$token -le 0x02003948;$token++){
  foreach($method in $original.ResolveToken([uint32]$token).Methods){
   if(-not $method.HasBody){continue}
   $candidate=$hostModule.ResolveToken([uint32]$method.MDToken.Raw)
   if($candidate.FullName -cne $method.FullName -or
      (($method.Body.Instructions|ForEach-Object{$_.ToString()}) -join "`n") -cne
      (($candidate.Body.Instructions|ForEach-Object{$_.ToString()}) -join "`n")){
       throw ('Sichuan original IL changed: '+$method.MDToken)
   }
   $preserved++
  }
 }
}finally{$original.Dispose();$hostModule.Dispose()}
Add-Type -TypeDefinition @'
using System;using System.IO;using System.Reflection;
public static class SichuanResolver {
 public static string DirectoryPath;
 public static void Register(){AppDomain.CurrentDomain.AssemblyResolve+=Resolve;}
 static Assembly Resolve(object sender,ResolveEventArgs e){
  var n=new AssemblyName(e.Name).Name;
  if(n.IndexOfAny(Path.GetInvalidFileNameChars())>=0||n.StartsWith("System.")||n.StartsWith("Microsoft."))return null;
  var p=Path.Combine(DirectoryPath,n+".dll");return File.Exists(p)?Assembly.LoadFrom(p):null;
 }
}
'@
[SichuanResolver]::DirectoryPath=$managed;[SichuanResolver]::Register()
$assembly=[Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $OraclePath).Path)
$module=$assembly.ManifestModule
$flags=[Reflection.BindingFlags]'Public,NonPublic,Static,Instance'
function Invoke-Rule([int]$token,$target,[object[]]$arguments=@()) {
 try {return ,$module.ResolveMethod($token).Invoke($target,$arguments)}
 catch {throw $_.Exception.GetBaseException()}
}
function Send-State($value){[Console]::WriteLine(($value|ConvertTo-Json -Depth 15 -Compress));[Console]::Out.Flush()}
try {
 $inputData=[Console]::ReadLine()|ConvertFrom-Json
 if($inputData.width -lt 4 -or $inputData.height -lt 4 -or $inputData.blocks.Count -ne $inputData.width*$inputData.height){throw 'Invalid native board geometry'}
 $paramType=$module.ResolveType(0x0200390A)
 $creation=[Activator]::CreateInstance($paramType,[object[]]@($false))
 $module.ResolveField(0x040118D3).SetValue($creation,[int]$inputData.stage)
 $module.ResolveField(0x040118D4).SetValue($creation,[int]$inputData.width)
 $module.ResolveField(0x040118D5).SetValue($creation,[int]$inputData.height)
 $blockList=$module.ResolveField(0x040118D7).GetValue($creation)
 $blockType=$blockList.GetType().GenericTypeArguments[0]
 foreach($id in $inputData.blocks){$blockList.Add([Enum]::ToObject($blockType,[int]$id))}
 foreach($entry in @(@{token=0x040118D8;rows=$inputData.types},@{token=0x040118D9;rows=$inputData.limits})){
  $list=$module.ResolveField([int]$entry.token).GetValue($creation)
  foreach($row in $entry.rows){$list.Add($module.ResolveMethod(0x06015D87).Invoke([object[]]@([int]$row.group,[int]$row.count)))}
 }
 $board=[Activator]::CreateInstance($module.ResolveType(0x02003912))
 # Only the table-IO boundary uses fallback while constructing. Immediately
 # install the exact current design values through their native setters.
 [void](Invoke-Rule 0x06015D8A $null @($false))
 $solved=$false
 for($attempt=0;$attempt -lt 64;$attempt++){
  [void](Invoke-Rule 0x06015DBF $board @($creation))
  [void](Invoke-Rule 0x06015D90 $board @([single]$inputData.combo))
  [void](Invoke-Rule 0x06015D92 $board @([single]$inputData.timer_bonus))
  if(@($inputData.blocks|Where-Object{$_ -eq 1}).Count){[void](Invoke-Rule 0x06015DC2 $board)}
  $counts=Invoke-Rule 0x06015DE6 $board
  $pairs=Invoke-Rule 0x06015DEE $board
  if($pairs.Count*2 -eq @($inputData.blocks|Where-Object{$_ -ne 0}).Count){$solved=$true;break}
 }
 if(-not $solved){throw 'Native solver did not clear every tile before Start'}
 $actions=@($pairs|ForEach-Object{
  $first=$_.Item1;$second=$_.Item2
  $a=Invoke-Rule 0x06015DCE $board @($first)
  $b=Invoke-Rule 0x06015DCE $board @($second)
  ,@([int]$a,[int]$b)
 })
 Send-State @{phase='ready';actions=$actions;blocks=@($counts|ForEach-Object{@{id=$_.Id;count=$_.Count}});rules='original-client-sichuan';preserved_methods=$preserved}
 $command=[Console]::ReadLine()|ConvertFrom-Json
 if($command.action -ne 'play'){throw 'Start was not confirmed'}
 [void](Invoke-Rule 0x06015DC5 $board @([int]$inputData.clear_time,[single]0))
 $watch=[Diagnostics.Stopwatch]::StartNew()
 for($i=0;$i -lt $actions.Count;$i++) {
  if($i -gt 0){Start-Sleep -Milliseconds ([int](1000*$inputData.combo)+200)}
  $pair=$actions[$i]
  foreach($index in $pair){
   $elapsed=[single]$watch.Elapsed.TotalSeconds
   if($elapsed -ge $inputData.clear_time){throw 'Native board timed out'}
   [void](Invoke-Rule 0x06015DC9 $board @($elapsed))
   $point=[ValueTuple[single,single]]::new([single](($index%$inputData.width)*64+32),[single]([Math]::Floor($index/$inputData.width)*64+32))
   [void](Invoke-Rule 0x06015DD5 $board @([int]$index,$true,$point))
   Start-Sleep -Milliseconds 100
  }
  $turns=Invoke-Rule 0x06015DE7 $board
  if($turns.Count -ne $i+1){throw 'Native touch record count diverged'}
  Send-State @{phase='turn';completed=$i+1;total=$actions.Count;elapsed=$watch.Elapsed.TotalSeconds}
 }
 $clear=Invoke-Rule 0x06015DD8 $board
 if(-not $clear){throw 'Native board did not report clear'}
 # DC9 received the exact monotonic time before the final native Touch. The
 # client freezes that model elapsed value when the board reports clear.
 $score=[int][Math]::Floor($elapsed*100)
 $turns=Invoke-Rule 0x06015DE7 $board
 Send-State @{phase='complete';cleared=$true;score=$score;turns=@($turns|ForEach-Object{@{turn=$_.Turn;id=@($_.Id);magic_value=$_.MagicValue}})}
}catch{
 Send-State @{phase='error';error=$_.Exception.GetBaseException().Message}
 exit 1
}
