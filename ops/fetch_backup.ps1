# Copies the newest daily backup from the server to this PC, so the memory survives if the server doesn't.
# Usage: ops\fetch_backup.ps1            fetches one now
#        ops\fetch_backup.ps1 -Daily     also does that every day from now on (Windows task "Yahoo backup")
param([string]$To = (Join-Path (Split-Path (Split-Path $PSScriptRoot)) "backups"), [switch]$Daily)
$ErrorActionPreference = "Stop"
$Server = (Get-Content (Join-Path $PSScriptRoot "server.txt") -TotalCount 1).Trim()
$ssh = "$env:SystemRoot\System32\OpenSSH"
New-Item -ItemType Directory -Force $To | Out-Null
$note = Join-Path $To "last-run.txt"
$part = Join-Path $To "incoming.part"
try {
    $newest = & "$ssh\ssh.exe" -o BatchMode=yes -o ConnectTimeout=20 $Server "ls /var/lib/yahoo/backups/yahoo-????-??-??.db | tail -1"
    if ($LASTEXITCODE -or -not $newest) { throw "couldn't reach the server, or it has no backup yet" }
    $name = Split-Path $newest.Trim() -Leaf
    if ($name -notmatch '^yahoo-\d{4}-\d\d-\d\d\.db$') { throw "unexpected file name" }
    & "$ssh\scp.exe" -q -o BatchMode=yes -o ConnectTimeout=20 "${Server}:/var/lib/yahoo/backups/$name" $part
    if ($LASTEXITCODE) { throw "the download failed" }
    $start = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($part), 0, 15)
    if ($start -ne "SQLite format 3") { throw "the downloaded file isn't a database" }
    Move-Item -Force $part (Join-Path $To $name)
    # Only after a good download: if the server is gone, the last copies stay
    $oldest = "yahoo-$((Get-Date).AddDays(-7).ToString('yyyy-MM-dd')).db"
    Get-ChildItem $To -Filter "yahoo-????-??-??.db" | Where-Object { $_.Name -lt $oldest -and $_.Name -ne $name } | Remove-Item
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm') saved $name" | Tee-Object $note
} catch {
    Remove-Item $part -ErrorAction SilentlyContinue
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm') FAILED: $_" | Tee-Object $note
    exit 1
}
if ($Daily) {
    $run = "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -To `"$To`""
    Register-ScheduledTask -Force -TaskName "Yahoo backup" -Description "Copies Yahoo's newest backup to $To" `
        -Action (New-ScheduledTaskAction -Execute "conhost.exe" -Argument $run) `
        -Trigger (New-ScheduledTaskTrigger -Daily -At "13:00") `
        -Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 30)) | Out-Null
    "Every day at 13:00, or as soon as this PC is on."
}
