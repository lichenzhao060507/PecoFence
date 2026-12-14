param([string]$OutputPath = "$PSScriptRoot\clip-history.exe")
$ErrorActionPreference = 'Stop'
$net = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319"
$metadata = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\UnionMetadata\*\Windows.winmd" |
    Where-Object { $_.Directory.Name -like "10.*" } | Sort-Object FullName -Descending | Select-Object -First 1
if (!$metadata) { throw 'Windows 10 or 11 SDK required' }
$refs = 'System.Runtime','System.IO','System.Runtime.InteropServices.WindowsRuntime','System.Runtime.WindowsRuntime','System.Threading.Tasks','System.Drawing','System.Web.Extensions'
$argsList = foreach ($name in $refs) { "/r:$net\$name.dll" }
& "$net\csc.exe" /nologo /codepage:65001 /optimize+ "/out:$OutputPath" @argsList "/r:$($metadata.FullName)" "$PSScriptRoot\clip-history.cs"
if ($LASTEXITCODE) { throw 'Clipboard helper build failed' }
