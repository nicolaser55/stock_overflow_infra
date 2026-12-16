import sys
import getpass
import keyring

"""
Store the outside health-ping links (healthchecks.io) in this account's credential store (Windows Credential Manager), never in a file

    python scripts/machine/store_healthcheck_url.py --job check     # asks for the ping link of the "SO ingest check" task (hidden)
    python scripts/machine/store_healthcheck_url.py --check         # says which jobs have a link (never the link)
    python scripts/machine/store_healthcheck_url.py --test check    # calls that job's link once (healthchecks.io then shows it "up")

One link per job, made on healthchecks.io (free Hobbyist plan) as a check whose period matches the task. A link is a secret of sorts: anyone
who has it can mark the check up. Keep your own copy in Enpass. Read by ingest/scheduled.py (ping_healthcheck_str).
"""

# DEFINE THE ENTRIES (THE SAME AS ingest/scheduled.py; THIS SCRIPT IMPORTS ingest ONLY FOR --test)
SERVICE_STR = "stock_overflow_infra"
USER_FORMAT_STR = "healthcheck_{job}_url"
JOB_LIST = ["check", "eodhd", "bars", "news", "fred", "dividends"]
PREFIX_STR = "https://hc-ping.com/"

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    argument_list = sys.argv[1:]
    # SAY WHICH JOBS HAVE A LINK
    if argument_list == ["--check"]:
        for job_str in JOB_LIST:
            stored_str = keyring.get_password(SERVICE_STR, USER_FORMAT_STR.format(job=job_str)) or ""
            print(f"{job_str:10} {'link stored' if stored_str else 'no link'}")
        raise SystemExit(0)
    # CALL ONE LINK ONCE
    if len(argument_list) == 2 and argument_list[0] == "--test" and argument_list[1] in JOB_LIST:
        from ingest import scheduled
        result_str = scheduled.ping_healthcheck_str(argument_list[1], True)
        print(f"{'✅' if result_str == 'sent' else '❌'} {argument_list[1]}: {result_str}")
        raise SystemExit(0 if result_str == "sent" else 1)
    # STORE ONE LINK
    if len(argument_list) == 2 and argument_list[0] == "--job" and argument_list[1] in JOB_LIST:
        job_str = argument_list[1]
        url_str = getpass.getpass(f"Ping link of the '{job_str}' check (starts with {PREFIX_STR}; hidden), then Enter: ").strip()
        if not (url_str.startswith(PREFIX_STR) and len(url_str) > len(PREFIX_STR) + 20 and " " not in url_str):
            print(f"❌ A healthchecks.io ping link starts with {PREFIX_STR} followed by a long id. Nothing stored.")
            raise SystemExit(1)
        keyring.set_password(SERVICE_STR, USER_FORMAT_STR.format(job=job_str), url_str)
        ok_bool = keyring.get_password(SERVICE_STR, USER_FORMAT_STR.format(job=job_str)) == url_str
        print(f"✅ Stored the '{job_str}' link ({len(url_str)} characters)" if ok_bool else "❌ Read-back failed")
        raise SystemExit(0 if ok_bool else 1)
    print(f"Use --job <job>, --check or --test <job>; jobs: {', '.join(JOB_LIST)}")
    raise SystemExit(2)
