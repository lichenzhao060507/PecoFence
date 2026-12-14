# Windows PowerShell 5.1. Runs only on an explicit clipboard page action.
param([ValidateSet('status','list','preview','copy')][string]$Operation='status')
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$api=[Windows.ApplicationModel.DataTransfer.Clipboard,Windows.ApplicationModel.DataTransfer,ContentType=WindowsRuntime]
$resultType=[Windows.ApplicationModel.DataTransfer.ClipboardHistoryItemsResult,Windows.ApplicationModel.DataTransfer,ContentType=WindowsRuntime]
$task=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1' }|Select-Object -First 1)
function Wait-Operation($operation,[type]$type){
    $running=$task.MakeGenericMethod($type).Invoke($null,@($operation))
    if(!$running.Wait(3500)){throw 'Timeout'}
    $running.GetAwaiter().GetResult()
}
if(!$api::IsHistoryEnabled()){ '{"status":"Disabled"}';exit }
$result=Wait-Operation ($api::GetHistoryItemsAsync()) $resultType
if($Operation -eq 'status' -or $result.Status.ToString() -ne 'Success'){
    @{status=$result.Status.ToString()} | ConvertTo-Json -Compress
    exit
}
if($Operation -eq 'copy'){
    $id=[Console]::ReadLine()
    foreach($entry in $result.Items) {
        if ($entry.Id -ceq $id) {
            @{status=$api::SetHistoryItemAsContent($entry).ToString()} | ConvertTo-Json -Compress
            exit
        }
    }
    '{"status":"Expired"}'
    exit
}
$rows=foreach($entry in ($result.Items|Select-Object -First 12)){
    $format=if($entry.Content.Contains('Text')){'text'}elseif($entry.Content.Contains('Bitmap')){'image'}else{'other'}
    $sample=''
    if($Operation -eq 'preview' -and $format -eq 'text'){
        try{
            $s=(Wait-Operation ($entry.Content.GetTextAsync()) ([string])) -replace '\s+',' '
            if($s.Length -gt 12 -and $s -notmatch '(\d{4,}|password|passcode|token|secret|api.key|bearer|otp|sk-|[A-Za-z0-9_+/=-]{16,}|://|@|[\u5bc6\u7801\u9a8c\u8bc1])'){
                $sample=$s.Substring(0,[math]::Min($s.Length,18))
            }
        }catch{}
    }
    @{id=$entry.Id;stamp=$entry.Timestamp.LocalDateTime.ToString('MM-dd HH:mm');format=$format;sample=$sample}
}
@{status='Success';entries=@($rows)}|ConvertTo-Json -Depth 4 -Compress
