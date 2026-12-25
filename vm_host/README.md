# Start and stop so-vm (VirtualBox on this host)

The Linux VM `so-vm` runs the Stock Overflow judge since 2026-11-29 (workspace project docs:
`claude/DESIGN_2026-11-18_linux_vm.md` sections 2 and 4). These two scripts start and stop it on this host. They run as
nico, **never elevated**: VirtualBox VMs belong to the user who created them, and an elevated window does not see them.

| File | Installed as | Role |
|---|---|---|
| `so-vm-start.ps1` | `C:\Scripts\so-vm-start.ps1` | Run by the logon task "SO VM start" (nico, not elevated): waits 20 s, then `VBoxManage startvm so-vm --type headless` unless it already runs |
| `so-vm-stop.ps1` | `C:\Scripts\so-vm-stop.ps1` | By hand before a snapshot, a host shutdown or a VirtualBox update: ACPI power button, then waits until `VMState="poweroff"` (exit 0); never forces a power-off (exit 1 when the guest does not stop, or ends `saved` or `aborted`) |

Both log to `C:\Scripts\so-vm.log`. The copies in `C:\Scripts` are what runs; after a change here, copy the file there by
hand (normal PowerShell as nico) and compare it line by line:

    Copy-Item .\vm_host\so-vm-stop.ps1 C:\Scripts\so-vm-stop.ps1 -Force
    Compare-Object (Get-Content .\vm_host\so-vm-stop.ps1) (Get-Content C:\Scripts\so-vm-stop.ps1)

(no output = equal; this repository checks `.ps1` files out with CRLF, so the bytes and hashes can differ from a copy with LF).

**Before stopping the VM,** make sure that no backup, panel build or research agent session is running there, then run `so-vm-stop.ps1`. (The judge named
above is archived since 2026-12-16; its `STOP` file stays set.) VM snapshots only with the VM off (`VMState="poweroff"`).

Not here: the Home Assistant dispatcher (`C:\Scripts\ssh-dispatch.ps1`), whose sleep, shutdown and restart commands do
not stop the VM first yet (design section 4: a planned `so-vm-stop` command).
