import json
import argparse
# IMPORT THE CONFIGURATION, THE RUN RECORDS AND THE EODHD MODULE
from ingest import config
from ingest.records import ScriptRun
from ingest import eodhd

"""
Download EODHD's US common stocks (listed and delisted): symbol lists, daily bars, splits and dividends (APPEND-ONLY; contract version 5)

    python scripts/ingest/download_eodhd_us.py                    # DRY RUN: the symbol lists, one bulk session and 3 symbols (AAPL,
                                                                  # NVDA, TSLA) fetched and checked (about 310 calls); nothing written.
                                                                  # split_close_moved_by_ratio_int = split_checked_int: closes are as traded
    python scripts/ingest/download_eodhd_us.py --apply            # symbol lists, every bulk session to fetch, then the backfill
    python scripts/ingest/download_eodhd_us.py --apply --max-minutes 50   # the scheduled run: no new backfill chunk after 50 minutes

The first --apply run fixes the bulk start (the last settled session) and starts the backfill of every symbol (3 calls each). It stops
before the day's calls run out (EODHD: 100,000 a day, reset 00:00 GMT, CALL_RESERVE_INT kept), and the next run goes on where it
stopped; the backfill takes one or two days. Afterwards a daily run costs about 310 calls.

Folders: store01_rawzone/eodhd_us/ (published), eodhd_us_staging/ (backfill and bulk logs, state), eodhd_us_backup_latest/, and
_ingest/downloads/eodhd_us/<run id>/ (every answer as received, gzip, with SHA256SUMS.txt). The token is read from Windows Credential
Manager (scripts/machine/store_eodhd_key.py). Output is counts only; a date is shown only if it is before print_dates_before.
Exit code: 0 done (a backfill left for later runs is normal), 1 stopped.
"""

# FUNCTION: MAIN
def main():
    """
    Parses the arguments and runs the download.
    """
    # PARSE THE ARGUMENTS
    parser = argparse.ArgumentParser(description="Download EODHD US common stocks: symbols, bars, splits, dividends (dry run by default).")
    parser.add_argument("--apply", action="store_true", help="really write (default: dry run)")
    parser.add_argument("--max-minutes", type=float, default=None, help="start no new backfill chunk after this many minutes")
    parser.add_argument("--max-calls", type=int, default=None, help="use at most this many API calls in this run")
    parser.add_argument("--sample", type=int, default=3, help="dry run: symbols backfilled without writing (default 3)")
    parser.add_argument("--skip-root-check", action="store_true", help="bypass the target root check (tests on temporary folders only)")
    parser.add_argument("--break-lock", action="store_true", help="remove a lock left by a run that is gone (crash, closed window)")
    args = parser.parse_args()
    # STOP UNLESS THE TARGET ROOT IS SET, EXISTS AND IS THE QUARANTINE (AN INTERRUPTED BAR MERGE DOES NOT CONCERN THESE FILES)
    config.check_target_root_str(args.skip_root_check, lock_name_list_in=[eodhd.LOCK_STR])
    # RUN UNDER THE SOURCE'S LOCK AND MANIFEST
    with ScriptRun("download_eodhd_us", vars(args), eodhd.LOCK_STR, record_bool_in=args.apply, break_lock_bool_in=args.break_lock) as run:
        try:
            eodhd_run = eodhd.EodhdRun(run.run_id_str, args.apply)
            summary_dict = eodhd_run.run_dict(args.max_minutes, args.sample, args.max_calls)
        except eodhd.EodhdError as error:
            # WHAT WAS PUBLISHED BEFORE THE STOP STAYS (EVERY STEP IS LOGGED ONLY ONCE WRITTEN); ITS ANSWERS' CHECKSUMS ARE KEPT
            if "eodhd_run" in locals():
                eodhd_run.write_sha_list()
                run.summary_dict.update(eodhd_run.summary_dict)
            print(f"❌ {error}")
            run.stop_with_reason(str(error))
        run.summary_dict.update(summary_dict)
    # DISPLAY THE SUMMARY (COUNTS ONLY)
    print(f"\n=== EODHD US ({'APPLY' if args.apply else 'DRY RUN, nothing written'}) ===")
    print(json.dumps(summary_dict, indent=2))
    backfill_dict = summary_dict["backfill_dict"]
    if backfill_dict["split_checked_int"]:
        print(f"{'✅' if backfill_dict['split_close_moved_by_ratio_int'] == backfill_dict['split_checked_int'] else '⚠️'} split check: the close moved by the "
              f"split ratio at {backfill_dict['split_close_moved_by_ratio_int']} of {backfill_dict['split_checked_int']} splits (as traded, not adjusted)")
    print(f"✅ symbols {summary_dict['symbol_dict']}; bulk sessions {'fetched' if args.apply else 'checked'} {summary_dict['bulk_dict']['session_count_int']}, "
          f"left {summary_dict['bulk_dict']['session_left_int']}; backfill symbols left {backfill_dict['symbol_left_int']} "
          f"(about {backfill_dict['calls_needed_for_the_rest_int']} calls)")
    raise SystemExit(0)

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # RUN THE MAIN FUNCTION
    main()
