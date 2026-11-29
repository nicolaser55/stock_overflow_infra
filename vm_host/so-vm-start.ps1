# so-vm-start.ps1: start the VirtualBox VM so-vm headless if it is not already running.
# Run by the logon task "SO VM start" as nico, never elevated (VirtualBox VMs belong to the non-elevated user).
# Last changed 2026-11-18 (Stock Overflow step 2).
$ErrorActionPreference = "Continue"
$vbm = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
$log = "C:\Scripts\so-vm.log"
function Write-Log([string]$m) { "$(Get-Date -Format s) start: $m" | Add-Content -Path $log; Write-Output $m }
function Test-SoVmRunning { return [bool]((& $vbm list runningvms) -match '^"so-vm" ') }

Start-Sleep -Seconds 20
if (Test-SoVmRunning) { Write-Log "so-vm already running"; exit 0 }
$out = (& $vbm startvm so-vm --type headless 2>&1 | Out-String).Trim()
$code = $LASTEXITCODE
Write-Log "startvm exit $code : $out"
exit $code
