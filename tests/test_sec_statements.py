import os
import io
import sys
import tempfile
import zipfile
import subprocess

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
TEST_ROOT_PATH_STR = tempfile.mkdtemp(prefix="so_acc_test_").replace("\\", "/") + "/"
os.makedirs(f"{TEST_ROOT_PATH_STR}store01_rawzone", exist_ok=True)
os.environ["SO_INGEST_TARGET_ROOT"] = TEST_ROOT_PATH_STR
REPO_PATH_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_PATH_STR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
from ingest import config, sec_statements
from contract_reader import read_sec_table_like_research_pdf

"""
SEC Financial Statement Data Sets (a fake site written by this test, in the format of SEC's description; made-up filings, no network)

    python tests/test_sec_statements.py
"""

# FUNCTION: PRINT A PASSED TEST
def passed(name_str_in):
    print(f"✅ {name_str_in}")

# FUNCTION: A NEW, EMPTY RAW ZONE
def new_rawzone_str():
    path_str = tempfile.mkdtemp(prefix="so_acc_case_").replace("\\", "/") + "/store01_rawzone/"
    os.makedirs(path_str)
    return path_str

# DEFINE THE HEADERS (SEC'S ORDER; ADDRESSES AND prevrpt ARE THERE AND MUST NOT BE PUBLISHED)
SUB_HEADER_STR = "\t".join("adsh cik name sic countryba stprba cityba zipba bas1 bas2 baph countryma stprma cityma zipma mas1 mas2 countryinc stprinc ein former changed "
                           "afs wksi fye form period fy fp filed accepted prevrpt detail instance nciks aciks".split())
NUM_HEADER_STR = "\t".join("adsh tag version ddate qtrs uom segments coreg value footnote".split())

# FUNCTION: LINES OF THE TWO FILES
def get_sub_str(adsh_str_in, filed_str_in, accepted_str_in, form_str_in="10-Q", prevrpt_str_in="1"):
    value_dict = {"adsh": adsh_str_in, "cik": "1", "name": 'ALPHA "A" INC', "sic": "3711", "bas1": "1 MAIN ST", "fye": "1231", "form": form_str_in, "period": "20090630",
                  "fy": "2009", "fp": "Q2", "filed": filed_str_in, "accepted": accepted_str_in, "prevrpt": prevrpt_str_in}
    return "\t".join(value_dict.get(name_str, "") for name_str in SUB_HEADER_STR.split("\t"))

def get_num_str(adsh_str_in, tag_str_in="Assets", value_str_in="1000.0000", version_str_in="us-gaap/2009", segments_str_in="", coreg_str_in="", qtrs_str_in="0"):
    return "\t".join([adsh_str_in, tag_str_in, version_str_in, "20090630", qtrs_str_in, "USD", segments_str_in, coreg_str_in, value_str_in, ""])

# FUNCTION: A QUARTER'S ZIP
def get_zip_bytes(sub_list_in, num_list_in, num_header_str_in=NUM_HEADER_STR, skip_str_in=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name_str, header_str, line_list in (("sub.txt", SUB_HEADER_STR, sub_list_in), ("num.txt", num_header_str_in, num_list_in), ("tag.txt", "tag", []), ("pre.txt", "adsh", [])):
            if name_str != skip_str_in:
                archive.writestr(name_str, "\n".join([header_str, *line_list]) + "\n")
    return buffer.getvalue()

# DEFINE THE THREE QUARTERS OF THE FAKE SITE. THE FIRST IS EMPTY, AS SEC'S IS (NEARLY)
Q1_ZIP_BYTES = get_zip_bytes([], [])
Q2_ZIP_BYTES = get_zip_bytes(
    [get_sub_str("B1", "20090511", "2009-05-11 16:21:00.0"), get_sub_str("B2", "20090512", "2009-05-13 07:00:00.0", "10-K/A"), get_sub_str("B3", "20090512", "", "10-KT"),
     get_sub_str("B4", "20090512", "2009-05-12 09:00:00.0", "8-K"), get_sub_str("B5", "20090512", "2009-05-12 09:00:00.0", "20-F")],
    [get_num_str("B1"), get_num_str("B1"), get_num_str("B1", "GrossProfit", "7.5", qtrs_str_in="1"), get_num_str("B1", "GrossProfit", "8", qtrs_str_in="1"),
     get_num_str("B1", "Goodwill"), get_num_str("B1", version_str_in="B1"), get_num_str("B1", "Revenues", segments_str_in="Region=Asia;"),
     get_num_str("B1", "Revenues", coreg_str_in="SUBSIDIARY"), get_num_str("B2", value_str_in=""), get_num_str("B4"), get_num_str("GONE")])
Q3_ZIP_BYTES = get_zip_bytes([get_sub_str("C1", "20090630", "2009-06-30 17:29:00.0")], [get_num_str("C1", "WeightedAverageNumberOfDilutedSharesOutstanding", "5", qtrs_str_in="1")])

# CLASS: THE FAKE SITE
class FakeSite:
    def __init__(self, zip_dict_in=None):
        self.zip_dict = zip_dict_in or {"2009q1": Q1_ZIP_BYTES, "2009q2": Q2_ZIP_BYTES, "2009q3": Q3_ZIP_BYTES}
        self.call_list = []

    def __call__(self, path_str_in):
        self.call_list.append(path_str_in)
        if path_str_in == sec_statements.SEC_PAGE_PATH_STR:
            link_list = [f'<a href="{"https://www.sec.gov" if name_str == "2009q2" else ""}/files/one/data/{name_str}.zip">{name_str}</a>' for name_str in reversed(self.zip_dict)]
            return ("<html>" + "".join(link_list) + '<a href="/files/financial-statement-data-sets.pdf">fields</a></html>').encode()
        return self.zip_dict[path_str_in.rsplit("/", 1)[1].split(".")[0]]

# FUNCTION: RUN ONCE
def run_once(site_in, rawzone_str_in, apply_bool_in=True, run_id_str_in="RUN1", **kwarg_dict):
    return sec_statements.run_dict(run_id_str_in, apply_bool_in, site_in, rawzone_str_in, lambda: pd.Timestamp("2024-07-10 10:00", tz=config.NY_TZ_STR), **kwarg_dict)

# FUNCTION: EXPECT AN ERROR THAT NAMES SOMETHING
def expect_error(function_in, text_str_in):
    try:
        function_in()
    except sec_statements.SecStatementsError as error:
        assert text_str_in in str(error), str(error)
        return
    raise AssertionError(f"no error: {text_str_in}")

# TEST: PUBLISH, CLOCKS, WHAT IS KEPT, A SECOND RUN, A NEW QUARTER
def test_publish():
    site, rawzone_str = FakeSite({"2009q1": Q1_ZIP_BYTES, "2009q2": Q2_ZIP_BYTES}), new_rawzone_str()
    raw_str = f"{rawzone_str}sec_statements/"
    summary_dict = run_once(site, rawzone_str)
    assert (summary_dict["quarter_fetched_int"], summary_dict["quarter_left_int"]) == (2, 0), summary_dict
    count_dict = summary_dict["count_dict"]
    assert (count_dict["submissions_int"], count_dict["amendment_int"], count_dict["unreadable_acceptance_int"], count_dict["accepted_after_filing_date_int"]) == (3, 1, 1, 1), count_dict
    assert (count_dict["numbers_int"], count_dict["number_repeated_int"], count_dict["number_conflicting_int"], count_dict["number_empty_int"]) == (4, 1, 2, 1), count_dict
    assert (count_dict["filing_with_assets_int"], count_dict["filing_with_gross_profit_int"], count_dict["filing_with_sales_int"]) == (2, 1, 0), count_dict
    submission_pdf = read_sec_table_like_research_pdf(raw_str, "submissions")
    assert list(submission_pdf.columns) == sec_statements.get_published_column_str_list("submissions") and "prevrpt" not in submission_pdf
    # B1: THE NEXT MORNING. B2: ACCEPTED A DAY AFTER ITS FILING DATE, SO A DAY LATER. B3: NO ACCEPTANCE TIME, SO THE FILING DATE
    clock_dict = dict(zip(submission_pdf["adsh"], submission_pdf["available_ts"]))
    assert clock_dict == {"B1": "2009-05-12 06:00:00-04:00", "B2": "2009-05-14 06:00:00-04:00", "B3": "2009-05-13 06:00:00-04:00"}, clock_dict
    assert set(submission_pdf["name"]) == {'ALPHA "A" INC'} and set(submission_pdf["form"]) == {"10-Q", "10-K/A", "10-KT"}
    assert not submission_pdf.isin(["1 MAIN ST"]).any().any(), "an address was published"
    number_pdf = read_sec_table_like_research_pdf(raw_str, "numbers")
    assert list(number_pdf.columns) == sec_statements.get_published_column_str_list("numbers")
    assert sorted(zip(number_pdf["adsh"], number_pdf["tag"], number_pdf["value"])) == [("B1", "Assets", "1000.0000"), ("B1", "GrossProfit", "7.5"), ("B1", "GrossProfit", "8"), ("B2", "Assets", "")]
    assert set(number_pdf.loc[number_pdf["adsh"] == "B2", "available_ts"]) == {"2009-05-14 06:00:00-04:00"}
    # NOTHING NEW: ONLY THE PAGE IS ASKED FOR
    call_int = len(site.call_list)
    assert run_once(site, rawzone_str, run_id_str_in="RUN2")["quarter_fetched_int"] == 0 and len(site.call_list) == call_int + 1
    # A NEW QUARTER ADDS FILES AND LEAVES THE OLD ONES AS THEY WERE. C1 IS FROM THE LAST DAY OF Q2 AND IN THE ZIP OF Q3
    old_bytes = open(f"{raw_str}numbers/sec_numbers_2009q2.csv", "rb").read()
    site.zip_dict["2009q3"] = Q3_ZIP_BYTES
    run_once(site, rawzone_str, run_id_str_in="RUN3")
    assert old_bytes == open(f"{raw_str}numbers/sec_numbers_2009q2.csv", "rb").read() and len(read_sec_table_like_research_pdf(raw_str, "submissions")) == 4
    assert open(f"{rawzone_str}_ingest/downloads/sec_statements/RUN3/2009q3.zip", "rb").read() == Q3_ZIP_BYTES
    passed("publish: clocks, only the chosen forms and lines, no hindsight flag, no address, an empty first quarter, a rerun adds nothing")

# TEST: A DRY RUN WRITES NOTHING AND LOOKS AT THE OLDEST AND THE NEWEST; A FAILED QUARTER LEAVES THE EARLIER ONES PUBLISHED
def test_dry_run_and_stop():
    site, rawzone_str = FakeSite(), new_rawzone_str()
    summary_dict = run_once(site, rawzone_str, apply_bool_in=False)
    assert summary_dict["quarter_fetched_int"] == 2 and summary_dict["quarter_left_int"] == 3 and not os.listdir(rawzone_str)
    assert [path_str[-10:] for path_str in site.call_list[1:]] == ["2009q1.zip", "2009q3.zip"]
    summary_dict = {}
    expect_error(lambda: run_once(FakeSite({"2009q1": Q1_ZIP_BYTES, "2009q2": b"<html>busy</html>"}), rawzone_str, summary_dict_in=summary_dict), "not a ZIP")
    assert summary_dict["quarter_fetched_int"] == 1 and summary_dict["quarter_left_int"] == 1
    assert os.listdir(f"{rawzone_str}sec_statements/submissions") == ["sec_submissions_2009q1.csv"]
    passed("dry run writes nothing; a stop keeps the quarters already published")

# TEST: THE BLOCKING CHECKS
def test_checks():
    now_ts = pd.Timestamp("2024-07-10 10:00", tz=config.NY_TZ_STR)
    build = lambda *args, **kwargs: lambda: sec_statements.get_quarter_tuple(get_zip_bytes(*args, **kwargs), "2009q2", "RUN1", now_ts)
    sub_str, num_str = get_sub_str("B1", "20090511", "2009-05-11 16:21:00.0"), get_num_str("B1")
    expect_error(build([sub_str], [num_str], skip_str_in="num.txt"), "expected files")
    expect_error(build([sub_str], [num_str], NUM_HEADER_STR.replace("segments", "other")), "segments")
    expect_error(build([sub_str, sub_str], [num_str]), "twice")
    for filed_str in ("20100511", "20090701", ""):
        expect_error(build([get_sub_str("B1", filed_str, "")], [num_str]), "outside the quarter")
    expect_error(build([sub_str], [num_str, "half a line"]), "number of fields")
    # ONE BAD LINE IN 2,000 IS DROPPED AND COUNTED
    count_dict = build([sub_str], [get_num_str("B1", value_str_in=str(index_int)) for index_int in range(2000)] + ["half a line"])()[1]
    assert count_dict["dropped_line_count_int"] == 1 and count_dict["numbers_int"] == 2000
    # MANY FILINGS WITHOUT TOTAL ASSETS: THE FILTER NO LONGER FITS THE FILE (HERE: "NULL" WRITTEN OUT)
    many_list = [get_sub_str(f"D{index_int}", "20090511", "") for index_int in range(100)]
    expect_error(build(many_list, [get_num_str(f"D{index_int}", coreg_str_in="NULL") for index_int in range(100)]), "format changed")
    assert build(many_list, [get_num_str(f"D{index_int}") for index_int in range(50)])()[1]["filing_with_assets_int"] == 50
    # THE PAGE: NO LINK, A HOLE
    expect_error(lambda: sec_statements.get_quarter_link_dict(b"<html></html>"), "layout changed")
    page_str = "".join(f'<a href="/files/x/{name_str}.zip">' for name_str in ("2009q1", "2009q3"))
    expect_error(lambda: sec_statements.get_quarter_link_dict(page_str.encode()), "2 quarters where 3")
    passed("checks: missing file or column, repeated filing, wrong filing date, broken lines, a changed format, a page without links or with a hole")

# TEST: THE INCOME TABLE, FROM THE KEPT ZIPS
def test_income():
    num_list = [get_num_str("B1"), get_num_str("B1", "OperatingIncomeLoss", "5", qtrs_str_in="1"), get_num_str("B1", "OperatingIncomeLoss", "5", qtrs_str_in="1"),
                get_num_str("B1", "NetIncomeLoss", "3", qtrs_str_in="1"), get_num_str("B1", "NetIncomeLoss", "4", qtrs_str_in="1"), get_num_str("B2", "InterestExpense", "", qtrs_str_in="1"),
                get_num_str("B1", "EarningsPerShareDiluted", "0.1", segments_str_in="Class=A;"), get_num_str("B1", "EarningsPerShareDiluted", "0.2", version_str_in="B1"),
                get_num_str("B4", "OperatingIncomeLoss", "9")]
    zip_bytes = get_zip_bytes([get_sub_str("B1", "20090511", "2009-05-11 16:21:00.0"), get_sub_str("B2", "20090512", "2009-05-13 07:00:00.0", "10-K/A"), get_sub_str("B4", "20090512", "", "8-K")], num_list)
    rawzone_str = new_rawzone_str()
    run_income = lambda apply_bool_in, **kwarg_dict: sec_statements.run_income_dict("RUN2", apply_bool_in, rawzone_str, **kwarg_dict)
    expect_error(lambda: run_income(True), "No quarter is published")
    site = FakeSite({"2009q1": Q1_ZIP_BYTES, "2009q2": zip_bytes})
    run_once(site, rawzone_str)
    raw_str, log_file_str = f"{rawzone_str}sec_statements/", f"{rawzone_str}sec_statements_staging/income_log.csv"
    before_dict = {name_str: open(f"{raw_str}{name_str}", "rb").read() for name_str in ("numbers/sec_numbers_2009q2.csv", "submissions/sec_submissions_2009q2.csv")}
    # A DRY RUN WRITES NOTHING
    assert run_income(False)["quarter_read_int"] == 2 and not os.path.exists(f"{raw_str}income") and not os.path.exists(log_file_str)
    summary_dict = run_income(True)
    assert (summary_dict["quarter_read_int"], summary_dict["quarter_left_int"]) == (2, 0), summary_dict
    count_dict = summary_dict["count_dict"]
    assert (count_dict["income_int"], count_dict["number_repeated_int"], count_dict["number_conflicting_int"], count_dict["number_empty_int"]) == (4, 1, 2, 1), count_dict
    assert (count_dict["filing_with_operating_profit_int"], count_dict["filing_with_net_income_int"], count_dict["filing_with_diluted_eps_int"]) == (1, 1, 0), count_dict
    income_pdf = read_sec_table_like_research_pdf(raw_str, "income")
    assert list(income_pdf.columns) == sec_statements.get_published_column_str_list("income")
    # THE CLOCK OF THE FILING: B2 WAS ACCEPTED A DAY AFTER ITS FILING DATE
    assert dict(zip(income_pdf["adsh"], income_pdf["available_ts"])) == {"B1": "2009-05-12 06:00:00-04:00", "B2": "2009-05-14 06:00:00-04:00"}
    assert set(income_pdf["ingest_run_id"]) == {"RUN2"} and set(income_pdf["date"]) == {"2009-05-12", "2009-05-14"}
    assert before_dict == {name_str: open(f"{raw_str}{name_str}", "rb").read() for name_str in before_dict}, "a published file changed"
    # A RERUN ADDS NOTHING; A NEW QUARTER IS ADDED; A CHANGED OR MISSING ZIP STOPS THE RUN
    assert run_income(True)["quarter_read_int"] == 0
    site.zip_dict["2009q3"] = Q3_ZIP_BYTES
    run_once(site, rawzone_str, run_id_str_in="RUN3")
    kept_file_str = f"{rawzone_str}_ingest/downloads/sec_statements/RUN3/2009q3.zip"
    with open(kept_file_str, "wb") as file:
        file.write(Q1_ZIP_BYTES)
    expect_error(lambda: run_income(True), "SHA-256 differs")
    os.remove(kept_file_str)
    expect_error(lambda: run_income(True), "not where the log says")
    with open(kept_file_str, "wb") as file:
        file.write(Q3_ZIP_BYTES)
    assert run_income(True)["quarter_read_int"] == 1 and len(pd.read_csv(log_file_str)) == 3
    # MANY FILINGS WITHOUT A NET INCOME: THE FILTER DOES NOT FIT THE FILE
    many_pdf = pd.DataFrame({"adsh": [f"D{index_int}" for index_int in range(100)], "date": "2009-05-12", "available_ts": "x", "first_seen_ts": "x"})
    expect_error(lambda: sec_statements.get_income_tuple(get_zip_bytes([], [get_num_str("D1", "NetIncomeLoss")]), many_pdf, "RUN2"), "does not fit")
    passed("income table: from the kept ZIPs, the filing's clock, other files untouched, a rerun adds nothing, a wrong ZIP stops")

# TEST: THE SCRIPT WITHOUT THE USER-AGENT STOPS CLEANLY (ONLY WHERE THIS CLONE HAS NONE: A MACHINE'S OWN SETTING WOULD REACH THE REAL SITE)
def test_script():
    if not config.LOCAL_SETTING_DICT.get("sec_user_agent"):
        result = subprocess.run([sys.executable, f"{REPO_PATH_STR}/scripts/ingest/download_sec_statements.py"], cwd=REPO_PATH_STR, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert result.returncode == 1 and "sec_user_agent" in result.stdout and "Traceback" not in result.stderr, (result.stdout, result.stderr)
    # THE INCOME SCRIPT NEEDS NO SETTING; HERE NOTHING IS PUBLISHED YET
    result = subprocess.run([sys.executable, f"{REPO_PATH_STR}/scripts/ingest/extract_sec_income.py"], cwd=REPO_PATH_STR, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                            capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 1 and "No quarter is published" in result.stdout and "Traceback" not in result.stderr, (result.stdout, result.stderr)
    passed("scripts: stop cleanly without the user agent, or without a published quarter")

# RUN THE TESTS
if __name__ == "__main__":
    test_publish()
    test_dry_run_and_stop()
    test_checks()
    test_income()
    test_script()
    print("All SEC financial statement tests passed ✅")
