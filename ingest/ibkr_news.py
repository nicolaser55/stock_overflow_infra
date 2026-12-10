import sys
import time
import logging
import threading
import pandas as pd
# IMPORT THE CONFIGURATION AND THE IBKR CLIENT
from ingest import config
from ingest.ibkr_client import IbkrApp, get_contract

"""
IBKR News Requests (the probe today; the collector of docs/TEXT_DATA_PIPELINE.md later)

NewsApp adds four blocking requests to IbkrApp: the providers of the account, the contract id of a contract, historical headlines, and the
body of an article. Each news request ends in one status: "complete", "pacing", "no_data", "error" or "timeout".

News text is never printed here, and no error message is: a message could quote a headline, so callers show IBKR's error CODE only.

Dates (IBKR documentation, read 2026-12-11): startDateTime is exclusive, endDateTime inclusive, "yyyy-MM-dd HH:mm:ss"; "if both are set,
endDateTime is ignored"; the time zone is not stated. Measured 2026-12-11 (first probe): an end alone is ignored (the newest items come), and
a start alone returns the items BEFORE it, newest first. So a start is a cursor that pages back in time. The depth probe pages that way.
"""

# DEFINE THE FREE PROVIDERS (IBKR DOCUMENTATION)
FREE_PROVIDER_STR_LIST = ["BRFG", "BRFUPDN", "DJNL"]
# DEFINE THE MOST HEADLINES ONE REQUEST RETURNS (IBKR LIMIT)
HEADLINE_LIMIT_INT = 300
# DEFINE THE WAIT BETWEEN TWO NEWS REQUESTS (seconds; IBKR STATES NO LIMIT FOR NEWS, SO THIS IS CAUTIOUS)
NEWS_MIN_INTERVAL_SECONDS = 1.0
# DEFINE THE MAXIMUM WAIT FOR ONE NEWS ANSWER (seconds)
NEWS_TIMEOUT_SECONDS = 30

# FUNCTION: CONVERT IBKR'S NEWS TIME TO UTC
def get_news_utc_ts(time_in):
    """
    Args:
        time_in (str | int): Epoch seconds or milliseconds, or a "yyyy-MM-dd HH:mm:ss.0" text (read as UTC; the documentation does not say)

    Returns:
        pd.Timestamp | None: UTC time (None when it cannot be read)
    """
    # READ A NUMBER AS EPOCH SECONDS OR MILLISECONDS, ANYTHING ELSE AS A DATE
    text_str = str(time_in).strip()
    try:
        if text_str.isdigit():
            return pd.Timestamp(int(text_str), unit="ms" if len(text_str) > 11 else "s", tz="UTC")
        ts = pd.Timestamp(text_str)
        if ts is pd.NaT:
            return None
        return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    except (ValueError, OverflowError):
        return None

# FUNCTION: KEEP NEWS TEXT OUT OF THE CONSOLE WHEN SOMETHING UNEXPECTED FAILS
def install_quiet_error_hooks():
    """
    An uncaught error prints its message, which can quote a headline (for example a message ibapi could not decode). From here on only the
    error's type is shown, in the main thread and in every other one.
    """
    # NO LIBRARY LOG LINE EITHER (ibapi CAN LOG A MESSAGE IT COULD NOT READ)
    logging.disable(logging.CRITICAL)
    # SHOW THE TYPE ONLY
    def show_type(error_type):
        print(f"❌ Unexpected error: {error_type.__name__} (message hidden: it could quote a headline)", file=sys.stderr)
    sys.excepthook = lambda error_type, error, traceback: show_type(error_type)
    threading.excepthook = lambda args: show_type(args.exc_type)

# CLASS: AN IBKR CONNECTION THAT ALSO ASKS FOR NEWS
class NewsApp(IbkrApp):
    """
    IbkrApp plus blocking news requests. Connection messages are not displayed (alert_in=False by default).
    """

    # METHOD: INITIALIZE
    def __init__(self, alert_in=False):
        # INITIALIZE THE CONNECTION
        IbkrApp.__init__(self, alert_in=alert_in)
        # DEFINE THE PROVIDER ANSWER (IT CARRIES NO REQUEST ID) AND THE TIME OF THE LAST NEWS REQUEST
        self.provider_event, self.provider_code_str_list, self.last_news_float = threading.Event(), [], 0.0
        self.news_min_interval_seconds, self.news_timeout_seconds = NEWS_MIN_INTERVAL_SECONDS, NEWS_TIMEOUT_SECONDS

    # METHOD: SEND ONE REQUEST AND WAIT FOR ITS END
    def send_request_dict(self, send_in):
        """
        Args:
            send_in (callable): Sends the request; receives the request id

        Returns:
            dict: status_str, error_code_int and answer_list (headline, body or contract id tuples)
        """
        # A CLOSED CONNECTION
        if not self.isConnected():
            return {"status_str": "error", "error_code_int": None, "answer_list": []}
        # SPACE THE REQUESTS
        time.sleep(max(0.0, self.last_news_float + self.news_min_interval_seconds - time.time()))
        self.last_news_float = time.time()
        # REGISTER THE REQUEST BEFORE SENDING IT (THE SAME FIELDS AS A BAR REQUEST, SO THE BASE CLASS CAN FINISH IT)
        req_id_int = self.get_next_req_id_int()
        done_event = threading.Event()
        state_dict = {"label_str": "news", "bar_tuple_list": [], "answer_list": [], "has_more_bool": None, "status_str": "pending", "error_code_int": None,
                      "error_str": "", "submit_time_float": time.time(), "end_time_float": None, "done_event": done_event}
        with self.lock:
            self.request_dict[req_id_int] = state_dict
        send_in(req_id_int)
        # WAIT; A TIMEOUT IS NOT CANCELLED AT IBKR (THERE IS NO CANCEL FOR NEWS), A LATE ANSWER IS IGNORED
        if not done_event.wait(timeout=self.news_timeout_seconds):
            self.finish_request(req_id_int, "timeout")
        self.forget_request(req_id_int)
        # RETURN THE RESULT WITHOUT IBKR'S TEXT
        return {key_str: state_dict[key_str] for key_str in ["status_str", "error_code_int", "answer_list", "has_more_bool"]}

    # METHOD: STORE AN ANSWER OF A PENDING REQUEST
    def add_answer(self, req_id_int_in, answer_in, finish_bool_in=False):
        with self.lock:
            state_dict = self.request_dict.get(req_id_int_in)
            if state_dict is not None and state_dict["status_str"] == "pending" and "answer_list" in state_dict:
                state_dict["answer_list"].append(answer_in)
        if finish_bool_in:
            self.finish_request(req_id_int_in, "complete")

    # METHOD: GET THE NEWS PROVIDERS OF THE ACCOUNT
    def get_provider_code_str_list(self):
        """
        Returns:
            list[str] | None: Provider codes (None when IBKR did not answer)
        """
        # ASK AND WAIT
        self.provider_event.clear()
        self.reqNewsProviders()
        return list(self.provider_code_str_list) if self.provider_event.wait(timeout=self.news_timeout_seconds) else None

    # METHOD: GET THE CONTRACT ID OF A CONTRACT
    def get_contract_id_dict(self, contract_in):
        """
        Args:
            contract_in (Contract): Contract

        Returns:
            dict: See send_request_dict; answer_list holds contract ids
        """
        return self.send_request_dict(lambda req_id_int: self.reqContractDetails(req_id_int, contract_in))

    # METHOD: GET HISTORICAL HEADLINES
    def get_headline_dict(self, contract_id_int_in, provider_str_in, start_str_in="", end_str_in="", limit_int_in=HEADLINE_LIMIT_INT):
        """
        Args:
            contract_id_int_in (int): Contract id
            provider_str_in (str): Provider code
            start_str_in, end_str_in (str): "yyyy-MM-dd HH:mm:ss" or ""
            limit_int_in (int): At most 300

        Returns:
            dict: See send_request_dict; answer_list holds (time, provider code, article id, headline)
        """
        return self.send_request_dict(lambda req_id_int: self.reqHistoricalNews(req_id_int, contract_id_int_in, provider_str_in, start_str_in, end_str_in, limit_int_in, []))

    # METHOD: GET THE BODY OF AN ARTICLE
    def get_article_dict(self, provider_str_in, article_id_str_in):
        """
        Args:
            provider_str_in (str): Provider code
            article_id_str_in (str): Article id

        Returns:
            dict: See send_request_dict; answer_list holds one (article type, text): type 0 = text or HTML, 1 = binary (PDF)
        """
        return self.send_request_dict(lambda req_id_int: self.reqNewsArticle(req_id_int, provider_str_in, article_id_str_in, []))

    # CALLBACKS (FROM THE API THREAD; *args WHERE ONLY THE FIRST ONES MATTER)
    def newsProviders(self, newsProviders):
        self.provider_code_str_list = [str(getattr(provider, "code", "") or getattr(provider, "providerCode", "")) for provider in newsProviders]
        self.provider_event.set()
    def contractDetails(self, reqId, contractDetails):
        self.add_answer(reqId, int(contractDetails.contract.conId))
    def contractDetailsEnd(self, reqId):
        self.finish_request(reqId, "complete")
    def historicalNews(self, requestId, time, providerCode, articleId, headline):
        self.add_answer(requestId, (time, providerCode, articleId, headline))
    def historicalNewsEnd(self, requestId, hasMore):
        with self.lock:
            if requestId in self.request_dict:
                self.request_dict[requestId]["has_more_bool"] = bool(hasMore)
        self.finish_request(requestId, "complete")
    def newsArticle(self, requestId, articleType, articleText):
        self.add_answer(requestId, (articleType, articleText), finish_bool_in=True)

"""
Probe (counts only)
"""

# FUNCTION: DESCRIBE THE END OF A REQUEST THAT DID NOT COMPLETE
def get_problem_str(result_dict_in):
    return f"{result_dict_in['status_str']}" + (f" {result_dict_in['error_code_int']}" if result_dict_in["error_code_int"] is not None else "")

# FUNCTION: COUNT THE HEADLINES OF ONE ANSWER AGAINST ONE WINDOW
def get_window_count_dict(result_dict_in, start_ts_in, end_ts_in):
    """
    Args:
        result_dict_in (dict): Output of get_headline_dict
        start_ts_in, end_ts_in (pd.Timestamp): Window in UTC, end exclusive

    Returns:
        dict: total_int, inside_int, before_int, after_int, unread_int (items whose time cannot be read)
    """
    # READ THE TIMES AND COUNT
    ts_list = [get_news_utc_ts(answer[0]) for answer in result_dict_in["answer_list"]]
    known_list = [ts for ts in ts_list if ts is not None]
    return {"total_int": len(ts_list), "inside_int": sum(start_ts_in <= ts < end_ts_in for ts in known_list), "before_int": sum(ts < start_ts_in for ts in known_list),
            "after_int": sum(ts >= end_ts_in for ts in known_list), "unread_int": len(ts_list) - len(known_list)}

# FUNCTION: SAY ROUGHLY HOW LONG A SET OF HEADLINES SPANS
def get_span_str(result_dict_in):
    """
    Args:
        result_dict_in (dict): Output of get_headline_dict

    Returns:
        str: A coarse bucket (never a date or a count by date)
    """
    # BUCKET THE TIME BETWEEN THE FIRST AND THE LAST ITEM
    ts_list = [ts for ts in (get_news_utc_ts(answer[0]) for answer in result_dict_in["answer_list"]) if ts is not None]
    if len(ts_list) < 2:
        return "no span"
    day_float = (max(ts_list) - min(ts_list)).total_seconds() / 86400
    for limit_int, text_str in [(1, "under 1 day"), (7, "1 to 7 days"), (30, "7 to 30 days"), (90, "1 to 3 months"), (365, "3 to 12 months")]:
        if day_float < limit_int:
            return text_str
    return "over a year"

# FUNCTION: RUN THE PROBE ON AN OPEN CONNECTION
def run_news_probe(app_in, first_year_int_in=2005, body_count_int_in=5):
    """
    Prints counts only: no headline, no error text, and no date or year whose sample month is not wholly before config.PRINT_DATES_BEFORE_STR.

    Args:
        app_in (NewsApp): Connected application
        first_year_int_in (int): Oldest year sampled
        body_count_int_in (int): Article bodies tried per answer

    Returns:
        bool: True when at least one provider returned a headline
    """
    # THE PROVIDERS
    provider_str_list = app_in.get_provider_code_str_list()
    if provider_str_list is None:
        print("❌ IBKR did not answer the provider request.")
        return False
    wanted_str_list = [code_str for code_str in FREE_PROVIDER_STR_LIST if code_str in provider_str_list]
    print(f"Providers of the account: {', '.join(sorted(provider_str_list)) or 'none'}")
    print(f"Free providers missing:   {', '.join(code_str for code_str in FREE_PROVIDER_STR_LIST if code_str not in provider_str_list) or 'none'}")
    if not wanted_str_list:
        print("❌ No free provider. Enable them in IB Gateway: Configure > Settings > API > News Configuration, then run this again.")
        return False
    # THE YEARS WHOSE JUNE ENDS BEFORE THE PRINT CUT-OFF, NEWEST FIRST
    year_int_list = [year_int for year_int in range(int(config.PRINT_DATES_BEFORE_STR[:4]), first_year_int_in - 1, -1) if f"{year_int}-07-01" <= config.PRINT_DATES_BEFORE_STR]
    found_bool = False
    # EACH PROVIDER, THROUGH SPY AND THROUGH ITS OWN BROADTAPE CONTRACT
    for provider_str in wanted_str_list:
        # THE BROADTAPE SYMBOL FOLLOWS THE DOCUMENTATION'S EXAMPLE ("BRF:BRF_ALL"); FOR THESE CODES IT IS A GUESS, WHICH THE PROBE SETTLES
        for label_str, contract in [("SPY", get_contract()), ("broadtape", get_broadtape_contract(provider_str))]:
            print(f"\n=== {provider_str} through {label_str} ===")
            id_dict = app_in.get_contract_id_dict(contract)
            if id_dict["status_str"] != "complete" or not id_dict["answer_list"]:
                print(f"  no contract ({get_problem_str(id_dict)})")
                continue
            contract_id_int = id_dict["answer_list"][0]
            # THE NEWEST HEADLINES: THE COUNT, THE COARSE SPAN, AND WHETHER BODIES COME
            newest_dict = app_in.get_headline_dict(contract_id_int, provider_str)
            newest_list = newest_dict["answer_list"]
            print(f"  newest: {len(newest_list)} headline(s), spanning {get_span_str(newest_dict)}, {len({answer[2] for answer in newest_list})} different id(s), "
                  f"{sum(get_news_utc_ts(answer[0]) is None for answer in newest_list)} unreadable time(s), more: {newest_dict['has_more_bool']} [{get_problem_str(newest_dict)}]")
            found_bool = found_bool or bool(newest_list)
            print_body_line(app_in, provider_str, "newest", newest_list[:body_count_int_in])
            # JUNE OF EACH PAST YEAR, ASKED BY ITS END DATE; STOP AFTER THREE YEARS IN A ROW WITH NOTHING
            empty_int, old_list = 0, []
            for year_int in year_int_list:
                start_ts, end_ts = pd.Timestamp(f"{year_int}-06-01", tz="UTC"), pd.Timestamp(f"{year_int}-07-01", tz="UTC")
                result_dict = app_in.get_headline_dict(contract_id_int, provider_str, "", f"{year_int}-06-30 23:59:59")
                count_dict = get_window_count_dict(result_dict, start_ts, end_ts)
                # A FULL ANSWER THAT NEVER LEAVES JUNE MEANS THERE MAY BE MORE
                full_str = "+" if count_dict["total_int"] >= HEADLINE_LIMIT_INT and count_dict["inside_int"] == count_dict["total_int"] else ""
                print(f"  June {year_int}: {count_dict['inside_int']}{full_str} headline(s) | answer: {count_dict['total_int']}, before June {count_dict['before_int']}, "
                      f"after June {count_dict['after_int']} [{get_problem_str(result_dict)}]")
                # KEEP A FEW ITEMS OF THE OLDEST JUNE THAT HAD ANY, TO TRY THEIR BODIES
                inside_list = [answer for answer in result_dict["answer_list"] if (ts := get_news_utc_ts(answer[0])) is not None and start_ts <= ts < end_ts]
                old_list = inside_list[:body_count_int_in] or old_list
                found_bool = found_bool or bool(inside_list)
                empty_int = 0 if inside_list or count_dict["before_int"] else empty_int + 1
                if empty_int == 3:
                    break
            print_body_line(app_in, provider_str, "oldest June with any", old_list)
            # HOW THE DATES BEHAVE (DECIDES HOW A COLLECTOR PAGES): THE NEWEST SAMPLED JUNE ASKED BY ITS START ONLY, THEN BY BOTH
            if year_int_list:
                year_int = year_int_list[0]
                start_ts, end_ts = pd.Timestamp(f"{year_int}-06-01", tz="UTC"), pd.Timestamp(f"{year_int}-07-01", tz="UTC")
                for mode_str, end_str in [("start only", ""), ("start and end", f"{year_int}-06-30 23:59:59")]:
                    result_dict = app_in.get_headline_dict(contract_id_int, provider_str, f"{year_int}-06-01 00:00:00", end_str)
                    count_dict = get_window_count_dict(result_dict, start_ts, end_ts)
                    print(f"  June {year_int}, {mode_str}: answer {count_dict['total_int']}, before June {count_dict['before_int']}, in June {count_dict['inside_int']}, "
                          f"after June {count_dict['after_int']} [{get_problem_str(result_dict)}]")
    # RETURN WHETHER ANYTHING CAME
    return found_bool

# FUNCTION: GET A PROVIDER'S BROADTAPE CONTRACT (THE PATTERN "BRFG:BRFG_ALL" ON EXCHANGE "BRFG" WORKED FOR BRFG AND DJNL)
def get_broadtape_contract(provider_str_in):
    return get_contract(f"{provider_str_in}:{provider_str_in}_ALL", "NEWS", "", provider_str_in, "")

# FUNCTION: PAGE BACK THROUGH ONE CONTRACT'S HISTORY AND PRINT COUNTS
def page_back_dict(app_in, contract_id_int_in, provider_str_in, newest_dict_in, first_year_int_in, max_page_int_in):
    """
    Args:
        app_in (NewsApp): Connected application
        contract_id_int_in (int): Contract id
        provider_str_in (str): Provider code
        newest_dict_in (dict): The answer without dates (the newest items)
        first_year_int_in (int): Stop once items are older than this year
        max_page_int_in (int): Most requests

    Returns:
        dict: year -> count, earliest UTC time, pages, stop reason, the cursor-to-newest gaps (hours)
    """
    # START FROM THE OLDEST OF THE NEWEST ITEMS
    seen_set = {answer[2] for answer in newest_dict_in["answer_list"]}
    ts_list = [ts for ts in (get_news_utc_ts(answer[0]) for answer in newest_dict_in["answer_list"]) if ts is not None]
    year_dict, gap_list, page_int, stop_str = {}, [], 0, f"{max_page_int_in} pages"
    for ts in ts_list:
        year_dict[ts.year] = year_dict.get(ts.year, 0) + 1
    cursor_ts = min(ts_list)
    while page_int < max_page_int_in:
        # ONE HOUR OF OVERLAP (THE CURSOR'S TIME ZONE IS UNKNOWN); REPEATS ARE DROPPED BY ARTICLE ID
        request_ts = cursor_ts + pd.Timedelta(hours=1)
        result_dict = app_in.get_headline_dict(contract_id_int_in, provider_str_in, request_ts.strftime("%Y-%m-%d %H:%M:%S"))
        page_int += 1
        if result_dict["status_str"] != "complete":
            stop_str = f"a request ended {get_problem_str(result_dict)}"
            break
        page_ts_list = [ts for ts in (get_news_utc_ts(answer[0]) for answer in result_dict["answer_list"]) if ts is not None]
        new_list = [answer for answer in result_dict["answer_list"] if answer[2] not in seen_set]
        if page_ts_list:
            gap_list.append((request_ts - max(page_ts_list)).total_seconds() / 3600)
        if not new_list or not page_ts_list:
            stop_str = "no older item"
            break
        for answer in new_list:
            seen_set.add(answer[2])
            if (ts := get_news_utc_ts(answer[0])) is not None:
                year_dict[ts.year] = year_dict.get(ts.year, 0) + 1
        if min(page_ts_list) >= cursor_ts:
            stop_str = "the cursor did not move back"
            break
        cursor_ts = min(page_ts_list)
        if cursor_ts.year < first_year_int_in:
            stop_str = f"reached {first_year_int_in}"
            break
    return {"year_dict": year_dict, "earliest_ts": cursor_ts, "page_int": page_int, "stop_str": stop_str, "gap_list": gap_list}

# FUNCTION: HOW FAR BACK EACH PROVIDER GOES, PAGING BACK THROUGH SPY AND ITS BROADTAPE CONTRACT (COUNTS ONLY)
def run_news_depth_probe(app_in, provider_str_list_in=None, first_year_int_in=2004, max_page_int_in=800):
    """
    Prints, per provider and contract: the newest answer's size, then (when it is full) the items per calendar year, the earliest year and why
    paging stopped. A year is named only when it ends before config.PRINT_DATES_BEFORE_STR; later items are never counted by period.

    Args:
        app_in (NewsApp): Connected application
        provider_str_list_in (list[str] | None): Providers (None = every provider of the account)
        first_year_int_in (int): Stop paging once items are older than this year
        max_page_int_in (int): Most requests per contract

    Returns:
        bool: True when at least one contract returned a headline
    """
    # THE PROVIDERS
    account_str_list = app_in.get_provider_code_str_list()
    if account_str_list is None:
        print("❌ IBKR did not answer the provider request.")
        return False
    provider_str_list = [code_str for code_str in (provider_str_list_in or account_str_list) if code_str in account_str_list]
    print(f"Providers probed: {', '.join(provider_str_list) or 'none'}")
    found_bool = False
    for provider_str in provider_str_list:
        for label_str, contract in [("SPY", get_contract()), ("broadtape", get_broadtape_contract(provider_str))]:
            print(f"\n=== {provider_str} through {label_str} ===")
            id_dict = app_in.get_contract_id_dict(contract)
            if id_dict["status_str"] != "complete" or not id_dict["answer_list"]:
                print(f"  no contract ({get_problem_str(id_dict)})")
                continue
            newest_dict = app_in.get_headline_dict(id_dict["answer_list"][0], provider_str)
            print(f"  newest: {len(newest_dict['answer_list'])} headline(s), more: {newest_dict['has_more_bool']} [{get_problem_str(newest_dict)}]")
            found_bool = found_bool or bool(newest_dict["answer_list"])
            if newest_dict["answer_list"]:
                print_body_line(app_in, provider_str, "newest", newest_dict["answer_list"][:3])
            if len(newest_dict["answer_list"]) < HEADLINE_LIMIT_INT:
                continue
            # PAGE BACK
            depth_dict = page_back_dict(app_in, id_dict["answer_list"][0], provider_str, newest_dict, first_year_int_in, max_page_int_in)
            shown_list = [year_int for year_int in sorted(depth_dict["year_dict"]) if f"{year_int}-12-31" < config.PRINT_DATES_BEFORE_STR]
            gap_list = sorted(depth_dict["gap_list"])
            print(f"  paged back {depth_dict['page_int']} request(s); stopped: {depth_dict['stop_str']}; "
                  f"median hours from cursor (read as UTC) to the newest item returned: {round(gap_list[len(gap_list) // 2], 1) if gap_list else 'n/a'}")
            earliest_str = str(depth_dict["earliest_ts"].year) if f"{depth_dict['earliest_ts'].year}-12-31" < config.PRINT_DATES_BEFORE_STR else "not shown (after the cut-off)"
            print(f"  earliest year reached: {earliest_str}")
            for year_int in shown_list:
                print(f"  {year_int}: {depth_dict['year_dict'][year_int]} headline(s)")
    return found_bool

# FUNCTION: TRY A FEW BODIES AND PRINT COUNTS
def print_body_line(app_in, provider_str_in, label_str_in, answer_list_in):
    """
    Args:
        app_in (NewsApp): Connected application
        provider_str_in (str): Provider code
        label_str_in (str): Which items these are
        answer_list_in (list): Headline tuples
    """
    # NOTHING TO TRY
    if not answer_list_in:
        return
    # ASK FOR EACH BODY
    result_list = [app_in.get_article_dict(provider_str_in, answer[2]) for answer in answer_list_in]
    body_list = [result_dict["answer_list"][0] for result_dict in result_list if result_dict["answer_list"]]
    length_list = sorted(len(str(body[1])) for body in body_list)
    problem_str = ", ".join(sorted({get_problem_str(result_dict) for result_dict in result_list if not result_dict["answer_list"]}))
    print(f"  bodies, {label_str_in}: {len(body_list)} of {len(answer_list_in)} received, {sum(int(body[0]) == 1 for body in body_list)} binary, "
          f"{sum('<' in str(body[1]) and '>' in str(body[1]) for body in body_list)} with HTML, median {length_list[len(length_list) // 2] if length_list else 0} characters"
          + (f" [{problem_str}]" if problem_str else ""))
