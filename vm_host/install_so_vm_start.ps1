<#
Installs so-vm-start.ps1 and so-vm-stop.ps1 in C:\Scripts and registers the task "SO VM start". Normal PowerShell 5.1 as nico.

    .\vm_host\install_so_vm_start.ps1            # dry run: says what would change
    .\vm_host\install_so_vm_start.ps1 -Apply

The task runs at sign-in and then every 5 minutes for 2 hours, with -Auto: it starts so-vm until it has been up once in this sign-in.
It never starts or stops the VM itself during the install. The old task and scripts are kept in C:\Scripts\so_vm_start_old_<time>.
#>
param([switch]$Apply, [string]$Folder = 'C:\Scripts')
$ErrorActionPreference = 'Stop'
$TaskName = 'SO VM start'
$FileList = 'so-vm-start.ps1', 'so-vm-stop.ps1'

# 1. CHECKS: NOT ELEVATED (THE VM BELONGS TO THE NORMAL USER), THE FOLDER EXISTS
$Me = New-Object Security.Principal.WindowsPrincipal ([Security.Principal.WindowsIdentity]::GetCurrent())
if ($Me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Write-Host 'STOP: use a normal PowerShell window, not an administrator one'; exit 1 }
if (-not (Test-Path -LiteralPath $Folder)) { Write-Host "STOP: no folder $Folder"; exit 1 }

# 2. WHAT WOULD CHANGE
foreach ($File in $FileList) {
    $Target = Join-Path $Folder $File
    $Same = (Test-Path -LiteralPath $Target) -and ((Get-FileHash -LiteralPath $Target).Hash -eq (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $File)).Hash)
    Write-Host "$File : $(if ($Same) { 'same' } else { 'will be replaced' })"
}
$Old = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($Old) { Write-Host "task '$TaskName' now: $($Old.Actions[0].Execute) $($Old.Actions[0].Arguments)" } else { Write-Host "task '$TaskName' does not exist yet" }
Write-Host "task '$TaskName' new: at sign-in, then every 5 minutes for 2 hours, so-vm-start.ps1 -Auto, hidden window"
if (-not $Apply) { Write-Host 'DRY RUN: nothing changed. Run again with -Apply'; exit 0 }

# 3. KEEP THE OLD ONES
$Keep = Join-Path $Folder ('so_vm_start_old_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
New-Item -ItemType Directory -Path $Keep | Out-Null
foreach ($File in $FileList) { $Target = Join-Path $Folder $File; if (Test-Path -LiteralPath $Target) { Copy-Item -LiteralPath $Target -Destination $Keep } }
if ($Old) { Export-ScheduledTask -TaskName $TaskName | Set-Content -LiteralPath (Join-Path $Keep 'task.xml') -Encoding Unicode }

# 4. THE SCRIPTS, THEN THE TASK
foreach ($File in $FileList) { Copy-Item -LiteralPath (Join-Path $PSScriptRoot $File) -Destination $Folder -Force }
$User = "$env:USERDOMAIN\$env:USERNAME"
$Script = Join-Path $Folder 'so-vm-start.ps1'
$Action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File $Script -Auto"
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
# (AN -AtLogOn TRIGGER TAKES NO REPETITION PARAMETERS IN 5.1: BORROW THE REPETITION OF A -Once TRIGGER)
$Trigger.Repetition = (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Hours 2)).Repetition
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
try {
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings -Description 'Stock Overflow: start so-vm after sign-in (stock_overflow_infra/vm_host)' -Force | Out-Null
} catch { Write-Host "STOP: the task could not be registered: $($_.Exception.Message). The old task still runs; the old scripts are in $Keep"; exit 1 }

# 5. READ IT BACK
$Task = Get-ScheduledTask -TaskName $TaskName
$Rep = $Task.Triggers[0].Repetition
if ($Task.Principal.LogonType -ne 'Interactive' -or $Task.Actions[0].Arguments -notmatch '-Auto$' -or $Rep.Interval -ne 'PT5M' -or $Rep.Duration -ne 'PT2H') {
    Write-Host "STOP: the task did not read back as registered (repeats every '$($Rep.Interval)' for '$($Rep.Duration)')"; exit 1
}
Write-Host "OK task '$TaskName' and both scripts installed; the old ones are in $Keep"
exit 0
