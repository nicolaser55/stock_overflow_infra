import os
import io
import sys
import tempfile
import zipfile
import subprocess

# POINT THE INGEST TO A TEMPORARY TARGET ROOT BEFORE IT IS IMPORTED (NEVER A REAL DATA FOLDER)
TEST_ROOT_PATH_STR = tempfile.mkdtemp(prefix="so_sec_test_").replace("\\", "/") + "/"
os.makedirs(f"{TEST_ROOT_PATH_STR}store01_rawzone", exist_ok=True)
os.environ["SO_INGEST_TARGET_ROOT"] = TEST_ROOT_PATH_STR
REPO_PATH_STR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_PATH_STR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
from ingest import config, sec_insider
from contract_reader import read_sec_insider_like_research_pdf

"""
SEC Insider Transactions (a fake site written by this test, in the format of SEC's readme; made-up filings, no network)

    python tests/test_sec_insider.py
"""

# FUNCTION: PRINT A PASSED TEST
def passed(name_str_in):
    print(f"✅ {name_str_in}")

# FUNCTION: A NEW, EMPTY RAW ZONE
def new_rawzone_str():
    path_str = tempfile.mkdtemp(prefix="so_sec_case_").replace("\\", "/") + "/store01_rawzone/"
    os.makedirs(path_str)
    return path_str

# DEFINE THE HEADERS (SEC'S ORDER; FOOTNOTE COLUMNS AND ADDRESSES ARE THERE AND MUST NOT BE PUBLISHED)
SUBMISSION_HEADER_STR = ("ACCESSION_NUMBER\tFILING_DATE\tPERIOD_OF_REPORT\tDATE_OF_ORIG_SUB\tNO_SECURITIES_OWNED\tNOT_SUBJECT_SEC16\tFORM3_HOLDING_REPORTED\t"
                         "FORM4_TRANS_REPORTED\tDOCUMENT_TYPE\tISSUERCIK\tISSUERNAME\tISSUERTRADINGSYMBOL\tREMARKS")
OWNER_HEADER_STR = ("ACCESSION_NUMBER\tRPTOWNERCIK\tRPTOWNERNAME\tRPTOWNER_RELATIONSHIP\tRPTOWNER_TITLE\tRPTOWNER_TXT\tRPTOWNER_STREET1\tRPTOWNER_STREET2\t"
                    "RPTOWNER_CITY\tRPTOWNER_STATE\tRPTOWNER_ZIPCODE\tRPTOWNER_STATE_DESC\tFILE_NUMBER")
TRANSACTION_HEADER_STR = ("ACCESSION_NUMBER\tNONDERIV_TRANS_SK\tSECURITY_TITLE\tSECURITY_TITLE_FN\tTRANS_DATE\tTRANS_DATE_FN\tDEEMED_EXECUTION_DATE\t"
                          "DEEMED_EXECUTION_DATE_FN\tTRANS_FORM_TYPE\tTRANS_CODE\tEQUITY_SWAP_INVOLVED\tEQUITY_SWAP_TRANS_CD_FN\tTRANS_TIMELINESS\t"
                          "TRANS_TIMELINESS_FN\tTRANS_SHARES\tTRANS_SHARES_FN\tTRANS_PRICEPERSHARE\tTRANS_PRICEPERSHARE_FN\tTRANS_ACQUIRED_DISP_CD\t"
                          "TRANS_ACQUIRED_DISP_CD_FN\tSHRS_OWND_FOLWNG_TRANS\tSHRS_OWND_FOLWNG_TRANS_FN\tVALU_OWND_FOLWNG_TRANS\t"
                          "VALU_OWND_FOLWNG_TRANS_FN\tDIRECT_INDIRECT_OWNERSHIP\tDIRECT_INDIRECT_OWNERSHIP_FN\tNATURE_OF_OWNERSHIP\tNATURE_OF_OWNERSHIP_FN")

# FUNCTION: LINES OF THE THREE FILES
def get_submission_str(accession_str_in, filing_str_in, form_str_in="4", ticker_str_in="AAA"):
    return f"{accession_str_in}\t{filing_str_in}\t30-MAR-2006\t\t\t0\t\t\t{form_str_in}\t0000000001\tAlpha \"A\" Inc\t{ticker_str_in}\t"

def get_owner_str(accession_str_in, owner_str_in="0000000101"):
    return f"{accession_str_in}\t{owner_str_in}\tDoe Jane\tDIRECTOR,OFFICER\tCEO\t\t1 Main St\t\tTown\tNY\t10001\t\t001-00001"

def get_transaction_str(accession_str_in, key_str_in, date_str_in="30-MAR-2006"):
    return (f"{accession_str_in}\t{key_str_in}\tCommon Stock\t\t{date_str_in}\t\t\t\t4\tP\t0\t\t\t\t1000.00\t\t20.50\tF1\tA\t\t5000.00\t\t\t\tD\t\t\t")

# FUNCTION: A QUARTER'S ZIP
def get_zip_bytes(submission_list_in, owner_list_in, transaction_list_in, submission_header_str_in=SUBMISSION_HEADER_STR, skip_str_in=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name_str, header_str, line_list in (("SUBMISSION.tsv", submission_header_str_in, submission_list_in), ("REPORTINGOWNER.tsv", OWNER_HEADER_STR, owner_list_in),
                                                ("NONDERIV_TRANS.tsv", TRANSACTION_HEADER_STR, transaction_list_in), ("FOOTNOTES.tsv", "X", [])):
            if name_str != skip_str_in:
                archive.writestr(name_str, "\n".join([header_str, *line_list]) + "\n")
    return buffer.getvalue()

# DEFINE THE TWO QUARTERS OF THE FAKE SITE. A5 WAS SENT ON THE LAST EVENING OF Q1: SEC PUTS IT IN THE ZIP OF Q2
Q1_ZIP_BYTES = get_zip_bytes([get_submission_str("A1", "31-JAN-2006"), get_submission_str("A2", "10-MAR-2006", "4/A"), get_submission_str("A3", "10-MAR-2006", ticker_str_in="NONE")],
                             [get_owner_str("A1"), get_owner_str("A1", "0000000102"), get_owner_str("A2"), get_owner_str("A3")],
                             [get_transaction_str("A1", "1"), get_transaction_str("A1", "2", "30-MAR-0006"), get_transaction_str("A2", "3"), get_transaction_str("GONE", "4")])
Q2_ZIP_BYTES = get_zip_bytes([get_submission_str("A5", "31-MAR-2006") + "\t1", get_submission_str("A6", "03-APR-2006") + "\t"], [get_owner_str("A5"), get_owner_str("A6")],
                             [get_transaction_str("A5", "9")], SUBMISSION_HEADER_STR + "\tAFF10B5ONE")

# CLASS: THE FAKE SITE (THE FOLDER OF THE SECOND LINK DIFFERS, AS ON THE REAL PAGE)
class FakeSite:
    def __init__(self, zip_dict_in=None):
        self.zip_dict = zip_dict_in or {"2006q1": Q1_ZIP_BYTES, "2006q2": Q2_ZIP_BYTES}
        self.call_list = []

    def __call__(self, path_str_in):
        self.call_list.append(path_str_in)
        if path_str_in == sec_insider.SEC_PAGE_PATH_STR:
            link_list = [f'<a href="/files/{"other" if name_str == "2006q2" else "one"}/data/{name_str}_form345.zip">{name_str}</a>' for name_str in reversed(self.zip_dict)]
            return ("<html>" + "".join(link_list) + '<a href="/files/readme.pdf">readme</a></html>').encode()
        return self.zip_dict[path_str_in.rsplit("/", 1)[1].split("_")[0]]

# FUNCTION: RUN ONCE
def run_once(site_in, rawzone_str_in, apply_bool_in=True, run_id_str_in="RUN1", **kwarg_dict):
    return sec_insider.run_dict(run_id_str_in, apply_bool_in, site_in, rawzone_str_in, lambda: pd.Timestamp("2024-07-10 10:00", tz=config.NY_TZ_STR), **kwarg_dict)

# FUNCTION: EXPECT AN ERROR THAT NAMES SOMETHING
def expect_error(function_in, text_str_in):
    try:
        function_in()
    except sec_insider.SecInsiderError as error:
        assert text_str_in in str(error), str(error)
        return
    raise AssertionError(f"no error: {text_str_in}")

# TEST: PUBLISH, CLOCKS, COLUMNS, A SECOND RUN, A NEW QUARTER
def test_publish():
    site, rawzone_str = FakeSite({"2006q1": Q1_ZIP_BYTES}), new_rawzone_str()
    raw_str = f"{rawzone_str}sec_insider/"
    summary_dict = run_once(site, rawzone_str)
    assert (summary_dict["quarter_fetched_int"], summary_dict["quarter_left_int"]) == (1, 0), summary_dict
    count_dict = summary_dict["count_dict"]
    assert count_dict["submissions_int"] == 3 and count_dict["amendment_int"] == 1 and count_dict["filing_without_ticker_int"] == 1, count_dict
    assert count_dict["transactions_int"] == 3 and count_dict["transactions_without_filing_int"] == 1 and count_dict["unreadable_date_int"] == 1, count_dict
    submission_pdf = read_sec_insider_like_research_pdf(raw_str, "submissions")
    assert list(submission_pdf.columns) == sec_insider.get_published_column_str_list("submissions")
    # A FILING OF 31 JANUARY IS USABLE FROM 06:00 NEW YORK THE NEXT DAY; THE QUOTES IN THE NAME ARE KEPT
    assert submission_pdf.loc[0, ["filing_date", "available_ts", "date"]].tolist() == ["2006-01-31", "2006-02-01 06:00:00-05:00", "2006-02-01"]
    assert submission_pdf.loc[0, "issuername"] == 'Alpha "A" Inc' and submission_pdf.loc[0, "issuercik"] == "0000000001"
    assert submission_pdf["document_type"].tolist() == ["4", "4/A", "4"] and set(submission_pdf["aff10b5one"]) == {""}
    transaction_pdf = read_sec_insider_like_research_pdf(raw_str, "transactions")
    assert transaction_pdf.loc[0, ["trans_date", "trans_shares", "trans_pricepershare"]].tolist() == ["2006-03-30", "1000.00", "20.50"]
    assert transaction_pdf.loc[1, "trans_date"] == "" and set(transaction_pdf["vintage_kind"]) == {"rule_based_backfill"}
    owner_pdf = read_sec_insider_like_research_pdf(raw_str, "owners")
    assert len(owner_pdf) == 4 and not owner_pdf.isin(["1 Main St", "10001"]).any().any(), "an address was published"
    # NOTHING NEW: ONLY THE PAGE IS ASKED FOR
    call_int = len(site.call_list)
    assert run_once(site, rawzone_str, run_id_str_in="RUN2")["quarter_fetched_int"] == 0 and len(site.call_list) == call_int + 1
    # A NEW QUARTER ADDS FILES AND LEAVES THE OLD ONES AS THEY WERE
    old_bytes = open(f"{raw_str}submissions/sec_submissions_2006q1.csv", "rb").read()
    site.zip_dict["2006q2"] = Q2_ZIP_BYTES
    run_once(site, rawzone_str, run_id_str_in="RUN3")
    assert old_bytes == open(f"{raw_str}submissions/sec_submissions_2006q1.csv", "rb").read()
    submission_pdf = read_sec_insider_like_research_pdf(raw_str, "submissions")
    assert submission_pdf["accession_number"].tolist() == ["A1", "A2", "A3", "A5", "A6"] and submission_pdf["aff10b5one"].tolist() == ["", "", "", "1", ""]
    assert submission_pdf.loc[4, "available_ts"] == "2006-04-04 06:00:00-04:00"
    assert os.path.exists(f"{rawzone_str}_ingest/downloads/sec_insider/RUN3/2006q2_form345.zip")
    passed("publish: clocks, columns, no address, amendments kept, rerun adds nothing, a new quarter leaves the old files alone")

# TEST: A DRY RUN WRITES NOTHING; A FAILED QUARTER LEAVES THE EARLIER ONES PUBLISHED
def test_dry_run_and_stop():
    rawzone_str = new_rawzone_str()
    summary_dict = run_once(FakeSite(), rawzone_str, apply_bool_in=False)
    assert summary_dict["quarter_fetched_int"] == 1 and summary_dict["quarter_left_int"] == 2 and not os.listdir(rawzone_str)
    summary_dict = {}
    expect_error(lambda: run_once(FakeSite({"2006q1": Q1_ZIP_BYTES, "2006q2": b"<html>busy</html>"}), rawzone_str, summary_dict_in=summary_dict), "not a ZIP")
    assert summary_dict["quarter_fetched_int"] == 1 and summary_dict["quarter_left_int"] == 1
    assert os.listdir(f"{rawzone_str}sec_insider/submissions") == ["sec_submissions_2006q1.csv"]
    passed("dry run writes nothing; a stop keeps the quarters already published")

# TEST: THE BLOCKING CHECKS
def test_checks():
    now_ts = pd.Timestamp("2024-07-10 10:00", tz=config.NY_TZ_STR)
    build = lambda zip_bytes: lambda: sec_insider.get_quarter_tuple(zip_bytes, "2006q1", "RUN1", now_ts)
    good_line_str, owner_str, transaction_str = get_submission_str("A1", "31-JAN-2006"), get_owner_str("A1"), get_transaction_str("A1", "1")
    expect_error(build(get_zip_bytes([good_line_str], [owner_str], [transaction_str], skip_str_in="NONDERIV_TRANS.tsv")), "expected files")
    expect_error(build(get_zip_bytes([good_line_str], [owner_str], [transaction_str], SUBMISSION_HEADER_STR.replace("ISSUERCIK", "CIK"))), "issuercik")
    expect_error(build(get_zip_bytes([good_line_str, good_line_str], [owner_str], [transaction_str])), "key is there twice")
    expect_error(build(get_zip_bytes([get_submission_str("A1", "31-JAN-2007")], [owner_str], [transaction_str])), "outside the quarter")
    expect_error(build(get_zip_bytes([get_submission_str("A1", "")], [owner_str], [transaction_str])), "outside the quarter")
    expect_error(build(get_zip_bytes([good_line_str, "half a line"], [owner_str], [transaction_str])), "number of fields")
    # ONE BAD LINE IN 2,000 IS DROPPED AND COUNTED
    many_list = [get_transaction_str("A1", str(index_int)) for index_int in range(2000)] + ["half a line"]
    count_dict = sec_insider.get_quarter_tuple(get_zip_bytes([good_line_str], [owner_str], many_list), "2006q1", "RUN1", now_ts)[1]
    assert count_dict["dropped_line_count_int"] == 1 and count_dict["transactions_int"] == 2000
    # THE PAGE: NO LINK, A HOLE
    expect_error(lambda: sec_insider.get_quarter_link_dict(b"<html></html>"), "layout changed")
    page_str = "".join(f'<a href="/files/x/{name_str}_form345.zip">' for name_str in ("2006q1", "2006q3"))
    expect_error(lambda: sec_insider.get_quarter_link_dict(page_str.encode()), "2 quarters where 3")
    passed("checks: missing file or column, repeated key, wrong filing date, broken lines, a page without links or with a hole")

# TEST: THE USER-AGENT IS REQUIRED, SENT, AND NEVER IN A MESSAGE
def test_user_agent():
    fake_agent_str = "Test Name test@example.com"
    for setting_dict in ({}, {"sec_user_agent": ""}, {"sec_user_agent": "no address"}):
        expect_error(lambda: sec_insider.get_user_agent_str(setting_dict), "sec_user_agent")
    assert sec_insider.get_user_agent_str({"sec_user_agent": fake_agent_str}) == fake_agent_str
    saved_tuple = sec_insider.urllib.request.urlopen, sec_insider.RETRY_WAIT_SECONDS_LIST, sec_insider.REQUEST_GAP_SECONDS
    header_list = []
    def fake_urlopen(code_list_in):
        def urlopen(request_in, timeout=None):
            header_list.append(request_in.get_header("User-agent"))
            code_int = code_list_in.pop(0)
            if code_int == 200:
                return io.BytesIO(b"body")
            raise sec_insider.urllib.error.HTTPError(request_in.full_url, code_int, fake_agent_str, {}, io.BytesIO(b""))
        return urlopen
    try:
        sec_insider.RETRY_WAIT_SECONDS_LIST, sec_insider.REQUEST_GAP_SECONDS = [0, 0], 0
        getter = sec_insider.SecGetter(fake_agent_str)
        sec_insider.urllib.request.urlopen = fake_urlopen([503, 429, 200])
        assert getter("/x") == b"body" and header_list == [fake_agent_str] * 3
        for code_list, text_str in (([403], "HTTP 403"), ([503, 503, 503], "HTTP 503")):
            sec_insider.urllib.request.urlopen = fake_urlopen(code_list)
            try:
                getter("/x")
                raise AssertionError(code_list)
            except sec_insider.SecInsiderError as error:
                assert text_str in str(error) and "example.com" not in str(error), str(error)
    finally:
        sec_insider.urllib.request.urlopen, sec_insider.RETRY_WAIT_SECONDS_LIST, sec_insider.REQUEST_GAP_SECONDS = saved_tuple
    # THE SCRIPT WITHOUT THE SETTING STOPS CLEANLY (ONLY WHERE THIS CLONE HAS NONE: A MACHINE'S OWN SETTING WOULD REACH THE REAL SITE)
    if not config.LOCAL_SETTING_DICT.get("sec_user_agent"):
        result = subprocess.run([sys.executable, f"{REPO_PATH_STR}/scripts/ingest/download_sec_insider.py"], cwd=REPO_PATH_STR, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert result.returncode == 1 and "sec_user_agent" in result.stdout and "Traceback" not in result.stderr, (result.stdout, result.stderr)
    passed("user agent: required, sent, never in a message; busy answers tried again, a refusal stops")

# RUN THE TESTS
if __name__ == "__main__":
    test_publish()
    test_dry_run_and_stop()
    test_checks()
    test_user_agent()
    print("All SEC insider tests passed ✅")
