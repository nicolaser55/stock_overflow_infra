<#
.SYNOPSIS
    Installs (or updates) the status feed to so-vm: copies write_vm_status.ps1 into the configuration folder, creates the SSH key on
    the first run, writes the VM's host key and address, and registers the task that runs the feed as SYSTEM every 5 minutes.
    Administrator Windows PowerShell; dry run unless -Apply.

.DESCRIPTION
    Before it: copy so-vm's host key here (on nicodesktop, normal PowerShell):
        scp so-vm:/etc/ssh/ssh_host_ed25519_key.pub $env:USERPROFILE\Desktop\so-vm_host_ed25519.pub
    and compare its fingerprint (printed below) with "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub" on the VM.
    It then:
      1. checks ssh.exe and ssh-keygen.exe (Windows OpenSSH) and the host key file (one ssh-ed25519 line);
      2. copies write_vm_status.ps1 from this clone into the configuration folder and checks the copy's SHA-256;
      3. creates the key so_vm_status_ed25519 there if it does not exist (no passphrase: the task runs unattended; the VM lets this
         key run only the status receiver, from this machine's tailnet address) and copies its public half to -PubOut;
      4. writes known_hosts (the VM's address and host key) and target.txt (so_host@<address>);
      5. gives every file the folder's access only (SYSTEM and Administrators, allow-list), owner SYSTEM, and reads it back;
      6. registers the task (as SYSTEM, every 5 minutes without end, 2-minute limit, never two at once, starts late if missed)
         that runs the installed write_vm_status.ps1, and reads it back.
    Safe to run twice (the copy, settings and task are replaced; the key is kept). Run it again after every change to
    write_vm_status.ps1. The VM needs the public key once: vm/setup_vm.sh --status-key <the .pub> (workspace repository).

.EXAMPLE
    .\vm_status\install_vm_status.ps1 -HostKeyFile $env:USERPROFILE\Desktop\so-vm_host_ed25519.pub -VmAddress <so-vm's tailnet address> -Apply
#>
param(
    [Parameter(Mandatory = $true)][string]$HostKeyFile,
    [Parameter(Mandatory = $true)][string]$VmAddress,
    [string]$ConfigDir = 'C:\ProgramData\so_vm_status',
    [string]$TaskName = 'SO VM status',
    [string]$PubOut = (Join-Path $env:USERPROFILE 'Desktop\so_vm_status_ed25519.pub'),
    [switch]$Apply
)
$ErrorActionPreference = 'Continue'
$Enc = New-Object Text.UTF8Encoding $false

# ADMINISTRATOR, TOOLS, INPUTS
$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $IsAdmin) { Write-Host "STOP: run this in an administrator PowerShell"; exit 1 }
$SshDir = Join-Path $env:SystemRoot 'System32\OpenSSH'
$KeyGen = Join-Path $SshDir 'ssh-keygen.exe'
foreach ($Tool in @((Join-Path $SshDir 'ssh.exe'), $KeyGen)) { if (-not (Test-Path -LiteralPath $Tool)) { Write-Host "STOP: $Tool not found (Windows OpenSSH)"; exit 1 } }
if ($VmAddress -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { Write-Host "STOP: -VmAddress must be an IPv4 address (so-vm's tailnet address)"; exit 1 }
if (-not (Test-Path -LiteralPath $HostKeyFile -PathType Leaf)) { Write-Host "STOP: host key file not found: $HostKeyFile"; exit 1 }
$HostKeyLines = @(Get-Content -LiteralPath $HostKeyFile | Where-Object { $_.Trim() -ne '' })
if ($HostKeyLines.Count -ne 1 -or $HostKeyLines[0] -notmatch '^ssh-ed25519 AAAA[A-Za-z0-9+/=]+( .*)?$') { Write-Host "STOP: $HostKeyFile must hold one ssh-ed25519 public key line"; exit 1 }
$HostKeyParts = $HostKeyLines[0].Trim().Split(' ')
$HostFpr = (& $KeyGen -lf $HostKeyFile 2>&1 | Out-String).Trim()
$Here = $PSScriptRoot
$Script = 'write_vm_status.ps1'
if (-not (Test-Path -LiteralPath (Join-Path $Here $Script))) { Write-Host "STOP: $Script is not next to this script"; exit 1 }
$Key = Join-Path $ConfigDir 'so_vm_status_ed25519'

Write-Host "Plan:"
Write-Host "  copy $Script into $ConfigDir"
Write-Host "  key: $(if (Test-Path -LiteralPath $Key) { "keep $Key" } else { "create $Key (no passphrase)" }); public half to $PubOut"
Write-Host "  VM host key: $HostFpr"
Write-Host "    compare with, on the VM: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"
Write-Host "  target: so_host@$VmAddress"
Write-Host "  task '$TaskName': every 5 minutes as SYSTEM, running $ConfigDir\$Script"
if (-not $Apply) { Write-Host "`n[DRY RUN] Nothing changed. Re-run with -Apply."; exit 0 }

# 1. THE FOLDER AND THE SCRIPT COPY
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
$From = Join-Path $Here $Script; $To = Join-Path $ConfigDir $Script
Copy-Item -LiteralPath $From -Destination $To -Force
if ((Get-FileHash -LiteralPath $From -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $To -Algorithm SHA256).Hash) { Write-Host "STOP: the copy of $Script differs"; exit 1 }
Write-Host "OK $Script copied (SHA-256 $((Get-FileHash -LiteralPath $To -Algorithm SHA256).Hash))"

# 2. THE KEY (ssh-keygen STARTED DIRECTLY: WINDOWS POWERSHELL 5.1 DROPS AN EMPTY "" ARGUMENT, SO -N "" IS PASSED AS TEXT)
if (-not (Test-Path -LiteralPath $Key)) {
    $Info = New-Object Diagnostics.ProcessStartInfo
    $Info.FileName = $KeyGen
    $Info.Arguments = "-q -t ed25519 -N `"`" -C so_vm_status@$($env:COMPUTERNAME.ToLower()) -f `"$Key`""
    $Info.UseShellExecute = $false
    $Info.CreateNoWindow = $true
    $Process = [Diagnostics.Process]::Start($Info)
    $Process.WaitForExit()
    if ($Process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath "$Key.pub")) { Write-Host "STOP: ssh-keygen failed (exit $($Process.ExitCode))"; exit 1 }
    Write-Host "OK key created"
}
Copy-Item -LiteralPath "$Key.pub" -Destination $PubOut -Force
Write-Host "OK public key: $((& $KeyGen -lf "$Key.pub" 2>&1 | Out-String).Trim())"
Write-Host "   copied to $PubOut (public half only; the private key stays in $ConfigDir)"

# 3. THE SETTINGS (UTF-8 WITHOUT BYTE ORDER MARK)
[IO.File]::WriteAllText((Join-Path $ConfigDir 'known_hosts'), "$VmAddress $($HostKeyParts[0]) $($HostKeyParts[1])`n", $Enc)
[IO.File]::WriteAllText((Join-Path $ConfigDir 'target.txt'), "so_host@$VmAddress", $Enc)

# 4. ACCESS: THE FOLDER'S ONLY (SYSTEM, ADMINISTRATORS), OWNER SYSTEM; READ BACK (AS backup/install_backup.ps1: BY SID, EXTRA
# ENTRIES REMOVED ONE BY ONE). WINDOWS OpenSSH ALSO REFUSES A PRIVATE KEY THAT OTHER ACCOUNTS CAN READ
$Allowed = @('S-1-5-18', 'S-1-5-32-544')
function Get-SoOwnerSid($Acl) {
    try { return (New-Object Security.Principal.NTAccount $Acl.Owner).Translate([Security.Principal.SecurityIdentifier]).Value } catch { return "$($Acl.Owner)" }
}
function Get-SoAceSid($Ace) {
    try { return $Ace.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } catch { return "$($Ace.IdentityReference)" }
}
icacls $ConfigDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "STOP: could not set the folder ACL"; exit 1 }
$Extra = @((Get-Acl -LiteralPath $ConfigDir).Access | ForEach-Object { Get-SoAceSid $_ } | Where-Object { $_ -notin $Allowed } | Sort-Object -Unique)
foreach ($Sid in $Extra) {
    if ($Sid -notmatch '^S-1-[0-9-]+$') { Write-Host "STOP: an entry on $ConfigDir has no SID ($Sid); remove it by hand"; exit 1 }
    icacls $ConfigDir /remove "*$Sid" | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "STOP: could not remove an entry from $ConfigDir"; exit 1 }
}
Get-ChildItem -LiteralPath $ConfigDir -Recurse -Force | ForEach-Object { icacls $_.FullName /reset | Out-Null }
icacls $ConfigDir /setowner '*S-1-5-18' /T | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "STOP: could not set the owner"; exit 1 }
foreach ($Item in @(Get-Item -LiteralPath $ConfigDir) + @(Get-ChildItem -LiteralPath $ConfigDir -Recurse -Force)) {
    $Acl = Get-Acl -LiteralPath $Item.FullName
    $Others = @($Acl.Access | Where-Object { (Get-SoAceSid $_) -notin $Allowed })
    if ($Others.Count -gt 0) { Write-Host "STOP: $($Item.FullName) is readable by $($Others[0].IdentityReference)"; exit 1 }
    if ((Get-SoOwnerSid $Acl) -ne 'S-1-5-18') { Write-Host "STOP: $($Item.FullName) is owned by $($Acl.Owner)"; exit 1 }
}
Write-Host "OK $ConfigDir and every file in it: SYSTEM and Administrators only, owner SYSTEM"

# 5. THE TASK: A ONE-TIME TRIGGER REPEATING EVERY 5 MINUTES WITHOUT END (NO -RepetitionDuration: ON WINDOWS 10 AND LATER THAT
# MEANS INDEFINITELY; READ BACK BELOW)
$PowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$Action = New-ScheduledTaskAction -Execute $PowerShell -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$To`""
$Trigger = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 5)
$Principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings -Description 'Stock Overflow: Windows Update facts to so-vm every 5 minutes (stock_overflow_infra/vm_status)' -Force | Out-Null
$Task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $Task -or $Task.Principal.UserId -notmatch 'SYSTEM$' -or $Task.Actions[0].Arguments -notmatch [regex]::Escape($To)) {
    Write-Host "STOP: the task did not read back as registered"; exit 1
}
$Rep = $Task.Triggers[0].Repetition
if ($Rep.Interval -ne 'PT5M' -or -not [string]::IsNullOrEmpty($Rep.Duration)) {
    Write-Host "STOP: the task repeats every '$($Rep.Interval)' for '$($Rep.Duration)'; expected PT5M without end"; exit 1
}
Write-Host "OK task '$TaskName': every 5 minutes without end, as SYSTEM, runs $To"
Write-Host "Next: install $PubOut on the VM (vm/setup_vm.sh --status-key), then Start-ScheduledTask -TaskName '$TaskName' and read $ConfigDir\last_result.txt"
exit 0
