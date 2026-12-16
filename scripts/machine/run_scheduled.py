import io
import os
import sys
import argparse

"""
The scheduled run (Task Scheduler starts this file of the INSTALLED copy with the installed venv's pythonw.exe; scheduled/install_scheduled.ps1)

    pythonw.exe -I <install root>/app/scripts/machine/run_scheduled.py --job news     # hourly: IBKR news
    pythonw.exe -I <install root>/app/scripts/machine/run_scheduled.py --job fred     # daily: FRED
    pythonw.exe -I <install root>/app/scripts/machine/run_scheduled.py --job bars     # daily: IBKR bars (SPY, VIX, VIX3M), download and merge
    pythonw.exe -I <install root>/app/scripts/machine/run_scheduled.py --job eodhd    # daily: EODHD US stocks (symbols, bars, splits, dividends)
    pythonw.exe -I <install root>/app/scripts/machine/run_scheduled.py --job dividends    # weekly: SPY dividends from State Street
    pythonw.exe -I <install root>/app/scripts/machine/run_scheduled.py --job check    # daily and at sign-in: silence and backup only
    pythonw.exe -I <install root>/app/scripts/machine/run_scheduled.py --job alert_test   # on demand: a deliberate failure, must e-mail

    python.exe -I <install root>/app/scripts/machine/run_scheduled.py --record-install --commit <sha> --tree <sha>   # the installer only
    python.exe -I <install root>/app/scripts/machine/run_scheduled.py --status        # prints the state (counts and times only)

What one run does: ingest/scheduled.py. Exit code: 0 the job worked, 1 it failed, 2 an alert could not be sent, 3 this wrapper itself broke.
The copy is found from this file's own place (two folders up), and ingest must be imported from it: "-I" keeps PYTHONPATH, the user's
site folder and the current folder out of the path.
"""

# DEFINE THE COPY'S ROOT (app/) FROM THIS FILE'S PLACE: app/scripts/machine/run_scheduled.py
APP_ROOT_STR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# FUNCTION: MAIN
def main():
    # pythonw.exe HAS NO CONSOLE (sys.stdout IS None): PRINTS GO TO A BUFFER, THE RUN'S LOG HOLDS WHAT MATTERS
    if sys.stdout is None or sys.stderr is None:
        sys.stdout = sys.stderr = io.StringIO()
    # IMPORT ingest FROM THIS COPY, AND REFUSE ANY OTHER
    sys.path.insert(0, APP_ROOT_STR)
    import ingest
    from ingest import scheduled
    ingest_str = os.path.normcase(os.path.abspath(ingest.__file__))
    try:
        inside_bool = os.path.commonpath([ingest_str, os.path.normcase(APP_ROOT_STR)]) == os.path.normcase(APP_ROOT_STR)
    except ValueError:
        inside_bool = False
    if not inside_bool:
        print(f"❌ ingest was imported from {ingest.__file__}, not from {APP_ROOT_STR}")
        raise SystemExit(3)
    # PARSE THE ARGUMENTS
    parser = argparse.ArgumentParser(description="One scheduled run of the installed copy.")
    parser.add_argument("--job", choices=list(scheduled.JOB_SPEC_DICT))
    parser.add_argument("--record-install", action="store_true", help="write app/INSTALLED.json (the installer only)")
    parser.add_argument("--commit", default="")
    parser.add_argument("--tree", default="")
    parser.add_argument("--status", action="store_true", help="print the state of every job")
    args = parser.parse_args()
    # THE INSTALLER'S RECORD
    if args.record_install:
        if len(args.commit) != 40 or len(args.tree) != 40:
            print("❌ --commit and --tree must be full 40-character hashes")
            raise SystemExit(1)
        record_dict = scheduled.write_install_record_dict(APP_ROOT_STR, args.commit, args.tree)
        print(f"✅ INSTALLED.json written: {len(record_dict['file_sha256_dict'])} files, commit {args.commit[:7]}")
        problem_str = scheduled.get_copy_problem_str(APP_ROOT_STR) or scheduled.get_import_problem_str(APP_ROOT_STR)
        print(f"❌ {problem_str}" if problem_str else f"✅ The jobs' Python imports ingest from {APP_ROOT_STR}")
        raise SystemExit(1 if problem_str else 0)
    # THE STATE
    if args.status:
        layout_dict = scheduled.get_layout_dict(APP_ROOT_STR)
        state_dict = scheduled.read_state_dict(layout_dict["state_file_str"])
        for job_str, job_state_dict in sorted(state_dict["job_dict"].items()):
            print(f"{job_str:<11} last {job_state_dict.get('last_outcome_str', '-'):<12} exit {job_state_dict.get('last_exit_code_int')} "
                  f"at {job_state_dict.get('last_start_utc', '-')} | last success {job_state_dict.get('last_success_utc', '-')} "
                  f"| failing since {job_state_dict.get('failing_since_utc', '-')}")
        print(f"open silence alerts: {', '.join(sorted(state_dict['alert_dict'])) or 'none'}")
        print(f"copy: {scheduled.get_copy_problem_str(APP_ROOT_STR) or 'matches INSTALLED.json'}")
        raise SystemExit(0)
    if not args.job:
        parser.error("--job is required")
    # THE RUN; IF THIS WRAPPER ITSELF BREAKS, TRY ONE ALERT (TYPE ONLY) AND END WITH 3
    try:
        result_dict = scheduled.run_scheduled_dict(args.job, APP_ROOT_STR)
    except Exception as error:
        scheduled.send_alert_str(f"wrapper broke ({args.job})", f"The scheduled wrapper itself failed: {type(error).__name__}. Its run did not complete.")
        raise SystemExit(3)
    print(f"{args.job}: {result_dict['outcome_str']}, exit code {result_dict['exit_code_int']}, log {result_dict['log_path_str']}")
    raise SystemExit(result_dict["exit_code_int"])

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    main()
