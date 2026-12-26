# Start and stop so-vm (VirtualBox on this host)

The Linux VM `so-vm` runs the Stock Overflow judge since 2026-11-29 (workspace project docs:
`claude/DESIGN_2026-11-18_linux_vm.md` sections 2 and 4). These two scripts start and stop it on this host. They run as
nico, **never elevated**: VirtualBox VMs belong to the user who created them, and an elevated window does not see them.

| File | Installed as | Role |
|---|---|---|
| `so-vm-start.ps1` | `C:\Scripts\so-vm-start.ps1` | Run by the task "SO VM start" (nico, not elevated) at sign-in and then every 5 minutes for 2 hours, with `-Auto`: starts so-vm (`VBoxManage startvm so-vm --type headless`) until it has been up once in this sign-in, then leaves it alone. By hand, without `-Auto`, it starts so-vm whenever it is off |
| `so-vm-stop.ps1` | `C:\Scripts\so-vm-stop.ps1` | By hand before a snapshot, a host shutdown or a VirtualBox update: ACPI power button, then waits until `VMState="poweroff"` (exit 0); never forces a power-off (exit 1 when the guest does not stop, or ends `saved` or `aborted`) |

Both log to `C:\Scripts\so-vm.log`. The copies in `C:\Scripts` are what runs; after a change here, install them and the task again (normal
PowerShell as nico; the old scripts and task are kept in a folder next to them):

    .\vm_host\install_so_vm_start.ps1            # dry run
    .\vm_host\install_so_vm_start.ps1 -Apply

**Why it repeats (2026-12-26).** The task used to run once, at sign-in. After a restart that day the one run was interrupted, and so-vm stayed off for four
hours. Nothing starts so-vm before nico signs in, so after a power cut somebody must still sign in. A VM stopped on purpose stays off: `-Auto` remembers
in `so-vm-started.txt` that this sign-in already had it running.

**Before stopping the VM,** make sure that no backup, panel build or research agent session is running there, then run `so-vm-stop.ps1`. (The judge named
above is archived since 2026-12-16; its `STOP` file stays set.) VM snapshots only with the VM off (`VMState="poweroff"`).

Not here: the Home Assistant dispatcher (`C:\Scripts\ssh-dispatch.ps1`), whose sleep, shutdown and restart commands do
not stop the VM first yet (design section 4: a planned `so-vm-stop` command).
