# so-vm-stop.ps1: stop the VirtualBox VM so-vm gracefully (ACPI power button) and wait until it is off.
# Never forces a power-off: if the guest does not stop in time it reports that and exits 1.
# Run as nico, never elevated. Last changed 2026-11-29: "off" now means VMState="poweroff" in showvminfo, not only
# "gone from list runningvms" (right after that, showvminfo can still fail with VBOX_E_INVALID_OBJECT_STATE while the
# session is released, so a snapshot taken at once could fail). Exit 0 only when VMState="poweroff".
param([int]$TimeoutSeconds = 300, [int]$PoweroffWaitSeconds = 60)
$ErrorActionPreference = "Continue"
$vbm = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
$log = "C:\Scripts\so-vm.log"
function Write-Log([string]$m) { "$(Get-Date -Format s) stop: $m" | Add-Content -Path $log; Write-Output $m }
function Test-SoVmRunning { return [bool]((& $vbm list runningvms) -match '^"so-vm" ') }
# The VMState value of showvminfo, or "" while VirtualBox cannot answer (the session is still being released)
function Get-SoVmState {
    $lines = & $vbm showvminfo so-vm --machinereadable 2>$null
    if ($LASTEXITCODE -ne 0) { return "" }
    $line = @($lines | Where-Object { $_ -match '^VMState="' }) | Select-Object -First 1
    if ($line -match '^VMState="([^"]*)"') { return $Matches[1] }
    return ""
}
# Wait until VMState is "poweroff"; exit 0 then, exit 1 on another final state or when the wait ends
function Wait-SoVmPoweroff {
    $until = (Get-Date).AddSeconds($PoweroffWaitSeconds)
    $state = ""
    while ((Get-Date) -lt $until) {
        $state = Get-SoVmState
        if ($state -eq "poweroff") { Write-Log "so-vm is off (VMState=poweroff)"; exit 0 }
        if ($state -eq "saved" -or $state -eq "aborted") { Write-Log "so-vm is not running but VMState=$state (not a clean power-off; check it)"; exit 1 }
        Start-Sleep -Seconds 2
    }
    Write-Log "so-vm left the running list but VMState is '$state' after $PoweroffWaitSeconds s (do not take a snapshot; check it)"
    exit 1
}

if (-not (Test-SoVmRunning)) { Write-Log "so-vm is not running"; Wait-SoVmPoweroff }
$out = (& $vbm controlvm so-vm acpipowerbutton 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { Write-Log "acpipowerbutton failed (exit $LASTEXITCODE): $out"; exit 1 }
Write-Log "ACPI power button sent; waiting up to $TimeoutSeconds s"
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 5
    if (-not (Test-SoVmRunning)) { Write-Log "so-vm left the running list; waiting for VMState=poweroff"; Wait-SoVmPoweroff }
}
Write-Log "so-vm still running after $TimeoutSeconds s; NOT forced off (check the console)"
exit 1
