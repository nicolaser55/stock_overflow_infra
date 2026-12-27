# stock_overflow_infra

Machine-side code of the Stock Overflow project:
- **`ingest/`** downloads market data from IBKR (SPY 1-minute bars; VIX and VIX3M daily and 1-minute bars), checks it and adds
  it to the project's complete data tree, the quarantine. It also brings in two Treasury rates (FRED DTB3 and DGS10) with every
  first release and revision, SPY dividends (State Street, cross-checked against Yahoo Finance), and IBKR news (Briefing.com
  headlines and article bodies, add-only, with the time each item was first seen). It also downloads every US common stock, listed and
  delisted, from EODHD: symbol lists, daily bars from 2000, splits and dividends (append-only, with the time each row became public).
- **`scheduled/`** runs every source unattended through Task Scheduler, as nico while signed in, from an installed copy of one
  commit: news hourly, FRED daily, the SPY, VIX and VIX3M bars daily (download and merge), EODHD US stocks daily, SPY dividends weekly. It e-mails on a
  failed run, on silence, and on a failed nightly backup. See [`scheduled/README.md`](scheduled/README.md).
- **`backup/`** backs up the quarantine and the research records to the NAS every night (restic over SFTP, encrypted, run as
  SYSTEM from a volume snapshot), and tests restores. See [`backup/README.md`](backup/README.md).
- **`vm_status/`** sends this host's Windows Update facts to the Linux VM `so-vm` every 5 minutes (SSH as SYSTEM, a key that may
  only run the VM's status receiver). Built for the archived judge's update guard; the VM's 15-minute health watcher still reads it. See [`vm_status/README.md`](vm_status/README.md).
- **`vm_host/`** starts and stops `so-vm` on this host (VirtualBox, as nico, never elevated; a stop waits for
  `VMState="poweroff"` and never forces it). See [`vm_host/README.md`](vm_host/README.md).
- **`vm_share/`** shares the quarantine's raw zone read-only with `so-vm` (share `so_raw`, account `so_vmraw`, encryption
  required), which mounts it only on demand (version 2: while its data panel is built and checked). It also removed the
  old whole-quarantine share of the retired laptop ingest. See [`vm_share/README.md`](vm_share/README.md).

The research itself lives in a private repository (version 2, since 2026-12-16). It reads the files this repository writes and never imports its
code. The first research, [`stock_overflow_workspace`](https://github.com/nicolaser55/stock_overflow_workspace), ended on 2026-12-16 and is archived;
documents here that name it, its judge or its development view describe that time. The interface is
[`docs/DATA_CONTRACT.md`](docs/DATA_CONTRACT.md).

Why it works this way (the research, its holdout, point in time), every decision with its reason, the known limits and the open
work: [`docs/DECISIONS.md`](docs/DECISIONS.md).

**This repository is public.** It holds no data, no logs, no notebook outputs, no machine addresses or paths, and no
credentials. `tests/test_repo_guard.py` and CI check this on every push. See [`SECURITY.md`](SECURITY.md).

## Rules the code enforces

- **It writes only to the quarantine**, never to the development view. Every script checks the target root first, and every folder
  given on the command line (`--raw`, `--staging`, `--source`, `--target`) must lie inside the quarantine's `store01_rawzone/`.
- **An interrupted roll-up is never silent.** A merge step keeps a journal until its target is verified. If the process dies in
  between, every script except the FRED and news downloads (whose files no merge step touches) refuses to run until
  `scripts\ingest\restore_pending_merge.py` has put the files back; the scheduled bar job then stops and mails.
- **Downloads go to staging.** A separate merge adds checked files to the raw folders. The merge is a dry run unless `--apply`
  is given, and it never replaces a date that is already in raw.
- **Every writing run leaves a record**: a manifest in `store01_rawzone/_ingest/runs/`, plus the run id and a SHA-256 in every
  log row. It also holds a lock, so two runs cannot write the same folders at the same time.
- **No account data is ever requested.** The IBKR client drops the account list the Gateway sends at connection, masks any
  account id in IBKR's messages, and keeps ibapi's logging at WARNING. Turn on **Read-Only API** in the Gateway.
- **ibapi 10.50.1 or later.** The client refuses to connect with an older ibapi (IBKR's minimum from 2026-12-15).
- **Output names no recent date.** Everything the tools print (bar tools included) shows a date only when it is before
  `print_dates_before`; later dates print as `####-##-##` and account ids as `U*******`. Logs and manifests in the quarantine keep
  the full detail.
- **A session is taken only once settled**: from 06:00 New York on the calendar day after it (raw keeps the first stored print).
- **It knows nothing about the holdout window.** Which dates the research may see is decided only by its development view,
  which Nicolas refreshes.

## Setup (once per machine)

Requirements:
- Python 3.12, through the Windows `py` launcher;
- git;
- the TWS API 10.50.1 or later installed (each version in its own `C:\TWS API <version>` folder; the official ibapi 10.x is not
  on PyPI). `setup_venv.py` takes the newest `C:\TWS API*\source\pythonclient`, or `--ibapi-source <folder>`.

Ingest runs on the desktop only (the laptop ingest was retired on 2026-11-12).

```powershell
git clone https://github.com/nicolaser55/stock_overflow_infra.git <folder>
cd <folder>
py -3.12 setup_venv.py                      # creates venv-infra; ibapi from the newest TWS API source
Copy-Item config\local.example.toml config\local.toml
notepad config\local.toml                   # target_root = the quarantine
venv-infra\Scripts\python.exe tests\run_all_tests.py          # logic tests (simulated IBKR server)
venv-infra\Scripts\python.exe tests\test_installed_ibapi.py   # the installed ibapi (machine only, not in CI)
.\scripts\machine\install_git_hooks.ps1                       # pre-push guard: no push if the repository guard fails
```

## Running

Every command below runs from the repository root with `venv-infra\Scripts\python.exe`. [`docs/RUNBOOK.md`](docs/RUNBOOK.md)
has the full sequence, with the steps that follow in the research workspace.

| Step | SPY 1-minute | VIX / VIX3M |
|---|---|---|
| See what would be downloaded (no connection) | `scripts\ingest\download_ibkr_ohlcv.py --list` | `scripts\ingest\download_ibkr_index.py --list` |
| Download into staging (IB Gateway signed in) | `scripts\ingest\download_ibkr_ohlcv.py` | `scripts\ingest\download_ibkr_index.py` |
| Check the merge (dry run) | `scripts\ingest\merge_staging_into_raw.py` | `scripts\ingest\merge_index_staging_into_raw.py` |
| Merge | add `--apply` | add `--apply` |
| Tidy the raw folder (dry run, then `--apply`) | `scripts\ingest\organize_ohlcv_data.py`, `clean_ohlcv_data.py` | – |
| Status and issues (read only) | `scripts\ingest\find_ohlcv_data_issues.py` | `scripts\ingest\index_data_status.py` |
| Compare a re-download with raw (read only) | `scripts\ingest\check_redownload_against_raw.py` | – |
| Put back an interrupted roll-up (dry run, then `--apply`) | `scripts\ingest\restore_pending_merge.py` | the same script |

**Treasury rates (FRED DTB3 and DGS10):** store the API key once with `scripts\machine\store_fred_key.py`, then
`scripts\ingest\download_fred_series.py` (dry run) and `--apply`. No IB Gateway needed.

**US stocks (EODHD):** store the token once with `scripts\machine\store_eodhd_key.py`, then `scripts\ingest\download_eodhd_us.py` (dry run)
and `--apply` ([`docs/RUNBOOK.md`](docs/RUNBOOK.md), "US stocks"). No IB Gateway needed.

**Insider transactions (SEC):** set `sec_user_agent` in `config\local.toml`, then `scripts\ingest\download_sec_insider.py` (dry run) and
`--apply` ([`docs/RUNBOOK.md`](docs/RUNBOOK.md), "Insider transactions").

**Company accounts (SEC):** same setting, then `scripts\ingest\download_sec_statements.py` (dry run) and `--apply`, and after it
`scripts\ingest\extract_sec_income.py` the same way ([`docs/RUNBOOK.md`](docs/RUNBOOK.md), "Company accounts").

**Holdings reports (SEC Form 13F):** same setting, then `scripts\ingest\download_sec_13f.py` (dry run) and `--apply`
([`docs/RUNBOOK.md`](docs/RUNBOOK.md), "Holdings reports").

**SPY dividends:** `scripts\ingest\import_spy_dividends.py --ssga-download` (dry run; the workbook is fetched from State Street)
and `--apply`, or `--ssga-file <xlsx>` for a workbook saved by hand ([`docs/RUNBOOK.md`](docs/RUNBOOK.md)).

**News (IBKR, Briefing.com):** `scripts\ingest\download_ibkr_news.py` ([`docs/RUNBOOK.md`](docs/RUNBOOK.md), "News").

All of these also run by themselves once the scheduled tasks are installed (`scheduled\install_scheduled.ps1`).

Only one IBKR session per username can be signed in at a time.

**CI** runs the logic tests on Linux and Windows with ibapi 9.81.1.post1 from PyPI as a stand-in (the simulated server sends every
ibapi layout), the repository guard, and gitleaks. It never runs the real ibapi: that is checked on the machine
(`tests\test_installed_ibapi.py`) and enforced at connection.

## Layout

```
ingest/              the package (see ingest/__init__.py)
scripts/ingest/      command-line tools (dry run by default for every tool that changes raw files)
scripts/machine/     machine helpers: FRED key, EODHD token and alert mail into Credential Manager, git hooks, run_scheduled.py (what each task starts)
scheduled/           installs the scheduled copy and its tasks; how alerts work
backup/              the nightly NAS backup and its restore test
vm_status/ vm_host/ vm_share/   the host side of the Linux VM so-vm: update facts, start/stop, the read-only raw share
tests/               plain-assert suites, simulated IBKR server, temporary folders only
docs/                decisions, data contract, runbook, text pipeline design, what changed from the old ingest repository
config/              local.example.toml (template); local.toml is machine-specific and git-ignored
```
