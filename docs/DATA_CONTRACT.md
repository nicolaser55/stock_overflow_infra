# Data contract: what this repository writes for the research

**Who reads it (2026-12-25):** the private version 2 repository reads this contract at version 6. `stock_overflow_workspace`, the reader named in most
places below, is archived since 2026-12-16; its file names and commands are kept as history. The formats, columns and clocks still hold.

**Contract version 10 (2026-12-28): version 9 plus the holdings reports of large managers and CUSIP-ticker pairs, both from SEC (`sec_13f/`), for the v2 research, which
does not read them yet. Nothing of version 9 changed for a reader. Version 9 (2026-12-27): version 8 plus a few US-listed funds from EODHD (`eodhd_funds/`), for the v2 research, which does not read them yet.
Nothing of version 8 changed for a reader. Version 8 (2026-12-27): version 7 plus the income table of the SEC reports (`sec_statements/income/`). Nothing of version 7 changed for a reader.
Version 7 (2026-12-26): version 6 plus numbers from annual and quarterly reports (`sec_statements/`: 10-K and 10-Q from 2009), for the v2 research,
which reads them since 2026-12-27. Nothing of version 6 changed for a reader. Version 6 (2026-12-23): version 5 plus SEC insider transactions (`sec_insider/`: Forms 3, 4 and 5 from 2006), for the v2 research.
Nothing of version 5 changed for a reader. Version 5 (2026-12-16): version 4 plus EODHD US stocks (`eodhd_us/`: symbol lists, daily bars, splits, dividends of every US
common stock, listed and delisted), for the v2 research (the monthly cross-sectional universe). Nothing of version 4 changed for a reader.
Version 4 (2026-12-11): version 3 plus IBKR news (Briefing.com BRFG headlines and article bodies, `ibkr_news/`), which the
research does not read yet (it must be registered there first, text rules T1-T9). Nothing of version 3 changed for a reader.
Version 3 (2026-12-11): version 2 plus the 10-year Treasury yield (DGS10), which the research does not read yet (it must be
registered there first). Nothing of version 2 changed for a reader. Version 2 (2026-11-08): version 1 plus the 3-month T-bill rate (DTB3)
and SPY dividends. The research reads version 2
(`so/core/external_data.py` in `stock_overflow_workspace`, from D3; checked at workspace commit `c5012d6`).** The research workspace reads files only and never imports this repository. This document
is the whole interface between the two. A change to any folder name, file name, column or meaning below raises the version.
That change lands in this file, in `tests/contract_reader.py`, and in the research side (`so/paths.py`, the loaders,
`docs/DATA_SOURCES.md`) at the same time. The research files are protected, so Nicolas approves each change.

## Where it is written

Everything goes under the **target root**: the complete data tree, called the quarantine (`ingest.config`). The target root is
**never** the development view (`SO_DATA_PATH`). Only Nicolas builds the view from the quarantine, with the research script
`scripts/refresh_development_view.py`. The ingest knows nothing about the holdout window.

Every script refuses a target root that:
- is not set;
- has no `store01_rawzone/`;
- holds `VIEW.json` or `view_manifest.json`;
- equals `SO_DATA_PATH`.

Every folder given on the command line (`--raw`, `--staging`, `--source`, `--target`) must lie inside `<target root>/store01_rawzone/`,
with no `VIEW.json` or `view_manifest.json` in it or above it, and not inside `SO_DATA_PATH`. Every script also refuses to run
while a journal of an interrupted merge step is pending in `_ingest/pending/` (the FRED and news downloads: only a journal they cannot
read, as no merge step touches their files), or while `print_dates_before` is not usable (below).

```
<target root>/store01_rawzone/
├── ibkr_spy_1min/                       SPY 1-minute bars (research: so.paths.LOCAL_OHLCV_DATA_FILE_PATH_STR)
├── ibkr_vix_family/{vix,vix3m}_{1min,daily}/   VIX and VIX3M bars (research: LOCAL_VIX_*_DATA_FILE_PATH_STR)
├── ibkr_spy_1min_staging/               SPY downloads not yet merged, merged/, download_log_v2.csv, merge_log_v2.csv
├── ibkr_vix_family_staging/             the same for VIX / VIX3M
├── <raw folder>_backup_YYYYMMDD_HHMMSS/ copies made before any raw file is changed
├── fred_<series>_backup_latest/        the FRED file before its last change (one copy; older ones are in the nightly backup)
├── fred_dtb3/dtb3.csv                    3-month T-bill rate, every first release and revision (version 2)
├── fred_dgs10/dgs10.csv                  10-year Treasury yield, the same layout as DTB3 (version 3)
├── spy_dividends/spy_dividends.csv      SPY distributions from 2005, first release and revisions (version 2)
├── ibkr_news/headlines/news_headlines_YYYYMMDD.jsonl   IBKR news headlines, one file per New York date of first_seen_ts (version 4)
├── ibkr_news/bodies/news_bodies_YYYYMMDD.jsonl         their article bodies, one file per New York date of body_first_seen_ts (version 4)
├── ibkr_news_staging/                   news pulls not yet merged, merged/ (every pull as received), body_failures.json
├── eodhd_us/symbols/eodhd_us_symbols.csv          EODHD US common stocks, listed and delisted, every change (version 5)
├── eodhd_us/bars_backfill/eodhd_bars_<SYMBOL>.csv  one file per symbol: its sessions before the bulk start (version 5)
├── eodhd_us/bars_daily/eodhd_bars_YYYYMMDD.csv     one file per session from the bulk start on, every symbol (version 5)
├── eodhd_us/splits/eodhd_us_splits.csv             splits (version 5)
├── eodhd_us/dividends/eodhd_us_dividends.csv       dividends (version 5)
├── eodhd_funds/{bars,splits,dividends}/eodhd_<table>_<SYMBOL>.csv   US-listed funds fetched by hand, one file per fund (version 9)
├── eodhd_funds_staging/fund_log.csv     the funds published, with name, ISIN and counts
├── sec_insider/submissions/sec_submissions_YYYYqN.csv    SEC Forms 3, 4, 5: one row per filing, one file per quarter (version 6)
├── sec_insider/owners/sec_owners_YYYYqN.csv              their reporting owners (version 6)
├── sec_insider/transactions/sec_transactions_YYYYqN.csv  their transactions in the stock itself (version 6)
├── sec_statements/submissions/sec_submissions_YYYYqN.csv  SEC 10-K and 10-Q: one row per filing, one file per quarter (version 7)
├── sec_statements/numbers/sec_numbers_YYYYqN.csv         a few lines of their statements (version 7)
├── sec_statements/income/sec_income_YYYYqN.csv           more lines of their income statements (version 8)
├── sec_statements_staging/              quarter_log.csv (the quarters published, with each ZIP's SHA-256), income_log.csv
├── sec_13f/submissions/sec_submissions_<first day>_<last day>.csv   SEC Form 13F: one row per filing, one file per period (version 10)
├── sec_13f/positions/sec_positions_<first day>_<last day>.csv       their share holdings, filings of up to 100 CUSIPs (version 10)
├── sec_13f/cusips/sec_cusips_<first day>_<last day>.csv             CUSIP-ticker pairs, one file per half month (version 10)
├── sec_13f_staging/                     period_log.csv (the periods published, with each ZIP's SHA-256)
├── sec_insider_staging/                 quarter_log.csv (the quarters published, with each ZIP's SHA-256)
├── eodhd_us_staging/                    backfill_log.csv, bulk_log.csv, state.json (the bulk start)
├── eodhd_us_backup_latest/              the symbols, splits and dividends files before their last change
└── _ingest/                             ingest records: runs/<run id>.json (manifests), locks/<name>.lock, pending/ (journals of merge steps in progress),
                                         downloads/<source>/<run id>/ (responses as downloaded),
                                         resolutions/ (Nicolas's decisions on source disagreements)
```

The research reads only the raw folders. The staging, backup and `_ingest` folders are not named in `so.paths`, so the
refresh never copies them into the development view.

## Bar files (SPY, VIX, VIX3M)

| Item | Rule |
|---|---|
| Files | `ohlcv_data_YYYY.csv` (a past year), `ohlcv_data_YYYYMM.csv` (a past month of the current year), `ohlcv_data_YYYYMMDD.csv` (a day). The research reads every `*.csv` directly in the folder, whatever the layout, and no sub-folder. **Nothing else with a `.csv` name is ever written in a raw folder.** |
| Columns | `timestamp, open, high, low, close, volume, created_ts, date` |
| `timestamp` | New York time with its offset, as text, e.g. `2026-07-17 09:30:00-04:00`. 1-minute bars are stamped at the **start** of the minute. Daily index bars are stamped midnight New York: a date label, not a time. |
| Prices | The value as decoded by ibapi (a binary double), written in Python's shortest round-trip form (`593.12`), and never re-formatted once written. The 2005 re-download with ibapi 10.50.2 (2026-11-12) gave the same text for every minute. |
| `volume` | SPY: shares. Index: empty when IBKR sends its "unset" value (2**127 − 1). |
| `created_ts` | Always empty (kept for compatibility with every existing file). |
| `date` | `YYYY-MM-DD`, the New York session date. |
| Sessions | Downloaded only once settled: from 06:00 New York on the calendar day after the session. SPY: NYSE regular hours, every minute from 09:30 to the last bar (15:59, or 12:59 on half days). A session with missing minutes is added only with `--include-partial`, and its gaps are in the download log. A staged file with a bar outside its session (another date, pre or post market) or a minute twice is never added. |
| Revisions | **First stored print, add-only.** A date already in raw is never replaced. Daily index files merge with **existing rows winning**: a later IBKR correction is counted as a conflict in the merge log, never written. |
| Bad ticks | Not judged here. The research's `scripts/fix_raw_bad_ticks.py` is the only rule; run it after a merge. Before a merge, this repository checks candlestick consistency only: high and low against the open and close, prices above zero, volume not negative, no missing value, no minute twice. |

**Availability clocks** are applied by the research's point-in-time registry, not written into bar files:
- 1-minute bars: the label + 1 minute.
- Daily index bars: the bar's date at 16:15 New York.

## Provenance

- Every download attempt is a row of the staging folder's `download_log_v2.csv`. Each row holds the ibapi version, the request,
  the outcome, the run id and the SHA-256 of the file it saved.
- Every file added to raw is a row of `merge_log_v2.csv`. Each row holds the SHA-256 of the raw file after the step and the run id.
- Every writing run has a manifest `_ingest/runs/<run id>.json`, holding:
  - the script and its arguments (secrets masked);
  - the start and end time in UTC;
  - the git commit of this repository, and whether the clone had uncommitted changes;
  - the Python and package versions;
  - the target root, the status (`running`, `finished`, `failed` with the error), and counts. Never data values.
- The old logs (`download_log.csv`, `merge_log.csv`, written by the old ingest repository) are kept as they are. The new code
  refuses to append to a log whose header differs from its own.

## Non-bar sources: common rules (version 2)

- **`date` is the New York date of `available_ts`**, never the date the value describes (that has its own column). The
  development-view refresh cuts undated files on `date`, so a row is in the view only once it was public.
- **`available_ts`** is text, New York time with its offset, e.g. `2005-01-04 16:30:00-05:00`.
- **Append-only.** A published row is never edited or removed. A correction is a new row with its own `available_ts`.
  A source that changes an already-published vintage stops the run; nothing is written.
- **Responses are kept as downloaded** under `_ingest/downloads/<source>/<run id>/`, with their SHA-256 in the run manifest.
  FRED: gzip files, kept only by a run that added rows (each answer holds the whole history); every `--apply` manifest has the SHA-256 of
  the pages before compression.
- **Output is counts only.** A printed line or a manifest names a date only if it is before `print_dates_before` (machine
  setting, at or before the start of the holdout window), and never a value. The setting must be a real date written
  `YYYY-MM-DD`, not later than 2025-01-01 unless `print_dates_before_later_ok = true` is also set; otherwise no date is shown and
  every script stops.

## `fred_dtb3/dtb3.csv`: 3-month Treasury bill, secondary market, discount basis (FRED DTB3, H.15)

| Column | Meaning |
|---|---|
| `date` | New York date of `available_ts` |
| `available_ts` | When the value was public (below) |
| `observation_date` | The business day the rate describes |
| `value_pct` | Percent, discount basis, **text as FRED sent it**; `.` = no value that day |
| `vintage_realtime_start` | ALFRED real-time start of this value (the day FRED first showed it) |
| `vintage_kind` | `first_seen`, `rule_based_backfill` or `revision` |
| `ingest_run_id` | Run that first published the row |

- **Key:** `(observation_date, vintage_realtime_start)`. One row per observation is not `revision`; it is its first release.
- **`first_seen`:** `available_ts` = the **later** of `vintage_realtime_start` and the next US federal business day after
  `observation_date`, at 16:30 New York. The floor (decided 2026-11-08) covers ALFRED records that put a posting on or before
  the observation date (seen for two dates in 2015) or on a weekend or holiday; `vintage_realtime_start` keeps ALFRED's date.
- **`rule_based_backfill`:** an observation older than the series' earliest ALFRED vintage has no record of its first posting.
  `available_ts` = the next US federal business day after `observation_date`, at 16:30 New York. This is an assumption, not a
  record.
- **`revision`:** a later real-time period whose value differs from the one before; `available_ts` = its
  `vintage_realtime_start` at 16:30 New York, with the same floor. Periods that repeat the same value are not rows.
- **Holiday calendar:** pandas' `USFederalHolidayCalendar` applies today's holiday rules to every year, so before 1971 a
  backfilled clock can be off by about a day. It does not affect any date from 2005 on.
- **Not done here (research, R4b):** the conversion from discount basis to an investment yield, the accrual over calendar days,
  and carrying the last value over sessions with no value.
- **Checks before a publish** (any failure stops it): one row per key; one first release per observation; no observation or
  vintage after the retrieval date; `available_ts` after the observation date; values parse and lie in [−1, 20].
  **Reported:** rows moved later by the floor, observations on a weekend or federal holiday, weekdays with no observation (holiday or not), first releases
  of `.`, and observations whose first release differs from the latest.

## `fred_dgs10/dgs10.csv`: 10-year Treasury, constant maturity (FRED DGS10, H.15)

The same columns, key, kinds, clock and checks as `fred_dtb3/dtb3.csv`. `value_pct` is an investment-basis yield in percent, **not** a
discount rate. **Not registered in the research yet:** no experiment reads it.

## `spy_dividends/spy_dividends.csv`: SPY distributions (State Street, cross-checked against Yahoo Finance)

| Column | Meaning |
|---|---|
| `date` | New York date of `available_ts` |
| `available_ts` | When the row was public (below) |
| `ex_date` | Ex-dividend date (`YYYY-MM-DD`, an NYSE session) |
| `record_date`, `pay_date` | Record and payable dates, as State Street gives them |
| `declared_date` | Declaration date; empty (no source gives it yet) |
| `amount_usd` | Dollars per share, **text as State Street gives it** (6 decimals), or the accepted value of a resolution |
| `distribution_type` | `regular` (the only type so far; any other needs a decision first) |
| `currency` | `USD` |
| `vintage_kind` | `first_seen` or `revision` |
| `ingest_run_id` | Run that first published the row |

- **Source:** State Street's "SPDR Historical Distributions" workbook (ssga.com, SPDR Dividend Distributions page), fetched weekly
  from its fixed address by the scheduled run (or saved by hand) and kept as received under `_ingest/downloads/spy_dividends/<run id>/`. Ex-dates from 2005-01-01 up to the run date.
- **`first_seen`:** `available_ts` = the ex-date at **09:30 New York** (the approved clock); `date` = `ex_date`. This assumes
  the amount was public by the open of the ex-date. State Street announces before the ex-date, but that cannot be proven for
  every past row.
- **`revision`:** if State Street later shows another record date, pay date or amount for a published ex-date, a new row is
  added with `available_ts` = the retrieval time (New York). The earlier row stays. A consumer takes, for each
  `(ex_date, distribution_type)`, the latest row with `available_ts` at or before its decision time.
- **Cross-check (blocking), decided 2026-11-08:** Yahoo Finance (through `yfinance`), archived as
  `yahoo_spy_dividends.csv` with each run. Every ex-date must be listed by Yahoo, with an amount within 0.0005 of State Street's (Yahoo rounds
  to 3 decimals; decided 2026-11-09), so Yahoo confirms each amount to about ±0.0005 USD, not to State Street's 6 decimals. Nasdaq, the
  first choice, gives no history for symbols not listed on Nasdaq (SPY is on NYSE Arca). Yahoo has no record or pay dates; those
  get the internal checks only. A disagreement or a missing ex-date stops the run until Nicolas settles it from the annual report,
  in `_ingest/resolutions/spy_dividends_resolutions.csv` (columns `ex_date, field, accepted_value, note`; `field` is
  `record_date`, `pay_date`, `amount_usd`, or `not_in_crosscheck` with `accept`; quarantine only).
- **Other blocking checks:** the ex-date is an NYSE session; one row per ex-date; the pay date is after the ex-date; the record
  date is not before the previous session; the amount is positive and below 3% of SPY's previous close (raw 1-minute bars);
  exactly 4 distributions in each closed year from 2005, at most 4 in the current year.
- **Reported:** Yahoo ex-dates from 2005 that State Street does not list; sessions with no raw close.
- **Accounting (research, R4b):** credited on the ex-date to the shares held at the previous close.


## `ibkr_news/`: IBKR news, Briefing.com general market columns (BRFG), headlines and bodies (version 4)

**Not registered in the research yet:** no experiment reads it. The text rules (T1-T9, summarised in
`docs/DECISIONS.md` section 5) apply before any design does: scores from a model are usable only after its training cutoff, a
long test needs a point-in-time model or a lexicon method, and news dated inside a holdout window is holdout data.

- **Source:** IBKR's API, the provider's broadtape contract (`BRFG:BRFG_ALL`, security type `NEWS`, exchange `BRFG`), historical headlines
  (`reqHistoricalNews`, newest first, 300 a request) and article bodies (`reqNewsArticle`). Provider content is for Nicolas's own use: never
  committed, published or shared.
- **Collection:** `scripts/ingest/download_ibkr_news.py --apply`, hourly while IB Gateway is signed in (scheduled tasks). The first run pulled
  the history IBKR keeps (about 3 years, assumed); later runs page back until they overlap the newest stored item by a day.
- **Files:** JSON Lines, UTF-8 (`\n` line ends, every line ends with one), one JSON object per line, keys in the order below, every value text
  except `article_type` (a number). A reader takes every `*.jsonl` directly in `headlines/` or `bodies/` (`tests/contract_reader.py`,
  `read_news_folder_like_research_pdf`) and never sub-folders. Nothing else with a `.jsonl` name is written there; a `*.jsonl.tmp` is an
  unfinished write and is not read.
- **Add-only.** A line is never edited or removed; a file only grows, by an atomic replace whose new content starts with the old bytes.

### `headlines/news_headlines_YYYYMMDD.jsonl`

| Field | Meaning |
|---|---|
| `provider_code` | `BRFG` |
| `article_id` | IBKR's id, text as received |
| `published_ts` | IBKR's time of the item (epoch, read as UTC), in New York time with offset, e.g. `2026-07-17 09:30:05-04:00`; empty if IBKR's time could not be read |
| `first_seen_ts` | when this collector received the page that held the item, New York time with offset |
| `date` | New York date of `first_seen_ts` (the file's date) |
| `collection_mode` | `historical` (the only mode; live streaming is not built) |
| `scope` | `BRFG:BRFG_ALL` (the broadtape contract asked) |
| `headline` | as received, never edited (it may start with IBKR's `{...}` metadata block) |
| `revision_of` | empty, or the `first_seen_ts` of the latest earlier row of the same `(provider_code, article_id)`, whose headline differs |
| `headline_sha256` | SHA-256 of the UTF-8 headline |
| `run_id` | the run that received it |

- **Key:** `(provider_code, article_id, headline_sha256)`. A pull that returns a known article with the same headline adds nothing; with a
  different headline, a new row with `revision_of` set.
- **Clock (for the research's registry, proposed):** `available_ts` = the later of `published_ts` and `first_seen_ts`, plus the delay the
  research sets. Rows of the first run (the backfill) carry that run's `first_seen_ts`: a design may use them only from then, unless a method
  that cannot know the future (a lexicon method or a point-in-time model, T3) is applied with `published_ts`. **Caveat:** IBKR's archive may
  show a headline as edited after its first publication; for backfilled items the original wording cannot be known.

### `bodies/news_bodies_YYYYMMDD.jsonl`

| Field | Meaning |
|---|---|
| `provider_code`, `article_id` | the headline row's |
| `body_first_seen_ts` | when this collector received the body, New York time with offset |
| `date` | New York date of `body_first_seen_ts` |
| `article_type` | IBKR's type: `0` text or HTML, `1` binary |
| `body_format` | `html` (the text holds `<` and `>`), `text`, or `binary_base64` (type 1, as IBKR sent it) |
| `body` | as received, never edited |
| `body_sha256` | SHA-256 of the UTF-8 body |
| `run_id` | the run that received it |

- **One body per `(provider_code, article_id)`**, fetched once (newest articles first, at most 2000 a run): a body changed later at the source
  is not seen. A body that fails three times is no longer asked for (`ibkr_news_staging/body_failures.json`, counts in each manifest).
- **Clock:** a body is available from the later of its headline's `available_ts` and `body_first_seen_ts`.

### Provenance and checks

- Every pull is first written to `ibkr_news_staging/<run id>_<provider>_headlines.jsonl` or `<run id>_bodies.jsonl` (flushed to disk), then added
  to raw, then moved to `ibkr_news_staging/merged/`, which keeps every pull as received. A run stopped half-way leaves its staging file; the
  next run merges it first (a half-written last line is dropped and counted).
- Pages overlap by 6 hours; a page that does not reach back to the previous page's oldest item is counted as a gap, and the run ends
  `finished_with_problems` (exit code 2), as does a pull stopped by its page limit or an item with an unreadable time.
- Output and manifests hold counts only: never a headline, a body, an IBKR error text or a date.

## `eodhd_us/`: US common stocks from EODHD, listed and delisted (version 5)

**For the v2 research** (the monthly universe of the most traded US stocks, decided 2026-12-16). Not read by `stock_overflow_workspace`
(archived). A reader takes every `*.csv` directly in a folder, never sub-folders (`tests/contract_reader.py`, `read_eodhd_bars_like_research_pdf`).

- **Source:** EODHD "EOD Historical Data - All World" (eodhd.com, USD 19.99 a month), symbols of type `common_stock` on exchange `US`
  (EODHD's US code covers NYSE, NASDAQ, NYSE American, NYSE Arca, BATS and the OTC markets). Bars from 2000-01-01 (EODHD's delisted US history
  starts mostly in 2000). EODHD's prices are consolidated regular-session prices.
- **Collection:** `scripts/ingest/download_eodhd_us.py --apply`, daily after 06:00 New York (scheduled tasks). The first `--apply` run fixed
  the **bulk start** (`eodhd_us_staging/state.json`): the last settled session at that moment. Sessions before it come from one request per
  symbol (the **backfill**, one or two days of API calls); sessions from it on come from EODHD's whole-market request, one per session.
  A symbol's session is therefore in exactly one bar file.
- **Every value is text as EODHD sent it** (JSON numbers kept as written, e.g. `20.50`); an absent value is empty.
- **Append-only.** A bar file is written once and never changed. The symbols, splits and dividends files only gain rows (written
  through a temporary file, read back, the previous file kept in `eodhd_us_backup_latest/`). Every answer is kept as received under
  `_ingest/downloads/eodhd_us/<run id>/` with `SHA256SUMS.txt`.

### `symbols/eodhd_us_symbols.csv`

| Column | Meaning |
|---|---|
| `date`, `available_ts` | when the list was received (New York; `date` is its date) |
| `symbol` | EODHD code without `.US` (e.g. `BRK-B`; a delisted code may carry EODHD's `_old` suffix) |
| `name`, `exchange`, `type`, `currency`, `isin` | as EODHD lists them (`isin` often empty for delisted names) |
| `listing_status` | `listed` or `delisted` (which of EODHD's two lists holds it) |
| `first_seen_ts`, `vintage_kind`, `ingest_run_id` | when received; `first_seen` or `change` (any listed field differs from the symbol's latest row); the run |

The first run's rows describe symbols as EODHD lists them on that day (a delisted symbol's last exchange, not its history). From then on a
listing, delisting or change appears as a row with its own time.

### Bars: `bars_backfill/eodhd_bars_<SYMBOL>.csv` and `bars_daily/eodhd_bars_YYYYMMDD.csv`

| Column | Meaning |
|---|---|
| `date` | New York date of `available_ts` |
| `available_ts` | `rule_based_backfill`: 06:00 New York on the calendar day after the session (this repository's "settled" rule; an assumption, not a record). `first_seen`: when the bulk answer was received (after 06:00 New York the next day) |
| `symbol`, `session_date` | the symbol and the NYSE session the bar describes |
| `open`, `high`, `low`, `close` | **as traded, not adjusted** (eodhd.com/help/methodology) |
| `adjusted_close` | EODHD's close adjusted for splits and dividends **as of `first_seen_ts`** (it changes at EODHD with every later action) |
| `volume` | shares, **adjusted by EODHD for the splits known at `first_seen_ts`**. Traded volume of a backfilled row = `volume` divided by the product of the ratios of the symbol's splits with `session_date < ex_date <= first_seen date` |
| `first_seen_ts`, `vintage_kind`, `ingest_run_id` | when received; `rule_based_backfill` or `first_seen`; the run |

- **Key:** `(symbol, session_date)`, one row each across both folders.
- **Bulk files hold only symbols of the symbol lists** (common stocks); other codes in EODHD's answer are counted in `bulk_log.csv`, not kept.
- **Checks:** a duplicate session or an unreadable date rejects the answer (backfill: the symbol is logged `rejected`; bulk: the run stops).
  **Reported, not judged** (bad ticks are the research's): sessions that are not NYSE sessions, missing or non-positive prices, high below
  low/open/close, low above open/close, missing or negative volume. Counts per symbol in `backfill_log.csv`, totals in the manifest.
- **The holdout is not this repository's business:** files hold every session; the research's reader decides what it may see.
- **Delisting date:** the symbol's last bar (the symbol rows say when EODHD moved it to the delisted list, from the first run on).

### `splits/eodhd_us_splits.csv` and `dividends/eodhd_us_dividends.csv`

| Column | Meaning |
|---|---|
| `date` | New York date of `available_ts` |
| `available_ts` | `first_seen`: the ex-date at **09:30 New York** (the clock of the SPY dividends; assumes the action was public by the ex-date open). `revision`: when received |
| `symbol`, `ex_date` | the symbol and the ex-date |
| `split` | splits: EODHD's text, new shares / old shares, e.g. `4.000000/1.000000` |
| `value`, `unadjusted_value` | dividends: dollars per share; `value` is adjusted for later splits as of `first_seen_ts`, `unadjusted_value` is as declared |
| `currency`, `declaration_date`, `record_date`, `payment_date`, `period` | dividends: as EODHD gives them (often empty for old rows) |
| `first_seen_ts`, `vintage_kind`, `ingest_run_id` | when received; `first_seen` or `revision`; the run |

- **Key:** `(symbol, ex_date)`. A later answer with another ratio (splits) or amount (dividends: `unadjusted_value`, else `value`) adds a
  `revision` row; the earlier row stays. A consumer takes, for each key, the latest row with `available_ts` at or before its decision time.
  Other dividend fields are not compared. Rows whose ex-date or amount cannot be read are dropped and counted.
- Splits and dividends come from the backfill (each symbol's whole history) and from each bulk session.

## `eodhd_funds/`: named US-listed funds from EODHD (version 9)

**For the v2 research.** `eodhd_us/` holds common stocks only. Reference reader: `tests/contract_reader.py`, `read_eodhd_funds_like_research_pdf`.

- **Collection:** `scripts/ingest/download_eodhd_funds.py --symbols <codes> --apply`, by hand. Each code must be in EODHD's list of US funds (type `etf`).
- **Files:** one CSV per fund in `bars/`, `splits/` and `dividends/`, written once and never changed. A fund counts as published once it has a row in
  `eodhd_funds_staging/fund_log.csv`. There is no daily follow-up: the bars end at the last settled session of the run. A file without rows means EODHD lists none.
- **Columns, text and clocks** are those of `eodhd_us/` (above): bars `rule_based_backfill`, splits and dividends `first_seen`. Volume is adjusted for splits the same way.
- **Blocking checks:** a fund not in the list, an answer that is not a list, no settled bar, an unreadable or double session, a split or dividend without a readable date
  or amount. Sessions without a bar and odd prices are counted, not rejected.
- **Not checked on real answers yet** (tests use made-up ones).

## `sec_insider/`: SEC insider transactions, Forms 3, 4 and 5 (version 6)

**For the v2 research.** Reference reader: `tests/contract_reader.py`,
`read_sec_table_like_research_pdf`.

- **Source:** SEC's Insider Transactions Data Sets (free), one ZIP a quarter from 2006 Q1, built by SEC from the XML forms, as filed.
- **Collection:** `scripts/ingest/download_sec_insider.py --apply`, by hand (not scheduled yet). It adds the quarters that are missing.
- **Files:** one CSV per table and quarter, written once and never changed. A quarter counts as published once it has a row in
  `sec_insider_staging/quarter_log.csv`; an unlogged one is unfinished and is written again by the next run. The ZIPs are kept as received
  under `_ingest/downloads/sec_insider/<run id>/`.
- **Values** are text as SEC wrote them, without spaces at the ends. Dates alone are rewritten, from `31-MAR-2006` to `2006-03-31`; an
  unreadable one (other than the filing date) is empty and counted.
- **`available_ts`:** 06:00 New York on the calendar day after `filing_date`, `rule_based_backfill`. SEC gives the day only, and accepts these
  forms until 22:00 New York with that day's date. **It says when the filing was public on EDGAR, not when the quarterly ZIP was**: the ZIPs come
  out after the quarter's end, so a live strategy needs a faster feed.
- **Amendments** (3/A, 4/A, 5/A) are filings of their own, with their own rows and clock. They repeat transactions of the original filing: a reader
  that adds up transactions must choose. `date_of_orig_sub` names the original's day, not its accession number.

| Table | One row per | Columns besides `date`, `available_ts`, `first_seen_ts`, `vintage_kind`, `ingest_run_id` |
|---|---|---|
| `submissions` | `accession_number` | `filing_date`, `period_of_report`, `date_of_orig_sub`, `document_type`, `issuercik`, `issuername`, `issuertradingsymbol` (typed by the filer: `NONE`, two tickers or an exchange prefix happen), `not_subject_sec16`, `aff10b5one` (10b5-1 plan box; empty before 2023) |
| `owners` | `accession_number`, `rptownercik` | `rptownername`, `rptowner_relationship` (officer, director, ten percent owner, other; can be several), `rptowner_title`, `rptowner_txt`. Street addresses are left out |
| `transactions` | `accession_number`, `nonderiv_trans_sk` | `security_title`, `trans_date`, `trans_form_type`, `trans_code`, `equity_swap_involved`, `trans_timeliness`, `trans_shares`, `trans_pricepershare`, `trans_acquired_disp_cd` (`A` or `D`), `shrs_ownd_folwng_trans`, `direct_indirect_ownership` |

- **Code `P` is an open-market or private purchase**, `S` the same for sales: SEC has no code for the open market alone.
- **A transaction does not say which owner made it** when a filing has several.
- **Blocking checks** (the run stops, the quarter is not written): a missing file or column, a key twice in one file, a filing date missing or
  outside the quarter (with a week of slack before it), more than 0.1% of lines with the wrong number of fields. Fewer such lines, and rows whose
  filing is not in `submissions`, are dropped and counted.
- **Not seen:** a ZIP that SEC replaces after it was published here (it rebuilt 2023-2025 in July 2025 to add `aff10b5one`).
- Not published, in the ZIPs only: holdings, derivatives, footnotes, signatures, remarks.
- **Checked against the real ZIPs** (2026-12-23): all 83 quarters from 2006q1 to 2026q3 passed the blocking checks, with 0 lines dropped.
  94 dates could not be read and are empty.

## `sec_statements/`: numbers from annual and quarterly reports (versions 7 and 8)

**For the v2 research.** Reference reader: `tests/contract_reader.py`, `read_sec_table_like_research_pdf`.

- **Source:** SEC's Financial Statement Data Sets (free), one ZIP a quarter from 2009 Q1, built by SEC from the XBRL part of each report, as filed.
  Filings start on 2009-04-15 with the largest companies; the others followed until 2011.
- **Collection:** `scripts/ingest/download_sec_statements.py --apply`, by hand. It adds the quarters that are missing.
- **Files:** one CSV per table and quarter, written once and never changed. A quarter counts as published once it has a row in
  `sec_statements_staging/quarter_log.csv`. The ZIPs are kept as received under `_ingest/downloads/sec_statements/<run id>/`.
- **Values** are text as SEC wrote them, without spaces at the ends. Dates stay `YYYYMMDD`. `ddate` and `period` are rounded by SEC to the nearest month end.
- **`available_ts`:** 06:00 New York on the calendar day after the later of `filed` and the day of `accepted`, `rule_based_backfill`. **It says when the filing was
  public on EDGAR, not when the quarterly ZIP was.** A live strategy needs a faster feed.

| Table | One row per | Columns besides `date`, `available_ts`, `first_seen_ts`, `vintage_kind`, `ingest_run_id` |
|---|---|---|
| `submissions` | `adsh` (accession number) | `cik`, `name`, `sic`, `fye`, `form`, `period`, `fy`, `fp`, `filed`, `accepted` |
| `income` (version 8) | number in a filing | as `numbers` |
| `numbers` | number in a filing | `adsh`, `tag`, `version`, `ddate`, `qtrs` (quarters covered, 0 = a balance), `uom`, `value` |

- **Forms kept:** 10-K, 10-Q, 10-KT, 10-QT and their amendments (`/A`). An amendment is a filing of its own, with its own rows and clock.
- **Lines kept:** sales, cost of sales, gross profit, total assets, equity, diluted shares, under each of the standard labels in `LINE_TAG_DICT`
  (`ingest/sec_statements.py`). In `income`: operating profit, total costs, sales of regulated companies, profit before tax, interest, net income, diluted
  earnings per share (`INCOME_TAG_DICT`). A company's own labels are not kept. Whole company only: no segments, no co-registrants.
- **`income` is taken from the kept ZIPs** by `scripts/ingest/extract_sec_income.py --apply`, after the download. The ZIP must have the SHA-256 in `quarter_log.csv`. A
  quarter counts once it has a row in `income_log.csv`. Clock and `first_seen_ts` are those of the filing in `submissions`. Extra blocking check: a net income in
  fewer than half of the filings (from 100 on).
- **A filing repeats earlier periods** for comparison, so one filing has several `ddate` and `qtrs` per line.
- **The key of `numbers` and `income` can repeat:** when a filing gives two values for one line, both are there, and the reader must choose. Exact repeats are dropped.
- **`prevrpt` is left out on purpose:** SEC sets it when a filing is amended later, so it is hindsight.
- **Blocking checks:** a missing file or column, a filing twice, a filing date missing or outside the quarter (with a week of slack before it), more
  than 0.1% of lines with the wrong number of fields, or total assets in fewer than half of the filings (from 100 filings on).
- **Not seen:** a ZIP that SEC replaces after it was published here (it rebuilt all of them in December 2024).
- **Checked against the real ZIPs** (2026-12-27): all 71 quarters from 2009q1 to 2026q3 passed the blocking checks, 329 lines dropped. `income` is not checked yet.

## `sec_13f/`: holdings reports of large managers, and CUSIP-ticker pairs (version 10)

**For the v2 research.** Reference reader: `tests/contract_reader.py`, `read_sec_table_like_research_pdf`.

- **Sources:** SEC's Form 13F Data Sets (free), one ZIP a quarter from 2013 Q2 and one per three months since 2024, built by SEC from the XML forms, as filed. SEC's
  fails-to-deliver files (free), two ZIPs a month, published here from 2013: of these only which ticker a CUSIP had, because 13F reports name no ticker.
- **Collection:** `scripts/ingest/download_sec_13f.py --apply`, by hand. It adds the periods that are missing, of both sources.
- **Files:** one CSV per table and period, named by the first and last day of the period, written once and never changed. A period counts as published once it has a
  row in `sec_13f_staging/period_log.csv`. The ZIPs are kept as received under `_ingest/downloads/sec_13f/<run id>/`.
- **Values** are text as SEC wrote them, without spaces at the ends. Dates alone are rewritten as `2013-06-30`; an unreadable report day is empty and counted. Zero bytes in a
  fails-to-deliver file are taken out and counted, because a CSV with one does not read back.
- **`available_ts` of a filing:** 06:00 New York on the calendar day after `filing_date`, `rule_based_backfill`. **It says when the filing was public on EDGAR, not when the ZIP
  was.** A live strategy needs a faster feed.
- **`available_ts` of a pair:** 06:00 New York on the 5th (first half) or 20th (second half) of the next month. SEC posts at about the month's end and the 15th, without a
  promise, so this is an assumption.

| Table | One row per | Columns besides `date`, `available_ts`, `first_seen_ts`, `vintage_kind`, `ingest_run_id` |
|---|---|---|
| `submissions` | `accession_number` | `filing_date`, `submissiontype` (`13F-HR`, `13F-NT` = a notice without holdings, `/A` = amendment), `cik`, `periodofreport`, `isamendment`, `amendmenttype`, `filingmanager_name`, `reporttype`, `tableentrytotal`, `tablevaluetotal`, `isconfidentialomitted`, and counted here: `holding_row_count`, `share_row_count`, `share_cusip_count`. Street addresses are left out |
| `positions` | `accession_number`, `infotable_sk` | `nameofissuer`, `titleofclass`, `cusip`, `value`, `sshprnamt` (number of shares) |
| `cusips` | `cusip`, `symbol` in one half month | `first_settlement_date`, `last_settlement_date`, `description`, `last_price` (`.` = none) |

- **`positions` is not everything:** shares only (`SSHPRNAMTTYPE` = `SH`, no put or call), and only of filings with at most 100 different CUSIPs of such shares. The largest filers hold
  thousands and would make the files many times larger. `share_cusip_count` says how many a filing had; everything is in the kept ZIP.
- **`value` is in thousands of dollars until 2023-01-02 and in dollars from 2023-01-03 on** (by filing date). Filers make mistakes with it: a reader must check.
- **One CUSIP can have several rows in a filing** (one per manager or kind of discretion): add them up.
- **Amendments** (`13F-HR/A`) are filings of their own. A restatement repeats the whole report; "new holdings" only adds.
- **A CUSIP is in `cusips` only if some trade in it failed to settle** that half month. A pair missing in one file is often in the next.
- **Blocking checks:** a missing file or column, a filing or holding twice, a filing date missing or outside the period (with a week of slack before it), a settlement day more than a
  week outside its half month, more than 0.1% of unreadable lines, or a page whose periods have a hole.
- **Not checked against the real ZIPs yet** (2026-12-28).
