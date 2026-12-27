# Decisions, known limits and open work

This file holds the context that used to live only in the project's private planning notes, so that this repository can be
understood on its own. Where another document in this repository already says something in full, this file points to it rather
than repeating it. Names such as `claude/....md` that appear elsewhere in the repository refer to those private notes: they are
the history of a decision, and everything needed to understand or run the code is here or in the documents linked below.

Read first: [`README.md`](../README.md) (what is here, setup, running), [`DATA_CONTRACT.md`](DATA_CONTRACT.md) (what is written,
column by column, and each source's clock), [`RUNBOOK.md`](RUNBOOK.md) (how to operate it), [`../scheduled/README.md`](../scheduled/README.md)
(the unattended runs and their alerts).

---

## 1. Why the repository works the way it does

**Since 2026-12-16** the research described here (`stock_overflow_workspace`, SPY timing) is finished and archived. A private version 2 repository reads the same
files, with its own rules for the holdout and for registering a source. This section, section 5 and the workspace steps in section 6 describe the first
research; the rules for this repository (complete data, no recent dates in public, point in time, append-only) did not change.

**The research.** `stock_overflow_workspace` tests long-only, unlevered SPY strategies that decide when to be invested and when to
hold cash. A strategy passes only if its total return beats buy-and-hold after costs, out of sample, and survives the referee's
checks (consistency over time, constant-exposure and random-timing baselines, a look-ahead check, and a multiple-testing correction
for every design tried). A strategy that passes is then run on live data before any money is used.

**The holdout, and why this repository is careful with dates.** The research keeps the most recent stretch of data unseen (the
holdout window, which slides forward as data is added); only Nicolas evaluates a finished design on it. Two consequences here:
- This repository writes the **complete** data (the quarantine) and knows nothing about the window. Only the research's
  development-view refresh decides what its agents may see.
- The research's AI agents can read the web, and this repository is public. So nothing here may show recent market data:
  printed output shows a date only before `print_dates_before`, never a value, and the repository guard refuses data files
  (`SECURITY.md`).

**Point in time, for every source.** Every value carries the time it became public (`available_ts`), and a stored value is never
changed: a correction is a new row (FRED, dividends) or, for bars, the first stored print is kept for good. A source is collected
here first and read by the research only after Nicolas approves it and registers it in the workspace's point-in-time registry
(research-integrity rule 2). Registered today: SPY 1-minute bars, VIX and VIX3M, DTB3, SPY dividends. Collected but not registered:
DGS10, IBKR news.

**Who runs what.** Everything here runs on one Windows desktop as its owner's account, from an installed copy of one commit
(scheduled runs) or from the clone (by hand). IB Gateway needs that person's weekly two-factor sign-in, which is why the IBKR
sources cannot be fully hands-free. The research and its judge run on a Linux VM (`so-vm`) on the same host, which reads the raw
zone through a read-only share mounted only on demand (`vm_share/`).

---

## 2. Decisions (newest first)

| Date | Decision | Why, and what was rejected |
|---|---|---|
| 2026-12-26 | **so-vm's start retries**: the task "SO VM start" repeats every 5 minutes for 2 hours after sign-in, until so-vm has been up once (`vm_host/`). | The single run at sign-in was interrupted after a restart and so-vm stayed off for four hours. A VM stopped on purpose must stay off (snapshots), so it is not an endless watchdog. |
| 2026-12-23 | **SEC insider transactions** (Forms 3, 4, 5; free quarterly ZIPs from 2006; `ingest/sec_insider.py`, contract version 6), run by hand. | Needed by the v2 research, chosen by Nicolas. The quarterly sets are clean tables of the whole history; reading single filings from EDGAR would take millions of requests. Their price: they come out after the quarter's end, so live use needs another feed. The contact address SEC asks for stays in `config/local.toml`. |
| 2026-12-26 | **SEC financial statement numbers** (10-K and 10-Q; free quarterly ZIPs from 2009; `ingest/sec_statements.py`, contract version 7), run by hand. | Approved by Nicolas for the v2 research. A few lines of each report are published, the ZIPs are kept. SEC's `prevrpt` flag is left out: it is set when a report is amended later, so it is hindsight. |
| 2026-12-27 | **Income table for the SEC reports** (`sec_statements/income/`, `extract_sec_income.py`, contract version 8): operating profit, total costs, profit before tax, interest, net income, earnings per share. | Needed by the v2 research. Taken from the kept ZIPs into files of its own, so no published file changes. |
| 2026-12-27 | **Named US-listed funds from EODHD** (`eodhd_funds/`, `ingest/eodhd_funds.py`, contract version 9), run by hand, each fund fetched once. | Approved by Nicolas for the v2 research. The daily EODHD download keeps common stocks only. Same plan, no extra cost. |
| 2026-12-28 | **SEC Form 13F holdings and CUSIP-ticker pairs** (free ZIPs from 2013; `ingest/sec_13f.py`, contract version 10), run by hand. | Approved by Nicolas for the v2 research. Holdings are published only for filings of up to 100 CUSIPs, to keep the files small; the ZIPs are kept. The reports name no ticker, and SEC's fails-to-deliver files are a free, dated source that pairs both. |
| 2026-12-16 | **US stocks from EODHD** (All World plan, USD 19.99 a month): every US common stock, listed and delisted, daily bars from 2000, splits and dividends, daily after 06:00 New York (`ingest/eodhd.py`, contract version 5). A one-time per-symbol backfill before a fixed **bulk start**, one whole-market request per session after it. Raw prices and actions are kept as sent; adjusting is the research's. | v2 research (monthly momentum on the 300-500 most traded US stocks) needs a survivorship-free universe; ranking by 3-month dollar volume from EODHD's history, delisted names included, avoids paying for index membership (Norgate, about USD 630 a year, kept for later). EODHD's adjusted close and volume change with every later action and corrections overwrite in place, so the raw values with their time of receipt are what can be kept honestly. IBKR has no delisted history. All common stocks are kept (OTC included): filtering on today's exchange would drop names that slid to OTC before they died. |
| 2026-12-11 | **SPY dividends fetched automatically, weekly** (`--ssga-download`, Saturday 03:10 local): State Street's workbook from its fixed address (`ingest/dividends.py`, `SSGA_WORKBOOK_URL_STR`). | Manual spreadsheet downloads are not sustainable. IBKR has no dividend history (its tick type 456 gives only 12-month sums and the next dividend). Massive (formerly Polygon, free plan: declaration dates, history from 2000) and Alpha Vantage (free key, 25 calls a day) were considered and kept as a possible later replacement for the Yahoo cross-check. State Street stays the primary source because it is the fund's own record, already approved, and its checks and resolutions are built around it. A week's delay changes no clock (the clock is the ex-date open). |
| 2026-12-11 | **Bars on a schedule**: one daily job, after 06:00 New York all year (14:20 Doha): SPY download, SPY merge, VIX/VIX3M download, VIX/VIX3M merge (`scripts/ingest/run_bar_jobs.py`). | How a scheduled merge stays safe is in `scheduled/README.md`: an interrupted merge or a merge lock left behind **stops the job and alerts** (exit 5; no automatic restore, so a person decides about raw); merges are strict (`--fail-on-skip`, never `--include-partial`), so a skipped or partial file alerts daily until handled. |
| 2026-12-11 | **News: IBKR's free Briefing.com feed (BRFG) only, headlines and bodies, pulled hourly while IB Gateway is signed in**, with a one-time backfill of what IBKR still serves. | Missed news cannot be recreated with honest first-seen times, so collection starts now although the research will not use text until the quantitative stage ends. Benzinga (USD 35 a month) was not taken. Live streaming was not needed. Design and rules: `TEXT_DATA_PIPELINE.md`; storage: `DATA_CONTRACT.md` version 4. |
| 2026-12-11 | **Scheduled tasks run "only when logged on", as the owner's account, with no stored password**; alerts by e-mail through a dedicated bot address, for failed runs, runs that did not happen, and the nightly backup. | A task that runs while signed out without a stored password cannot read Credential Manager (the FRED key, the mail settings), and IB Gateway needs the person signed in anyway. A SYSTEM task cannot read that account's credentials. Consequence: nothing runs while nobody is signed in (section 3). |
| 2026-12-11 | **Scheduled runs use an installed copy of one commit**, never the clone. | A task that ran the clone would run whatever branch is checked out (`scheduled/README.md`, "Why a copy"). |
| 2026-12-10/11 | **DGS10 (10-year Treasury) added beside DTB3**, same layout and clock (contract version 3). | Requested for research ideas involving rates; registered in the research only when an idea uses it. |
| 2026-12-10 | **Quick audit before the new sources, then fixes**: a dead download's lock clears itself; FRED and news ignore journals of bar merges (an unreadable journal still stops them); a stopped run's manifest says why; `connect()` cannot hang; `.jsonl` and `.gz` are treated as data by the guard. | So that one failed source cannot stop the others, and an unattended run never hangs or fails silently. Merges, tidies and rebuilds keep the stricter rule: their locks never clear themselves. |
| 2026-12-10 | **New sources are chosen pragmatically**: only what a chosen research idea needs, and only what can be collected through an API (or IBKR) without hand work. News is the exception (see above). | Left out by agreement: QQQ, Nasdaq 100, VOO, bitcoin, gold, oil, inflation, unemployment, credit spreads. |
| 2026-11-29 | **The VM reads the raw zone through a read-only share mounted on demand** (`vm_share/`), instead of a nightly copy. Ingest stays on Windows and is the only writer of raw. | One copy of raw, one writer. The research corrects no bad ticks any more: raw is used as stored. |
| 2026-11-12 | **The laptop no longer ingests**; everything runs on the desktop. **ibapi 10.50.1 or later** (IBKR's minimum from 2026-12-15), enforced at connection. **Nightly encrypted backup to the NAS** (restic over SFTP, `backup/`); the NAS is backup and archive only, never the live data store. | One machine, one writer; the NAS's own snapshots add a second layer. |
| 2026-11-08 | **This repository replaces the old `stock_overflow_data_ingest`** (deleted; a private zip archive is kept), and is **public**. What changed: `CHANGES_FROM_INGEST_REPO.md`. | Public for ease of development; hence the rules of `SECURITY.md`. |
| 2026-11-08/09 | **DTB3 and SPY dividends** for realistic cash returns and total returns. Clocks: DTB3 at FRED's first posting (ALFRED `realtime_start`), not before the next US federal business day, at 16:30 New York; dividends at the ex-date, 09:30 New York. Dividend cross-check: Yahoo Finance. | Nasdaq, the first choice for the cross-check, gives no dividend history for symbols not listed on Nasdaq (SPY is on NYSE Arca). Yahoo rounds amounts to 3 decimals, so it confirms them to about ±0.0005 USD. Details: `DATA_CONTRACT.md`. |
| 2026-10-06 | **Bars come from IBKR only** (official ibapi, IB Gateway with the Read-Only API on); downloads go to staging and a separate merge adds checked files to raw. A session is downloadable from 06:00 New York the next day. | Research prices must match the broker the strategy would trade with; the merge step keeps raw add-only and checked. The research's agents never download market prices themselves. |

---

## 3. Known limits (accepted)

- **Nothing runs or alerts while nobody is signed in to Windows.** The check task runs 10 minutes after the next sign-in and reports
  what was missed.
- **IB Gateway's weekly two-factor sign-in.** Until it is done, the news and bar jobs fail (exit 3) and mail from the second failed run
  in a row; missed bar days and news are fetched by the next runs that work (news only as far back as IBKR still serves it).
- **Only one IBKR session per username.** A scheduled pull can collide with the owner's own use of IBKR.
- **A partial session added with `--include-partial` is kept for good** (first stored print); a later complete download cannot replace it.
  The scheduled job never adds partial sessions: they wait in staging and alert daily.
- **Each daily VIX/VIX3M merge rewrites that year's daily file** and leaves a small `ibkr_vix_family_backup_<time>/` folder (about two a
  day). Harmless; prune them now and then if wanted.
- **Each weekly dividends run keeps a copy of the whole State Street workbook** (about 0.6 MB, about 30 MB a year).
- **If State Street moves or blocks the workbook**, the dividends run stops with a clear message; save the file by hand and use
  `--ssga-file`, then update `SSGA_WORKBOOK_URL_STR`.
- **News**: a body edited at the source after it was fetched is not seen again; backfilled headlines may show their edited wording
  (contract caveat). While the body backfill lasts, the news lock is held for long stretches, so the VM's raw-share check may refuse then.
- **Backfilled dividend rows assume the amount was public by the ex-date open**; State Street announces before the ex-date, but this
  cannot be proven for every past row (contract caveat).
- **FRED's clock assumes a daily business-day series.** Fine for DTB3 and DGS10; a quarterly or monthly series needs its own clock first.
- **Every infra change reaches the schedule only after `scheduled\install_scheduled.ps1 -Apply`.**

---

## 4. Recorded, not fixed (audit of 2026-11-12, re-checked 2026-12-11)

None of these affects the scheduled runs. Each is kept here so that it is not rediscovered as new.

| # | Item | Status |
|---|---|---|
| R1 | A partial session merged with `--include-partial` is frozen (first print). | Accepted (section 3). |
| R2 | IBKR connectivity codes 1100-1102 do not release waiting requests; they wait for their 60 s timeout. | Harmless: costs seconds; the scheduled downloads have a 25-minute limit. |
| R3 | The download loop exists twice (`ibkr_download.py`, `index_download.py`). | Merge them only if they diverge; merging risks changing download behaviour. |
| R4 | An in-place rebuild writes all targets, then moves stale files; a crash in between leaves rows in two files. | By-hand, opt-in tool; `clean_ohlcv_data.py` repairs it. |
| R5 | `--redownload` into the default staging folder replaces an unmerged staged file without a backup (its SHA-256 stays in the download log). | By hand only; the scheduled job never uses it. |
| R6 | `--break-lock` does not check that the holder is gone. | Partly handled: a dead download's lock clears itself, and the bar job stops on any other lock. The rest relies on the person. |
| R7 | An uncaught exception's message goes into the manifest and console, masked only for key patterns; it could quote a value or a date. | Matters only if agents ever run the ingest. Alert mails are masked. |
| R8 | With protobuf, an IBKR error without an id arrives with reqId 0, not -1. | Harmless while request ids start at 1; re-check at the next ibapi upgrade. |
| R9 | The append-only check compares value and kind, not `available_ts`: a changed clock rule would not be reported for published rows. | Add a "recomputed clock differs" count when a clock rule next changes. |
| R10 | CI actions are pinned by tag, not commit SHA. | Pin by SHA if an agent ever gets push rights here. |
| R11 | `pip install` without hashes. | Add a hash-locked requirements file before agents build environments. |
| R12 | No branch protection on `main`. | Accepted (2026-12-22): Claude Code pushes to `main` too, but Nicolas approves each push (`AGENTS.md`). Turn it on before any agent pushes without that approval. |
| R13 | Old commit messages start with a byte-order mark. | Cosmetic; the public history is not rewritten. |

---

## 5. The research's text rules that bind this repository (T1-T9, decided 2026-12-08)

The workspace decided how text data may ever be used, before any text result exists. The full rules live in the workspace; in short:
- **T1, T2.** Models that produce a design's inputs are recorded like the models that designed it, and data before such a model's
  training cutoff is not clean for that design.
- **T3.** Rows produced by a language model are in-sample before the model's training cutoff, unless produced by a point-in-time model
  vintage whose cutoff is before the row's date.
- **T4.** A model never runs inside design code: scores are computed offline, recorded with model id, prompt hash and code commit,
  registered as a source, and read like any other feature.
- **T5.** A text idea needs evidence for an index or the market as a whole (most published evidence is about single stocks).
- **T6.** A text design is scored only from the date its scoring model is clean for (with frontier models: the forward data, after mid-2026).
- **T7.** Text designs count in the same multiple-testing record, with the same bar and the same holdout.
- **T8.** Forward collection may start now (this repository, quarantine only); nothing in the research reads it until the source is
  approved and registered; collected items inside a registered holdout window are holdout data.
- **T9.** A scoring recipe (model, vintage, prompt, aggregation) is fixed and registered before any design reads it; a new recipe is a new source.

What this means here: the news collector stores raw text only, with `first_seen_ts`; it never scores anything; no agent may read the
raw news (they cannot read the quarantine today; keep it so). Design: `TEXT_DATA_PIPELINE.md`.

---

## 6. Open work

- **Move collection off the desktop to Linux** (wanted, not started). Likely host: a small Linux server of the home lab, repurposed for
  this alone. To design first:
  - IB Gateway is a desktop application and needs the weekly two-factor sign-in: on a server without a screen this needs a virtual
    display and a helper, or a remote desktop session each week;
  - the host's network segment: it must face nothing on the internet;
  - where raw lives: on the host's own disk, or on the NAS. The NAS is today the backup; holding the live data there too would put
    the data and its backup in one box, and the NAS would have to stay on. The quarantine's access rules (the VM read-only, agents
    never) would have to be rebuilt there;
  - Task Scheduler becomes systemd timers, Credential Manager a Linux keyring; the Python code is kept free of Windows-only parts
    meanwhile (the scheduled wrapper already has non-Windows branches).
- **Optional:** replace Yahoo with Massive as the dividends cross-check if `yfinance` starts breaking (an approved-source change).
- **When a research idea needs it:** register DGS10, dividends changes or news in the workspace (its side, approved by Nicolas); a new
  source here, with its own clock if it is not a daily series.
- **Housekeeping:** the `leftover_20261211` folders inside the two bar staging folders hold 37 files that were already in raw when the
  bar schedule started (checked identical); delete them when no longer wanted.
