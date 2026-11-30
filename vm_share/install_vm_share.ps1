<#
.SYNOPSIS
    Shares the raw zone of the quarantine read-only with so-vm (share so_raw, local account so_vmraw, encryption required),
    after removing the old whole-quarantine share of the retired laptop ingest and its account. Administrator Windows
    PowerShell 5.1; dry run unless -Apply.

.DESCRIPTION
    Decided 2026-11-29 (workspace project docs; it replaces the nightly quarantine push): the ingest on this host stays the
    only writer of the raw zone, and so-vm mounts that one folder read-only, on demand (workspace repository: vm/so_raw.sh).
    In order (each step is read back; any difference stops the script):
      1. checks: administrator, the quarantine folder and its store01_rawzone, the network profiles and the built-in
         "File and Printer Sharing (SMB-In)" rules: the raw share must not be reachable from the LAN (STOP when SMB-In is
         enabled for a profile that a non-Tailscale network uses). Nothing on the firewall is changed;
      2. the old share (-OldShareName, default stock_overflow_data, which shared the whole quarantine): removed, only if it
         points at the quarantine folder;
      3. the old account (-OldAccount, default data_user): its SID written to -SidOut, its permission entries removed from
         the quarantine folder and every folder up to two levels below it, its profile (if any) and the account removed;
      4. the account -Account (default so_vmraw): created once with the password you type twice (hidden; generate it in
         the password manager first; any password that is not empty, a warning below 12 characters), password never expires, member of no local group (so it may
         log on over the network but not at the console: "Allow log on locally" covers Users and Administrators), hidden
         from the sign-in screen. An existing account keeps its password unless -ResetPassword;
      5. NTFS: read and execute for the account on store01_rawzone, inherited below it; no entry anywhere else in the
         quarantine (read back two levels deep);
      6. the share -ShareName (default so_raw) on store01_rawzone: read access for the account only, EncryptData on, no
         offline caching; read back (exactly one access entry, Read);
      7. the SMB server: SMB1 off and unencrypted access to encrypted shares refused (read, not changed).
    Safe to run again. Prints counts and names only; it reads no file of the raw zone.

.EXAMPLE
    .\vm_share\install_vm_share.ps1 -QuarantinePath D:\stock_overflow\quarantine
    .\vm_share\install_vm_share.ps1 -QuarantinePath D:\stock_overflow\quarantine -Apply
#>
param(
    [Parameter(Mandatory = $true)][string]$QuarantinePath,
    [string]$ShareName = 'so_raw',
    [string]$Account = 'so_vmraw',
    [string]$OldShareName = 'stock_overflow_data',
    [string]$OldAccount = 'data_user',
    [string]$SidOut = (Join-Path $env:USERPROFILE ("Desktop\retired_share_account_sid_{0}.txt" -f (Get-Date -Format 'yyyyMMdd'))),
    [switch]$ResetPassword,
    [switch]$Apply
)
$ErrorActionPreference = 'Stop'
$Enc = New-Object Text.UTF8Encoding $false
$Inv = [Globalization.CultureInfo]::InvariantCulture

function Stop-So([string]$Text) { Write-Host "STOP: $Text"; exit 1 }
function Write-Ok([string]$Text) { Write-Host "OK    $Text" }
function Get-SoSid([string]$Name) {
    $User = Get-LocalUser -Name $Name -ErrorAction SilentlyContinue
    if ($User) { return $User.SID.Value }
    return $null
}
# The access entries of a path that belong to one SID (explicit and inherited), from Get-Acl
function Get-SoAceList([string]$Path, [string]$Sid) {
    $Acl = Get-Acl -LiteralPath $Path
    return @($Acl.Access | Where-Object {
        $Id = $_.IdentityReference
        try { $Id.Translate([Security.Principal.SecurityIdentifier]).Value -eq $Sid } catch { "$Id" -eq $Sid }
    })
}
# The quarantine folder and every folder up to two levels below it (fail closed: a folder that cannot be listed stops)
function Get-SoFolderList([string]$Root) {
    $ListErr = @()
    $Level1 = @(Get-ChildItem -LiteralPath $Root -Directory -Force -ErrorAction SilentlyContinue -ErrorVariable +ListErr)
    $Level2 = @($Level1 | ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -Directory -Force -ErrorAction SilentlyContinue -ErrorVariable +ListErr })
    if ($ListErr.Count -gt 0) { Stop-So "$($ListErr.Count) folder(s) under the quarantine could not be listed" }
    return @((Get-Item -LiteralPath $Root).FullName) + @($Level1 | ForEach-Object { $_.FullName }) + @($Level2 | ForEach-Object { $_.FullName })
}

# 1. CHECKS -------------------------------------------------------------------------------------------------------------
$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $IsAdmin) { Stop-So "run this in an administrator PowerShell" }
if (-not (Test-Path -LiteralPath $QuarantinePath -PathType Container)) { Stop-So "$QuarantinePath is not a folder" }
$QuarantinePath = (Resolve-Path -LiteralPath $QuarantinePath).Path.TrimEnd('\')
$RawPath = Join-Path $QuarantinePath 'store01_rawzone'
if (-not (Test-Path -LiteralPath $RawPath -PathType Container)) { Stop-So "$QuarantinePath has no store01_rawzone folder" }
if ($Account -notmatch '^[A-Za-z0-9_.-]{1,20}$' -or $ShareName -notmatch '^[A-Za-z0-9_-]{1,64}$') { Stop-So "plain account and share names only" }
$Qualified = "$env:COMPUTERNAME\$Account"

# The LAN must not reach SMB: no enabled SMB-In rule for a profile that a non-Tailscale network uses
$ProfileList = @(Get-NetConnectionProfile)
$SmbInList = @(Get-NetFirewallRule -DisplayGroup 'File and Printer Sharing' -ErrorAction SilentlyContinue |
               Where-Object { $_.DisplayName -eq 'File and Printer Sharing (SMB-In)' -and "$($_.Direction)" -eq 'Inbound' -and "$($_.Enabled)" -eq 'True' })
$SmbInProfileText = (@($SmbInList | ForEach-Object { "$($_.Profile)" }) -join ', ')
Write-Host "Networks: $((@($ProfileList | ForEach-Object { "$($_.InterfaceAlias) $($_.NetworkCategory)" }) -join '; '))"
Write-Host "SMB-In enabled for: $(if ($SmbInProfileText) { $SmbInProfileText } else { 'no profile' })"
foreach ($P in $ProfileList) {
    if ($P.InterfaceAlias -like 'Tailscale*') { continue }
    $Category = "$($P.NetworkCategory)"
    if ($Category -eq 'DomainAuthenticated') { $Category = 'Domain' }
    foreach ($Rule in $SmbInList) {
        if ("$($Rule.Profile)" -match "Any|$Category") {
            Stop-So "the network '$($P.InterfaceAlias)' is $($P.NetworkCategory) and SMB-In is enabled for that profile: the LAN could reach the share. Make that network Public, then run this again"
        }
    }
}
Write-Ok "the LAN cannot reach SMB (no SMB-In rule for a non-Tailscale network's profile); Tailscale grants decide who reaches it"

# 2.-3. THE OLD SHARE AND ACCOUNT ---------------------------------------------------------------------------------------
$OldShare = Get-SmbShare -Name $OldShareName -ErrorAction SilentlyContinue
$OldSid = Get-SoSid $OldAccount
$FolderList = Get-SoFolderList $QuarantinePath
$OldEntryFolderList = @()
if ($OldSid) { $OldEntryFolderList = @($FolderList | Where-Object { (Get-SoAceList $_ $OldSid | Where-Object { -not $_.IsInherited }).Count -gt 0 }) }
$NewUser = Get-LocalUser -Name $Account -ErrorAction SilentlyContinue
$NewShare = Get-SmbShare -Name $ShareName -ErrorAction SilentlyContinue

Write-Host "`nPlan:"
if ($OldShare) {
    Write-Host "  remove the share $OldShareName (path $($OldShare.Path); access: $((@(Get-SmbShareAccess -Name $OldShareName | ForEach-Object { "$($_.AccountName) $($_.AccessRight)" }) -join ', ')))"
} else { Write-Host "  the share ${OldShareName}: not there" }
if ($OldSid) {
    Write-Host "  remove the account $OldAccount (SID $OldSid, written to $SidOut first); its own entries on $($OldEntryFolderList.Count) folder(s) of the quarantine removed"
} else { Write-Host "  the account ${OldAccount}: not there" }
Write-Host "  account ${Qualified}: $(if ($NewUser) { if ($ResetPassword) { 'exists; new password' } else { 'exists; password kept' } } else { 'create (you type the password twice)' }); member of no group; hidden from the sign-in screen"
Write-Host "  NTFS: read and execute for $Account on $RawPath (inherited below), nothing elsewhere"
Write-Host "  share ${ShareName}: $(if ($NewShare) { "exists (path $($NewShare.Path)); access and settings corrected" } else { 'create' }) on $RawPath, read access for $Account only, encryption required"
if (-not $Apply) { Write-Host "`n[DRY RUN] Nothing changed. Re-run with -Apply."; exit 0 }

Write-Host ""
if ($OldShare) {
    if ($OldShare.Path.TrimEnd('\') -ne $QuarantinePath) { Stop-So "the share $OldShareName points to $($OldShare.Path), not to the quarantine; remove it by hand if it should go" }
    Remove-SmbShare -Name $OldShareName -Force
    if (Get-SmbShare -Name $OldShareName -ErrorAction SilentlyContinue) { Stop-So "the share $OldShareName is still there" }
    Write-Ok "share $OldShareName removed"
}
if ($OldSid) {
    $Line = "{0} {1} {2} (retired with the laptop ingest; stock_overflow_infra/vm_share)" -f (Get-Date).ToString('yyyy-MM-dd HH:mm', $Inv), $OldAccount, $OldSid
    [IO.File]::AppendAllText($SidOut, "$Line`r`n", $Enc)
    Write-Ok "SID of $OldAccount written to $SidOut"
    foreach ($Folder in $OldEntryFolderList) {
        icacls $Folder /remove "*$OldSid" | Out-Null
        if ($LASTEXITCODE -ne 0) { Stop-So "could not remove the entries of $OldAccount from $Folder" }
    }
    $Left = @($FolderList | Where-Object { (Get-SoAceList $_ $OldSid).Count -gt 0 })
    if ($Left.Count -gt 0) { Stop-So "entries of $OldAccount are left on $($Left.Count) folder(s), first: $($Left[0])" }
    Write-Ok "no entry of $OldAccount on the quarantine or the folders two levels below it ($($FolderList.Count) folders read)"
    $OldProfile = Get-CimInstance Win32_UserProfile -ErrorAction SilentlyContinue | Where-Object { $_.SID -eq $OldSid }
    if ($OldProfile) {
        if ($OldProfile.Loaded) { Stop-So "the profile of $OldAccount is loaded; sign it out (or wait) and run this again" }
        $OldProfile | Remove-CimInstance
        Write-Ok "profile of $OldAccount removed"
    }
    Remove-LocalUser -SID $OldSid
    if (Get-SoSid $OldAccount) { Stop-So "the account $OldAccount is still there" }
    Write-Ok "account $OldAccount removed"
}

# 4. THE ACCOUNT --------------------------------------------------------------------------------------------------------
function Read-SoPassword {
    $First = Read-Host "Password for $Account (from the password manager; not shown)" -AsSecureString
    $Second = Read-Host "The same again" -AsSecureString
    $B1 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($First)
    $B2 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Second)
    try {
        $P1 = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($B1)
        $P2 = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($B2)
        if ($P1 -cne $P2) { Stop-So "the two passwords differ; nothing changed for $Account" }
        if ($P1.Length -eq 0) { Stop-So "no password given (Windows refuses network logons with an empty password); nothing changed for $Account" }
        if ($P1.Length -lt 12) { Write-Host "      note: the password has $($P1.Length) characters; 12 or more is safer (accepted)" }
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($B1)
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($B2)
        $P1 = $null; $P2 = $null
    }
    return $First
}
if (-not $NewUser) {
    $Secure = Read-SoPassword
    New-LocalUser -Name $Account -Password $Secure -PasswordNeverExpires -UserMayNotChangePassword -AccountNeverExpires `
        -Description 'Stock Overflow: so-vm reads the raw zone (share so_raw, read-only)' | Out-Null
    $Secure = $null
    Write-Ok "account $Qualified created"
} elseif ($ResetPassword) {
    $Secure = Read-SoPassword
    Set-LocalUser -Name $Account -Password $Secure
    $Secure = $null
    Write-Ok "password of $Qualified set"
}
Set-LocalUser -Name $Account -PasswordNeverExpires $true -UserMayChangePassword $false -AccountNeverExpires
Enable-LocalUser -Name $Account
$NewSid = Get-SoSid $Account
# Member of no local group (New-LocalUser adds it to none; an earlier membership is removed). The groups are read from the
# account's side (ADSI): Get-LocalGroupMember fails on groups that still list deleted accounts' SIDs
function Get-SoGroupNameList {
    $Adsi = [ADSI]"WinNT://$env:COMPUTERNAME/$Account,user"
    return @($Adsi.psbase.Invoke('Groups') | ForEach-Object { $_.GetType().InvokeMember('Name', 'GetProperty', $null, $_, $null) })
}
foreach ($GroupName in @(Get-SoGroupNameList)) {
    Remove-LocalGroupMember -Group $GroupName -Member $Account
    Write-Host "      removed $Account from the group $GroupName"
}
$GroupLeft = @(Get-SoGroupNameList)
if ($GroupLeft.Count -gt 0) { Stop-So "$Account is still in the group $($GroupLeft[0])" }
# Hidden from the sign-in screen
$HideKey = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList'
if (-not (Test-Path $HideKey)) { New-Item -Path $HideKey -Force | Out-Null }
New-ItemProperty -Path $HideKey -Name $Account -PropertyType DWord -Value 0 -Force | Out-Null
$U = Get-LocalUser -Name $Account
if (-not $U.Enabled -or $U.PasswordExpires -or $U.UserMayChangePassword) { Stop-So "$Account did not read back as enabled, password never expiring, not changeable by the user" }
Write-Ok "account ${Qualified}: enabled, password never expires, in no local group, hidden from the sign-in screen (SID $NewSid)"

# 5. NTFS ---------------------------------------------------------------------------------------------------------------
icacls $RawPath /grant:r "*${NewSid}:(OI)(CI)RX" | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-So "could not grant $Account read access on $RawPath" }
$RawAce = @(Get-SoAceList $RawPath $NewSid)
$Explicit = @($RawAce | Where-Object { -not $_.IsInherited })
$WriteRights = [Security.AccessControl.FileSystemRights]'Write, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
if ($Explicit.Count -ne 1 -or $Explicit[0].AccessControlType -ne 'Allow' -or ($Explicit[0].FileSystemRights -band $WriteRights) -ne 0 -or
    $Explicit[0].InheritanceFlags -ne 'ContainerInherit, ObjectInherit') {
    Stop-So "the entry of $Account on $RawPath did not read back as one inherited read-and-execute allow entry"
}
$Elsewhere = @($FolderList | Where-Object {
    $_ -ne $RawPath -and -not $_.StartsWith($RawPath + '\', [StringComparison]::OrdinalIgnoreCase) -and (Get-SoAceList $_ $NewSid).Count -gt 0 })
if ($Elsewhere.Count -gt 0) { Stop-So "$Account has an entry outside store01_rawzone, first: $($Elsewhere[0])" }
Write-Ok "NTFS: $Account may read and list $RawPath and below ($($Explicit[0].FileSystemRights)), nothing else in the quarantine"

# 6. THE SHARE ----------------------------------------------------------------------------------------------------------
if ($NewShare -and $NewShare.Path.TrimEnd('\') -ne $RawPath) { Stop-So "the share $ShareName exists and points to $($NewShare.Path)" }
if (-not $NewShare) {
    New-SmbShare -Name $ShareName -Path $RawPath -ReadAccess $Qualified -EncryptData $true -CachingMode None `
        -Description 'Stock Overflow raw zone for so-vm (read-only)' | Out-Null
    Write-Ok "share $ShareName created"
}
Set-SmbShare -Name $ShareName -EncryptData $true -CachingMode None -Force
foreach ($Entry in @(Get-SmbShareAccess -Name $ShareName)) {
    if ($Entry.AccountName -ne $Qualified) { Revoke-SmbShareAccess -Name $ShareName -AccountName $Entry.AccountName -Force | Out-Null; Write-Host "      removed $($Entry.AccountName) from the share" }
}
Grant-SmbShareAccess -Name $ShareName -AccountName $Qualified -AccessRight Read -Force | Out-Null
$ShareAccess = @(Get-SmbShareAccess -Name $ShareName)
$S = Get-SmbShare -Name $ShareName
if ($ShareAccess.Count -ne 1 -or $ShareAccess[0].AccountName -ne $Qualified -or "$($ShareAccess[0].AccessRight)" -ne 'Read' -or
    "$($ShareAccess[0].AccessControlType)" -ne 'Allow') { Stop-So "the share's access did not read back as Read for $Qualified only" }
if (-not $S.EncryptData -or $S.Path.TrimEnd('\') -ne $RawPath) { Stop-So "the share did not read back with encryption on and the raw zone as its path" }
Write-Ok "share ${ShareName}: $RawPath, Read for $Qualified only, EncryptData $($S.EncryptData), caching $($S.CachingMode)"

# 7. THE SMB SERVER (READ ONLY) -----------------------------------------------------------------------------------------
$Server = Get-SmbServerConfiguration
if ($Server.EnableSMB1Protocol) { Stop-So "SMB1 is enabled on this host; turn it off first (Windows Features: SMB 1.0/CIFS File Sharing Support)" }
if (-not $Server.RejectUnencryptedAccess) { Stop-So "RejectUnencryptedAccess is off: an old client could read the encrypted share in clear" }
Write-Ok "SMB server: SMB1 off, unencrypted access to encrypted shares refused"
Write-Host "`nNext (on so-vm, as nico): sudo /usr/local/lib/so/so-raw set-credentials, then sudo /usr/local/lib/so/so-raw mount"
exit 0
