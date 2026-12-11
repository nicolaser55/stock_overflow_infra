import os
import sys
import json
import tempfile
import subprocess
from datetime import datetime, timedelta, timezone

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
os.environ["SO_INGEST_TARGET_ROOT"] = tempfile.mkdtemp(prefix="so_bar_jobs_test_").replace("\\", "/") + "/"
import pandas as pd
from ingest import config, records, scheduled

"""
The Scheduled Bar Job (scripts/ingest/run_bar_jobs.py) and the merges' --fail-on-skip

    python tests/test_bar_jobs.py

    1. The combined exit code: a stopped step wins over problems, problems over "IB Gateway not reachable".
    2. What needs a person: a bar journal, a merge lock, an unreadable lock; not a download's lock (alive or gone), not a news journal's absence.
    3. The script: exit 5 and nothing run when a person must look; otherwise every step runs and IB Gateway missing gives 3.
    4. --fail-on-skip: the SPY merge and the index merge end with exit 2 (manifest finished_with_problems) for a skipped file or a daily
       conflict, and exit 0 without the flag; raw is never changed by a skip.

No connection to IBKR: the downloads are pointed at a free local port where nothing listens (never the configured one: on the desktop IB
Gateway may be signed in there), so both end with exit 3.
"""

# DEFINE THE REPOSITORY ROOT
REPO_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_STR, "scripts", "ingest"))
import run_bar_jobs

# FUNCTION: PRINT A PASSED TEST
def passed(name_str_in):
    print(f"✅ {name_str_in}")

# FUNCTION: A NEW TARGET ROOT WITH ITS RAW ZONE
def make_root_str():
    root_str = tempfile.mkdtemp(prefix="so_bar_root_").replace("\\", "/") + "/"
    os.makedirs(f"{root_str}store01_rawzone/_ingest/runs")
    os.makedirs(f"{root_str}store01_rawzone/_ingest/locks")
    os.makedirs(f"{root_str}store01_rawzone/_ingest/pending")
    return root_str

# FUNCTION: RUN A SCRIPT OF scripts/ingest WITH A TARGET ROOT
def run_script(script_str_in, argument_list_in, root_str_in):
    env_dict = {**os.environ, "PYTHONPATH": REPO_STR, "PYTHONIOENCODING": "utf-8", "SO_INGEST_TARGET_ROOT": root_str_in}
    env_dict.pop("SO_DATA_PATH", None)
    return subprocess.run([sys.executable, os.path.join(REPO_STR, "scripts", "ingest", script_str_in)] + argument_list_in,
                          capture_output=True, text=True, env=env_dict, encoding="utf-8", timeout=600)

# FUNCTION: A LOCAL PORT WHERE NOTHING LISTENS
def get_free_port_int():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]

# FUNCTION: WRITE A LOCK AND ITS HOLDER'S MANIFEST (AS A RUN OF script_str_in WOULD)
def write_lock(root_str_in, lock_name_str_in, script_str_in, pid_int_in):
    ingest_str = f"{root_str_in}store01_rawzone/_ingest/"
    run_id_str = records.get_run_id_str()
    with open(f"{ingest_str}locks/{lock_name_str_in}.lock", "w", encoding="utf-8") as file:
        json.dump({"run_id_str": run_id_str, "host_str": __import__("socket").gethostname(), "pid_int": pid_int_in,
                   "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}, file)
    with open(f"{ingest_str}runs/{run_id_str}.json", "w", encoding="utf-8") as file:
        json.dump({"run_id_str": run_id_str, "script_str": script_str_in, "status_str": "running"}, file)

# FUNCTION: WRITE A JOURNAL WHOSE TARGET IS IN A FOLDER
def write_journal(root_str_in, target_str_in):
    with open(f"{root_str_in}store01_rawzone/_ingest/pending/{records.get_run_id_str()}.json", "w", encoding="utf-8") as file:
        json.dump({"target_path_str": target_str_in, "source_path_str_list": [], "backup_path_str": f"{root_str_in}x/", "target_existed_bool": False}, file)

# FUNCTION: WRITE A DAY FILE OF 1-MINUTE BARS (SPY OR INDEX FORMAT)
def write_day_file(folder_str_in, date_str_in, first_str_in, last_str_in, skip_list_in=()):
    os.makedirs(folder_str_in, exist_ok=True)
    minute_index = pd.date_range(f"{date_str_in} {first_str_in}", f"{date_str_in} {last_str_in}", freq="1min", tz=config.NY_TZ_STR)
    minute_index = minute_index[[ts.strftime("%H:%M") not in skip_list_in for ts in minute_index]]
    pd.DataFrame({"timestamp": [ts.isoformat(sep=" ") for ts in minute_index], "open": "20.0", "high": "21.0", "low": "19.5", "close": "20.5",
                  "volume": "100", "created_ts": "", "date": date_str_in}).to_csv(f"{folder_str_in}ohlcv_data_{date_str_in.replace('-', '')}.csv", index=False)

# FUNCTION: READ THE MANIFESTS OF A SCRIPT
def get_manifest_list(root_str_in, script_str_in):
    run_str = f"{root_str_in}store01_rawzone/_ingest/runs/"
    # OLDEST WRITE FIRST (RUN IDS OF THE SAME SECOND DO NOT SORT BY TIME)
    name_list = sorted(os.listdir(run_str), key=lambda name_str: os.stat(f"{run_str}{name_str}").st_mtime_ns)
    manifest_list = [json.load(open(f"{run_str}{name_str}", encoding="utf-8")) for name_str in name_list]
    return [manifest_dict for manifest_dict in manifest_list if manifest_dict.get("script_str") == script_str_in]

# TEST: THE COMBINED EXIT CODE
def test_combined_exit_code():
    combine = run_bar_jobs.get_combined_exit_code_int
    assert combine([0, 0, 0, 0]) == 0
    assert combine([3, 0, 3, 0]) == 3
    assert combine([3, 2, 0, 0]) == 2
    assert combine([0, 0, 2, 1]) == 1 and combine([None, 0, 0, 0]) == 1 and combine([7, 0, 0, 0]) == 1 and combine([3, 0, 4, 0]) == 1
    passed("combined exit code: stopped (1) > problems (2) > IB Gateway not reachable (3) > done (0); a time limit or an unknown code is 1")

# TEST: WHAT NEEDS A PERSON
def test_person_problems():
    root_str = make_root_str()
    lock_str, pending_str = f"{root_str}store01_rawzone/_ingest/locks/", f"{root_str}store01_rawzone/_ingest/pending/"
    problems = lambda: run_bar_jobs.get_person_problem_list(lock_str, pending_str)
    assert problems() == []
    # A JOURNAL OF AN INDEX MERGE, THEN OF A SPY MERGE
    write_journal(root_str, f"{root_str}store01_rawzone/ibkr_vix_family/vix_daily/ohlcv_data_2026.csv")
    assert len(problems()) == 1 and "restore_pending_merge.py" in problems()[0]
    for name_str in os.listdir(pending_str):
        os.remove(f"{pending_str}{name_str}")
    write_journal(root_str, f"{root_str}store01_rawzone/ibkr_spy_1min/ohlcv_data_2026.csv")
    assert len(problems()) == 1
    for name_str in os.listdir(pending_str):
        os.remove(f"{pending_str}{name_str}")
    # AN UNREADABLE JOURNAL STOPS IT TOO (FAIL CLOSED)
    open(f"{pending_str}20260101T000000Z_aaaaaa.json", "w").write("{not json")
    assert len(problems()) == 1
    os.remove(f"{pending_str}20260101T000000Z_aaaaaa.json")
    # A DOWNLOAD THAT IS RUNNING (THIS PROCESS) DOES NOT NEED A PERSON (ITS STEP STOPS ON THE LOCK); ONE THAT IS GONE CLEARS ITSELF
    write_lock(root_str, "spy_1min", "download_ibkr_ohlcv", os.getpid())
    assert problems() == []
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    write_lock(root_str, "vix_family", "download_ibkr_index", dead.pid)
    assert problems() == []
    # A MERGE'S LOCK NEEDS A PERSON, EVEN WHEN ITS PROCESS IS GONE; SO DOES AN UNREADABLE LOCK
    write_lock(root_str, "vix_family", "merge_index_staging_into_raw", dead.pid)
    assert len(problems()) == 1 and "vix_family" in problems()[0] and "--break-lock" in problems()[0]
    open(f"{lock_str}spy_1min.lock", "w").write("garbage")
    assert len(problems()) == 2
    passed("needs a person: a bar journal (readable or not), a merge's lock, an unreadable lock; a running or vanished download's lock does not")

# TEST: THE SCRIPT
def test_script():
    # A JOURNAL: EXIT 5, NO STEP RUN, NO MANIFEST WRITTEN
    root_str = make_root_str()
    write_journal(root_str, f"{root_str}store01_rawzone/ibkr_vix_family/vix_daily/ohlcv_data_2026.csv")
    result = run_script("run_bar_jobs.py", ["--port", str(get_free_port_int())], root_str)
    assert result.returncode == 5 and "Needs a person" in result.stdout and "Nothing was run" in result.stdout, result.stdout + result.stderr
    assert "=====" not in result.stdout and os.listdir(f"{root_str}store01_rawzone/_ingest/runs/") == []
    # NOTHING TO LOOK AT, NO IB GATEWAY: EVERY STEP RUNS; THE DOWNLOADS END WITH 3, THE MERGES WITH 0, THE RUN WITH 3
    root_str = make_root_str()
    recent_date = (datetime.now(timezone.utc) - timedelta(days=30)).date()
    while recent_date.weekday() >= 5:
        recent_date -= timedelta(days=1)
    write_day_file(f"{root_str}store01_rawzone/ibkr_spy_1min/", recent_date.isoformat(), "09:30", "15:59")
    result = run_script("run_bar_jobs.py", ["--port", str(get_free_port_int())], root_str)
    assert result.returncode == 3, result.stdout + result.stderr
    summary_str = result.stdout.split("===== Bar run summary =====")[1]
    assert [line_str.split("exit ")[1].split()[0] for line_str in summary_str.strip().splitlines()[:4]] == ["3", "0", "3", "0"], summary_str
    assert {manifest_dict["status_str"] for manifest_dict in get_manifest_list(root_str, "download_ibkr_ohlcv")} == {"failed"}
    assert os.listdir(f"{root_str}store01_rawzone/_ingest/locks/") == []
    passed("script: a journal gives exit 5 with nothing run; otherwise all four steps run and IB Gateway missing gives 3, no lock left")

# TEST: --fail-on-skip IN BOTH MERGES
def test_fail_on_skip():
    root_str = make_root_str()
    zone_str = f"{root_str}store01_rawzone/"
    # SPY: A STAGED SESSION WHOSE DATE IS ALREADY IN RAW
    write_day_file(f"{zone_str}ibkr_spy_1min_staging/", "2025-09-15", "09:30", "15:59")
    write_day_file(f"{zone_str}ibkr_spy_1min/", "2025-09-15", "09:30", "15:59")
    raw_bytes = open(f"{zone_str}ibkr_spy_1min/ohlcv_data_20250915.csv", "rb").read()
    assert run_script("merge_staging_into_raw.py", ["--apply"], root_str).returncode == 0
    result = run_script("merge_staging_into_raw.py", ["--apply", "--fail-on-skip"], root_str)
    assert result.returncode == 2 and "1 staged file(s) not added" in result.stdout, result.stdout + result.stderr
    assert get_manifest_list(root_str, "merge_staging_into_raw")[-1]["status_str"] == "finished_with_problems"
    assert open(f"{zone_str}ibkr_spy_1min/ohlcv_data_20250915.csv", "rb").read() == raw_bytes
    # A DRY RUN WITH THE FLAG REPORTS IT TOO (NO MANIFEST)
    assert run_script("merge_staging_into_raw.py", ["--fail-on-skip"], root_str).returncode == 2
    # INDEX: A PARTIAL 1-MINUTE SESSION IS SKIPPED (EXIT 2 WITH THE FLAG, 0 WITHOUT), AND NOT ADDED
    write_day_file(f"{zone_str}ibkr_vix_family_staging/vix_1min/", "2025-09-17", "09:31", "16:14", skip_list_in=("11:00",))
    assert run_script("merge_index_staging_into_raw.py", ["--apply"], root_str).returncode == 0
    result = run_script("merge_index_staging_into_raw.py", ["--apply", "--fail-on-skip"], root_str)
    assert result.returncode == 2 and "1 staged file(s) not added, 0 daily row(s)" in result.stdout, result.stdout + result.stderr
    assert not os.path.exists(f"{zone_str}ibkr_vix_family/vix_1min/ohlcv_data_20250917.csv")
    assert get_manifest_list(root_str, "merge_index_staging_into_raw")[-1]["status_str"] == "finished_with_problems"
    os.remove(f"{zone_str}ibkr_vix_family_staging/vix_1min/ohlcv_data_20250917.csv")
    # INDEX DAILY: A STAGED ROW THAT DIFFERS FROM RAW IS MERGED WITH RAW'S ROW KEPT, AND COUNTED AS A PROBLEM
    row_dict = {"timestamp": ["2025-09-15 00:00:00-04:00"], "open": ["20.0"], "high": ["21.0"], "low": ["19.0"], "close": ["20.5"], "volume": [""],
                "created_ts": [""], "date": ["2025-09-15"]}
    os.makedirs(f"{zone_str}ibkr_vix_family/vix_daily/")
    pd.DataFrame({**row_dict, "close": ["99.0"]}).to_csv(f"{zone_str}ibkr_vix_family/vix_daily/ohlcv_data_2025.csv", index=False)
    os.makedirs(f"{zone_str}ibkr_vix_family_staging/vix_daily/")
    pd.DataFrame(row_dict).to_csv(f"{zone_str}ibkr_vix_family_staging/vix_daily/ohlcv_data_2025.csv", index=False)
    result = run_script("merge_index_staging_into_raw.py", ["--apply", "--fail-on-skip", "--symbols", "VIX", "--bars", "daily"], root_str)
    assert result.returncode == 2 and "0 staged file(s) not added, 1 daily row(s)" in result.stdout, result.stdout + result.stderr
    assert pd.read_csv(f"{zone_str}ibkr_vix_family/vix_daily/ohlcv_data_2025.csv", dtype=str)["close"].tolist() == ["99.0"]
    # NOTHING LEFT: EXIT 0 WITH THE FLAG
    assert run_script("merge_index_staging_into_raw.py", ["--apply", "--fail-on-skip"], root_str).returncode == 0
    passed("--fail-on-skip: a date already in raw, a partial session or a differing daily row ends with exit 2 and finished_with_problems; raw unchanged by a skip")

# RUN THE TESTS
if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    test_combined_exit_code()
    test_person_problems()
    test_script()
    test_fail_on_skip()
    print("\nAll bar-job tests passed ✅")
