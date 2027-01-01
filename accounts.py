"""
Player accounts: a name and a password for each empire.

They are only needed by people who reach the server through the network.
Someone playing on the very same computer picks an empire from the list, as always.
"""
import hashlib
import json
import os
import threading
import time
import unicodedata

from werkzeug.security import check_password_hash, generate_password_hash

from bundle import DATA_DIR

ACCOUNTS_FILE = os.path.join(DATA_DIR, "accounts.json")
NAME_MIN, NAME_MAX = 3, 20
PASSWORD_MIN, PASSWORD_MAX = 6, 128

lock = threading.RLock()

def private_open(path):
    "Opens a file for writing that only the current user can read"
    os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8")

def secret_key() -> str:
    "The key that signs the session cookies. It is kept, so a restart does not log anyone out"
    path = os.path.join(DATA_DIR, "secret_key")
    if not os.path.exists(path):
        with private_open(path) as f:
            f.write(os.urandom(32).hex())
    with open(path) as f:
        return f.read().strip()

def clean_name(name: str) -> str:
    name = unicodedata.normalize("NFKC", name or "")
    return " ".join("".join(c for c in name if c.isprintable() and c not in "<>&\"'\\").split())

def _load() -> dict:
    # Always read: tools/manage_accounts.py may have changed it
    if not os.path.exists(ACCOUNTS_FILE):
        return {}
    with open(ACCOUNTS_FILE, encoding="utf-8") as f:
        return json.load(f)

def _store(accounts: dict):
    with private_open(ACCOUNTS_FILE + ".tmp") as f:
        json.dump(accounts, f, indent=4, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(ACCOUNTS_FILE + ".tmp", ACCOUNTS_FILE)

def all_accounts() -> dict:
    with lock:
        return _load()

def check_new(name: str, password: str) -> str:
    "Returns what is wrong with the data of a new account, or None"
    if not NAME_MIN <= len(name) <= NAME_MAX:
        return "error_name"
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        return "error_password"
    return None

def create(name: str, password: str, make_userid) -> str:
    """
    Creates an account and returns its USERID, or None if the name is taken.
    make_userid is called only when the name is free.
    """
    password_hash = generate_password_hash(password)
    with lock:
        accounts = _load()
        if name.casefold() in accounts:
            return None
        userid = make_userid()
        accounts[name.casefold()] = {"name": name, "password": password_hash, "userid": userid}
        _store(accounts)
        return userid

def set_password(name: str, password: str, userid: str):
    "Creates or replaces the account of an existing empire"
    with lock:
        before = _load()
        accounts = {k: v for k, v in before.items() if v["userid"] != userid}
        if name.casefold() in accounts:
            raise ValueError("name taken by another empire")
        accounts[name.casefold()] = {"name": name, "password": generate_password_hash(password), "userid": userid}
        for account in before.values():
            if account["userid"] == userid:
                accounts[name.casefold()].update({key: account[key] for key in ("admin", "google", "email") if key in account})
        _store(accounts)

def set_admin(name: str, password: str):
    """
    Creates an administrator, or makes one of an existing account, which gets the new password.
    An administrator has no empire (userid None) until they want to play.
    """
    with lock:
        accounts = _load()
        account = accounts.setdefault(name.casefold(), {"name": name, "userid": None})
        account.update(password=generate_password_hash(password), admin=True)
        _store(accounts)

def change(name: str, **values):
    with lock:
        accounts = _load()
        accounts[name.casefold()].update(values)
        _store(accounts)

def change_password(name: str, password: str):
    change(name, password=generate_password_hash(password))

def by_userid(userid: str) -> dict:
    return next((a for a in all_accounts().values() if userid and a["userid"] == userid), None)

def by_google(who: str) -> dict:
    return next((a for a in all_accounts().values() if who and a.get("google") == who), None)

def by_email(email: str) -> dict:
    return next((a for a in all_accounts().values() if email and a.get("email") == email), None)

def backup() -> str:
    "Copies the accounts as they are now, before changing them by hand. Returns where, or None if there are none"
    with lock:
        if not os.path.exists(ACCOUNTS_FILE):
            return None
        folder = os.path.join(DATA_DIR, "backups")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.join(folder, time.strftime("accounts-%Y%m%d-%H%M%S.json"))
        with open(ACCOUNTS_FILE, encoding="utf-8") as original, private_open(path) as copy:
            copy.write(original.read())
        return path

def link_google(name: str, who: str) -> bool:
    "Each Google account is of one player only"
    with lock:
        owner = by_google(who)
        if owner and owner["name"].casefold() != name.casefold():
            return False
        change(name, google=who)
        return True

def stamp(account: dict) -> str:
    "Changes with the password, so the sessions opened with the previous one are no longer valid"
    return hashlib.sha256(account["password"].encode()).hexdigest()[:16]

_DUMMY_HASH = generate_password_hash("no such account")

def login(name: str, password: str) -> dict:
    "Returns the account, or None if the name or the password are wrong"
    account = all_accounts().get(clean_name(name).casefold())
    # Check always something, so the time taken does not tell which names exist
    ok = check_password_hash(account["password"] if account else _DUMMY_HASH, password[:PASSWORD_MAX])
    return account if account and ok else None

class Throttle:
    "Allows each key (an IP address) a number of attempts per period"

    def __init__(self, attempts: int, seconds: int):
        self.attempts = attempts
        self.seconds = seconds
        self.log = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            if len(self.log) > 10000:
                self.log = {k: v for k, v in self.log.items() if v and now - v[-1] < self.seconds}
            recent = [t for t in self.log.get(key, []) if now - t < self.seconds]
            allowed = len(recent) < self.attempts
            if allowed:
                recent.append(now)
            self.log[key] = recent
            return allowed
