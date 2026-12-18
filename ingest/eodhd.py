import os
import csv
import gzip
import json
import time
import hashlib
import threading
import http.client
import urllib.parse
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import pandas as pd
# IMPORT THE CONFIGURATION, THE SESSIONS AND THE APPEND-ONLY WRITER SHARED WITH FRED
from ingest import config, sessions
from ingest.fred import write_union_verified

"""
EODHD US Stocks: daily bars, splits and dividends of every US common stock, listed and delisted (contract version 5)

Source: EODHD "EOD Historical Data - All World" (eodhd.com, USD 19.99 a month; 100,000 API calls a day, reset 00:00 GMT; 1,000 requests a
minute). Endpoints (read on eodhd.com on 2026-12-16):
    exchange-symbol-list/US?type=common_stock&delisted=0|1   the listed and the delisted common stocks (1 call each)
    eod/<SYMBOL>.US?from=2000-01-01                          one symbol's daily bars (1 call)
    splits/<SYMBOL>.US, div/<SYMBOL>.US                      one symbol's splits and dividends (1 call each)
    eod-bulk-last-day/US?date=D&type=eod|splits|dividends    the whole US market for one session (100 calls each)
    user                                                     the calls used today (no cost)
EODHD's open, high, low and close are as traded (not adjusted); adjusted_close is adjusted for splits and dividends; volume is adjusted for
splits (eodhd.com/help/methodology). EODHD overwrites corrections in place and keeps no history of them, so this module keeps what it saw.

One run (scripts/ingest/download_eodhd_us.py --apply), daily on a schedule after 06:00 New York:
    1. the two symbol lists: a symbol that is new, or whose name, exchange, type, currency, ISIN or listing status changed, adds a row;
    2. the BULK SESSIONS: every settled NYSE session from the bulk start (the last settled session at the first --apply run) that has no
       entry in the bulk log: one file of bars (common stocks of the symbol lists only), the session's splits and dividends;
    3. the BACKFILL: every symbol of the lists without an entry in the backfill log: its whole history before the bulk start (bars), and
       its splits and dividends, as many symbols as the day's calls allow (the first backfill takes one or two days of calls).
The bulk start splits the bars cleanly: backfill files hold sessions before it, bulk files the sessions from it on, so a session of a
symbol is in exactly one file.

Published rows (docs/DATA_CONTRACT.md, version 5), every value text as EODHD sent it:
    bars:       rule_based_backfill (backfill; available_ts = 06:00 New York on the calendar day after the session, the bar rule of this
                repository) or first_seen (bulk; available_ts = when it was received)
    splits, dividends:  first_seen (available_ts = the ex-date at 09:30 New York, the clock of the SPY dividends) or revision (a later
                answer for a known (symbol, ex_date) with another ratio or amount; available_ts = when it was received)
    symbols:    first_seen or change (available_ts = when the list was received)

Nothing printed names a value; a date only before the print cut-off. The API token comes from Windows Credential Manager (keyring) and
never appears in a printed line, a file or a manifest.
"""

# DEFINE THE API
EODHD_API_URL_STR = "https://eodhd.com/api/"
# DEFINE THE KEYRING ENTRY OF THE API TOKEN (scripts/machine/store_eodhd_key.py WRITES IT)
KEYRING_SERVICE_STR = "stock_overflow_infra"
KEYRING_USERNAME_STR = "eodhd_api_token"
# DEFINE THE EXCHANGE AND THE SECURITY TYPE
EXCHANGE_STR = "US"
SYMBOL_TYPE_STR = "common_stock"
# DEFINE THE FIRST DATE ASKED FOR IN A BACKFILL (EODHD'S DELISTED US HISTORY STARTS MOSTLY IN 2000)
HISTORY_FROM_STR = "2000-01-01"
# DEFINE THE COST OF A BULK REQUEST AND OF A BACKFILL (THREE REQUESTS) IN API CALLS
BULK_CALL_COST_INT = 100
BACKFILL_CALL_COST_INT = 3
# DEFINE THE CALLS LEFT UNUSED EACH DAY (FOR A MANUAL CHECK OR A RERUN)
CALL_RESERVE_INT = 2000
# DEFINE THE REQUEST RATE (EODHD ALLOWS 1,000 A MINUTE) AND THE PARALLEL REQUESTS
REQUESTS_PER_MINUTE_INT = 800
WORKER_COUNT_INT = 8
# DEFINE THE SYMBOLS PUBLISHED TOGETHER IN A BACKFILL (THE SPLITS AND DIVIDENDS FILES ARE REWRITTEN ONCE PER CHUNK)
BACKFILL_CHUNK_INT = 2000
# DEFINE THE WAITS BEFORE ANOTHER TRY AFTER A NETWORK ERROR OR A BUSY SERVER (seconds; ONE TRY MORE THAN THE LIST HAS ENTRIES)
RETRY_WAIT_SECONDS_LIST = [5, 30, 120]
# DEFINE HOW MANY SYMBOLS IN A ROW MAY FAIL BEFORE THE RUN STOPS (A NETWORK OUTAGE, NOT ONE BAD SYMBOL)
MAX_FAILED_IN_A_ROW_INT = 50
# DEFINE THE SYMBOLS A DRY RUN BACKFILLS FIRST (EACH HAD SPLITS: THE SPLIT CHECK SHOWS WHETHER CLOSES ARE AS TRADED)
DRY_RUN_SAMPLE_STR_LIST = ["AAPL", "NVDA", "TSLA"]
# DEFINE THE CLOCKS
BAR_AVAILABLE_TIME_STR = config.SESSION_DOWNLOADABLE_TIME_STR
ACTION_AVAILABLE_TIME_STR = "09:30:00"

# DEFINE THE FOLDERS (RAW: PUBLISHED; STAGING: LOGS AND STATE; BACKUP: THE PREVIOUS SPLITS AND DIVIDENDS FILES)
RAW_FOLDER_NAME_STR = "eodhd_us"
STAGING_FOLDER_NAME_STR = "eodhd_us_staging"
BACKUP_FOLDER_NAME_STR = "eodhd_us_backup_latest"
LOCK_STR = "eodhd_us"

# DEFINE THE PUBLISHED COLUMNS
SYMBOL_COLUMN_STR_LIST = ["date", "available_ts", "symbol", "name", "exchange", "type", "currency", "isin", "listing_status",
                          "first_seen_ts", "vintage_kind", "ingest_run_id"]
SYMBOL_VALUE_STR_LIST = ["name", "exchange", "type", "currency", "isin", "listing_status"]
BAR_COLUMN_STR_LIST = ["date", "available_ts", "symbol", "session_date", "open", "high", "low", "close", "adjusted_close", "volume",
                       "first_seen_ts", "vintage_kind", "ingest_run_id"]
BAR_VALUE_STR_LIST = ["open", "high", "low", "close", "adjusted_close", "volume"]
SPLIT_COLUMN_STR_LIST = ["date", "available_ts", "symbol", "ex_date", "split", "first_seen_ts", "vintage_kind", "ingest_run_id"]
DIVIDEND_COLUMN_STR_LIST = ["date", "available_ts", "symbol", "ex_date", "value", "unadjusted_value", "currency", "declaration_date",
                            "record_date", "payment_date", "period", "first_seen_ts", "vintage_kind", "ingest_run_id"]
ACTION_KEY_STR_LIST = ["symbol", "ex_date"]
# DEFINE THE LOG COLUMNS (STAGING)
BACKFILL_LOG_COLUMN_STR_LIST = ["symbol", "outcome", "bar_row_count", "split_row_count", "dividend_row_count", "reported_issue_count",
                                "ingest_run_id", "logged_utc"]
BULK_LOG_COLUMN_STR_LIST = ["session_date", "bar_row_count", "other_symbol_row_count", "split_row_count", "dividend_row_count",
                            "ingest_run_id", "logged_utc"]

# CLASS: AN EODHD REQUEST OR A PUBLISH THAT FAILED (THE MESSAGE NEVER HOLDS THE URL OR THE TOKEN)
class EodhdError(RuntimeError):
    pass

# CLASS: EODHD REFUSED THE TOKEN OR THE PLAN (EVERY LATER REQUEST WOULD FAIL TOO: THE RUN STOPS)
class EodhdAccessError(EodhdError):
    pass

"""
Paths
"""

# FUNCTION: GET THE FOLDERS OF THIS SOURCE
def get_path_dict(rawzone_path_str_in=None):
    """
    Args:
        rawzone_path_str_in (str | None): store01_rawzone/ (default: config.RAWZONE_PATH_STR)

    Returns:
        dict: raw_str, symbols_file_str, bar_backfill_str, bar_bulk_str, splits_file_str, dividends_file_str, staging_str,
              backfill_log_str, bulk_log_str, state_file_str, backup_str, download_str (each folder ends with "/")
    """
    rawzone_path_str = rawzone_path_str_in or config.RAWZONE_PATH_STR
    raw_str = f"{rawzone_path_str}{RAW_FOLDER_NAME_STR}/"
    staging_str = f"{rawzone_path_str}{STAGING_FOLDER_NAME_STR}/"
    return {"raw_str": raw_str, "symbols_file_str": f"{raw_str}symbols/eodhd_us_symbols.csv",
            "bar_backfill_str": f"{raw_str}bars_backfill/", "bar_bulk_str": f"{raw_str}bars_daily/",
            "splits_file_str": f"{raw_str}splits/eodhd_us_splits.csv", "dividends_file_str": f"{raw_str}dividends/eodhd_us_dividends.csv",
            "staging_str": staging_str, "backfill_log_str": f"{staging_str}backfill_log.csv", "bulk_log_str": f"{staging_str}bulk_log.csv",
            "state_file_str": f"{staging_str}state.json", "backup_str": f"{rawzone_path_str}{BACKUP_FOLDER_NAME_STR}/",
            "download_str": f"{rawzone_path_str}_ingest/downloads/{RAW_FOLDER_NAME_STR}/"}

# FUNCTION: GET THE FILE NAME OF A SYMBOL'S BACKFILL (THE PREFIX KEEPS WINDOWS' RESERVED NAMES SUCH AS CON OR PRN AWAY)
def get_backfill_file_name_str(symbol_str_in):
    """
    Args:
        symbol_str_in (str): EODHD code without the exchange (e.g. "BRK-B", "ABC_old")

    Returns:
        str: "eodhd_bars_<symbol>.csv"; raises EodhdError for a code with a character outside letters, digits, "-", "." and "_"
    """
    if not symbol_str_in or any(not (char_str.isascii() and (char_str.isalnum() or char_str in "-._")) for char_str in symbol_str_in):
        raise EodhdError("A symbol code holds a character that cannot be part of a file name.")
    return f"eodhd_bars_{symbol_str_in}.csv"

"""
Requests
"""

# FUNCTION: READ THE API TOKEN
def get_eodhd_token_str():
    """
    Returns:
        str: The EODHD API token stored in Windows Credential Manager (raises EodhdAccessError if there is none)
    """
    import keyring
    try:
        token_str = keyring.get_password(KEYRING_SERVICE_STR, KEYRING_USERNAME_STR)
    except Exception as error:
        raise EodhdAccessError(f"No EODHD token: the credential store cannot be read ({type(error).__name__}).") from None
    if not token_str:
        raise EodhdAccessError("No EODHD token in the credential store. Run: python scripts/machine/store_eodhd_key.py")
    return token_str.strip()

# CLASS: THE REAL API (A RATE LIMIT SHARED BY THE THREADS; RETRIES; ERRORS WITHOUT THE URL)
class EodhdGetter:
    """
    Callable (endpoint, query dict) -> (HTTP status, body bytes). 200 and 404 are answers; 401, 402 and 403 raise EodhdAccessError;
    429, 5xx and network errors are tried again (RETRY_WAIT_SECONDS_LIST), then raise EodhdError.
    """

    # METHOD: INITIALIZE
    def __init__(self, token_str_in=None, requests_per_minute_int_in=REQUESTS_PER_MINUTE_INT, timeout_int_in=60):
        self._token_str = token_str_in or get_eodhd_token_str()
        self._gap_float = 60.0 / requests_per_minute_int_in
        self._next_float = 0.0
        self._lock = threading.Lock()
        self._timeout_int = timeout_int_in
        self.request_count_int = 0

    # METHOD: WAIT FOR THE NEXT REQUEST SLOT
    def _wait(self):
        with self._lock:
            now_float = time.monotonic()
            slot_float = max(now_float, self._next_float)
            self._next_float = slot_float + self._gap_float
            self.request_count_int += 1
        if slot_float > now_float:
            time.sleep(slot_float - now_float)

    # METHOD: SEND ONE REQUEST
    def __call__(self, endpoint_str_in, query_dict_in):
        query_dict = {**query_dict_in, "fmt": "json", "api_token": self._token_str}
        request = urllib.request.Request(f"{EODHD_API_URL_STR}{endpoint_str_in}?{urllib.parse.urlencode(query_dict)}",
                                         headers={"User-Agent": "stock_overflow_infra"})
        for wait_seconds in [*RETRY_WAIT_SECONDS_LIST, None]:
            self._wait()
            try:
                with urllib.request.urlopen(request, timeout=self._timeout_int) as response:
                    return response.status, response.read()
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    return 404, b""
                if error.code in (401, 402, 403):
                    raise EodhdAccessError(f"EODHD refused the request (HTTP {error.code}): check the token and the plan.") from None
                eodhd_error = EodhdError(f"EODHD answered HTTP {error.code}.")
                if error.code != 429 and error.code < 500:
                    raise eodhd_error from None
            except urllib.error.URLError as error:
                eodhd_error = EodhdError(f"EODHD could not be reached ({type(error.reason).__name__}).")
            except (OSError, http.client.HTTPException) as error:
                eodhd_error = EodhdError(f"EODHD's answer was cut off ({type(error).__name__}).")
            if wait_seconds is None:
                raise eodhd_error from None
            time.sleep(wait_seconds)

# FUNCTION: GET A JSON ANSWER (404 = NONE); NUMBERS STAY TEXT AS SENT
def get_json(getter_in, endpoint_str_in, query_dict_in):
    """
    Args:
        getter_in (callable): (endpoint, query dict) -> (status, bytes)
        endpoint_str_in (str): e.g. "eod/AAPL.US"
        query_dict_in (dict): Query parameters without the token and format

    Returns:
        tuple: (status, parsed JSON or None, body bytes); a 200 that is not JSON raises EodhdError
    """
    status_int, body_bytes = getter_in(endpoint_str_in, query_dict_in)
    if status_int != 200:
        return status_int, None, body_bytes
    try:
        return status_int, json.loads(body_bytes.decode("utf-8") or "null", parse_float=str, parse_int=str), body_bytes
    except (UnicodeDecodeError, ValueError):
        raise EodhdError(f"EODHD {endpoint_str_in.split('/')[0]} answer is not JSON.") from None

# FUNCTION: GET THE CALLS LEFT TODAY
def get_calls_left_int(getter_in):
    """
    Args:
        getter_in (callable): (endpoint, query dict) -> (status, bytes)

    Returns:
        int: dailyRateLimit minus apiRequests of the User API. EODHD resets its counter at 00:00 GMT but shows the reset only after the
             first counted request of the new day (eodhd.com/help/limits), and the User API does not count: a counter whose apiRequestsDate
             is not today (GMT) belongs to an earlier day, so nothing has been used today. Callers ask after a counted request anyway.
    """
    status_int, user_dict, _ = get_json(getter_in, "user", {})
    try:
        limit_int, used_int = int(user_dict["dailyRateLimit"]), int(user_dict["apiRequests"])
    except (TypeError, KeyError, ValueError):
        raise EodhdError(f"EODHD user answer (HTTP {status_int}) has no call counts.") from None
    used_date_str = str(user_dict.get("apiRequestsDate") or "")[:10]
    if used_date_str and used_date_str < datetime.now(timezone.utc).strftime("%Y-%m-%d"):
        used_int = 0
    return limit_int - used_int

"""
Clocks and text
"""

# FUNCTION: FORMAT NEW YORK TIMESTAMPS AS THE CONTRACT DOES ("2005-01-04 06:00:00-05:00")
def get_ny_text_series(ts_series_in):
    return ts_series_in.map(lambda ts: ts.isoformat(sep=" "))

# FUNCTION: GET A CLOCK: A TIME OF DAY ON (A DAY AFTER) EACH DATE, NEW YORK
def get_clock_series(date_series_in, time_str_in, day_offset_int_in):
    """
    Args:
        date_series_in (pd.Series): Dates as text YYYY-MM-DD
        time_str_in (str): "HH:MM:SS"
        day_offset_int_in (int): Calendar days added

    Returns:
        pd.Series: New York timestamps as contract text
    """
    if date_series_in.empty:
        return pd.Series([], dtype=object, index=date_series_in.index)
    ts_series = (pd.to_datetime(date_series_in) + pd.Timedelta(days=day_offset_int_in) + pd.Timedelta(time_str_in)).dt.tz_localize(config.NY_TZ_STR)
    return get_ny_text_series(ts_series)

# FUNCTION: GET THE TEXT OF A JSON VALUE (None -> "")
def get_text_str(value_in):
    return "" if value_in is None else str(value_in)

"""
Symbols
"""

# FUNCTION: BUILD THE SYMBOL ROWS OF THE TWO LISTS
def get_symbol_pdf(listed_list_in, delisted_list_in):
    """
    Args:
        listed_list_in (list[dict]): exchange-symbol-list answer, delisted=0
        delisted_list_in (list[dict]): the same, delisted=1

    Returns:
        pd.DataFrame: symbol + SYMBOL_VALUE_STR_LIST, text; a symbol in both lists is kept as listed
    """
    row_list = []
    for status_str, item_list in (("listed", listed_list_in or []), ("delisted", delisted_list_in or [])):
        for item_dict in item_list:
            row_list.append({"symbol": get_text_str(item_dict.get("Code")), "name": get_text_str(item_dict.get("Name")),
                             "exchange": get_text_str(item_dict.get("Exchange")), "type": get_text_str(item_dict.get("Type")),
                             "currency": get_text_str(item_dict.get("Currency")), "isin": get_text_str(item_dict.get("Isin")),
                             "listing_status": status_str})
    symbol_pdf = pd.DataFrame(row_list, columns=["symbol", *SYMBOL_VALUE_STR_LIST], dtype=object)
    symbol_pdf = symbol_pdf[symbol_pdf["symbol"] != ""]
    return symbol_pdf.drop_duplicates("symbol", keep="first").sort_values("symbol").reset_index(drop=True)

# FUNCTION: FIND THE SYMBOL ROWS TO ADD (NEW, OR CHANGED SINCE THE LATEST PUBLISHED ROW)
def get_symbol_add_pdf(symbol_pdf_in, published_pdf_in, run_id_str_in, now_ny_ts_in):
    """
    Args:
        symbol_pdf_in (pd.DataFrame): Output of get_symbol_pdf
        published_pdf_in (pd.DataFrame): Published symbol rows
        run_id_str_in (str): Run id
        now_ny_ts_in (pd.Timestamp): Time the lists were received (New York)

    Returns:
        pd.DataFrame: Rows to add, SYMBOL_COLUMN_STR_LIST
    """
    latest_pdf = published_pdf_in.drop_duplicates("symbol", keep="last") if not published_pdf_in.empty else pd.DataFrame(columns=SYMBOL_COLUMN_STR_LIST)
    merge_pdf = symbol_pdf_in.merge(latest_pdf[["symbol", *SYMBOL_VALUE_STR_LIST]], on="symbol", how="left", suffixes=("", "_published"), indicator=True)
    new_bool_series = merge_pdf["_merge"] == "left_only"
    changed_bool_series = pd.Series(False, index=merge_pdf.index)
    for column_str in SYMBOL_VALUE_STR_LIST:
        changed_bool_series |= (merge_pdf["_merge"] == "both") & (merge_pdf[column_str] != merge_pdf[f"{column_str}_published"])
    add_pdf = merge_pdf.loc[new_bool_series | changed_bool_series, ["symbol", *SYMBOL_VALUE_STR_LIST]].copy()
    now_str = now_ny_ts_in.isoformat(sep=" ")
    add_pdf["date"], add_pdf["available_ts"], add_pdf["first_seen_ts"] = now_ny_ts_in.strftime("%Y-%m-%d"), now_str, now_str
    add_pdf["vintage_kind"] = ["first_seen" if bool_value else "change" for bool_value in new_bool_series[add_pdf.index]]
    add_pdf["ingest_run_id"] = run_id_str_in
    return add_pdf[SYMBOL_COLUMN_STR_LIST].reset_index(drop=True)

"""
Bars
"""

# FUNCTION: BUILD BAR ROWS FROM AN ANSWER
def get_bar_pdf(item_list_in, symbol_str_in=None):
    """
    Args:
        item_list_in (list[dict]): eod answer (one symbol) or eod-bulk-last-day answer (code per item)
        symbol_str_in (str | None): The symbol of a one-symbol answer (None = take "code" of each item)

    Returns:
        pd.DataFrame: symbol, session_date and BAR_VALUE_STR_LIST, every value text
    """
    row_list = [{"symbol": symbol_str_in or get_text_str(item_dict.get("code")), "session_date": get_text_str(item_dict.get("date")),
                 **{column_str: get_text_str(item_dict.get(column_str)) for column_str in BAR_VALUE_STR_LIST}}
                for item_dict in (item_list_in or []) if isinstance(item_dict, dict)]
    return pd.DataFrame(row_list, columns=["symbol", "session_date", *BAR_VALUE_STR_LIST], dtype=object)

# FUNCTION: CHECK BAR ROWS
def get_bar_issue_dict(bar_pdf_in, session_str_set_in):
    """
    Args:
        bar_pdf_in (pd.DataFrame): Output of get_bar_pdf
        session_str_set_in (set[str]): NYSE session dates (YYYY-MM-DD) of the period

    Returns:
        dict: {check: row count}. "blocking" checks reject the answer; "reported" checks are counted (bad ticks are the research's to judge)
    """
    price_pdf = bar_pdf_in[["open", "high", "low", "close"]].apply(pd.to_numeric, errors="coerce")
    volume_series = pd.to_numeric(bar_pdf_in["volume"], errors="coerce")
    date_series = pd.to_datetime(bar_pdf_in["session_date"], format="%Y-%m-%d", errors="coerce")
    return {"blocking_unparsable_date": int(date_series.isna().sum()),
            "blocking_duplicate_session": int(bar_pdf_in.duplicated(["symbol", "session_date"]).sum()),
            "reported_not_nyse_session": int((~bar_pdf_in["session_date"].isin(session_str_set_in)).sum()),
            "reported_missing_or_unparsable_price": int(price_pdf.isna().any(axis=1).sum()),
            "reported_price_not_positive": int((price_pdf <= 0).any(axis=1).sum()),
            "reported_high_below_low_open_or_close": int((price_pdf["high"] < price_pdf[["low", "open", "close"]].max(axis=1)).sum()),
            "reported_low_above_open_or_close": int((price_pdf["low"] > price_pdf[["open", "close"]].min(axis=1)).sum()),
            "reported_volume_missing_or_negative": int((volume_series.isna() | (volume_series < 0)).sum())}

# FUNCTION: FINISH BAR ROWS (CLOCK, KIND, RUN)
def get_published_bar_pdf(bar_pdf_in, kind_str_in, run_id_str_in, first_seen_ny_ts_in):
    """
    Args:
        bar_pdf_in (pd.DataFrame): Checked rows
        kind_str_in (str): "rule_based_backfill" (available 06:00 New York the next calendar day) or "first_seen" (available when received)
        run_id_str_in (str): Run id
        first_seen_ny_ts_in (pd.Timestamp): When the answer was received (New York)

    Returns:
        pd.DataFrame: BAR_COLUMN_STR_LIST, sorted by symbol and session
    """
    bar_pdf = bar_pdf_in.sort_values(["symbol", "session_date"]).reset_index(drop=True)
    first_seen_str = first_seen_ny_ts_in.isoformat(sep=" ")
    if kind_str_in == "rule_based_backfill":
        bar_pdf["available_ts"] = get_clock_series(bar_pdf["session_date"], BAR_AVAILABLE_TIME_STR, 1)
    else:
        bar_pdf["available_ts"] = first_seen_str
    bar_pdf["date"] = bar_pdf["available_ts"].str[:10]
    bar_pdf["first_seen_ts"], bar_pdf["vintage_kind"], bar_pdf["ingest_run_id"] = first_seen_str, kind_str_in, run_id_str_in
    return bar_pdf[BAR_COLUMN_STR_LIST]

"""
Splits and dividends
"""

# FUNCTION: BUILD SPLIT ROWS FROM AN ANSWER
def get_split_pdf(item_list_in, symbol_str_in=None):
    """
    Returns:
        pd.DataFrame: symbol, ex_date, split (text, e.g. "4.000000/1.000000")
    """
    row_list = [{"symbol": symbol_str_in or get_text_str(item_dict.get("code")), "ex_date": get_text_str(item_dict.get("date")),
                 "split": get_text_str(item_dict.get("split"))} for item_dict in (item_list_in or []) if isinstance(item_dict, dict)]
    return pd.DataFrame(row_list, columns=["symbol", "ex_date", "split"], dtype=object)

# FUNCTION: BUILD DIVIDEND ROWS FROM AN ANSWER (ONE SYMBOL: value, unadjustedValue; BULK: dividend, unadjustedValue)
def get_dividend_pdf(item_list_in, symbol_str_in=None):
    """
    Returns:
        pd.DataFrame: symbol, ex_date, value, unadjusted_value, currency, declaration_date, record_date, payment_date, period (text)
    """
    row_list = []
    for item_dict in (item_list_in or []):
        if not isinstance(item_dict, dict):
            continue
        row_list.append({"symbol": symbol_str_in or get_text_str(item_dict.get("code")), "ex_date": get_text_str(item_dict.get("date")),
                         "value": get_text_str(item_dict.get("value", item_dict.get("dividend"))),
                         "unadjusted_value": get_text_str(item_dict.get("unadjustedValue")), "currency": get_text_str(item_dict.get("currency")),
                         "declaration_date": get_text_str(item_dict.get("declarationDate")), "record_date": get_text_str(item_dict.get("recordDate")),
                         "payment_date": get_text_str(item_dict.get("paymentDate")), "period": get_text_str(item_dict.get("period"))})
    return pd.DataFrame(row_list, columns=DIVIDEND_COLUMN_STR_LIST[2:11], dtype=object)

# FUNCTION: GET THE NUMBER THAT IDENTIFIES AN ACTION'S AMOUNT (SPLIT: THE RATIO; DIVIDEND: THE UNADJUSTED AMOUNT, ELSE THE AMOUNT)
def get_action_amount_series(action_pdf_in, kind_str_in):
    """
    Args:
        action_pdf_in (pd.DataFrame): Split or dividend rows
        kind_str_in (str): "splits" or "dividends"

    Returns:
        pd.Series: float (NaN when it cannot be read)
    """
    if kind_str_in == "splits":
        part_pdf = action_pdf_in["split"].str.split("/", n=1, expand=True).reindex(columns=[0, 1])
        return pd.to_numeric(part_pdf[0], errors="coerce") / pd.to_numeric(part_pdf[1], errors="coerce").where(lambda series: series != 0)
    unadjusted_series = pd.to_numeric(action_pdf_in["unadjusted_value"], errors="coerce")
    return unadjusted_series.where(unadjusted_series.notna(), pd.to_numeric(action_pdf_in["value"], errors="coerce"))

# FUNCTION: FIND THE ACTION ROWS TO ADD (APPEND-ONLY: A NEW KEY IS first_seen, A KNOWN KEY WITH ANOTHER AMOUNT IS A revision)
def get_action_add_pdf(action_pdf_in, published_pdf_in, kind_str_in, run_id_str_in, now_ny_ts_in):
    """
    Args:
        action_pdf_in (pd.DataFrame): Rows of this run (output of get_split_pdf or get_dividend_pdf; several answers may repeat a key)
        published_pdf_in (pd.DataFrame): Published rows of the same kind
        kind_str_in (str): "splits" or "dividends"
        run_id_str_in (str): Run id
        now_ny_ts_in (pd.Timestamp): When the answers were received (New York)

    Returns:
        tuple: (rows to add in the contract's columns, count of rows dropped because their date or amount cannot be read)
    """
    column_str_list = SPLIT_COLUMN_STR_LIST if kind_str_in == "splits" else DIVIDEND_COLUMN_STR_LIST
    if action_pdf_in.empty:
        return pd.DataFrame(columns=column_str_list), 0
    # DROP ROWS WITHOUT A READABLE EX-DATE OR AMOUNT (COUNTED), AND REPEATS OF THE SAME KEY AND AMOUNT IN THIS RUN
    action_pdf = action_pdf_in.copy()
    action_pdf["amount_float"] = get_action_amount_series(action_pdf, kind_str_in)
    readable_bool_series = pd.to_datetime(action_pdf["ex_date"], format="%Y-%m-%d", errors="coerce").notna() & action_pdf["amount_float"].notna()
    dropped_int = int((~readable_bool_series).sum())
    action_pdf = action_pdf[readable_bool_series].drop_duplicates([*ACTION_KEY_STR_LIST, "amount_float"], keep="last")
    # THE LATEST PUBLISHED AMOUNT OF EACH KEY
    if published_pdf_in.empty:
        latest_pdf = pd.DataFrame(columns=[*ACTION_KEY_STR_LIST, "published_float"])
    else:
        latest_pdf = published_pdf_in.drop_duplicates(ACTION_KEY_STR_LIST, keep="last").copy()
        latest_pdf["published_float"] = get_action_amount_series(latest_pdf, kind_str_in)
        latest_pdf = latest_pdf[[*ACTION_KEY_STR_LIST, "published_float"]]
    merge_pdf = action_pdf.merge(latest_pdf, on=ACTION_KEY_STR_LIST, how="left")
    new_bool_series = merge_pdf["published_float"].isna()
    changed_bool_series = ~new_bool_series & ((merge_pdf["amount_float"] - merge_pdf["published_float"]).abs() > 1e-9)
    add_pdf = merge_pdf[new_bool_series | changed_bool_series].copy()
    # A KEY SEEN TWICE IN THIS RUN WITH TWO AMOUNTS: THE LAST ANSWER WINS
    add_pdf = add_pdf.drop_duplicates(ACTION_KEY_STR_LIST, keep="last")
    # CLOCKS: first_seen AT THE EX-DATE OPEN; revision WHEN RECEIVED
    now_str = now_ny_ts_in.isoformat(sep=" ")
    first_bool_series = add_pdf["published_float"].isna()
    add_pdf["available_ts"] = now_str
    add_pdf.loc[first_bool_series, "available_ts"] = get_clock_series(add_pdf.loc[first_bool_series, "ex_date"], ACTION_AVAILABLE_TIME_STR, 0)
    add_pdf["date"] = add_pdf["available_ts"].str[:10]
    add_pdf["first_seen_ts"], add_pdf["ingest_run_id"] = now_str, run_id_str_in
    add_pdf["vintage_kind"] = ["first_seen" if bool_value else "revision" for bool_value in first_bool_series]
    return add_pdf.sort_values(ACTION_KEY_STR_LIST)[column_str_list].reset_index(drop=True), dropped_int

# FUNCTION: CHECK THAT CLOSES ARE AS TRADED: ACROSS EACH SPLIT THE CLOSE MOVES BY ABOUT THE RATIO (COUNTS ONLY; NOTHING IS REJECTED)
def get_split_move_tuple(bar_pdf_in, split_pdf_in):
    """
    Args:
        bar_pdf_in (pd.DataFrame): One symbol's bars (output of get_bar_pdf)
        split_pdf_in (pd.DataFrame): The same symbol's splits (output of get_split_pdf)

    Returns:
        tuple: (splits with a bar before and on the ex-date, those whose close moved by the ratio within 25%). Adjusted prices would not move.
    """
    if bar_pdf_in.empty or split_pdf_in.empty:
        return 0, 0
    close_series = pd.to_numeric(bar_pdf_in.set_index("session_date")["close"], errors="coerce").sort_index()
    ratio_series = get_action_amount_series(split_pdf_in, "splits")
    checked_int, moved_int = 0, 0
    for ex_date_str, ratio_float in zip(split_pdf_in["ex_date"], ratio_series):
        before_series = close_series[close_series.index < ex_date_str]
        if before_series.empty or ex_date_str not in close_series.index or not ratio_float or pd.isna(ratio_float) or abs(ratio_float - 1) < 0.2:
            continue
        # A ZERO OR MISSING CLOSE CANNOT BE CHECKED (NO DIVISION BY ZERO)
        if not (before_series.iloc[-1] > 0 and close_series[ex_date_str] > 0):
            continue
        checked_int += 1
        observed_float = before_series.iloc[-1] / close_series[ex_date_str]
        moved_int += int(bool(observed_float > 0) and abs(observed_float / ratio_float - 1) < 0.25)
    return checked_int, moved_int

"""
Published files, logs and state
"""

# FUNCTION: READ A PUBLISHED OR LOG CSV AS TEXT
def read_text_csv_pdf(file_path_str_in, column_str_list_in, error_class_in=EodhdError):
    """
    Returns:
        pd.DataFrame: Rows as text (empty with the columns if there is no file); raises if the header differs
    """
    if not os.path.exists(file_path_str_in):
        return pd.DataFrame(columns=column_str_list_in, dtype=object)
    text_pdf = pd.read_csv(file_path_str_in, dtype=str, keep_default_na=False)
    if list(text_pdf.columns) != list(column_str_list_in):
        raise error_class_in(f"{os.path.basename(file_path_str_in)} has other columns than expected; nothing written.")
    return text_pdf

# FUNCTION: WRITE A NEW CSV ATOMICALLY AND READ IT BACK (BAR FILES)
def write_csv_verified(row_pdf_in, file_path_str_in, column_str_list_in):
    """
    Args:
        row_pdf_in (pd.DataFrame): Rows, every cell text
        file_path_str_in (str): Target
        column_str_list_in (list[str]): Columns

    Returns:
        str: SHA-256 of the file written
    """
    from ingest.records import get_file_sha256_str
    os.makedirs(os.path.dirname(file_path_str_in), exist_ok=True)
    expected_pdf = row_pdf_in[column_str_list_in].fillna("").astype(str).reset_index(drop=True)
    temporary_path_str = f"{file_path_str_in}.tmp"
    expected_pdf.to_csv(temporary_path_str, index=False, lineterminator="\n")
    written_pdf = pd.read_csv(temporary_path_str, dtype=str, keep_default_na=False)
    if list(written_pdf.columns) != list(column_str_list_in) or not written_pdf.equals(expected_pdf):
        os.remove(temporary_path_str)
        raise EodhdError(f"{os.path.basename(file_path_str_in)}: the written file did not read back as written; nothing published.")
    os.replace(temporary_path_str, file_path_str_in)
    return get_file_sha256_str(file_path_str_in)

# FUNCTION: APPEND ROWS TO A LOG (HEADER CHECKED; WRITTEN AND FLUSHED BEFORE THE RUN GOES ON)
def append_log_rows(file_path_str_in, column_str_list_in, row_dict_list_in):
    if not row_dict_list_in:
        return
    os.makedirs(os.path.dirname(file_path_str_in), exist_ok=True)
    new_bool = not os.path.exists(file_path_str_in) or os.path.getsize(file_path_str_in) == 0
    if not new_bool:
        with open(file_path_str_in, encoding="utf-8", newline="") as file:
            if next(csv.reader(file), []) != list(column_str_list_in):
                raise EodhdError(f"{os.path.basename(file_path_str_in)} has another header; nothing appended.")
    with open(file_path_str_in, "a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=column_str_list_in, lineterminator="\n")
        if new_bool:
            writer.writeheader()
        writer.writerows(row_dict_list_in)
        file.flush()
        os.fsync(file.fileno())

# FUNCTION: READ THE STATE (THE BULK START)
def read_state_dict(path_dict_in):
    try:
        with open(path_dict_in["state_file_str"], encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return {}

# FUNCTION: SAVE A DOWNLOADED ANSWER (gzip, mtime=0) AND RETURN ITS SHA-256 LINE
def save_download_str(body_bytes_in, folder_path_str_in, name_str_in):
    """
    Returns:
        str: "<SHA-256 of the answer before compression>  <name>.json"
    """
    os.makedirs(folder_path_str_in, exist_ok=True)
    with open(f"{folder_path_str_in}{name_str_in}.json.gz", "wb") as file:
        file.write(gzip.compress(body_bytes_in, mtime=0))
    return f"{hashlib.sha256(body_bytes_in).hexdigest()}  {name_str_in}.json"

"""
The run
"""

# CLASS: ONE RUN OF THIS SOURCE
class EodhdRun:
    """
    Holds what one run needs: the getter, the folders, the published splits and dividends (read once), the counts.

        eodhd_run = EodhdRun(run_id_str, apply_bool)
        summary_dict = eodhd_run.run_dict(max_minutes_float, sample_int)
    """

    # METHOD: INITIALIZE
    def __init__(self, run_id_str_in, apply_bool_in, getter_in=None, rawzone_path_str_in=None, now_function_in=None):
        """
        Args:
            run_id_str_in (str): Run id
            apply_bool_in (bool): False = dry run: nothing written, at most a few symbols fetched
            getter_in (callable | None): (endpoint, query) -> (status, bytes); None = the real API with the stored token (tests pass a fake)
            rawzone_path_str_in (str | None): store01_rawzone/ (tests)
            now_function_in (callable | None): () -> New York pd.Timestamp (tests)
        """
        self.run_id_str, self.apply_bool = run_id_str_in, apply_bool_in
        self.getter = getter_in or EodhdGetter()
        self.path_dict = get_path_dict(rawzone_path_str_in)
        self.now_function = now_function_in or sessions.get_ny_now_ts
        self.download_path_str = f"{self.path_dict['download_str']}{run_id_str_in}/"
        self.sha_line_list = []
        self.summary_dict = {"symbol_dict": {}, "bulk_dict": {"session_count_int": 0, "bar_row_count_int": 0, "split_row_count_int": 0,
                                                              "dividend_row_count_int": 0, "other_symbol_row_count_int": 0},
                             "backfill_dict": {"outcome_count_dict": {}, "bar_row_count_int": 0, "split_row_count_int": 0,
                                               "dividend_row_count_int": 0, "reported_issue_count_dict": {}, "split_checked_int": 0, "split_close_moved_by_ratio_int": 0},
                             "action_dict": {"splits": {"added_int": 0, "revision_int": 0, "dropped_int": 0},
                                             "dividends": {"added_int": 0, "revision_int": 0, "dropped_int": 0}}}
        self.published_dict = {"splits": read_text_csv_pdf(self.path_dict["splits_file_str"], SPLIT_COLUMN_STR_LIST),
                               "dividends": read_text_csv_pdf(self.path_dict["dividends_file_str"], DIVIDEND_COLUMN_STR_LIST)}

    # METHOD: KEEP AN ANSWER (APPLY ONLY)
    def keep(self, body_bytes_in, kind_str_in, name_str_in):
        if self.apply_bool and body_bytes_in:
            self.sha_line_list.append(save_download_str(body_bytes_in, f"{self.download_path_str}{kind_str_in}/", name_str_in).replace("  ", f"  {kind_str_in}/"))

    # METHOD: WRITE THE CHECKSUM LIST OF THE ANSWERS KEPT
    def write_sha_list(self):
        if self.apply_bool and self.sha_line_list:
            os.makedirs(self.download_path_str, exist_ok=True)
            with open(f"{self.download_path_str}SHA256SUMS.txt", "w", encoding="utf-8", newline="\n") as file:
                file.write("\n".join(self.sha_line_list) + "\n")
            self.summary_dict["download_dict"] = {"file_count_int": len(self.sha_line_list),
                                                  "sha256sums_sha256_str": hashlib.sha256(("\n".join(self.sha_line_list) + "\n").encode("utf-8")).hexdigest()}

    # METHOD: PUBLISH SPLITS AND DIVIDENDS OF THIS STEP (APPEND-ONLY UNION, READ BACK)
    def publish_actions(self, action_pdf_dict_in, now_ny_ts_in):
        for kind_str, action_pdf in action_pdf_dict_in.items():
            add_pdf, dropped_int = get_action_add_pdf(action_pdf, self.published_dict[kind_str], kind_str, self.run_id_str, now_ny_ts_in)
            count_dict = self.summary_dict["action_dict"][kind_str]
            count_dict["dropped_int"] += dropped_int
            count_dict["added_int"] += int((add_pdf["vintage_kind"] == "first_seen").sum())
            count_dict["revision_int"] += int((add_pdf["vintage_kind"] == "revision").sum())
            if add_pdf.empty:
                continue
            column_str_list = SPLIT_COLUMN_STR_LIST if kind_str == "splits" else DIVIDEND_COLUMN_STR_LIST
            # SORTED BY KEY (STABLE: A KEY'S ROWS KEEP THEIR ORDER, first_seen BEFORE ITS revisions); NO ROW CHANGES
            union_pdf = pd.concat([self.published_dict[kind_str], add_pdf], ignore_index=True)[column_str_list]
            union_pdf = union_pdf.sort_values(ACTION_KEY_STR_LIST, kind="stable").reset_index(drop=True)
            if self.apply_bool:
                write_union_verified(union_pdf, self.path_dict[f"{kind_str}_file_str"], self.path_dict["backup_str"], column_str_list, EodhdError)
            # A DRY RUN KEEPS THE UNION IN MEMORY ONLY, SO ITS COUNTS MATCH WHAT --apply WOULD ADD
            self.published_dict[kind_str] = union_pdf.fillna("").astype(str)

    # METHOD: 1. THE SYMBOL LISTS
    def run_symbols(self):
        """
        Returns:
            pd.DataFrame: The symbols of the two lists (output of get_symbol_pdf)
        """
        answer_list = []
        for delisted_int in (0, 1):
            status_int, item_list, body_bytes = get_json(self.getter, f"exchange-symbol-list/{EXCHANGE_STR}", {"type": SYMBOL_TYPE_STR, "delisted": delisted_int})
            if status_int != 200 or not isinstance(item_list, list) or not item_list:
                raise EodhdError(f"EODHD symbol list (delisted={delisted_int}) answered HTTP {status_int} with no symbols.")
            self.keep(body_bytes, "symbols", f"{EXCHANGE_STR}_delisted{delisted_int}")
            answer_list.append(item_list)
        now_ny_ts = self.now_function()
        symbol_pdf = get_symbol_pdf(*answer_list)
        # EVERY CODE MUST GIVE A FILE NAME, AND NO TWO CODES THE SAME NAME ON A CASE-BLIND DISK (WINDOWS)
        for symbol_str in symbol_pdf["symbol"]:
            get_backfill_file_name_str(symbol_str)
        if symbol_pdf["symbol"].str.lower().duplicated().any():
            raise EodhdError("Two symbol codes differ only in letter case; their files would collide on Windows.")
        published_pdf = read_text_csv_pdf(self.path_dict["symbols_file_str"], SYMBOL_COLUMN_STR_LIST)
        add_pdf = get_symbol_add_pdf(symbol_pdf, published_pdf, self.run_id_str, now_ny_ts)
        self.summary_dict["symbol_dict"] = {"listed_count_int": int((symbol_pdf["listing_status"] == "listed").sum()),
                                            "delisted_count_int": int((symbol_pdf["listing_status"] == "delisted").sum()),
                                            "new_count_int": int((add_pdf["vintage_kind"] == "first_seen").sum()),
                                            "changed_count_int": int((add_pdf["vintage_kind"] == "change").sum())}
        if self.apply_bool and not add_pdf.empty:
            union_pdf = pd.concat([published_pdf, add_pdf], ignore_index=True)[SYMBOL_COLUMN_STR_LIST]
            write_union_verified(union_pdf, self.path_dict["symbols_file_str"], self.path_dict["backup_str"], SYMBOL_COLUMN_STR_LIST, EodhdError)
        return symbol_pdf

    # METHOD: THE BULK START (SET BY THE FIRST --apply RUN: THE LAST SETTLED SESSION)
    def get_bulk_start_str(self, now_ny_ts_in):
        state_dict = read_state_dict(self.path_dict)
        if state_dict.get("bulk_start_session_str"):
            return state_dict["bulk_start_session_str"]
        bulk_start_str = str(sessions.get_last_closed_session_date(now_ny_ts_in))
        if self.apply_bool:
            from ingest.records import write_json_atomic
            write_json_atomic({"bulk_start_session_str": bulk_start_str, "set_by_run_id_str": self.run_id_str}, self.path_dict["state_file_str"])
        return bulk_start_str

    # METHOD: 2. THE BULK SESSIONS
    def run_bulk(self, symbol_str_set_in, bulk_start_str_in, now_ny_ts_in, call_budget_int_in):
        """
        Returns:
            tuple: (calls used, sessions still to fetch)
        """
        done_str_set = set(read_text_csv_pdf(self.path_dict["bulk_log_str"], BULK_LOG_COLUMN_STR_LIST)["session_date"])
        settled_pdf = sessions.get_closed_session_pdf(sessions.get_session_pdf(bulk_start_str_in, now_ny_ts_in), now_ny_ts_in)
        todo_str_list = [str(date_value) for date_value in settled_pdf["date"] if str(date_value) not in done_str_set]
        self.summary_dict["bulk_dict"]["session_todo_count_int"] = len(todo_str_list)
        used_int = 0
        for index_int, session_str in enumerate(todo_str_list):
            if used_int + 3 * BULK_CALL_COST_INT > call_budget_int_in or (not self.apply_bool and index_int >= 1):
                return used_int, len(todo_str_list) - index_int
            answer_dict = {}
            for type_str in ("eod", "splits", "dividends"):
                status_int, item_list, body_bytes = get_json(self.getter, f"eod-bulk-last-day/{EXCHANGE_STR}", {"type": type_str, "date": session_str})
                used_int += BULK_CALL_COST_INT
                if status_int != 200 or not isinstance(item_list, list):
                    raise EodhdError(f"EODHD bulk {type_str} answered HTTP {status_int} without a list; the session stays to fetch.")
                self.keep(body_bytes, f"bulk_{type_str}", f"{type_str}_{session_str.replace('-', '')}")
                answer_dict[type_str] = item_list
            now_ny_ts = self.now_function()
            bar_pdf = get_bar_pdf(answer_dict["eod"])
            # EODHD ANSWERS AN EARLIER SESSION WHEN IT HAS NOT GOT THE ONE ASKED: NOTHING IS LOGGED, THE SESSION IS ASKED AGAIN NEXT RUN
            bar_pdf = bar_pdf[bar_pdf["session_date"] == session_str]
            if bar_pdf.empty:
                raise EodhdError("EODHD's bulk answer holds no bar of the session asked; the session stays to fetch.")
            other_int = int((~bar_pdf["symbol"].isin(symbol_str_set_in)).sum())
            bar_pdf = bar_pdf[bar_pdf["symbol"].isin(symbol_str_set_in)]
            issue_dict = get_bar_issue_dict(bar_pdf, {session_str})
            if issue_dict["blocking_unparsable_date"] or issue_dict["blocking_duplicate_session"]:
                raise EodhdError(f"EODHD's bulk bars fail a blocking check: {[name_str for name_str, count_int in issue_dict.items() if name_str.startswith('blocking') and count_int]}.")
            published_pdf = get_published_bar_pdf(bar_pdf, "first_seen", self.run_id_str, now_ny_ts)
            action_pdf_dict = {"splits": get_split_pdf(answer_dict["splits"]), "dividends": get_dividend_pdf(answer_dict["dividends"])}
            action_pdf_dict = {kind_str: action_pdf[action_pdf["symbol"].isin(symbol_str_set_in)] for kind_str, action_pdf in action_pdf_dict.items()}
            if self.apply_bool:
                write_csv_verified(published_pdf, f"{self.path_dict['bar_bulk_str']}eodhd_bars_{session_str.replace('-', '')}.csv", BAR_COLUMN_STR_LIST)
            self.publish_actions(action_pdf_dict, now_ny_ts)
            if self.apply_bool:
                append_log_rows(self.path_dict["bulk_log_str"], BULK_LOG_COLUMN_STR_LIST, [{
                    "session_date": session_str, "bar_row_count": len(published_pdf), "other_symbol_row_count": other_int,
                    "split_row_count": len(action_pdf_dict["splits"]), "dividend_row_count": len(action_pdf_dict["dividends"]),
                    "ingest_run_id": self.run_id_str, "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}])
            bulk_dict = self.summary_dict["bulk_dict"]
            bulk_dict["session_count_int"] += 1
            bulk_dict["bar_row_count_int"] += len(published_pdf)
            bulk_dict["other_symbol_row_count_int"] += other_int
            bulk_dict["split_row_count_int"] += len(action_pdf_dict["splits"])
            bulk_dict["dividend_row_count_int"] += len(action_pdf_dict["dividends"])
            for name_str, count_int in issue_dict.items():
                if name_str.startswith("reported") and count_int:
                    bulk_dict.setdefault("reported_issue_count_dict", {}).setdefault(name_str, 0)
                    bulk_dict["reported_issue_count_dict"][name_str] += count_int
        return used_int, 0

    # METHOD: FETCH ONE SYMBOL'S BACKFILL (RUNS IN A WORKER THREAD; NO WRITE)
    def fetch_backfill_dict(self, symbol_str_in):
        """
        Returns:
            dict: symbol_str, outcome_str ("ok", "not_found", "failed", "access"), and the three answers (status, items, bytes)
        """
        result_dict = {"symbol_str": symbol_str_in, "outcome_str": "ok", "error_str": ""}
        try:
            for kind_str, endpoint_str, query_dict in (("eod", "eod", {"from": HISTORY_FROM_STR}), ("splits", "splits", {}), ("dividends", "div", {})):
                result_dict[kind_str] = get_json(self.getter, f"{endpoint_str}/{symbol_str_in}.{EXCHANGE_STR}", query_dict)
            if result_dict["eod"][0] == 404:
                result_dict["outcome_str"] = "not_found"
        except EodhdAccessError as error:
            result_dict.update({"outcome_str": "access", "error_str": str(error)})
        except EodhdError as error:
            result_dict.update({"outcome_str": "failed", "error_str": str(error)})
        return result_dict

    # METHOD: 3. THE BACKFILL
    def run_backfill(self, symbol_str_list_in, bulk_start_str_in, call_budget_int_in, deadline_float_in, sample_int_in):
        """
        Returns:
            int: Symbols still to backfill
        """
        backfill_log_pdf = read_text_csv_pdf(self.path_dict["backfill_log_str"], BACKFILL_LOG_COLUMN_STR_LIST)
        done_str_set = set(backfill_log_pdf["symbol"])
        todo_str_list = [symbol_str for symbol_str in symbol_str_list_in if symbol_str not in done_str_set]
        todo_count_int = len(todo_str_list)
        if not self.apply_bool:
            # A DRY RUN: THE SAMPLE SYMBOLS THAT ARE LISTED (SPLITS IN THEIR HISTORY, FOR THE SPLIT CHECK), ELSE THE FIRST ONES
            sample_str_list = [symbol_str for symbol_str in DRY_RUN_SAMPLE_STR_LIST if symbol_str in todo_str_list][:sample_int_in]
            todo_str_list = sample_str_list or todo_str_list[:sample_int_in]
        session_pdf = sessions.get_session_pdf(HISTORY_FROM_STR, bulk_start_str_in)
        session_str_set = {str(date_value) for date_value in session_pdf["date"]}
        backfill_dict = self.summary_dict["backfill_dict"]
        failed_in_a_row_int, used_int, next_int = 0, 0, 0
        with ThreadPoolExecutor(max_workers=WORKER_COUNT_INT) as executor:
            while next_int < len(todo_str_list):
                # STOP AT THE CALL BUDGET OR THE TIME LIMIT
                chunk_int = min(BACKFILL_CHUNK_INT, (call_budget_int_in - used_int) // BACKFILL_CALL_COST_INT, len(todo_str_list) - next_int)
                if chunk_int <= 0 or time.monotonic() >= deadline_float_in:
                    break
                chunk_str_list = todo_str_list[next_int:next_int + chunk_int]
                next_int += chunk_int
                used_int += BACKFILL_CALL_COST_INT * chunk_int
                # FETCH THE CHUNK IN PARALLEL; RESULTS IN THE CHUNK'S ORDER
                result_dict_list = list(executor.map(self.fetch_backfill_dict, chunk_str_list))
                now_ny_ts = self.now_function()
                log_row_list, bar_count_int = [], 0
                action_part_dict = {"splits": [], "dividends": []}
                for result_dict in result_dict_list:
                    symbol_str, outcome_str = result_dict["symbol_str"], result_dict["outcome_str"]
                    if outcome_str == "access":
                        raise EodhdAccessError(result_dict["error_str"])
                    if outcome_str == "failed":
                        failed_in_a_row_int += 1
                        backfill_dict["outcome_count_dict"]["failed"] = backfill_dict["outcome_count_dict"].get("failed", 0) + 1
                        if failed_in_a_row_int >= MAX_FAILED_IN_A_ROW_INT:
                            raise EodhdError(f"{failed_in_a_row_int} symbols in a row failed ({result_dict['error_str']}); the run stops.")
                        continue
                    failed_in_a_row_int = 0
                    row_dict = {"symbol": symbol_str, "outcome": outcome_str, "bar_row_count": 0, "split_row_count": 0, "dividend_row_count": 0,
                                "reported_issue_count": 0, "ingest_run_id": self.run_id_str}
                    if outcome_str == "ok":
                        for kind_str in ("eod", "splits", "dividends"):
                            self.keep(result_dict[kind_str][2] if result_dict[kind_str][0] == 200 else b"", f"backfill_{kind_str}", symbol_str)
                        bar_pdf = get_bar_pdf(result_dict["eod"][1] if isinstance(result_dict["eod"][1], list) else [], symbol_str)
                        bar_pdf = bar_pdf[bar_pdf["session_date"] < bulk_start_str_in]
                        issue_dict = get_bar_issue_dict(bar_pdf, session_str_set)
                        if issue_dict["blocking_unparsable_date"] or issue_dict["blocking_duplicate_session"]:
                            row_dict["outcome"] = "rejected"
                        else:
                            row_dict["reported_issue_count"] = sum(count_int for name_str, count_int in issue_dict.items() if name_str.startswith("reported"))
                            for name_str, count_int in issue_dict.items():
                                if name_str.startswith("reported") and count_int:
                                    backfill_dict["reported_issue_count_dict"][name_str] = backfill_dict["reported_issue_count_dict"].get(name_str, 0) + count_int
                            if not bar_pdf.empty:
                                published_pdf = get_published_bar_pdf(bar_pdf, "rule_based_backfill", self.run_id_str, now_ny_ts)
                                if self.apply_bool:
                                    write_csv_verified(published_pdf, f"{self.path_dict['bar_backfill_str']}{get_backfill_file_name_str(symbol_str)}", BAR_COLUMN_STR_LIST)
                                row_dict["bar_row_count"] = len(published_pdf)
                                bar_count_int += len(published_pdf)
                            else:
                                row_dict["outcome"] = "no_bars_before_bulk_start"
                            for kind_str, builder in (("splits", get_split_pdf), ("dividends", get_dividend_pdf)):
                                item_list = result_dict[kind_str][1] if result_dict[kind_str][0] == 200 and isinstance(result_dict[kind_str][1], list) else []
                                action_pdf = builder(item_list, symbol_str)
                                action_part_dict[kind_str].append(action_pdf)
                                if kind_str == "splits":
                                    checked_int, moved_int = get_split_move_tuple(bar_pdf, action_pdf)
                                    backfill_dict["split_checked_int"] += checked_int
                                    backfill_dict["split_close_moved_by_ratio_int"] += moved_int
                                row_dict[{"splits": "split_row_count", "dividends": "dividend_row_count"}[kind_str]] = len(action_pdf)
                    backfill_dict["outcome_count_dict"][row_dict["outcome"]] = backfill_dict["outcome_count_dict"].get(row_dict["outcome"], 0) + 1
                    log_row_list.append(row_dict)
                # PUBLISH THE CHUNK'S SPLITS AND DIVIDENDS, THEN LOG ITS SYMBOLS (A SYMBOL IS DONE ONLY ONCE LOGGED)
                action_pdf_dict = {kind_str: (pd.concat(part_list, ignore_index=True) if part_list else pd.DataFrame(columns=DIVIDEND_COLUMN_STR_LIST[2:11] if kind_str == "dividends" else ["symbol", "ex_date", "split"]))
                                   for kind_str, part_list in action_part_dict.items()}
                self.publish_actions(action_pdf_dict, now_ny_ts)
                if self.apply_bool:
                    logged_str = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    append_log_rows(self.path_dict["backfill_log_str"], BACKFILL_LOG_COLUMN_STR_LIST, [{**row_dict, "logged_utc": logged_str} for row_dict in log_row_list])
                backfill_dict["bar_row_count_int"] += bar_count_int
                backfill_dict["split_row_count_int"] += len(action_pdf_dict["splits"])
                backfill_dict["dividend_row_count_int"] += len(action_pdf_dict["dividends"])
                print(f"   backfill: {next_int} of {len(todo_str_list)} symbols fetched this run", flush=True)
        # LEFT: EVERY SYMBOL NOT LOGGED (A DRY RUN LOGS NOTHING)
        logged_int = sum(count_int for outcome_str, count_int in backfill_dict["outcome_count_dict"].items() if outcome_str != "failed")
        return todo_count_int - logged_int if self.apply_bool else todo_count_int

    # METHOD: THE WHOLE RUN
    def run_dict(self, max_minutes_float_in=None, sample_int_in=3, max_calls_int_in=None):
        """
        Args:
            max_minutes_float_in (float | None): Stop starting new backfill chunks after this many minutes (None = no limit)
            sample_int_in (int): Dry run: symbols backfilled (fetched, checked, not written)
            max_calls_int_in (int | None): Use at most this many API calls (None = the day's calls left minus CALL_RESERVE_INT)

        Returns:
            dict: Summary (counts only)
        """
        start_float = time.monotonic()
        deadline_float = start_float + 60 * max_minutes_float_in if max_minutes_float_in else float("inf")
        # 1. SYMBOLS (TWO COUNTED REQUESTS: THEY ALSO MAKE EODHD SHOW TODAY'S COUNTER, SO THE CALLS LEFT ARE ASKED ONLY AFTER THEM)
        symbol_pdf = self.run_symbols()
        calls_left_int = get_calls_left_int(self.getter)
        budget_int = calls_left_int - CALL_RESERVE_INT
        if max_calls_int_in is not None:
            budget_int = min(budget_int, max_calls_int_in - 2)
        self.summary_dict["calls_left_at_start_int"] = calls_left_int
        # 2. BULK SESSIONS
        now_ny_ts = self.now_function()
        bulk_start_str = self.get_bulk_start_str(now_ny_ts)
        self.summary_dict["bulk_start_session_str"] = bulk_start_str
        symbol_str_set = set(symbol_pdf["symbol"])
        used_int, bulk_left_int = self.run_bulk(symbol_str_set, bulk_start_str, now_ny_ts, budget_int)
        budget_int -= used_int
        self.summary_dict["bulk_dict"]["session_left_int"] = bulk_left_int
        # 3. BACKFILL (LISTED SYMBOLS FIRST)
        ordered_str_list = list(symbol_pdf.sort_values(["listing_status", "symbol"], ascending=[False, True])["symbol"])
        left_int = self.run_backfill(ordered_str_list, bulk_start_str, max(budget_int, 0), deadline_float, sample_int_in)
        self.summary_dict["backfill_dict"]["symbol_left_int"] = left_int
        self.summary_dict["backfill_dict"]["calls_needed_for_the_rest_int"] = left_int * BACKFILL_CALL_COST_INT
        self.write_sha_list()
        self.summary_dict["request_count_int"] = getattr(self.getter, "request_count_int", None)
        self.summary_dict["minutes_float"] = round((time.monotonic() - start_float) / 60, 1)
        return self.summary_dict
