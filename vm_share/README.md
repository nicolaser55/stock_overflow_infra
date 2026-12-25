# The raw zone, shared read-only with so-vm

Decided 2026-11-29 (workspace project docs; it replaces the nightly quarantine push planned in
`claude/DESIGN_2026-11-18_linux_vm.md` section 8). The ingest on this host stays the only writer of the raw zone
(`<quarantine>\store01_rawzone`). The Linux VM `so-vm` needs that data only when Nicolas refreshes the development view
or runs a holdout evaluation, so it mounts this one folder read-only, for that time only (workspace repository:
`vm/so_raw.sh`, installed as `/usr/local/lib/so/so-raw`). The rest of the VM's quarantine (store02, store03, the
executed pipeline notebooks, the refresh logs) is written on the VM by the refresh itself.

**Since 2026-12-16** the development view and its refresh are archived. Version 2 mounts the same folder with the same tool, while it builds and
checks its data panel.

| File | Role |
|---|---|
| `install_vm_share.ps1` | Removes the old whole-quarantine share of the retired laptop ingest and its account, creates the account `so_vmraw` and the share `so_raw` (read access for that account only, encryption required, no offline caching), gives the account read access on the raw zone only, and reads everything back |

**What protects the share.**
- **Who can connect:** the Tailscale grants. The VM has one grant to this host, port 445 only. The admin devices reach
  everything through their own grant. The built-in Windows Firewall rule "File and Printer Sharing (SMB-In)" stays as it is,
  enabled for the Private profile (the Tailscale adapter), and every LAN adapter is Public. The installer stops if a LAN
  network ever uses a profile that SMB-In is enabled for.
- **What a connection can do:** the share gives `so_vmraw` read access, and NTFS gives it read and execute on the raw zone
  only. Every write is refused, and so is every other folder.
- **The account:** local, in no group, so it may log on over the network but not at the console. It is hidden from the
  sign-in screen and its password never expires. Nicolas generates the password in the password manager and types it
  twice into the installer (hidden). On the VM it is typed once into `so-raw set-credentials` (a root-only file there).
  It is never written into this repository or a document.
- **On the VM:** the mount is read-only, encrypted (SMB 3.1.1), `noexec`, and its files belong to nico with mode 0400,
  inside the nico-only quarantine. Nothing mounts it at boot.

**Install (administrator Windows PowerShell 5.1, from the clone):**

    .\vm_share\install_vm_share.ps1 -QuarantinePath D:\stock_overflow\quarantine
    (dry run; then the same with -Apply)

Run it again after any change to the script. It keeps the account's password unless `-ResetPassword` is given. The SID of
the removed old account is appended to a text file on the Desktop (`-SidOut`).

**Status.**
- On this host: `Get-SmbShare so_raw | Format-List Name,Path,EncryptData,CachingMode` and
  `Get-SmbShareAccess so_raw | Format-List`. While the VM is mounted, `Get-SmbSession` lists its session.
- On the VM: `sudo /usr/local/lib/so/so-raw status`.
