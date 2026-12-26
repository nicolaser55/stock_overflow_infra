# so-vm-start.ps1: start the VirtualBox VM so-vm headless if it is not already running.
# Run as nico, never elevated (VirtualBox VMs belong to the non-elevated user). Last changed 2026-12-26.
#   By hand:                     C:\Scripts\so-vm-start.ps1          always starts it when it is off
#   By the task "SO VM start":   ... so-vm-start.ps1 -Auto           at sign-in, then every 5 minutes for 2 hours
# -Auto starts the VM until it has been up once in this sign-in, and then leaves it alone: a VM stopped on purpose later (a snapshot, a
# VirtualBox update) stays off. The sign-in is remembered in so-vm-started.txt.
param([switch]$Auto, [int]$WaitSeconds = 20, [int]$SettleSeconds = 30, [string]$Folder = "C:\Scripts",
      [string]$VBoxManage = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe", [string]$SignInId = "")
$ErrorActionPreference = "Continue"
$log = Join-Path $Folder "so-vm.log"
$done = Join-Path $Folder "so-vm-started.txt"
function Write-Log([string]$m) { "$(Get-Date -Format s) start: $m" | Add-Content -Path $log; Write-Output $m }
function Test-SoVmRunning { return [bool]((& $VBoxManage list runningvms) -match '^"so-vm" ') }
# One sign-in: Windows' boot counter plus the logon id ("" when Windows does not answer: then nothing is remembered). Not the boot time:
# it can move a little when the clock is corrected.
function Get-SignInId {
    try {
        $key = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters"
        $boot = (Get-ItemProperty -Path $key -Name BootId -ErrorAction Stop).BootId
        $logon = "$(whoami.exe /logonid)".Trim()
        if ($logon -match '^S-1-5-5-') { return "boot $boot $logon" }
    } catch { }
    return ""
}
function Save-Done { if ($Auto -and $SignInId) { Set-Content -Path $done -Value $SignInId } }

if ($Auto) {
    if (-not $SignInId) { $SignInId = Get-SignInId }
    if ($SignInId -and (Test-Path -LiteralPath $done) -and ("$(Get-Content -LiteralPath $done -TotalCount 1)" -eq $SignInId)) { exit 0 }
}
Start-Sleep -Seconds $WaitSeconds
if (Test-SoVmRunning) { Write-Log "so-vm already running"; Save-Done; exit 0 }
$out = (& $VBoxManage startvm so-vm --type headless 2>&1 | Out-String).Trim()
$code = $LASTEXITCODE
Write-Log "startvm exit $code : $out"
if ($code -ne 0) { exit $code }
# Up is only up when it still runs a little later
Start-Sleep -Seconds $SettleSeconds
if (-not (Test-SoVmRunning)) { Write-Log "so-vm is not running $SettleSeconds s after its start"; exit 1 }
Save-Done
exit 0
