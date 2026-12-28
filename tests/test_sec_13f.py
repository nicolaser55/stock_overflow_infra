import os
import io
import sys
import tempfile
import zipfile
import subprocess

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
TEST_ROOT_PATH_STR = tempfile.mkdtemp(prefix="so_13f_test_").replace("\\", "/") + "/"
os.makedirs(f"{TEST_ROOT_PATH_STR}store01_rawzone", exist_ok=True)
os.environ["SO_INGEST_TARGET_ROOT"] = TEST_ROOT_PATH_STR
REPO_PATH_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_PATH_STR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
from ingest import config, sec_13f
from contract_reader import read_sec_table_like_research_pdf

"""
SEC Form 13F and CUSIP-ticker pairs (a fake site written by this test, in the format of SEC's field descriptions; made-up filings, no network)

    python tests/test_sec_13f.py
"""

# FUNCTION: PRINT A PASSED TEST
def passed(name_str_in):
    print(f"✅ {name_str_in}")

# FUNCTION: A NEW, EMPTY RAW ZONE
def new_rawzone_str():
    path_str = tempfile.mkdtemp(prefix="so_13f_case_").replace("\\", "/") + "/store01_rawzone/"
    os.makedirs(path_str)
    return path_str

# DEFINE THE HEADERS (THE ADDRESS IS THERE AND MUST NOT BE PUBLISHED)
HEADER_DICT = {
    "SUBMISSION.tsv": "ACCESSION_NUMBER\tFILING_DATE\tSUBMISSIONTYPE\tCIK\tPERIODOFREPORT",
    "COVERPAGE.tsv": "ACCESSION_NUMBER\tREPORTCALENDARORQUARTER\tISAMENDMENT\tAMENDMENTNO\tAMENDMENTTYPE\tFILINGMANAGER_NAME\tFILINGMANAGER_STREET1\tREPORTTYPE",
    "SUMMARYPAGE.tsv": "ACCESSION_NUMBER\tOTHERINCLUDEDMANAGERSCOUNT\tTABLEENTRYTOTAL\tTABLEVALUETOTAL\tISCONFIDENTIALOMITTED",
    "INFOTABLE.tsv": "ACCESSION_NUMBER\tINFOTABLE_SK\tNAMEOFISSUER\tTITLEOFCLASS\tCUSIP\tFIGI\tVALUE\tSSHPRNAMT\tSSHPRNAMTTYPE\tPUTCALL\tINVESTMENTDISCRETION",
}

# FUNCTION: LINES OF THE FILES
def get_filing_dict(accession_str_in, filing_str_in, form_str_in="13F-HR", summary_bool_in=True):
    line_dict = {"SUBMISSION.tsv": f"{accession_str_in}\t{filing_str_in}\t{form_str_in}\t0000000007\t30-JUN-2013",
                 "COVERPAGE.tsv": f"{accession_str_in}\t30-JUN-2013\t{'Y' if form_str_in.endswith('/A') else 'N'}\t\t\tAlpha \"A\" Capital\t1 Main St\t13F HOLDINGS REPORT"}
    if summary_bool_in:
        line_dict["SUMMARYPAGE.tsv"] = f"{accession_str_in}\t0\t3\t600\tN"
    return line_dict

def get_holding_str(accession_str_in, key_int_in, cusip_str_in="037833100", type_str_in="SH", put_str_in=""):
    return f"{accession_str_in}\t{key_int_in}\tALPHA INC\tCOM\t{cusip_str_in}\t\t200\t1000\t{type_str_in}\t{put_str_in}\tSOLE"

# FUNCTION: A PERIOD'S ZIP
def get_zip_bytes(filing_dict_list_in, holding_list_in, folder_str_in="", header_dict_in=None, skip_str_in=None):
    header_dict, buffer = {**HEADER_DICT, **(header_dict_in or {})}, io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name_str, header_str in header_dict.items():
            line_list = holding_list_in if name_str == "INFOTABLE.tsv" else [line_dict[name_str] for line_dict in filing_dict_list_in if name_str in line_dict]
            if name_str != skip_str_in:
                archive.writestr(folder_str_in + name_str, "\n".join([header_str, *line_list]) + "\n")
    return buffer.getvalue()

def get_fails_bytes(line_list_in, header_str_in="SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE", encoding_str_in="utf-8"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("cnsfails.txt", "\r\n".join([header_str_in, *line_list_in, "Trailer record count 3", "Trailer total quantity of shares 9", ""]).encode(encoding_str_in))
    return buffer.getvalue()

LARGE_LIST = [get_holding_str("L1", index_int, f"{index_int:09d}") for index_int in range(sec_13f.MAX_POSITION_INT + 1)]
HOLDINGS_ZIP_DICT = {
    "2013q2": get_zip_bytes([get_filing_dict("A1", "28-JUN-2013")], [get_holding_str("A1", 1)]),
    # A2: TWO ROWS OF ONE CUSIP, AN OPTION, A BOND. L1: TOO LARGE. N1: A NOTICE WITHOUT HOLDINGS OR SUMMARY. A3: AN AMENDMENT, FILED IN THE LAST EVENING OF THE PERIOD BEFORE
    "2013q3": get_zip_bytes([get_filing_dict("A2", "14-AUG-2013"), get_filing_dict("L1", "14-AUG-2013"), get_filing_dict("N1", "14-AUG-2013", "13F-NT", False), get_filing_dict("A3", "28-JUN-2013", "13F-HR/A")],
                            [get_holding_str("A2", 1), get_holding_str("A2", 2), get_holding_str("A2", 3, "594918104", put_str_in="Put"), get_holding_str("A2", 4, "594918AB1", "PRN"), get_holding_str("GONE", 5),
                             *LARGE_LIST, get_holding_str("A3", 9, "17275R102")], "folder/"),
    "01oct2013-30nov2013": get_zip_bytes([get_filing_dict("A4", "14-NOV-2013")], [get_holding_str("A4", 1)]),
}
FAILS_ZIP_DICT = {
    "201301a": get_fails_bytes(["20130102|037833100|AAPL|10|APPLE INC|500.00", "20130103|037833100|AAPL|12|APPLE INC|.", "20130103|594918104||12|NO TICKER|1.00"]),
    "201301b": get_fails_bytes(["20130116|30303M102|FB|10|CAFÉ INC|30.00", "20130131|30303M102|META|10|CAFÉ INC|31.00"], encoding_str_in="cp1252"),
}

# CLASS: THE FAKE SITE
class FakeSite:
    def __init__(self, holdings_dict_in=None, fails_dict_in=None):
        self.holdings_dict, self.fails_dict = dict(holdings_dict_in or HOLDINGS_ZIP_DICT), dict(fails_dict_in or FAILS_ZIP_DICT)
        self.call_list = []

    def __call__(self, path_str_in):
        self.call_list.append(path_str_in)
        if path_str_in == sec_13f.PAGE_PATH_DICT["holdings"]:
            return "".join(f'<a href="{"https://www.sec.gov" if "q" in name_str else ""}/files/x/{name_str}_form13f.zip">{name_str}</a>' for name_str in reversed(self.holdings_dict)).encode()
        if path_str_in == sec_13f.PAGE_PATH_DICT["fails"]:
            # OLDER FILES ARE LEFT ALONE, AND ONE NAME HAS SEC'S EXTRA ENDING
            return ('<a href="/files/data/cnsfails201212b.zip"><a href="/files/data/cnsp_sec_fails_2004q1.zip">'
                    + "".join(f'<a href="/files/data/cnsfails{name_str}{"_0" if name_str.endswith("b") else ""}.zip">' for name_str in reversed(self.fails_dict))).encode()
        name_str = path_str_in.rsplit("/", 1)[1]
        return self.fails_dict[name_str[8:15]] if name_str.startswith("cnsfails") else self.holdings_dict[name_str.split("_form13f")[0]]

# FUNCTION: RUN ONCE
def run_once(site_in, rawzone_str_in, apply_bool_in=True, run_id_str_in="RUN1", **kwarg_dict):
    return sec_13f.run_dict(run_id_str_in, apply_bool_in, site_in, rawzone_str_in, lambda: pd.Timestamp("2024-07-10 10:00", tz=config.NY_TZ_STR), **kwarg_dict)

# FUNCTION: EXPECT AN ERROR THAT NAMES SOMETHING
def expect_error(function_in, text_str_in):
    try:
        function_in()
    except sec_13f.Sec13fError as error:
        assert text_str_in in str(error), str(error)
        return
    raise AssertionError(f"no error: {text_str_in}")

# TEST: PUBLISH, CLOCKS, WHAT IS KEPT, A SECOND RUN, A NEW PERIOD
def test_publish():
    first_dict = {name_str: HOLDINGS_ZIP_DICT[name_str] for name_str in ("2013q2", "2013q3")}
    site, rawzone_str = FakeSite(first_dict), new_rawzone_str()
    raw_str = f"{rawzone_str}sec_13f/"
    summary_dict = run_once(site, rawzone_str)
    assert [(source_dict["period_fetched_int"], source_dict["period_left_int"]) for source_dict in summary_dict.values()] == [(2, 0), (2, 0)], summary_dict
    count_dict = summary_dict["holdings"]["count_dict"]
    expected_dict = {"submissions_int": 5, "positions_int": 4, "amendment_int": 1, "holding_without_filing_int": 1, "filing_without_summarypage_int": 1, "filing_without_coverpage_int": 0,
                     "filing_too_large_int": 1, "filing_with_positions_int": 3, "holding_int": 1 + 4 + len(LARGE_LIST) + 1, "position_with_odd_cusip_int": 0}
    assert {key_str: count_dict[key_str] for key_str in expected_dict} == expected_dict, count_dict
    submission_pdf = read_sec_table_like_research_pdf(raw_str, "submissions")
    assert list(submission_pdf.columns) == sec_13f.get_published_column_str_list("submissions")
    assert not submission_pdf.isin(["1 Main St"]).any().any(), "an address was published"
    row_dict = submission_pdf.set_index("accession_number").to_dict("index")
    assert row_dict["A2"]["available_ts"] == "2013-08-15 06:00:00-04:00" and row_dict["A2"]["date"] == "2013-08-15" and row_dict["A2"]["periodofreport"] == "2013-06-30"
    assert row_dict["A2"]["filingmanager_name"] == 'Alpha "A" Capital' and row_dict["A2"]["tablevaluetotal"] == "600" and row_dict["N1"]["tablevaluetotal"] == ""
    assert [row_dict["A2"][name_str] for name_str in sec_13f.COUNT_COLUMN_STR_LIST] == ["4", "2", "1"] and row_dict["L1"]["share_cusip_count"] == str(sec_13f.MAX_POSITION_INT + 1)
    position_pdf = read_sec_table_like_research_pdf(raw_str, "positions")
    assert list(position_pdf.columns) == sec_13f.get_published_column_str_list("positions")
    assert position_pdf["accession_number"].tolist() == ["A1", "A3", "A2", "A2"] and set(position_pdf["cusip"]) == {"037833100", "17275R102"}, position_pdf
    cusip_pdf = read_sec_table_like_research_pdf(raw_str, "cusips")
    assert cusip_pdf[["cusip", "symbol", "first_settlement_date", "last_settlement_date", "last_price", "available_ts"]].values.tolist() == [
        ["037833100", "AAPL", "2013-01-02", "2013-01-03", ".", "2013-02-05 06:00:00-05:00"], ["30303M102", "FB", "2013-01-16", "2013-01-16", "30.00", "2013-02-20 06:00:00-05:00"],
        ["30303M102", "META", "2013-01-31", "2013-01-31", "31.00", "2013-02-20 06:00:00-05:00"]], cusip_pdf
    assert cusip_pdf["description"].tolist()[1] == "CAFÉ INC" and summary_dict["fails"]["count_dict"]["fail_without_cusip_or_ticker_int"] == 1
    # NOTHING NEW: ONLY THE TWO PAGES ARE ASKED FOR
    call_int = len(site.call_list)
    run_once(site, rawzone_str, run_id_str_in="RUN2")
    assert len(site.call_list) == call_int + 2
    # A NEW PERIOD, NAMED THE NEW WAY, ADDS FILES AND LEAVES THE OLD ONES AS THEY WERE
    old_bytes = open(f"{raw_str}positions/sec_positions_20130701_20130930.csv", "rb").read()
    site.holdings_dict = dict(HOLDINGS_ZIP_DICT)
    run_once(site, rawzone_str, run_id_str_in="RUN3")
    assert old_bytes == open(f"{raw_str}positions/sec_positions_20130701_20130930.csv", "rb").read()
    assert os.path.exists(f"{raw_str}positions/sec_positions_20131001_20131130.csv") and os.path.exists(f"{rawzone_str}_ingest/downloads/sec_13f/RUN3/01oct2013-30nov2013_form13f.zip")
    passed("publish: clocks, columns, no address, options, bonds and large filings left out but counted, a rerun adds nothing, a new period leaves the old files alone")

# TEST: A DRY RUN WRITES NOTHING; A LIMIT; A FAILED PERIOD LEAVES THE EARLIER ONES PUBLISHED
def test_dry_run_and_stop():
    rawzone_str = new_rawzone_str()
    summary_dict = run_once(FakeSite(), rawzone_str, apply_bool_in=False)
    assert summary_dict["holdings"]["period_fetched_int"] == 2 and summary_dict["holdings"]["period_left_int"] == 3 and not os.listdir(rawzone_str)
    summary_dict = {}
    expect_error(lambda: run_once(FakeSite({**HOLDINGS_ZIP_DICT, "2013q3": b"<html>busy</html>"}), rawzone_str, summary_dict_in=summary_dict), "holdings 20130701_20130930: The answer is not a ZIP")
    assert summary_dict["holdings"]["period_left_int"] == 2 and os.listdir(f"{rawzone_str}sec_13f/submissions") == ["sec_submissions_20130401_20130630.csv"]
    summary_dict = run_once(FakeSite(), rawzone_str, max_periods_int_in=1)
    assert [(source_dict["period_fetched_int"], source_dict["period_left_int"]) for source_dict in summary_dict.values()] == [(1, 1), (1, 1)], summary_dict
    passed("dry run writes nothing; a limit; a stop names the period and keeps those already published")

# TEST: THE BLOCKING CHECKS
def test_checks():
    build = lambda *argument_tuple, **kwarg_dict: lambda: sec_13f.get_holdings_tuple(get_zip_bytes(*argument_tuple, **kwarg_dict), "20130701_20130930")
    good_dict, holding_str = get_filing_dict("A1", "14-AUG-2013"), get_holding_str("A1", 1)
    expect_error(build([good_dict], [holding_str], skip_str_in="INFOTABLE.tsv"), "expected files")
    expect_error(build([good_dict], [holding_str], header_dict_in={"INFOTABLE.tsv": HEADER_DICT["INFOTABLE.tsv"].replace("CUSIP", "ID")}), "cusip")
    expect_error(build([good_dict, good_dict], [holding_str]), "a filing is there twice")
    expect_error(build([good_dict], [holding_str, holding_str]), "a key is there twice")
    expect_error(build([get_filing_dict("A1", "14-OCT-2013")], [holding_str]), "outside the period")
    expect_error(build([get_filing_dict("A1", "")], [holding_str]), "outside the period")
    expect_error(build([good_dict], [holding_str, "half a line"]), "number of fields")
    fails = lambda *argument_tuple: lambda: sec_13f.get_fails_tuple(get_fails_bytes(*argument_tuple), "20130101_20130115")
    good_str = "20130102|037833100|AAPL|10|APPLE INC|500.00"
    # A ZERO BYTE IN A NAME IS TAKEN OUT AND COUNTED, AND THE FILE READS BACK
    table_dict, count_dict = sec_13f.get_fails_tuple(get_fails_bytes(["20130102|037833100|AAPL|10|APPLE\0 INC|500.00"]), "20130101_20130115")
    assert table_dict["cusips"]["description"].tolist() == ["APPLE INC"] and count_dict["zero_byte_int"] == 1
    expect_error(fails([good_str], "A|B"), "another header")
    expect_error(fails([good_str, "half a line"]), "cannot be read")
    expect_error(fails([good_str.replace("201301", "201303")]), "outside its half month")
    # THE PAGES: NO LINK, A HOLE, A PERIOD THAT DOES NOT EXIST
    page = lambda *name_tuple: "".join(f'<a href="/files/x/{name_str}_form13f.zip">' for name_str in name_tuple).encode()
    for page_bytes, text_str in ((b"<html></html>", "layout changed"), (page("2013q2", "2013q4"), "hole or an overlap"), (page("2013q3"), "hole or an overlap"), (page("2013q2", "31jun2013-30sep2013"), "cannot be read")):
        expect_error(lambda: sec_13f.get_period_link_dict(page_bytes, "holdings"), text_str)
    # SEC'S OWN NAMES AROUND THE CHANGE OF 2024, AND THE LAST HALF OF A LEAP-YEAR FEBRUARY
    assert [str(day_ts.date()) for day_ts in sec_13f.get_period_tuple("holdings", "01jan2024-29feb2024")] == ["2024-01-01", "2024-02-29"]
    assert [str(day_ts.date()) for day_ts in sec_13f.get_period_tuple("fails", "202402b")] == ["2024-02-16", "2024-02-29"]
    passed("checks: missing file or column, repeated keys, wrong days, broken lines, pages without links, with a hole or with an odd name")

# TEST: THE SCRIPT WITHOUT THE USER-AGENT STOPS CLEANLY (ONLY WHERE THIS CLONE HAS NONE: A MACHINE'S OWN SETTING WOULD REACH THE REAL SITE)
def test_script():
    if not config.LOCAL_SETTING_DICT.get("sec_user_agent"):
        result = subprocess.run([sys.executable, f"{REPO_PATH_STR}/scripts/ingest/download_sec_13f.py"], cwd=REPO_PATH_STR, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert result.returncode == 1 and "sec_user_agent" in result.stdout and "Traceback" not in result.stderr, (result.stdout, result.stderr)
    passed("script: without the contact setting it stops with a message")

# RUN THE TESTS
if __name__ == "__main__":
    test_publish()
    test_dry_run_and_stop()
    test_checks()
    test_script()
    print("All SEC 13F tests passed ✅")
