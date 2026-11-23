<#
.SYNOPSIS
    The scheduled status feed (Task Scheduler "SO VM status", as SYSTEM, every 5 minutes): reads this host's Windows Update facts
    and sends them to so-vm, where the judge's update guard reads them (workspace repository: vm/host_status_receive.py,
    scripts/run_queue.py).

.DESCRIPTION
    Runs the installed copy in the configuration folder (vm_status/install_vm_status.ps1 copies it there), never the clone, so no
    account that can edit a clone can have code run as SYSTEM.
    It reads, with the 64-bit registry view and nothing else:
      - whether either restart flag exists: HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired,
        HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending;
      - the three pause end values under HKLM\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings (PauseUpdatesExpiryTime,
        PauseFeatureUpdatesEndTime, PauseQualityUpdatesEndTime), passed on as the registry strings (null when not set).
    The same facts the Windows runner's guard reads (scripts/run_queue.py). It decides nothing: the guard on the VM does, and
    anything this script could not read is sent as an error, which the guard counts as "not safe".
    It sends one JSON object on the standard input of "ssh so_host@<so-vm>" with the key in the configuration folder; the VM's
    forced command answers "ok <time>" or "refused: <reason>".
    Writes last_result.txt (time, exit code, answer) on every run and appends failures to errors.log (kept under 256 KB).
    Exit code: 0 sent and accepted, 1 failed.
#>
param([string]$ConfigDir = $PSScriptRoot)
$ErrorActionPreference = 'Stop'

$RestartKeyList = @('SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired',
                    'SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')
$PauseKey = 'SOFTWARE\Microsoft\WindowsUpdate\UX\Settings'
$PauseValueList = @('PauseUpdatesExpiryTime', 'PauseFeatureUpdatesEndTime', 'PauseQualityUpdatesEndTime')
$Enc = New-Object Text.UTF8Encoding $false
$Inv = [Globalization.CultureInfo]::InvariantCulture

# FUNCTION: TEXT THE RECEIVER ACCEPTS (PRINTABLE ASCII, AT MOST 200 CHARACTERS)
function Get-SoAsciiText([string]$Text) {
    $Clean = ($Text -replace '[^\x20-\x7E]', '?')
    if ($Clean.Length -gt 200) { $Clean = $Clean.Substring(0, 200) }
    if ($Clean.Length -eq 0) { $Clean = '?' }
    return $Clean
}

# FUNCTION: RECORD THE RESULT (AND A FAILURE IN errors.log)
function Write-SoResult([int]$Code, [string]$Answer) {
    $Stamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", $Inv)
    $Line = "$Stamp exit $Code $Answer"
    [IO.File]::WriteAllText((Join-Path $ConfigDir 'last_result.txt'), "$Line`r`n", $Enc)
    if ($Code -ne 0) {
        $ErrorLog = Join-Path $ConfigDir 'errors.log'
        if ((Test-Path -LiteralPath $ErrorLog) -and (Get-Item -LiteralPath $ErrorLog).Length -gt 262144) {
            $Keep = @(Get-Content -LiteralPath $ErrorLog | Select-Object -Last 500)
            [IO.File]::WriteAllLines($ErrorLog, [string[]]$Keep, $Enc)
        }
        [IO.File]::AppendAllText($ErrorLog, "$Line`r`n", $Enc)
    }
}

try {
    # SETTINGS (WRITTEN BY THE INSTALLER)
    $Ssh = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh.exe'
    $Key = Join-Path $ConfigDir 'so_vm_status_ed25519'
    $KnownHosts = Join-Path $ConfigDir 'known_hosts'
    $Target = ([IO.File]::ReadAllText((Join-Path $ConfigDir 'target.txt'))).Trim()
    if ($Target -notmatch '^so_host@\d{1,3}(\.\d{1,3}){3}$') { throw "target.txt must be so_host@<IPv4 address>" }
    foreach ($Path in @($Ssh, $Key, $KnownHosts)) { if (-not (Test-Path -LiteralPath $Path)) { throw "missing: $Path" } }

    # THE FACTS (ANY READ ERROR IS SENT, NOT HIDDEN)
    $ErrorList = New-Object System.Collections.Generic.List[string]
    $Base = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64)
    $Restart = [ordered]@{}
    foreach ($Path in $RestartKeyList) {
        try {
            $Sub = $Base.OpenSubKey($Path, $false)
            $Restart[$Path] = ($null -ne $Sub)
            if ($Sub) { $Sub.Close() }
        } catch {
            $Restart[$Path] = $true
            $ErrorList.Add((Get-SoAsciiText "cannot read the restart flag $($Path.Split('\')[-1]) ($($_.Exception.GetType().Name))"))
        }
    }
    $Pause = [ordered]@{}
    try {
        $Sub = $Base.OpenSubKey($PauseKey, $false)
        foreach ($Name in $PauseValueList) {
            $Value = if ($Sub) { $Sub.GetValue($Name, $null) } else { $null }
            if ($null -eq $Value) { $Pause[$Name] = $null }
            elseif ($Value -is [string] -and $Value -match '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,7})?(Z|[+-]\d{2}:\d{2})$') { $Pause[$Name] = $Value }
            else { $Pause[$Name] = $null; $ErrorList.Add((Get-SoAsciiText "cannot read $Name (not a time with a zone)")) }
        }
        if ($Sub) { $Sub.Close() }
    } catch {
        foreach ($Name in $PauseValueList) { $Pause[$Name] = $null }
        $ErrorList.Add((Get-SoAsciiText "cannot read the pause values ($($_.Exception.GetType().Name))"))
    }
    $Base.Close()
    if ($ErrorList.Count -gt 10) { $ErrorList = $ErrorList.GetRange(0, 10) }

    $Object = [ordered]@{
        schema          = 'so-host-status/1'
        host            = ($env:COMPUTERNAME -replace '[^A-Za-z0-9-]', '-')
        written_utc     = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", $Inv)
        restart_pending = $Restart
        pause           = $Pause
        errors          = [object[]]$ErrorList.ToArray()
    }
    $Json = ConvertTo-Json -InputObject $Object -Compress -Depth 4
    if ($ErrorList.Count -eq 0) { $Json = $Json -replace '"errors":null', '"errors":[]' }
    $Bytes = [Text.Encoding]::ASCII.GetBytes($Json)

    # SEND: ssh WITH ITS STANDARD INPUT WRITTEN AS BYTES (NO POWERSHELL PIPE), AT MOST 60 SECONDS
    $Info = New-Object Diagnostics.ProcessStartInfo
    $Info.FileName = $Ssh
    $Info.Arguments = "-i `"$Key`" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes " +
                      "-o UserKnownHostsFile=`"$KnownHosts`" -o ConnectTimeout=20 -o ServerAliveInterval=10 -o ServerAliveCountMax=2 " +
                      "-o LogLevel=ERROR $Target"
    $Info.UseShellExecute = $false
    $Info.RedirectStandardInput = $true
    $Info.RedirectStandardOutput = $true
    $Info.RedirectStandardError = $true
    $Info.CreateNoWindow = $true
    $Process = [Diagnostics.Process]::Start($Info)
    $OutTask = $Process.StandardOutput.ReadToEndAsync()
    $ErrTask = $Process.StandardError.ReadToEndAsync()
    $Process.StandardInput.BaseStream.Write($Bytes, 0, $Bytes.Length)
    $Process.StandardInput.Close()
    if (-not $Process.WaitForExit(60000)) {
        try { $Process.Kill() } catch { }
        throw "ssh did not finish within 60 seconds"
    }
    $Out = ($OutTask.Result + ' ' + $ErrTask.Result).Trim() -replace '\s+', ' '
    if ($Process.ExitCode -eq 0 -and $Out -match '^ok ') { Write-SoResult 0 $Out; exit 0 }
    Write-SoResult 1 "ssh exit $($Process.ExitCode): $(Get-SoAsciiText $Out)"
    exit 1
} catch {
    Write-SoResult 1 (Get-SoAsciiText "$($_.Exception.Message)")
    exit 1
}
