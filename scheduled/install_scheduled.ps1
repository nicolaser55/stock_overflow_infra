<#
.SYNOPSIS
    Installs (or updates) the scheduled ingest: an installed copy of this clone's current commit with its own venv, and the Task Scheduler
    tasks that run it as the signed-in account ("only when logged on"). Normal Windows PowerShell 5.1 as nico; dry run unless -Apply.

.DESCRIPTION
    Before it: the clone is clean (nothing uncommitted) and on main, config\local.toml exists, the alert mail settings are stored
    (scripts\machine\store_alert_mail.py), the FRED key (scripts\machine\store_fred_key.py) and the EODHD token (scripts\machine\store_eodhd_key.py),
    in this account's Credential Manager.
    It then:
      1. disables the existing "SO ingest" tasks while it works (so none starts half-way);
      2. creates the venv <InstallDir>\venv with setup_venv.py --no-project (requirements and ibapi only; the package is NOT installed in it),
         only when it is missing, when requirements\infra_requirements.txt changed, or with -RebuildVenv;
      3. exports the commit (git archive HEAD) into <InstallDir>\app, with a copy of config\local.toml, replacing the previous copy;
      4. records the copy (app\INSTALLED.json: commit, tree, every file's SHA-256) and checks that the venv imports ingest from app\;
      5. registers seven tasks as this account, "only when logged on", limited rights, running <InstallDir>\venv\Scripts\pythonw.exe -I
         app\scripts\machine\run_scheduled.py --job <job> (no console window), and reads them back:
            SO ingest news        every hour at minute -NewsMinute      (time limit 1 h)
            SO ingest FRED        daily at -FredAt (this machine's time) (time limit 30 min)
            SO ingest bars        daily at -BarsAt (this machine's time; after 06:00 New York all year) (time limit 100 min)
            SO ingest EODHD       daily at -EodhdAt (this machine's time; after 06:00 New York all year) (time limit 80 min)
            SO ingest dividends   weekly on -DividendsDay at -DividendsAt (this machine's time) (time limit 20 min)
            SO ingest check       daily at -CheckAt, and 10 minutes after this account signs in (time limit 15 min)
            SO ingest alert test  no schedule: Start-ScheduledTask -TaskName 'SO ingest alert test' must send a failure mail
    State and logs stay in <InstallDir>\state and <InstallDir>\logs across updates. Run it again after every change that should reach the
    scheduled runs (a scheduled run never runs the clone). -Uninstall removes the seven tasks and keeps the folder.

.EXAMPLE
    .\scheduled\install_scheduled.ps1            # dry run: what would be done
    .\scheduled\install_scheduled.ps1 -Apply
#>
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'so_ingest'),
    [ValidateRange(0, 59)][int]$NewsMinute = 17,
    [string]$FredAt = '02:40',
    [string]$BarsAt = '14:20',
    [string]$EodhdAt = '15:10',
    [ValidateSet('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')][string]$DividendsDay = 'Saturday',
    [string]$DividendsAt = '03:10',
    [string]$CheckAt = '09:10',
    [switch]$RebuildVenv,
    [switch]$Uninstall,
    [switch]$Apply
)
$ErrorActionPreference = 'Continue'
$Repo = Split-Path -Parent $PSScriptRoot
$TaskList = @('SO ingest news', 'SO ingest FRED', 'SO ingest bars', 'SO ingest EODHD', 'SO ingest dividends', 'SO ingest check', 'SO ingest alert test')
$User = "$env:USERDOMAIN\$env:USERNAME"

# UNINSTALL
if ($Uninstall) {
    foreach ($Name in $TaskList) {
        if (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue) {
            if ($Apply) { Unregister-ScheduledTask -TaskName $Name -Confirm:$false; Write-Host "OK removed '$Name'" } else { Write-Host "would remove '$Name'" }
        }
    }
    if (-not $Apply) { Write-Host "`n[DRY RUN] Nothing changed. Re-run with -Apply." }
    exit 0
}

# CHECKS (NOTHING IS CHANGED BEFORE -Apply)
if (-not (Test-Path -LiteralPath (Join-Path $Repo 'ingest\scheduled.py'))) { Write-Host "STOP: run this from the stock_overflow_infra clone (ingest\scheduled.py not found)"; exit 1 }
if (-not (Test-Path -LiteralPath (Join-Path $Repo 'config\local.toml'))) { Write-Host "STOP: config\local.toml is missing in the clone"; exit 1 }
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { Write-Host "STOP: the Python launcher 'py' is not found"; exit 1 }
$Dirty = @(git -C $Repo status --porcelain)
if ($LASTEXITCODE -ne 0) { Write-Host "STOP: git status failed"; exit 1 }
if ($Dirty.Count -gt 0) { Write-Host "STOP: the clone has $($Dirty.Count) uncommitted change(s); the copy must be a commit"; exit 1 }
$Branch = "$(git -C $Repo rev-parse --abbrev-ref HEAD)".Trim()
if ($Branch -ne 'main') { Write-Host "STOP: the clone is on '$Branch', not main"; exit 1 }
$Commit = "$(git -C $Repo rev-parse HEAD)".Trim()
$Tree = "$(git -C $Repo rev-parse 'HEAD^{tree}')".Trim()
if ($Commit -notmatch '^[0-9a-f]{40}$' -or $Tree -notmatch '^[0-9a-f]{40}$') { Write-Host "STOP: could not read the commit and tree"; exit 1 }
foreach ($At in @($FredAt, $BarsAt, $EodhdAt, $DividendsAt, $CheckAt)) { if ($At -notmatch '^([01]\d|2[0-3]):[0-5]\d$') { Write-Host "STOP: '$At' is not a time written HH:mm"; exit 1 } }
foreach ($Name in $TaskList) {
    $Task = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if ($Task -and $Task.State -eq 'Running') { Write-Host "STOP: '$Name' is running now; try again when it has finished"; exit 1 }
}
$Venv = Join-Path $InstallDir 'venv'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$VenvPyw = Join-Path $Venv 'Scripts\pythonw.exe'
$App = Join-Path $InstallDir 'app'
$RunScript = Join-Path $App 'scripts\machine\run_scheduled.py'
$ReqHash = (Get-FileHash -LiteralPath (Join-Path $Repo 'requirements\infra_requirements.txt') -Algorithm SHA256).Hash
$ReqHashFile = Join-Path $InstallDir 'venv_requirements.sha256'
$VenvNeeded = $RebuildVenv -or -not (Test-Path -LiteralPath $VenvPyw) -or -not (Test-Path -LiteralPath $ReqHashFile) -or ((Get-Content -LiteralPath $ReqHashFile -Raw).Trim() -ne $ReqHash)
$NewsStart = (Get-Date).Date.AddHours((Get-Date).Hour).AddMinutes($NewsMinute)
if ($NewsStart -lt (Get-Date).AddMinutes(2)) { $NewsStart = $NewsStart.AddHours(1) }

Write-Host "Plan:"
Write-Host "  install folder: $InstallDir"
Write-Host "  copy of commit $($Commit.Substring(0, 7)) (tree $($Tree.Substring(0, 7))) from $Repo, with config\local.toml"
Write-Host "  venv: $(if ($VenvNeeded) { 'create (setup_venv.py --no-project)' } else { 'keep (requirements unchanged)' })"
Write-Host "  tasks as $User, only when logged on, limited rights, running $VenvPyw -I $RunScript --job <job>:"
Write-Host "    SO ingest news        every hour at minute $NewsMinute (first at $($NewsStart.ToString('HH:mm')))"
Write-Host "    SO ingest FRED        daily at $FredAt"
Write-Host "    SO ingest bars        daily at $BarsAt"
Write-Host "    SO ingest EODHD       daily at $EodhdAt"
Write-Host "    SO ingest dividends   weekly on $DividendsDay at $DividendsAt"
Write-Host "    SO ingest check       daily at $CheckAt, and 10 minutes after sign-in"
Write-Host "    SO ingest alert test  on demand only"
if (-not $Apply) { Write-Host "`n[DRY RUN] Nothing changed. Re-run with -Apply."; exit 0 }

# 1. NO SCHEDULED RUN WHILE THE COPY IS REPLACED
foreach ($Name in $TaskList) { if (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue) { Disable-ScheduledTask -TaskName $Name | Out-Null } }
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

# 2. THE VENV
if ($VenvNeeded) {
    if (Test-Path -LiteralPath $Venv) { Remove-Item -LiteralPath $Venv -Recurse -Force }
    & py -3.12 (Join-Path $Repo 'setup_venv.py') --venv-path $Venv --no-project
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPyw)) { Write-Host "STOP: the venv could not be created (tasks stay disabled)"; exit 1 }
    [IO.File]::WriteAllText($ReqHashFile, $ReqHash, (New-Object Text.UTF8Encoding $false))
    Write-Host "OK venv created"
}

# 3. THE COPY (EXPORTED INTO app.new, THEN SWAPPED)
$New = Join-Path $InstallDir 'app.new'
$Old = Join-Path $InstallDir 'app.old'
foreach ($Folder in @($New, $Old)) { if (Test-Path -LiteralPath $Folder) { Remove-Item -LiteralPath $Folder -Recurse -Force } }
$Zip = Join-Path $env:TEMP "so_ingest_$($Commit.Substring(0, 12)).zip"
git -C $Repo archive --format=zip -o $Zip HEAD
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $Zip)) { Write-Host "STOP: git archive failed (tasks stay disabled)"; exit 1 }
Expand-Archive -LiteralPath $Zip -DestinationPath $New -Force
Remove-Item -LiteralPath $Zip -Force
Copy-Item -LiteralPath (Join-Path $Repo 'config\local.toml') -Destination (Join-Path $New 'config\local.toml') -Force
if (Test-Path -LiteralPath $App) { Rename-Item -LiteralPath $App -NewName 'app.old' }
Rename-Item -LiteralPath $New -NewName 'app'
if (Test-Path -LiteralPath $Old) { Remove-Item -LiteralPath $Old -Recurse -Force }
Write-Host "OK copy of $($Commit.Substring(0, 7)) in $App"

# 4. THE RECORD, AND WHERE THE VENV IMPORTS ingest FROM
& $VenvPy -I $RunScript --record-install --commit $Commit --tree $Tree
if ($LASTEXITCODE -ne 0) { Write-Host "STOP: the installed copy did not check out (tasks stay disabled)"; exit 1 }

# 5. THE TASKS
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
function Register-SoTask([string]$Name, [string]$Job, $Trigger, [int]$LimitMinutes, [string]$What) {
    $Action = New-ScheduledTaskAction -Execute $VenvPyw -Argument "-I `"$RunScript`" --job $Job" -WorkingDirectory $App
    $Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes $LimitMinutes) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $Arg = @{ TaskName = $Name; Action = $Action; Principal = $Principal; Settings = $Settings; Description = "Stock Overflow: $What (stock_overflow_infra/scheduled)"; Force = $true; ErrorAction = 'Stop' }
    if ($Trigger) { $Arg.Trigger = $Trigger }
    try { Register-ScheduledTask @Arg | Out-Null } catch { Write-Host "STOP: '$Name' could not be registered: $($_.Exception.Message)"; exit 1 }
    $Task = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (-not $Task -or $Task.Principal.LogonType -ne 'Interactive' -or $Task.Actions[0].Execute -ne $VenvPyw -or $Task.Actions[0].Arguments -notmatch "--job $Job$") {
        Write-Host "STOP: '$Name' did not read back as registered"; exit 1
    }
    Write-Host "OK task '$Name' ($What)"
}
Register-SoTask 'SO ingest news' 'news' (New-ScheduledTaskTrigger -Once -At $NewsStart -RepetitionInterval (New-TimeSpan -Hours 1)) 60 'IBKR news, hourly'
$Rep = (Get-ScheduledTask -TaskName 'SO ingest news').Triggers[0].Repetition
if ($Rep.Interval -ne 'PT1H' -or -not [string]::IsNullOrEmpty($Rep.Duration)) { Write-Host "STOP: the news task repeats every '$($Rep.Interval)' for '$($Rep.Duration)'; expected PT1H without end"; exit 1 }
Register-SoTask 'SO ingest FRED' 'fred' (New-ScheduledTaskTrigger -Daily -At $FredAt) 30 'FRED DTB3 and DGS10, daily'
Register-SoTask 'SO ingest bars' 'bars' (New-ScheduledTaskTrigger -Daily -At $BarsAt) 100 'IBKR bars SPY, VIX, VIX3M: download and merge, daily'
Register-SoTask 'SO ingest EODHD' 'eodhd' (New-ScheduledTaskTrigger -Daily -At $EodhdAt) 80 'EODHD US stocks: symbols, bars, splits, dividends, daily'
Register-SoTask 'SO ingest dividends' 'dividends' (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $DividendsDay -At $DividendsAt) 20 'SPY dividends from State Street, weekly'
$LogonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $User
$LogonTrigger.Delay = 'PT10M'
Register-SoTask 'SO ingest check' 'check' @((New-ScheduledTaskTrigger -Daily -At $CheckAt), $LogonTrigger) 15 'silence and backup check, daily and at sign-in'
Register-SoTask 'SO ingest alert test' 'alert_test' $null 5 'deliberate failure, on demand: must send a mail'
Write-Host "`nDone. Next: Start-ScheduledTask -TaskName 'SO ingest alert test' (a failure mail must arrive), then"
Write-Host "  & '$VenvPy' -I '$RunScript' --status"
exit 0
