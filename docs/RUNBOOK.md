# Runbook

Commands run from the repository root with the venv's Python (`venv-infra\Scripts\python.exe`, written `python` below), on the
desktop (the laptop ingest was retired on 2026-11-12). `config/local.toml` gives the target root: the quarantine.

Exit codes: 0 done; 1 stopped (nothing written, or the step was undone); 2 finished with problems (some sessions or files were not
saved, or a daily merge was rolled back: see the log; the manifest says `finished_with_problems`); 3 IB Gateway / TWS not reachable
(downloads and news; nothing written); 4 IBKR connected but did not answer (news); 5 the scheduled bar job found something a person must
look at first (nothing run). Printed output shows a date only
when it is before `print_dates_before` (`####-##-##` otherwise).

## New SPY sessions

1. Start IB Gateway and sign in. API settings: socket port 4001, **Read-Only API** on.
2. Plan, without a connection: `python scripts\ingest\download_ibkr_ohlcv.py --list`
   - By default the plan is every settled session after the last date present in raw and staging. A session is settled from
     06:00 New York on the calendar day after it: download the morning after (raw keeps the first stored print forever).
   - `--start` / `--end` / `--dates` choose other sessions.
3. Download into staging: `python scripts\ingest\download_ibkr_ohlcv.py`
   - The run's manifest path is printed first.
   - Each session prints `complete`, `partial` (saved after the last attempt and flagged), or the error.
4. Check the merge (dry run): `python scripts\ingest\merge_staging_into_raw.py`. Read the decisions: `add`, or
   `skip: <reason>`.
5. Merge: `python scripts\ingest\merge_staging_into_raw.py --apply`
   - `--include-partial` also adds the sessions IBKR has with gaps.
   - `--fail-on-skip` (the scheduled run) ends with exit 2 when a staged file is not added.
6. Optional, to tidy the folder: `python scripts\ingest\organize_ohlcv_data.py`, then the same command with `--apply`.
7. *(Archived research only, ended 2026-12-16: skip it for version 2.)* In `stock_overflow_workspace`, on the desktop, as yourself:
   - `scripts\fix_raw_bad_ticks.py` (dry run first);
   - pipeline step 00;
   - then the refresh of the development view, with `--run-pipeline`. The refresh stops with "pipeline is stale" otherwise.
     It may also slide the holdout window.

## New VIX / VIX3M data

1. Plan: `python scripts\ingest\download_ibkr_index.py --list`
   - Options: `--symbols VIX VIX3M`, `--bars 1min daily`, `--from-start` to fill gaps anywhere.
2. Download: `python scripts\ingest\download_ibkr_index.py`
3. Check the merge, then merge: `python scripts\ingest\merge_index_staging_into_raw.py`, then with `--apply`.
4. *(Archived research only.)* Refresh the development view in the research workspace, as above.

## What news IBKR gives (read-only probe)

`python scripts\ingest\probe_ibkr_news.py`, with IB Gateway signed in and the free providers enabled (Configure > Settings > API >
News Configuration). About five minutes. `--depth` (up to half an hour) pages back through history and counts items per year. It saves nothing and prints counts only: never a headline, an error text, or a year on or after
`print_dates_before`.

## News (IBKR, Briefing.com BRFG)

Runs by itself every hour through the scheduled tasks (below) while IB Gateway is signed in. By hand, with IB Gateway signed in:

```powershell
.\venv-infra\Scripts\python.exe scripts\ingest\download_ibkr_news.py                    # dry run: pull headlines, count what is new
.\venv-infra\Scripts\python.exe scripts\ingest\download_ibkr_news.py --apply            # add new headlines, then up to 2000 bodies
.\venv-infra\Scripts\python.exe scripts\ingest\download_ibkr_news.py --apply --backfill # page through the whole history (fills a gap)
.\venv-infra\Scripts\python.exe scripts\ingest\download_ibkr_news.py --apply --merge-only   # merge what a stopped run left (no Gateway)
```

- The first `--apply` pulls the whole history IBKR keeps (about 90 pages, a few minutes); the bodies of that history then arrive over the next
  hourly runs (2000 a run, newest first). Each run prints and records counts only: pulled, pages, gaps, new rows, revisions, bodies fetched,
  failed, still pending.
- Client id 11 (`ibkr_news_client_id` in `config/local.toml`), so a bar download (client id 1) can run at the same time.
- Exit 2 (`finished_with_problems`): a gap between pages, a page limit, or an unreadable item. A gap after a long Gateway outage: run once with
  `--backfill`. Exit 3: IB Gateway not reachable. Exit 4: connected, but IBKR did not answer (timeouts).
- Files and rules: `docs/DATA_CONTRACT.md`, `ibkr_news/`. Never paste a headline or a body into a chat.

## Scheduled runs and alerts

Task Scheduler runs, as nico and only while nico is signed in, an **installed copy** of one commit with its own venv
(`%LOCALAPPDATA%\so_ingest`), never the clone (`scheduled/README.md`):

| Task | When | Runs |
|---|---|---|
| `SO ingest news` | every hour at minute 17 | the news collector, `--apply` (50-minute limit) |
| `SO ingest FRED` | daily at 02:40 | `download_fred_series.py --apply` (20-minute limit) |
| `SO ingest dividends` | weekly, Saturday 03:10 | `import_spy_dividends.py --ssga-download --apply` (15-minute limit) |
| `SO ingest bars` | daily at 14:20 (after 06:00 New York all year) | `run_bar_jobs.py`: SPY download, SPY merge, VIX/VIX3M download, VIX/VIX3M merge (90-minute limit) |
| `SO ingest EODHD` | daily at 15:10 (after 06:00 New York all year) | `download_eodhd_us.py --apply --max-minutes 50` (75-minute limit) |
| `SO ingest check` | daily at 09:10, and 10 minutes after sign-in | the silence and backup check only |
| `SO ingest alert test` | only by hand | a deliberate failure: must send a mail |

Alerts go by e-mail from the bot address: a failed run (at once, then a reminder each day while it fails, then "works again"; IB
Gateway not reachable, or IBKR not answering, only from the second failed run in a row); a job whose
last success is too old while nothing is failing (news 26 h, FRED, bars and EODHD 50 h, dividends 15 days: the runs are not happening); the nightly Windows backup's
`last_status.json` missing, failed or older than 30 h. Every run checks all of these. Nothing runs, and nothing alerts, while nobody is
signed in: after a reboot, sign in (and sign in to IB Gateway); the check 10 minutes later reports what was missed.

The bar job (`scheduled/README.md`, "How a scheduled merge stays safe") alerts in three ways of its own:
- **"needs a person, nothing was run" (exit 5).** An interrupted merge left a journal, or a merge lock was left behind. Run
  `restore_pending_merge.py` (dry run, then `--apply`); for a lock, `--break-lock` on the script the alert names, once that run is gone.
  The next scheduled run then catches up by itself.
- **"finished with problems" (exit 2).** Usually a partial session waiting in staging. Look at the dry run of the merge (below); add it
  by hand with `--include-partial`, or move the file into a `leftover_<date>` folder inside staging. The alert repeats daily until then.
- **IB Gateway not reachable (exit 3).** Mailed only from the second failed run in a row, so a day later; the bars of the missed day
  arrive with the next run.

```powershell
.\venv-infra\Scripts\python.exe scripts\machine\store_alert_mail.py             # once: bot address, app password (hidden), recipient
.\venv-infra\Scripts\python.exe scripts\machine\store_alert_mail.py --send-test
.\scheduled\install_scheduled.ps1                                                  # dry run; again with -Apply after every merged change
Start-ScheduledTask -TaskName 'SO ingest alert test'                                # a failure mail must arrive
& "$env:LOCALAPPDATA\so_ingest\venv\Scripts\python.exe" -I "$env:LOCALAPPDATA\so_ingest\app\scripts\machine\run_scheduled.py" --status
```

Logs: `%LOCALAPPDATA%\so_ingest\logs\<job>_<run id>.log` (60 days); state: `%LOCALAPPDATA%\so_ingest\state\state.json`.

## End-to-end check without touching raw (2005 sessions)

```
python scripts\ingest\download_ibkr_ohlcv.py --dates 2005-01-03 2005-01-04 --redownload --staging <root>\store01_rawzone\_ingest\check_redownload\
python scripts\ingest\check_redownload_against_raw.py --check <root>\store01_rawzone\_ingest\check_redownload\
```

The download writes only into the check folder. The comparison only reads, and prints counts per session: minutes in raw, in
the new download, in both, identical, the same numbers written differently, and different. A difference means IBKR's history
changed since the raw file was downloaded, or a bad-tick correction was applied to raw. Delete the check folder afterwards.

## Status and problems

- SPY issues (missing sessions and minutes, duplicates, bars on non-session dates): `python scripts\ingest\find_ohlcv_data_issues.py`
- VIX status by folder: `python scripts\ingest\index_data_status.py`
- **"Another run holds ... .lock".** Another run is writing the same folders, on this machine or the other one. Wait for it.
  If that run is gone (a crash, a closed window), re-run with `--break-lock`. A lock left by a **download** on this machine clears
  itself at the next run of that source, once its process is gone (the manifest then says `abandoned`). Merge, tidy, rebuild and dividend
  runs never do: look first.
- **"The target root ... is a development view" / "has no store01_rawzone".** `config/local.toml` points to the wrong folder.
  Nothing was written.
- **"An interrupted merge left ... journal(s)".** An organize, clean or daily index merge was stopped between moving its source
  files into the backup folder and writing its target (closed window, reboot). Raw may lack those rows, so every script that uses bars
  refuses to run (FRED goes on). Run `python scripts\ingest\restore_pending_merge.py` (dry run: counts), then with `--apply`, then the interrupted script
  again (dry run first). A journal it refuses (files missing or in both places) needs a look by hand: it lists paths only.
- **"The folder ... is outside ...store01_rawzone/".** A `--raw`, `--staging`, `--source` or `--target` folder is not inside the
  quarantine's raw zone (or is inside a development view). Nothing was read or written.
- **"print_dates_before in config/local.toml ...".** Write it as `YYYY-MM-DD`, at or before the start of the holdout window.
- **"The log ... has other columns".** An old log file sits where the new code wants to write. The code never appends to it;
  leave it as it is.
- **"ibapi ... is older than 10.50.1".** The venv was built from an old TWS API. Install a newer one and rebuild the venv with
  `py -3.12 setup_venv.py` (it takes the newest `C:\TWS API*\source\pythonclient`), then `tests\test_installed_ibapi.py`.
- **`IBKR [2188] Up-to-the-second historical data requires additional subscription`** is informational (a code IBKR added in
  October 2026). It concerns bars from the last seconds, not history; the request goes on and the code does not treat it as an error.
- Run manifests: `store01_rawzone\_ingest\runs\<run id>.json`, one per writing run. They record whether the run `finished`,
  `finished_with_problems`, `stopped` (a blocking check: nothing written) or `failed`, the git commit, the versions, and the counts.

## The VM reads the raw zone (share `so_raw`)

- so-vm mounts `store01_rawzone` read-only through the share `so_raw` while version 2 builds and checks its data panel (until 2026-12-16: while
  the development view was refreshed or a holdout evaluation ran; `vm_share/README.md`). Its check refuses while an ingest lock or an interrupted-merge journal exists in
  `_ingest/`, so finish (or restore) an ingest run before mounting it on the VM. Nothing here changes for the ingest itself.

## Backup (NAS)

- Every night at 04:10 the task `SO Backup` (SYSTEM) backs up the configured folders; `last_status.json` in the log folder says
  whether it worked (`ok`, `step`, `error`, counts). Task Scheduler's last run result: 0 done, 1 failed, 2 another backup running.
- After any change to `backup\*.ps1`: run `backup\install_backup.ps1 ... -Apply` again (administrator), so the task runs the new copy.
- Each quarter, and after any change: `& 'C:\ProgramData\so_backup\restore_test.ps1' -TestRoot '<quarantine>\_restore_test'`
  (administrator; counts only). Never restore into the development view. Details: `backup/README.md`.

## Tests

`python tests\run_all_tests.py`. This takes about a minute. The tests use a simulated IBKR server and temporary folders only;
they never use the configured target root or any real data (they do read `print_dates_before` and the IBKR settings from
`config/local.toml`).

After any change to the TWS API or the venv: `python tests\test_installed_ibapi.py` (version, callback arguments, account list
dropped, ibapi loggers at WARNING). It is not part of CI, which uses ibapi 9.81 as a stand-in.

## Treasury rates (FRED DTB3 and DGS10)

One time per machine, store the FRED API key in Windows Credential Manager (input hidden; keep your own copy in Enpass):

```powershell
.\venv-infra\Scripts\python.exe scripts\machine\store_fred_key.py
.\venv-infra\Scripts\python.exe scripts\machine\store_fred_key.py --check
```

It runs by itself daily through the scheduled tasks (above). By hand, whenever the rates should be brought up to date (`--series DGS10`
for one of them):

```powershell
.\venv-infra\Scripts\python.exe scripts\ingest\download_fred_series.py            # dry run: fetch, check, compare (nothing written)
.\venv-infra\Scripts\python.exe scripts\ingest\download_fred_series.py --apply    # save the responses, add new rows
```

A series that stops wrote nothing; the other one still runs, and the exit code is 1. The summary is counts only.

## US stocks (EODHD: symbols, daily bars, splits, dividends)

One time per machine, store the EODHD API token (eodhd.com, Settings) in Windows Credential Manager (input hidden; keep your own copy in
Enpass):

```powershell
.\venv-infra\Scripts\python.exe scripts\machine\store_eodhd_key.py
.\venv-infra\Scripts\python.exe scripts\machine\store_eodhd_key.py --check
```

Then a dry run (about 310 calls: the two symbol lists, one bulk session, 3 symbols; nothing written), and the first real run, which fixes the
bulk start and starts the backfill of every listed and delisted common stock (3 calls each). It stops by itself before the day's
100,000 calls run out (`CALL_RESERVE_INT` kept) and prints how many symbols are left:

```powershell
.\venv-infra\Scripts\python.exe scripts\ingest\download_eodhd_us.py                # dry run: counts only
.\venv-infra\Scripts\python.exe scripts\ingest\download_eodhd_us.py --apply        # first run: about 2 hours, up to ~98,000 calls
```

After that the scheduled task `SO ingest EODHD` runs it daily: the new session (about 310 calls), then the rest of the backfill for up to 50
minutes. The backfill is done when the summary shows `symbol_left_int: 0`; EODHD's counter resets at 00:00 GMT (03:00 Doha), so a manual
`--apply` the next evening finishes it sooner. A run that stops (network, EODHD down) loses nothing: every symbol and session is logged only once
written, and the next run goes on. `HTTP 401/402/403` means the token or the plan: check `store_eodhd_key.py --check` and the subscription.

Funds are not in that download. Fetch them by name, by hand (3 calls a fund; a fund already there is skipped):

```powershell
.\venv-infra\Scripts\python.exe scripts\ingest\download_eodhd_funds.py --symbols SPY,QQQ           # dry run: counts only
.\venv-infra\Scripts\python.exe scripts\ingest\download_eodhd_funds.py --symbols SPY,QQQ --apply
```

What is where: `store01_rawzone\eodhd_us\` (published, `DATA_CONTRACT.md` version 5), `eodhd_us_staging\` (`backfill_log.csv`,
`bulk_log.csv`, `state.json` with the bulk start), `_ingest\downloads\eodhd_us\<run id>\` (every answer as received, with `SHA256SUMS.txt`).

## Insider transactions (SEC Forms 3, 4, 5)

One time: open `config\local.toml` and set `sec_user_agent` to your name and an e-mail address (SEC refuses programs without one). The file is
git-ignored, and the value is never printed or stored elsewhere. Then:

```powershell
.\venv-infra\Scripts\python.exe scripts\ingest\download_sec_insider.py            # dry run: the page and one quarter, counts only
.\venv-infra\Scripts\python.exe scripts\ingest\download_sec_insider.py --apply    # every missing quarter, oldest first
```

A stopped run loses nothing: run it again. `HTTP 403` means that SEC refused the contact text or saw too many requests. A stop that names a missing
column or a list of quarters with a hole means that SEC changed the files or the page: send the message back, nothing was written for that quarter.
There is no scheduled task: SEC adds one file a quarter.

## Company accounts (SEC Financial Statement Data Sets)

Uses the same `sec_user_agent` setting as the insider transactions.

```powershell
.\venv-infra\Scripts\python.exe scripts\ingest\download_sec_statements.py            # dry run: the page, the oldest and the newest quarter, counts only
.\venv-infra\Scripts\python.exe scripts\ingest\download_sec_statements.py --apply    # every missing quarter, oldest first
.\venv-infra\Scripts\python.exe scripts\ingest\extract_sec_income.py                 # dry run: the oldest and the newest quarter without the income table
.\venv-infra\Scripts\python.exe scripts\ingest\extract_sec_income.py --apply         # the income table of every quarter that lacks it, from the kept ZIPs
```

The second script needs no network. The ZIPs are kept: 5.7 GB together (2026-12-27). They land in the quarantine, so the
nightly backup grows too. Stops, errors and reruns work as for the insider transactions. No scheduled task.

## Holdings reports and CUSIP-ticker pairs (SEC Form 13F, fails to deliver)

Uses the same `sec_user_agent` setting as the insider transactions.

```powershell
.\venv-infra\Scripts\python.exe scripts\ingest\download_sec_13f.py            # dry run: both pages, the oldest and the newest file of each, counts only
.\venv-infra\Scripts\python.exe scripts\ingest\download_sec_13f.py --apply    # every missing period, oldest first
```

About 390 files and 3.5 GB of ZIPs at first (sizes from SEC's pages). They land in the quarantine, so the nightly backup grows too. Stops, errors and reruns work as for the
insider transactions. No scheduled task.

## SPY dividends (State Street, cross-checked against Yahoo Finance)

The scheduled task `SO ingest dividends` runs this weekly with `--ssga-download --apply`: the workbook is fetched from State Street's
fixed address (`ingest/dividends.py`, `SSGA_WORKBOOK_URL_STR`), cross-checked, and new SPY rows are added. By hand, the same with a dry
run first (the script reads Yahoo Finance through yfinance; `--yahoo-file <csv>` reuses an archived cross-check):

```powershell
.\venv-infra\Scripts\python.exe scripts\ingest\import_spy_dividends.py --ssga-download                 # dry run, workbook fetched
.\venv-infra\Scripts\python.exe scripts\ingest\import_spy_dividends.py --ssga-download --apply         # publish
.\venv-infra\Scripts\python.exe scripts\ingest\import_spy_dividends.py --ssga-file <xlsx> --apply      # a workbook saved by hand
```

If the download stops ("HTTP 403", "not an XLSX workbook", "another site"), State Street changed or blocked the address: save the
workbook by hand from ssga.com → Resources → SPDR Dividend Distributions and use `--ssga-file`, then update `SSGA_WORKBOOK_URL_STR` in `ingest/dividends.py` if the address moved.

A disagreement with Yahoo, or an ex-date Yahoo does not list, stops the run. Settle it from the fund's annual report and add a
line to `store01_rawzone\_ingest\resolutions\spy_dividends_resolutions.csv` (`ex_date,field,accepted_value,note`), then run again.
