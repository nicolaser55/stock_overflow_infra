import os
import sys
import json
import tempfile
import subprocess

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
TEST_ROOT_PATH_STR = tempfile.mkdtemp(prefix="so_eodhd_funds_test_").replace("\\", "/") + "/"
os.makedirs(f"{TEST_ROOT_PATH_STR}store01_rawzone", exist_ok=True)
os.environ["SO_INGEST_TARGET_ROOT"] = TEST_ROOT_PATH_STR
REPO_PATH_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_PATH_STR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
from ingest import config, eodhd, eodhd_funds
from contract_reader import read_eodhd_funds_like_research_pdf

"""
EODHD US Funds (a fake API in EODHD's JSON format; no network, no token)

    python tests/test_eodhd_funds.py
"""

# DEFINE THE FAKE HISTORY (2024-07-04 IS A HOLIDAY; 07-05 HAS NO BAR; 07-10 IS NOT SETTLED AT THE TIME OF THE RUN)
DATE_STR_LIST = ["2024-07-02", "2024-07-03", "2024-07-08", "2024-07-09", "2024-07-10"]

# FUNCTION: A FAKE API; change_dict REPLACES ANSWERS BY ENDPOINT
def get_fake_getter(call_list_in, change_dict_in=None):
    bar_str = "[" + ", ".join(f'{{"date": "{date_str}", "open": 20.50, "high": 20.50, "low": 20.50, "close": 20.50, "adjusted_close": 20.10, "volume": 1000}}' for date_str in DATE_STR_LIST) + "]"
    answer_dict = {"exchange-symbol-list/US": json.dumps([{"Code": code_str, "Name": f"{code_str} Fund", "Exchange": "NYSE ARCA", "Type": "ETF", "Currency": "USD", "Isin": None} for code_str in ("FAA", "FBB")]),
                   "exchange-symbol-list/INDX": json.dumps([{"Code": "IXA", "Name": "Alpha Large Index"}, {"Code": "IXB", "Name": "Beta Index"}]),
                   "eod/FAA.US": bar_str, "splits/FAA.US": '[{"date": "2024-07-08", "split": "2.000000/1.000000"}]',
                   "div/FAA.US": '[{"date": "2024-07-03", "value": 0.25, "unadjustedValue": 0.50, "currency": "USD"}]',
                   "eod/FBB.US": bar_str, "splits/FBB.US": "[]", "div/FBB.US": "[]", **(change_dict_in or {})}
    def getter(endpoint_str_in, query_dict_in):
        call_list_in.append((endpoint_str_in, dict(query_dict_in)))
        answer = answer_dict.get(endpoint_str_in)
        return (404, b"") if answer is None else (200, answer.encode())
    return getter

# FUNCTION: RUN ONCE (2024-07-10 10:00 NEW YORK: THE LAST SETTLED SESSION IS 07-09)
def run_once(symbol_str_list_in, rawzone_str_in, apply_bool_in=True, change_dict_in=None):
    call_list = []
    summary_dict = eodhd_funds.run_dict(symbol_str_list_in, "RUN1", apply_bool_in, get_fake_getter(call_list, change_dict_in), rawzone_str_in,
                                        lambda: pd.Timestamp("2024-07-10 10:00:00", tz=config.NY_TZ_STR))
    return summary_dict, call_list

# FUNCTION: A NEW, EMPTY RAW ZONE
def new_rawzone_str():
    path_str = tempfile.mkdtemp(prefix="so_eodhd_funds_case_").replace("\\", "/") + "/store01_rawzone/"
    os.makedirs(path_str)
    return path_str

# TEST: PUBLISH, CLOCKS, TEXT KEPT, SECOND RUN
def test_publish():
    rawzone_str = new_rawzone_str()
    summary_dict, call_list = run_once(["FAA", "FBB", "FAA"], rawzone_str)
    assert len(call_list) == 7 and call_list[0] == ("exchange-symbol-list/US", {"type": "etf"}), call_list
    assert summary_dict["FAA"] == {"bars_row_count_int": 4, "splits_row_count_int": 1, "dividends_row_count_int": 1, "reported_issue_dict": {"reported_missing_session": 1}}, summary_dict
    bar_pdf = read_eodhd_funds_like_research_pdf(f"{rawzone_str}eodhd_funds/", "bars")
    assert list(bar_pdf.columns) == eodhd.BAR_COLUMN_STR_LIST and len(bar_pdf) == 8 and bar_pdf["session_date"].max() == "2024-07-09"
    assert set(bar_pdf["close"]) == {"20.50"} and bar_pdf["available_ts"][0] == "2024-07-03 06:00:00-04:00", bar_pdf
    dividend_pdf = read_eodhd_funds_like_research_pdf(f"{rawzone_str}eodhd_funds/", "dividends")
    assert list(dividend_pdf["unadjusted_value"]) == ["0.50"] and dividend_pdf["available_ts"][0] == "2024-07-03 09:30:00-04:00", dividend_pdf
    assert list(read_eodhd_funds_like_research_pdf(f"{rawzone_str}eodhd_funds/", "splits")["split"]) == ["2.000000/1.000000"]
    log_pdf = pd.read_csv(f"{rawzone_str}eodhd_funds_staging/fund_log.csv", dtype=str, keep_default_na=False)
    assert list(log_pdf["symbol"]) == ["FAA", "FBB"] and list(log_pdf["name"]) == ["FAA Fund", "FBB Fund"] and list(log_pdf["bar_row_count"]) == ["4", "4"], log_pdf
    with open(f"{rawzone_str}_ingest/downloads/eodhd_funds/RUN1/SHA256SUMS.txt", encoding="utf-8") as file:
        assert len(file.read().splitlines()) == 7
    # A SECOND RUN ASKS FOR NOTHING
    assert run_once(["FAA", "FBB"], rawzone_str) == ({}, [])
    print("✅ publish: settled bars only, clocks, text kept, missing sessions counted, answers kept; a second run asks for nothing")

# TEST: A DRY RUN WRITES NOTHING
def test_dry_run():
    rawzone_str = new_rawzone_str()
    summary_dict, call_list = run_once(["FAA"], rawzone_str, apply_bool_in=False)
    assert len(call_list) == 4 and summary_dict["FAA"]["bars_row_count_int"] == 4 and os.listdir(rawzone_str) == []
    print("✅ dry run: fetched and checked, nothing written")

# TEST: PROBLEMS STOP THE RUN, AND THE FUND IS NOT LOGGED
def test_failures():
    duplicate_str = '[{"date": "2024-07-02", "open": 1, "high": 1, "low": 1, "close": 1, "adjusted_close": 1, "volume": 1}, ' + '{"date": "2024-07-02", "open": 1, "high": 1, "low": 1, "close": 1, "adjusted_close": 1, "volume": 1}]'
    for symbol_str_list, change_dict, text_str in ((["FAA", "STOCK"], {}, "Not in EODHD's list"), (["FAA"], {"div/FAA.US": None}, "dividends answered HTTP 404"),
                                                   (["FAA"], {"eod/FAA.US": duplicate_str}, "blocking"), (["FAA"], {"eod/FAA.US": "[]"}, "no settled bar"),
                                                   (["FAA"], {"splits/FAA.US": '[{"date": "2024-07-08", "split": "odd"}]'}, "no readable date or amount")):
        rawzone_str = new_rawzone_str()
        try:
            run_once(symbol_str_list, rawzone_str, change_dict_in=change_dict)
            raise AssertionError(text_str)
        except eodhd.EodhdError as error:
            assert text_str in str(error), str(error)
        assert not os.path.exists(f"{rawzone_str}eodhd_funds") and not os.path.exists(f"{rawzone_str}eodhd_funds_staging")
    print("✅ failures: an unknown fund, a missing answer, double sessions, no bars and an unreadable split stop the run; nothing published")

# TEST: THE INDEX SEARCH AND THE SCRIPT WITHOUT A TOKEN
def test_index_and_script():
    assert eodhd_funds.find_index_list("alpha large", get_fake_getter([])) == [("IXA", "Alpha Large Index")]
    env_dict = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"}
    for argument_str_list, code_int, text_str in ((["--symbols", "FAA"], 1, "No EODHD token"), (["--find-index", "alpha"], 1, "No EODHD token"), (["--find-index", "alpha", "--apply"], 2, "")):
        result = subprocess.run([sys.executable, f"{REPO_PATH_STR}/scripts/ingest/download_eodhd_funds.py", *argument_str_list], cwd=REPO_PATH_STR, env=env_dict,
                                capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert result.returncode == code_int and text_str in result.stdout and "Traceback" not in result.stderr, (result.returncode, result.stdout, result.stderr)
    print("✅ index search finds names; the script stops with a clear message without a token")

# RUN THE TESTS
if __name__ == "__main__":
    test_publish()
    test_dry_run()
    test_failures()
    test_index_and_script()
    print("All EODHD fund tests passed ✅")
