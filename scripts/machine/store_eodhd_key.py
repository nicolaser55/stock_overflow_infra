import sys
import getpass
import keyring

"""
Store the EODHD API token in this machine's credential store (Windows Credential Manager), never in a file

    python scripts/machine/store_eodhd_key.py            # asks for the token (typed text is hidden), stores it, checks it was stored
    python scripts/machine/store_eodhd_key.py --check    # says whether a token is stored (prints its length only)

The token is never printed. Keep your own copy in Enpass. It is on eodhd.com under Settings (API token).
"""

# DEFINE THE ENTRY (THE SAME AS ingest/eodhd.py)
SERVICE_STR, USERNAME_STR = "stock_overflow_infra", "eodhd_api_token"

# IF THE FILE IS RUN DIRECTLY
if __name__ == "__main__":
    # CHECK ONLY
    if "--check" in sys.argv:
        token_str = keyring.get_password(SERVICE_STR, USERNAME_STR)
        print(f"EODHD token stored: {'yes, ' + str(len(token_str)) + ' characters' if token_str else 'no'} (backend {type(keyring.get_keyring()).__name__})")
        raise SystemExit(0 if token_str else 1)
    # ASK FOR THE TOKEN WITHOUT ECHO
    token_str = getpass.getpass("Paste the EODHD API token (hidden), then Enter: ").strip()
    if not (10 <= len(token_str) <= 64 and all(char_str.isascii() and (char_str.isalnum() or char_str == ".") for char_str in token_str)):
        print(f"❌ An EODHD token is letters, digits and dots, 10 to 64 characters; got {len(token_str)} characters. Nothing stored.")
        raise SystemExit(1)
    # STORE IT AND READ IT BACK
    keyring.set_password(SERVICE_STR, USERNAME_STR, token_str)
    ok_bool = keyring.get_password(SERVICE_STR, USERNAME_STR) == token_str
    print(f"{'✅ Stored' if ok_bool else '❌ Not stored'} in {type(keyring.get_keyring()).__name__} as {SERVICE_STR} / {USERNAME_STR}")
    raise SystemExit(0 if ok_bool else 1)
