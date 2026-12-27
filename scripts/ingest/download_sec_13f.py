import json
import argparse
# IMPORT THE CONFIGURATION, THE RUN RECORDS AND THE SEC MODULES
from ingest import config
from ingest.records import ScriptRun
from ingest import sec_13f, sec_insider

"""
Download SEC's Form 13F Data Sets and the CUSIP-ticker pairs of its fails-to-deliver files, from 2013 (APPEND-ONLY; contract version 10)

    python scripts/ingest/download_sec_13f.py                     # DRY RUN: both pages, the oldest and the newest file of each fetched and checked, nothing written
    python scripts/ingest/download_sec_13f.py --apply             # every period not published yet, oldest first (about 55 and 330 files, 3.5 GB, at first)
    python scripts/ingest/download_sec_13f.py --apply --max-periods 4

Needs sec_user_agent in config/local.toml (a name and an e-mail address: SEC's fair-access rule). A stopped run loses nothing: a period is logged only once
written, and the next run goes on. Folders: store01_rawzone/sec_13f/ (published), sec_13f_staging/period_log.csv and _ingest/downloads/sec_13f/<run id>/ (the
ZIPs as received). Output is counts only.
Exit code: 0 done, 1 stopped.
"""

# FUNCTION: MAIN
def main():
    # PARSE THE ARGUMENTS
    parser = argparse.ArgumentParser(description="Download SEC's Form 13F data sets and CUSIP-ticker pairs (dry run by default).")
    parser.add_argument("--apply", action="store_true", help="really write (default: dry run)")
    parser.add_argument("--max-periods", type=int, default=None, help="fetch at most this many periods of each source")
    parser.add_argument("--break-lock", action="store_true", help="remove a lock left by a run that is gone (crash, closed window)")
    args = parser.parse_args()
    # STOP UNLESS THE TARGET ROOT IS SET, EXISTS AND IS THE QUARANTINE (AN INTERRUPTED BAR MERGE DOES NOT CONCERN THESE FILES)
    config.check_target_root_str(lock_name_list_in=[sec_13f.LOCK_STR])
    # RUN UNDER THE SOURCE'S LOCK AND MANIFEST
    with ScriptRun("download_sec_13f", vars(args), sec_13f.LOCK_STR, record_bool_in=args.apply, break_lock_bool_in=args.break_lock) as run:
        try:
            sec_13f.run_dict(run.run_id_str, args.apply, max_periods_int_in=args.max_periods, summary_dict_in=run.summary_dict)
        except sec_insider.SecInsiderError as error:
            print(f"❌ {error}")
            run.stop_with_reason(str(error))
    # DISPLAY THE SUMMARY (COUNTS ONLY)
    print(f"\n=== SEC 13F and CUSIP-ticker pairs ({'APPLY' if args.apply else 'DRY RUN, nothing written'}) ===")
    print(json.dumps(run.summary_dict, indent=2))
    for source_str, source_dict in run.summary_dict.items():
        print(f"✅ {source_str}: periods {'published' if args.apply else 'checked'} {source_dict['period_fetched_int']}, left {source_dict['period_left_int']}")
    raise SystemExit(0)

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # RUN THE MAIN FUNCTION
    main()
