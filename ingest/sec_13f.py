import os
import io
import re
import zipfile
import hashlib
from datetime import datetime, timezone
import pandas as pd
# IMPORT THE CONFIGURATION, THE NEW YORK CLOCK, THE SHARED WRITER, AND THE SEC SITE (REQUESTS, USER-AGENT) OF THE INSIDER SOURCE
from ingest import config, sessions
from ingest.eodhd import EodhdError, append_log_rows, get_clock_series, read_text_csv_pdf, write_csv_verified
from ingest.sec_insider import SEC_HOST_URL_STR, SecGetter, SecInsiderError

"""
SEC Form 13F Data Sets (what large managers hold, quarterly reports) and the CUSIP-ticker pairs of SEC's fails-to-deliver files (contract version 10)

Two free sources, both listed on a page of sec.gov/data-research/sec-markets-data (pages and field descriptions read on 2026-12-28; the ZIPs themselves were
not seen when this was written):

form-13f-data-sets: one ZIP per period, from 2013 Q2: 2013q2_form13f.zip, and since 2024 01jan2024-29feb2024_form13f.zip, then three months each. Tab-delimited
UTF-8 files. Two tables are published, one CSV per period each:
    submissions  one row per filing: SUBMISSION.tsv with a few columns of COVERPAGE.tsv and SUMMARYPAGE.tsv, and three counts of its holdings. No address
    positions    one row per holding of INFOTABLE.tsv, as filed: shares only (SSHPRNAMTTYPE = SH, no put or call), and only of filings that hold at most
                 MAX_POSITION_INT different CUSIPs. The big filers hold thousands each and would make the files many times larger; their counts are in submissions
fails-deliver-data: two ZIPs a month (cnsfailsYYYYMMa.zip, b.zip), one text file with | between the fields. Published from 2013:
    cusips       one row per CUSIP and ticker in a file: first and last settlement day, company name, last price. The quantities are left out

Clock of a 13F filing: 06:00 New York on the calendar day after the filing date (rule_based_backfill, like the insider forms). This is when the filing was public
on EDGAR, NOT when this ZIP was. Clock of a pair: SEC posts the first half of a month at about its end and the second half on about the 15th of the next month,
without a promise; the 5th and the 20th of the next month are used (assumed, on the late side).

VALUE is in thousands of dollars in filings until 2023-01-02 and in dollars from 2023-01-03 on, and some filers mix this up: published as filed.
An amendment (13F-HR/A) is a filing of its own: a restatement repeats everything, "new holdings" only adds.

Append-only: a period is written once and logged (sec_13f_staging/period_log.csv); a logged one is never downloaded again. The ZIPs are kept as received.
Output is counts only.
"""

# DEFINE THE TWO PAGES AND THE LINKS ON THEM
PAGE_PATH_DICT = {"holdings": "/data-research/sec-markets-data/form-13f-data-sets", "fails": "/data-research/sec-markets-data/fails-deliver-data"}
LINK_START_STR = r"href=[\"'](?:" + re.escape(SEC_HOST_URL_STR) + r")?(/files/[^\"']*?"
HOLDINGS_LINK_RX = re.compile(LINK_START_STR + r"((?:20\d{2}q[1-4]|\d{2}[a-z]{3}20\d{2}-\d{2}[a-z]{3}20\d{2}))_form13f[^\"'/]*\.zip)[\"']", re.I)
FAILS_LINK_RX = re.compile(LINK_START_STR + r"cnsfails(20\d{4}[ab])[^\"'/]*\.zip)[\"']", re.I)
FIRST_DAY_DICT = {"holdings": "2013-04-01", "fails": "2013-01-01"}
# DEFINE THE LARGEST NUMBER OF DIFFERENT CUSIPS OF A FILING WHOSE HOLDINGS ARE PUBLISHED
MAX_POSITION_INT = 100
# DEFINE THE SHARE OF UNREADABLE LINES ABOVE WHICH A FILE IS REFUSED (FEWER ARE DROPPED AND COUNTED)
MAX_BAD_LINE_SHARE_FLOAT = 0.001

# DEFINE THE FOLDERS AND THE LOCK
RAW_FOLDER_NAME_STR = "sec_13f"
STAGING_FOLDER_NAME_STR = "sec_13f_staging"
LOCK_STR = "sec_13f"

# DEFINE THE FILES READ (SEC'S COLUMN NAMES IN LOWER CASE)
MEMBER_COLUMN_DICT = {
    "SUBMISSION.tsv": ["accession_number", "filing_date", "submissiontype", "cik", "periodofreport"],
    "COVERPAGE.tsv": ["accession_number", "isamendment", "amendmenttype", "filingmanager_name", "reporttype"],
    "SUMMARYPAGE.tsv": ["accession_number", "tableentrytotal", "tablevaluetotal", "isconfidentialomitted"],
    "INFOTABLE.tsv": ["accession_number", "infotable_sk", "nameofissuer", "titleofclass", "cusip", "value", "sshprnamt", "sshprnamttype", "putcall"],
}
# (ONLY THESE FOUR NAMES OF THE SIX ARE CHECKED: THE WORDING OF THE OTHER TWO DOES NOT MATTER HERE)
FAILS_COLUMN_STR_LIST = ["day", "cusip", "symbol", "quantity", "description", "last_price"]
FAILS_HEADER_CHECK_DICT = {0: "settlement date", 1: "cusip", 2: "symbol", 5: "price"}
# DEFINE THE TABLES PUBLISHED, BY SOURCE
COUNT_COLUMN_STR_LIST = ["holding_row_count", "share_row_count", "share_cusip_count"]
TABLE_COLUMN_DICT = {
    "submissions": [*MEMBER_COLUMN_DICT["SUBMISSION.tsv"], *MEMBER_COLUMN_DICT["COVERPAGE.tsv"][1:], *MEMBER_COLUMN_DICT["SUMMARYPAGE.tsv"][1:], *COUNT_COLUMN_STR_LIST],
    "positions": MEMBER_COLUMN_DICT["INFOTABLE.tsv"][:7],
    "cusips": ["cusip", "symbol", "first_settlement_date", "last_settlement_date", "description", "last_price"],
}
CLOCK_COLUMN_STR_LIST = ["date", "available_ts"]
RUN_COLUMN_STR_LIST = ["first_seen_ts", "vintage_kind", "ingest_run_id"]
LOG_COLUMN_STR_LIST = ["source", "period", "submission_row_count", "position_row_count", "cusip_row_count", "dropped_line_count", "zip_sha256", "ingest_run_id", "logged_utc"]

# CLASS: A ZIP OR A PUBLISH THAT FAILED (A FAILED REQUEST RAISES THE PARENT, FROM SecGetter)
class Sec13fError(SecInsiderError):
    pass

# FUNCTION: THE PUBLISHED COLUMNS OF A TABLE
def get_published_column_str_list(table_str_in):
    return [*CLOCK_COLUMN_STR_LIST, *TABLE_COLUMN_DICT[table_str_in], *RUN_COLUMN_STR_LIST]

# FUNCTION: GET THE PATHS OF THIS SOURCE
def get_path_dict(rawzone_path_str_in=None):
    """
    Args:
        rawzone_path_str_in (str | None): store01_rawzone/ (default: config.RAWZONE_PATH_STR)

    Returns:
        dict: raw_str, log_file_str, download_str (folders end with "/")
    """
    rawzone_path_str = rawzone_path_str_in or config.RAWZONE_PATH_STR
    return {"raw_str": f"{rawzone_path_str}{RAW_FOLDER_NAME_STR}/", "log_file_str": f"{rawzone_path_str}{STAGING_FOLDER_NAME_STR}/period_log.csv",
            "download_str": f"{rawzone_path_str}_ingest/downloads/{RAW_FOLDER_NAME_STR}/"}

# FUNCTION: GET THE FILE OF A TABLE AND PERIOD
def get_table_file_str(path_dict_in, table_str_in, period_str_in):
    return f"{path_dict_in['raw_str']}{table_str_in}/sec_{table_str_in}_{period_str_in}.csv"

"""
The pages
"""

# FUNCTION: FIRST AND LAST DAY OF A LINK'S PERIOD
def get_period_tuple(source_str_in, text_str_in):
    """
    Args:
        source_str_in (str): "holdings" or "fails"
        text_str_in (str): "2013q2", "01jan2024-29feb2024" or "201301a"

    Returns:
        tuple: (first day, last day), pd.Timestamp; raises Sec13fError for a day that does not exist
    """
    text_str = text_str_in.lower()
    try:
        if source_str_in == "fails":
            first_ts = pd.Timestamp(f"{text_str[:4]}-{text_str[4:6]}-{'01' if text_str[6] == 'a' else '16'}")
            return first_ts, first_ts + pd.Timedelta(days=14) if text_str[6] == "a" else first_ts + pd.offsets.MonthEnd(0)
        if "q" in text_str:
            period = pd.Period(text_str, freq="Q")
            return period.start_time, period.end_time.normalize()
        return tuple(pd.to_datetime(day_str.title(), format="%d%b%Y") for day_str in text_str.split("-"))
    except ValueError:
        raise Sec13fError(f"The SEC page names a period that cannot be read: {text_str}. Nothing downloaded.") from None

# FUNCTION: LIST THE PERIODS ON A PAGE
def get_period_link_dict(page_bytes_in, source_str_in):
    """
    Args:
        page_bytes_in (bytes): The page (HTML)
        source_str_in (str): "holdings" or "fails"

    Returns:
        dict: period ("20130401_20130630") -> path of its ZIP, oldest first, from FIRST_DAY_DICT on; raises Sec13fError when a period is missing or two
              overlap (the page changed: better to stop than to miss one silently)
    """
    first_day_ts, day_dict = pd.Timestamp(FIRST_DAY_DICT[source_str_in]), {}
    for path_str, text_str in (HOLDINGS_LINK_RX if source_str_in == "holdings" else FAILS_LINK_RX).findall(page_bytes_in.decode("utf-8", errors="replace")):
        day_tuple = get_period_tuple(source_str_in, text_str)
        if day_tuple[0] >= first_day_ts and day_dict.setdefault(day_tuple, path_str) != path_str:
            raise Sec13fError(f"The SEC page ({source_str_in}) links two different ZIPs for one period; nothing downloaded.")
    if not day_dict:
        raise Sec13fError(f"The SEC page ({source_str_in}) links no ZIP: its layout changed. Nothing downloaded.")
    expected_ts, link_dict = first_day_ts, {}
    for (first_ts, last_ts), path_str in sorted(day_dict.items()):
        if first_ts != expected_ts or last_ts < first_ts:
            raise Sec13fError(f"The SEC page ({source_str_in}) has a hole or an overlap before {first_ts.date()}, where {expected_ts.date()} was expected; nothing downloaded.")
        expected_ts = last_ts + pd.Timedelta(days=1)
        link_dict[f"{first_ts:%Y%m%d}_{last_ts:%Y%m%d}"] = path_str
    return link_dict

"""
Tables
"""

# FUNCTION: GO THROUGH ONE TAB-DELIMITED FILE LINE BY LINE
def iterate_rows(archive_in, member_name_str_in, column_str_list_in, count_dict_in):
    """
    Args:
        archive_in (zipfile.ZipFile): The ZIP
        member_name_str_in (str): The file in it
        column_str_list_in (list[str]): The columns wanted
        count_dict_in (dict): dropped_line_count_int grows by the lines whose number of fields is not the header's

    Yields:
        tuple: The wanted fields of one line, text without spaces at the ends. Raises Sec13fError for a missing column, text that is not UTF-8 or too many bad lines
    """
    name_str, line_int, dropped_int = os.path.basename(member_name_str_in), 0, 0
    try:
        # SPLIT BY HAND, ONLY AT \n: SEC'S FILES HAVE NO QUOTING RULE, SO A QUOTE IN A NAME IS A CHARACTER LIKE ANY OTHER
        with archive_in.open(member_name_str_in) as binary_file, io.TextIOWrapper(binary_file, encoding="utf-8-sig", newline="\n") as file:
            header_str_list = [text_str.strip().lower() for text_str in file.readline().rstrip("\r\n").split("\t")]
            missing_str_list = [column_str for column_str in column_str_list_in if column_str not in header_str_list]
            if missing_str_list:
                raise Sec13fError(f"{name_str} lacks the columns {missing_str_list}.")
            position_int_list = [header_str_list.index(column_str) for column_str in column_str_list_in]
            for line_str in file:
                line_str = line_str.rstrip("\r\n")
                if not line_str:
                    continue
                line_int += 1
                field_str_list = line_str.split("\t")
                if len(field_str_list) != len(header_str_list):
                    dropped_int += 1
                    continue
                yield tuple(field_str_list[position_int].strip() for position_int in position_int_list)
    except UnicodeDecodeError:
        raise Sec13fError(f"{name_str} is not UTF-8.") from None
    count_dict_in["dropped_line_count_int"] += dropped_int
    if dropped_int > MAX_BAD_LINE_SHARE_FLOAT * line_int:
        raise Sec13fError(f"{name_str}: {dropped_int} of {line_int} lines have another number of fields than the header.")

# FUNCTION: BUILD THE PUBLISHED ROWS OF ONE 13F PERIOD
def get_holdings_tuple(zip_bytes_in, period_str_in):
    """
    Args:
        zip_bytes_in (bytes): The period's ZIP
        period_str_in (str): e.g. "20130401_20130630"

    Returns:
        tuple: (dict "submissions" / "positions" -> pd.DataFrame with date, available_ts and the table's columns, dict of counts). Raises Sec13fError on a blocking check
    """
    count_dict = {"dropped_line_count_int": 0}
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes_in)) as archive:
            member_dict = {os.path.basename(name_str).lower(): name_str for name_str in archive.namelist()}
            name_dict = {name_str: member_dict[name_str.lower()] for name_str in MEMBER_COLUMN_DICT}
            frame_dict = {name_str: pd.DataFrame(list(iterate_rows(archive, name_dict[name_str], MEMBER_COLUMN_DICT[name_str], count_dict)), columns=MEMBER_COLUMN_DICT[name_str], dtype=object)
                          for name_str in ("SUBMISSION.tsv", "COVERPAGE.tsv", "SUMMARYPAGE.tsv")}
            for name_str, frame in frame_dict.items():
                if frame["accession_number"].duplicated().any():
                    raise Sec13fError(f"{name_str}: a filing is there twice.")
            filing_str_set = set(frame_dict["SUBMISSION.tsv"]["accession_number"])
            # MILLIONS OF LINES: A FILING'S ROWS ARE LET GO AS SOON AS IT HAS TOO MANY CUSIPS
            row_dict, cusip_dict, holding_dict, share_dict, orphan_int = {}, {}, {}, {}, 0
            for row in iterate_rows(archive, name_dict["INFOTABLE.tsv"], MEMBER_COLUMN_DICT["INFOTABLE.tsv"], count_dict):
                accession_str = row[0]
                if accession_str not in filing_str_set:
                    orphan_int += 1
                    continue
                holding_dict[accession_str] = holding_dict.get(accession_str, 0) + 1
                if row[7].upper() != "SH" or row[8]:
                    continue
                share_dict[accession_str] = share_dict.get(accession_str, 0) + 1
                cusip_str_set = cusip_dict.setdefault(accession_str, set())
                cusip_str_set.add(row[4].upper())
                if len(cusip_str_set) > MAX_POSITION_INT:
                    row_dict.pop(accession_str, None)
                else:
                    row_dict.setdefault(accession_str, []).append(row[:7])
    except (zipfile.BadZipFile, KeyError) as error:
        raise Sec13fError(f"The answer is not a ZIP with the expected files ({type(error).__name__}).") from None
    submission_pdf = frame_dict["SUBMISSION.tsv"]
    if submission_pdf.empty:
        raise Sec13fError("SUBMISSION.tsv is empty.")
    # EVERY FILING NEEDS ITS DAY, AND THE DAY MUST FIT THE PERIOD (THE LAST EVENING OF A PERIOD IS IN THE NEXT ZIP: A WEEK OF SLACK)
    filing_series = pd.to_datetime(submission_pdf["filing_date"].str.title(), format="%d-%b-%Y", errors="coerce")
    first_ts, last_ts = (pd.to_datetime(text_str, format="%Y%m%d") for text_str in period_str_in.split("_"))
    if not filing_series.between(first_ts - pd.Timedelta(days=7), last_ts).all():
        raise Sec13fError("SUBMISSION.tsv: a filing date is missing or outside the period of its ZIP.")
    report_series = pd.to_datetime(submission_pdf["periodofreport"].str.title(), format="%d-%b-%Y", errors="coerce")
    submission_pdf["filing_date"], submission_pdf["periodofreport"] = filing_series.dt.strftime("%Y-%m-%d"), report_series.dt.strftime("%Y-%m-%d").fillna("")
    for name_str in ("COVERPAGE.tsv", "SUMMARYPAGE.tsv"):
        count_dict[f"filing_without_{name_str[:-4].lower()}_int"] = int((~submission_pdf["accession_number"].isin(frame_dict[name_str]["accession_number"])).sum())
        submission_pdf = submission_pdf.merge(frame_dict[name_str], on="accession_number", how="left")
    for column_str, value_dict in zip(COUNT_COLUMN_STR_LIST, (holding_dict, share_dict, {key_str: len(value_set) for key_str, value_set in cusip_dict.items()})):
        submission_pdf[column_str] = submission_pdf["accession_number"].map(lambda key_str: str(value_dict.get(key_str, 0)))
    position_pdf = pd.DataFrame([row for row_list in row_dict.values() for row in row_list], columns=TABLE_COLUMN_DICT["positions"], dtype=object)
    if position_pdf.duplicated(["accession_number", "infotable_sk"]).any():
        raise Sec13fError("INFOTABLE.tsv: a key is there twice.")
    # ONE CLOCK TEXT PER FILING DAY
    day_series = pd.Series(sorted(submission_pdf["filing_date"].unique()))
    clock_dict = dict(zip(day_series, get_clock_series(day_series, config.SESSION_DOWNLOADABLE_TIME_STR, 1)))
    submission_pdf["available_ts"] = submission_pdf["filing_date"].map(clock_dict)
    position_pdf["available_ts"] = position_pdf["accession_number"].map(submission_pdf.set_index("accession_number")["available_ts"])
    count_dict.update({"holding_without_filing_int": orphan_int, "holding_int": sum(holding_dict.values()), "unreadable_report_day_int": int(report_series.isna().sum()),
                       "amendment_int": int(submission_pdf["submissiontype"].str.upper().str.endswith("/A").sum()),
                       "filing_with_positions_int": len(row_dict), "filing_too_large_int": sum(len(value_set) > MAX_POSITION_INT for value_set in cusip_dict.values()),
                       "position_with_odd_cusip_int": int((~position_pdf["cusip"].str.fullmatch(r"[0-9A-Za-z*@#]{9}")).sum()) if len(position_pdf) else 0})
    return {"submissions": submission_pdf.sort_values(["available_ts", "accession_number"]), "positions": position_pdf.sort_values(["available_ts", "accession_number"], kind="stable")}, count_dict

# FUNCTION: BUILD THE CUSIP-TICKER PAIRS OF ONE HALF MONTH
def get_fails_tuple(zip_bytes_in, period_str_in):
    """
    Args:
        zip_bytes_in (bytes): The half month's ZIP
        period_str_in (str): e.g. "20130101_20130115"

    Returns:
        tuple: (dict "cusips" -> pd.DataFrame with date, available_ts and the table's columns, dict of counts). Raises Sec13fError on a blocking check
    """
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes_in)) as archive:
            name_str_list = [name_str for name_str in archive.namelist() if not name_str.endswith("/")]
            if len(name_str_list) != 1:
                raise Sec13fError(f"The fails-to-deliver ZIP holds {len(name_str_list)} files where one is expected.")
            file_bytes = archive.read(name_str_list[0])
    except zipfile.BadZipFile:
        raise Sec13fError("The answer is not a ZIP (fails to deliver).") from None
    try:
        text_str = file_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        # A NAME WITH AN ACCENT IN THE WINDOWS CHARACTER SET
        text_str = file_bytes.decode("cp1252", errors="replace")
    # A ZERO BYTE IN A NAME IS NO CHARACTER, AND A CSV WITH ONE DOES NOT READ BACK
    zero_byte_int, text_str = text_str.count("\0"), text_str.replace("\0", "")
    line_str_list = [line_str for line_str in text_str.replace("\r\n", "\n").split("\n") if line_str.strip()]
    header_str_list = [field_str.strip().lower() for field_str in line_str_list[0].split("|")] if line_str_list else []
    if len(header_str_list) != len(FAILS_COLUMN_STR_LIST) or any(header_str_list[position_int] != name_str for position_int, name_str in FAILS_HEADER_CHECK_DICT.items()):
        raise Sec13fError("The fails-to-deliver file has another header than expected.")
    # THE LAST LINES COUNT THE RECORDS ("Trailer ...")
    row_list = [[field_str.strip() for field_str in line_str.split("|")] for line_str in line_str_list[1:] if not line_str.lower().startswith("trailer")]
    good_row_list = [row for row in row_list if len(row) == len(FAILS_COLUMN_STR_LIST) and re.fullmatch(r"\d{8}", row[0])]
    dropped_int = len(row_list) - len(good_row_list)
    if not good_row_list or dropped_int > MAX_BAD_LINE_SHARE_FLOAT * len(row_list):
        raise Sec13fError(f"The fails-to-deliver file: {dropped_int} of {len(row_list)} lines cannot be read.")
    fail_pdf = pd.DataFrame(good_row_list, columns=FAILS_COLUMN_STR_LIST, dtype=object)
    first_str, last_str = period_str_in.split("_")
    slack = pd.Timedelta(days=7)
    if not fail_pdf["day"].between(f"{pd.Timestamp(first_str) - slack:%Y%m%d}", f"{pd.Timestamp(last_str) + slack:%Y%m%d}").all():
        raise Sec13fError("The fails-to-deliver file has a settlement day outside its half month.")
    fail_pdf["day"] = fail_pdf["day"].str[:4] + "-" + fail_pdf["day"].str[4:6] + "-" + fail_pdf["day"].str[6:]
    without_int = int(((fail_pdf["cusip"] == "") | (fail_pdf["symbol"] == "")).sum())
    fail_pdf = fail_pdf[(fail_pdf["cusip"] != "") & (fail_pdf["symbol"] != "")].sort_values("day", kind="stable")
    group = fail_pdf.groupby(["cusip", "symbol"], sort=True)
    pair_pdf = group.agg(first_settlement_date=("day", "first"), last_settlement_date=("day", "last"), description=("description", "last"), last_price=("last_price", "last")).reset_index()
    next_month_ts = pd.to_datetime(last_str, format="%Y%m%d").to_period("M").end_time.normalize()
    pair_pdf["available_ts"] = get_clock_series(pd.Series([str(next_month_ts.date())]), config.SESSION_DOWNLOADABLE_TIME_STR, 5 if last_str.endswith("15") else 20).iloc[0]
    return {"cusips": pair_pdf}, {"dropped_line_count_int": dropped_int, "zero_byte_int": zero_byte_int, "fail_int": len(fail_pdf), "fail_without_cusip_or_ticker_int": without_int,
                                  "pair_with_several_tickers_int": int(pair_pdf["cusip"].duplicated(keep=False).sum())}

# DEFINE THE TWO SOURCES
BUILD_FUNCTION_DICT = {"holdings": get_holdings_tuple, "fails": get_fails_tuple}

"""
The run
"""

# FUNCTION: DOWNLOAD THE PERIODS NOT PUBLISHED YET, OF BOTH SOURCES
def run_dict(run_id_str_in, apply_bool_in, getter_in=None, rawzone_path_str_in=None, now_function_in=None, max_periods_int_in=None, summary_dict_in=None):
    """
    Args:
        run_id_str_in (str): Run id
        apply_bool_in (bool): False = dry run: both pages, and the oldest and the newest missing period of each are fetched and checked, nothing is written
        getter_in (callable | None): (path) -> bytes; None = the real site (tests pass a fake)
        rawzone_path_str_in (str | None): store01_rawzone/ (tests)
        now_function_in (callable | None): () -> New York pd.Timestamp (tests)
        max_periods_int_in (int | None): Fetch at most this many periods of each source (with apply_bool_in)
        summary_dict_in (dict | None): Filled as the run goes on, so a stopped run keeps its counts

    Returns:
        dict: Summary per source (counts only)
    """
    summary_dict = {} if summary_dict_in is None else summary_dict_in
    getter, now_function = getter_in or SecGetter(), now_function_in or sessions.get_ny_now_ts
    path_dict = get_path_dict(rawzone_path_str_in)
    # BOTH PAGES FIRST: A CHANGED PAGE STOPS THE RUN BEFORE AN HOUR OF DOWNLOADS
    link_dict_dict = {source_str: get_period_link_dict(getter(page_str), source_str) for source_str, page_str in PAGE_PATH_DICT.items()}
    log_pdf = read_text_csv_pdf(path_dict["log_file_str"], LOG_COLUMN_STR_LIST, Sec13fError)
    todo_dict = {}
    for source_str, link_dict in link_dict_dict.items():
        done_str_set = set(log_pdf.loc[log_pdf["source"] == source_str, "period"])
        todo_dict[source_str] = [period_str for period_str in link_dict if period_str not in done_str_set]
        summary_dict[source_str] = {"period_listed_int": len(link_dict), "period_published_before_int": len(done_str_set), "period_fetched_int": 0,
                                    "period_left_int": len(todo_dict[source_str]), "zip_megabyte_float": 0.0, "count_dict": {}}
    for source_str, todo_str_list in todo_dict.items():
        source_dict = summary_dict[source_str]
        # THE OLDEST ZIP CAN BE NEARLY EMPTY, SO A DRY RUN LOOKS AT THE NEWEST ONE TOO
        fetch_str_list = todo_str_list[:max_periods_int_in] if apply_bool_in else list(dict.fromkeys([*todo_str_list[:1], *todo_str_list[-1:]]))
        for period_str in fetch_str_list:
            link_str = link_dict_dict[source_str][period_str]
            zip_bytes = getter(link_str)
            first_seen_str = now_function().isoformat(sep=" ")
            try:
                table_dict, count_dict = BUILD_FUNCTION_DICT[source_str](zip_bytes, period_str)
            except Sec13fError as error:
                raise Sec13fError(f"{source_str} {period_str}: {error}") from None
            for table_str, table_pdf in table_dict.items():
                table_pdf["date"] = table_pdf["available_ts"].str[:10]
                table_pdf["first_seen_ts"], table_pdf["vintage_kind"], table_pdf["ingest_run_id"] = first_seen_str, "rule_based_backfill", run_id_str_in
                count_dict[f"{table_str}_int"] = len(table_pdf)
            if apply_bool_in:
                # THE ZIP AS RECEIVED, THEN THE FILES, THEN THE LOG: A PERIOD WITHOUT A LOG ROW IS UNFINISHED AND IS DONE AGAIN
                download_path_str = f"{path_dict['download_str']}{run_id_str_in}/"
                os.makedirs(download_path_str, exist_ok=True)
                with open(f"{download_path_str}{os.path.basename(link_str)}", "wb") as file:
                    file.write(zip_bytes)
                try:
                    for table_str, table_pdf in table_dict.items():
                        write_csv_verified(table_pdf, get_table_file_str(path_dict, table_str, period_str), get_published_column_str_list(table_str))
                    append_log_rows(path_dict["log_file_str"], LOG_COLUMN_STR_LIST, [{
                        "source": source_str, "period": period_str, "submission_row_count": count_dict.get("submissions_int", ""), "position_row_count": count_dict.get("positions_int", ""),
                        "cusip_row_count": count_dict.get("cusips_int", ""), "dropped_line_count": count_dict["dropped_line_count_int"], "zip_sha256": hashlib.sha256(zip_bytes).hexdigest(),
                        "ingest_run_id": run_id_str_in, "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}])
                except EodhdError as error:
                    # THE SHARED WRITER'S ERROR, UNDER THIS SOURCE'S NAME
                    raise Sec13fError(str(error)) from None
                source_dict["period_left_int"] -= 1
            source_dict["period_fetched_int"] += 1
            source_dict["zip_megabyte_float"] = round(source_dict["zip_megabyte_float"] + len(zip_bytes) / 1e6, 1)
            for name_str, count_int in count_dict.items():
                source_dict["count_dict"][name_str] = source_dict["count_dict"].get(name_str, 0) + count_int
            print(f"   {source_str}: {source_dict['period_fetched_int']} of {len(fetch_str_list)} periods {'published' if apply_bool_in else 'checked'}", flush=True)
    return summary_dict
