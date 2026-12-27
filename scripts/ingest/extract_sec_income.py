import json
import argparse
# IMPORT THE CONFIGURATION, THE RUN RECORDS AND THE SEC MODULE
from ingest import config
from ingest.records import ScriptRun
from ingest import sec_statements

"""
Add the income table (operating profit, costs, profit before tax, interest, net income, earnings per share) to the SEC financial statement quarters
already published, from the ZIPs kept on this machine (NO NETWORK; APPEND-ONLY; contract version 8)

    python scripts/ingest/extract_sec_income.py                     # DRY RUN: the oldest and the newest quarter read and checked, nothing written
    python scripts/ingest/extract_sec_income.py --apply             # every published quarter that lacks the table

Run it after download_sec_statements.py --apply. Each ZIP must have the SHA-256 in quarter_log.csv. A stopped run loses nothing: a quarter is logged only
once written, and the next run goes on. Writes store01_rawzone/sec_statements/income/ and sec_statements_staging/income_log.csv; the other files stay as
they are. Output is counts only.
Exit code: 0 done, 1 stopped.
"""

# FUNCTION: MAIN
def main():
    # PARSE THE ARGUMENTS
    parser = argparse.ArgumentParser(description="Add the income table to the published SEC financial statement quarters (dry run by default).")
    parser.add_argument("--apply", action="store_true", help="really write (default: dry run)")
    parser.add_argument("--break-lock", action="store_true", help="remove a lock left by a run that is gone (crash, closed window)")
    args = parser.parse_args()
    # STOP UNLESS THE TARGET ROOT IS SET, EXISTS AND IS THE QUARANTINE (AN INTERRUPTED BAR MERGE DOES NOT CONCERN THESE FILES)
    config.check_target_root_str(lock_name_list_in=[sec_statements.LOCK_STR])
    # RUN UNDER THE SOURCE'S LOCK AND MANIFEST
    with ScriptRun("extract_sec_income", vars(args), sec_statements.LOCK_STR, record_bool_in=args.apply, break_lock_bool_in=args.break_lock) as run:
        try:
            sec_statements.run_income_dict(run.run_id_str, args.apply, summary_dict_in=run.summary_dict)
        except sec_statements.SecStatementsError as error:
            print(f"❌ {error}")
            run.stop_with_reason(str(error))
    # DISPLAY THE SUMMARY (COUNTS ONLY)
    print(f"\n=== SEC income table ({'APPLY' if args.apply else 'DRY RUN, nothing written'}) ===")
    print(json.dumps(run.summary_dict, indent=2))
    print(f"✅ quarters {'published' if args.apply else 'checked'} {run.summary_dict['quarter_read_int']}, left {run.summary_dict['quarter_left_int']}")
    raise SystemExit(0)

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # RUN THE MAIN FUNCTION
    main()
