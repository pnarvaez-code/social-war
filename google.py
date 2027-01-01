"""
Google accounts, to enter and to recover a forgotten password. Optional: the owner of the server registers it in
Google (see deploy/README.md), and tools/manage_accounts.py google keeps the data in data/google.json. Private!

Only the identifier that Google gives to each person is asked for and kept, not the name nor the address.
"""
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from accounts import private_open
from bundle import DATA_DIR

CONFIG_FILE = os.path.join(DATA_DIR, "google.json")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
MAX_SECONDS = 60 * 10 # To choose the account

class GoogleError(Exception):
    pass

def config() -> dict:
    "Always read: tools/manage_accounts.py may have changed it. None if Google is not used"
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if data["client_id"] and data["client_secret"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None

def configure(client_id: str, client_secret: str):
    with private_open(CONFIG_FILE) as f:
        json.dump({"client_id": client_id, "client_secret": client_secret}, f, indent=4)

def _base64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

def begin(redirect_uri: str, language: str) -> tuple[str, dict]:
    "Returns the address to send the person to, and what has to be kept until they return"
    kept = {"state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24), "verifier": secrets.token_urlsafe(48), "time": int(time.time())}
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": config()["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid",
        "state": kept["state"],
        "nonce": kept["nonce"],
        "code_challenge": _base64(hashlib.sha256(kept["verifier"].encode()).digest()),
        "code_challenge_method": "S256",
        "prompt": "select_account",
        "hl": language,
    }), kept

def finish(kept: dict, state: str, code: str, redirect_uri: str) -> str:
    "Returns who it is, for Google. It has to be the same browser that began, a while ago at most"
    settings = config()
    if not settings or not kept or not code or not secrets.compare_digest(kept["state"].encode(), (state or "").encode()):
        raise GoogleError("it did not begin here")
    if time.time() - kept["time"] > MAX_SECONDS:
        raise GoogleError("too late")
    data = urllib.parse.urlencode({
        "client_id": settings["client_id"],
        "client_secret": settings["client_secret"],
        "code": code,
        "code_verifier": kept["verifier"],
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(TOKEN_URL, data), timeout=10) as response:
            token = json.load(response)["id_token"]
        # It comes straight from Google and not through the browser, so its signature does not have to be checked
        body = token.split(".")[1]
        person = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        valid = (person["iss"] in ISSUERS and person["aud"] == settings["client_id"]
            and person["exp"] > time.time() - 60 and person["nonce"] == kept["nonce"])
        who = str(person["sub"])
    except urllib.error.HTTPError as e: # Google says why, for instance a wrong secret
        raise GoogleError(f"{e.code} {e.read(300).decode(errors='replace')}")
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        raise GoogleError(repr(e))
    if not valid or not who:
        raise GoogleError("not a valid answer")
    return who
