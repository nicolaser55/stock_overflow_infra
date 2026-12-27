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
SEC Financial Statement Data Sets: the numbers in annual and quarterly reports as filed, one ZIP a quarter from 2009 Q1 (contract version 7;
the income table: version 8)

Source: sec.gov/data-research/sec-markets-data/financial-statement-data-sets (free; page and field description read on 2026-12-26). SEC builds
the sets from the machine-readable (XBRL) part of each report; filings start on 2009-04-15, the largest companies first, all by 2011.
A ZIP holds tab-delimited UTF-8 files. Two are published here, one CSV per quarter each:
    sub.txt  one row per filing. Kept: 10-K and 10-Q with their variants (10-KT, 10-QT, amendments /A)
    num.txt  one row per number. Kept: the lines of TAG_STR_LIST with SEC's standard labels, whole company only (no segment, no co-registrant)
Everything else stays in the ZIP, which is kept as received. A second set of lines (INCOME_TAG_DICT: operating profit, total costs, profit before tax,
interest, net income, earnings per share) is taken from the kept ZIPs later, by run_income_dict, into files of its own: nothing published changes.

prevrpt is NOT published: SEC sets it when a filing is amended LATER, so it is hindsight. Addresses are left out too.

Clock: usable from 06:00 New York on the calendar day after the later of the filing date and the acceptance day (rule_based_backfill, like the
insider forms). This is when the filing was public on EDGAR, NOT when this quarterly ZIP was: a live strategy needs a faster feed.

Append-only: a quarter is written once and logged (sec_statements_staging/quarter_log.csv); a logged quarter is never downloaded again, so a ZIP
that SEC replaces later is not seen (SEC rebuilt all of them in December 2024 to add the segments column). Output is counts only.
"""

# DEFINE THE PAGE THAT LISTS THE ZIPS, AND A LINK ON IT
SEC_PAGE_PATH_STR = "/data-research/sec-markets-data/financial-statement-data-sets"
ZIP_LINK_RX = re.compile(r"href=[\"'](?:" + re.escape(SEC_HOST_URL_STR) + r")?(/files/[^\"']*?/((?:19|20)\d{2}q[1-4])\.zip)[\"']", re.I)
FIRST_QUARTER_STR = "2009q1"
# DEFINE THE SHARE OF UNREADABLE LINES ABOVE WHICH A QUARTER IS REFUSED (FEWER ARE DROPPED AND COUNTED)
MAX_BAD_LINE_SHARE_FLOAT = 0.001

# DEFINE THE SHARE OF FILINGS THAT MUST HAVE TOTAL ASSETS (IN A QUARTER WITH ENOUGH FILINGS): BELOW IT THE FILES CHANGED AND THE FILTER MISSES THEM
MIN_ASSETS_SHARE_FLOAT, MIN_ASSETS_FILING_INT = 0.5, 100

# DEFINE THE FOLDERS AND THE LOCK
RAW_FOLDER_NAME_STR = "sec_statements"
STAGING_FOLDER_NAME_STR = "sec_statements_staging"
LOCK_STR = "sec_statements"

# DEFINE THE FORMS KEPT
FORM_RX = re.compile(r"10-(?:K|Q)T?(?:/A)?")
# DEFINE THE LINES KEPT, BY WHAT THEY MEASURE. COMPANIES USE DIFFERENT LABELS FOR ONE LINE, AND THE STANDARD LABELS CHANGE OVER THE YEARS
LINE_TAG_DICT = {
    "sales": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet",
              "SalesRevenueGoodsNet", "SalesRevenueServicesNet"],
    "cost_of_sales": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices",
                      "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization", "CostOfGoodsSoldExcludingDepreciationDepletionAndAmortization",
                      "CostOfServicesExcludingDepreciationDepletionAndAmortization"],
    "gross_profit": ["GrossProfit"],
    "assets": ["Assets"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfShareOutstandingBasicAndDiluted"],
}
TAG_STR_LIST = [tag_str for tag_list in LINE_TAG_DICT.values() for tag_str in tag_list]
STANDARD_VERSION_STR = "us-gaap/"
# DEFINE THE LINES OF THE INCOME TABLE (VERSION 8), THE SAME WAY
INCOME_TAG_DICT = {
    "operating_profit": ["OperatingIncomeLoss"],
    "total_costs": ["CostsAndExpenses"],
    "regulated_sales": ["RegulatedAndUnregulatedOperatingRevenue"],
    "profit_before_tax": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                          "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
                          "IncomeLossFromContinuingOperationsBeforeIncomeTaxes"],
    "interest": ["InterestExpense", "InterestExpenseNonoperating", "InterestAndDebtExpense", "InterestExpenseDebt"],
    "net_income": ["NetIncomeLossAvailableToCommonStockholdersDiluted", "NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss", "ProfitLoss"],
    "diluted_eps": ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"],
}
# DEFINE THE SHARE OF FILINGS THAT MUST HAVE A NET INCOME (IN A QUARTER WITH ENOUGH FILINGS), AS FOR TOTAL ASSETS
MIN_NET_INCOME_SHARE_FLOAT = 0.5

# DEFINE THE TABLES: file in the ZIP, the columns read (SEC's names) and the columns published
TABLE_SPEC_DICT = {
    "submissions": {"member_str": "sub.txt", "read_str_list": ["adsh", "cik", "name", "sic", "fye", "form", "period", "fy", "fp", "filed", "accepted"],
                    "column_str_list": ["adsh", "cik", "name", "sic", "fye", "form", "period", "fy", "fp", "filed", "accepted"]},
    "numbers": {"member_str": "num.txt", "read_str_list": ["adsh", "tag", "version", "ddate", "qtrs", "uom", "segments", "coreg", "value"],
                "column_str_list": ["adsh", "tag", "version", "ddate", "qtrs", "uom", "value"]},
}
TABLE_SPEC_DICT["income"] = TABLE_SPEC_DICT["numbers"]
NUMBER_KEY_STR_LIST = ["adsh", "tag", "version", "ddate", "qtrs", "uom"]
CLOCK_COLUMN_STR_LIST = ["date", "available_ts"]
RUN_COLUMN_STR_LIST = ["first_seen_ts", "vintage_kind", "ingest_run_id"]
LOG_COLUMN_STR_LIST = ["quarter", "submission_row_count", "number_row_count", "dropped_line_count", "zip_sha256", "ingest_run_id", "logged_utc"]
INCOME_LOG_COLUMN_STR_LIST = ["quarter", "income_row_count", "dropped_line_count", "zip_sha256", "ingest_run_id", "logged_utc"]

# CLASS: A ZIP OR A PUBLISH THAT FAILED (A FAILED REQUEST RAISES THE PARENT, FROM SecGetter)
class SecStatementsError(SecInsiderError):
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
        dict: raw_str, log_file_str, income_log_file_str, download_str (folders end with "/")
    """
    rawzone_path_str = rawzone_path_str_in or config.RAWZONE_PATH_STR
    return {"raw_str": f"{rawzone_path_str}{RAW_FOLDER_NAME_STR}/", "log_file_str": f"{rawzone_path_str}{STAGING_FOLDER_NAME_STR}/quarter_log.csv",
            "income_log_file_str": f"{rawzone_path_str}{STAGING_FOLDER_NAME_STR}/income_log.csv",
            "download_str": f"{rawzone_path_str}_ingest/downloads/{RAW_FOLDER_NAME_STR}/"}

# FUNCTION: GET THE FILE OF A TABLE AND QUARTER
def get_table_file_str(path_dict_in, table_str_in, quarter_str_in):
    return f"{path_dict_in['raw_str']}{table_str_in}/sec_{table_str_in}_{quarter_str_in}.csv"

# FUNCTION: LIST THE QUARTERS ON THE PAGE
def get_quarter_link_dict(page_bytes_in):
    """
    Args:
        page_bytes_in (bytes): The data set page (HTML)

    Returns:
        dict: quarter ("2009q1") -> path of its ZIP, oldest first; raises SecStatementsError when the list has a hole or does not start at 2009 Q1
    """
    link_dict = {}
    for path_str, quarter_str in ZIP_LINK_RX.findall(page_bytes_in.decode("utf-8", errors="replace")):
        if link_dict.setdefault(quarter_str.lower(), path_str) != path_str:
            raise SecStatementsError("The SEC page links two different ZIPs for one quarter; nothing downloaded.")
    link_dict = dict(sorted(link_dict.items()))
    if not link_dict:
        raise SecStatementsError("The SEC page links no quarterly ZIP: its layout changed. Nothing downloaded.")
    expected_str_list = [f"{period.year}q{period.quarter}" for period in pd.period_range(FIRST_QUARTER_STR, max(link_dict), freq="Q")]
    if list(link_dict) != expected_str_list:
        raise SecStatementsError(f"The SEC page lists {len(link_dict)} quarters where {len(expected_str_list)} are expected; nothing downloaded.")
    return link_dict

# FUNCTION: READ ONE TAB-DELIMITED FILE AS TEXT, KEEPING ONLY SOME ROWS
def get_table_tuple(archive_in, member_name_str_in, table_str_in, keep_function_in):
    """
    Args:
        archive_in (zipfile.ZipFile): The quarter's ZIP
        member_name_str_in (str): The file in it
        table_str_in (str): Key of TABLE_SPEC_DICT
        keep_function_in (callable): (dict column -> text of one line) -> bool

    Returns:
        tuple: (pd.DataFrame with read_str_list, every value text; count of lines dropped because their number of fields is not the header's).
               An empty table is allowed (the first quarter is before the rule started). Raises SecStatementsError for a missing column or too many bad lines
    """
    spec_dict = TABLE_SPEC_DICT[table_str_in]
    row_list, line_int, dropped_int = [], 0, 0
    try:
        # LINE BY LINE: num.txt HAS MILLIONS OF LINES. SPLIT BY HAND, ONLY AT \n: SEC'S FILES HAVE NO QUOTING RULE
        with archive_in.open(member_name_str_in) as binary_file, io.TextIOWrapper(binary_file, encoding="utf-8-sig", newline="\n") as file:
            header_str_list = [name_str.strip().lower() for name_str in file.readline().rstrip("\r\n").split("\t")]
            missing_str_list = [name_str for name_str in spec_dict["read_str_list"] if name_str not in header_str_list]
            if missing_str_list:
                raise SecStatementsError(f"{spec_dict['member_str']} lacks the columns {missing_str_list}.")
            position_dict = {name_str: header_str_list.index(name_str) for name_str in spec_dict["read_str_list"]}
            for line_str in file:
                line_str = line_str.rstrip("\r\n")
                if not line_str:
                    continue
                line_int += 1
                field_str_list = line_str.split("\t")
                if len(field_str_list) != len(header_str_list):
                    dropped_int += 1
                    continue
                row_dict = {name_str: field_str_list[position_int].strip() for name_str, position_int in position_dict.items()}
                if keep_function_in(row_dict):
                    row_list.append(tuple(row_dict.values()))
    except UnicodeDecodeError:
        raise SecStatementsError(f"{spec_dict['member_str']} is not UTF-8.") from None
    if dropped_int > MAX_BAD_LINE_SHARE_FLOAT * line_int:
        raise SecStatementsError(f"{spec_dict['member_str']}: {dropped_int} of {line_int} lines have another number of fields than the header.")
    return pd.DataFrame(row_list, columns=spec_dict["read_str_list"], dtype=object), dropped_int

# FUNCTION: BUILD THE PUBLISHED ROWS OF ONE QUARTER
def get_quarter_tuple(zip_bytes_in, quarter_str_in, run_id_str_in, first_seen_ny_ts_in):
    """
    Args:
        zip_bytes_in (bytes): The quarter's ZIP
        quarter_str_in (str): e.g. "2009q3"
        run_id_str_in (str): Run id
        first_seen_ny_ts_in (pd.Timestamp): When the ZIP was received (New York)

    Returns:
        tuple: (dict table name -> pd.DataFrame with the contract's columns, dict of counts). Raises SecStatementsError on a blocking check
    """
    tag_str_set = set(TAG_STR_LIST)
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes_in)) as archive:
            member_dict = {os.path.basename(name_str).lower(): name_str for name_str in archive.namelist()}
            name_dict = {table_str: member_dict[spec_dict["member_str"]] for table_str, spec_dict in TABLE_SPEC_DICT.items()}
            submission_pdf, submission_dropped_int = get_table_tuple(archive, name_dict["submissions"], "submissions",
                                                                    lambda row_dict: FORM_RX.fullmatch(row_dict["form"]) is not None)
            filing_str_set = set(submission_pdf["adsh"])
            number_pdf, number_dropped_int = get_table_tuple(archive, name_dict["numbers"], "numbers", lambda row_dict: (
                row_dict["tag"] in tag_str_set and row_dict["version"].startswith(STANDARD_VERSION_STR) and not row_dict["segments"] and not row_dict["coreg"]
                and row_dict["adsh"] in filing_str_set))
    except (zipfile.BadZipFile, KeyError) as error:
        raise SecStatementsError(f"The answer is not a ZIP with the expected files ({type(error).__name__}).") from None
    if submission_pdf["adsh"].duplicated().any():
        raise SecStatementsError("sub.txt: a filing is there twice.")
    # EVERY FILING NEEDS ITS DAY, AND THE DAY MUST FIT THE QUARTER (THE LAST EVENING OF A QUARTER IS IN THE NEXT ZIP: A WEEK OF SLACK)
    filed_series = pd.to_datetime(submission_pdf["filed"], format="%Y%m%d", errors="coerce")
    period = pd.Period(quarter_str_in, freq="Q")
    if not filed_series.between(period.start_time - pd.Timedelta(days=7), period.end_time).all():
        raise SecStatementsError("sub.txt: a filing date is missing or outside the quarter of its ZIP.")
    # THE CLOCK STARTS FROM THE LATER OF THE FILING DATE AND THE ACCEPTANCE DAY; WITHOUT A READABLE ACCEPTANCE TIME, FROM THE FILING DATE (COUNTED)
    accepted_series = pd.to_datetime(submission_pdf["accepted"].str[:10], format="%Y-%m-%d", errors="coerce")
    public_day_series = filed_series.where(accepted_series.isna() | (accepted_series <= filed_series), accepted_series).dt.strftime("%Y-%m-%d")
    public_day_series.index = submission_pdf["adsh"]
    day_series = pd.Series(sorted(public_day_series.unique()), dtype=object)
    clock_dict = dict(zip(day_series, get_clock_series(day_series, config.SESSION_DOWNLOADABLE_TIME_STR, 1))) if len(day_series) else {}
    # THE SAME NUMBER TWICE IS DROPPED; TWO VALUES FOR ONE LINE ARE BOTH KEPT, AS FILED, AND COUNTED: THE READER CHOOSES
    unique_number_pdf = number_pdf.drop_duplicates([*NUMBER_KEY_STR_LIST, "value"])
    count_dict = {"dropped_line_count_int": submission_dropped_int + number_dropped_int, "number_repeated_int": len(number_pdf) - len(unique_number_pdf),
                  "number_conflicting_int": int(unique_number_pdf.duplicated(NUMBER_KEY_STR_LIST, keep=False).sum()),
                  "number_empty_int": int((unique_number_pdf["value"] == "").sum()), "unreadable_acceptance_int": int(accepted_series.isna().sum()),
                  "accepted_after_filing_date_int": int((accepted_series > filed_series).sum()),
                  "amendment_int": int(submission_pdf["form"].str.endswith("/A").sum())}
    for line_str, tag_list in LINE_TAG_DICT.items():
        count_dict[f"filing_with_{line_str}_int"] = unique_number_pdf.loc[unique_number_pdf["tag"].isin(tag_list), "adsh"].nunique()
    if len(submission_pdf) >= MIN_ASSETS_FILING_INT and count_dict["filing_with_assets_int"] < MIN_ASSETS_SHARE_FLOAT * len(submission_pdf):
        raise SecStatementsError(f"num.txt: only {count_dict['filing_with_assets_int']} of {len(submission_pdf)} filings have total assets: the format changed.")
    table_dict = {}
    for table_str, table_pdf, key_str_list in (("submissions", submission_pdf, ["adsh"]), ("numbers", unique_number_pdf, NUMBER_KEY_STR_LIST)):
        table_pdf = table_pdf.copy()
        table_pdf["available_ts"] = table_pdf["adsh"].map(public_day_series).map(clock_dict)
        table_pdf["date"] = table_pdf["available_ts"].astype(object).str[:10] if len(table_pdf) else ""
        table_pdf["first_seen_ts"], table_pdf["vintage_kind"], table_pdf["ingest_run_id"] = first_seen_ny_ts_in.isoformat(sep=" "), "rule_based_backfill", run_id_str_in
        table_dict[table_str] = table_pdf.sort_values(["date", *key_str_list], kind="stable")[get_published_column_str_list(table_str)].reset_index(drop=True)
        count_dict[f"{table_str}_int"] = len(table_pdf)
    return table_dict, count_dict

# FUNCTION: DOWNLOAD THE QUARTERS NOT PUBLISHED YET
def run_dict(run_id_str_in, apply_bool_in, getter_in=None, rawzone_path_str_in=None, now_function_in=None, max_quarters_int_in=None, summary_dict_in=None):
    """
    Args:
        run_id_str_in (str): Run id
        apply_bool_in (bool): False = dry run: the page, the oldest and the newest missing quarter are fetched and checked, nothing is written
        getter_in (callable | None): (path) -> bytes; None = the real site (tests pass a fake)
        rawzone_path_str_in (str | None): store01_rawzone/ (tests)
        now_function_in (callable | None): () -> New York pd.Timestamp (tests)
        max_quarters_int_in (int | None): Fetch at most this many quarters (with apply_bool_in)
        summary_dict_in (dict | None): Filled as the run goes on, so a stopped run keeps its counts

    Returns:
        dict: Summary (counts only)
    """
    summary_dict = {} if summary_dict_in is None else summary_dict_in
    getter, now_function = getter_in or SecGetter(), now_function_in or sessions.get_ny_now_ts
    path_dict = get_path_dict(rawzone_path_str_in)
    link_dict = get_quarter_link_dict(getter(SEC_PAGE_PATH_STR))
    done_str_set = set(read_text_csv_pdf(path_dict["log_file_str"], LOG_COLUMN_STR_LIST, SecStatementsError)["quarter"])
    todo_str_list = [quarter_str for quarter_str in link_dict if quarter_str not in done_str_set]
    # THE OLDEST ZIP IS NEARLY EMPTY, SO A DRY RUN LOOKS AT THE NEWEST ONE TOO
    fetch_str_list = todo_str_list[:max_quarters_int_in] if apply_bool_in else list(dict.fromkeys([*todo_str_list[:1], *todo_str_list[-1:]]))
    summary_dict.update({"quarter_listed_int": len(link_dict), "quarter_published_before_int": len(done_str_set), "quarter_fetched_int": 0,
                         "quarter_left_int": len(todo_str_list), "zip_megabyte_int": 0, "count_dict": {}})
    zip_byte_int = 0
    for quarter_str in fetch_str_list:
        zip_bytes = getter(link_dict[quarter_str])
        table_dict, count_dict = get_quarter_tuple(zip_bytes, quarter_str, run_id_str_in, now_function())
        if apply_bool_in:
            # THE ZIP AS RECEIVED, THEN THE TWO FILES, THEN THE LOG: A QUARTER WITHOUT A LOG ROW IS UNFINISHED AND IS DONE AGAIN
            download_path_str = f"{path_dict['download_str']}{run_id_str_in}/"
            os.makedirs(download_path_str, exist_ok=True)
            with open(f"{download_path_str}{quarter_str}.zip", "wb") as file:
                file.write(zip_bytes)
            try:
                for table_str, table_pdf in table_dict.items():
                    write_csv_verified(table_pdf, get_table_file_str(path_dict, table_str, quarter_str), get_published_column_str_list(table_str))
                append_log_rows(path_dict["log_file_str"], LOG_COLUMN_STR_LIST, [{
                    "quarter": quarter_str, "submission_row_count": count_dict["submissions_int"], "number_row_count": count_dict["numbers_int"],
                    "dropped_line_count": count_dict["dropped_line_count_int"], "zip_sha256": hashlib.sha256(zip_bytes).hexdigest(),
                    "ingest_run_id": run_id_str_in, "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}])
            except EodhdError as error:
                # THE SHARED WRITER'S ERROR, UNDER THIS SOURCE'S NAME
                raise SecStatementsError(str(error)) from None
            summary_dict["quarter_left_int"] -= 1
        zip_byte_int += len(zip_bytes)
        summary_dict["quarter_fetched_int"] += 1
        summary_dict["zip_megabyte_int"] = round(zip_byte_int / 1e6)
        for name_str, count_int in count_dict.items():
            summary_dict["count_dict"][name_str] = summary_dict["count_dict"].get(name_str, 0) + count_int
        print(f"   {summary_dict['quarter_fetched_int']} of {len(fetch_str_list)} quarters {'published' if apply_bool_in else 'checked'}", flush=True)
    return summary_dict

# FUNCTION: BUILD THE INCOME TABLE OF ONE QUARTER FROM ITS KEPT ZIP
def get_income_tuple(zip_bytes_in, submission_pdf_in, run_id_str_in):
    """
    Args:
        zip_bytes_in (bytes): The quarter's ZIP as received
        submission_pdf_in (pd.DataFrame): The quarter's published submissions (the filings and their clock)
        run_id_str_in (str): Run id

    Returns:
        tuple: (pd.DataFrame with the contract's columns, dict of counts). Raises SecStatementsError on a blocking check
    """
    tag_str_set = {tag_str for tag_list in INCOME_TAG_DICT.values() for tag_str in tag_list}
    clock_pdf = submission_pdf_in.set_index("adsh")[[*CLOCK_COLUMN_STR_LIST, "first_seen_ts"]]
    filing_str_set = set(clock_pdf.index)
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes_in)) as archive:
            member_dict = {os.path.basename(name_str).lower(): name_str for name_str in archive.namelist()}
            income_pdf, dropped_int = get_table_tuple(archive, member_dict[TABLE_SPEC_DICT["income"]["member_str"]], "income", lambda row_dict: (
                row_dict["tag"] in tag_str_set and row_dict["version"].startswith(STANDARD_VERSION_STR) and not row_dict["segments"] and not row_dict["coreg"]
                and row_dict["adsh"] in filing_str_set))
    except (zipfile.BadZipFile, KeyError) as error:
        raise SecStatementsError(f"The kept ZIP does not hold the expected files ({type(error).__name__}).") from None
    # AS FOR THE OTHER NUMBERS: AN EXACT REPEAT IS DROPPED, TWO VALUES FOR ONE LINE ARE BOTH KEPT AND COUNTED
    unique_pdf = income_pdf.drop_duplicates([*NUMBER_KEY_STR_LIST, "value"]).copy()
    count_dict = {"dropped_line_count_int": dropped_int, "number_repeated_int": len(income_pdf) - len(unique_pdf),
                  "number_conflicting_int": int(unique_pdf.duplicated(NUMBER_KEY_STR_LIST, keep=False).sum()), "number_empty_int": int((unique_pdf["value"] == "").sum())}
    for line_str, tag_list in INCOME_TAG_DICT.items():
        count_dict[f"filing_with_{line_str}_int"] = unique_pdf.loc[unique_pdf["tag"].isin(tag_list), "adsh"].nunique()
    if len(clock_pdf) >= MIN_ASSETS_FILING_INT and count_dict["filing_with_net_income_int"] < MIN_NET_INCOME_SHARE_FLOAT * len(clock_pdf):
        raise SecStatementsError(f"num.txt: only {count_dict['filing_with_net_income_int']} of {len(clock_pdf)} filings have a net income: the filter does not fit the file.")
    for column_str in clock_pdf.columns:
        unique_pdf[column_str] = unique_pdf["adsh"].map(clock_pdf[column_str])
    unique_pdf["vintage_kind"], unique_pdf["ingest_run_id"] = "rule_based_backfill", run_id_str_in
    count_dict["submissions_int"], count_dict["income_int"] = len(clock_pdf), len(unique_pdf)
    return unique_pdf.sort_values(["date", *NUMBER_KEY_STR_LIST], kind="stable")[get_published_column_str_list("income")].reset_index(drop=True), count_dict

# FUNCTION: ADD THE INCOME TABLE FOR EVERY PUBLISHED QUARTER THAT LACKS IT (NO NETWORK: THE ZIPS ARE KEPT)
def run_income_dict(run_id_str_in, apply_bool_in, rawzone_path_str_in=None, summary_dict_in=None):
    """
    Args:
        run_id_str_in (str): Run id
        apply_bool_in (bool): False = dry run: the oldest and the newest quarter without the table are read and checked, nothing is written
        rawzone_path_str_in (str | None): store01_rawzone/ (tests)
        summary_dict_in (dict | None): Filled as the run goes on, so a stopped run keeps its counts

    Returns:
        dict: Summary (counts only)
    """
    summary_dict = {} if summary_dict_in is None else summary_dict_in
    path_dict = get_path_dict(rawzone_path_str_in)
    log_pdf = read_text_csv_pdf(path_dict["log_file_str"], LOG_COLUMN_STR_LIST, SecStatementsError).sort_values("quarter")
    if log_pdf.empty:
        raise SecStatementsError("No quarter is published yet: run download_sec_statements.py --apply first.")
    done_str_set = set(read_text_csv_pdf(path_dict["income_log_file_str"], INCOME_LOG_COLUMN_STR_LIST, SecStatementsError)["quarter"])
    todo_dict_list = log_pdf[~log_pdf["quarter"].isin(done_str_set)].to_dict("records")
    fetch_dict_list = todo_dict_list if apply_bool_in or len(todo_dict_list) < 3 else [todo_dict_list[0], todo_dict_list[-1]]
    summary_dict.update({"quarter_published_int": len(log_pdf), "quarter_done_before_int": len(done_str_set), "quarter_read_int": 0, "quarter_left_int": len(todo_dict_list), "count_dict": {}})
    for log_dict in fetch_dict_list:
        quarter_str = log_dict["quarter"]
        zip_file_str = f"{path_dict['download_str']}{log_dict['ingest_run_id']}/{quarter_str}.zip"
        if not os.path.exists(zip_file_str):
            raise SecStatementsError(f"The kept ZIP of {quarter_str} is not where the log says.")
        with open(zip_file_str, "rb") as file:
            zip_bytes = file.read()
        # THE SAME FILE THE OTHER TABLES CAME FROM, OR NOTHING
        if hashlib.sha256(zip_bytes).hexdigest() != log_dict["zip_sha256"]:
            raise SecStatementsError(f"The kept ZIP of {quarter_str} is not the one in the log (SHA-256 differs).")
        submission_pdf = read_text_csv_pdf(get_table_file_str(path_dict, "submissions", quarter_str), get_published_column_str_list("submissions"), SecStatementsError)
        if str(len(submission_pdf)) != log_dict["submission_row_count"]:
            raise SecStatementsError(f"The published submissions of {quarter_str} do not have the number of rows in the log.")
        income_pdf, count_dict = get_income_tuple(zip_bytes, submission_pdf, run_id_str_in)
        if apply_bool_in:
            try:
                write_csv_verified(income_pdf, get_table_file_str(path_dict, "income", quarter_str), get_published_column_str_list("income"))
                append_log_rows(path_dict["income_log_file_str"], INCOME_LOG_COLUMN_STR_LIST, [{
                    "quarter": quarter_str, "income_row_count": count_dict["income_int"], "dropped_line_count": count_dict["dropped_line_count_int"],
                    "zip_sha256": log_dict["zip_sha256"], "ingest_run_id": run_id_str_in, "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}])
            except EodhdError as error:
                raise SecStatementsError(str(error)) from None
            summary_dict["quarter_left_int"] -= 1
        summary_dict["quarter_read_int"] += 1
        for name_str, count_int in count_dict.items():
            summary_dict["count_dict"][name_str] = summary_dict["count_dict"].get(name_str, 0) + count_int
        print(f"   {summary_dict['quarter_read_int']} of {len(fetch_dict_list)} quarters {'published' if apply_bool_in else 'checked'}", flush=True)
    return summary_dict
