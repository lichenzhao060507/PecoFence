# <pecofence.type>streamable</pecofence.type>
# Fallback for upstream PecoFence. The fork renders the unmodified version natively.
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
while ($true) {
    '~~~'
    foreach ($d in [IO.DriveInfo]::GetDrives()) {
        if ($d.DriveType -ne 'Fixed' -or !$d.IsReady -or $d.TotalSize -le 0) { continue }
        $pct = [Math]::Round(100 * $d.AvailableFreeSpace / $d.TotalSize)
        $color = if ($pct -lt 10) { '#DEAA91' } else { '#A5CEC0' }
        '{0}  {1:N1} GiB free / {2:N1} GiB  ({3}%) | open={0} color={4}' -f $d.Name, ($d.AvailableFreeSpace/1GB), ($d.TotalSize/1GB), $pct, $color
    }
    Start-Sleep -Seconds 60
}
