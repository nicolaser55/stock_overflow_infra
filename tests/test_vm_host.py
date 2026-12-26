"""
Tests of vm_host/so-vm-start.ps1 with a fake VBoxManage in a temporary folder: no VirtualBox and no scheduled task is touched.
They need PowerShell (powershell.exe on Windows, else pwsh); without it they are skipped, and the output says so.
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT_STR = os.path.join(ROOT_STR, "vm_host", "so-vm-start.ps1")
SHELL_STR = shutil.which("powershell") or shutil.which("pwsh")

# THE FAKE VBoxManage: "running" IS A FILE; startvm CREATES IT, FAILS, OR STARTS A VM THAT DIES AT ONCE (THE FILE mode SAYS WHICH)
FAKE_STR = """
import os, sys
folder_str = os.path.dirname(os.path.abspath(__file__))
running_str = os.path.join(folder_str, "running")
if sys.argv[1] == "list":
    print('"other-vm" {1}')
    if os.path.exists(running_str):
        print('"so-vm" {2}')
else:
    open(os.path.join(folder_str, "start_count"), "a").write("x")
    mode_str = open(os.path.join(folder_str, "mode")).read()
    if mode_str == "fail":
        sys.exit(1)
    if mode_str == "ok":
        open(running_str, "w").close()
"""


# FUNCTION: A FOLDER WITH THE FAKE, WHICH BEHAVES AS mode_str_in SAYS
def make_folder(folder_str_in, mode_str_in):
    with open(os.path.join(folder_str_in, "fake.py"), "w") as file_obj:
        file_obj.write(FAKE_STR)
    set_mode(folder_str_in, mode_str_in)
    fake_str = os.path.join(folder_str_in, "vbox.cmd" if os.name == "nt" else "vbox.sh")
    with open(fake_str, "w") as file_obj:
        file_obj.write(f'@"{sys.executable}" "%~dp0fake.py" %*\n' if os.name == "nt"
                       else f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/fake.py" "$@"\n')
    os.chmod(fake_str, 0o755)
    return fake_str


# FUNCTION: CHANGE WHAT startvm DOES
def set_mode(folder_str_in, mode_str_in):
    with open(os.path.join(folder_str_in, "mode"), "w") as file_obj:
        file_obj.write(mode_str_in)


# FUNCTION: RUN THE SCRIPT, RETURN ITS EXIT CODE AND HOW OFTEN startvm RAN SO FAR
def run_start(folder_str_in, fake_str_in, sign_in_str_in=None):
    arg_list = [SHELL_STR, "-NoProfile", "-NonInteractive"] + (["-ExecutionPolicy", "Bypass"] if os.name == "nt" else [])
    arg_list += ["-File", SCRIPT_STR, "-WaitSeconds", "0", "-SettleSeconds", "0", "-Folder", folder_str_in, "-VBoxManage", fake_str_in]
    if sign_in_str_in:
        arg_list += ["-Auto", "-SignInId", sign_in_str_in]
    code_int = subprocess.run(arg_list, capture_output=True, timeout=120).returncode
    count_str = os.path.join(folder_str_in, "start_count")
    return code_int, os.path.getsize(count_str) if os.path.exists(count_str) else 0


# TEST: A FAILED START IS TRIED AGAIN, AND AFTER ONE SUCCESS A VM STOPPED ON PURPOSE STAYS OFF UNTIL THE NEXT SIGN-IN
def test_auto_retries_until_up_once():
    with tempfile.TemporaryDirectory() as folder_str:
        fake_str = make_folder(folder_str, "fail")
        assert run_start(folder_str, fake_str, "boot1 logon1") == (1, 1)
        set_mode(folder_str, "dies")
        assert run_start(folder_str, fake_str, "boot1 logon1") == (1, 2)
        set_mode(folder_str, "ok")
        assert run_start(folder_str, fake_str, "boot1 logon1") == (0, 3)
        assert run_start(folder_str, fake_str, "boot1 logon1") == (0, 3)
        os.remove(os.path.join(folder_str, "running"))
        assert run_start(folder_str, fake_str, "boot1 logon1") == (0, 3)
        assert run_start(folder_str, fake_str, "boot1 logon2") == (0, 4)


# TEST: BY HAND IT ALWAYS STARTS A VM THAT IS OFF, AND LEAVES A RUNNING ONE ALONE
def test_by_hand():
    with tempfile.TemporaryDirectory() as folder_str:
        fake_str = make_folder(folder_str, "ok")
        assert run_start(folder_str, fake_str, "boot1 logon1") == (0, 1)
        assert run_start(folder_str, fake_str) == (0, 1)
        os.remove(os.path.join(folder_str, "running"))
        assert run_start(folder_str, fake_str) == (0, 2)


if __name__ == "__main__":
    if not SHELL_STR:
        print("SKIPPED: no PowerShell here, so-vm-start.ps1 was not tested")
        sys.exit(0)
    for test_func in (test_auto_retries_until_up_once, test_by_hand):
        test_func()
        print(f"\u2705 {test_func.__name__}")
