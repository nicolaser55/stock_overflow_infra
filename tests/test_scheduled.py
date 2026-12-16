import os
import sys
import json
import shutil
import tempfile
import subprocess
from datetime import datetime, timezone, timedelta

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
os.environ["SO_INGEST_TARGET_ROOT"] = tempfile.mkdtemp(prefix="so_scheduled_test_").replace("\\", "/") + "/"
from ingest import config, scheduled

"""
Scheduled Runs (ingest/scheduled.py, scripts/machine/run_scheduled.py): the installed copy, time limits, alerts, reminders, silence, backup

    python tests/test_scheduled.py

No mail is sent: scheduled.send_mail_function is replaced by a list. Jobs are small Python commands.
"""

# DEFINE THE REPOSITORY ROOT
REPO_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# DEFINE THE TEXT THAT MUST NEVER REACH A MAIL
SECRET_STR = "api_key=0123abcd"

# FUNCTION: PRINT A PASSED TEST
def passed(name_str_in):
    print(f"✅ {name_str_in}")

# CLASS: A FAKE CLOCK AND OUTBOX
class Harness:
    def __init__(self):
        self.now_utc, self.mail_list, self.fail_mail_bool = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc), [], False
        scheduled.get_now_utc = lambda: self.now_utc
        scheduled.send_mail_function = self.send
        self.ping_list = []
        scheduled.ping_function = lambda job_str, ok_bool: self.ping_list.append((job_str, ok_bool)) or "sent"
    def send(self, subject_str_in, body_str_in):
        if self.fail_mail_bool:
            raise OSError("no network")
        assert subject_str_in.startswith(scheduled.SUBJECT_PREFIX_STR + " ")
        self.mail_list.append((subject_str_in[len(scheduled.SUBJECT_PREFIX_STR) + 1:], body_str_in))
    def advance(self, hours_in):
        self.now_utc += timedelta(hours=hours_in)
    def take_subject_list(self):
        subject_list = [subject_str for subject_str, _ in self.mail_list]
        self.mail_list = []
        return subject_list

# FUNCTION: MAKE AN INSTALLED COPY (app/ WITH ingest/ AND scripts/, RECORDED) IN A NEW INSTALL ROOT
def make_install_str(job_code_dict_in):
    install_str = tempfile.mkdtemp(prefix="so_install_").replace("\\", "/") + "/"
    app_str = f"{install_str}app/"
    shutil.copytree(f"{REPO_STR}/ingest", f"{app_str}ingest", ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(f"{app_str}scripts/machine")
    shutil.copy(f"{REPO_STR}/scripts/machine/run_scheduled.py", f"{app_str}scripts/machine/run_scheduled.py")
    for name_str, code_str in job_code_dict_in.items():
        with open(f"{app_str}scripts/{name_str}.py", "w", encoding="utf-8") as file:
            file.write(code_str)
    scheduled.write_install_record_dict(app_str, "a" * 40, "b" * 40)
    return install_str

# FUNCTION: ADD TEST JOBS (SCRIPTS IN app/scripts/)
def add_jobs():
    for job_str, timeout_int, silence_value in [("ok_job", 60, 30), ("fail_job", 60, None), ("slow_job", 2, None), ("gateway_job", 60, None), ("noanswer_job", 60, None),
                                                    ("person_job", 60, None), ("problem_job", 60, None)]:
        scheduled.JOB_SPEC_DICT[job_str] = {"label_str": job_str, "script_str": f"scripts/{job_str}.py", "arg_str_list": ["--apply"],
                                            "timeout_seconds_int": timeout_int, "silence_hours_int": silence_value}
    # THE REAL JOBS ARE NOT IN THESE TESTS' SILENCE CHECK (THEY HAVE NO SCRIPT IN THE TEST COPY)
    for job_str in ("news", "fred", "bars", "eodhd", "dividends"):
        scheduled.JOB_SPEC_DICT[job_str]["silence_hours_int"] = None

JOB_CODE_DICT = {
    "ok_job": "import sys, ingest, os; print('rows added: 3'); print('ingest from', os.path.dirname(ingest.__file__)); assert sys.argv[1:] == ['--apply']",
    "fail_job": f"print('checked 2025-03-04 and 2024-12-31; {SECRET_STR}'); raise SystemExit(1)",
    "slow_job": "import time, subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)",
    "gateway_job": "raise SystemExit(3)",
    "noanswer_job": "raise SystemExit(4)",
    "person_job": "print('Needs a person: 1 journal(s)'); raise SystemExit(5)",
    "problem_job": "raise SystemExit(2)",
}

# FUNCTION: A BACKUP STATUS FILE
def write_backup_status_str(folder_str_in, ok_bool_in, ended_utc_in):
    path_str = f"{folder_str_in}last_status.json"
    with open(path_str, "w", encoding="utf-8-sig") as file:
        json.dump({"ok": ok_bool_in, "step": "done" if ok_bool_in else "check", "error": "" if ok_bool_in else "restic check exit 1",
                   "ended_utc": ended_utc_in.isoformat()}, file)
    return path_str

# TEST: A JOB THAT WORKS, THEN FAILS, IS REMINDED, AND RECOVERS
def test_failure_alerts(harness_in, install_str_in, backup_str_in):
    app_str = f"{install_str_in}app/"
    run = lambda job_str: scheduled.run_scheduled_dict(job_str, app_str, sys.executable, backup_str_in)
    result_dict = run("ok_job")
    assert result_dict["exit_code_int"] == 0 and harness_in.take_subject_list() == [], result_dict
    with open(result_dict["log_path_str"], encoding="utf-8") as file:
        log_str = file.read()
    assert "rows added: 3" in log_str and f"ingest from {os.path.abspath(app_str + 'ingest')}" in log_str, log_str
    # FIRST FAILURE: ONE MAIL AT ONCE, WITH THE LOG'S TAIL MASKED (NO DATE ON OR AFTER THE CUT-OFF, NO SECRET)
    result_dict = run("fail_job")
    assert result_dict["exit_code_int"] == 1 and harness_in.mail_list[0][0] == "fail_job FAILED", harness_in.mail_list
    body_str = harness_in.mail_list[0][1]
    assert "exit code 1" in body_str and "2024-12-31" in body_str and "2025-03-04" not in body_str and "0123abcd" not in body_str, body_str
    harness_in.take_subject_list()
    # STILL FAILING: NO MAIL FOR 24 HOURS, THEN A REMINDER
    harness_in.advance(5)
    run("fail_job")
    assert harness_in.take_subject_list() == []
    harness_in.advance(20)
    run("fail_job")
    assert harness_in.take_subject_list() == ["fail_job still failing"]
    # IT WORKS AGAIN: ONE MAIL
    scheduled.JOB_SPEC_DICT["fail_job"]["script_str"] = "scripts/ok_job.py"
    run("fail_job")
    assert harness_in.take_subject_list() == ["fail_job works again"]
    scheduled.JOB_SPEC_DICT["fail_job"]["script_str"] = "scripts/fail_job.py"
    # IB GATEWAY NOT REACHABLE: ONE FAILED RUN (ITS DAILY RESTART) IS NOT REPORTED; TWO IN A ROW ARE, NAMING IT
    run("gateway_job")
    assert harness_in.take_subject_list() == []
    harness_in.advance(1)
    run("gateway_job")
    assert harness_in.mail_list[0][0] == "gateway_job FAILED" and "IB Gateway could not be reached" in harness_in.mail_list[0][1], harness_in.mail_list
    harness_in.take_subject_list()
    # IBKR DID NOT ANSWER: THE SAME GRACE
    run("noanswer_job")
    assert harness_in.take_subject_list() == []
    harness_in.advance(1)
    run("noanswer_job")
    assert harness_in.mail_list[0][0] == "noanswer_job FAILED" and "did not answer" in harness_in.mail_list[0][1], harness_in.mail_list
    harness_in.take_subject_list()
    # THE BAR JOB: "NEEDS A PERSON" (EXIT 5) AND "FINISHED WITH PROBLEMS" (EXIT 2) MAIL AT ONCE, SAYING WHAT TO DO
    run("person_job")
    assert harness_in.mail_list[0][0] == "person_job FAILED" and "needs a person" in harness_in.mail_list[0][1] and "restore_pending_merge.py" in harness_in.mail_list[0][1]
    run("problem_job")
    assert harness_in.mail_list[1][0] == "problem_job FAILED" and "finished with problems" in harness_in.mail_list[1][1], harness_in.mail_list
    harness_in.take_subject_list()
    harness_in.advance(-1)
    # THE REAL BAR JOB: ITS SCRIPT, A LIMIT ABOVE THE STEP SCRIPT'S DOWNLOAD LIMITS, AND A SILENCE LIMIT
    bars_dict = scheduled.JOB_SPEC_DICT["bars"]
    assert bars_dict["script_str"] == "scripts/ingest/run_bar_jobs.py" and bars_dict["timeout_seconds_int"] >= 3 * 25 * 60 and os.path.isfile(f"{REPO_STR}/{bars_dict['script_str']}")
    dividends_dict = scheduled.JOB_SPEC_DICT["dividends"]
    assert dividends_dict["arg_str_list"] == ["--ssga-download", "--apply"] and os.path.isfile(f"{REPO_STR}/{dividends_dict['script_str']}")
    passed("a failure mails at once (IB Gateway after two failed runs), reminds every 24 h, says when it works again; the log tail is masked; "
           "the bar job's exit 5 and 2 say what to do")

# TEST: THE TIME LIMIT ENDS THE WHOLE PROCESS TREE
def test_timeout(harness_in, install_str_in, backup_str_in):
    result_dict = scheduled.run_scheduled_dict("slow_job", f"{install_str_in}app/", sys.executable, backup_str_in)
    assert result_dict["outcome_str"] == "timeout" and result_dict["exit_code_int"] == 1, result_dict
    assert "stopped at its time limit" in harness_in.mail_list[0][1]
    harness_in.take_subject_list()
    if sys.platform != "win32":
        found_str = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        assert "time.sleep(60)" not in found_str, "a child of the job survived the time limit"
    passed("the time limit stops the job and its children, and alerts")

# TEST: SILENCE AND THE BACKUP
def test_silence(harness_in, install_str_in, backup_folder_str_in):
    app_str = f"{install_str_in}app/"
    backup_str = write_backup_status_str(backup_folder_str_in, True, harness_in.now_utc - timedelta(hours=3))
    scheduled.run_scheduled_dict("check", app_str, sys.executable, backup_str)
    assert harness_in.take_subject_list() == []
    # ok_job LAST SUCCEEDED > 30 HOURS AGO AND IS NOT FAILING: SILENCE; THE BACKUP IS NOW TOO OLD TOO
    harness_in.advance(40)
    scheduled.run_scheduled_dict("check", app_str, sys.executable, backup_str)
    subject_list = harness_in.take_subject_list()
    assert sorted(subject_list) == ["silence: backup", "silence: silence_ok_job"], subject_list
    # NOT AGAIN WITHIN 24 HOURS; AGAIN AFTER
    harness_in.advance(2)
    scheduled.run_scheduled_dict("check", app_str, sys.executable, backup_str)
    assert harness_in.take_subject_list() == []
    harness_in.advance(23)
    scheduled.run_scheduled_dict("check", app_str, sys.executable, backup_str)
    assert len(harness_in.take_subject_list()) == 2
    # THE JOB RUNS AND THE BACKUP SUCCEEDS: SILENCE ENDS, A FAILED BACKUP IS REPORTED WITH ITS STEP
    scheduled.run_scheduled_dict("ok_job", app_str, sys.executable, write_backup_status_str(backup_folder_str_in, True, harness_in.now_utc))
    assert harness_in.take_subject_list() == []
    scheduled.run_scheduled_dict("check", app_str, sys.executable, write_backup_status_str(backup_folder_str_in, False, harness_in.now_utc))
    assert harness_in.mail_list[0][0] == "silence: backup" and "failed at step 'check'" in harness_in.mail_list[0][1], harness_in.mail_list
    harness_in.take_subject_list()
    os.remove(backup_str)
    scheduled.run_scheduled_dict("check", app_str, sys.executable, backup_str)
    assert harness_in.take_subject_list() == [], "the same alert key is not repeated within 24 h"
    assert "missing" in scheduled.get_backup_problem_str(backup_str, harness_in.now_utc)
    passed("silence: a job whose runs stopped and an old, failed or missing backup alert, at most once a day")

# TEST: THE COPY IS CHECKED (FILES AND WHERE ingest COMES FROM)
def test_copy(harness_in, install_str_in, backup_str_in):
    app_str = f"{install_str_in}app/"
    assert scheduled.get_copy_problem_str(app_str) == ""
    with open(f"{app_str}ingest/config.py", "a", encoding="utf-8") as file:
        file.write("\n# edited\n")
    assert "1 changed" in scheduled.get_copy_problem_str(app_str)
    result_dict = scheduled.run_scheduled_dict("ok_job", app_str, sys.executable, backup_str_in)
    assert result_dict["outcome_str"] == "broken_copy" and "differs from its record" in harness_in.mail_list[0][1], harness_in.mail_list
    harness_in.take_subject_list()
    scheduled.write_install_record_dict(app_str, "a" * 40, "b" * 40)
    # A COPY WITHOUT ITS OWN ingest: THE VENV'S EDITABLE INSTALL (A CLONE) WOULD BE USED: REFUSED (CI AND THE DESKTOP VENV INSTALL ingest EDITABLE)
    empty_str = tempfile.mkdtemp(prefix="so_install_empty_").replace("\\", "/") + "/app/"
    os.makedirs(empty_str)
    problem_str = scheduled.get_import_problem_str(empty_str, sys.executable)
    assert problem_str and ("imports ingest from" in problem_str or "cannot import ingest" in problem_str), problem_str
    assert scheduled.get_import_problem_str(app_str, sys.executable) == ""
    passed("the copy: an edited file, or ingest imported from anywhere but app/, stops the job and alerts")

# TEST: A MAIL THAT CANNOT BE SENT, THE ALERT TEST, THE WRAPPER SCRIPT
def test_wrapper(harness_in, install_str_in, backup_str_in):
    app_str = f"{install_str_in}app/"
    harness_in.fail_mail_bool = True
    saved_float, scheduled.MAIL_RETRY_SECONDS = scheduled.MAIL_RETRY_SECONDS, 0
    result_dict = scheduled.run_scheduled_dict("gateway_job", app_str, sys.executable, backup_str_in)
    assert result_dict["exit_code_int"] == 2 and result_dict["mail_error_list"], result_dict
    harness_in.fail_mail_bool, scheduled.MAIL_RETRY_SECONDS = False, saved_float
    # ONE GATEWAY GLITCH THAT RECOVERS SENDS NOTHING AT ALL
    scheduled.JOB_SPEC_DICT["glitch_job"] = {**scheduled.JOB_SPEC_DICT["gateway_job"], "label_str": "glitch_job"}
    scheduled.run_scheduled_dict("glitch_job", app_str, sys.executable, backup_str_in)
    scheduled.JOB_SPEC_DICT["glitch_job"]["script_str"] = "scripts/ok_job.py"
    scheduled.run_scheduled_dict("glitch_job", app_str, sys.executable, backup_str_in)
    assert harness_in.take_subject_list() == []
    # THE DELIBERATE FAILURE ALERTS EVERY TIME (NO REMINDER LOGIC)
    for _ in range(2):
        assert scheduled.run_scheduled_dict("alert_test", app_str, sys.executable, backup_str_in)["exit_code_int"] == 1
    assert harness_in.take_subject_list().count("alert test (deliberate failure) FAILED") == 2
    # THE SCRIPT ITSELF (-I): RECORD, STATUS; ingest COMES FROM ITS OWN COPY
    script_str = f"{app_str}scripts/machine/run_scheduled.py"
    result = subprocess.run([sys.executable, "-I", script_str, "--record-install", "--commit", "c" * 40, "--tree", "d" * 40], capture_output=True, text=True, encoding="utf-8", errors="replace",
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert result.returncode == 0 and "imports ingest from" in result.stdout, result.stdout + result.stderr
    result = subprocess.run([sys.executable, "-I", script_str, "--status"], capture_output=True, text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert result.returncode == 0 and "ok_job" in result.stdout and "matches INSTALLED.json" in result.stdout, result.stdout + result.stderr
    # THE MANIFEST OF AN INSTALLED COPY NAMES ITS COMMIT
    from ingest import records
    assert records.get_git_state_dict(app_str) == {"commit_str": "c" * 40, "dirty_bool": False, "installed_bool": True}
    passed("an unsent mail ends with exit 2; the alert test always mails; the script runs its own copy; manifests name the installed commit")

# TEST: THE OUTSIDE HEALTH PING
def test_healthcheck_ping(harness_in, install_str_in, backup_str_in):
    app_str = f"{install_str_in}app/"
    harness_in.ping_list = []
    # A RUN THAT WORKED PINGS; A FAILURE THAT WAS MAILED DOES NOT; THE ALERT TEST NEVER DOES
    scheduled.run_scheduled_dict("ok_job", app_str, sys.executable, backup_str_in)
    scheduled.run_scheduled_dict("fail_job", app_str, sys.executable, backup_str_in)
    scheduled.run_scheduled_dict("alert_test", app_str, sys.executable, backup_str_in)
    assert harness_in.ping_list == [("ok_job", True)], harness_in.ping_list
    # A MAIL THAT COULD NOT BE SENT PINGS /fail: THE OUTSIDE SERVICE IS THEN THE ONLY ONE THAT CAN TELL
    harness_in.fail_mail_bool = True
    saved_float, scheduled.MAIL_RETRY_SECONDS = scheduled.MAIL_RETRY_SECONDS, 0
    harness_in.advance(30)
    result_dict = scheduled.run_scheduled_dict("fail_job", app_str, sys.executable, backup_str_in)
    harness_in.fail_mail_bool, scheduled.MAIL_RETRY_SECONDS = False, saved_float
    assert result_dict["exit_code_int"] == 2 and harness_in.ping_list[-1] == ("fail_job", False), (result_dict, harness_in.ping_list)
    harness_in.take_subject_list()
    # NO LINK STORED: THE REAL PING SAYS SO AND RAISES NOTHING
    assert scheduled.ping_healthcheck_str("no_such_job", True) in ("no link stored",) or scheduled.ping_healthcheck_str("no_such_job", True).startswith("no link read")
    passed("the health ping follows a run that worked or an unsent mail, never a mailed failure or the alert test")

# TEST: AN UNREADABLE STATE IS KEPT ASIDE
def test_state(install_str_in):
    state_str = f"{install_str_in}state/state.json"
    with open(state_str, "w", encoding="utf-8") as file:
        file.write("{broken")
    assert scheduled.read_state_dict(state_str).get("state_reset_bool") and not os.path.exists(state_str)
    assert any(name_str.startswith("state.json.unreadable_") for name_str in os.listdir(f"{install_str_in}state"))
    passed("an unreadable state file is kept aside and a new state starts")

# RUN THE TESTS
if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    # A FIXED CUT-OFF (THE MACHINE'S config/local.toml MAY SET ANOTHER)
    config.PRINT_DATES_BEFORE_STR = "2025-01-01"
    harness = Harness()
    add_jobs()
    install_str = make_install_str(JOB_CODE_DICT)
    backup_folder_str = tempfile.mkdtemp(prefix="so_backup_status_").replace("\\", "/") + "/"
    backup_str = write_backup_status_str(backup_folder_str, True, harness.now_utc)
    test_failure_alerts(harness, install_str, backup_str)
    test_timeout(harness, install_str, write_backup_status_str(backup_folder_str, True, harness.now_utc))
    test_silence(harness, install_str, backup_folder_str)
    test_copy(harness, install_str, write_backup_status_str(backup_folder_str, True, harness.now_utc))
    test_wrapper(harness, install_str, write_backup_status_str(backup_folder_str, True, harness.now_utc))
    test_healthcheck_ping(harness, install_str, write_backup_status_str(backup_folder_str, True, harness.now_utc))
    test_state(install_str)
    print("\nAll scheduled-run tests passed ✅")
