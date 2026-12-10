import argparse
# IMPORT THE CONFIGURATION AND THE NEWS MODULE
from ingest import config
from ingest.ibkr_news import NewsApp, install_quiet_error_hooks, run_news_probe, run_news_depth_probe

"""
What news does IBKR give this account? (READ-ONLY: nothing is saved, no lock; needs IB Gateway signed in)

    python scripts/ingest/probe_ibkr_news.py
    python scripts/ingest/probe_ibkr_news.py --depth                   # every provider of the account; pages back to 2004 (up to ~30 min)
    python scripts/ingest/probe_ibkr_news.py --depth --providers BRFG

For each free provider: whether headlines come through SPY and through the provider's own "broadtape" contract, how far back they go (June of
each past year), how IBKR treats the start and end dates, and whether article bodies come. Prints counts only, never a headline or an error
text, and names no year whose sample month is not wholly before print_dates_before. Takes about five minutes.
"""

# FUNCTION: MAIN
def main():
    """
    Connects, runs the probe and disconnects.
    """
    # PARSE THE ARGUMENTS
    parser = argparse.ArgumentParser(description="Count the news IBKR gives this account (read-only).")
    parser.add_argument("--first-year", type=int, default=2005, help="oldest year sampled (default: 2005)")
    parser.add_argument("--depth", action="store_true", help="page back through history instead of sampling June of each year")
    parser.add_argument("--providers", nargs="*", default=None, help="with --depth: providers to probe (default: every provider of the account)")
    args = parser.parse_args()
    # STOP WHEN THE PRINT CUT-OFF IS NOT USABLE; NO NEWS TEXT IN AN UNEXPECTED ERROR
    if config.PRINT_DATES_BEFORE_PROBLEM_STR:
        print(f"❌ {config.PRINT_DATES_BEFORE_PROBLEM_STR}")
        raise SystemExit(1)
    install_quiet_error_hooks()
    # CONNECT
    app = NewsApp()
    print(f"Connecting to IB Gateway (port {config.IBKR_PORT_INT}) ...")
    if not app.connect_app():
        print("❌ No connection. Is IB Gateway signed in, with the API on?")
        raise SystemExit(1)
    # RUN THE PROBE
    try:
        found_bool = run_news_depth_probe(app, args.providers, args.first_year - 1) if args.depth else run_news_probe(app, args.first_year)
    finally:
        app.disconnect_app()
    # EXIT 1 WHEN NO HEADLINE CAME
    print("\n✅ Probe finished (nothing saved)" if found_bool else "\n❌ Probe finished: no headline came")
    raise SystemExit(0 if found_bool else 1)

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # RUN THE MAIN FUNCTION
    main()
