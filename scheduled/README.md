# Scheduled ingest (Task Scheduler, as nico, only when signed in)

Decided 2026-12-11 (project document `claude/HANDOFF_2026-12-11_infra_phase_c_decided.md`): hourly news while IB Gateway is signed in,
daily FRED, tasks that run "only when logged on" as nico (no stored password), alerts by e-mail through the bot address, covering failed
runs, runs that did not happen, and the nightly Windows backup. Added the same day: the IBKR bars (SPY 1-minute, VIX and VIX3M daily and
1-minute), downloaded and merged once a day at 14:20 Doha, after 06:00 New York all year (a session is settled from then); and SPY
dividends, weekly, with State Street's workbook fetched from its fixed address instead of a hand download. Added 2026-12-16: EODHD US stocks,
daily at 15:10 Doha (`download_eodhd_us.py --apply --max-minutes 50`; the EODHD token in nico's Credential Manager).

| File | Role |
|---|---|
| `install_scheduled.ps1` | makes the installed copy of the clone's current commit, its venv, and registers the seven tasks |
| `../scripts/machine/run_scheduled.py` | what each task starts (in the copy): one job, its checks, its alerts |
| `../ingest/scheduled.py` | the logic: copy check, time limit, log, state, alerts, silence, backup status |
| `../scripts/ingest/run_bar_jobs.py` | the bar job: checks the bar folders, then the two downloads and the two merges, one process each |
| `../scripts/machine/store_alert_mail.py` | stores the bot address, its app password and the recipient in nico's Credential Manager |
| `../scripts/machine/store_healthcheck_url.py` | stores a job's healthchecks.io ping link in nico's Credential Manager |
| `so_health.ps1` | one read-only look: every SO task, each job's last success, the EODHD backfill, the Gateway ports, the executor's STOP file |

**Why a copy.** A task that ran the clone would run whatever branch is checked out there, and the clone's venv installs `ingest` in
editable mode (it points back to the clone). The copy is `git archive` of one commit in `%LOCALAPPDATA%\so_ingest\app`, with its own venv
(`setup_venv.py --no-project`: the package is not installed in it; `PYTHONPATH` points to `app`). Before every job the wrapper checks every file
against `app\INSTALLED.json` and that the job's Python imports `ingest` from `app`; manifests name the installed commit. After every merged
change that should reach the schedule, run `install_scheduled.ps1 -Apply` again (it refuses a clone with uncommitted changes or not on main).

**Why "only when logged on".** Without a stored password, "run whether logged on or not" cannot read Credential Manager (the FRED key, the mail
settings); IB Gateway needs nico signed in anyway. So nothing runs while nobody is signed in. The check task runs 10 minutes after each sign-in
and reports what was missed. The tasks use `pythonw.exe`: no console window opens every hour.

**Alerts.** A failure mails at once, then once a day while it lasts, then once when the job works again. IB Gateway not reachable
(exit code 3) and "connected but IBKR did not answer" (exit code 4) mail only from the second failed run in a row (50 minutes): a
restart or a short outage on IBKR's side costs one hourly run now and then. Silence (a job's last success older
than its limit while nothing is failing) and the backup (`last_status.json` missing, failed, or older than 30 hours) mail at most once a day
each. A mail holds counts, durations, run ids and the masked tail of the run's log: no date on or after `print_dates_before`, no secret.
Exit codes of a run: 0 the job worked, 1 it failed, 2 an alert could not be sent (see its log), 3 the wrapper itself broke.

**How a scheduled merge stays safe (the bars).** A merge writes raw, and an interrupted one does not clear itself. So the bar job first checks
the bar folders: a journal of an interrupted merge, or a bar lock left by anything but a download, stops it before any step with exit code 5
("needs a person, nothing was run"); the mail says to run `restore_pending_merge.py` (dry run, then `--apply`) or `--break-lock`. A download is
stopped after 25 minutes (safe: staging only, its lock clears itself); a merge is never stopped by the bar job, only by the task's 90-minute
limit if it hangs, and then its journal stops the next run. Merges run with `--fail-on-skip` and without `--include-partial`: a staged file that
is not added (a partial session, a candle problem, a date already in raw) or a daily row that differs from raw makes the run end with exit 2
and mail, every day, until a person decides. Bars missed one day are fetched the next (a download starts after the last date present).

**Where things are.** `%LOCALAPPDATA%\so_ingest\logs\` (one log per run, kept 60 days), `state\state.json`, `app\`, `venv\`. The backup status
file is `<target root>\_backup_logs\last_status.json` unless `backup_status_file` is set in `config\local.toml`.

**The outside health ping (added 2026-12-16).** Everything here runs only while nico is signed in, so a machine that is off, restarting
or signed out sends no alert at all: silence is detected only by the machine that went silent. healthchecks.io (free Hobbyist plan, 20
checks) closes that gap from outside: each job whose link is stored calls it after a run that worked, and calls `<link>/fail` when an alert
could not be sent; healthchecks.io mails when a call is late. A failure that was mailed pings nothing. The most useful check is `check`
(daily, and at each sign-in): one link that covers the machine being off. Then `eodhd` and `bars` (daily). Links live in Credential
Manager only (`store_healthcheck_url.py --job <job>`); with no link stored a run just logs "no link stored".
