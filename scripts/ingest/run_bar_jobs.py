import os
import sys
import json
import time
import argparse
import subprocess
# IMPORT THE INGEST CONFIGURATION AND THE LOCKS
from ingest import config
from ingest.records import SourceLock

"""
The scheduled bar run: SPY 1-minute, VIX and VIX3M (daily and 1-minute) downloaded and merged, unattended (ingest/scheduled.py, job "bars")

    python scripts/ingest/run_bar_jobs.py            # what the scheduled task runs, once a day after 06:00 New York
    python scripts/ingest/run_bar_jobs.py --port N   # the downloads use port N (tests: a port where nothing listens)

Four steps, in this order, each in its own process with its own manifest and lock (the scripts a person runs by hand):
    1. download_ibkr_ohlcv.py                                   SPY sessions after the last date present  (time limit DOWNLOAD_LIMIT_MINUTES)
    2. merge_staging_into_raw.py --apply --fail-on-skip         add-only; a staged file not added is a problem
    3. download_ibkr_index.py                                   VIX / VIX3M, daily and 1-minute            (time limit DOWNLOAD_LIMIT_MINUTES)
    4. merge_index_staging_into_raw.py --apply --fail-on-skip   add-only; the daily year file is rewritten with a journal

How a scheduled merge stays safe:
    - Before anything runs, the bar folders are checked. An interrupted merge's journal for a bar folder, or a bar lock that does not clear
      itself (a merge, tidy, rebuild or restore left it, or it cannot be read), means a person must look: NOTHING runs and the exit code is 5.
      The alert says what to run (scripts/ingest/restore_pending_merge.py, or --break-lock once that run is known to be gone).
    - A download may be stopped at its time limit (its lock clears itself and it writes only staging files). A merge is never stopped here:
      only the wrapper's own limit (ingest/scheduled.py) can end it, and a merge that is cut short leaves its journal, which the next run
      reports with exit 5 (fail closed: raw is never left half-changed without a record).
    - Partial sessions are never added (no --include-partial): they wait in staging and are reported every day until a person decides.
    - Every step runs even when an earlier one failed: each has its own checks, and a missed day is fetched by the next run (a download
      starts after the last date present).

Exit code (the worst step wins): 0 every step worked (or had nothing to do); 1 a step stopped, failed or hit its time limit; 2 a step finished
with problems (a session or request not saved, a staged file not added, a daily row different from raw); 3 IB Gateway was not reachable and
nothing else went wrong; 5 a person must look first, nothing was run. Output: counts and the steps' own (masked) output only.
"""

# DEFINE THE TIME LIMIT OF A DOWNLOAD STEP (minutes; a normal day takes seconds, a month's catch-up a few minutes)
DOWNLOAD_LIMIT_MINUTES = 25
# DEFINE THE EXIT CODES
GATEWAY_EXIT_CODE_INT, NEEDS_PERSON_EXIT_CODE_INT = 3, 5
# DEFINE THE LOCKS OF THE BAR FOLDERS
BAR_LOCK_NAME_LIST = ["spy_1min", "vix_family"]
# DEFINE THE STEPS: label, script (in scripts/ingest/), arguments, time limit in seconds (None = never stopped here)
STEP_LIST = [
    ("SPY download", "download_ibkr_ohlcv.py", [], DOWNLOAD_LIMIT_MINUTES * 60),
    ("SPY merge", "merge_staging_into_raw.py", ["--apply", "--fail-on-skip"], None),
    ("VIX/VIX3M download", "download_ibkr_index.py", [], DOWNLOAD_LIMIT_MINUTES * 60),
    ("VIX/VIX3M merge", "merge_index_staging_into_raw.py", ["--apply", "--fail-on-skip"], None),
]
# DEFINE THE FOLDER OF THE STEP SCRIPTS
SCRIPT_PATH_STR = os.path.dirname(os.path.abspath(__file__))

# FUNCTION: LIST WHAT A PERSON MUST LOOK AT BEFORE THE BAR STEPS MAY RUN
def get_person_problem_list(lock_path_str_in=None, pending_path_str_in=None):
    """
    Args:
        lock_path_str_in (str | None): Lock folder (default: config.LOCK_PATH_STR)
        pending_path_str_in (str | None): Journal folder (default: config.PENDING_PATH_STR)

    Returns:
        list[str]: One line per problem (counts and lock names only); empty when the steps may run
    """
    problem_list = []
    # JOURNALS OF INTERRUPTED MERGES IN A BAR FOLDER (UNREADABLE JOURNALS COUNT TOO: FAIL CLOSED)
    journal_list = config.get_blocking_journal_list(BAR_LOCK_NAME_LIST, pending_path_str_in)
    if journal_list:
        problem_list.append(f"{len(journal_list)} journal(s) of an interrupted merge in {pending_path_str_in or config.PENDING_PATH_STR}: run "
                            "scripts/ingest/restore_pending_merge.py (dry run, then --apply)")
    # BAR LOCKS: ONE LEFT BY A DOWNLOAD THAT IS GONE CLEARS ITSELF IN ITS STEP; ONE HELD BY A RUNNING DOWNLOAD MAKES ITS STEP STOP (EXIT 1);
    # ANY OTHER (A MERGE, TIDY, REBUILD OR RESTORE, OR AN UNREADABLE LOCK) NEEDS A PERSON
    lock_path_str = lock_path_str_in or config.LOCK_PATH_STR
    for lock_name_str in BAR_LOCK_NAME_LIST:
        lock = SourceLock(lock_name_str, "", lock_path_str)
        if not os.path.exists(lock.file_path_str) or lock.get_stale_bool():
            continue
        try:
            with open(lock.file_path_str, encoding="utf-8") as file:
                run_id_str = json.load(file)["run_id_str"]
            with open(f"{os.path.dirname(lock_path_str.rstrip('/'))}/runs/{run_id_str}.json", encoding="utf-8") as file:
                script_str = json.load(file)["script_str"]
        except (OSError, ValueError, KeyError, TypeError):
            script_str = ""
        if script_str not in config.SELF_CLEARING_SCRIPT_STR_LIST:
            problem_list.append(f"the lock {lock_name_str} is held by {lock.get_holder_str()} ({script_str or 'unreadable'}), which never clears itself: "
                                "if that run is gone, restore any journal first, then re-run that script with --break-lock")
    return problem_list

# FUNCTION: COMBINE THE STEPS' EXIT CODES
def get_combined_exit_code_int(exit_code_list_in):
    """
    Args:
        exit_code_list_in (list[int | None]): Each step's exit code (None = stopped at its time limit, or could not start)

    Returns:
        int: 1 if any step stopped or failed, else 2 if any finished with problems, else 3 if IB Gateway was not reachable, else 0
    """
    code_set = {1 if code_int is None or code_int not in (0, 2, GATEWAY_EXIT_CODE_INT) else code_int for code_int in exit_code_list_in}
    for code_int in (1, 2, GATEWAY_EXIT_CODE_INT):
        if code_int in code_set:
            return code_int
    return 0

# FUNCTION: RUN ONE STEP (OUTPUT GOES TO THIS PROCESS'S OUTPUT: THE SCHEDULED RUN'S LOG)
def run_step_tup(label_str_in, script_str_in, argument_list_in, limit_seconds_in):
    """
    Returns:
        tuple: (exit code or None when stopped at the limit or not started, seconds)
    """
    from ingest.scheduled import kill_process_tree
    print(f"\n===== {label_str_in}: {script_str_in} {' '.join(argument_list_in)} =====", flush=True)
    sys.stdout.flush()
    start_float = time.time()
    # A NEW PROCESS GROUP, SO THAT A TIME LIMIT STOPS THE STEP AND EVERYTHING IT STARTED
    group_dict = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32"
                  else {"start_new_session": True})
    try:
        process = subprocess.Popen([sys.executable, os.path.join(SCRIPT_PATH_STR, script_str_in), *argument_list_in], stdin=subprocess.DEVNULL, **group_dict)
    except OSError as error:
        print(f"❌ {label_str_in} could not start ({type(error).__name__})", flush=True)
        return None, 0.0
    try:
        exit_code_int = process.wait(timeout=limit_seconds_in)
    except subprocess.TimeoutExpired:
        kill_process_tree(process)
        print(f"❌ {label_str_in} stopped at its time limit ({limit_seconds_in // 60} minutes); its lock clears itself at the next run", flush=True)
        return None, round(time.time() - start_float, 1)
    return exit_code_int, round(time.time() - start_float, 1)

# FUNCTION: MAIN
def main():
    """
    Checks the bar folders, runs the four steps, exits with the combined code.
    """
    parser = argparse.ArgumentParser(description="The scheduled bar run: download and merge SPY, VIX and VIX3M.")
    parser.add_argument("--port", type=int, help="IB Gateway port for both downloads (default: the configured one)")
    args = parser.parse_args()
    # THE TARGET ROOT AND THE PRINT CUT-OFF (A JOURNAL IS JUDGED BELOW, WITH ITS OWN EXIT CODE)
    root_problem_str = config.get_target_root_problem_str() or config.PRINT_DATES_BEFORE_PROBLEM_STR
    if root_problem_str:
        print(f"❌ {root_problem_str}")
        raise SystemExit(1)
    # WHAT A PERSON MUST LOOK AT FIRST
    problem_list = get_person_problem_list()
    if problem_list:
        for problem_str in problem_list:
            print(f"❌ Needs a person: {problem_str}.")
        print(f"Nothing was run. Exit code {NEEDS_PERSON_EXIT_CODE_INT}.")
        raise SystemExit(NEEDS_PERSON_EXIT_CODE_INT)
    # THE STEPS
    port_list = ["--port", str(args.port)] if args.port else []
    result_list = [(label_str, *run_step_tup(label_str, script_str, argument_list + (port_list if "download" in script_str else []), limit_seconds))
                   for label_str, script_str, argument_list, limit_seconds in STEP_LIST]
    exit_code_int = get_combined_exit_code_int([code_int for _, code_int, _ in result_list])
    print("\n===== Bar run summary =====")
    for label_str, code_int, seconds_float in result_list:
        print(f"{label_str:<20} exit {'limit' if code_int is None else code_int}  ({seconds_float} s)")
    print(f"Exit code {exit_code_int}.")
    raise SystemExit(exit_code_int)

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # RUN THE MAIN FUNCTION
    main()
