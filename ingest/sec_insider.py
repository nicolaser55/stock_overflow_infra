import os
import io
import re
import time
import zipfile
import hashlib
import http.client
import urllib.request
import urllib.error
from datetime import datetime, timezone
import pandas as pd
# IMPORT THE CONFIGURATION, THE NEW YORK CLOCK, THE CLOCK COLUMN AND THE VERIFIED WRITER SHARED WITH EODHD
from ingest import config, sessions
from ingest.eodhd import EodhdError, append_log_rows, get_clock_series, read_text_csv_pdf, write_csv_verified

"""
SEC Insider Transactions Data Sets: Forms 3, 4 and 5 as filed, one ZIP a quarter from 2006 Q1 (contract version 6)

Source: sec.gov/data-research/sec-markets-data/insider-transactions-data-sets (free; page and readme read on 2026-12-23). The page links one ZIP
per quarter, named YYYYqN_form345.zip; the folder in the link has changed over time, so the links are read from the page, never built.
A ZIP holds tab-delimited UTF-8 files. Three are published here, one CSV per quarter each:
    SUBMISSION.tsv       one row per filing: filing date, form (3, 4, 5 and the amendments 3/A, 4/A, 5/A), issuer CIK, name, ticker as filed
    REPORTINGOWNER.tsv   one row per filing and reporting owner (a filing can have several); the street address is left out
    NONDERIV_TRANS.tsv   one row per transaction in the stock itself (code P = purchase, S = sale, A = grant, ...); footnote ids left out
Holdings, derivatives, footnotes and signatures are not published; they stay in the ZIP, which is kept as received.

Clock: SEC gives the filing DAY only. Forms 3, 4 and 5 sent until 22:00 New York get that day's date, so available_ts = 06:00 New York on the
next calendar day (rule_based_backfill, like the EODHD bars): usable from the session after the filing day. This is when the filing was public
on EDGAR, NOT when this quarterly ZIP was: a live strategy needs a faster feed than this one.

Append-only: a quarter is written once and logged (sec_insider_staging/quarter_log.csv); a logged quarter is never downloaded again, so a ZIP that
SEC replaces later is not seen (SEC rebuilt 2023-2025 in July 2025 to add AFF10B5ONE). An amendment is its own filing and its own rows.

SEC's fair-access rule: at most 10 requests a second, and a User-Agent with a name and a contact address. It comes from sec_user_agent in
config/local.toml (git-ignored) and never appears in a printed line, a file or a manifest. Output is counts only.
"""

# DEFINE THE PAGE THAT LISTS THE ZIPS, AND A LINK ON IT
SEC_HOST_URL_STR = "https://www.sec.gov"
SEC_PAGE_PATH_STR = "/data-research/sec-markets-data/insider-transactions-data-sets"
ZIP_LINK_RX = re.compile(r"href=[\"'](?:https://www\.sec\.gov)?(/files/[^\"']*?((?:19|20)\d{2}q[1-4])_form345\.zip)[\"']", re.I)
FIRST_QUARTER_STR = "2006q1"
# DEFINE THE LOCAL SETTING OF THE USER-AGENT
USER_AGENT_SETTING_STR = "sec_user_agent"
# DEFINE THE WAIT BETWEEN TWO REQUESTS (SEC ALLOWS 10 A SECOND; THE FILES ARE ABOUT 10 MB) AND THE WAITS BEFORE ANOTHER TRY (seconds)
REQUEST_GAP_SECONDS = 1.0
RETRY_WAIT_SECONDS_LIST = [5, 30, 120]
# DEFINE THE SHARE OF UNREADABLE LINES ABOVE WHICH A QUARTER IS REFUSED (FEWER ARE DROPPED AND COUNTED)
MAX_BAD_LINE_SHARE_FLOAT = 0.001

# DEFINE THE FOLDERS AND THE LOCK
RAW_FOLDER_NAME_STR = "sec_insider"
STAGING_FOLDER_NAME_STR = "sec_insider_staging"
LOCK_STR = "sec_insider"

# DEFINE THE TABLES: file in the ZIP, its key, its date columns, the columns published (SEC's names in lower case) and those SEC may leave out
TABLE_SPEC_DICT = {
    "submissions": {"member_str": "SUBMISSION.tsv", "key_str_list": ["accession_number"],
                    "date_str_list": ["filing_date", "period_of_report", "date_of_orig_sub"],
                    "column_str_list": ["accession_number", "filing_date", "period_of_report", "date_of_orig_sub", "document_type", "issuercik",
                                        "issuername", "issuertradingsymbol", "not_subject_sec16", "aff10b5one"],
                    "optional_str_list": ["aff10b5one"]},
    "owners": {"member_str": "REPORTINGOWNER.tsv", "key_str_list": ["accession_number", "rptownercik"], "date_str_list": [],
               "column_str_list": ["accession_number", "rptownercik", "rptownername", "rptowner_relationship", "rptowner_title", "rptowner_txt"],
               "optional_str_list": []},
    "transactions": {"member_str": "NONDERIV_TRANS.tsv", "key_str_list": ["accession_number", "nonderiv_trans_sk"], "date_str_list": ["trans_date"],
                     "column_str_list": ["accession_number", "nonderiv_trans_sk", "security_title", "trans_date", "trans_form_type", "trans_code",
                                         "equity_swap_involved", "trans_timeliness", "trans_shares", "trans_pricepershare", "trans_acquired_disp_cd",
                                         "shrs_ownd_folwng_trans", "direct_indirect_ownership"],
                     "optional_str_list": []},
}
CLOCK_COLUMN_STR_LIST = ["date", "available_ts"]
RUN_COLUMN_STR_LIST = ["first_seen_ts", "vintage_kind", "ingest_run_id"]
LOG_COLUMN_STR_LIST = ["quarter", "submission_row_count", "owner_row_count", "transaction_row_count", "dropped_line_count", "zip_sha256",
                       "ingest_run_id", "logged_utc"]

# CLASS: A REQUEST, A ZIP OR A PUBLISH THAT FAILED
class SecInsiderError(RuntimeError):
    pass

# FUNCTION: THE PUBLISHED COLUMNS OF A TABLE
def get_published_column_str_list(table_str_in):
    return [*CLOCK_COLUMN_STR_LIST, *TABLE_SPEC_DICT[table_str_in]["column_str_list"], *RUN_COLUMN_STR_LIST]

# FUNCTION: GET THE PATHS OF THIS SOURCE
def get_path_dict(rawzone_path_str_in=None):
    """
    Args:
        rawzone_path_str_in (str | None): store01_rawzone/ (default: config.RAWZONE_PATH_STR)

    Returns:
        dict: raw_str, log_file_str, download_str (folders end with "/")
    """
    rawzone_path_str = rawzone_path_str_in or config.RAWZONE_PATH_STR
    return {"raw_str": f"{rawzone_path_str}{RAW_FOLDER_NAME_STR}/", "log_file_str": f"{rawzone_path_str}{STAGING_FOLDER_NAME_STR}/quarter_log.csv",
            "download_str": f"{rawzone_path_str}_ingest/downloads/{RAW_FOLDER_NAME_STR}/"}

# FUNCTION: GET THE FILE OF A TABLE AND QUARTER
def get_table_file_str(path_dict_in, table_str_in, quarter_str_in):
    return f"{path_dict_in['raw_str']}{table_str_in}/sec_{table_str_in}_{quarter_str_in}.csv"

"""
Requests
"""

# FUNCTION: READ THE USER-AGENT SEC ASKS FOR
def get_user_agent_str(setting_dict_in=None):
    """
    Args:
        setting_dict_in (dict | None): Local settings (default: config.LOCAL_SETTING_DICT)

    Returns:
        str: sec_user_agent of config/local.toml; raises SecInsiderError when it is missing or names no contact address
    """
    text_str = str((config.LOCAL_SETTING_DICT if setting_dict_in is None else setting_dict_in).get(USER_AGENT_SETTING_STR, "")).strip()
    if not re.fullmatch(r"[ -~]*\S+@\S+\.\S+[ -~]*", text_str):
        raise SecInsiderError(f"Set {USER_AGENT_SETTING_STR} in config/local.toml: a name and an e-mail address (SEC's fair-access rule). It stays on this machine.")
    return text_str

# CLASS: THE REAL SITE (ONE REQUEST AT A TIME, A PAUSE BETWEEN THEM, RETRIES)
class SecGetter:
    """
    Callable (path on www.sec.gov) -> body bytes. 429, 5xx and network errors are tried again, any other refusal raises SecInsiderError.
    """

    # METHOD: INITIALIZE
    def __init__(self, user_agent_str_in=None, timeout_int_in=120):
        self._header_dict = {"User-Agent": user_agent_str_in or get_user_agent_str()}
        self._timeout_int = timeout_int_in

    # METHOD: SEND ONE REQUEST
    def __call__(self, path_str_in):
        for wait_seconds in [*RETRY_WAIT_SECONDS_LIST, None]:
            time.sleep(REQUEST_GAP_SECONDS)
            try:
                with urllib.request.urlopen(urllib.request.Request(SEC_HOST_URL_STR + path_str_in, headers=self._header_dict), timeout=self._timeout_int) as response:
                    return response.read()
            except urllib.error.HTTPError as error:
                sec_error = SecInsiderError(f"SEC answered HTTP {error.code}." + (" It refuses a User-Agent without a real contact address, and too many requests." if error.code == 403 else ""))
                if error.code != 429 and error.code < 500:
                    raise sec_error from None
            except (OSError, http.client.HTTPException) as error:
                sec_error = SecInsiderError(f"SEC could not be reached, or its answer was cut off ({type(error).__name__}).")
            if wait_seconds is None:
                raise sec_error from None
            time.sleep(wait_seconds)

# FUNCTION: LIST THE QUARTERS ON THE PAGE
def get_quarter_link_dict(page_bytes_in):
    """
    Args:
        page_bytes_in (bytes): The data set page (HTML)

    Returns:
        dict: quarter ("2006q1") -> path of its ZIP, oldest first; raises SecInsiderError when the list has a hole or does not start at 2006 Q1
              (the page changed: better to stop than to miss a quarter silently)
    """
    link_dict = {}
    for path_str, quarter_str in ZIP_LINK_RX.findall(page_bytes_in.decode("utf-8", errors="replace")):
        if link_dict.setdefault(quarter_str.lower(), path_str) != path_str:
            raise SecInsiderError("The SEC page links two different ZIPs for one quarter; nothing downloaded.")
    link_dict = dict(sorted(link_dict.items()))
    if not link_dict:
        raise SecInsiderError("The SEC page links no quarterly ZIP: its layout changed. Nothing downloaded.")
    expected_str_list = [f"{period.year}q{period.quarter}" for period in pd.period_range(FIRST_QUARTER_STR, max(link_dict), freq="Q")]
    if list(link_dict) != expected_str_list:
        raise SecInsiderError(f"The SEC page lists {len(link_dict)} quarters where {len(expected_str_list)} are expected; nothing downloaded.")
    return link_dict

"""
Tables
"""

# FUNCTION: READ ONE TAB-DELIMITED FILE AS TEXT
def get_table_tuple(table_bytes_in, table_str_in):
    """
    Args:
        table_bytes_in (bytes): The file as it is in the ZIP
        table_str_in (str): Key of TABLE_SPEC_DICT

    Returns:
        tuple: (pd.DataFrame with column_str_list, every value text, dates as YYYY-MM-DD; count of lines dropped because their number of fields
                is not the header's; count of dates that cannot be read, published empty). Raises SecInsiderError for a missing column or too
                many bad lines (a filing date that cannot be read is refused by get_quarter_tuple)
    """
    spec_dict = TABLE_SPEC_DICT[table_str_in]
    try:
        text_str = table_bytes_in.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise SecInsiderError(f"{spec_dict['member_str']} is not UTF-8.") from None
    # SPLIT BY HAND: SEC'S FILES HAVE NO QUOTING RULE, SO A QUOTE IN A NAME IS A CHARACTER LIKE ANY OTHER
    line_str_list = text_str.replace("\r\n", "\n").split("\n")
    header_str_list = [name_str.strip().lower() for name_str in line_str_list[0].split("\t")]
    missing_str_list = [name_str for name_str in spec_dict["column_str_list"] if name_str not in header_str_list and name_str not in spec_dict["optional_str_list"]]
    if missing_str_list:
        raise SecInsiderError(f"{spec_dict['member_str']} lacks the columns {missing_str_list}.")
    row_list = [line_str.split("\t") for line_str in line_str_list[1:] if line_str]
    good_row_list = [row for row in row_list if len(row) == len(header_str_list)]
    dropped_int = len(row_list) - len(good_row_list)
    if not good_row_list or dropped_int > MAX_BAD_LINE_SHARE_FLOAT * len(row_list):
        raise SecInsiderError(f"{spec_dict['member_str']}: {dropped_int} of {len(row_list)} lines have another number of fields than the header.")
    table_pdf = pd.DataFrame(good_row_list, columns=header_str_list, dtype=object).reindex(columns=spec_dict["column_str_list"], fill_value="")
    table_pdf = table_pdf.apply(lambda series: series.str.strip())
    # DATES: "31-MAR-2006" -> "2006-03-31"; EMPTY STAYS EMPTY. PEOPLE TYPE THESE FORMS, SO A YEAR LIKE 0021 HAPPENS: EMPTY AND COUNTED
    bad_date_int = 0
    for column_str in spec_dict["date_str_list"]:
        date_series = pd.to_datetime(table_pdf[column_str].str.title().where(table_pdf[column_str] != ""), format="%d-%b-%Y", errors="coerce")
        bad_date_int += int((date_series.isna() & (table_pdf[column_str] != "")).sum())
        table_pdf[column_str] = date_series.dt.strftime("%Y-%m-%d").fillna("")
    return table_pdf, dropped_int, bad_date_int

# FUNCTION: BUILD THE PUBLISHED ROWS OF ONE QUARTER
def get_quarter_tuple(zip_bytes_in, quarter_str_in, run_id_str_in, first_seen_ny_ts_in):
    """
    Args:
        zip_bytes_in (bytes): The quarter's ZIP
        quarter_str_in (str): e.g. "2006q1"
        run_id_str_in (str): Run id
        first_seen_ny_ts_in (pd.Timestamp): When the ZIP was received (New York)

    Returns:
        tuple: (dict table name -> pd.DataFrame with the contract's columns, dict of counts). Raises SecInsiderError on a blocking check
    """
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes_in)) as archive:
            member_dict = {os.path.basename(name_str).lower(): name_str for name_str in archive.namelist()}
            byte_dict = {table_str: archive.read(member_dict[spec_dict["member_str"].lower()]) for table_str, spec_dict in TABLE_SPEC_DICT.items()}
    except (zipfile.BadZipFile, KeyError) as error:
        raise SecInsiderError(f"The answer is not a ZIP with the expected files ({type(error).__name__}).") from None
    table_dict, count_dict = {}, {"dropped_line_count_int": 0, "unreadable_date_int": 0}
    for table_str, table_bytes in byte_dict.items():
        table_dict[table_str], dropped_int, bad_date_int = get_table_tuple(table_bytes, table_str)
        count_dict["dropped_line_count_int"] += dropped_int
        count_dict["unreadable_date_int"] += bad_date_int
        if table_dict[table_str].duplicated(TABLE_SPEC_DICT[table_str]["key_str_list"]).any():
            raise SecInsiderError(f"{TABLE_SPEC_DICT[table_str]['member_str']}: a key is there twice.")
    submission_pdf = table_dict["submissions"]
    # EVERY FILING NEEDS ITS DAY, AND THE DAY MUST FIT THE QUARTER (A FILING OF THE LAST EVENING OF A QUARTER IS IN THE NEXT ZIP: A WEEK OF SLACK)
    period = pd.Period(quarter_str_in, freq="Q")
    first_str, last_str = str((period.start_time - pd.Timedelta(days=7)).date()), str(period.end_time.date())
    if not submission_pdf["filing_date"].between(first_str, last_str).all():
        raise SecInsiderError("SUBMISSION.tsv: a filing date is missing or outside the quarter of its ZIP.")
    filing_series = submission_pdf.set_index("accession_number")["filing_date"]
    first_seen_str = first_seen_ny_ts_in.isoformat(sep=" ")
    for table_str, table_pdf in table_dict.items():
        # A ROW WHOSE FILING IS NOT IN SUBMISSION HAS NO CLOCK: DROPPED AND COUNTED
        filing_date_series = table_pdf["accession_number"].map(filing_series)
        count_dict[f"{table_str}_without_filing_int"] = int(filing_date_series.isna().sum())
        table_pdf = table_pdf[filing_date_series.notna()].copy()
        # ONE CLOCK TEXT PER FILING DAY (THE CLOCK FUNCTION WORKS ROW BY ROW; A QUARTER HAS ABOUT 65 DAYS AND 100,000 ROWS)
        day_series = pd.Series(sorted(filing_series.unique()))
        clock_dict = dict(zip(day_series, get_clock_series(day_series, config.SESSION_DOWNLOADABLE_TIME_STR, 1)))
        table_pdf["available_ts"] = filing_date_series[filing_date_series.notna()].map(clock_dict)
        table_pdf["date"] = table_pdf["available_ts"].str[:10]
        table_pdf["first_seen_ts"], table_pdf["vintage_kind"], table_pdf["ingest_run_id"] = first_seen_str, "rule_based_backfill", run_id_str_in
        table_dict[table_str] = table_pdf.sort_values(["date", *TABLE_SPEC_DICT[table_str]["key_str_list"]])[get_published_column_str_list(table_str)].reset_index(drop=True)
        count_dict[f"{table_str}_int"] = len(table_dict[table_str])
    count_dict["amendment_int"] = int(submission_pdf["document_type"].str.endswith("/A").sum())
    count_dict["filing_without_ticker_int"] = int(submission_pdf["issuertradingsymbol"].str.upper().isin(["", "NONE", "N/A", "NA"]).sum())
    return table_dict, count_dict

"""
The run
"""

# FUNCTION: DOWNLOAD THE QUARTERS NOT PUBLISHED YET
def run_dict(run_id_str_in, apply_bool_in, getter_in=None, rawzone_path_str_in=None, now_function_in=None, max_quarters_int_in=None, summary_dict_in=None):
    """
    Args:
        run_id_str_in (str): Run id
        apply_bool_in (bool): False = dry run: the page and the oldest missing quarter are fetched and checked, nothing is written
        getter_in (callable | None): (path) -> bytes; None = the real site (tests pass a fake)
        rawzone_path_str_in (str | None): store01_rawzone/ (tests)
        now_function_in (callable | None): () -> New York pd.Timestamp (tests)
        max_quarters_int_in (int | None): Fetch at most this many quarters
        summary_dict_in (dict | None): Filled as the run goes on, so a stopped run keeps its counts

    Returns:
        dict: Summary (counts only)
    """
    summary_dict = {} if summary_dict_in is None else summary_dict_in
    getter, now_function = getter_in or SecGetter(), now_function_in or sessions.get_ny_now_ts
    path_dict = get_path_dict(rawzone_path_str_in)
    link_dict = get_quarter_link_dict(getter(SEC_PAGE_PATH_STR))
    done_str_set = set(read_text_csv_pdf(path_dict["log_file_str"], LOG_COLUMN_STR_LIST, SecInsiderError)["quarter"])
    todo_str_list = [quarter_str for quarter_str in link_dict if quarter_str not in done_str_set]
    fetch_str_list = todo_str_list[:max_quarters_int_in] if apply_bool_in else todo_str_list[:1]
    summary_dict.update({"quarter_listed_int": len(link_dict), "quarter_published_before_int": len(done_str_set), "quarter_fetched_int": 0,
                         "quarter_left_int": len(todo_str_list), "count_dict": {}})
    for quarter_str in fetch_str_list:
        zip_bytes = getter(link_dict[quarter_str])
        table_dict, count_dict = get_quarter_tuple(zip_bytes, quarter_str, run_id_str_in, now_function())
        if apply_bool_in:
            # THE ZIP AS RECEIVED, THEN THE THREE FILES, THEN THE LOG: A QUARTER WITHOUT A LOG ROW IS UNFINISHED AND IS DONE AGAIN
            download_path_str = f"{path_dict['download_str']}{run_id_str_in}/"
            os.makedirs(download_path_str, exist_ok=True)
            with open(f"{download_path_str}{quarter_str}_form345.zip", "wb") as file:
                file.write(zip_bytes)
            try:
                for table_str, table_pdf in table_dict.items():
                    write_csv_verified(table_pdf, get_table_file_str(path_dict, table_str, quarter_str), get_published_column_str_list(table_str))
                append_log_rows(path_dict["log_file_str"], LOG_COLUMN_STR_LIST, [{
                    "quarter": quarter_str, "submission_row_count": count_dict["submissions_int"], "owner_row_count": count_dict["owners_int"],
                    "transaction_row_count": count_dict["transactions_int"], "dropped_line_count": count_dict["dropped_line_count_int"],
                    "zip_sha256": hashlib.sha256(zip_bytes).hexdigest(), "ingest_run_id": run_id_str_in,
                    "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}])
            except EodhdError as error:
                # THE SHARED WRITER'S ERROR, UNDER THIS SOURCE'S NAME
                raise SecInsiderError(str(error)) from None
            summary_dict["quarter_left_int"] -= 1
        summary_dict["quarter_fetched_int"] += 1
        for name_str, count_int in count_dict.items():
            summary_dict["count_dict"][name_str] = summary_dict["count_dict"].get(name_str, 0) + count_int
        print(f"   {summary_dict['quarter_fetched_int']} of {len(fetch_str_list)} quarters {'published' if apply_bool_in else 'checked'}", flush=True)
    return summary_dict
