# AGENTS.md: rules for coding agents in stock_overflow_infra

This repository downloads market data (IBKR, FRED, State Street, EODHD, SEC) on one Windows desktop, stores it append-only, runs on a
schedule and backs up. Real scheduled jobs depend on it, and lost point-in-time data cannot be recreated.

`README.md` says what is here. Before changing something, read the document that covers it:

| Area | Read |
|---|---|
| Any file, column or clock that is written | `docs/DATA_CONTRACT.md` |
| Running or repairing a job, exit codes | `docs/RUNBOOK.md` |
| Scheduled tasks, alerts, the installed copy | `scheduled/README.md` |
| Why something is as it is, known limits | `docs/DECISIONS.md` |
| Backup, or the VM's access to the data | `backup/README.md`, `vm_share/README.md` |

Some documents still name `stock_overflow_workspace` as the reader of the data. That research is archived; a private v2 repository
now reads the same files. The data contract still holds.

## This repository is public

- Never commit data, logs, notebook outputs, credentials, account ids, usernames, machine addresses, machine-specific folder paths,
  positions, strategies or research results. `SECURITY.md` has the full list. This covers code, tests, comments and commit messages.
- `config/local.toml` is git-ignored and stays so. Do not quote its values.
- `tests/test_repo_guard.py` catches many of these, not all: it does not know a strategy or a result when it sees one.
- Never skip the pre-push hook (`--no-verify`) or loosen the guard to make a push pass.

## Never

1. Open, print, copy or edit files in the quarantine (the data tree that `target_root` points to). It holds the research's holdout
   period, which must stay unseen, and this repository does not mark which dates those are. This includes the raw news.
2. Turn off the masking of printed dates and account ids, or change `print_dates_before`.
3. Request account, position or order data from IBKR, place an order, or turn off the Gateway's Read-Only API.
4. Edit the installed copy in `%LOCALAPPDATA%\so_ingest`. Change the clone, then have it reinstalled.
5. Read or print the secrets in Windows Credential Manager.

## Ask Nicolas first, each time

- `git push`. Work goes straight to `main`, and a push is public at once.
- Any script with `--apply` or `-Apply`, and `--break-lock`, `--redownload` or `--include-partial`.
- `download_ibkr_ohlcv.py` and `download_ibkr_index.py` without `--list`: they have no `--apply` and **write to staging at once**.
- Anything that connects to IB Gateway or spends EODHD calls, dry runs included (an EODHD dry run costs about 310 calls).
- Starting, stopping or changing a scheduled task, and running anything in `backup/`, `vm_host/`, `vm_share/` or `vm_status/`.
- A new data source, a new dependency, or a change to the data contract.

## Safe to run

From the root of the clone, in PowerShell 5.1:

```powershell
venv-infra\Scripts\python.exe tests\run_all_tests.py     # every suite, about a minute; simulated IBKR, temporary folders
venv-infra\Scripts\python.exe tests\test_eodhd.py        # one suite, while working on it
.\scheduled\so_health.ps1                                # read-only: tasks, last successes, Gateway ports
```

In `so_health.ps1`, a failed `alert test` is expected: that task fails on purpose.

## Making a change

1. Work on `main` with a clean clone. Keep each commit to one subject.
2. Run all the suites before every commit. CI repeats them on Linux and Windows, but only after the push.
3. Add or update a test for each change in behaviour. Tests are plain asserts, use fake data in temporary folders, and never touch the
   network or the real data. A new suite also goes into `SUITE_LIST` in `tests/run_all_tests.py`.
4. Update the document that covers the change in the same commit. A decision gets a row in `docs/DECISIONS.md`, with its reason.
5. After the push, say whether the change must reach the scheduled jobs. **They run an installed copy, so a push changes nothing for
   them.** Nicolas runs `.\scheduled\install_scheduled.ps1` (dry run), then again with `-Apply`. It needs a clean clone on `main`.
   Changes to `backup\*.ps1` have their own installer (`docs/RUNBOOK.md`, "Backup"). A documents-only change needs neither.

## Rules the code must keep

- **Append-only.** A stored value is never changed or replaced. A correction is a new row; for bars, the first stored print stays.
- **Point in time.** Every value has a clock for when it became public. If a clock is uncertain, choose the later time and say so.
- **Text stays text.** Prices and timestamps are written back exactly as they came, never re-formatted through floats.
- **Writes are guarded.** Tools that change raw files are dry runs unless `--apply` is given. Writing runs leave a manifest and hold a lock.
- **Fail loudly.** A problem ends with a non-zero exit code (meanings in `docs/RUNBOOK.md`), so that the alert goes out.
- **The contract is an interface.** Changing a folder, file name, column or meaning raises the contract version, and changes
  `docs/DATA_CONTRACT.md` and `tests/contract_reader.py` together. The v2 reader must change too: say so.

## Style

- Python 3.12. Follow the file you are in: names end in their type (`path_str`, `count_int`, `job_dict`), and an upper-case comment
  sits above each step.
- PowerShell must run in 5.1: no `&&`, `??` or ternaries, and no double quotes inside arguments to native programs.
- `.gitattributes` sets the line endings (CRLF for most files). Do not convert files by hand.
- Plain, short English in documents and messages. Say what was verified and what is assumed.
