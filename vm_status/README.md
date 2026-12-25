# Status feed to so-vm (Windows Update facts)

Decided 2026-11-23 (workspace project docs: `claude/DESIGN_2026-11-18_linux_vm.md` section 4, handoff of 2026-11-22). Inside the
Linux VM `so-vm` the judge cannot read this host's registry, so its update guard would have nothing to check. Every 5 minutes, as
SYSTEM, this host reads the same facts the Windows runner's guard reads (the two restart flags and the three pause end values) and
sends them over SSH to the VM, where a forced command checks the object and writes `control/host_status/host_status.json`. The
guard on the VM fails closed when that file is missing, malformed or older than 15 minutes, so a stopped feed stops new jobs; it
never starts one.

**Since 2026-12-16** the judge is archived. The VM's health watcher (`so-watch`, every 15 minutes) still reads this file: it warns when the feed stops and
shows when the Windows Update pause ends. So do not switch the task off before the watcher is changed.

| File | Role |
|---|---|
| `write_vm_status.ps1` | the scheduled run: read the facts, send one JSON object, record the answer |
| `install_vm_status.ps1` | copies the script into the configuration folder, creates the key once, writes the VM's address and host key, registers the task |

**Why the task runs a copy.** As with the backup, the task runs `C:\ProgramData\so_vm_status\write_vm_status.ps1`, readable and
writable only by SYSTEM and Administrators. Run `install_vm_status.ps1 ... -Apply` again after every change.

**The key has no passphrase** (the task runs unattended). On the VM it can do one thing: its line in
`/etc/so/ssh/so_host_authorized_keys` carries `from="<this host's tailnet address>",restrict`, and sshd forces the receiver
(`/usr/local/lib/so/so-host-status`) for the account `so_host`, which has no network and no data access beyond that one folder.
Someone who controls this host controls the VM anyway; the key adds nothing to that.

**Status.** `C:\ProgramData\so_vm_status\last_result.txt` (time, exit code, the VM's answer `ok <time>` or `refused: <reason>`),
failures appended to `errors.log` there, and Task Scheduler's last run result (0 accepted, 1 failed). On the VM:
`sudo cat /srv/so/data/control/host_status/host_status.json`.

**Install (administrator Windows PowerShell 5.1):**

    scp so-vm:/etc/ssh/ssh_host_ed25519_key.pub $env:USERPROFILE\Desktop\so-vm_host_ed25519.pub
    .\vm_status\install_vm_status.ps1 -HostKeyFile $env:USERPROFILE\Desktop\so-vm_host_ed25519.pub -VmAddress <so-vm's tailnet address>
    (dry run; then the same with -Apply)

then install `%USERPROFILE%\Desktop\so_vm_status_ed25519.pub` on the VM with `vm/setup_vm.sh --status-key` (workspace
repository), and run the task once: `Start-ScheduledTask -TaskName 'SO VM status'`.
