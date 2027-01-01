"""
Forgotten passwords, by mail. Each player confirms an address, and can ask for a link that lets them choose another
password: for one hour, and once. Administrators can not: their password is changed from the server itself.

data/recovery.json keeps the links that were sent, but only their hash: who reads it can not use them.
"""
import hashlib
import html
import json
import os
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import accounts
import mail
from bundle import DATA_DIR
from texts import TEXTS

LINKS_FILE = os.path.join(DATA_DIR, "recovery.json")
RESET, CONFIRM = "reset", "confirm"
SECONDS = {RESET: 60 * 60, CONFIRM: 60 * 60 * 24}
EMAIL_MAX = 254

# Nobody can use the game to fill someone's mailbox, nor to exhaust what Gmail lets send in a day (500)
address_throttle = accounts.Throttle(attempts=3, seconds=60 * 60)
day_throttle = accounts.Throttle(attempts=300, seconds=60 * 60 * 24)

# Apart, so the answer takes the same time whether the address is of someone or not
_mailman = ThreadPoolExecutor(1, "mail")

def clean_email(email: str) -> str:
    "The address as it is kept, or None if it is not one"
    email = (email or "").strip().lower()
    valid = len(email) <= EMAIL_MAX and re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@([a-z0-9-]+\.)+[a-z0-9-]{2,}", email)
    return email if valid else None

def _load() -> dict:
    try:
        with open(LINKS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def _store(links: dict):
    with accounts.private_open(LINKS_FILE + ".tmp") as f:
        json.dump({k: v for k, v in links.items() if v["until"] > time.time()}, f, indent=4)
    os.replace(LINKS_FILE + ".tmp", LINKS_FILE)

def _key(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()

def issue(purpose: str, account: dict, email: str) -> str:
    "Returns the secret that goes in the link"
    token = secrets.token_urlsafe(32)
    with accounts.lock:
        links = _load()
        links[_key(token)] = {"purpose": purpose, "name": account["name"].casefold(), "stamp": accounts.stamp(account),
            "email": email, "until": int(time.time()) + SECONDS[purpose]}
        _store(links)
    return token

def _find(purpose: str, token: str) -> tuple[dict, dict]:
    link = _load().get(_key(token))
    if not link or link["purpose"] != purpose or link["until"] <= time.time():
        return None, None
    account = accounts.all_accounts().get(link["name"])
    # With another password, or for an administrator, the links sent before are worth nothing
    if not account or account.get("admin") or accounts.stamp(account) != link["stamp"]:
        return None, None
    if purpose == RESET and account.get("email") != link["email"]:
        return None, None
    return link, account

def look(purpose: str, token: str) -> dict:
    "The account of a link that can still be used, or None. Opening it does not spend it: some mail programs do"
    return _find(purpose, token)[1]

def _spend(token: str):
    links = _load()
    links.pop(_key(token), None)
    _store(links)

def reset(token: str, password: str) -> dict:
    "Changes the password and returns the account, or None if the link is no longer valid"
    with accounts.lock:
        account = look(RESET, token)
        if account:
            _spend(token)
            accounts.change_password(account["name"], password)
        return account

def confirm(token: str) -> str:
    "Returns what happened, as in texts.py"
    with accounts.lock:
        link, account = _find(CONFIRM, token)
        if not account:
            return "link_invalid"
        _spend(token)
        owner = accounts.by_email(link["email"])
        if owner and owner["name"] != account["name"]:
            return "email_taken"
        accounts.change(account["name"], email=link["email"])
        return "email_done"

def _send(purpose: str, account: dict, email: str, language: str):
    settings = mail.config()
    if not settings or not address_throttle.allow(email) or not day_throttle.allow("all"):
        return
    t = TEXTS[language]
    # The address of the game is the one written in the server, never the one that the request says
    link = f"{settings['url']}/{purpose}?token={issue(purpose, account, email)}"
    hello, why, button, ignore = (t[f"mail_{purpose}_{part}"] for part in ("hello", "why", "button", "ignore"))
    hello = hello.format(name=account["name"])
    page = (f'<div style="font:16px/1.5 sans-serif;color:#26300c;max-width:480px"><h2>Social Wars</h2><p>{html.escape(hello)}</p>'
        f'<p>{html.escape(why)}</p><p><a href="{html.escape(link)}" style="display:inline-block;padding:12px 24px;border-radius:8px;'
        f'background:#17738c;color:#fff;font-weight:bold;text-decoration:none">{html.escape(button)}</a></p>'
        f'<p style="font-size:13px;color:#55602d">{html.escape(ignore)}</p></div>')
    try:
        mail.send(settings, email, t[f"mail_{purpose}_subject"], f"{hello}\n\n{why}\n\n{link}\n\n{ignore}\n", page)
        print("[MAIL] Sent:", purpose)
    except OSError as e: # Without the details, which may have the address
        print("[MAIL] Could not be sent:", type(e).__name__, getattr(e, "smtp_code", ""))

def _ask_reset(email: str, language: str):
    account = accounts.by_email(email)
    if account and not account.get("admin"):
        _send(RESET, account, email, language)

def _in_background(job, *args):
    def run():
        try:
            job(*args)
        except Exception as e:
            print("[MAIL]", type(e).__name__)
    return _mailman.submit(run)

def ask_reset(email: str, language: str):
    "Sends a link if the address is of someone. Whoever asks can not know it"
    return _in_background(_ask_reset, clean_email(email), language)

def ask_confirm(account: dict, email: str, language: str):
    return _in_background(_send, CONFIRM, account, clean_email(email), language)
