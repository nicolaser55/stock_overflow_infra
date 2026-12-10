import re
import sys
import getpass
import keyring

"""
Store the alert mail settings in this account's credential store (Windows Credential Manager), never in a file

    python scripts/machine/store_alert_mail.py              # asks for the bot address, its app password (hidden) and the address that receives alerts
    python scripts/machine/store_alert_mail.py --check      # says what is stored (lengths only, never a value)
    python scripts/machine/store_alert_mail.py --send-test  # sends one test mail with the stored settings

Run it as the account that runs the scheduled tasks (nico). The app password is the 16-letter one Google shows once (spaces are dropped). Keep
your own copy in Enpass. Read by ingest/scheduled.py (the same entries).
"""

# DEFINE THE ENTRIES (THE SAME AS ingest/scheduled.py; THIS SCRIPT DOES NOT IMPORT ingest SO IT CAN RUN BEFORE ANY TARGET ROOT EXISTS)
SERVICE_STR = "stock_overflow_infra"
FROM_USER_STR, SECRET_USER_STR, TO_USER_STR = "alert_mail_from", "alert_mail_app_password", "alert_mail_to"
ADDRESS_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# FUNCTION: SAY WHAT IS STORED
def print_check_bool():
    stored_dict = {user_str: keyring.get_password(SERVICE_STR, user_str) or "" for user_str in (FROM_USER_STR, SECRET_USER_STR, TO_USER_STR)}
    print(f"bot address:      {'stored, ' + str(len(stored_dict[FROM_USER_STR])) + ' characters' if stored_dict[FROM_USER_STR] else 'not stored'}")
    print(f"app password:     {'stored, ' + str(len(stored_dict[SECRET_USER_STR].replace(' ', ''))) + ' characters' if stored_dict[SECRET_USER_STR] else 'not stored'}")
    print(f"alert recipient:  {'stored, ' + str(len(stored_dict[TO_USER_STR])) + ' characters' if stored_dict[TO_USER_STR] else 'not stored'}")
    print(f"(backend {type(keyring.get_keyring()).__name__})")
    return all(stored_dict.values())

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    # CHECK ONLY
    if "--check" in sys.argv:
        raise SystemExit(0 if print_check_bool() else 1)
    # SEND A TEST MAIL WITH THE STORED SETTINGS
    if "--send-test" in sys.argv:
        from ingest import scheduled
        problem_str = scheduled.send_alert_str("test mail", "This is a test of the Stock Overflow infra alerts. Nothing failed.")
        print(f"❌ Not sent: {problem_str}" if problem_str else "✅ Test mail sent: check the inbox (and the spam folder) of the alert recipient")
        raise SystemExit(1 if problem_str else 0)
    # ASK FOR THE THREE SETTINGS
    from_str = input("Bot address that sends the alerts (the Gmail account of the app password): ").strip()
    secret_str = getpass.getpass("Its app password (16 letters, hidden; spaces are fine), then Enter: ").replace(" ", "").strip()
    to_str = input("Address that receives the alerts: ").strip()
    if not (ADDRESS_RX.match(from_str) and ADDRESS_RX.match(to_str)):
        print("❌ Both addresses must look like name@domain. Nothing stored.")
        raise SystemExit(1)
    if not (len(secret_str) == 16 and secret_str.isalpha()):
        print(f"❌ A Google app password is 16 letters; got {len(secret_str)} characters. Nothing stored.")
        raise SystemExit(1)
    # STORE THEM AND READ THEM BACK
    for user_str, value_str in [(FROM_USER_STR, from_str), (SECRET_USER_STR, secret_str), (TO_USER_STR, to_str)]:
        keyring.set_password(SERVICE_STR, user_str, value_str)
    ok_bool = (keyring.get_password(SERVICE_STR, FROM_USER_STR) == from_str and keyring.get_password(SERVICE_STR, SECRET_USER_STR) == secret_str
               and keyring.get_password(SERVICE_STR, TO_USER_STR) == to_str)
    print(f"{'✅ Stored' if ok_bool else '❌ Not stored'} in {type(keyring.get_keyring()).__name__} under {SERVICE_STR}")
    raise SystemExit(0 if ok_bool else 1)
