<#
One look at everything that should be running on nicodesktop, read-only (changes nothing):

    D:\stock_overflow\infra\scheduled\so_health.ps1

    1. every "SO" scheduled task: state, last run, last result, next run
    2. each infra job's last success and how many hours ago (from the installed copy's state.json)
    3. the EODHD backfill line of its last run
    4. which IB Gateway API ports are listening (4001 live data, 4002 paper)
    5. the executor's folder, if it exists: STOP file, newest log

Last result: 0 worked; 1 failed and its mail went out (expected for the alert test); 2 a mail could not be sent; 3 the wrapper broke;
267009 running now; 267011 never ran.
#>
param([string]$ExecutorFolder = 'D:\stock_overflow\trader_exec')
$Now = [DateTime]::UtcNow

Write-Host '== 1. Scheduled tasks'
Get-ScheduledTask -TaskName 'SO *' | ForEach-Object {
    $I = $_ | Get-ScheduledTaskInfo
    [pscustomobject]@{ Task = $_.TaskName; State = $_.State; LastRun = $I.LastRunTime; LastResult = $I.LastTaskResult; NextRun = $I.NextRunTime }
} | Format-Table -AutoSize | Out-String -Width 200 | Write-Host

Write-Host '== 2. Infra jobs: last success'
$StateFile = Join-Path $env:LOCALAPPDATA 'so_ingest\state\state.json'
if (Test-Path -LiteralPath $StateFile) {
    $S = Get-Content -Raw -LiteralPath $StateFile | ConvertFrom-Json
    $S.job_dict.PSObject.Properties | Where-Object { $_.Name -ne 'alert_test' } | ForEach-Object {
        $Last = $_.Value.last_success_utc
        $Hours = if ($Last) { [math]::Round(($Now - ([DateTimeOffset]::Parse($Last)).UtcDateTime).TotalHours, 1) } else { $null }
        [pscustomobject]@{ Job = $_.Name; LastOutcome = $_.Value.last_outcome_str; LastSuccessUtc = $Last; HoursAgo = $Hours }
    } | Format-Table -AutoSize | Out-String -Width 200 | Write-Host

    Write-Host '== 3. EODHD backfill'
    $Log = $S.job_dict.eodhd.last_log_str
    if ($Log -and (Test-Path -LiteralPath $Log)) {
        $Line = Select-String -LiteralPath $Log -Pattern 'backfill symbols left' | Select-Object -Last 1
        if ($Line) { Write-Host $Line.Line } else { Write-Host 'no backfill line in the last EODHD log' }
    } else { Write-Host 'no EODHD log yet' }
} else { Write-Host "no state file at $StateFile" }

Write-Host ''
Write-Host '== 4. IB Gateway API ports'
foreach ($Port in 4001, 4002) {
    $L = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    Write-Host ("port {0}: {1}" -f $Port, $(if ($L) { 'listening' } else { 'NOT listening' }))
}

Write-Host ''
Write-Host '== 5. Executor'
if (Test-Path -LiteralPath $ExecutorFolder) {
    $Stop = Join-Path $ExecutorFolder 'STOP'
    Write-Host ("STOP file: {0}" -f $(if (Test-Path -LiteralPath $Stop) { 'PRESENT (nothing trades until a person deletes it)' } else { 'absent' }))
    $Newest = Get-ChildItem -LiteralPath $ExecutorFolder -Recurse -File -Include *.log, *.json -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($Newest) { Write-Host ("newest file: {0} ({1})" -f $Newest.FullName, $Newest.LastWriteTime) }
} else { Write-Host "no executor folder at $ExecutorFolder (not installed yet)" }
