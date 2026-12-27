$ErrorActionPreference='Stop'
$src=$PSScriptRoot
$out=Join-Path $src 'build'
[void](New-Item -ItemType Directory -Path $out -Force)
Push-Location $out
try {
 $csc="$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
 & $csc /nologo /optimize+ /target:winexe /out:WenKaiLite.exe "$src\Lite.cs" /r:System.Windows.Forms.dll /r:System.Drawing.dll
 if($LASTEXITCODE){throw 'strip compile'}
 foreach($name in 'RecoveryTests','LiteWindowTests','LiteSim','DiskWorkerTests'){
  & $csc /nologo /optimize+ /target:exe "/main:$name" "/out:$name.exe" "$src\Lite.cs" "$src\$name.cs" /r:System.Windows.Forms.dll /r:System.Drawing.dll
  if($LASTEXITCODE){throw "$name compile"}
  & ".\$name.exe"
  if($LASTEXITCODE){throw "$name failed"}
 }
 & "$src\SwitchTests.ps1"
 & "$src\Guard.ps1" -Test
 Get-FileHash .\WenKaiLite.exe,"$src\Lite.cs"|Select-Object -ExpandProperty Hash
}finally{Pop-Location}
