import io
import os
import sys
import tempfile
import logging
import threading
import contextlib

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
os.environ["SO_INGEST_TARGET_ROOT"] = tempfile.mkdtemp(prefix="so_news_test_").replace("\\", "/") + "/"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
from ibapi.contract import ContractDetails
from ingest import config, ibkr_news
from ingest.ibkr_news import NewsApp, get_news_utc_ts, run_news_probe, run_news_depth_probe
from fake_ibkr import FakeConnectionApp

"""
IBKR News (simulated server; invented headlines)

    python tests/test_news.py
"""

# FUNCTION: PRINT A PASSED TEST
def passed(name_str_in):
    print(f"✅ {name_str_in}")

# DEFINE THE TEXT THAT MUST NEVER BE PRINTED
SECRET_STR = "SECRETHEADLINE"

# CLASS: SIMULATED NEWS SERVER (one headline a day at noon UTC, 2023-01-01 to 2026-06-30), AS MEASURED: AN END ALONE IS IGNORED, A START RETURNS
# THE ITEMS BEFORE IT
class FakeNewsApp(NewsApp, FakeConnectionApp):
    def __init__(self, provider_str_list_in=("BRFG", "DJNL", "OTHER"), epoch_bool_in=True, silent_bool_in=False):
        NewsApp.__init__(self)
        self.error_layout_str, self.connected_bool = "10.45", False
        self.provider_list, self.epoch_bool, self.silent_bool, self.request_list = provider_str_list_in, epoch_bool_in, silent_bool_in, []
        self.news_min_interval_seconds, self.news_timeout_seconds = 0.0, 0.3 if silent_bool_in else 5
    def reqNewsProviders(self):
        if not self.silent_bool:
            self.reply(self.newsProviders, [type("Provider", (), {"code": code_str, "name": "x"})() for code_str in self.provider_list])
    def reqContractDetails(self, reqId, contract):
        if contract.secType == "NEWS":
            self.reply(self.send_error, reqId, 200, f"No security definition {SECRET_STR}")
            return
        details = ContractDetails()
        details.contract.conId = 1
        self.reply(lambda: (self.contractDetails(reqId, details), self.contractDetailsEnd(reqId)))
    def reqHistoricalNews(self, reqId, conId, providerCodes, startDateTime, endDateTime, totalResults, options):
        self.request_list.append((providerCodes, startDateTime, endDateTime, totalResults))
        if self.silent_bool:
            return
        day_list = list(pd.date_range("2023-01-01 12:00", "2026-06-30 12:00", tz="UTC"))
        if startDateTime:
            day_list = [ts for ts in day_list if ts < pd.Timestamp(startDateTime, tz="UTC")]
        send_list = day_list[::-1][:totalResults]
        def answer():
            for ts in send_list:
                time_out = int(ts.timestamp() * 1000) if self.epoch_bool else ts.strftime("%Y-%m-%d %H:%M:%S.0")
                self.historicalNews(reqId, time_out, providerCodes, f"{providerCodes}${ts:%Y%m%d}", SECRET_STR)
            self.historicalNewsEnd(reqId, len(day_list) > len(send_list))
        self.reply(answer)
    def reqNewsArticle(self, reqId, providerCode, articleId, options):
        if providerCode == "DJNL":
            self.reply(self.send_error, reqId, 10172, f"Failed to request news article: {SECRET_STR}")
        else:
            self.reply(self.newsArticle, reqId, 0, f"<p>{SECRET_STR}</p>")

# FUNCTION: RUN THE PROBE AND RETURN WHAT IT PRINTED
def run_probe_tuple(app_in):
    assert app_in.connect_app()
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        found_bool = run_news_probe(app_in, 2018)
    app_in.disconnect_app()
    return found_bool, stream.getvalue()

# TEST: TIMES
def test_times():
    ts = pd.Timestamp("2005-01-03 15:00", tz="UTC")
    second_int = int(ts.timestamp())
    assert [get_news_utc_ts(value) for value in [second_int, str(second_int), second_int * 1000, "2005-01-03 15:00:00.0", "2005-01-03 10:00:00-05:00"]] == [ts] * 5
    assert [get_news_utc_ts(value) for value in ["", "soon", None]] == [None] * 3
    passed("news times: epoch seconds, milliseconds and text; unreadable ones give None")

# TEST: THE PROBE'S OUTPUT (COUNTS, NO TEXT, NO YEAR ON OR AFTER THE CUT-OFF)
def test_probe():
    for epoch_bool in (True, False):
        app = FakeNewsApp(epoch_bool_in=epoch_bool)
        found_bool, text_str = run_probe_tuple(app)
        assert found_bool and SECRET_STR not in text_str, text_str
        assert "Providers of the account: BRFG, DJNL, OTHER" in text_str and "Free providers missing:   BRFUPDN" in text_str, text_str
        # AN END ALONE IS IGNORED (AS MEASURED), SO EVERY JUNE IS EMPTY AND THREE EMPTY YEARS END THE SEARCH
        assert "June 2024: 0 headline(s) | answer: 300, before June 0, after June 300 [complete]" in text_str, text_str
        assert "June 2022: 0" in text_str and "June 2021" not in text_str, text_str
        # THE DATE BEHAVIOUR IS MEASURED
        assert "June 2024, start only: answer 300, before June 300, in June 0, after June 0" in text_str and "June 2024, start and end: answer 300" in text_str, text_str
        # NO YEAR ON OR AFTER THE CUT-OFF (2025-01-01)
        assert "2025" not in text_str and "2026" not in text_str, text_str
        # A MISSING BROADTAPE CONTRACT AND A REFUSED BODY SHOW THEIR CODE ONLY
        assert "no contract (error 200)" in text_str and "0 of 5 received, 0 binary, 0 with HTML, median 0 characters [error 10172]" in text_str, text_str
        assert "bodies, newest: 5 of 5 received, 0 binary, 5 with HTML" in text_str and "newest: 300 headline(s), spanning 3 to 12 months" in text_str, text_str
        assert all(request[3] <= 300 for request in app.request_list) and not any(request[0] == "OTHER" for request in app.request_list)
    passed("probe: counts only; no headline, error text or later year; missing contracts and bodies reported by code")

# TEST: AN EARLIER CUT-OFF HIDES MORE YEARS
def test_cutoff():
    saved_str, config.PRINT_DATES_BEFORE_STR = config.PRINT_DATES_BEFORE_STR, "2024-06-30"
    try:
        _, text_str = run_probe_tuple(FakeNewsApp())
    finally:
        config.PRINT_DATES_BEFORE_STR = saved_str
    assert "2024" not in text_str and "June 2023: 0" in text_str, text_str
    passed("probe: a sample month that reaches the cut-off is not shown")

# TEST: THE DEPTH PROBE PAGES BACK TO THE FIRST ITEM; YEARS ON OR AFTER THE CUT-OFF ARE NOT NAMED
def test_depth():
    app = FakeNewsApp()
    assert app.connect_app()
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        found_bool = run_news_depth_probe(app, None, 2004, 50)
    app.disconnect_app()
    text_str = stream.getvalue()
    assert found_bool and SECRET_STR not in text_str and "2025" not in text_str and "2026" not in text_str, text_str
    assert "Providers probed: BRFG, DJNL, OTHER" in text_str and "  2023: 365 headline(s)\n  2024: 366 headline(s)" in text_str, text_str
    assert "earliest year reached: 2023" in text_str and "stopped: no older item" in text_str and "cursor (read as UTC) to the newest item returned: 1.0" in text_str, text_str
    # A CAP ON REQUESTS STOPS IT
    app = FakeNewsApp()
    assert app.connect_app()
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        run_news_depth_probe(app, ["BRFG"], 2004, 1)
    assert "stopped: 1 pages" in stream.getvalue() and "earliest year reached: 2024" in stream.getvalue() and "2023" not in stream.getvalue(), stream.getvalue()
    passed("depth probe: pages back by its start cursor, counts per year before the cut-off only, stops at the first item or the cap")

# TEST: NO FREE PROVIDER, AND A SERVER THAT DOES NOT ANSWER
def test_no_answer():
    found_bool, text_str = run_probe_tuple(FakeNewsApp(("OTHER",)))
    assert not found_bool and "No free provider" in text_str, text_str
    app = FakeNewsApp(silent_bool_in=True)
    assert run_probe_tuple(app) == (False, "❌ IBKR did not answer the provider request.\n")
    # A NEWS REQUEST THAT TIMES OUT; ITS LATE ANSWER IS IGNORED; NO BAR CANCEL IS SENT
    app = FakeNewsApp(silent_bool_in=True)
    assert app.connect_app()
    result_dict = app.get_headline_dict(1, "BRFG")
    assert result_dict["status_str"] == "timeout" and app.request_dict == {}
    app.historicalNews(100, "1", "BRFG", "a", SECRET_STR)
    assert result_dict["answer_list"] == []
    app.disconnect_app()
    assert app.get_headline_dict(1, "BRFG")["status_str"] == "error"
    passed("probe: no free provider, no answer, a timeout and a closed connection end cleanly")

# TEST: AN UNEXPECTED ERROR SHOWS ITS TYPE ONLY
def test_quiet_errors():
    saved_tuple, stream = (sys.excepthook, threading.excepthook), io.StringIO()
    try:
        ibkr_news.install_quiet_error_hooks()
        with contextlib.redirect_stderr(stream):
            thread = threading.Thread(target=lambda: int(SECRET_STR))
            thread.start()
            thread.join()
            sys.excepthook(ValueError, ValueError(SECRET_STR), None)
            logging.getLogger("ibapi.client").error(SECRET_STR)
    finally:
        sys.excepthook, threading.excepthook = saved_tuple
        logging.disable(logging.NOTSET)
    assert stream.getvalue().count("ValueError") == 2 and SECRET_STR not in stream.getvalue(), stream.getvalue()
    passed("an unexpected error, in any thread, never shows its message")

# RUN THE TESTS
if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    test_times()
    test_probe()
    test_cutoff()
    test_depth()
    test_no_answer()
    test_quiet_errors()
    print("\nAll news tests passed ✅")
