import io
import os
import sys
import json
import glob
import shutil
import tempfile
import contextlib
import subprocess

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
os.environ["SO_INGEST_TARGET_ROOT"] = tempfile.mkdtemp(prefix="so_news_collector_test_").replace("\\", "/") + "/"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
from ibapi.contract import ContractDetails
from ingest import config, news
from ingest.ibkr_news import NewsApp
from fake_ibkr import FakeConnectionApp
from contract_reader import read_news_folder_like_research_pdf

"""
IBKR News Collector (simulated broadtape server; invented headlines and bodies)

    python tests/test_news_collector.py
"""

# DEFINE THE REPOSITORY ROOT AND THE TEXT THAT MUST NEVER BE PRINTED
REPO_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET_STR = "SECRETNEWSTEXT"

# FUNCTION: PRINT A PASSED TEST
def passed(name_str_in):
    print(f"✅ {name_str_in}")

# CLASS: SIMULATED BROADTAPE SERVER ("a start alone returns the items before it, newest first"; the end is ignored)
class FakeBroadtapeApp(NewsApp, FakeConnectionApp):
    def __init__(self, item_list_in, cursor_tz_str_in="America/New_York", failing_id_set_in=(), pacing_first_bool_in=False):
        NewsApp.__init__(self)
        self.error_layout_str, self.connected_bool = "10.45", False
        self.item_list = item_list_in
        self.cursor_tz_str, self.failing_id_set, self.pacing_left_int = cursor_tz_str_in, set(failing_id_set_in), int(pacing_first_bool_in)
        self.news_min_interval_seconds, self.news_timeout_seconds, self.request_list, self.article_request_int = 0.0, 5, [], 0
    def reqContractDetails(self, reqId, contract):
        assert (contract.symbol, contract.secType, contract.exchange) == ("BRFG:BRFG_ALL", "NEWS", "BRFG")
        details = ContractDetails()
        details.contract.conId = 999
        self.reply(lambda: (self.contractDetails(reqId, details), self.contractDetailsEnd(reqId)))
    def reqHistoricalNews(self, reqId, conId, providerCodes, startDateTime, endDateTime, totalResults, options):
        self.request_list.append((conId, providerCodes, startDateTime, endDateTime, totalResults))
        if self.pacing_left_int:
            self.pacing_left_int -= 1
            self.reply(self.send_error, reqId, 162, f"Historical Market Data Service error message: pacing violation {SECRET_STR}")
            return
        newest_first_list = sorted(self.item_list, key=lambda item: item[0], reverse=True)
        if startDateTime:
            cursor_utc = pd.Timestamp(startDateTime).tz_localize(self.cursor_tz_str).tz_convert("UTC")
            newest_first_list = [item for item in newest_first_list if item[0] < cursor_utc]
        send_list = newest_first_list[:totalResults]
        def answer():
            for ts, article_id_str, headline_str in send_list:
                self.historicalNews(reqId, str(int(ts.timestamp() * 1000)), "BRFG", article_id_str, headline_str)
            self.historicalNewsEnd(reqId, len(newest_first_list) > len(send_list))
        self.reply(answer)
    def reqNewsArticle(self, reqId, providerCode, articleId, options):
        self.article_request_int += 1
        if articleId in self.failing_id_set:
            self.reply(self.send_error, reqId, 10172, f"Failed to request news article: {SECRET_STR}")
        else:
            self.reply(self.newsArticle, reqId, 0, f"<p>{SECRET_STR} body of {articleId}, with \"quotes\",\nnew lines and é</p>")

# FUNCTION: MAKE ITEMS (ABOUT 22 A DAY, ENDING AT A GIVEN TIME)
def get_item_list(count_int_in, end_utc_in, prefix_str_in="BRFG$"):
    step = pd.Timedelta(minutes=65)
    return [(end_utc_in - step * index_int, f"{prefix_str_in}{index_int:05d}", f"{SECRET_STR} headline {index_int}") for index_int in range(count_int_in)]

# CLASS: A FAKE CLOCK FOR first_seen
class Clock:
    def __init__(self, utc_in):
        self.utc = pd.Timestamp(utc_in)
        news.get_now_utc_ts = lambda: self.utc

# FUNCTION: A FRESH RAW ZONE
def get_rawzone_str():
    root_str = tempfile.mkdtemp(prefix="so_news_raw_").replace("\\", "/") + "/"
    os.makedirs(f"{root_str}store01_rawzone")
    return f"{root_str}store01_rawzone/"

# FUNCTION: ONE RUN ON THE SIMULATED SERVER
def run_once_dict(app_in, rawzone_str_in, run_id_str_in, apply_bool_in=True, max_body_int_in=300, backfill_bool_in=False):
    assert app_in.connect_app()
    stream = io.StringIO()
    try:
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            summary_dict = news.run_news_dict(app_in, run_id_str_in, apply_bool_in, rawzone_str_in, max_body_int_in, 5, backfill_bool_in, sleep_in=lambda seconds: None)
    finally:
        app_in.disconnect_app()
    assert SECRET_STR not in stream.getvalue() + json.dumps(summary_dict), "news text in the output or the summary"
    return summary_dict

# FUNCTION: READ EVERY FILE OF A RAW FOLDER AS BYTES
def get_byte_dict(folder_str_in):
    return {path_str: open(path_str, "rb").read() for path_str in glob.glob(f"{folder_str_in}*.jsonl")}

# TEST: BACKFILL, INCREMENTAL PULLS, REVISIONS, BODIES, RERUNS
def test_collect():
    rawzone_str, end_utc = get_rawzone_str(), pd.Timestamp("2026-01-05 15:00", tz="UTC")
    folder_dict = news.get_folder_dict(rawzone_str)
    item_list = get_item_list(1000, end_utc)
    clock = Clock(end_utc + pd.Timedelta(minutes=10))
    # A DRY RUN WRITES NOTHING
    summary_dict = run_once_dict(FakeBroadtapeApp(item_list), rawzone_str, "run0", apply_bool_in=False)
    assert summary_dict["provider_dict"]["BRFG"]["dry_run_merge_dict"]["new_int"] == 1000 and not os.path.exists(folder_dict["headline_str"]), summary_dict
    # BACKFILL: EVERY PAGE TO THE END OF THE HISTORY; THE NEWEST 300 BODIES
    app = FakeBroadtapeApp(item_list, pacing_first_bool_in=True)
    summary_dict = run_once_dict(app, rawzone_str, "run1")
    provider_dict = summary_dict["provider_dict"]["BRFG"]
    assert provider_dict["mode_str"] == "backfill" and provider_dict["end_str"] == "history_end" and provider_dict["gap_int"] == 0, summary_dict
    assert summary_dict["headline_merge_dict"]["headline_added_int"] == 1000 and summary_dict["fetched_int"] == 300, summary_dict
    assert summary_dict["body_pending_before_int"] == 1000 and summary_dict["raw_body_row_after_int"] == 300 and not news.get_problem_str_list(summary_dict)
    assert all(request[0] == 999 and request[4] <= 300 and request[3] == "" for request in app.request_list), app.request_list
    pdf = read_news_folder_like_research_pdf(folder_dict["headline_str"])
    assert len(pdf) == 1000 and pdf["article_id"].is_unique and (pdf["revision_of"] == "").all(), pdf
    assert (pdf["first_seen_ts"].str.slice(0, 10) == pdf["date"]).all() and (pdf["scope"] == "BRFG:BRFG_ALL").all()
    assert pd.to_datetime(pdf["published_ts"], utc=True).max() == end_utc and pdf["published_ts"].iloc[0].endswith("-05:00")
    body_pdf = read_news_folder_like_research_pdf(folder_dict["body_str"])
    newest_id_set = {item[1] for item in item_list[:300]}
    assert set(body_pdf["article_id"]) == newest_id_set and (body_pdf["body_format"] == "html").all(), "the newest bodies first"
    assert body_pdf["body"].str.contains('"quotes",\nnew lines and é', regex=False).all(), "bodies are kept exactly"
    before_dict = get_byte_dict(folder_dict["headline_str"])
    # AN HOUR LATER: 30 NEW ITEMS AND ONE EDITED HEADLINE; ONLY ONE PAGE IS ASKED
    clock.utc += pd.Timedelta(days=2)
    new_list = get_item_list(30, end_utc + pd.Timedelta(days=2), "BRFG$N")
    edited_list = [(ts, article_id_str, headline_str + " (edited)" if article_id_str == "BRFG$00003" else headline_str) for ts, article_id_str, headline_str in item_list]
    app = FakeBroadtapeApp(new_list + edited_list)
    summary_dict = run_once_dict(app, rawzone_str, "run2")
    merge_dict = summary_dict["headline_merge_dict"]
    assert summary_dict["provider_dict"]["BRFG"]["mode_str"] == "incremental" and summary_dict["provider_dict"]["BRFG"]["page_int"] == 1, summary_dict
    assert summary_dict["provider_dict"]["BRFG"]["end_str"] == "reached_stored", summary_dict
    assert (merge_dict["headline_added_int"], merge_dict["revision_added_int"]) == (30, 1), merge_dict
    pdf = read_news_folder_like_research_pdf(folder_dict["headline_str"])
    revision_pdf = pdf[pdf["revision_of"] != ""]
    first_pdf = pdf[(pdf["article_id"] == "BRFG$00003") & (pdf["revision_of"] == "")]
    assert len(revision_pdf) == 1 and revision_pdf["revision_of"].iloc[0] == first_pdf["first_seen_ts"].iloc[0], revision_pdf
    # ADD-ONLY: EVERY EARLIER FILE STILL STARTS WITH ITS EARLIER BYTES
    after_dict = get_byte_dict(folder_dict["headline_str"])
    assert all(after_dict[path_str].startswith(byte_value) for path_str, byte_value in before_dict.items())
    # THE NEWEST BODIES FIRST: THE 30 NEW ONES ARE AMONG THIS RUN'S 300
    body_pdf = read_news_folder_like_research_pdf(folder_dict["body_str"])
    assert {item[1] for item in new_list} <= set(body_pdf["article_id"]) and body_pdf["article_id"].is_unique, "one body per article"
    # A RERUN WITH NOTHING NEW ADDS NO HEADLINE TWICE
    summary_dict = run_once_dict(FakeBroadtapeApp(new_list + edited_list), rawzone_str, "run3", max_body_int_in=0)
    assert (summary_dict["headline_merge_dict"]["headline_added_int"], summary_dict["headline_merge_dict"]["revision_added_int"]) == (0, 0), summary_dict
    assert summary_dict["raw_headline_row_after_int"] == 1031
    # STAGING FILES WENT TO merged/ (THE AS-RECEIVED RECORD); NONE WAITS
    assert news.get_waiting_staging_list(folder_dict) == [] and len(os.listdir(folder_dict["merged_str"])) >= 4
    passed("collector: backfill to the end, incremental pages, one revision row, newest bodies first, add-only files, reruns add nothing")
    return rawzone_str, new_list + edited_list

# TEST: A STOPPED RUN'S STAGING FILE (TORN LAST LINE) IS MERGED BY THE NEXT RUN, ONCE
def test_leftovers(rawzone_str_in):
    folder_dict = news.get_folder_dict(rawzone_str_in)
    body_row_int = news.get_raw_index_dict(folder_dict)["body_count_int"]
    pending_list, _ = news.get_pending_body_list(folder_dict, {})
    row_list = [{"provider_code": provider_str, "article_id": article_id_str, "body_first_seen_ts": "2026-01-08 10:00:00-05:00", "date": "2026-01-08",
                 "article_type": 0, "body_format": "text", "body": f"{SECRET_STR} left", "body_sha256": news.get_text_sha256_str("x"), "run_id": "stopped"}
                for provider_str, article_id_str in pending_list[:5]]
    staging_str = f"{folder_dict['staging_str']}stopped_bodies.jsonl"
    with open(staging_str, "w", encoding="utf-8", newline="\n") as file:
        for row_dict in row_list:
            file.write(news.get_line_str(row_dict, news.BODY_FIELD_LIST) + "\n")
        file.write('{"provider_code":"BRFG","article_id":"half')
    # THE SCRIPT ITSELF, MERGE ONLY (NO CONNECTION): MANIFEST, LOCK RELEASED, COUNTS ONLY
    env_dict = {**os.environ, "SO_INGEST_TARGET_ROOT": rawzone_str_in[:-len("store01_rawzone/")], "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run([sys.executable, f"{REPO_STR}/scripts/ingest/download_ibkr_news.py", "--apply", "--merge-only", "--skip-root-check"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env_dict, cwd=REPO_STR)
    output_str = result.stdout + result.stderr
    assert result.returncode == 2 and SECRET_STR not in output_str and "half-written staging line" in output_str, output_str
    assert '"body_added_int": 5' in output_str and not os.listdir(f"{rawzone_str_in}_ingest/locks"), output_str
    manifest_list = [json.load(open(path_str, encoding="utf-8")) for path_str in glob.glob(f"{rawzone_str_in}_ingest/runs/*.json")]
    assert [manifest["status_str"] for manifest in manifest_list] == ["finished_with_problems"], manifest_list
    assert news.get_raw_index_dict(folder_dict)["body_count_int"] == body_row_int + 5
    # THE SAME FILE AGAIN (A COPY PUT BACK): NOTHING ADDED TWICE
    shutil.copy(f"{folder_dict['merged_str']}stopped_bodies.jsonl", f"{folder_dict['staging_str']}again_bodies.jsonl")
    count_dict = news.merge_staging_dict(folder_dict, news.get_waiting_staging_list(folder_dict))
    assert (count_dict["body_added_int"], count_dict["body_skipped_int"]) == (0, 5), count_dict
    passed("a stopped run's staging file (torn last line) is merged by the next run once; the script prints counts only and records its run")

# TEST: BODY FAILURES ARE COUNTED AND GIVEN UP AFTER THREE; A GAP BETWEEN PAGES IS A PROBLEM; UTC CURSORS ALSO WORK
def test_problems():
    end_utc = pd.Timestamp("2026-01-05 15:00", tz="UTC")
    item_list = get_item_list(700, end_utc)
    Clock(end_utc + pd.Timedelta(minutes=10))
    # A SERVER THAT READS THE CURSOR AS UTC: THE OVERLAP STILL COVERS IT
    rawzone_str = get_rawzone_str()
    summary_dict = run_once_dict(FakeBroadtapeApp(item_list, "UTC"), rawzone_str, "utc", max_body_int_in=0)
    assert summary_dict["provider_dict"]["BRFG"]["gap_int"] == 0 and summary_dict["headline_merge_dict"]["headline_added_int"] == 700, summary_dict
    # A SERVER WHOSE CURSOR IS 14 HOURS OFF: GAPS FOUND AND REPORTED
    rawzone_str = get_rawzone_str()
    summary_dict = run_once_dict(FakeBroadtapeApp(item_list, "Asia/Tokyo"), rawzone_str, "tokyo", max_body_int_in=0)
    assert summary_dict["provider_dict"]["BRFG"]["gap_int"] > 0 and any("gap" in text_str for text_str in news.get_problem_str_list(summary_dict)), summary_dict
    # BODIES THAT FAIL: COUNTED; AFTER THREE FAILURES NOT ASKED AGAIN
    rawzone_str = get_rawzone_str()
    failing_set = {item[1] for item in item_list[:2]}
    for run_int in range(4):
        app = FakeBroadtapeApp(item_list, failing_id_set_in=failing_set)
        summary_dict = run_once_dict(app, rawzone_str, f"fail{run_int}", max_body_int_in=10)
    assert summary_dict["body_given_up_int"] == 2 and summary_dict["failed_int"] == 0, summary_dict
    # A SERVER THAT NEVER ANSWERS HEADLINES: NewsNoAnswerError (THE SCRIPT'S EXIT 4)
    class SilentApp(FakeBroadtapeApp):
        def reqHistoricalNews(self, *args):
            pass
    silent_app = SilentApp(item_list)
    silent_app.news_timeout_seconds = 0.2
    try:
        run_once_dict(silent_app, get_rawzone_str(), "silent", max_body_int_in=0)
        raise AssertionError("no error without an answer")
    except news.NewsNoAnswerError:
        pass
    passed("problems: a UTC cursor is covered, a 14-hour cursor error is found as gaps, failing bodies are given up after three tries")

# TEST: THE CONTRACT READER AND THE REPOSITORY GUARD SEE NEWS FILES AS DATA
def test_contract():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import test_repo_guard
    assert any(suffix_str == ".jsonl" for suffix_str in test_repo_guard.DATA_SUFFIX_TUPLE)
    assert config.SELF_CLEARING_SCRIPT_STR_LIST[-1] == "download_ibkr_news"
    passed("contract: .jsonl is data for the repository guard; the collector's dead lock clears itself")

# RUN THE TESTS
if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    rawzone_str, _ = test_collect()
    test_leftovers(rawzone_str)
    test_problems()
    test_contract()
    print("\nAll news collector tests passed ✅")
