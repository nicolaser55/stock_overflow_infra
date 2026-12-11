# Text data pipeline: design and starting brief

*Status: **phase 0 built: the probe (section 5, item 1) and the collector (item 2, `scripts/ingest/download_ibkr_news.py`, hourly through
`scheduled/`); storage as built is `docs/DATA_CONTRACT.md` version 4, which supersedes the proposal below** (written 2026-12-08 by Claude, audit chat C12 of `stock_overflow_workspace`, at infra
`main` `4a1817c` and workspace `main` `c5eb017`). This file is the whole brief for the chat that starts the work: it says
what to build, in which order, what must never happen, and what is still Nicolas's to decide. Labels: **verified** = checked
in code or in the vendor's documentation on 2026-12-08; **decided** = Nicolas's decision; **proposed** = this design, not yet
decided; **assumed** = not checked yet, with the check that settles it.*

---

## 1. Purpose

The research (`stock_overflow_workspace`) tests long-only, unlevered SPY strategies against buy-and-hold. The quantitative
ideas may not hold enough edge (audit AUD-20261207, finding M1-01). Nicolas wants a path ready to test **qualitative data**:
financial news scored by a language model, read by a design as one more input. The text stage starts **after** the
quantitative stage-1 research reaches its conclusion (decided, 2026-12-08). One part starts **now**: collecting news going
forward, because that data cannot be rebuilt honestly later (section 3).

---

## 2. The research rules this pipeline must respect (decided)

They come from the workspace's method decisions (T1-T9, decided 2026-12-08, summarised in `docs/DECISIONS.md` section 5) and its
existing rules.

1. **Point in time, for every source.** A design may see an item only after the time it could really have been seen. The
   workspace's rule for news is already written (`docs/DATA_SOURCES.md`, "News or text"): `available_ts` is the publish time
   plus a delay; a timestamp that is only a calendar day uses the end of that day; a correction is a new row with its own
   `available_ts`, never an edit in place.
2. **A language model has read the future.** A model trained through June 2026 knows how 2008 and 2020 ended. Its scores are
   in-sample for every date before its training cutoff, and the research's look-ahead check cannot see that (it alters the
   data, not what the model remembers). So:
   - scores from a frontier model are usable only for dates after the model's cutoff (the forward data);
   - a long backtest needs a **point-in-time model**: a series of model vintages, each trained only on text published before
     its year (section 6).
3. **A model never runs inside design code.** Design code has no network and reruns must give identical numbers. Scores are
   computed offline, stored, registered as a source, and read through the research's view like any other feature.
4. **A scoring recipe is fixed before any design reads it**: the model and vintage, the prompt, and how article scores become
   one value per decision time. A new recipe is a new registered source. Choosing a recipe after seeing another's results
   makes the design derived and data-dependent.
5. **Same bar, same count, same holdout.** Text designs count in the same multiple-testing record. News items dated inside a
   registered holdout window are holdout data.
6. **Nothing here is read by the research** until Nicolas approves the source and it is registered in the workspace's
   point-in-time registry (research-integrity rule 2).

---

## 3. Why collection starts now

- The only clean test of a frontier model is on news published after its training cutoff. For the models the project uses,
  that is from July 2026 on (`records/designing_models.csv` in the workspace: both trained to 2026-06).
- A news archive bought or downloaded later shows the items as they are **then**: headlines edited, items withdrawn,
  timestamps revised. What was known at a given minute can only be recorded at that minute.
- So the collector records, for every item, **when we first saw it**, with the same "add-only, first stored print" rule as the
  bar files. Cheap to run; impossible to recreate.

---

## 4. Source: IBKR news through the existing API (verified, 2026-12-08)

- IBKR's API gives news from four providers only: Briefing.com Analyst Actions (`BRFUPDN`), Briefing.com General Market
  Columns (`BRFG`) and Dow Jones Newsletters (`DJNL`), which are free, and Benzinga (`BZ`), which needs the "Benzinga Breaking
  News via API" research subscription (USD 35 a month)
  ([IBKR news data](https://www.interactivebrokers.com/docs/general/market-data-subscriptions/popular-market-data-subscriptions/news-data)).
- The providers must be enabled in IB Gateway: Global Configuration → API → News Configuration (same page).
- Historical headlines: `EClient.reqHistoricalNews(reqId, conId, providerCodes, startDateTime, endDateTime, totalResults, options)`,
  at most 300 headlines per request; each comes back through `EWrapper.historicalNews(requestId, time, providerCode, articleId,
  headline)`, where `time` is the epoch time of the article's published time
  ([historical headlines](https://www.interactivebrokers.com/docs/tws-api/doc/news/historical-headlines)).
- Article bodies: `EClient.reqNewsArticle(reqId, providerCode, articleId, options)`.
- Live headlines: per contract (`reqMktData` with generic tick `mdoff,292:<providers>`) or BroadTape (all providers).
  Live collection needs IB Gateway signed in all the time.
- **Assumed, to check first (phase 0):** how far back each free provider's history goes; whether `BRFG` and `DJNL` carry
  market-wide items for SPY's contract or need BroadTape; the pacing limits for news requests; the article body format (often
  HTML). The phase-0 probe answers each with counts only.
- **Licensing (assumed, to check):** provider content is for Nicolas's own use. It is never committed, published or shared;
  the repository guard already refuses data files.
- Other sources (free web archives, paid vendors) are a later decision: each would need its own contract section and
  Nicolas's approval.

---

## 5. What this repository builds

### Phase 0 (can start now; small)

1. **Probe** `scripts/ingest/probe_ibkr_news.py` (read-only, no writes to raw): lists the providers the account has
   (`reqNewsProviders`), and for each free provider asks a few historical windows and prints **counts only**: headlines per
   month, the earliest month that returns any, the share of items with a body. It prints **no headline text**, and no date on or
   after `print_dates_before` (as every tool here). Output: a short table Nicolas pastes into the chat.
2. **Collector** `scripts/ingest/download_ibkr_news.py`: pulls historical headlines (and, if decided, bodies) for the
   configured providers since the last stored item, into staging, then a merge adds them to raw, like the bar tools:
   - dry run by default; `--apply` to merge; a manifest per run; the lock; the journal; refuses while a merge is pending;
   - **add-only**: an `(provider, article_id)` already in raw is never replaced. A changed headline for a known article id is
     added as a new row with its own `first_seen_ts` and `revision_of` set;
   - every item gets `first_seen_ts` = the time this collector received it (New York, with offset);
   - nothing outside `store01_rawzone/` is written, and the target root is checked as for the bar tools.
3. **Live collection: a decision first** (section 9). Historical pulls give `first_seen_ts` at retrieval time, so items pulled
   days later are "seen" days later: honest, but a design can use them only from then. Live collection gives minute-level
   `first_seen_ts` but needs IB Gateway online without breaks.
4. **Tests** on the simulated server (`tests/fake_ibkr.py` gains `reqNewsProviders`, `reqHistoricalNews` and `reqNewsArticle`
   answers): add-only merge, a revised headline becomes a new row, the 300-item limit is paged, pacing errors retry, the
   printed output carries no headline text and no recent date, the repository guard passes.
5. **`docs/DATA_CONTRACT.md` version 3**: the news folder below, in the same change, with `tests/contract_reader.py`.

### Proposed storage (superseded: as built, contract **version 4**, `docs/DATA_CONTRACT.md`)

Built differently in two ways (2026-12-11): headlines and bodies are in separate files (`ibkr_news/headlines/`, `ibkr_news/bodies/`), so the
bodies of the backfill can arrive over several runs without editing a stored row; and the field names follow the contract. Decided for
phase 0: BRFG only (through its broadtape contract), headlines and bodies, hourly scheduled pulls, a one-time backfill.

```
<target root>/store01_rawzone/
├── ibkr_news/news_YYYYMMDD.jsonl         one file per New York date of first_seen_ts; add-only
├── ibkr_news_staging/                    downloads not yet merged, merged/, download_log.csv, merge_log.csv
└── _ingest/                              manifests, locks, pending journals (as today)
```

One JSON object per line (JSON Lines: article bodies hold commas and new lines). Fields:

| Field | Meaning |
|---|---|
| `provider_code` | `BRFG`, `BRFUPDN`, `DJNL`, `BZ` |
| `article_id` | IBKR's id |
| `published_ts` | IBKR's published time, converted to New York time with offset |
| `first_seen_ts` | when this collector first received the item (New York time with offset) |
| `collection_mode` | `historical` or `live` |
| `scope` | the contract id asked for, or `broadtape` |
| `headline` | as received, never edited |
| `body`, `body_format`, `body_first_seen_ts` | optional; as received |
| `revision_of` | empty, or the `first_seen_ts` of the earlier row of the same article id whose headline differs |
| `run_id`, `sha256` | the run that wrote the row; the hash of `provider_code + article_id + headline + body` |

**Availability clock (proposed, for the workspace registry):** `available_ts` = the later of `published_ts` and
`first_seen_ts`, plus the delay the workspace sets (at least one minute; a decision bar's rule may add more). Using the later of
the two means a backfilled item is never available before we actually had it.

### Phase 1 (the text stage; later)

Built across both repositories, after Nicolas starts the text stage:
1. **Workspace:** register the news source in `so/core/point_in_time.SOURCE_SPEC_DICT` (judge change, equivalence check),
   with the clock above and `revision_policy` "vintage" keyed on `(provider_code, article_id)`; extend the refresh's copy and
   cut rules; `docs/DATA_SOURCES.md` and `docs/agents/DATA_DICTIONARY.md`.
2. **Workspace:** `records/input_models.csv` (`model_id, vintage, trained_to, used_by_source, source_of_cutoff, checked`), and
   the registry rule that refuses model-derived rows for decision times before their model's cutoff (T3).
3. **Scoring step:** a protected, tested data-building step (the workspace's planned `scripts/pipeline.py`, audit
   recommendation R-3) that reads raw news, applies one registered recipe, and writes scores with a provenance record (model
   id and vintage, prompt hash, code commit, input file hashes). Reruns read the stored scores; the model is called once per
   item and recipe.
4. **First text experiment**, through the normal protocol, family budget and verdict.

---

## 6. Which model scores the text (a phase-1 decision; evidence)

- **The look-ahead problem is documented.** Glasserman and Lin (2023) show how an LLM can carry specific knowledge of the
  returns that followed a news story, and note that tests have been limited to the period after the model's training ends
  ([arXiv 2309.17322](https://arxiv.org/abs/2309.17322)). In their sample, a "distraction" effect from the model's general
  knowledge of the companies was larger than the look-ahead effect, so the bias does not even have a known sign.
- **The best-known positive result is about single stocks.** Lopez-Lira and Tang find headline scores predict next-day stock
  returns out of sample, more strongly for smaller stocks and after bad news
  ([arXiv 2304.07619](https://arxiv.org/abs/2304.07619)). Evidence for timing the index from news is the first thing the
  phase-1 chat must look for (rule T5: evidence at index level, or the protocol says why not).
- **Point-in-time models exist.** ChronoBERT and ChronoGPT are model series with one vintage per year from 1999, each trained
  only on text available by then; in their next-day news test, look-ahead bias was modest
  ([arXiv 2502.21206](https://arxiv.org/abs/2502.21206)). Larger point-in-time models are being published (Kelly, Malamud,
  Schwab and Xu, NeurIPS 2026). **Assumed, to check:** which vintages are downloadable, their licence, and whether a
  ChronoBERT-size encoder runs on so-vm's CPUs in acceptable time (so-vm has no GPU; nicodesktop has one, outside the VM).
- **Options to decide in phase 1:**
  - (a) a point-in-time model for the long backtest (2006 onward) and a frontier model only on the forward data;
  - (b) a frontier model only, tested only on the forward data (months, not years: little statistical power);
  - (c) a classic lexicon method (no memory of the future), as a baseline for either.
  Recommended: (a) with (c) as the baseline, decided before any score is computed.

---

## 7. Where things run (verified at the commits above, unless marked)

| Part | Where | Account | Network |
|---|---|---|---|
| Collector (phase 0) | nicodesktop (Windows), this repository's venv | nico | IB Gateway on loopback only, as the bar tools |
| Raw news | the quarantine raw zone on nicodesktop's data drive | written by the collector only | — |
| so-vm's view of raw | read-only mount, on demand (`vm_share/`) | — | — |
| Scoring (phase 1, **proposed**) | so-vm, a dedicated account that reads raw news and writes scores into the quarantine; with a local model, no network; with an API model, egress to that API only | to create | per account (nftables and a proxy allow-list, as the agents) |
| Designs | so-vm, so_runner's child | — | none |

The workspace never imports this repository; the contract stays the interface.

---

## 8. Must never happen

- News text, headlines or counts by recent date printed into a chat, a log line shown in a terminal, a commit, or a document.
  Tools print counts and ids only, and mask dates on or after `print_dates_before`.
- Any news file committed (the repository guard refuses `.csv`, data folders and `_ingest/`; add `.jsonl` to its data list in
  phase 0).
- A model call inside design code, or scores recomputed silently with another model or prompt.
- An edit in place of a stored headline or body.
- A planner or coder agent reading the raw news (they cannot read the quarantine today; keep it so).

---

## 9. Decisions for Nicolas (phase 0 needs the first three)

*Decided 2026-12-11 (`docs/DECISIONS.md`): forward collection started; IBKR's free Briefing.com feed (BRFG) only, Benzinga not taken;
headlines and bodies; pulled hourly while IB Gateway is signed in, with a one-time backfill; no live stream. Phase 1 (the model) is
still open. The list below is the question as it was asked.*

1. **Start forward collection now?** Recommended: yes, historical pulls only, run when Nicolas signs in to IB Gateway for
   downloads (no change to how he works).
2. **Providers:** the three free ones now; Benzinga (USD 35 a month) only if the probe shows the free ones are too thin.
3. **Bodies or headlines only?** Recommended: headlines now; bodies for the providers whose bodies are available, if the probe
   shows the volume is small.
4. **Live collection** (IB Gateway always signed in): later, if the text stage needs minute-level timing.
5. **Phase 1, model choice:** section 6, options (a), (b), (c).

---

## 10. How to start the work in a new chat

*Historical: phase 0 is built. Kept as the record of how the work was briefed.*

- Open a new chat in the "Stock Overflow" project. Model: Claude Opus 5.5, effort High (Sonnet 5.5 is enough for phase 0's
  code once the design questions are settled).
- First message (paste exactly):

  > Start phase 0 of the text data pipeline: read docs/TEXT_DATA_PIPELINE.md in https://github.com/nicolaser55/stock_overflow_infra (main) and the project document claude/DECISIONS_2026-12-08_r1_method.md, then ask me the open decisions of section 9 before writing code.

- The chat should read, in this repository: this file, `README.md`, `SECURITY.md`, `docs/DATA_CONTRACT.md`, `docs/RUNBOOK.md`,
  `ingest/ibkr_client.py`, `ingest/raw_files.py`, `ingest/records.py`, `tests/fake_ibkr.py`, `tests/test_repo_guard.py`; in the
  workspace: `docs/DATA_SOURCES.md` ("News or text"), `so/core/point_in_time.py` (`SOURCE_SPEC_DICT`).
- It delivers files Nicolas drops into this repository, gives the PowerShell commands to run (labelled by terminal), and never
  asks for headline text or recent dates in the chat: counts only.
- Done for phase 0 when: the probe's counts are in the chat; the collector, its merge and tests are in `main`; CI is green; one
  real historical pull has been merged into raw; `docs/DATA_CONTRACT.md` is at version 3 and `docs/RUNBOOK.md` has a "News"
  section.
