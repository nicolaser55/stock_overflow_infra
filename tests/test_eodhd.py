import os
import sys
import gzip
import json
import glob
import hashlib
import tempfile
import subprocess

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
TEST_ROOT_PATH_STR = tempfile.mkdtemp(prefix="so_eodhd_test_").replace("\\", "/") + "/"
os.makedirs(f"{TEST_ROOT_PATH_STR}store01_rawzone", exist_ok=True)
os.environ["SO_INGEST_TARGET_ROOT"] = TEST_ROOT_PATH_STR
REPO_PATH_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_PATH_STR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
from ingest import config, eodhd
from contract_reader import read_eodhd_bars_like_research_pdf

"""
EODHD US Stocks (a fake API written by this test, in EODHD's JSON format; no network, no token)

    python tests/test_eodhd.py
"""

# DEFINE A FAKE TOKEN (NEVER A REAL ONE)
FAKE_TOKEN_STR = "0123abcd.fake"

# FUNCTION: PRINT A PASSED TEST
def passed(name_str_in):
    print(f"✅ {name_str_in}")

# FUNCTION: A NEW, EMPTY RAW ZONE
def new_rawzone_str():
    path_str = tempfile.mkdtemp(prefix="so_eodhd_case_").replace("\\", "/") + "/store01_rawzone/"
    os.makedirs(path_str)
    return path_str

# FUNCTION: A FIXED NEW YORK CLOCK
def get_now_function(time_str_in):
    return lambda: pd.Timestamp(time_str_in, tz=config.NY_TZ_STR)

# FUNCTION: DAILY BARS OF A SYMBOL IN EODHD'S FORMAT (PRICES WRITTEN AS JSON NUMBERS WITH A TRAILING ZERO, TO CHECK TEXT IS KEPT)
def get_bar_text(date_str_list_in, close_str_in, volume_str_in="1000", code_str_in=None):
    item_list = []
    for date_str in date_str_list_in:
        code_str = f'"code": "{code_str_in}", "exchange_short_name": "US", ' if code_str_in else ""
        item_list.append(f'{{{code_str}"date": "{date_str}", "open": {close_str_in}, "high": {close_str_in}, "low": {close_str_in}, '
                         f'"close": {close_str_in}, "adjusted_close": {close_str_in}, "volume": {volume_str_in}}}')
    return "[" + ", ".join(item_list) + "]"

# DEFINE THE SESSIONS OF THE FAKE HISTORY (2024-07-04 IS A HOLIDAY)
HISTORY_DATE_STR_LIST = ["2024-07-01", "2024-07-02", "2024-07-03", "2024-07-05", "2024-07-08", "2024-07-09", "2024-07-10"]

# CLASS: A FAKE EODHD API (ANSWERS BY ENDPOINT; RECORDS EVERY CALL; A SESSION'S BULK ANSWER ONLY ONCE THE TEST "PUBLISHES" IT)
class FakeApi:

    def __init__(self):
        self.call_list = []
        self.calls_used_int = 0
        self.listed_list = [{"Code": "AAA", "Name": "Alpha Inc", "Exchange": "NYSE", "Type": "Common Stock", "Currency": "USD", "Isin": "US0000000001"},
                            {"Code": "BBB", "Name": "Beta Corp", "Exchange": "NASDAQ", "Type": "Common Stock", "Currency": "USD", "Isin": None}]
        self.delisted_list = [{"Code": "OLD_old", "Name": "Old Co", "Exchange": "NYSE", "Type": "Common Stock", "Currency": "USD", "Isin": None}]
        self.dividend_amount_str = "0.25"
        self.bulk_session_str = None
        self.fail_symbol_set = set()
        self.refuse_bool = False
        # EODHD'S COUNTER: YESTERDAY'S COUNT AND DATE ARE SHOWN UNTIL THE FIRST COUNTED REQUEST OF THE DAY (THE USER API DOES NOT COUNT)
        self.stale_count_int = None

    def __call__(self, endpoint_str_in, query_dict_in):
        assert "api_token" not in query_dict_in and "fmt" not in query_dict_in, query_dict_in
        self.call_list.append((endpoint_str_in, dict(query_dict_in)))
        if self.refuse_bool and endpoint_str_in != "user":
            raise eodhd.EodhdAccessError("EODHD refused the request (HTTP 401): check the token and the plan.")
        if endpoint_str_in == "user":
            if self.stale_count_int is not None:
                return 200, json.dumps({"dailyRateLimit": 100000, "apiRequests": self.stale_count_int, "apiRequestsDate": "2000-01-03"}).encode()
            return 200, json.dumps({"dailyRateLimit": 100000, "apiRequests": self.calls_used_int}).encode()
        self.stale_count_int = None
        if endpoint_str_in == "exchange-symbol-list/US":
            assert query_dict_in["type"] == "common_stock"
            self.calls_used_int += 1
            return 200, json.dumps(self.delisted_list if query_dict_in["delisted"] else self.listed_list).encode()
        if endpoint_str_in == "eod-bulk-last-day/US":
            self.calls_used_int += 100
            session_str = query_dict_in["date"] if self.bulk_session_str is None else self.bulk_session_str
            if query_dict_in["type"] == "eod":
                body_str = get_bar_text([session_str], "20.50", code_str_in="AAA")[:-1] + ", " + get_bar_text([session_str], "7.10", code_str_in="BBB")[1:-1] + ", " \
                           + get_bar_text([session_str], "400.00", code_str_in="SPYX")[1:]
                return 200, body_str.encode()
            if query_dict_in["type"] == "splits":
                return 200, json.dumps([{"code": "BBB", "exchange": "US", "date": session_str, "split": "2.000000/1.000000"}]).encode()
            return 200, (f'[{{"code": "AAA", "exchange": "US", "date": "2024-07-10", "dividend": {self.dividend_amount_str}, "unadjustedValue": {self.dividend_amount_str}, '
                         f'"currency": "USD", "declarationDate": "2024-06-20", "recordDate": "2024-07-11", "paymentDate": "2024-07-25", "period": "Quarterly"}}]').encode()
        kind_str, symbol_str = endpoint_str_in.split("/")
        symbol_str = symbol_str[:-3]
        self.calls_used_int += 1
        if symbol_str in self.fail_symbol_set:
            raise eodhd.EodhdError("EODHD could not be reached (TimeoutError).")
        if symbol_str == "ZZZ":
            return 404, b""
        if kind_str == "eod":
            assert query_dict_in == {"from": "2000-01-01"}
            return 200, get_bar_text(HISTORY_DATE_STR_LIST, {"AAA": "20.50", "BBB": "7.10", "OLD_old": "1.00"}.get(symbol_str, "3.00")).encode()
        if kind_str == "splits":
            return 200, (json.dumps([{"date": "2024-07-02", "split": "1.000000/10.000000"}]) if symbol_str == "OLD_old" else "[]").encode()
        if kind_str == "div":
            if symbol_str != "AAA":
                return 200, b"[]"
            return 200, (f'[{{"date": "2024-04-10", "declarationDate": "2024-03-20", "recordDate": "2024-04-11", "paymentDate": "2024-04-25", '
                         f'"period": "Quarterly", "value": 0.25, "unadjustedValue": 0.25, "currency": "USD"}}, '
                         f'{{"date": "2024-07-10", "declarationDate": "2024-06-20", "recordDate": "2024-07-11", "paymentDate": "2024-07-25", '
                         f'"period": "Quarterly", "value": 0.25, "unadjustedValue": 0.25, "currency": "USD"}}]').encode()
        raise AssertionError(endpoint_str_in)

# FUNCTION: RUN ONCE
def run_once(api_in, rawzone_str_in, time_str_in, apply_bool_in=True, run_id_str_in="RUN1", **kwarg_dict):
    eodhd_run = eodhd.EodhdRun(run_id_str_in, apply_bool_in, api_in, rawzone_str_in, get_now_function(time_str_in))
    return eodhd_run.run_dict(**kwarg_dict)

# FUNCTION: READ A PUBLISHED FILE AS TEXT
def read_str_pdf(file_path_str_in):
    return pd.read_csv(file_path_str_in, dtype=str, keep_default_na=False)

# TEST: THE FIRST RUN (SYMBOLS, ONE BULK SESSION, THE BACKFILL), CLOCKS, TEXT KEPT, LOGS, ANSWERS KEPT
def test_first_run():
    api, rawzone_str = FakeApi(), new_rawzone_str()
    path_dict = eodhd.get_path_dict(rawzone_str)
    # 2024-07-10 10:00 NEW YORK: THE LAST SETTLED SESSION IS 2024-07-09 (07-10 SETTLES AT 06:00 ON 07-11), SO THE BULK START IS 07-09
    summary_dict = run_once(api, rawzone_str, "2024-07-10 10:00:00")
    assert summary_dict["bulk_start_session_str"] == "2024-07-09", summary_dict
    assert summary_dict["symbol_dict"] == {"listed_count_int": 2, "delisted_count_int": 1, "new_count_int": 3, "changed_count_int": 0}, summary_dict
    assert summary_dict["bulk_dict"]["session_count_int"] == 1 and summary_dict["bulk_dict"]["other_symbol_row_count_int"] == 1, summary_dict
    assert summary_dict["backfill_dict"]["outcome_count_dict"] == {"ok": 3} and summary_dict["backfill_dict"]["symbol_left_int"] == 0, summary_dict
    # SYMBOLS
    symbol_pdf = read_str_pdf(path_dict["symbols_file_str"])
    assert list(symbol_pdf.columns) == eodhd.SYMBOL_COLUMN_STR_LIST
    assert list(symbol_pdf["symbol"]) == ["AAA", "BBB", "OLD_old"] and list(symbol_pdf["listing_status"]) == ["listed", "listed", "delisted"], symbol_pdf
    assert set(symbol_pdf["available_ts"]) == {"2024-07-10 10:00:00-04:00"} and set(symbol_pdf["vintage_kind"]) == {"first_seen"}
    assert symbol_pdf.loc[1, "isin"] == ""
    # BACKFILL: SESSIONS BEFORE THE BULK START ONLY, AVAILABLE 06:00 NEW YORK THE NEXT CALENDAR DAY, PRICES AS SENT
    aaa_pdf = read_str_pdf(f"{path_dict['bar_backfill_str']}eodhd_bars_AAA.csv")
    assert list(aaa_pdf.columns) == eodhd.BAR_COLUMN_STR_LIST
    assert list(aaa_pdf["session_date"]) == ["2024-07-01", "2024-07-02", "2024-07-03", "2024-07-05", "2024-07-08"], aaa_pdf
    assert aaa_pdf.loc[0, "available_ts"] == "2024-07-02 06:00:00-04:00" and aaa_pdf.loc[0, "date"] == "2024-07-02"
    assert aaa_pdf.loc[3, "available_ts"] == "2024-07-06 06:00:00-04:00"
    assert set(aaa_pdf["close"]) == {"20.50"} and set(aaa_pdf["volume"]) == {"1000"} and set(aaa_pdf["vintage_kind"]) == {"rule_based_backfill"}
    assert set(aaa_pdf["first_seen_ts"]) == {"2024-07-10 10:00:00-04:00"} and set(aaa_pdf["ingest_run_id"]) == {"RUN1"}
    assert os.path.exists(f"{path_dict['bar_backfill_str']}eodhd_bars_OLD_old.csv")
    # BULK: ONE FILE FOR THE SESSION, COMMON STOCKS OF THE LISTS ONLY (SPYX LEFT OUT), AVAILABLE WHEN RECEIVED
    bulk_pdf = read_str_pdf(f"{path_dict['bar_bulk_str']}eodhd_bars_20240709.csv")
    assert list(bulk_pdf["symbol"]) == ["AAA", "BBB"] and set(bulk_pdf["session_date"]) == {"2024-07-09"}, bulk_pdf
    assert set(bulk_pdf["available_ts"]) == {"2024-07-10 10:00:00-04:00"} and set(bulk_pdf["vintage_kind"]) == {"first_seen"}
    assert list(bulk_pdf["close"]) == ["20.50", "7.10"]
    # SPLITS: THE BACKFILL'S (OLD_old) AND THE BULK'S (BBB), AVAILABLE AT THE EX-DATE OPEN
    split_pdf = read_str_pdf(path_dict["splits_file_str"])
    assert list(split_pdf["symbol"]) == ["BBB", "OLD_old"], split_pdf
    assert split_pdf.loc[0, "available_ts"] == "2024-07-09 09:30:00-04:00" and split_pdf.loc[1, "split"] == "1.000000/10.000000"
    # DIVIDENDS: AAA'S TWO, THE BULK'S REPEAT OF 2024-07-10 WITH THE SAME AMOUNT ADDS NOTHING
    dividend_pdf = read_str_pdf(path_dict["dividends_file_str"])
    assert list(dividend_pdf["ex_date"]) == ["2024-04-10", "2024-07-10"] and set(dividend_pdf["vintage_kind"]) == {"first_seen"}, dividend_pdf
    assert dividend_pdf.loc[0, "available_ts"] == "2024-04-10 09:30:00-04:00" and dividend_pdf.loc[0, "unadjusted_value"] == "0.25"
    # THE SPLIT CHECK: OLD_old'S 1:10 SPLIT ON 07-02, CLOSES FLAT (AS IF ADJUSTED): CHECKED, NOT MOVED
    assert summary_dict["backfill_dict"]["split_checked_int"] == 1 and summary_dict["backfill_dict"]["split_close_moved_by_ratio_int"] == 0, summary_dict
    # LOGS AND STATE
    assert list(read_str_pdf(path_dict["backfill_log_str"])["symbol"]) == ["AAA", "BBB", "OLD_old"]
    assert list(read_str_pdf(path_dict["bulk_log_str"])["session_date"]) == ["2024-07-09"]
    assert json.load(open(path_dict["state_file_str"], encoding="utf-8"))["bulk_start_session_str"] == "2024-07-09"
    # EVERY ANSWER KEPT, ITS SHA-256 LISTED
    sum_path_str = f"{path_dict['download_str']}RUN1/SHA256SUMS.txt"
    line_list = open(sum_path_str, encoding="utf-8").read().splitlines()
    assert len(line_list) == 2 + 3 + 3 * 3, line_list   # 2 lists, 3 bulk, 9 backfill answers (empty lists too: every answer is kept)
    for line_str in line_list:
        sha_str, name_str = line_str.split("  ")
        with gzip.open(f"{path_dict['download_str']}RUN1/{name_str}.gz", "rb") as file:
            assert hashlib.sha256(file.read()).hexdigest() == sha_str
    assert summary_dict["download_dict"]["file_count_int"] == len(line_list)
    # NO TOKEN ANYWHERE; NO .tmp LEFT
    for file_path_str in glob.glob(f"{rawzone_str}**/*", recursive=True):
        assert not file_path_str.endswith(".tmp"), file_path_str
    # 2 LISTS + 1 + 3 BULK + 3 x 3 BACKFILL (+ user)
    assert len([call for call in api.call_list if call[0] != "user"]) == 2 + 3 + 9, api.call_list
    passed("first run: symbols, one bulk session (common stocks only), backfill before the bulk start, clocks, text kept, logs, answers and checksums")
    return api, rawzone_str

# TEST: THE NEXT DAY (A NEW BULK SESSION, NO BACKFILL AGAIN, A DELISTING, A DIVIDEND REVISED)
def test_next_day(api_in, rawzone_str_in):
    path_dict = eodhd.get_path_dict(rawzone_str_in)
    api_in.listed_list = api_in.listed_list[:1]
    api_in.delisted_list = api_in.delisted_list + [{"Code": "BBB", "Name": "Beta Corp", "Exchange": "NASDAQ", "Type": "Common Stock", "Currency": "USD", "Isin": None}]
    api_in.dividend_amount_str = "0.26"
    call_count_int = len(api_in.call_list)
    summary_dict = run_once(api_in, rawzone_str_in, "2024-07-11 07:00:00", run_id_str_in="RUN2")
    new_call_list = [call for call in api_in.call_list[call_count_int:] if call[0] != "user"]
    assert [call[0] for call in new_call_list] == ["exchange-symbol-list/US"] * 2 + ["eod-bulk-last-day/US"] * 3, new_call_list
    assert new_call_list[2][1]["date"] == "2024-07-10"
    assert summary_dict["symbol_dict"]["changed_count_int"] == 1 and summary_dict["symbol_dict"]["new_count_int"] == 0, summary_dict
    symbol_pdf = read_str_pdf(path_dict["symbols_file_str"])
    assert list(symbol_pdf.iloc[-1][["symbol", "listing_status", "vintage_kind"]]) == ["BBB", "delisted", "change"], symbol_pdf
    # THE DIVIDEND OF 2024-07-10 CHANGED: A REVISION ROW, AVAILABLE WHEN RECEIVED; THE FIRST ROW STAYS
    dividend_pdf = read_str_pdf(path_dict["dividends_file_str"])
    assert list(dividend_pdf["vintage_kind"]) == ["first_seen", "first_seen", "revision"], dividend_pdf
    assert dividend_pdf.loc[2, "available_ts"] == "2024-07-11 07:00:00-04:00" and dividend_pdf.loc[2, "value"] == "0.26"
    assert dividend_pdf.loc[1, "value"] == "0.25"
    # BBB'S SPLIT ON 07-10 IS NEW (ANOTHER EX-DATE)
    assert len(read_str_pdf(path_dict["splits_file_str"])) == 3
    assert os.path.exists(f"{path_dict['bar_bulk_str']}eodhd_bars_20240710.csv")
    # A THIRD RUN THE SAME DAY: NOTHING TO FETCH BUT THE LISTS, NOTHING ADDED
    summary_dict = run_once(api_in, rawzone_str_in, "2024-07-11 08:00:00", run_id_str_in="RUN3")
    assert summary_dict["bulk_dict"]["session_count_int"] == 0 and summary_dict["symbol_dict"]["changed_count_int"] == 0, summary_dict
    assert len(read_str_pdf(path_dict["dividends_file_str"])) == 3
    # THE REFERENCE READER: BOTH FOLDERS, ONE ROW PER (SYMBOL, SESSION)
    bar_pdf = read_eodhd_bars_like_research_pdf(path_dict["raw_str"])
    assert list(bar_pdf.loc[bar_pdf["symbol"] == "AAA", "session_date"]) == HISTORY_DATE_STR_LIST, bar_pdf
    assert list(bar_pdf.loc[bar_pdf["symbol"] == "OLD_old", "session_date"]) == HISTORY_DATE_STR_LIST[:-2]
    passed("next day: one new bulk session, no backfill again, a delisting adds a change row, a changed dividend a revision row; a rerun adds nothing")

# TEST: THE CALL BUDGET STOPS THE BACKFILL BETWEEN CHUNKS; THE NEXT RUN GOES ON
def test_budget_and_resume():
    api, rawzone_str = FakeApi(), new_rawzone_str()
    path_dict = eodhd.get_path_dict(rawzone_str)
    chunk_int, eodhd.BACKFILL_CHUNK_INT = eodhd.BACKFILL_CHUNK_INT, 1
    try:
        # 2 LISTS + 300 BULK + ONE SYMBOL (3) = 305
        summary_dict = run_once(api, rawzone_str, "2024-07-10 10:00:00", max_calls_int_in=305)
        assert summary_dict["backfill_dict"]["outcome_count_dict"] == {"ok": 1} and summary_dict["backfill_dict"]["symbol_left_int"] == 2, summary_dict
        assert summary_dict["backfill_dict"]["calls_needed_for_the_rest_int"] == 6
        # THE BULK SESSION DOES NOT FIT (300 CALLS): IT WAITS, THE BACKFILL USES WHAT IS LEFT
        summary_dict = run_once(api, rawzone_str, "2024-07-11 07:00:00", run_id_str_in="RUN2", max_calls_int_in=200)
        assert summary_dict["bulk_dict"]["session_count_int"] == 0 and summary_dict["bulk_dict"]["session_left_int"] == 1, summary_dict
        assert summary_dict["backfill_dict"]["outcome_count_dict"] == {"ok": 2} and summary_dict["backfill_dict"]["symbol_left_int"] == 0, summary_dict
        # THE REST
        summary_dict = run_once(api, rawzone_str, "2024-07-11 07:30:00", run_id_str_in="RUN3")
        assert summary_dict["backfill_dict"]["outcome_count_dict"] == {} and summary_dict["bulk_dict"]["session_count_int"] == 1, summary_dict
        assert list(read_str_pdf(path_dict["backfill_log_str"])["symbol"]) == ["AAA", "BBB", "OLD_old"]
        # THE BULK START STAYS THE FIRST RUN'S: BACKFILLED FILES END BEFORE 07-09
        assert read_str_pdf(f"{path_dict['bar_backfill_str']}eodhd_bars_OLD_old.csv")["session_date"].max() == "2024-07-08"
        # THE TIME LIMIT: NO CHUNK STARTS AFTER THE DEADLINE
        api2, rawzone2_str = FakeApi(), new_rawzone_str()
        summary_dict = run_once(api2, rawzone2_str, "2024-07-10 10:00:00", max_minutes_float_in=1e-9)
        assert summary_dict["backfill_dict"]["outcome_count_dict"] == {} and summary_dict["backfill_dict"]["symbol_left_int"] == 3, summary_dict
    finally:
        eodhd.BACKFILL_CHUNK_INT = chunk_int
    # A NEW GMT DAY: BEFORE ANY COUNTED REQUEST EODHD STILL SHOWS YESTERDAY'S 97,000 CALLS; THE RUN MUST USE TODAY'S FULL QUOTA
    api3, rawzone3_str = FakeApi(), new_rawzone_str()
    api3.stale_count_int = 97000
    summary_dict = run_once(api3, rawzone3_str, "2024-07-10 10:00:00")
    assert summary_dict["calls_left_at_start_int"] > 90000 and summary_dict["backfill_dict"]["outcome_count_dict"] == {"ok": 3}, summary_dict
    assert summary_dict["bulk_dict"]["session_count_int"] == 1, summary_dict
    # THE SAME STALE COUNTER WITHOUT A DATE IS STILL RIGHT, BECAUSE THE CALLS LEFT ARE ASKED AFTER THE SYMBOL LISTS
    calls_list = [call[0] for call in api3.call_list]
    assert calls_list[:3] == ["exchange-symbol-list/US", "exchange-symbol-list/US", "user"], calls_list[:3]
    passed("the call budget and the time limit stop the backfill between chunks; the next run resumes; the bulk start never moves")

# TEST: A DRY RUN WRITES NOTHING AND FETCHES AT MOST ONE BULK SESSION AND THE SAMPLE
def test_dry_run():
    api, rawzone_str = FakeApi(), new_rawzone_str()
    summary_dict = run_once(api, rawzone_str, "2024-07-10 10:00:00", apply_bool_in=False, sample_int_in=2)
    assert os.listdir(rawzone_str) == [], os.listdir(rawzone_str)
    assert summary_dict["backfill_dict"]["outcome_count_dict"] == {"ok": 2} and summary_dict["backfill_dict"]["symbol_left_int"] == 3, summary_dict
    assert summary_dict["symbol_dict"]["new_count_int"] == 3 and summary_dict["action_dict"]["dividends"]["added_int"] == 2, summary_dict
    assert len([call for call in api.call_list if call[0] == "eod-bulk-last-day/US"]) == 3
    passed("dry run: nothing written, one bulk session and the sample fetched and checked, counts reported")

# TEST: NOT FOUND, FAILURES, A REFUSED TOKEN, AN EARLIER SESSION IN A BULK ANSWER
def test_failures():
    # A 404 IS LOGGED (NOT ASKED AGAIN); A FAILED SYMBOL IS NOT LOGGED (ASKED AGAIN NEXT RUN)
    api, rawzone_str = FakeApi(), new_rawzone_str()
    api.listed_list.append({"Code": "ZZZ", "Name": "Gone", "Exchange": "NYSE", "Type": "Common Stock", "Currency": "USD", "Isin": None})
    api.fail_symbol_set = {"BBB"}
    summary_dict = run_once(api, rawzone_str, "2024-07-10 10:00:00")
    assert summary_dict["backfill_dict"]["outcome_count_dict"] == {"ok": 2, "not_found": 1, "failed": 1}, summary_dict
    assert summary_dict["backfill_dict"]["symbol_left_int"] == 1
    log_pdf = read_str_pdf(eodhd.get_path_dict(rawzone_str)["backfill_log_str"])
    assert dict(zip(log_pdf["symbol"], log_pdf["outcome"])) == {"AAA": "ok", "OLD_old": "ok", "ZZZ": "not_found"}, log_pdf
    api.fail_symbol_set = set()
    summary_dict = run_once(api, rawzone_str, "2024-07-10 11:00:00", run_id_str_in="RUN2")
    assert summary_dict["backfill_dict"]["outcome_count_dict"] == {"ok": 1}, summary_dict
    # MANY FAILURES IN A ROW STOP THE RUN; WHAT WAS LOGGED STAYS
    api, rawzone_str = FakeApi(), new_rawzone_str()
    api.fail_symbol_set = {"AAA", "BBB", "OLD_old"}
    saved_int, eodhd.MAX_FAILED_IN_A_ROW_INT = eodhd.MAX_FAILED_IN_A_ROW_INT, 2
    try:
        try:
            run_once(api, rawzone_str, "2024-07-10 10:00:00")
            raise AssertionError("no stop")
        except eodhd.EodhdError as error:
            assert "in a row failed" in str(error) and FAKE_TOKEN_STR not in str(error)
    finally:
        eodhd.MAX_FAILED_IN_A_ROW_INT = saved_int
    assert not os.path.exists(eodhd.get_path_dict(rawzone_str)["backfill_log_str"])
    # A REFUSED TOKEN STOPS AT ONCE
    api, rawzone_str = FakeApi(), new_rawzone_str()
    api.refuse_bool = True
    try:
        run_once(api, rawzone_str, "2024-07-10 10:00:00")
        raise AssertionError("no stop")
    except eodhd.EodhdAccessError:
        pass
    # A BULK ANSWER OF AN EARLIER SESSION: NOTHING LOGGED FOR THE SESSION ASKED, NO BAR FILE
    api, rawzone_str = FakeApi(), new_rawzone_str()
    api.bulk_session_str = "2024-07-08"
    try:
        run_once(api, rawzone_str, "2024-07-10 10:00:00")
        raise AssertionError("no stop")
    except eodhd.EodhdError as error:
        assert "no bar of the session asked" in str(error)
    path_dict = eodhd.get_path_dict(rawzone_str)
    assert not os.path.exists(path_dict["bulk_log_str"]) and not os.path.exists(path_dict["bar_bulk_str"])
    passed("failures: a 404 is logged, a failed symbol is asked again, failures in a row stop the run, a refused token stops it, a stale bulk answer is not logged")

# TEST: FILE NAMES, CHECKS AND THE ACTION RULES
def test_rules():
    # FILE NAMES: A PREFIX AGAINST WINDOWS' RESERVED NAMES; NOTHING OUTSIDE LETTERS, DIGITS, "-", "." AND "_"
    assert eodhd.get_backfill_file_name_str("CON") == "eodhd_bars_CON.csv"
    assert eodhd.get_backfill_file_name_str("BRK-B") == "eodhd_bars_BRK-B.csv"
    for bad_str in ["", "A/B", "A B", "..\\X", "É"]:
        try:
            eodhd.get_backfill_file_name_str(bad_str)
            raise AssertionError(bad_str)
        except eodhd.EodhdError:
            pass
    # TWO CODES THAT DIFFER ONLY IN CASE STOP THE RUN BEFORE ANYTHING IS WRITTEN
    api, rawzone_str = FakeApi(), new_rawzone_str()
    api.listed_list.append({"Code": "aaa", "Name": "x", "Exchange": "NYSE", "Type": "Common Stock", "Currency": "USD", "Isin": None})
    try:
        run_once(api, rawzone_str, "2024-07-10 10:00:00")
        raise AssertionError("no stop")
    except eodhd.EodhdError as error:
        assert "letter case" in str(error)
    assert os.listdir(rawzone_str) == ["_ingest"], os.listdir(rawzone_str)   # the answers are kept; nothing published
    # BAR CHECKS: DUPLICATES AND BAD DATES BLOCK; BAD TICKS ARE COUNTED ONLY
    bar_pdf = eodhd.get_bar_pdf([{"date": "2024-07-01", "open": "1", "high": "0.5", "low": "1", "close": "1", "adjusted_close": "1", "volume": "-1"},
                                 {"date": "2024-07-01", "open": "0", "high": "1", "low": "0", "close": None, "adjusted_close": "1", "volume": "1"},
                                 {"date": "2024-07-06", "open": "1", "high": "1", "low": "1", "close": "1", "adjusted_close": "1", "volume": "1"}], "X")
    issue_dict = eodhd.get_bar_issue_dict(bar_pdf, {"2024-07-01"})
    assert issue_dict["blocking_duplicate_session"] == 1 and issue_dict["blocking_unparsable_date"] == 0, issue_dict
    assert issue_dict["reported_not_nyse_session"] == 1 and issue_dict["reported_missing_or_unparsable_price"] == 1, issue_dict
    assert issue_dict["reported_price_not_positive"] == 1 and issue_dict["reported_high_below_low_open_or_close"] == 1, issue_dict
    assert issue_dict["reported_volume_missing_or_negative"] == 1, issue_dict
    # ACTIONS: A SPLIT WRITTEN WITH OTHER DECIMALS IS THE SAME RATIO; UNREADABLE ROWS ARE DROPPED AND COUNTED
    now_ny_ts = pd.Timestamp("2024-07-11 07:00:00", tz=config.NY_TZ_STR)
    published_pdf, _ = eodhd.get_action_add_pdf(eodhd.get_split_pdf([{"date": "2024-07-02", "split": "2.000000/1.000000"}], "X"), pd.DataFrame(), "splits", "R1", now_ny_ts)
    add_pdf, dropped_int = eodhd.get_action_add_pdf(eodhd.get_split_pdf([{"date": "2024-07-02", "split": "2/1"}, {"date": "bad", "split": "2/1"},
                                                                         {"date": "2024-07-03", "split": "2/0"}], "X"), published_pdf, "splits", "R2", now_ny_ts)
    assert add_pdf.empty and dropped_int == 2, (add_pdf, dropped_int)
    # SPLIT CHECK: A RAW CLOSE HALVES ACROSS A 2:1 SPLIT; AN ADJUSTED ONE DOES NOT
    bar_pdf = eodhd.get_bar_pdf([{"date": "2024-07-01", "close": "100"}, {"date": "2024-07-02", "close": "51"}], "X")
    split_pdf = eodhd.get_split_pdf([{"date": "2024-07-02", "split": "2.000000/1.000000"}, {"date": "2024-08-01", "split": "2/1"}], "X")
    assert eodhd.get_split_move_tuple(bar_pdf, split_pdf) == (1, 1)
    bar_pdf.loc[0, "close"] = "51"
    assert eodhd.get_split_move_tuple(bar_pdf, split_pdf) == (1, 0)
    bar_pdf.loc[1, "close"] = "0"
    assert eodhd.get_split_move_tuple(bar_pdf, split_pdf) == (0, 0)
    passed("rules: file names, case collisions, bar checks (blocking and reported), split ratios compared as numbers, unreadable actions counted")

# TEST: THE REAL GETTER: RETRIES, A 404 IS AN ANSWER, A REFUSAL STOPS, NO TOKEN IN ANY MESSAGE
def test_getter():
    import io
    import urllib.error
    saved_urlopen, saved_wait = eodhd.urllib.request.urlopen, eodhd.RETRY_WAIT_SECONDS_LIST
    url_list = []
    def fake_urlopen(code_list_in):
        def urlopen(request_in, timeout=None):
            url_list.append(request_in.full_url)
            code_int = code_list_in.pop(0)
            if code_int == 200:
                class Response(io.BytesIO):
                    status = 200
                    def __enter__(self):
                        return self
                    def __exit__(self, *args):
                        return False
                return Response(b'{"dailyRateLimit": 100000, "apiRequests": 5}')
            raise urllib.error.HTTPError(request_in.full_url, code_int, f"error for {request_in.full_url}", {}, io.BytesIO(b""))
        return urlopen
    try:
        eodhd.RETRY_WAIT_SECONDS_LIST = [0, 0]
        getter = eodhd.EodhdGetter(FAKE_TOKEN_STR, requests_per_minute_int_in=60000)
        eodhd.urllib.request.urlopen = fake_urlopen([503, 429, 200])
        assert eodhd.get_calls_left_int(getter) == 99995 and len(url_list) == 3
        assert "api_token=" in url_list[0] and "fmt=json" in url_list[0]
        eodhd.urllib.request.urlopen = fake_urlopen([404])
        assert getter("eod/X.US", {})[0] == 404
        for code_list, error_class in [([401], eodhd.EodhdAccessError), ([503, 503, 503], eodhd.EodhdError), ([400], eodhd.EodhdError)]:
            eodhd.urllib.request.urlopen = fake_urlopen(code_list)
            try:
                getter("eod/X.US", {})
                raise AssertionError(code_list)
            except error_class as error:
                assert FAKE_TOKEN_STR not in str(error) and "eodhd.com" not in str(error), str(error)
    finally:
        eodhd.urllib.request.urlopen, eodhd.RETRY_WAIT_SECONDS_LIST = saved_urlopen, saved_wait
    passed("getter: busy and server errors tried again, 404 is an answer, a refused token stops, messages never hold the URL or the token")

# TEST: THE SCRIPT STARTS AND STOPS CLEANLY WITHOUT A TOKEN (DRY RUN, NO CREDENTIAL STORE IN THE TEST)
def test_script_without_token():
    env_dict = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"}
    result = subprocess.run([sys.executable, f"{REPO_PATH_STR}/scripts/ingest/download_eodhd_us.py"], cwd=REPO_PATH_STR, env=env_dict,
                            capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 1 and "No EODHD token" in result.stdout, (result.returncode, result.stdout, result.stderr)
    assert "Traceback" not in result.stderr, result.stderr
    passed("script: without a stored token it stops with a clear message (exit 1)")

# RUN THE TESTS
if __name__ == "__main__":
    test_api, test_rawzone_str = test_first_run()
    test_next_day(test_api, test_rawzone_str)
    test_budget_and_resume()
    test_dry_run()
    test_failures()
    test_rules()
    test_getter()
    test_script_without_token()
    print("All EODHD tests passed ✅")
