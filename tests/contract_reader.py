import os
import pandas as pd

"""
Contract Reader (tests only)

A copy of how stock_overflow_workspace reads the SPY raw folder (so.core.raw_data._read_raw_ohlcv_pdf, read on 2026-11-08 at
workspace commit ed489c1), written out here so the tests of this repository do not import the research package:

    - every *.csv file directly in the folder is read (no sub-folders, whatever the layout: year, month or day files);
    - the frames are concatenated, repeated column names dropped;
    - "timestamp" is parsed as UTC and converted to New York time; "date" is the New York date of the timestamp.

If the research reader changes, docs/DATA_CONTRACT.md and this file change together.
"""

# FUNCTION: READ A RAW FOLDER THE WAY THE RESEARCH DOES
def read_raw_folder_like_research_pdf(raw_path_str_in):
    """
    Args:
        raw_path_str_in (str): Raw folder ending with "/"

    Returns:
        pd.DataFrame: Every row of every CSV, timestamp in New York time, date
    """
    # COLLECT THE CSV FILES DIRECTLY IN THE FOLDER
    file_path_list = sorted(f"{raw_path_str_in}{entry.name}" for entry in os.scandir(raw_path_str_in) if entry.is_file() and entry.name.lower().endswith(".csv"))
    # READ AND CONCATENATE THEM
    raw_pdf = pd.concat([pd.read_csv(file_path_str) for file_path_str in file_path_list], axis=0).reset_index(drop=True)
    raw_pdf = raw_pdf.loc[:, ~raw_pdf.columns.duplicated()].reset_index(drop=True)
    # CONVERT THE TIMESTAMPS AND ADD THE SESSION DATE
    raw_pdf["timestamp"] = pd.to_datetime(raw_pdf["timestamp"], utc=True).dt.tz_convert("America/New_York")
    raw_pdf["date"] = raw_pdf["timestamp"].dt.date
    # RETURN THE FRAME
    return raw_pdf

# FUNCTION: READ ONE SEC TABLE (ONE CSV PER QUARTER) THE WAY THE v2 RESEARCH DOES (sec_insider/ VERSION 6, sec_statements/ VERSION 7, income VERSION 8)
def read_sec_table_like_research_pdf(raw_path_str_in, table_str_in):
    """
    Args:
        raw_path_str_in (str): The sec_insider/, sec_statements/ or sec_13f/ folder ending with "/"
        table_str_in (str): "submissions", "owners" or "transactions"; "submissions", "numbers" or "income"; "submissions", "positions" or "cusips"

    Returns:
        pd.DataFrame: Every row of every quarter's file, oldest quarter first, every value text
    """
    folder_path_str = f"{raw_path_str_in}{table_str_in}/"
    entry_list = sorted((entry for entry in os.scandir(folder_path_str) if entry.is_file() and entry.name.endswith(".csv")), key=lambda entry: entry.name)
    return pd.concat([pd.read_csv(entry.path, dtype=str, keep_default_na=False) for entry in entry_list], ignore_index=True)

# FUNCTION: READ THE EODHD BARS THE WAY THE v2 RESEARCH WILL (CONTRACT VERSION 5)
def read_eodhd_bars_like_research_pdf(raw_path_str_in):
    """
    The reference reader for eodhd_us/bars_backfill/ and eodhd_us/bars_daily/ (docs/DATA_CONTRACT.md, version 5): every *.csv directly in
    each folder, every value text; one row per (symbol, session_date) across both folders.

    Args:
        raw_path_str_in (str): The eodhd_us/ folder ending with "/"

    Returns:
        pd.DataFrame: Every bar, sorted by symbol and session
    """
    frame_list = []
    for folder_str in ("bars_backfill/", "bars_daily/"):
        folder_path_str = f"{raw_path_str_in}{folder_str}"
        if not os.path.isdir(folder_path_str):
            continue
        for entry in sorted(os.scandir(folder_path_str), key=lambda entry: entry.name):
            if entry.is_file() and entry.name.endswith(".csv"):
                frame_list.append(pd.read_csv(entry.path, dtype=str, keep_default_na=False))
    bar_pdf = pd.concat(frame_list, ignore_index=True) if frame_list else pd.DataFrame()
    assert bar_pdf.empty or not bar_pdf.duplicated(["symbol", "session_date"]).any(), "a session is in two bar files"
    return bar_pdf.sort_values(["symbol", "session_date"]).reset_index(drop=True) if not bar_pdf.empty else bar_pdf

# FUNCTION: READ THE EODHD FUNDS THE WAY THE v2 RESEARCH WILL (CONTRACT VERSION 9)
def read_eodhd_funds_like_research_pdf(raw_path_str_in, table_str_in):
    """
    Args:
        raw_path_str_in (str): The eodhd_funds/ folder ending with "/"
        table_str_in (str): "bars", "splits" or "dividends"

    Returns:
        pd.DataFrame: Every row of every fund's file, funds in alphabetical order, every value text
    """
    entry_list = sorted((entry for entry in os.scandir(f"{raw_path_str_in}{table_str_in}/") if entry.is_file() and entry.name.endswith(".csv")), key=lambda entry: entry.name)
    return pd.concat([pd.read_csv(entry.path, dtype=str, keep_default_na=False) for entry in entry_list], ignore_index=True)

# FUNCTION: READ A NEWS FOLDER THE WAY THE RESEARCH WILL (CONTRACT VERSION 4; THE RESEARCH DOES NOT READ NEWS YET)
def read_news_folder_like_research_pdf(folder_path_str_in):
    """
    The reference reader for ibkr_news/headlines/ and ibkr_news/bodies/ (docs/DATA_CONTRACT.md, version 4):

        - every *.jsonl file directly in the folder (no sub-folders), each line one JSON object, UTF-8;
        - every value is text as stored (no type conversion): timestamps stay "YYYY-MM-DD HH:MM:SS-05:00" text, article ids stay text.

    Args:
        folder_path_str_in (str): Folder ending with "/"

    Returns:
        pd.DataFrame: Every row of every file, in file then line order
    """
    import json
    # COLLECT THE FILES DIRECTLY IN THE FOLDER
    file_path_list = sorted(f"{folder_path_str_in}{entry.name}" for entry in os.scandir(folder_path_str_in) if entry.is_file() and entry.name.endswith(".jsonl"))
    # READ EVERY LINE
    row_list = []
    for file_path_str in file_path_list:
        with open(file_path_str, encoding="utf-8") as file:
            row_list += [json.loads(line_str) for line_str in file if line_str.strip()]
    # RETURN THE FRAME (TEXT KEPT AS TEXT)
    return pd.DataFrame(row_list, dtype=object)
