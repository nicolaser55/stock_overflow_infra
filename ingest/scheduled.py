import os
import sys
import ssl
import json
import time
import socket
import hashlib
import smtplib
import subprocess
import urllib.request
from email.message import EmailMessage
from datetime import datetime, timezone, timedelta
# IMPORT THE CONFIGURATION AND THE RUN RECORDS
from ingest import config
from ingest.records import write_json_atomic, redact_str, get_run_id_str

"""
Scheduled Runs: the wrapper that Task Scheduler starts, its alerts and its silence check

Task Scheduler runs an INSTALLED COPY of this repository (scheduled/install_scheduled.ps1), never the clone, so a scheduled run never
runs whatever branch the clone has checked out:

    <install root>/app/        the files of one commit (git archive), its config/local.toml, and INSTALLED.json (commit, tree, file hashes)
    <install root>/venv/       its own Python 3.12 venv: the requirements and ibapi only, this package NOT installed in it
    <install root>/state/      state.json: per job, the last run, the last success, since when it fails, when it last alerted
    <install root>/logs/       one log per run (the job's own output, already counts only), kept LOG_KEEP_DAYS days

One run (scripts/machine/run_scheduled.py --job <job>):
    1. checks the copy: every file listed in INSTALLED.json still has its hash, and the job's Python imports ingest from app/ (never from a
       clone's editable install);
    2. runs the job's script in a child process with a time limit (the whole process tree is stopped when it is reached), its output in the
       run's log;
    3. e-mails on a failure (non-zero exit, time limit, a broken copy): at once when the job was fine before, then a reminder every
       REMINDER_HOURS while it keeps failing, and once when it works again;
    4. checks for silence, whatever the job: a job whose last success is older than its limit while no failure is being reported (its runs
       stopped happening), and the nightly Windows backup (backup/run_backup.ps1's last_status.json: missing, failed, or too old). Each silence
       alert repeats at most every REMINDER_HOURS.

Nothing runs while nobody is signed in (the tasks run "only when logged on"): after a reboot, the check task alerts at the next sign-in about
what was missed. A mail that cannot be sent is written in the run's log and makes the run end with exit code 2 (Task Scheduler's last result).

Outside health ping (added 2026-12-16): the tasks run only while nico is signed in, so a machine that is off, restarting or signed out
sends nothing at all. Each job whose link is stored (scripts/machine/store_healthcheck_url.py; Credential Manager, user
healthcheck_<job>_url) calls it after a run that worked, and calls <link>/fail when an alert could not be sent. healthchecks.io mails when a
call does not arrive in time. A failure that was mailed pings nothing (the mail already says it; the missing call says it again later).

Mail: through smtp.gmail.com:465 (TLS) with the bot address and its app password, read from this account's Windows Credential Manager
(scripts/machine/store_alert_mail.py). Neither is ever written to a file, a log or a manifest. A mail holds counts, durations and run ids only:
the tail of the run's log is masked again (no date on or after print_dates_before, no account id, no secret).
"""

"""
Settings
"""

# DEFINE THE CREDENTIAL MANAGER ENTRIES (SERVICE, USER NAME); THE SAME SERVICE AS THE FRED KEY
KEYRING_SERVICE_STR = "stock_overflow_infra"
MAIL_FROM_USER_STR = "alert_mail_from"
MAIL_SECRET_USER_STR = "alert_mail_app_password"
MAIL_TO_USER_STR = "alert_mail_to"
# DEFINE THE MAIL SERVER (GMAIL, IMPLICIT TLS) AND THE ATTEMPTS
SMTP_HOST_STR, SMTP_PORT_INT, SMTP_TIMEOUT_SECONDS = "smtp.gmail.com", 465, 30
MAIL_ATTEMPT_COUNT, MAIL_RETRY_SECONDS = 3, 20
# DEFINE THE SUBJECT PREFIX
SUBJECT_PREFIX_STR = "[SO infra]"
# DEFINE THE CREDENTIAL MANAGER USER OF A JOB'S HEALTH PING LINK (SAME SERVICE), AND THE PING TIME LIMIT (seconds)
HEALTHCHECK_USER_FORMAT_STR = "healthcheck_{job}_url"
HEALTHCHECK_TIMEOUT_SECONDS = 15
# DEFINE HOW OFTEN AN ALERT THAT STILL HOLDS IS REPEATED (hours)
REMINDER_HOURS = 24
# DEFINE HOW LONG RUN LOGS ARE KEPT (days) AND HOW MANY LOG LINES A MAIL QUOTES
LOG_KEEP_DAYS = 60
MAIL_TAIL_LINE_COUNT = 40
# DEFINE THE BACKUP STATUS LIMIT (hours since the last backup ended; the backup runs nightly)
BACKUP_SILENCE_HOURS = 30
# DEFINE THE EXIT CODE A SCRIPT USES WHEN IB GATEWAY CANNOT BE REACHED (SIGNED OUT, CLOSED, API OFF), AND HOW LONG THAT MAY LAST BEFORE IT
# ALERTS (minutes): IB GATEWAY'S DAILY RESTART MAKES ONE HOURLY RUN FAIL NOW AND THEN; TWO FAILED RUNS IN A ROW ALERT
GATEWAY_EXIT_CODE_INT = 3
GATEWAY_GRACE_MINUTES = 50
# DEFINE THE EXIT CODE OF "CONNECTED, BUT IBKR DID NOT ANSWER" (TIMEOUTS ONLY): THE SAME GRACE (SEEN 2026-12-11, ONE HOURLY RUN)
NO_ANSWER_EXIT_CODE_INT = 4
# DEFINE THE EXIT CODE OF "A PERSON MUST LOOK FIRST, NOTHING WAS RUN" (THE BAR RUN: AN INTERRUPTED MERGE'S JOURNAL, OR A MERGE LOCK LEFT BEHIND)
NEEDS_PERSON_EXIT_CODE_INT = 5

# DEFINE THE JOBS: script (relative to app/), arguments, time limit (seconds), silence limit (hours since the last success; None = not checked)
JOB_SPEC_DICT = {
    "news": {"label_str": "IBKR news", "script_str": "scripts/ingest/download_ibkr_news.py", "arg_str_list": ["--apply"],
             "timeout_seconds_int": 50 * 60, "silence_hours_int": 26},
    "fred": {"label_str": "FRED (DTB3, DGS10)", "script_str": "scripts/ingest/download_fred_series.py", "arg_str_list": ["--apply"],
             "timeout_seconds_int": 20 * 60, "silence_hours_int": 50},
    # DAILY AFTER 06:00 NEW YORK: DOWNLOADS AND ADD-ONLY MERGES (scripts/ingest/run_bar_jobs.py). THE LIMIT IS THE LAST RESORT: THE STEP SCRIPT
    # STOPS A DOWNLOAD AFTER 25 MINUTES ITSELF AND NEVER STOPS A MERGE, SO THIS LIMIT ONLY ENDS A MERGE THAT HANGS (ITS JOURNAL THEN STOPS THE NEXT RUN)
    "bars": {"label_str": "IBKR bars (SPY, VIX, VIX3M)", "script_str": "scripts/ingest/run_bar_jobs.py", "arg_str_list": [],
             "timeout_seconds_int": 90 * 60, "silence_hours_int": 50},
    # DAILY AFTER 06:00 NEW YORK: EODHD US STOCKS (SYMBOL LISTS, THE NEW BULK SESSIONS, THEN THE BACKFILL UNTIL ITS 50 MINUTES OR THE DAY'S CALLS
    # ARE USED; THE FIRST DAYS FINISH THE BACKFILL, LATER DAYS COST ABOUT 310 CALLS AND A MINUTE OR TWO)
    "eodhd": {"label_str": "EODHD US stocks", "script_str": "scripts/ingest/download_eodhd_us.py", "arg_str_list": ["--apply", "--max-minutes", "50"],
              "timeout_seconds_int": 75 * 60, "silence_hours_int": 50},
    # WEEKLY: STATE STREET'S WORKBOOK FETCHED, CROSS-CHECKED AGAINST YAHOO, NEW SPY ROWS ADDED (SPY PAYS QUARTERLY; A WEEK'S DELAY CHANGES NO CLOCK:
    # A FIRST-SEEN ROW IS AVAILABLE AT ITS EX-DATE OPEN WHENEVER IT IS FETCHED). SILENCE: TWO MISSED WEEKS
    "dividends": {"label_str": "SPY dividends (State Street)", "script_str": "scripts/ingest/import_spy_dividends.py", "arg_str_list": ["--ssga-download", "--apply"],
                  "timeout_seconds_int": 15 * 60, "silence_hours_int": 15 * 24},
    # ONLY THE CHECKS (SILENCE, BACKUP, THE COPY): NO SCRIPT
    "check": {"label_str": "silence and backup check", "script_str": "", "arg_str_list": [], "timeout_seconds_int": 0, "silence_hours_int": None},
    # A DELIBERATE FAILURE (THE ALERT TEST): ALWAYS ALERTS, NEVER REMINDS, NOT IN THE SILENCE CHECK
    "alert_test": {"label_str": "alert test (deliberate failure)", "script_str": "", "arg_str_list": [], "timeout_seconds_int": 60,
                   "silence_hours_int": None, "child_code_str": "import sys; print('deliberate failure of the alert test'); sys.exit(7)"},
}

# FUNCTION: GET THE CURRENT UTC TIME (TESTS REPLACE IT)
def get_now_utc():
    return datetime.now(timezone.utc)

"""
The Installed Copy
"""

# FUNCTION: GET THE FOLDERS OF AN INSTALLATION FROM ITS app/ FOLDER
def get_layout_dict(app_root_str_in):
    """
    Args:
        app_root_str_in (str): The app/ folder (the copy of the repository)

    Returns:
        dict: app, install root, state file, log folder, record file (all with "/")
    """
    app_str = config.get_folder_str(os.path.abspath(app_root_str_in))
    install_str = config.get_folder_str(os.path.dirname(app_str.rstrip("/")))
    return {"app_str": app_str, "install_str": install_str, "state_file_str": f"{install_str}state/state.json", "log_str": f"{install_str}logs/",
            "record_file_str": f"{app_str}INSTALLED.json"}

# FUNCTION: HASH ONE FILE
def get_sha256_str(file_path_str_in):
    digest = hashlib.sha256()
    with open(file_path_str_in, "rb") as file:
        for chunk_bytes in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk_bytes)
    return digest.hexdigest()

# FUNCTION: LIST THE FILES OF THE COPY THAT THE RECORD COVERS
def get_app_file_str_list(app_str_in):
    """
    Args:
        app_str_in (str): app/ folder with "/"

    Returns:
        list[str]: Relative paths with "/" (caches and the record itself left out)
    """
    file_str_list = []
    for folder_str, dir_list, name_list in os.walk(app_str_in):
        dir_list[:] = [name_str for name_str in dir_list if name_str != "__pycache__"]
        for name_str in name_list:
            relative_str = os.path.relpath(os.path.join(folder_str, name_str), app_str_in).replace("\\", "/")
            if relative_str != "INSTALLED.json" and not relative_str.endswith(".pyc"):
                file_str_list.append(relative_str)
    return sorted(file_str_list)

# FUNCTION: WRITE THE RECORD OF AN INSTALLATION (CALLED BY THE INSTALLER, ONCE, RIGHT AFTER THE COPY)
def write_install_record_dict(app_root_str_in, commit_str_in, tree_str_in):
    """
    Args:
        app_root_str_in (str): app/ folder
        commit_str_in, tree_str_in (str): The commit and tree the copy was made from

    Returns:
        dict: The record written to app/INSTALLED.json
    """
    layout_dict = get_layout_dict(app_root_str_in)
    record_dict = {"commit_str": commit_str_in, "tree_str": tree_str_in, "installed_utc": get_now_utc().isoformat(timespec="seconds"),
                   "file_sha256_dict": {path_str: get_sha256_str(layout_dict["app_str"] + path_str) for path_str in get_app_file_str_list(layout_dict["app_str"])}}
    write_json_atomic(record_dict, layout_dict["record_file_str"])
    return record_dict

# FUNCTION: CHECK THE COPY AGAINST ITS RECORD
def get_copy_problem_str(app_root_str_in):
    """
    Args:
        app_root_str_in (str): app/ folder

    Returns:
        str: "" when every recorded file is there with its hash and no file was added; otherwise what differs (counts and names only)
    """
    layout_dict = get_layout_dict(app_root_str_in)
    try:
        with open(layout_dict["record_file_str"], encoding="utf-8") as file:
            hash_dict = json.load(file)["file_sha256_dict"]
    except (OSError, ValueError, KeyError, TypeError):
        return "INSTALLED.json is missing or unreadable (install again with scheduled/install_scheduled.ps1)"
    changed_list, missing_list = [], []
    for path_str, sha_str in hash_dict.items():
        full_str = layout_dict["app_str"] + path_str
        if not os.path.isfile(full_str):
            missing_list.append(path_str)
        elif get_sha256_str(full_str) != sha_str:
            changed_list.append(path_str)
    added_list = sorted(set(get_app_file_str_list(layout_dict["app_str"])) - set(hash_dict))
    if not (changed_list or missing_list or added_list):
        return ""
    return (f"the installed copy differs from its record: {len(changed_list)} changed, {len(missing_list)} missing, {len(added_list)} added "
            f"(first: {(changed_list + missing_list + added_list)[0]}); install again with scheduled/install_scheduled.ps1")

# FUNCTION: GET THE PYTHON THAT RUNS THE JOBS (python.exe NEXT TO pythonw.exe: A WINDOWLESS PYTHON CANNOT PRINT)
def get_child_python_str(executable_str_in=None):
    executable_str = executable_str_in or sys.executable
    folder_str, name_str = os.path.split(executable_str)
    if name_str.lower() == "pythonw.exe":
        return os.path.join(folder_str, "python.exe")
    return executable_str

# FUNCTION: GET THE ENVIRONMENT OF A JOB (THE COPY ON THE PATH, NO USER SITE, UTF-8 OUTPUT)
def get_child_env_dict(app_root_str_in):
    env_dict = {key_str: value_str for key_str, value_str in os.environ.items() if key_str not in ("PYTHONHOME", "PYTHONSTARTUP")}
    env_dict.update({"PYTHONPATH": os.path.abspath(app_root_str_in), "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    return env_dict

# FUNCTION: CHECK THAT THE JOB'S PYTHON IMPORTS ingest FROM THE COPY
def get_import_problem_str(app_root_str_in, python_str_in=None):
    """
    Args:
        app_root_str_in (str): app/ folder
        python_str_in (str | None): The job's Python (default: get_child_python_str())

    Returns:
        str: "" when ingest comes from app/; otherwise where it came from (an editable install of a clone wins over PYTHONPATH only if
             something is wrong with the venv)
    """
    app_str = os.path.normcase(os.path.abspath(app_root_str_in))
    try:
        result = subprocess.run([python_str_in or get_child_python_str(), "-c", "import ingest, os; print(os.path.abspath(ingest.__file__))"],
                                cwd=app_root_str_in, env=get_child_env_dict(app_root_str_in), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        return f"the job's Python could not be started ({type(error).__name__})"
    found_str = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    if result.returncode != 0 or not found_str:
        return f"the job's Python cannot import ingest (exit {result.returncode})"
    try:
        inside_bool = os.path.commonpath([app_str, os.path.normcase(found_str)]) == app_str
    except ValueError:
        inside_bool = False
    return "" if inside_bool else f"the job's Python imports ingest from {found_str}, not from the installed copy {app_root_str_in}"

"""
Running One Job
"""

# FUNCTION: STOP A PROCESS AND EVERY PROCESS IT STARTED
def kill_process_tree(process_in):
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(process_in.pid), "/T", "/F"], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        import signal
        try:
            os.killpg(process_in.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        process_in.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process_in.kill()

# FUNCTION: RUN A JOB'S COMMAND WITH A TIME LIMIT, ITS OUTPUT INTO A LOG
def run_child_dict(command_list_in, app_root_str_in, log_path_str_in, timeout_seconds_in):
    """
    Args:
        command_list_in (list[str]): Command
        app_root_str_in (str): app/ folder (working folder, PYTHONPATH)
        log_path_str_in (str): Log file (appended)
        timeout_seconds_in (float): Time limit

    Returns:
        dict: outcome_str ("ok", "failed", "timeout", "not_started"), exit_code_int (None when there is none), seconds_float
    """
    start_float = time.time()
    os.makedirs(os.path.dirname(log_path_str_in), exist_ok=True)
    with open(log_path_str_in, "ab") as log_file:
        try:
            if sys.platform == "win32":
                process = subprocess.Popen(command_list_in, cwd=app_root_str_in, env=get_child_env_dict(app_root_str_in), stdin=subprocess.DEVNULL,
                                           stdout=log_file, stderr=subprocess.STDOUT,
                                           creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
            else:
                process = subprocess.Popen(command_list_in, cwd=app_root_str_in, env=get_child_env_dict(app_root_str_in), stdin=subprocess.DEVNULL,
                                           stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as error:
            return {"outcome_str": "not_started", "exit_code_int": None, "seconds_float": 0.0, "detail_str": type(error).__name__}
        try:
            exit_code_int = process.wait(timeout=timeout_seconds_in)
        except subprocess.TimeoutExpired:
            kill_process_tree(process)
            return {"outcome_str": "timeout", "exit_code_int": None, "seconds_float": round(time.time() - start_float, 1), "detail_str": ""}
    return {"outcome_str": "ok" if exit_code_int == 0 else "failed", "exit_code_int": exit_code_int, "seconds_float": round(time.time() - start_float, 1),
            "detail_str": ""}

# FUNCTION: GET THE LAST LINES OF A LOG, MASKED AGAIN
def get_log_tail_str(log_path_str_in, line_count_int_in=MAIL_TAIL_LINE_COUNT):
    try:
        with open(log_path_str_in, encoding="utf-8", errors="replace") as file:
            line_list = file.read().splitlines()[-line_count_int_in:]
    except OSError:
        return "(no log)"
    return redact_str(config.mask_output_str("\n".join(line_list)))

"""
State
"""

# FUNCTION: READ THE STATE (AN UNREADABLE FILE IS KEPT ASIDE AND A NEW STATE STARTS)
def read_state_dict(state_file_str_in):
    try:
        with open(state_file_str_in, encoding="utf-8") as file:
            state_dict = json.load(file)
        if isinstance(state_dict, dict):
            state_dict.setdefault("job_dict", {})
            state_dict.setdefault("alert_dict", {})
            return state_dict
    except FileNotFoundError:
        return {"job_dict": {}, "alert_dict": {}}
    except (OSError, ValueError):
        pass
    try:
        os.replace(state_file_str_in, f"{state_file_str_in}.unreadable_{get_now_utc():%Y%m%dT%H%M%SZ}")
    except OSError:
        pass
    return {"job_dict": {}, "alert_dict": {}, "state_reset_bool": True}

# FUNCTION: READ A UTC TIME OF THE STATE
def get_utc(text_in):
    try:
        return datetime.fromisoformat(str(text_in)) if text_in else None
    except ValueError:
        return None

# FUNCTION: DECIDE WHETHER AN ALERT THAT STILL HOLDS IS DUE AGAIN
def get_due_bool(last_alert_text_in, now_utc_in):
    last_utc = get_utc(last_alert_text_in)
    return last_utc is None or now_utc_in - last_utc >= timedelta(hours=REMINDER_HOURS)

"""
Mail
"""

# FUNCTION: READ THE MAIL SETTINGS FROM THE CREDENTIAL MANAGER
def get_mail_setting_dict():
    """
    Returns:
        dict: from_str, secret_str, to_str ("" for each one not stored)
    """
    import keyring
    return {name_str: (keyring.get_password(KEYRING_SERVICE_STR, user_str) or "").strip()
            for name_str, user_str in [("from_str", MAIL_FROM_USER_STR), ("secret_str", MAIL_SECRET_USER_STR), ("to_str", MAIL_TO_USER_STR)]}

# FUNCTION: SEND ONE MAIL THROUGH GMAIL (TESTS REPLACE send_mail_function)
def send_mail_smtp(subject_str_in, body_str_in):
    """
    Raises:
        RuntimeError: When a setting is missing or every attempt failed (the message names the error type only, never a secret)
    """
    setting_dict = get_mail_setting_dict()
    missing_list = [name_str for name_str in ("from_str", "secret_str", "to_str") if not setting_dict[name_str]]
    if missing_list:
        raise RuntimeError(f"mail settings missing in the Credential Manager ({len(missing_list)}); run scripts/machine/store_alert_mail.py")
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject_str_in, setting_dict["from_str"], setting_dict["to_str"]
    message.set_content(body_str_in)
    error_name_list = []
    for attempt_int in range(MAIL_ATTEMPT_COUNT):
        try:
            with smtplib.SMTP_SSL(SMTP_HOST_STR, SMTP_PORT_INT, timeout=SMTP_TIMEOUT_SECONDS, context=ssl.create_default_context()) as server:
                server.login(setting_dict["from_str"], setting_dict["secret_str"].replace(" ", ""))
                server.send_message(message)
            return
        except (OSError, smtplib.SMTPException) as error:
            error_name_list.append(type(error).__name__)
            if attempt_int + 1 < MAIL_ATTEMPT_COUNT:
                time.sleep(MAIL_RETRY_SECONDS)
    raise RuntimeError(f"the mail could not be sent after {MAIL_ATTEMPT_COUNT} attempts ({', '.join(error_name_list)})")

# DEFINE THE SENDER IN USE
send_mail_function = send_mail_smtp

# FUNCTION: SEND AN ALERT; NEVER RAISES
def send_alert_str(subject_str_in, body_str_in):
    """
    Returns:
        str: "" when sent, otherwise why not (written in the run's log)
    """
    try:
        send_mail_function(f"{SUBJECT_PREFIX_STR} {subject_str_in}", redact_str(config.mask_output_str(body_str_in)))
        return ""
    except Exception as error:
        return redact_str(f"{type(error).__name__}: {error}")

# FUNCTION: CALL A JOB'S HEALTH PING LINK (TESTS REPLACE ping_function); NEVER RAISES
def ping_healthcheck_str(job_str_in, ok_bool_in):
    """
    Returns:
        str: "sent", "no link stored", or why the call failed (no link in it)
    """
    try:
        import keyring
        url_str = (keyring.get_password(KEYRING_SERVICE_STR, HEALTHCHECK_USER_FORMAT_STR.format(job=job_str_in)) or "").strip()
    except Exception as error:
        return f"no link read ({type(error).__name__})"
    if not url_str:
        return "no link stored"
    try:
        with urllib.request.urlopen(url_str.rstrip("/") + ("" if ok_bool_in else "/fail"), timeout=HEALTHCHECK_TIMEOUT_SECONDS) as response:
            response.read()
        return "sent"
    except Exception as error:
        return f"ping failed ({type(error).__name__})"

# DEFINE THE PING IN USE
ping_function = ping_healthcheck_str

"""
Silence
"""

# FUNCTION: READ THE NIGHTLY BACKUP'S STATUS
def get_backup_problem_str(status_file_str_in, now_utc_in):
    """
    Args:
        status_file_str_in (str): backup/run_backup.ps1's last_status.json
        now_utc_in (datetime): Now

    Returns:
        str: "" when the last backup ended well less than BACKUP_SILENCE_HOURS ago; otherwise the problem
    """
    try:
        with open(status_file_str_in, encoding="utf-8-sig") as file:
            status_dict = json.load(file)
    except FileNotFoundError:
        return f"the backup status file is missing ({status_file_str_in})"
    except (OSError, ValueError):
        return "the backup status file cannot be read"
    ended_utc = get_utc(status_dict.get("ended_utc"))
    if ended_utc is not None and ended_utc.tzinfo is None:
        ended_utc = ended_utc.replace(tzinfo=timezone.utc)
    if status_dict.get("ok") is not True:
        return f"the last backup failed at step '{status_dict.get('step', '?')}': {str(status_dict.get('error', ''))[:200]}"
    if ended_utc is None:
        return "the backup status file has no end time"
    age_hours_float = (now_utc_in - ended_utc).total_seconds() / 3600
    if age_hours_float > BACKUP_SILENCE_HOURS:
        return f"the last backup ended {age_hours_float:.0f} hours ago (limit {BACKUP_SILENCE_HOURS})"
    return ""

# FUNCTION: GET THE BACKUP STATUS FILE OF THIS MACHINE
def get_backup_status_file_str():
    """
    Returns:
        str: local setting backup_status_file, or <target root>/_backup_logs/last_status.json (backup/install_backup.ps1's -LogDir)
    """
    setting_str = str(config.LOCAL_SETTING_DICT.get("backup_status_file", "")).strip()
    return setting_str or f"{config.TARGET_ROOT_PATH_STR}_backup_logs/last_status.json"

# FUNCTION: LIST THE SILENCE PROBLEMS
def get_silence_problem_dict(state_dict_in, now_utc_in, installed_utc_in, backup_status_file_str_in):
    """
    Args:
        state_dict_in (dict): State
        now_utc_in (datetime): Now
        installed_utc_in (datetime | None): When the copy was installed (a job that never succeeded counts from then)
        backup_status_file_str_in (str | None): The backup's status file (None = not checked)

    Returns:
        dict: alert key -> problem text (only the problems that hold now)
    """
    problem_dict = {}
    for job_str, spec_dict in JOB_SPEC_DICT.items():
        if spec_dict["silence_hours_int"] is None:
            continue
        job_state_dict = state_dict_in["job_dict"].get(job_str, {})
        # A JOB THAT IS FAILING IS ALREADY REPORTED (AND REMINDED) BY ITS OWN RUNS
        if job_state_dict.get("failing_since_utc"):
            continue
        since_utc = get_utc(job_state_dict.get("last_success_utc")) or installed_utc_in
        if since_utc is None:
            continue
        age_hours_float = (now_utc_in - since_utc).total_seconds() / 3600
        if age_hours_float > spec_dict["silence_hours_int"]:
            what_str = "its last success" if job_state_dict.get("last_success_utc") else "the installation, without a success since"
            problem_dict[f"silence_{job_str}"] = (f"{spec_dict['label_str']}: {age_hours_float:.0f} hours since {what_str} (limit {spec_dict['silence_hours_int']}). "
                                                  "Its scheduled runs are not happening (task disabled, nobody signed in, or the machine was off).")
    if backup_status_file_str_in is not None:
        backup_problem_str = get_backup_problem_str(backup_status_file_str_in, now_utc_in)
        if backup_problem_str:
            problem_dict["backup"] = f"Nightly Windows backup: {backup_problem_str}."
    return problem_dict

"""
One Scheduled Run
"""

# FUNCTION: RUN ONE JOB AND ITS CHECKS
def run_scheduled_dict(job_str_in, app_root_str_in, python_str_in=None, backup_status_file_str_in=None, check_import_bool_in=True):
    """
    Args:
        job_str_in (str): A key of JOB_SPEC_DICT
        app_root_str_in (str): app/ folder of the installed copy
        python_str_in (str | None): The jobs' Python (default: python.exe of this venv)
        backup_status_file_str_in (str | None): The backup's status file (default: get_backup_status_file_str())
        check_import_bool_in (bool): Check where the job's Python imports ingest from (tests on a plain folder turn it off)

    Returns:
        dict: exit_code_int (0 the job worked, 1 it failed, 2 an alert could not be sent), outcome_str, run_id_str, log_path_str,
              alert_list (subjects sent), mail_error_list
    """
    spec_dict = JOB_SPEC_DICT[job_str_in]
    layout_dict = get_layout_dict(app_root_str_in)
    now_utc, run_id_str = get_now_utc(), get_run_id_str()
    log_path_str = f"{layout_dict['log_str']}{job_str_in}_{run_id_str}.log"
    os.makedirs(layout_dict["log_str"], exist_ok=True)
    python_str = python_str_in or get_child_python_str()
    state_dict = read_state_dict(layout_dict["state_file_str"])
    job_state_dict = state_dict["job_dict"].setdefault(job_str_in, {})
    alert_list, mail_error_list = [], []
    host_str = socket.gethostname()

    # WRITE A LINE INTO THE RUN'S LOG
    def log(text_str_in):
        with open(log_path_str, "a", encoding="utf-8") as file:
            file.write(f"{get_now_utc().isoformat(timespec='seconds')} [wrapper] {redact_str(config.mask_output_str(text_str_in))}\n")

    # SEND ONE ALERT AND KEEP ITS OUTCOME
    def alert(subject_str_in, body_str_in):
        problem_str = send_alert_str(subject_str_in, f"{body_str_in}\n\nMachine: {host_str}\nRun: {run_id_str}\nLog: {log_path_str}\n")
        if problem_str:
            mail_error_list.append(problem_str)
            log(f"ALERT NOT SENT ({subject_str_in}): {problem_str}")
            return False
        alert_list.append(subject_str_in)
        log(f"alert sent: {subject_str_in}")
        return True

    log(f"job {job_str_in} starts (app {layout_dict['app_str']}, python {python_str})")
    # 1. THE COPY
    problem_str = get_copy_problem_str(layout_dict["app_str"])
    if not problem_str and check_import_bool_in and (spec_dict["script_str"] or spec_dict.get("child_code_str")):
        problem_str = get_import_problem_str(layout_dict["app_str"], python_str)
    # 2. THE JOB
    if problem_str:
        result_dict = {"outcome_str": "broken_copy", "exit_code_int": None, "seconds_float": 0.0, "detail_str": problem_str}
        log(f"not run: {problem_str}")
    elif spec_dict["script_str"] or spec_dict.get("child_code_str"):
        command_list = ([python_str, layout_dict["app_str"] + spec_dict["script_str"], *spec_dict["arg_str_list"]] if spec_dict["script_str"]
                        else [python_str, "-c", spec_dict["child_code_str"]])
        result_dict = run_child_dict(command_list, layout_dict["app_str"], log_path_str, spec_dict["timeout_seconds_int"])
        log(f"job ended: {result_dict['outcome_str']}, exit code {result_dict['exit_code_int']}, {result_dict['seconds_float']} s")
    else:
        result_dict = {"outcome_str": "ok", "exit_code_int": 0, "seconds_float": 0.0, "detail_str": ""}
    outcome_str = result_dict["outcome_str"]
    # 3. THE JOB'S STATE AND ITS ALERTS
    job_state_dict.update({"last_start_utc": now_utc.isoformat(timespec="seconds"), "last_end_utc": get_now_utc().isoformat(timespec="seconds"),
                           "last_outcome_str": outcome_str, "last_exit_code_int": result_dict["exit_code_int"], "last_run_id_str": run_id_str,
                           "last_log_str": log_path_str})
    if outcome_str == "ok":
        job_state_dict["last_success_utc"] = now_utc.isoformat(timespec="seconds")
        if job_state_dict.get("last_alert_utc") and job_str_in != "alert_test":
            failing_hours_float = (now_utc - get_utc(job_state_dict["failing_since_utc"])).total_seconds() / 3600
            alert(f"{spec_dict['label_str']} works again", f"{spec_dict['label_str']} ran successfully again, after failing for {failing_hours_float:.0f} hour(s).")
        job_state_dict.pop("failing_since_utc", None)
        job_state_dict.pop("last_alert_utc", None)
    else:
        if result_dict["exit_code_int"] == GATEWAY_EXIT_CODE_INT:
            reason_str = "IB Gateway could not be reached (signed out after the weekly sign-in, closed, or its API is off). Sign in again."
        elif result_dict["exit_code_int"] == NO_ANSWER_EXIT_CODE_INT:
            reason_str = "connected, but IBKR did not answer (every attempt timed out) in two runs in a row. Check IB Gateway's connection lines."
        elif result_dict["exit_code_int"] == NEEDS_PERSON_EXIT_CODE_INT:
            reason_str = ("needs a person, nothing was run: an interrupted merge left a journal, or a merge lock was left behind. Run "
                          "scripts\\ingest\\restore_pending_merge.py (dry run, then --apply), or --break-lock once that run is known to be gone; the log says which.")
        elif result_dict["exit_code_int"] == 2:
            reason_str = "finished with problems (exit code 2): something was not saved or not added; the log's last lines say what."
        elif outcome_str == "timeout":
            reason_str = f"stopped at its time limit ({spec_dict['timeout_seconds_int'] // 60} minutes); the process tree was ended."
        elif outcome_str == "broken_copy":
            reason_str = f"not run: {result_dict['detail_str']}."
        elif outcome_str == "not_started":
            reason_str = f"its Python could not be started ({result_dict['detail_str']})."
        else:
            reason_str = f"ended with exit code {result_dict['exit_code_int']}."
        job_state_dict.setdefault("failing_since_utc", now_utc.isoformat(timespec="seconds"))
        failing_hours_float = (now_utc - get_utc(job_state_dict["failing_since_utc"])).total_seconds() / 3600
        grace_hours_float = GATEWAY_GRACE_MINUTES / 60 if result_dict["exit_code_int"] in (GATEWAY_EXIT_CODE_INT, NO_ANSWER_EXIT_CODE_INT) else 0.0
        first_bool = not job_state_dict.get("last_alert_utc")
        if first_bool and failing_hours_float < grace_hours_float and job_str_in != "alert_test":
            log(f"exit {result_dict['exit_code_int']} for {failing_hours_float * 60:.0f} minute(s): no alert before {GATEWAY_GRACE_MINUTES}")
        elif job_str_in == "alert_test" or first_bool or get_due_bool(job_state_dict.get("last_alert_utc"), now_utc):
            label_str = "FAILED" if first_bool else "still failing"
            body_str = (f"{spec_dict['label_str']}: {reason_str}\nFailing for {failing_hours_float:.0f} hour(s).\n\n"
                        f"Last lines of the log:\n{get_log_tail_str(log_path_str)}")
            if alert(f"{spec_dict['label_str']} {label_str}", body_str):
                job_state_dict["last_alert_utc"] = now_utc.isoformat(timespec="seconds")
        if job_str_in == "alert_test":
            job_state_dict.pop("failing_since_utc", None)
            job_state_dict.pop("last_alert_utc", None)
    # 4. SILENCE (EVERY RUN, WHATEVER THE JOB); A PROBLEM THAT ENDED IS FORGOTTEN, ONE THAT HOLDS IS REMINDED EVERY REMINDER_HOURS
    try:
        with open(layout_dict["record_file_str"], encoding="utf-8") as file:
            installed_utc = get_utc(json.load(file).get("installed_utc"))
    except (OSError, ValueError, AttributeError):
        installed_utc = None
    silence_dict = get_silence_problem_dict(state_dict, now_utc, installed_utc,
                                            backup_status_file_str_in if backup_status_file_str_in is not None else get_backup_status_file_str())
    for key_str in list(state_dict["alert_dict"]):
        if key_str not in silence_dict:
            state_dict["alert_dict"].pop(key_str)
    for key_str, text_str in silence_dict.items():
        if get_due_bool(state_dict["alert_dict"].get(key_str, {}).get("last_alert_utc"), now_utc):
            if alert(f"silence: {key_str}", text_str):
                state_dict["alert_dict"][key_str] = {"last_alert_utc": now_utc.isoformat(timespec="seconds")}
    # 5. SAVE THE STATE, PRUNE OLD LOGS
    state_dict.pop("state_reset_bool", None)
    write_json_atomic(state_dict, layout_dict["state_file_str"])
    prune_log_count_int(layout_dict["log_str"], now_utc)
    exit_code_int = 2 if mail_error_list else (0 if outcome_str == "ok" else 1)
    # 6. THE OUTSIDE HEALTH PING: A RUN THAT WORKED, OR A MAIL THAT COULD NOT BE SENT (THE ALERT TEST PINGS NOTHING)
    if job_str_in != "alert_test" and (exit_code_int == 0 or mail_error_list):
        log(f"health ping ({'ok' if exit_code_int == 0 else 'fail'}): {ping_function(job_str_in, exit_code_int == 0)}")
    log(f"run ends, exit code {exit_code_int}")
    return {"exit_code_int": exit_code_int, "outcome_str": outcome_str, "run_id_str": run_id_str, "log_path_str": log_path_str,
            "alert_list": alert_list, "mail_error_list": mail_error_list}

# FUNCTION: REMOVE RUN LOGS OLDER THAN LOG_KEEP_DAYS
def prune_log_count_int(log_folder_str_in, now_utc_in):
    removed_int = 0
    for entry in os.scandir(log_folder_str_in):
        if entry.is_file() and entry.name.endswith(".log") and now_utc_in.timestamp() - entry.stat().st_mtime > LOG_KEEP_DAYS * 86400:
            try:
                os.remove(entry.path)
                removed_int += 1
            except OSError:
                pass
    return removed_int
