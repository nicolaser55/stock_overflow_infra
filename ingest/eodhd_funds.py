from datetime import datetime, timezone
# IMPORT THE SESSIONS AND THE EODHD REQUESTS, CHECKS AND ROW BUILDERS (THE SAME CLOCKS AND COLUMNS AS THE US STOCKS)
from ingest import config, eodhd, sessions

"""
EODHD US Funds: the daily bars, splits and dividends of a few named US-listed funds (contract version 9)

eodhd_us/ holds common stocks only. This module fetches the whole history of the exchange-traded funds named on the command line, three
requests a fund, by hand. Rows, columns and clocks are those of an eodhd_us/ backfill (ingest/eodhd.py): bars rule_based_backfill, splits and
dividends first_seen.

A fund is fetched once: its three files are written, then it is logged, and a later run refuses to fetch it again. A run that stops between
the two loses nothing: the files are written again from the same kind of answer. There is no daily follow-up.

find_index_list() looks up index names in EODHD's list. It fetches no values and writes nothing.
"""

# DEFINE THE FOLDERS
RAW_FOLDER_NAME_STR = "eodhd_funds"
STAGING_FOLDER_NAME_STR = "eodhd_funds_staging"
LOCK_STR = "eodhd_funds"
# DEFINE THE LISTS ASKED FOR
FUND_TYPE_STR = "etf"
INDEX_EXCHANGE_STR = "INDX"
# DEFINE THE LOG COLUMNS (STAGING)
FUND_LOG_COLUMN_STR_LIST = ["symbol", "name", "exchange", "type", "currency", "isin", "bar_row_count", "split_row_count", "dividend_row_count",
                            "reported_issue_count", "ingest_run_id", "logged_utc"]

# FUNCTION: GET THE FOLDERS OF THIS SOURCE
def get_path_dict(rawzone_path_str_in=None):
    """
    Args:
        rawzone_path_str_in (str | None): store01_rawzone/ (default: config.RAWZONE_PATH_STR)

    Returns:
        dict: bars_str, splits_str, dividends_str, download_str (folders ending with "/"), fund_log_str
    """
    rawzone_path_str = rawzone_path_str_in or config.RAWZONE_PATH_STR
    raw_str = f"{rawzone_path_str}{RAW_FOLDER_NAME_STR}/"
    return {"bars_str": f"{raw_str}bars/", "splits_str": f"{raw_str}splits/", "dividends_str": f"{raw_str}dividends/",
            "fund_log_str": f"{rawzone_path_str}{STAGING_FOLDER_NAME_STR}/fund_log.csv",
            "download_str": f"{rawzone_path_str}_ingest/downloads/{RAW_FOLDER_NAME_STR}/"}

# FUNCTION: FIND INDEX NAMES IN EODHD'S LIST (NO VALUES)
def find_index_list(word_str_in, getter_in=None):
    """
    Args:
        word_str_in (str): Text the name must hold (any letter case)
        getter_in (callable | None): (endpoint, query) -> (status, bytes); None = the real API

    Returns:
        list[tuple]: (code, name) of every match
    """
    status_int, item_list, _ = eodhd.get_json(getter_in or eodhd.EodhdGetter(), f"exchange-symbol-list/{INDEX_EXCHANGE_STR}", {})
    if status_int != 200 or not isinstance(item_list, list) or not item_list:
        raise eodhd.EodhdError(f"EODHD's index list answered HTTP {status_int} with no entries.")
    return sorted((eodhd.get_text_str(item_dict.get("Code")), eodhd.get_text_str(item_dict.get("Name"))) for item_dict in item_list
                  if word_str_in.lower() in eodhd.get_text_str(item_dict.get("Name")).lower())

# FUNCTION: FETCH, CHECK AND PUBLISH THE FUNDS
def run_dict(symbol_str_list_in, run_id_str_in, apply_bool_in, getter_in=None, rawzone_path_str_in=None, now_function_in=None):
    """
    Args:
        symbol_str_list_in (list[str]): EODHD codes without ".US"
        run_id_str_in (str): Run id
        apply_bool_in (bool): False = everything is fetched and checked, nothing written
        getter_in, rawzone_path_str_in, now_function_in: as in eodhd.EodhdRun (tests)

    Returns:
        dict: {symbol: counts}; raises EodhdError at the first problem (funds already logged stay published)
    """
    getter, now_function = getter_in or eodhd.EodhdGetter(), now_function_in or sessions.get_ny_now_ts
    path_dict = get_path_dict(rawzone_path_str_in)
    done_str_set = set(eodhd.read_text_csv_pdf(path_dict["fund_log_str"], FUND_LOG_COLUMN_STR_LIST)["symbol"])
    todo_str_list = [symbol_str for symbol_str in dict.fromkeys(symbol_str_list_in) if symbol_str not in done_str_set]
    if not todo_str_list:
        return {}
    # EVERY CODE MUST BE A LISTED FUND
    status_int, item_list, list_bytes = eodhd.get_json(getter, f"exchange-symbol-list/{eodhd.EXCHANGE_STR}", {"type": FUND_TYPE_STR})
    if status_int != 200 or not isinstance(item_list, list):
        raise eodhd.EodhdError(f"EODHD's fund list answered HTTP {status_int} without a list.")
    fund_dict = {item_dict.get("Code"): item_dict for item_dict in item_list}
    unknown_str_list = [symbol_str for symbol_str in todo_str_list if symbol_str not in fund_dict]
    if unknown_str_list:
        raise eodhd.EodhdError(f"Not in EODHD's list of US funds: {', '.join(unknown_str_list)}. Nothing fetched.")
    sha_line_list, summary_dict = [], {}
    download_path_str = f"{path_dict['download_str']}{run_id_str_in}/"
    # KEEP AN ANSWER AS RECEIVED (APPLY ONLY); THE CHECKSUM LIST IS WRITTEN AFTER EACH ONE, SO A STOPPED RUN HAS IT TOO
    def keep(body_bytes_in, name_str_in):
        if apply_bool_in and body_bytes_in:
            sha_line_list.append(eodhd.save_download_str(body_bytes_in, download_path_str, name_str_in))
            with open(f"{download_path_str}SHA256SUMS.txt", "w", encoding="utf-8", newline="\n") as file:
                file.write("\n".join(sha_line_list) + "\n")
    keep(list_bytes, "fund_list")
    for symbol_str in todo_str_list:
        file_name_str = eodhd.get_backfill_file_name_str(symbol_str)
        answer_dict = {}
        for kind_str, endpoint_str, query_dict in (("bars", "eod", {"from": eodhd.HISTORY_FROM_STR}), ("splits", "splits", {}), ("dividends", "div", {})):
            status_int, answer_list, body_bytes = eodhd.get_json(getter, f"{endpoint_str}/{symbol_str}.{eodhd.EXCHANGE_STR}", query_dict)
            # A MISSING SPLIT OR DIVIDEND ANSWER MUST NOT PASS FOR "NONE"
            if status_int != 200 or not isinstance(answer_list, list):
                raise eodhd.EodhdError(f"{symbol_str}: EODHD's {kind_str} answered HTTP {status_int} without a list.")
            keep(body_bytes, f"{symbol_str}_{kind_str}")
            answer_dict[kind_str] = answer_list
        now_ny_ts = now_function()
        # BARS UP TO THE LAST SETTLED SESSION
        last_session_str = str(sessions.get_last_closed_session_date(now_ny_ts))
        bar_pdf = eodhd.get_bar_pdf(answer_dict["bars"], symbol_str)
        bar_pdf = bar_pdf[bar_pdf["session_date"] <= last_session_str]
        if bar_pdf.empty:
            raise eodhd.EodhdError(f"{symbol_str}: no settled bar in EODHD's answer.")
        session_str_set = {str(date_value) for date_value in sessions.get_session_pdf(eodhd.HISTORY_FROM_STR, last_session_str)["date"]}
        issue_dict = eodhd.get_bar_issue_dict(bar_pdf, session_str_set)
        blocking_str_list = [name_str for name_str, count_int in issue_dict.items() if name_str.startswith("blocking") and count_int]
        if blocking_str_list:
            raise eodhd.EodhdError(f"{symbol_str}: the bars fail a blocking check: {blocking_str_list}.")
        # SESSIONS WITHOUT A BAR BETWEEN THE FUND'S FIRST AND LAST BAR (COUNTED; THE RESEARCH JUDGES THEM)
        first_str, last_str = bar_pdf["session_date"].min(), bar_pdf["session_date"].max()
        issue_dict["reported_missing_session"] = len({date_str for date_str in session_str_set if first_str <= date_str <= last_str} - set(bar_pdf["session_date"]))
        frame_dict = {"bars": (eodhd.get_published_bar_pdf(bar_pdf, "rule_based_backfill", run_id_str_in, now_ny_ts), eodhd.BAR_COLUMN_STR_LIST)}
        for kind_str, builder, column_str_list in (("splits", eodhd.get_split_pdf, eodhd.SPLIT_COLUMN_STR_LIST),
                                                   ("dividends", eodhd.get_dividend_pdf, eodhd.DIVIDEND_COLUMN_STR_LIST)):
            empty_pdf = eodhd.read_text_csv_pdf("", column_str_list)
            add_pdf, dropped_int = eodhd.get_action_add_pdf(builder(answer_dict[kind_str], symbol_str), empty_pdf, kind_str, run_id_str_in, now_ny_ts)
            if dropped_int:
                raise eodhd.EodhdError(f"{symbol_str}: {dropped_int} {kind_str} rows have no readable date or amount.")
            frame_dict[kind_str] = (add_pdf, column_str_list)
        summary_dict[symbol_str] = {f"{kind_str}_row_count_int": len(row_pdf) for kind_str, (row_pdf, _) in frame_dict.items()}
        summary_dict[symbol_str]["reported_issue_dict"] = {name_str: count_int for name_str, count_int in issue_dict.items() if count_int}
        if apply_bool_in:
            for kind_str, (row_pdf, column_str_list) in frame_dict.items():
                eodhd.write_csv_verified(row_pdf, f"{path_dict[f'{kind_str}_str']}{file_name_str.replace('bars', kind_str, 1)}", column_str_list)
            fund_item_dict = fund_dict[symbol_str]
            eodhd.append_log_rows(path_dict["fund_log_str"], FUND_LOG_COLUMN_STR_LIST, [{
                "symbol": symbol_str, **{column_str: eodhd.get_text_str(fund_item_dict.get(column_str.capitalize())) for column_str in ("name", "exchange", "type", "currency", "isin")},
                **{f"{kind_str[:-1]}_row_count": len(row_pdf) for kind_str, (row_pdf, _) in frame_dict.items()},
                "reported_issue_count": sum(issue_dict.values()), "ingest_run_id": run_id_str_in,
                "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}])
    return summary_dict
