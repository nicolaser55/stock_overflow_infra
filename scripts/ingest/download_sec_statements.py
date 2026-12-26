import json
import argparse
# IMPORT THE CONFIGURATION, THE RUN RECORDS AND THE SEC MODULE
from ingest import config
from ingest.records import ScriptRun
from ingest import sec_statements

"""
Download SEC's Financial Statement Data Sets: numbers of 10-K and 10-Q reports, one ZIP a quarter from 2009 (APPEND-ONLY; contract version 7)

    python scripts/ingest/download_sec_statements.py                     # DRY RUN: the page, the oldest and the newest quarter fetched and checked, nothing written
    python scripts/ingest/download_sec_statements.py --apply             # every quarter not published yet, oldest first (about 70 at first)
    python scripts/ingest/download_sec_statements.py --apply --max-quarters 4

Needs sec_user_agent in config/local.toml (a name and an e-mail address: SEC's fair-access rule). A stopped run loses nothing: a quarter is logged
only once written, and the next run goes on. Folders: store01_rawzone/sec_statements/ (published), sec_statements_staging/quarter_log.csv and
_ingest/downloads/sec_statements/<run id>/ (the ZIPs as received). Output is counts only.
Exit code: 0 done, 1 stopped.
"""

# FUNCTION: MAIN
def main():
    # PARSE THE ARGUMENTS
    parser = argparse.ArgumentParser(description="Download SEC's financial statement data sets (dry run by default).")
    parser.add_argument("--apply", action="store_true", help="really write (default: dry run)")
    parser.add_argument("--max-quarters", type=int, default=None, help="fetch at most this many quarters")
    parser.add_argument("--break-lock", action="store_true", help="remove a lock left by a run that is gone (crash, closed window)")
    args = parser.parse_args()
    # STOP UNLESS THE TARGET ROOT IS SET, EXISTS AND IS THE QUARANTINE (AN INTERRUPTED BAR MERGE DOES NOT CONCERN THESE FILES)
    config.check_target_root_str(lock_name_list_in=[sec_statements.LOCK_STR])
    # RUN UNDER THE SOURCE'S LOCK AND MANIFEST
    with ScriptRun("download_sec_statements", vars(args), sec_statements.LOCK_STR, record_bool_in=args.apply, break_lock_bool_in=args.break_lock) as run:
        try:
            sec_statements.run_dict(run.run_id_str, args.apply, max_quarters_int_in=args.max_quarters, summary_dict_in=run.summary_dict)
        except sec_statements.SecInsiderError as error:
            print(f"❌ {error}")
            run.stop_with_reason(str(error))
    # DISPLAY THE SUMMARY (COUNTS ONLY)
    print(f"\n=== SEC financial statements ({'APPLY' if args.apply else 'DRY RUN, nothing written'}) ===")
    print(json.dumps(run.summary_dict, indent=2))
    print(f"✅ quarters {'published' if args.apply else 'checked'} {run.summary_dict['quarter_fetched_int']}, left {run.summary_dict['quarter_left_int']}")
    raise SystemExit(0)

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # RUN THE MAIN FUNCTION
    main()
