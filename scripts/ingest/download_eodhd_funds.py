import json
import argparse
# IMPORT THE CONFIGURATION, THE RUN RECORDS AND THE EODHD MODULES
from ingest import config
from ingest.records import ScriptRun
from ingest import eodhd, eodhd_funds

"""
Download the daily bars, splits and dividends of named US-listed funds from EODHD, by hand (WRITTEN ONCE; contract version 9)

    python scripts/ingest/download_eodhd_funds.py --symbols SPY,QQQ             # DRY RUN: fetched and checked (3 calls a fund), nothing written
    python scripts/ingest/download_eodhd_funds.py --symbols SPY,QQQ --apply     # the same, then written; a fund already there is skipped
    python scripts/ingest/download_eodhd_funds.py --find-index NASDAQ           # names of matching indexes in EODHD's list; no values, nothing written

The token is the one of the US stocks (scripts/machine/store_eodhd_key.py). Output is counts and names only.
Exit code: 0 done, 1 stopped.
"""

# FUNCTION: MAIN
def main():
    # PARSE THE ARGUMENTS
    parser = argparse.ArgumentParser(description="Download named US funds from EODHD (dry run by default).")
    task_group = parser.add_mutually_exclusive_group(required=True)
    task_group.add_argument("--symbols", help="fund codes, separated by commas")
    task_group.add_argument("--find-index", help="list the indexes whose name holds this text")
    parser.add_argument("--apply", action="store_true", help="really write (default: dry run)")
    parser.add_argument("--break-lock", action="store_true", help="remove a lock left by a run that is gone (crash, closed window)")
    args = parser.parse_args()
    if args.find_index and args.apply:
        parser.error("--find-index writes nothing: leave out --apply")
    # STOP UNLESS THE TARGET ROOT IS SET, EXISTS AND IS THE QUARANTINE
    config.check_target_root_str(lock_name_list_in=[eodhd_funds.LOCK_STR])
    # RUN UNDER THE SOURCE'S LOCK AND MANIFEST
    with ScriptRun("download_eodhd_funds", vars(args), eodhd_funds.LOCK_STR, record_bool_in=args.apply, break_lock_bool_in=args.break_lock) as run:
        try:
            if args.find_index:
                match_list = eodhd_funds.find_index_list(args.find_index)
                for code_str, name_str in match_list:
                    print(f"{code_str:20} {name_str}")
                print(f"✅ indexes found: {len(match_list)}")
                raise SystemExit(0)
            symbol_str_list = [symbol_str.strip().upper() for symbol_str in args.symbols.split(",") if symbol_str.strip()]
            summary_dict = eodhd_funds.run_dict(symbol_str_list, run.run_id_str, args.apply)
        except eodhd.EodhdError as error:
            print(f"❌ {error}")
            run.stop_with_reason(str(error))
        run.summary_dict.update(summary_dict)
    # DISPLAY THE SUMMARY (COUNTS ONLY)
    print(f"\n=== EODHD US funds ({'APPLY' if args.apply else 'DRY RUN, nothing written'}) ===")
    print(json.dumps(summary_dict, indent=2))
    print(f"✅ funds {'published' if args.apply else 'checked'} {len(summary_dict)}, already there {len(set(symbol_str_list)) - len(summary_dict)}")
    raise SystemExit(0)

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # RUN THE MAIN FUNCTION
    main()
