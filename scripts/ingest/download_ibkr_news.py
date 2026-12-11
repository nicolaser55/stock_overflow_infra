import json
import argparse
# IMPORT THE CONFIGURATION, THE RUN RECORDS AND THE NEWS MODULES
from ingest import config
from ingest.records import ScriptRun
from ingest import news
from ingest.ibkr_news import NewsApp, install_quiet_error_hooks

"""
Collect IBKR news (Briefing.com BRFG): headlines and article bodies, ADD-ONLY (docs/DATA_CONTRACT.md version 4)

    python scripts/ingest/download_ibkr_news.py                 # DRY RUN: pull the headlines and count what is new; write nothing, no body
    python scripts/ingest/download_ibkr_news.py --apply         # add the new headlines, then fetch bodies (at most 2000, 35 minutes)
    python scripts/ingest/download_ibkr_news.py --apply --backfill          # page to the end of IBKR's history (fills a gap)
    python scripts/ingest/download_ibkr_news.py --apply --merge-only        # only merge staging files a stopped run left (no IB Gateway)

Needs IB Gateway signed in (client id ibkr_news_client_id in config/local.toml, default 11). Runs hourly through the scheduled tasks
(scheduled/install_scheduled.ps1). The first --apply run pages through the whole history IBKR keeps (about 90 pages, a few minutes); the
bodies of that history then arrive over the next runs. Output is counts only: never a headline, a body, an IBKR error text or a date.

Exit code: 0 done; 1 stopped (nothing more written); 2 finished with problems (gaps between pages, a page limit, an unreadable item, a torn
staging line: see the summary); 3 IB Gateway not reachable; 4 IBKR connected but did not answer (timeouts).
"""

# FUNCTION: MAIN
def main():
    """
    Parses the arguments, merges leftovers, pulls, merges, fetches bodies.
    """
    # PARSE THE ARGUMENTS
    parser = argparse.ArgumentParser(description="Collect IBKR news headlines and bodies (dry run by default).")
    parser.add_argument("--apply", action="store_true", help="really write (default: dry run)")
    parser.add_argument("--backfill", action="store_true", help="page to the end of IBKR's history even when raw holds items")
    parser.add_argument("--merge-only", action="store_true", help="only merge staging files left by a stopped run (no connection)")
    parser.add_argument("--max-bodies", type=int, default=news.MAX_BODY_COUNT_INT, help=f"bodies fetched at most (default {news.MAX_BODY_COUNT_INT}; 0 = none)")
    parser.add_argument("--max-body-minutes", type=float, default=news.MAX_BODY_MINUTES, help=f"minutes spent on bodies at most (default {news.MAX_BODY_MINUTES})")
    parser.add_argument("--skip-root-check", action="store_true", help="bypass the target root check (tests on temporary folders only)")
    parser.add_argument("--break-lock", action="store_true", help="remove a lock left by a run that is gone (crash, closed window)")
    args = parser.parse_args()
    # NO NEWS TEXT IN AN UNEXPECTED ERROR; STOP UNLESS THE TARGET ROOT IS THE QUARANTINE (A BAR MERGE'S JOURNAL DOES NOT CONCERN THESE FILES)
    install_quiet_error_hooks()
    config.check_target_root_str(args.skip_root_check, lock_name_list_in=[news.NEWS_LOCK_NAME_STR])
    for folder_str in news.get_folder_dict().values():
        if folder_str.endswith("/"):
            config.check_write_path_str(folder_str, args.skip_root_check)
    exit_code_int, summary_dict = 0, {}
    # ONE LOCK FOR THE WHOLE RUN (A DRY RUN HOLDS NONE AND WRITES NO MANIFEST)
    with ScriptRun("download_ibkr_news", vars(args), news.NEWS_LOCK_NAME_STR, record_bool_in=args.apply, break_lock_bool_in=args.break_lock) as run:
        app = None
        try:
            if not args.merge_only:
                app = NewsApp()
                print(f"Connecting to IB Gateway (port {config.IBKR_PORT_INT}, client id {news.NEWS_CLIENT_ID_INT}) ...")
                if not app.connect_app(client_id_int_in=news.NEWS_CLIENT_ID_INT):
                    print("❌ No connection: is IB Gateway signed in, with the API on?")
                    run.stop_reason_str = "IB Gateway not reachable"
                    raise SystemExit(3)
            summary_dict = news.run_news_dict(app, run.run_id_str, args.apply, max_body_count_int_in=args.max_bodies,
                                              max_body_minutes_in=args.max_body_minutes, backfill_bool_in=args.backfill)
        except news.NewsNoAnswerError as error:
            # IBKR CONNECTED BUT DID NOT ANSWER: EXIT 4, WHICH THE SCHEDULED WRAPPER REPORTS ONLY FROM THE SECOND FAILED RUN IN A ROW
            print(f"❌ {error}")
            run.stop_reason_str = str(error)
            raise SystemExit(4)
        except news.NewsError as error:
            print(f"❌ {error}")
            run.stop_with_reason(str(error))
        except SystemExit:
            raise
        except Exception as error:
            # THE TYPE ONLY: A MESSAGE COULD QUOTE NEWS TEXT
            print(f"❌ Unexpected {type(error).__name__} (message hidden)")
            run.stop_with_reason(f"unexpected {type(error).__name__}")
        finally:
            if app is not None:
                app.disconnect_app()
        problem_list = news.get_problem_str_list(summary_dict)
        summary_dict["problem_list"] = problem_list
        run.summary_dict.update(summary_dict)
        if problem_list:
            run.status_override_str = "finished_with_problems"
            exit_code_int = 2
    # DISPLAY THE SUMMARY (COUNTS ONLY)
    print(f"\n=== IBKR news ({'APPLY' if args.apply else 'DRY RUN, nothing written'}) ===")
    print(json.dumps(summary_dict, indent=2))
    print(("❌ Finished with problems: " + "; ".join(problem_list)) if problem_list else "✅ Done")
    raise SystemExit(exit_code_int)

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # RUN THE MAIN FUNCTION
    main()
