import os
import re
import json
import time
import shutil
import hashlib
import pandas as pd
# IMPORT THE CONFIGURATION, THE IBKR CLIENT AND THE NEWS REQUESTS
from ingest import config
from ingest.ibkr_news import get_news_utc_ts, get_broadtape_contract, HEADLINE_LIMIT_INT

"""
IBKR News Collector: headlines and article bodies, add-only (docs/DATA_CONTRACT.md, version 4; docs/TEXT_DATA_PIPELINE.md section 5)

What one run does (scripts/ingest/download_ibkr_news.py --apply; hourly through the scheduled tasks):
    1. merges any staging file a stopped run left behind (its items keep the first_seen_ts they were received with);
    2. pulls headlines from each provider's broadtape contract (Briefing.com BRFG only, decided 2026-12-11), newest first, paging back
       until it overlaps what raw already holds by a day; with nothing stored yet, until IBKR's history ends (the backfill);
    3. writes the new rows to staging (flushed to disk), adds them to raw, and moves the staging file to merged/;
    4. fetches the bodies of the newest headlines that have none yet, at most MAX_BODY_COUNT_INT (or MAX_BODY_MINUTES) a run, written to
       staging as they arrive, then added to raw the same way. The bodies of the backfill so arrive over the first hourly runs.

Rows (JSON Lines, UTF-8, one object per line; text exactly as IBKR sent it):
    headlines   ibkr_news/headlines/news_headlines_YYYYMMDD.jsonl   one file per New York date of first_seen_ts
    bodies      ibkr_news/bodies/news_bodies_YYYYMMDD.jsonl         one file per New York date of body_first_seen_ts

Add-only: a row is never edited or removed. (provider_code, article_id) with the same headline as its latest row is skipped; a different
headline is a new row whose revision_of is the first_seen_ts of the row it differs from. One body per article: never fetched again.

Paging (measured 2026-12-11 by the probes): an end date alone is ignored; a start date alone returns the items BEFORE it, newest first.
The depth probe's cursors fit New York time (assumed, not documented), so each next cursor is the oldest item's New York time plus
PAGE_OVERLAP_HOURS: wide enough whether IBKR reads it as New York or UTC. A next page that does not reach back to the previous oldest item is a gap: counted, and the run ends "with problems".

Nothing here prints a headline, a body, an IBKR error text, or a date: counts and codes only.
"""

"""
Settings
"""

# DEFINE THE PROVIDERS, EACH READ THROUGH ITS BROADTAPE CONTRACT (ingest.ibkr_news.get_broadtape_contract: "BRFG:BRFG_ALL", NEWS, BRFG):
# ONLY BRFG HAS VOLUME (PROBES OF 2026-12-11)
NEWS_SOURCE_DICT = {"BRFG": {"symbol_str": "BRFG:BRFG_ALL"}}
# DEFINE THE FOLDERS (THE RAW ONES ARE THE INTERFACE WITH THE RESEARCH: docs/DATA_CONTRACT.md)
NEWS_RAW_FOLDER_NAME_STR = "ibkr_news"
NEWS_STAGING_FOLDER_NAME_STR = "ibkr_news_staging"
HEADLINE_SUBFOLDER_STR, BODY_SUBFOLDER_STR = "headlines", "bodies"
HEADLINE_FILE_PREFIX_STR, BODY_FILE_PREFIX_STR = "news_headlines_", "news_bodies_"
# DEFINE THE LOCK
NEWS_LOCK_NAME_STR = "ibkr_news"
# DEFINE THE CLIENT ID (NOT THE BAR DOWNLOADER'S, SO A SCHEDULED PULL AND A DOWNLOAD BY HAND CAN BE CONNECTED TOGETHER)
NEWS_CLIENT_ID_INT = int(config.LOCAL_SETTING_DICT.get("ibkr_news_client_id", 11))
# DEFINE THE PAGING: OVERLAP OF EACH NEXT CURSOR, MOST PAGES OF ONE PULL, HOW FAR A PULL REACHES BELOW THE NEWEST STORED ITEM
PAGE_OVERLAP_HOURS = 6
MAX_PAGE_COUNT_INT = 400
STORED_OVERLAP_HOURS = 24
# DEFINE THE RETRIES OF ONE REQUEST (TIMEOUT, ERROR, PACING) AND THE WAIT AFTER A PACING ANSWER
REQUEST_ATTEMPT_COUNT_INT = 3
PACING_WAIT_SECONDS = 30
# DEFINE THE BODIES OF ONE RUN: AT MOST THIS MANY, FOR AT MOST THIS LONG (THE SCHEDULED WRAPPER STOPS A RUN AT 50 MINUTES)
MAX_BODY_COUNT_INT = 2000
MAX_BODY_MINUTES = 35
# DEFINE HOW MANY TIMES A BODY MAY FAIL BEFORE IT IS NO LONGER ASKED FOR (REPORTED AS GIVEN UP)
BODY_FAILURE_LIMIT_INT = 3
# DEFINE THE TIMESTAMP FORMAT (NEW YORK TIME WITH OFFSET, AS THE BAR FILES) AND IBKR'S CURSOR FORMAT
TS_FORMAT_STR = "%Y-%m-%d %H:%M:%S%z"
CURSOR_FORMAT_STR = "%Y-%m-%d %H:%M:%S"
# DEFINE THE COLUMNS (KEY ORDER IN EVERY LINE)
HEADLINE_FIELD_LIST = ["provider_code", "article_id", "published_ts", "first_seen_ts", "date", "collection_mode", "scope", "headline", "revision_of",
                       "headline_sha256", "run_id"]
BODY_FIELD_LIST = ["provider_code", "article_id", "body_first_seen_ts", "date", "article_type", "body_format", "body", "body_sha256", "run_id"]

# CLASS: A PROBLEM THAT STOPS A PULL OR A MERGE (ITS MESSAGE NEVER HOLDS NEWS TEXT)
class NewsError(RuntimeError):
    pass

# CLASS: IBKR DID NOT ANSWER A REQUEST (EVERY ATTEMPT TIMED OUT OR HIT PACING): USUALLY A SHORT OUTAGE ON IBKR'S SIDE
class NewsNoAnswerError(NewsError):
    pass

"""
Paths, Times, Text
"""

# FUNCTION: GET THE FOLDERS
def get_folder_dict(rawzone_str_in=None):
    """
    Args:
        rawzone_str_in (str | None): store01_rawzone/ folder (default: config.RAWZONE_PATH_STR)

    Returns:
        dict: headline_str, body_str (raw), staging_str, merged_str, failure_file_str
    """
    rawzone_str = config.get_folder_str(rawzone_str_in or config.RAWZONE_PATH_STR)
    staging_str = f"{rawzone_str}{NEWS_STAGING_FOLDER_NAME_STR}/"
    return {"headline_str": f"{rawzone_str}{NEWS_RAW_FOLDER_NAME_STR}/{HEADLINE_SUBFOLDER_STR}/", "body_str": f"{rawzone_str}{NEWS_RAW_FOLDER_NAME_STR}/{BODY_SUBFOLDER_STR}/",
            "staging_str": staging_str, "merged_str": f"{staging_str}merged/", "failure_file_str": f"{staging_str}body_failures.json"}

# FUNCTION: FORMAT A UTC TIME AS NEW YORK TEXT WITH OFFSET ("2026-07-17 09:30:05-04:00")
def get_ny_text_str(utc_ts_in):
    text_str = pd.Timestamp(utc_ts_in).tz_convert(config.NY_TZ_STR).strftime(TS_FORMAT_STR)
    return f"{text_str[:-2]}:{text_str[-2:]}"

# FUNCTION: GET THE NEW YORK DATE ("YYYYMMDD") OF A TEXT TIMESTAMP
def get_file_day_str(ny_text_in):
    return pd.Timestamp(ny_text_in).tz_convert(config.NY_TZ_STR).strftime("%Y%m%d")

# FUNCTION: HASH A TEXT
def get_text_sha256_str(text_in):
    return hashlib.sha256(str(text_in).encode("utf-8", errors="surrogatepass")).hexdigest()

# FUNCTION: GET THE CURRENT UTC TIME (TESTS REPLACE IT)
def get_now_utc_ts():
    return pd.Timestamp.now(tz="UTC").floor("s")

"""
Reading Raw And Staging
"""

# FUNCTION: READ THE ROWS OF ONE JSON LINES FILE
def read_jsonl_list(file_path_str_in, allow_torn_tail_bool_in=False):
    """
    Args:
        file_path_str_in (str): File
        allow_torn_tail_bool_in (bool): A staging file of a stopped run may end in a half-written line: drop it (counted by the caller)

    Returns:
        tuple: (list of dicts, count of dropped lines)

    Raises:
        NewsError: A line that is not a JSON object (raw files: any; staging: any but a torn last line). The message names the file and line
                   number only
    """
    with open(file_path_str_in, "rb") as file:
        data_bytes = file.read()
    line_list = data_bytes.split(b"\n")
    torn_bool = line_list[-1] != b""
    row_list, dropped_int = [], 0
    for index_int, line_bytes in enumerate(line_list[:-1] if not torn_bool else line_list):
        last_bool = index_int == len(line_list) - 1
        if not line_bytes.strip():
            continue
        try:
            row_dict = json.loads(line_bytes.decode("utf-8"))
            if not isinstance(row_dict, dict):
                raise ValueError
        except ValueError:
            if allow_torn_tail_bool_in and last_bool and torn_bool:
                dropped_int += 1
                continue
            raise NewsError(f"{os.path.basename(file_path_str_in)} line {index_int + 1} is not a JSON object") from None
        row_list.append(row_dict)
    if torn_bool and not allow_torn_tail_bool_in:
        raise NewsError(f"{os.path.basename(file_path_str_in)} does not end with a new line (an interrupted write?)")
    return row_list, dropped_int

# DEFINE THE START OF A BODY LINE AS THIS MODULE WRITES IT (THE KEYS FIRST, NO SPACES): READ WITHOUT PARSING THE BODY
BODY_KEY_RX = re.compile(rb'^\{"provider_code":("(?:[^"\\]|\\.)*"),"article_id":("(?:[^"\\]|\\.)*"),')

# FUNCTION: READ THE (PROVIDER, ARTICLE ID) OF EVERY ROW OF A BODY FILE (BODIES ARE LARGE: THE TEXT IS NOT PARSED WHEN THE LINE STARTS AS EXPECTED)
def read_body_key_list(file_path_str_in):
    with open(file_path_str_in, "rb") as file:
        data_bytes = file.read()
    if data_bytes and not data_bytes.endswith(b"\n"):
        raise NewsError(f"{os.path.basename(file_path_str_in)} does not end with a new line (an interrupted write?)")
    key_list = []
    for index_int, line_bytes in enumerate(data_bytes.split(b"\n")[:-1]):
        if not line_bytes.strip():
            continue
        match = BODY_KEY_RX.match(line_bytes)
        try:
            if match:
                key_list.append((json.loads(match.group(1)), json.loads(match.group(2))))
            else:
                row_dict = json.loads(line_bytes.decode("utf-8"))
                key_list.append((row_dict["provider_code"], row_dict["article_id"]))
        except (ValueError, KeyError, TypeError):
            raise NewsError(f"{os.path.basename(file_path_str_in)} line {index_int + 1} is not a body row") from None
    return key_list

# FUNCTION: LIST THE JSON LINES FILES OF A FOLDER
def get_jsonl_file_list(folder_str_in, prefix_str_in=""):
    if not os.path.isdir(folder_str_in):
        return []
    return sorted(f"{folder_str_in}{entry.name}" for entry in os.scandir(folder_str_in)
                  if entry.is_file() and entry.name.endswith(".jsonl") and entry.name.startswith(prefix_str_in))

# FUNCTION: BUILD THE INDEX OF WHAT RAW HOLDS
def get_raw_index_dict(folder_dict_in):
    """
    Returns:
        dict: latest_dict (provider, article id) -> (headline sha, first_seen_ts) of the latest row; body_key_set; newest_published_dict
              provider -> newest published UTC time; headline_count_int, body_count_int
    """
    latest_dict, newest_published_dict, headline_count_int = {}, {}, 0
    for file_str in get_jsonl_file_list(folder_dict_in["headline_str"], HEADLINE_FILE_PREFIX_STR):
        for row_dict in read_jsonl_list(file_str)[0]:
            headline_count_int += 1
            key_tuple = (row_dict["provider_code"], row_dict["article_id"])
            previous_tuple = latest_dict.get(key_tuple)
            if previous_tuple is None or row_dict["first_seen_ts"] >= previous_tuple[1]:
                latest_dict[key_tuple] = (row_dict["headline_sha256"], row_dict["first_seen_ts"])
            if row_dict.get("published_ts"):
                published_ts = pd.Timestamp(row_dict["published_ts"]).tz_convert("UTC")
                if row_dict["provider_code"] not in newest_published_dict or published_ts > newest_published_dict[row_dict["provider_code"]]:
                    newest_published_dict[row_dict["provider_code"]] = published_ts
    body_key_set, body_count_int = set(), 0
    for file_str in get_jsonl_file_list(folder_dict_in["body_str"], BODY_FILE_PREFIX_STR):
        for key_tuple in read_body_key_list(file_str):
            body_count_int += 1
            body_key_set.add(key_tuple)
    return {"latest_dict": latest_dict, "body_key_set": body_key_set, "newest_published_dict": newest_published_dict,
            "headline_count_int": headline_count_int, "body_count_int": body_count_int}

"""
Merging (add-only)
"""

# FUNCTION: APPEND LINES TO A RAW FILE BY REPLACING IT ATOMICALLY (THE OLD BYTES FIRST, UNCHANGED)
def append_lines_atomic(file_path_str_in, line_str_list_in):
    """
    Args:
        file_path_str_in (str): Raw file (created when missing)
        line_str_list_in (list[str]): JSON lines without the new line

    Raises:
        NewsError: The existing file does not end with a new line (it is left as it is)
    """
    os.makedirs(os.path.dirname(file_path_str_in), exist_ok=True)
    old_bytes = b""
    if os.path.exists(file_path_str_in):
        with open(file_path_str_in, "rb") as file:
            old_bytes = file.read()
        if old_bytes and not old_bytes.endswith(b"\n"):
            raise NewsError(f"{os.path.basename(file_path_str_in)} does not end with a new line: nothing added to it")
    new_bytes = old_bytes + "".join(f"{line_str}\n" for line_str in line_str_list_in).encode("utf-8")
    temp_str = f"{file_path_str_in}.tmp"
    with open(temp_str, "wb") as file:
        file.write(new_bytes)
        file.flush()
        os.fsync(file.fileno())
    with open(temp_str, "rb") as file:
        if not file.read().startswith(old_bytes):
            raise NewsError(f"{os.path.basename(file_path_str_in)}: the new file does not start with the old one; nothing replaced")
    os.replace(temp_str, file_path_str_in)

# FUNCTION: GET THE JSON LINE OF A ROW (FIXED KEY ORDER, NON-ASCII KEPT AS IT IS)
def get_line_str(row_dict_in, field_list_in):
    payload_dict = {field_str: row_dict_in.get(field_str, "") for field_str in field_list_in}
    line_str = json.dumps(payload_dict, ensure_ascii=False, separators=(",", ":"))
    # A TEXT THAT CANNOT BE WRITTEN AS UTF-8 (A LONE SURROGATE) IS KEPT WITH JSON ESCAPES INSTEAD (STILL THE SAME TEXT WHEN READ)
    try:
        line_str.encode("utf-8")
    except UnicodeEncodeError:
        line_str = json.dumps(payload_dict, ensure_ascii=True, separators=(",", ":"))
    return line_str

# FUNCTION: ADD THE ROWS OF STAGING FILES TO RAW
def merge_staging_dict(folder_dict_in, staging_file_list_in, apply_bool_in=True):
    """
    Headline rows already in raw (same provider, article id and headline) and body rows of articles that have a body are skipped; a headline
    that differs from its latest row is added with revision_of set. Files are grouped by the New York date of the row's first_seen time.
    After every target file is written, each staging file moves to merged/.

    Args:
        folder_dict_in (dict): get_folder_dict()
        staging_file_list_in (list[str]): Staging files (*_headlines.jsonl, *_bodies.jsonl)
        apply_bool_in (bool): False = count only

    Returns:
        dict: headline_added_int, revision_added_int, headline_skipped_int, body_added_int, body_skipped_int, torn_line_int, file_written_int
    """
    index_dict = get_raw_index_dict(folder_dict_in)
    latest_dict, body_key_set = index_dict["latest_dict"], set(index_dict["body_key_set"])
    target_dict, count_dict = {}, {"headline_added_int": 0, "revision_added_int": 0, "headline_skipped_int": 0, "body_added_int": 0,
                                   "body_skipped_int": 0, "torn_line_int": 0, "file_written_int": 0}
    for staging_str in staging_file_list_in:
        row_list, dropped_int = read_jsonl_list(staging_str, allow_torn_tail_bool_in=True)
        count_dict["torn_line_int"] += dropped_int
        body_bool = staging_str.endswith("_bodies.jsonl")
        for row_dict in row_list:
            key_tuple = (row_dict["provider_code"], row_dict["article_id"])
            if body_bool:
                if key_tuple in body_key_set:
                    count_dict["body_skipped_int"] += 1
                    continue
                body_key_set.add(key_tuple)
                row_dict["date"] = row_dict["body_first_seen_ts"][:10]
                file_str = f"{folder_dict_in['body_str']}{BODY_FILE_PREFIX_STR}{get_file_day_str(row_dict['body_first_seen_ts'])}.jsonl"
                target_dict.setdefault(file_str, []).append(get_line_str(row_dict, BODY_FIELD_LIST))
                count_dict["body_added_int"] += 1
                continue
            previous_tuple = latest_dict.get(key_tuple)
            if previous_tuple is not None and previous_tuple[0] == row_dict["headline_sha256"]:
                count_dict["headline_skipped_int"] += 1
                continue
            row_dict["revision_of"] = previous_tuple[1] if previous_tuple is not None else ""
            row_dict["date"] = row_dict["first_seen_ts"][:10]
            latest_dict[key_tuple] = (row_dict["headline_sha256"], row_dict["first_seen_ts"])
            file_str = f"{folder_dict_in['headline_str']}{HEADLINE_FILE_PREFIX_STR}{get_file_day_str(row_dict['first_seen_ts'])}.jsonl"
            target_dict.setdefault(file_str, []).append(get_line_str(row_dict, HEADLINE_FIELD_LIST))
            count_dict["revision_added_int" if previous_tuple is not None else "headline_added_int"] += 1
    if not apply_bool_in:
        return count_dict
    for file_str, line_str_list in sorted(target_dict.items()):
        append_lines_atomic(file_str, line_str_list)
        count_dict["file_written_int"] += 1
    os.makedirs(folder_dict_in["merged_str"], exist_ok=True)
    for staging_str in staging_file_list_in:
        shutil.move(staging_str, folder_dict_in["merged_str"] + os.path.basename(staging_str))
    return count_dict

# FUNCTION: LIST THE STAGING FILES WAITING TO BE MERGED
def get_waiting_staging_list(folder_dict_in):
    return [file_str for file_str in get_jsonl_file_list(folder_dict_in["staging_str"])
            if file_str.endswith("_headlines.jsonl") or file_str.endswith("_bodies.jsonl")]

"""
Pulling Headlines
"""

# FUNCTION: SEND ONE NEWS REQUEST WITH RETRIES
def get_answer_dict(request_in, label_str_in, sleep_in=time.sleep):
    """
    Args:
        request_in (callable): Sends one request, returns NewsApp's result dict
        label_str_in (str): What is asked (for the error message: no news text)
        sleep_in (callable): Sleep (tests replace it)

    Returns:
        dict: The first complete result

    Raises:
        NewsError: Every attempt ended in timeout, error or pacing
    """
    status_list = []
    for attempt_int in range(REQUEST_ATTEMPT_COUNT_INT):
        result_dict = request_in()
        if result_dict["status_str"] == "complete":
            return result_dict
        # IBKR'S "RETURNED NO DATA" IS AN EMPTY ANSWER, NOT A FAILURE
        if result_dict["status_str"] == "no_data":
            return {**result_dict, "status_str": "complete", "answer_list": [], "has_more_bool": False}
        status_list.append(result_dict["status_str"] + (f" {result_dict['error_code_int']}" if result_dict.get("error_code_int") is not None else ""))
        if attempt_int + 1 < REQUEST_ATTEMPT_COUNT_INT:
            sleep_in(PACING_WAIT_SECONDS if result_dict["status_str"] == "pacing" else 5)
    error_class = NewsNoAnswerError if all(status_str.split(" ")[0] in ("timeout", "pacing") for status_str in status_list) else NewsError
    raise error_class(f"{label_str_in}: no answer after {REQUEST_ATTEMPT_COUNT_INT} attempts ({', '.join(status_list)})")

# FUNCTION: GET THE CONTRACT ID OF A PROVIDER'S BROADTAPE
def get_source_contract_id_int(app_in, provider_str_in, sleep_in=time.sleep):
    contract = get_broadtape_contract(provider_str_in)
    result_dict = get_answer_dict(lambda: app_in.get_contract_id_dict(contract), f"{provider_str_in} contract", sleep_in)
    if not result_dict["answer_list"]:
        raise NewsError(f"{provider_str_in}: IBKR returned no contract")
    return int(result_dict["answer_list"][0])

# FUNCTION: PULL HEADLINES, NEWEST FIRST, PAGING BACK
def pull_headline_dict(app_in, contract_id_int_in, provider_str_in, stop_before_utc_in=None, max_page_int_in=MAX_PAGE_COUNT_INT, sleep_in=time.sleep):
    """
    Args:
        app_in (NewsApp): Connected application
        contract_id_int_in (int): Broadtape contract id
        provider_str_in (str): Provider code
        stop_before_utc_in (pd.Timestamp | None): Stop once a page reaches before this time (None = page to the end of IBKR's history)
        max_page_int_in (int): Most pages
        sleep_in (callable): Sleep (tests replace it)

    Returns:
        dict: item_list (dicts: provider_code, article_id, published_utc or None, headline, first_seen_utc), page_int, gap_int,
              unreadable_time_int, end_str ("history_end", "reached_stored", "page_limit")
    """
    item_dict, cursor_str, page_int, gap_int, unreadable_int, previous_oldest_utc = {}, "", 0, 0, 0, None
    end_str = "page_limit"
    while page_int < max_page_int_in:
        result_dict = get_answer_dict(lambda: app_in.get_headline_dict(contract_id_int_in, provider_str_in, cursor_str, "", HEADLINE_LIMIT_INT),
                                      f"{provider_str_in} headlines, page {page_int + 1}", sleep_in)
        first_seen_utc = get_now_utc_ts()
        page_int += 1
        time_list = []
        for time_value, code_str, article_id, headline_str in result_dict["answer_list"]:
            published_utc = get_news_utc_ts(time_value)
            if published_utc is None:
                unreadable_int += 1
            else:
                time_list.append(published_utc)
            key_tuple = (str(code_str) or provider_str_in, str(article_id), get_text_sha256_str(headline_str))
            if key_tuple not in item_dict:
                item_dict[key_tuple] = {"provider_code": key_tuple[0], "article_id": key_tuple[1], "published_utc": published_utc,
                                        "headline": str(headline_str), "first_seen_utc": first_seen_utc}
        if not time_list:
            end_str = "history_end"
            break
        oldest_utc = min(time_list)
        # THE PAGE MUST REACH BACK TO THE PREVIOUS PAGE'S OLDEST ITEM (OTHERWISE ITEMS BETWEEN THE TWO MAY BE MISSING)
        if previous_oldest_utc is not None and max(time_list) < previous_oldest_utc:
            gap_int += 1
        if stop_before_utc_in is not None and oldest_utc < stop_before_utc_in:
            end_str = "reached_stored"
            break
        if not result_dict.get("has_more_bool"):
            end_str = "history_end"
            break
        if previous_oldest_utc is not None and oldest_utc >= previous_oldest_utc:
            raise NewsError(f"{provider_str_in}: paging does not move back (page {page_int}); the cursor's time zone may be wrong")
        previous_oldest_utc = oldest_utc
        cursor_str = (oldest_utc + pd.Timedelta(hours=PAGE_OVERLAP_HOURS)).tz_convert(config.NY_TZ_STR).strftime(CURSOR_FORMAT_STR)
    return {"item_list": list(item_dict.values()), "page_int": page_int, "gap_int": gap_int, "unreadable_time_int": unreadable_int, "end_str": end_str}

# FUNCTION: TURN PULLED ITEMS INTO STAGING ROWS
def get_headline_row_list(item_list_in, provider_str_in, run_id_str_in):
    row_list = []
    for item_dict in sorted(item_list_in, key=lambda item: (item["published_utc"] is None, item["published_utc"] or 0, item["article_id"])):
        first_seen_str = get_ny_text_str(item_dict["first_seen_utc"])
        row_list.append({"provider_code": item_dict["provider_code"], "article_id": item_dict["article_id"],
                         "published_ts": get_ny_text_str(item_dict["published_utc"]) if item_dict["published_utc"] is not None else "",
                         "first_seen_ts": first_seen_str, "date": first_seen_str[:10], "collection_mode": "historical",
                         "scope": NEWS_SOURCE_DICT[provider_str_in]["symbol_str"], "headline": item_dict["headline"], "revision_of": "",
                         "headline_sha256": get_text_sha256_str(item_dict["headline"]), "run_id": run_id_str_in})
    return row_list

# FUNCTION: WRITE ROWS TO A NEW STAGING FILE, FLUSHED TO DISK
def write_staging_file_str(folder_dict_in, name_str_in, row_list_in, field_list_in):
    os.makedirs(folder_dict_in["staging_str"], exist_ok=True)
    file_str = f"{folder_dict_in['staging_str']}{name_str_in}"
    temp_str = f"{file_str}.tmp"
    with open(temp_str, "w", encoding="utf-8", newline="\n") as file:
        for row_dict in row_list_in:
            file.write(get_line_str(row_dict, field_list_in) + "\n")
        file.flush()
        os.fsync(file.fileno())
    os.replace(temp_str, file_str)
    return file_str

"""
Bodies
"""

# FUNCTION: READ AND WRITE THE BODY FAILURE COUNTS
def read_failure_dict(file_str_in):
    try:
        with open(file_str_in, encoding="utf-8") as file:
            return {key_str: int(value) for key_str, value in json.load(file).items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}

# FUNCTION: GET THE ARTICLES THAT STILL NEED A BODY, NEWEST FIRST
def get_pending_body_list(folder_dict_in, failure_dict_in):
    """
    Returns:
        tuple: (list of (provider, article id), newest published first; count of articles given up after BODY_FAILURE_LIMIT_INT failures)
    """
    index_dict = get_raw_index_dict(folder_dict_in)
    published_dict = {}
    for file_str in get_jsonl_file_list(folder_dict_in["headline_str"], HEADLINE_FILE_PREFIX_STR):
        for row_dict in read_jsonl_list(file_str)[0]:
            key_tuple = (row_dict["provider_code"], row_dict["article_id"])
            published_dict[key_tuple] = max(published_dict.get(key_tuple, ""), row_dict.get("published_ts") or "")
    pending_list = [key_tuple for key_tuple in published_dict if key_tuple not in index_dict["body_key_set"]]
    given_up_int = sum(failure_dict_in.get(f"{key[0]}|{key[1]}", 0) >= BODY_FAILURE_LIMIT_INT for key in pending_list)
    pending_list = [key for key in pending_list if failure_dict_in.get(f"{key[0]}|{key[1]}", 0) < BODY_FAILURE_LIMIT_INT]
    pending_list.sort(key=lambda key: (pd.Timestamp(published_dict[key]).value if published_dict[key] else 0, key[1]), reverse=True)
    return pending_list, given_up_int

# FUNCTION: FETCH BODIES INTO A STAGING FILE AS THEY ARRIVE
def fetch_body_dict(app_in, folder_dict_in, pending_list_in, run_id_str_in, max_count_int_in=MAX_BODY_COUNT_INT, max_minutes_in=MAX_BODY_MINUTES):
    """
    Each body is written (and flushed) as soon as it arrives, so a run stopped half-way keeps what it received; the file is synced to disk
    every 100 bodies and at the end. A failure is counted per article in body_failures.json.

    Returns:
        dict: staging_file_str ("" when nothing came), fetched_int, failed_int, binary_int, stopped_by_str ("done", "count", "time", "connection")
    """
    os.makedirs(folder_dict_in["staging_str"], exist_ok=True)
    file_str = f"{folder_dict_in['staging_str']}{run_id_str_in}_bodies.jsonl"
    failure_dict = read_failure_dict(folder_dict_in["failure_file_str"])
    start_float, fetched_int, failed_int, binary_int, stopped_by_str = time.time(), 0, 0, 0, "done"
    file = None
    try:
        for index_int, (provider_str, article_id_str) in enumerate(pending_list_in):
            if index_int >= max_count_int_in:
                stopped_by_str = "count"
                break
            if time.time() - start_float > max_minutes_in * 60:
                stopped_by_str = "time"
                break
            if not app_in.isConnected():
                stopped_by_str = "connection"
                break
            result_dict = app_in.get_article_dict(provider_str, article_id_str)
            if result_dict["status_str"] != "complete" or not result_dict["answer_list"]:
                failed_int += 1
                failure_dict[f"{provider_str}|{article_id_str}"] = failure_dict.get(f"{provider_str}|{article_id_str}", 0) + 1
                continue
            article_type_int, body_text = result_dict["answer_list"][0]
            article_type_int = int(article_type_int)
            binary_int += article_type_int == 1
            body_str = str(body_text)
            seen_str = get_ny_text_str(get_now_utc_ts())
            row_dict = {"provider_code": provider_str, "article_id": article_id_str, "body_first_seen_ts": seen_str, "date": seen_str[:10],
                        "article_type": article_type_int, "body_format": "binary_base64" if article_type_int == 1 else ("html" if "<" in body_str and ">" in body_str else "text"),
                        "body": body_str, "body_sha256": get_text_sha256_str(body_str), "run_id": run_id_str_in}
            if file is None:
                file = open(file_str, "a", encoding="utf-8", newline="\n")
            file.write(get_line_str(row_dict, BODY_FIELD_LIST) + "\n")
            file.flush()
            fetched_int += 1
            if fetched_int % 100 == 0:
                os.fsync(file.fileno())
    finally:
        if file is not None:
            file.flush()
            os.fsync(file.fileno())
            file.close()
        if failed_int:
            temp_str = f"{folder_dict_in['failure_file_str']}.tmp"
            with open(temp_str, "w", encoding="utf-8") as failure_file:
                json.dump(failure_dict, failure_file)
                failure_file.flush()
                os.fsync(failure_file.fileno())
            os.replace(temp_str, folder_dict_in["failure_file_str"])
    return {"staging_file_str": file_str if fetched_int else "", "fetched_int": fetched_int, "failed_int": failed_int, "binary_int": binary_int,
            "stopped_by_str": stopped_by_str}

"""
One Run
"""

# FUNCTION: RUN THE COLLECTOR ON AN OPEN CONNECTION (OR ONLY MERGE LEFTOVERS WHEN app_in IS None)
def run_news_dict(app_in, run_id_str_in, apply_bool_in, rawzone_str_in=None, max_body_count_int_in=MAX_BODY_COUNT_INT, max_body_minutes_in=MAX_BODY_MINUTES,
                  backfill_bool_in=False, sleep_in=time.sleep):
    """
    Args:
        app_in (NewsApp | None): Connected application
        run_id_str_in (str): Run id (in every row)
        apply_bool_in (bool): False = dry run: pull and count, fetch no body, write nothing
        rawzone_str_in (str | None): store01_rawzone/ (default: the configured one)
        max_body_count_int_in, max_body_minutes_in: Body limits of this run
        backfill_bool_in (bool): Page to the end of IBKR's history even when raw already holds items (fills a gap)
        sleep_in (callable): Sleep (tests replace it)

    Returns:
        dict: counts only (never a date or a text)
    """
    folder_dict = get_folder_dict(rawzone_str_in)
    summary_dict = {"leftover_staging_file_int": 0}
    # 1. LEFTOVERS OF A STOPPED RUN
    waiting_list = get_waiting_staging_list(folder_dict)
    summary_dict["leftover_staging_file_int"] = len(waiting_list)
    if waiting_list:
        summary_dict["leftover_merge_dict"] = merge_staging_dict(folder_dict, waiting_list, apply_bool_in)
    if app_in is None:
        return summary_dict
    # 2. HEADLINES
    index_dict = get_raw_index_dict(folder_dict)
    summary_dict.update({"raw_headline_row_before_int": index_dict["headline_count_int"], "raw_body_row_before_int": index_dict["body_count_int"],
                         "provider_dict": {}})
    staging_list = []
    for provider_str in NEWS_SOURCE_DICT:
        newest_utc = index_dict["newest_published_dict"].get(provider_str)
        stop_utc = None if (newest_utc is None or backfill_bool_in) else newest_utc - pd.Timedelta(hours=STORED_OVERLAP_HOURS)
        contract_id_int = get_source_contract_id_int(app_in, provider_str, sleep_in)
        pull_dict = pull_headline_dict(app_in, contract_id_int, provider_str, stop_utc, sleep_in=sleep_in)
        row_list = get_headline_row_list(pull_dict["item_list"], provider_str, run_id_str_in)
        summary_dict["provider_dict"][provider_str] = {"pulled_int": len(row_list), "page_int": pull_dict["page_int"], "gap_int": pull_dict["gap_int"],
                                                       "unreadable_time_int": pull_dict["unreadable_time_int"], "end_str": pull_dict["end_str"],
                                                       "mode_str": "backfill" if stop_utc is None else "incremental"}
        if row_list and apply_bool_in:
            staging_list.append(write_staging_file_str(folder_dict, f"{run_id_str_in}_{provider_str}_headlines.jsonl", row_list, HEADLINE_FIELD_LIST))
        elif row_list:
            summary_dict["provider_dict"][provider_str]["dry_run_merge_dict"] = count_new_headline_dict(index_dict, row_list)
    if staging_list:
        summary_dict["headline_merge_dict"] = merge_staging_dict(folder_dict, staging_list, True)
    # 3. BODIES (NOT IN A DRY RUN)
    failure_dict = read_failure_dict(folder_dict["failure_file_str"])
    pending_list, given_up_int = get_pending_body_list(folder_dict, failure_dict)
    summary_dict.update({"body_pending_before_int": len(pending_list), "body_given_up_int": given_up_int})
    if apply_bool_in and pending_list and max_body_count_int_in > 0:
        body_dict = fetch_body_dict(app_in, folder_dict, pending_list, run_id_str_in, max_body_count_int_in, max_body_minutes_in)
        summary_dict.update({key_str: value for key_str, value in body_dict.items() if key_str != "staging_file_str"})
        if body_dict["staging_file_str"]:
            summary_dict["body_merge_dict"] = merge_staging_dict(folder_dict, [body_dict["staging_file_str"]], True)
    # 4. WHAT RAW HOLDS NOW
    if apply_bool_in:
        index_dict = get_raw_index_dict(folder_dict)
        summary_dict.update({"raw_headline_row_after_int": index_dict["headline_count_int"], "raw_body_row_after_int": index_dict["body_count_int"]})
    return summary_dict

# FUNCTION: COUNT WHAT A DRY RUN WOULD ADD
def count_new_headline_dict(index_dict_in, row_list_in):
    latest_dict, count_dict = dict(index_dict_in["latest_dict"]), {"new_int": 0, "revision_int": 0, "known_int": 0}
    for row_dict in row_list_in:
        key_tuple = (row_dict["provider_code"], row_dict["article_id"])
        previous_tuple = latest_dict.get(key_tuple)
        if previous_tuple is not None and previous_tuple[0] == row_dict["headline_sha256"]:
            count_dict["known_int"] += 1
            continue
        count_dict["revision_int" if previous_tuple is not None else "new_int"] += 1
        latest_dict[key_tuple] = (row_dict["headline_sha256"], row_dict["first_seen_ts"])
    return count_dict

# FUNCTION: DECIDE WHETHER A RUN'S SUMMARY HOLDS A PROBLEM
def get_problem_str_list(summary_dict_in):
    problem_list = []
    for provider_str, provider_dict in summary_dict_in.get("provider_dict", {}).items():
        if provider_dict["gap_int"]:
            problem_list.append(f"{provider_str}: {provider_dict['gap_int']} gap(s) between pages")
        if provider_dict["end_str"] == "page_limit":
            problem_list.append(f"{provider_str}: stopped at the page limit before reaching stored items (run with --backfill)")
        if provider_dict["unreadable_time_int"]:
            problem_list.append(f"{provider_str}: {provider_dict['unreadable_time_int']} item(s) with an unreadable time")
    if summary_dict_in.get("stopped_by_str") == "connection":
        problem_list.append("the connection closed while bodies were fetched")
    for key_str in ("leftover_merge_dict", "headline_merge_dict", "body_merge_dict"):
        if summary_dict_in.get(key_str, {}).get("torn_line_int"):
            problem_list.append(f"{summary_dict_in[key_str]['torn_line_int']} half-written staging line(s) dropped")
    return problem_list
