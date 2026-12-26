param([switch]$Test,[datetime]$ReplayAt)
$ErrorActionPreference='Stop'
function Stage($count){if($count -ge 3){return 2};if($count -ge 2){return 1};return 0}
function Write-GuardLog($path,$line){
 try{Add-Content -LiteralPath $path -Value $line -Encoding UTF8 -ErrorAction Stop}
 catch{Write-Verbose "Guard log unavailable: $($_.Exception.Message)"}
}
function Pause-Mod($file,$backup){
 if(![IO.File]::Exists($file)){throw 'missing module configuration'}
 $raw=[IO.File]::ReadAllText($file)
 if($raw -match '(?m)^Disabled=1\r?$'){return 'already-disabled'}
 if($raw -notmatch '(?m)^Disabled=0\r?$'){throw 'unrecognized module configuration'}
 $updated=$raw -replace '(?m)^Disabled=0(?=\r?$)','Disabled=1'
 $updated=$updated -replace '(?m)^SettingsChangeTime=\d+(?=\r?$)',('SettingsChangeTime='+[DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
 $temp=$file+'.guard-'+[guid]::NewGuid().ToString('N')
 try{
  [IO.File]::WriteAllText($temp,$updated,[Text.Encoding]::Unicode)
  if([IO.File]::ReadAllText($file) -cne $raw){throw 'configuration changed during isolation'}
  [IO.File]::Replace($temp,$file,$backup)
  if(![IO.File]::Exists($backup) -or [IO.File]::ReadAllText($file) -cne $updated){throw 'isolation verification failed'}
  return 'disabled'
 }finally{if([IO.File]::Exists($temp)){[IO.File]::Delete($temp)}}
}
function Recent($events,$now,$since){
 $valid=@($events|Where-Object {$_.TimeCreated -ge $since -and $_.TimeCreated -le $now -and $_.Name -ieq 'explorer.exe' -and $_.Path -ieq "$env:windir\explorer.exe"}|Sort-Object TimeCreated -Descending)
 if(!$valid.Count -or $valid[0].TimeCreated -lt $now.AddSeconds(-120)){return 0}
 $cutoff=$valid[0].TimeCreated.AddSeconds(-120)
 @($valid|Where-Object {$_.TimeCreated -ge $cutoff}|Select-Object -ExpandProperty RecordId -Unique).Count
}
function Read-Fields($record){
 $fields=@{}
 foreach($v in ([xml]$record.ToXml()).Event.EventData.Data){$fields[$v.Name]=$v.'#text'}
 return $fields
}
function Confirm-Repeat($ids,$reports){
 # 24 and 26 Dec dumps share the same XAML failure path despite different WER buckets.
 $known=@('57337958746aa4c2d974320dd92886ac','a418ae2ad2b7708295f4fff045d76d7c')
 $matched=@{}
 foreach($r in $reports){
  if($r.ReportId -in $ids -and $r.EventName -eq 'APPCRASH' -and $r.P1 -eq 'explorer.exe' -and $r.P7 -eq '80070057' -and $r.HashedBucket -in $known){
   $matched[$r.ReportId]=1
  }
 }
 return ($matched.Count -ge 2 -and $matched.ContainsKey($ids[0]))
}
function Get-Isolation($stage,$repeat){
 if($stage -ge 1){'local@wenkai-power-clock'}
 if($stage -ge 1 -or $repeat){'windows-11-taskbar-styler'}
 if($stage -ge 2){'taskbar-icon-size'}
}
function Find-Candidates($events,$since){
 $shell=@($events|Where-Object {$_.TimeCreated -ge $since -and $_.Name -ieq 'explorer.exe' -and $_.Path -ieq "$env:windir\explorer.exe"}|Sort-Object TimeCreated -Descending)
 if(!$shell.Count){return}
 $first=$shell[0]
 if(!$first.Xaml -or !$first.Report){return}
 $shell|Where-Object {$_.Xaml -and $_.Report -and $_.TimeCreated -ge $first.TimeCreated.AddMinutes(-15)}|Select-Object -ExpandProperty Report -Unique
}
if($Test){
 $now=Get-Date
 $boundary=@(5,123,126|ForEach-Object {[pscustomobject]@{TimeCreated=$now.AddSeconds(-$_);Name='Explorer.EXE';Path="$env:windir\Explorer.EXE";RecordId=$_}})
 if((Recent $boundary $now $now.AddMinutes(-5)) -ne 2 -or (Recent $boundary $now.AddMinutes(3) $now.AddMinutes(-5)) -ne 0){throw 'delayed task boundary failed'}
 $ev=@(1,2,3,4|ForEach-Object {[pscustomobject]@{TimeCreated=$now.AddSeconds(-$_*31);Name='Explorer.EXE';Path="$env:windir\Explorer.EXE";RecordId=$_}})
 if((Stage (Recent $ev $now $now.AddMinutes(-3))) -ne 2 -or (Stage (Recent $ev $now $now.AddSeconds(-80))) -ne 1 -or (Stage (Recent $ev $now $now.AddSeconds(-35))) -ne 0){throw 'threshold failed'}
 $x=@(0,772,901|ForEach-Object {[pscustomobject]@{TimeCreated=$now.AddSeconds(-$_);Name='Explorer.EXE';Path="$env:windir\Explorer.EXE";Report="r$_";Xaml=$true}})
 $ids=@(Find-Candidates $x $now.AddHours(-1))
 if(($ids -join ',') -ne 'r0,r772'){throw '15 minute window failed'}
 $r=@($ids|ForEach-Object {@{ReportId=$_;P1='Explorer.EXE';EventName='APPCRASH';P7='80070057';HashedBucket='57337958746aa4c2d974320dd92886ac'}})
 if(!(Confirm-Repeat $ids $r) -or (Confirm-Repeat $ids @($r[0],$r[0]))){throw 'report deduplication failed'}
 $r[0].HashedBucket='a418ae2ad2b7708295f4fff045d76d7c'
 if(!(Confirm-Repeat $ids $r)){throw 'mixed bucket repeat missed'}
 $r[1].HashedBucket=$r[0].HashedBucket
 if(!(Confirm-Repeat $ids $r)){throw 'new bucket repeat missed'}
 $r[0].P7='80004002'
 if(Confirm-Repeat $ids $r){throw 'wrong error matched'}
 $r[0].P7='80070057'
 $r[0].HashedBucket=''
 if(Confirm-Repeat $ids $r){throw 'unrelated failure matched'}
 $x[0].Xaml=$false
 if(@(Find-Candidates $x $now.AddHours(-1)).Count){throw 'wrong latest crash'}
 if((Get-Isolation 0 $true) -ne 'windows-11-taskbar-styler' -or @(Get-Isolation 0 $false).Count -or @(Get-Isolation 1 $true).Count -ne 2 -or @(Get-Isolation 2 $false).Count -ne 3){throw 'module selection failed'}
 $sample=Join-Path $env:TEMP ('guard-test-'+[guid]::NewGuid()+'.ini')
 try{
  Write-GuardLog "$sample.missing\guard.log" 'test log fallback'
  [IO.File]::WriteAllLines($sample,@('[Mod]','Disabled=0','SettingsChangeTime=5','[Settings]','Width=262'),[Text.Encoding]::Unicode)
  if((Pause-Mod $sample "$sample.bak") -ne 'disabled' -or (Pause-Mod $sample "$sample.bak") -ne 'already-disabled'){throw 'isolation status failed'}
  if((Get-Content -LiteralPath $sample) -notcontains 'Disabled=1' -or (Get-Content -LiteralPath "$sample.bak") -notcontains 'Disabled=0'){throw 'backup failed'}
  $failed=$false
  try{Pause-Mod "$sample.missing" "$sample.bak"}catch{$failed=$true}
  if(!$failed){throw 'missing module reported as success'}
 }finally{[IO.File]::Delete($sample);[IO.File]::Delete("$sample.bak")}
 'simulation passed';return
}
$replay=$PSBoundParameters.ContainsKey('ReplayAt')
if($replay){$now=$ReplayAt;$since=$now.AddHours(-1)}
else{$now=Get-Date;$since=(Get-Item "$PSScriptRoot\guard-start.txt").LastWriteTime}
$start=$now.AddMinutes(-17)
$records=Get-WinEvent -FilterHashtable @{LogName='Application';ProviderName='Application Error';Id=1000;StartTime=$start;EndTime=$now} -ErrorAction SilentlyContinue
$events=foreach($event in $records){
 $fields=Read-Fields $event
 $xaml=($fields.ModuleName -eq 'Windows.UI.Xaml.dll' -and $fields.ExceptionCode -eq 'c000027b')
 [pscustomobject]@{Name=$fields.AppName;Path=$fields.AppPath;TimeCreated=$event.TimeCreated;RecordId=$event.RecordId;Report=$fields.IntegratorReportId;Xaml=$xaml}
}
$count=Recent $events $now $since
$stage=Stage $count
$repeat=$false
if($count -eq 1){
 $candidates=@(Find-Candidates $events $since)
 if($candidates.Count -ge 2){
  # WER can publish the final bucket more than 27 seconds after the event.
  $fault=$events|Where-Object Report -eq $candidates[0]|Select-Object -First 1
  foreach($offset in 22,32){
   $end=$now
   if(!$replay){
    $delay=[math]::Ceiling(($fault.TimeCreated.AddSeconds($offset)-(Get-Date)).TotalSeconds)
    if($delay -gt 0){Start-Sleep -Seconds $delay}
    $end=Get-Date
   }
   $wer=Get-WinEvent -FilterHashtable @{LogName='Application';ProviderName='Windows Error Reporting';Id=1001;StartTime=$start;EndTime=$end} -ErrorAction SilentlyContinue
   $reports=foreach($w in $wer){Read-Fields $w}
   $repeat=Confirm-Repeat $candidates $reports
   if($repeat -or $replay){break}
  }
 }
}
$ids=@(Get-Isolation $stage $repeat)
$result="{0:s} count={1} stage={2} repeatXaml={3} targets={4}" -f $now,$count,$stage,$repeat,($ids -join ',')
if($replay){return $result}
$log="$PSScriptRoot\guard.log"
Write-GuardLog $log $result
if(!$ids.Count){return}
$m="$env:LOCALAPPDATA\Programs\Windhawk\AppData\Engine\Mods"
$folder="$PSScriptRoot\guard-"+$now.ToString('yyyyMMdd-HHmmss-fff')
try{New-Item -ItemType Directory -Path $folder|Out-Null}
catch{Write-GuardLog $log ("{0:s} backup-failed {1}" -f $now,$_.Exception.Message);throw}
$failed=@()
foreach($id in $ids){
 try{$status=Pause-Mod "$m\$id.ini" "$folder\$id.ini"}
 catch{$failed+=$id;$status="failed $($_.Exception.Message)"}
 Write-GuardLog $log ("{0:s} module={1} result={2}" -f $now,$id,$status)
}
if($failed.Count){throw "Isolation failed: $($failed -join ', ')"}
