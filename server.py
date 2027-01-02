print (" [+] Loading basics...")
import os
import sys
import json
import gzip
import hashlib
import argparse
import functools

# Parsed before anything heavy loads, so --help/bad args answer immediately
_argparser = argparse.ArgumentParser(description="Social Wars Server")
_argparser.add_argument("--host", "--ip", dest="host", default="127.0.0.1", help="Host/IP address to bind to (default: 127.0.0.1)")
_argparser.add_argument("--port", dest="port", type=int, default=5055, help="Port to listen on (default: 5055)")
_argparser.add_argument("--public-url", dest="public_url", default=None, help="URL the client reaches the server at (default: the one in the address bar of the browser)")
_argparser.add_argument("--require-login", dest="require_login", action="store_true", help="Ask for name and password also to the players on this computer")
_argparser.add_argument("--threads", dest="threads", type=int, default=16, help="Requests served at the same time (default: 16)")
_argparser.add_argument("--client-ip-header", dest="client_ip_header", default=None, help="Only if every request comes through a proxy on another computer: the header where it writes the address of the visitor, such as Fly-Client-IP")
_args = _argparser.parse_args()

if os.name == 'nt':
    os.system("color")
    os.system("title Social Wars Server")
elif sys.stdout.isatty():
    sys.stdout.write("\x1b]2;Social Wars Server\x07")

print (" [+] Loading game config...")
from get_game_config import get_game_config_json

print (" [+] Loading players...")
from get_player_info import get_player_info, get_neighbor_info
from sessions import load_saves, load_static_villages, load_quests, all_saves_userid, all_saves_info, save_info, new_village, fb_friends_str
from sessions import lock as saves_lock, save_session, session as save_of
load_saves()
print (" [+] Loading static villages...")
load_static_villages()
print (" [+] Loading quests...")
load_quests()

# print (" [+] Loading auction house data...")
# from auctions import AuctionHouse
# auction_house = AuctionHouse()

print (" [+] Loading server...")
import mimetypes
from flask import Flask, Response, render_template, send_from_directory, request, redirect, session, jsonify, abort
from flask.sessions import SecureCookieSessionInterface
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import safe_join
import accounts
import battles
import effects
import google
import grants
from command import command
from engine import complete_tutorial, timestamp_now, tutorial_pending
import languages
import mail
import recovery
from texts import get_language, get_texts
from version import version_name
from bundle import ASSETS_DIR, ASSETS_HD_DIR, CLIENT_DIR, DATA_DIR, STUB_DIR, TEMPLATES_DIR
from constants import Quests

# Do not depend on what the operating system knows
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/x-shockwave-flash", ".swf")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/manifest+json", ".webmanifest")

BIND_HOST = _args.host
BIND_PORT = _args.port
PUBLIC_URL = _args.public_url.rstrip("/") if _args.public_url else None
GAMEVERSION = "Basesec_1.5.4.swf"
LOCALHOST = ("127.0.0.1", "::1")

class SessionInterface(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        return request.is_secure # HTTPS only cookie when played through HTTPS

app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=None)
app.session_interface = SessionInterface()
app.secret_key = accounts.secret_key()
app.config["SESSION_COOKIE_NAME"] = "socialwars"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = 60 * 60 * 24 * 30
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

class LocalProxyFix:
    "Trusts the X-Forwarded-* headers only if they come from a proxy on this computer"

    def __init__(self, wsgi_app):
        self.direct = wsgi_app
        self.proxied = ProxyFix(wsgi_app, x_for=1, x_proto=1, x_host=1)

    def __call__(self, environ, start_response):
        if environ.get("REMOTE_ADDR") in LOCALHOST and "HTTP_X_FORWARDED_FOR" in environ:
            environ["socialwars.proxied"] = True
            return self.proxied(environ, start_response)
        return self.direct(environ, start_response)

class HostingProxyFix:
    "For a hosting where nobody can reach the server but through its proxy. See --client-ip-header"

    def __init__(self, wsgi_app, header):
        self.wsgi_app = wsgi_app
        self.key = "HTTP_" + header.upper().replace("-", "_")

    def __call__(self, environ, start_response):
        environ["socialwars.proxied"] = True
        environ["REMOTE_ADDR"] = environ.get(self.key) or environ.get("REMOTE_ADDR", "")
        if environ.get("HTTP_X_FORWARDED_PROTO") in ("http", "https"):
            environ["wsgi.url_scheme"] = environ["HTTP_X_FORWARDED_PROTO"]
        return self.wsgi_app(environ, start_response)

app.wsgi_app = HostingProxyFix(app.wsgi_app, _args.client_ip_header) if _args.client_ip_header else LocalProxyFix(app.wsgi_app)

print (" [+] Configuring server routes...")

###########
# HELPERS #
###########

mail_throttle = accounts.Throttle(attempts=5, seconds=60 * 15)
link_throttle = accounts.Throttle(attempts=20, seconds=60 * 5)
google_throttle = accounts.Throttle(attempts=20, seconds=60 * 5)
login_throttle = accounts.Throttle(attempts=10, seconds=60 * 5)
signup_throttle = accounts.Throttle(attempts=5, seconds=60 * 60)

def is_local() -> bool:
    "Is the player sitting at the computer that runs the server?"
    return (not _args.require_login
        and request.remote_addr in LOCALHOST
        and not request.environ.get("socialwars.proxied")
        and request.host.rsplit(":", 1)[0] in ("127.0.0.1", "localhost", "[::1]"))

def current_player() -> str:
    "USERID of who is logged in, or None"
    USERID = session.get("USERID")
    if USERID not in all_saves_userid():
        return None
    # Whoever was inside with a previous password goes out
    if "ADMIN" in session:
        return USERID if current_admin() else None
    account = accounts.by_userid(USERID)
    if account and accounts.stamp(account) != session.get("STAMP"):
        return None
    return USERID

def current_account() -> dict:
    "Account of who is logged in. None also for who plays at this computer without one"
    return current_admin() or accounts.by_userid(current_player())

def current_admin() -> dict:
    "Account of the administrator who is logged in, or None"
    account = accounts.all_accounts().get(session.get("ADMIN"))
    if account and account.get("admin") and session.get("ADMIN_STAMP") == accounts.stamp(account):
        return account
    return None

def enter_admin(account: dict):
    session.clear()
    session.permanent = True
    session["ADMIN"] = account["name"].casefold()
    session["ADMIN_STAMP"] = accounts.stamp(account)
    if account["userid"]:
        session["USERID"] = account["userid"]
    print("[LOGIN] ADMIN:", account["name"])
    return redirect("/admin")

def player_required(route):
    "For the requests of the game: a player can only act on their own empire"
    @functools.wraps(route)
    def wrapper(*args, **kwargs):
        USERID = current_player()
        if USERID is None or request.values.get("USERID", request.values.get("user_id")) != USERID:
            abort(403)
        return route(*args, **kwargs)
    return wrapper

@functools.lru_cache(maxsize=1)
def client_version() -> str:
    "Changes with the game client, so browsers do not use an old copy with a new page"
    with open(os.path.join(ASSETS_HD_DIR, "flash", GAMEVERSION), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:10]

def enter(USERID: str):
    session.clear()
    session.permanent = True
    session["USERID"] = USERID
    account = accounts.by_userid(USERID)
    if account:
        session["STAMP"] = accounts.stamp(account)
    print("[LOGIN] USERID:", USERID)
    return redirect("/play.html")

def login_page(error: str = None, status: int = 200, **values):
    # An administrator always needs the password
    local = is_local() and request.path != "/admin"
    USERID = current_player()
    values.setdefault("recovering", recovering() if request.path == "/recover" else None)
    return render_template("login.html",
        t=get_texts(request), error=error, local=local, admin=current_admin(),
        saves_info=all_saves_info() if local else [],
        player=save_info(USERID) if USERID else None,
        google=google.config() is not None, account=current_account(), notice=session.pop("NOTICE", None),
        mail=mail.config() is not None, email=request.form.get("email", ""),
        name=request.form.get("name", ""), signup=request.path == "/new.html",
        limits=accounts, version=version_name, **values), status

@functools.lru_cache(maxsize=8)
def gzipped_file(path: str, mtime: float) -> bytes:
    with open(path, "rb") as f:
        return gzip.compress(f.read(), 6)

@app.context_processor
def page_variables():
    return {"languages": languages.LANGUAGES}

@app.after_request
def finish_response(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    # Game data is big and compresses very well
    if (response.status_code == 200 and not response.direct_passthrough
            and "Content-Encoding" not in response.headers
            and response.mimetype in ("application/json", "text/html")
            and "gzip" in request.accept_encodings):
        response.vary.add("Accept-Encoding")
        data = response.get_data()
        if len(data) > 1024:
            response.set_data(gzip.compress(data, 5))
            response.headers["Content-Encoding"] = "gzip"
    return response

##########
# ROUTES #
##########

__STATIC_ROOT = "/static/socialwars"
__DYNAMIC_ROOT = "/dynamic/menvswomen/srvsexwars"

## PAGES AND RESOURCES

@app.route("/", methods=['GET'])
def index():
    if is_local():
        # Reload saves (not static villages nor quests). Allows saves modification without server reset
        load_saves()
    return login_page()

@app.route("/", methods=['POST'])
def login():
    # Someone at this computer just picks an empire
    if is_local() and "USERID" in request.form:
        if request.form["USERID"] not in all_saves_userid():
            return login_page("error_login", 404)
        return enter(request.form["USERID"])
    if not login_throttle.allow(request.remote_addr):
        return login_page("error_throttle", 429)
    account = accounts.login(request.form.get("name", ""), request.form.get("password", ""))
    if account and account.get("admin"):
        response = enter_admin(account)
        session["WEAK_PASSWORD"] = accounts.clean_name(request.form["password"]).casefold() == account["name"].casefold()
        return response
    USERID = account["userid"] if account else None
    if USERID not in all_saves_userid():
        return login_page("error_login", 401)
    return enter(USERID)

@app.route("/new.html", methods=['GET'])
def new_page():
    return login_page()

@app.route("/new.html", methods=['POST'])
def new():
    name = accounts.clean_name(request.form.get("name", ""))
    password = request.form.get("password", "")
    if is_local() and not password:
        return enter(new_village(name[:accounts.NAME_MAX]))
    error = accounts.check_new(name, password)
    email = request.form.get("email", "").strip() if mail.config() else ""
    if not error and email and not recovery.clean_email(email):
        error = "error_email"
    if error:
        return login_page(error, 400)
    if not signup_throttle.allow(request.remote_addr):
        return login_page("error_throttle", 429)
    USERID = accounts.create(name, password, lambda: new_village(name))
    if USERID is None:
        return login_page("error_taken", 409)
    response = enter(USERID)
    if email:
        recovery.ask_confirm(accounts.by_userid(USERID), email, get_language(request))
    return ask_google("link") if request.form.get("google") and google.config() else response

@app.route("/language/<language>")
def choose_language(language):
    page = request.args.get("next")
    response = redirect(page if page in ("/", "/new.html", "/forgot", "/email") else "/")
    if language in languages.LANGUAGES:
        response.set_cookie("language", language, max_age=60 * 60 * 24 * 365, samesite="Lax")
    return response

@app.route("/logout", methods=['POST'])
def logout():
    session.clear()
    return redirect("/")

## GOOGLE

def google_return_url() -> str:
    "Google only accepts the addresses that the owner of the server wrote there"
    return (PUBLIC_URL or request.host_url.rstrip("/")) + "/google/return"

def notice(text: str, page: str = "/"):
    session["NOTICE"] = text
    return redirect(page)

def ask_google(purpose: str):
    url, kept = google.begin(google_return_url(), get_language(request))
    session["GOOGLE"] = {**kept, "purpose": purpose}
    return redirect(url)

@app.route("/google/<purpose>", methods=['POST'])
def google_begin(purpose):
    """enter: to play. recover: to choose another password. link: an account that is already inside, to do the
    other two from then on"""
    if purpose not in ("enter", "recover", "link") or not google.config():
        return notice("google_failed")
    if not google_throttle.allow(request.remote_addr):
        return login_page("error_throttle", 429)
    if purpose == "link" and current_account() is None:
        return redirect("/")
    return ask_google(purpose)

@app.route("/google/return")
def google_return():
    kept = session.pop("GOOGLE", None)
    if request.args.get("error") == "access_denied": # They changed their mind
        return redirect("/")
    try:
        who = google.finish(kept, request.args.get("state"), request.args.get("code"), google_return_url())
    except google.GoogleError as e:
        print("[GOOGLE]", e)
        return notice("google_failed")
    if kept["purpose"] == "link":
        account = current_account()
        if account is None:
            return redirect("/")
        return notice("google_done" if accounts.link_google(account["name"], who) else "google_taken")
    account = accounts.by_google(who)
    if account is None or not (account.get("admin") or account["userid"] in all_saves_userid()):
        return notice("google_unknown")
    if kept["purpose"] == "recover":
        session["RECOVER"] = {"name": account["name"], "stamp": accounts.stamp(account), "time": timestamp_now()}
        return redirect("/recover")
    return enter_admin(account) if account.get("admin") else enter(account["userid"])

def recovering() -> dict:
    "The account whose password can be changed without the previous one: for a while, and once"
    data = session.get("RECOVER")
    account = accounts.all_accounts().get(data["name"].casefold()) if data else None
    if account and accounts.stamp(account) == data["stamp"] and timestamp_now() - data["time"] < google.MAX_SECONDS:
        return account
    return None

@app.route("/recover", methods=['GET', 'POST'])
def recover():
    account = recovering()
    if account is None:
        return redirect("/")
    if request.method == "GET":
        return login_page()
    password = request.form.get("password", "")
    if accounts.check_new(account["name"], password):
        return login_page("error_password", 400)
    accounts.change_password(account["name"], password)
    print("[GOOGLE] New password for:", account["name"])
    account = accounts.all_accounts()[account["name"].casefold()]
    return enter_admin(account) if account.get("admin") else enter(account["userid"])

## MAIL

@app.route("/forgot", methods=['GET', 'POST'])
def forgot():
    "Asks for a link to choose another password. The answer is always the same, so nobody learns who plays here"
    if request.method == "GET" or not mail.config():
        return login_page(forgot=True)
    if not mail_throttle.allow(request.remote_addr):
        return login_page("error_throttle", 429, forgot=True)
    recovery.ask_reset(request.form.get("email", ""), get_language(request))
    return notice("forgot_sent", "/forgot")

@app.route("/reset", methods=['GET', 'POST'])
def reset():
    "The link of the mail. Only the form spends it"
    if not link_throttle.allow(request.remote_addr):
        return login_page("error_throttle", 429, forgot=True)
    token = request.values.get("token", "")
    account = recovery.look(recovery.RESET, token)
    if account is None:
        return login_page("link_invalid", 410, forgot=True)
    if request.method == "GET":
        return private_link(login_page(recovering=account, token=token))
    password = request.form.get("password", "")
    if accounts.check_new(account["name"], password):
        return private_link(login_page("error_password", 400, recovering=account, token=token))
    if recovery.reset(token, password) is None: # It was used meanwhile
        return login_page("link_invalid", 410, forgot=True)
    print("[MAIL] New password for:", account["name"])
    session.clear()
    return notice("reset_done")

@app.route("/confirm", methods=['GET', 'POST'])
def confirm():
    "The link of the mail that proves that the address is theirs"
    if not link_throttle.allow(request.remote_addr):
        return login_page("error_throttle", 429)
    token = request.values.get("token", "")
    account = recovery.look(recovery.CONFIRM, token)
    if account is None:
        return notice("link_invalid")
    if request.method == "GET":
        return private_link(login_page(confirming=account, token=token))
    return notice(recovery.confirm(token))

def private_link(page):
    "The address of the page has a secret, so it is not told to any other"
    response = app.make_response(page)
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

@app.route("/email", methods=['GET', 'POST'])
def email():
    "The address to recover the password, for who is already inside. It asks for the password, to not trust an open session"
    account = current_account()
    if account is None or account.get("admin") or not mail.config():
        return redirect("/")
    if request.method == "GET":
        return login_page(choosing_email=True)
    if not login_throttle.allow(request.remote_addr):
        return login_page("error_throttle", 429, choosing_email=True)
    if not recovery.clean_email(request.form.get("email")):
        return login_page("error_email", 400, choosing_email=True)
    if not accounts.login(account["name"], request.form.get("password", "")):
        return login_page("admin_wrong_password", 401, choosing_email=True)
    if not mail_throttle.allow(request.remote_addr):
        return login_page("error_throttle", 429, choosing_email=True)
    recovery.ask_confirm(account, request.form["email"], get_language(request))
    return notice("email_sent", "/email")

## ADMINISTRATION

def admin_page(message: str = None, error: str = None, status: int = 200, **values):
    with saves_lock:
        owners = {a["userid"]: a["name"] for a in accounts.all_accounts().values() if a["userid"]}
        players = [{**save, "account": owners.get(save["userid"]), "balance": grants.balance(save["userid"])} for save in all_saves_info()]
    players.sort(key=lambda player: player["name"].casefold())
    return render_template("admin.html",
        t=get_texts(request), admin=current_admin(), players=players, resources=grants.RESOURCES, max_amount=grants.MAX_AMOUNT,
        weak=session.get("WEAK_PASSWORD"), message=message, error=error, limits=accounts, version=version_name, **values), status

def admin_required(route):
    @functools.wraps(route)
    def wrapper(*args, **kwargs):
        if current_admin() is None:
            return login_page(None, 401)
        return route(*args, **kwargs)
    return wrapper

@app.route("/admin")
@admin_required
def admin():
    done = session.pop("ADMIN_DONE", None)
    return admin_page(message=done)

@app.route("/admin/grant", methods=['POST'])
@admin_required
def admin_grant():
    USERID = request.form.get("USERID")
    if USERID not in all_saves_userid():
        return admin_page(error="admin_no_player", status=404)
    try:
        amounts = grants.parse(request.form)
    except ValueError:
        return admin_page(error="admin_bad_amount", status=400)
    if not amounts:
        return admin_page(error="admin_no_amount", status=400)
    grants.add(USERID, amounts)
    print(f"[GRANT] {current_admin()['name']} gives {amounts} to USERID {USERID}")
    session["ADMIN_DONE"] = {"name": save_info(USERID)["name"], "amounts": amounts}
    return redirect("/admin")

@app.route("/admin/password", methods=['POST'])
@admin_required
def admin_password():
    account = current_admin()
    password = request.form.get("password", "")
    if not login_throttle.allow(request.remote_addr):
        return admin_page(error="error_throttle", status=429)
    if not accounts.login(account["name"], request.form.get("current", "")):
        return admin_page(error="admin_wrong_password", status=401)
    if accounts.check_new(account["name"], password):
        return admin_page(error="error_password", status=400)
    if accounts.clean_name(password).casefold() == account["name"].casefold():
        return admin_page(error="admin_weak_password", status=400)
    accounts.change_password(account["name"], password)
    enter_admin(accounts.all_accounts()[account["name"].casefold()])
    session["ADMIN_DONE"] = {"password": True}
    return redirect("/admin")

@app.route("/admin/play", methods=['POST'])
@admin_required
def admin_play():
    "The administrator also gets an empire, the first time they want to play"
    account = current_admin()
    USERID = account["userid"]
    if USERID not in all_saves_userid():
        USERID = new_village(account["name"])
        accounts.change(account["name"], userid=USERID)
    session["USERID"] = USERID
    return redirect("/play.html")

@app.route("/play.html")
def play():
    USERID = current_player()
    if USERID is None:
        session.clear()
        return redirect("/")
    print("[PLAY] USERID:", USERID)
    url = PUBLIC_URL or request.host_url.rstrip("/")
    static_url = url + __STATIC_ROOT
    language, t = get_language(request), get_texts(request)
    with saves_lock:
        tutorial = tutorial_pending(save_of(USERID))
        robot = save_of(USERID).get("robot_pending", False)
    game = {
        "tutorial": tutorial,
        "robot": robot,
        "url": f"{static_url}/flash/SWLoader.swf?swftoload={static_url}/flash/{GAMEVERSION}?v={client_version()}",
        "parameters": {
            "spdebug": "notnull",
            "staticUrl": static_url + "/",
            "dynamicUrl": url + __DYNAMIC_ROOT + "/",
            "skiphash12341": "notnull",
            "fb_sig_user": USERID,
            "user_key": "123456789",
            "language": language,
            "getText": "" if language == languages.DEFAULT else f"{language}.mo", # The game adds /locale/
            "accessToken": "none",
            "sex": "m",
            "lastLoggedIn": "1349266517",
            "dailyBonus": "0",
            "friendsInfo": json.dumps(fb_friends_str(USERID)),
            "serverTime": str(timestamp_now()),
            "push_time": "3", # seconds between savings, the least that the game admits
            "forceSyncError": "1",
            "forceAttackReload": "0",
            "forceQuestReload": "0",
        },
        "texts": {key: text for key, text in t.items() if key.startswith("js_")},
    }
    return render_template("play.html", t=t, google=google.config() is not None and current_account(), mail=mail.config() and accounts.by_userid(USERID), save_info=save_info(USERID), game=game, version=version_name)

# Asked by the page, which then starts the game again
@app.route("/tutorial/skip", methods=['POST'])
def skip_tutorial():
    USERID = current_player()
    if USERID is None:
        abort(403)
    with saves_lock:
        complete_tutorial(save_of(USERID))
        save_session(USERID)
        return jsonify({"robot": save_of(USERID).get("robot_pending", False)})

@app.route("/health")
def health():
    return jsonify({"status": "ok", "version": version_name})

@app.route("/locale/<language>.mo")
def game_texts(language):
    if language not in languages.LANGUAGES:
        return ("", 404)
    response = Response(languages.catalog_mo(language), mimetype="application/octet-stream")
    response.headers["Cache-Control"] = "no-cache"
    response.add_etag()
    return response.make_conditional(request)

@app.route("/crossdomain.xml")
def crossdomain():
    return send_from_directory(STUB_DIR, "crossdomain.xml")

@app.route("/img/<path:path>")
def images(path):
    return send_from_directory(os.path.join(TEMPLATES_DIR, "img"), path, max_age=86400)

@app.route("/avatars/<path:path>")
def avatars(path):
    return send_from_directory(os.path.join(TEMPLATES_DIR, "avatars"), path, max_age=86400)

@app.route("/client/<path:path>")
def client(path):
    # The name of the .wasm files depends on their content, the others are revalidated
    max_age = 86400 * 365 if path.endswith(".wasm") else 0
    full_path = safe_join(CLIENT_DIR, path)
    compress = path.endswith((".wasm", ".js", ".css")) and "gzip" in request.accept_encodings
    if not compress or not full_path or not os.path.isfile(full_path):
        return send_from_directory(CLIENT_DIR, path, max_age=max_age)
    mtime = os.path.getmtime(full_path)
    response = Response(gzipped_file(full_path, mtime), mimetype=mimetypes.guess_type(path)[0])
    response.headers["Content-Encoding"] = "gzip"
    response.vary.add("Accept-Encoding")
    response.cache_control.public = True
    response.cache_control.max_age = max_age
    response.set_etag(f"{mtime}-{os.path.getsize(full_path)}-gzip")
    return response.make_conditional(request)

@app.route("/manifest.webmanifest")
def manifest():
    return send_from_directory(CLIENT_DIR, "manifest.webmanifest", max_age=86400)

@app.route("/sw.js")
def service_worker():
    return send_from_directory(CLIENT_DIR, "sw.js", max_age=0)

@app.route("/.well-known/assetlinks.json")
def asset_links():
    """Tells Android that the APK belongs to this site, so that it opens without the bar of the browser. The file is
    given by the tool that makes the APK, and goes in data/"""
    if not os.path.isfile(os.path.join(DATA_DIR, "assetlinks.json")):
        return jsonify([])
    return send_from_directory(DATA_DIR, "assetlinks.json", max_age=0)

## GAME STATIC

def fast_animation(directory, path):
    """A file of units, buildings or effects, without the glows that slow down the battles (see effects.py) and saying
    that it is for Flash 9. With later versions each change of frame costs several milliseconds (see
    CONSTRUCT_CHILDREN in tools/patch_client.py)"""
    file = safe_join(directory, path)
    if not file or not os.path.isfile(file):
        abort(404)
    if path.startswith("sprites/"): # The shots, in fx/, are small and need their glow and their colors
        data = bytearray(effects.simplified_file(file, os.path.getmtime(file)))
    else:
        with open(file, "rb") as f:
            data = bytearray(f.read())
    if data[3] > 9: # Signature (3 bytes), version, size (4), and the rest compressed
        data[3] = 9
    response = Response(bytes(data), mimetype="application/x-shockwave-flash")
    response.cache_control.public = True
    response.cache_control.max_age = 86400
    response.add_etag()
    return response.make_conditional(request)

@app.route(__STATIC_ROOT + "/<path:path>")
def static_assets_loader(path):
    # HD version first, if there is one
    hd_path = safe_join(ASSETS_HD_DIR, path)
    if "light" in request.args: # A device that would not keep up with the HD characters and buildings
        hd_path = None
    if path.startswith("thumbs/hd/"):
        if not hd_path or not os.path.isfile(hd_path):
            return send_from_directory(ASSETS_DIR, path.replace("hd/", "", 1), max_age=86400)
        return send_from_directory(ASSETS_HD_DIR, path, max_age=86400)
    directory = ASSETS_HD_DIR if hd_path and os.path.isfile(hd_path) else ASSETS_DIR
    if path.startswith(("sprites/", "fx/")) and path.endswith(".swf"):
        return fast_animation(directory, path)
    response = send_from_directory(directory, path, max_age=86400)
    if directory == ASSETS_HD_DIR:
        response.mimetype = "application/x-shockwave-flash" # Also those named .jpg and .png
    return response

## GAME DYNAMIC

@app.route(__DYNAMIC_ROOT + "/track_game_status.php", methods=['POST'])
@player_required
def track_game_status_response():
    status = request.values['status']
    installId = request.values['installId']
    user_id = request.values['user_id']

    # print(f"track_game_status: status={status}, installId={installId}, user_id={user_id}. --", request.values)
    print(f"[STATUS] USERID {user_id}: {status}")
    return ("", 200)

@app.route(__DYNAMIC_ROOT + "/get_game_config.php")
@player_required
def get_game_config_response():
    USERID = request.values['USERID']
    user_key = request.values['user_key']
    language = request.values['language']

    # print(f"get_game_config: USERID: {USERID}. --", request.values)
    print(f"[CONFIG] USERID {USERID}.")
    return Response(get_game_config_json(language), mimetype="application/json")

@app.route(__DYNAMIC_ROOT + "/get_player_info.php", methods=['POST'])
@player_required
def get_player_info_response():
    USERID = request.values['USERID']
    user_key = request.values['user_key']
    language = request.values['language']

    user = request.values['user'] if 'user' in request.values else None
    client_id = int(request.values['client_id']) if 'client_id' in request.values else None
    map = int(request.values['map']) if 'map' in request.values else None

    # print(f"get_player_info: USERID: {USERID}. --", request.values)

    # Current Player
    if user is None:
        print(f"[PLAYER INFO] USERID {USERID}.")
        with saves_lock: # A consistent copy, commands may arrive meanwhile
            return jsonify(get_player_info(USERID))
    # General Mike
    elif user in ["100000030","100000031"]:
        print(f"[VISIT] USERID {USERID} visiting General Mike ({user}).")
        return (get_neighbor_info("100000030", map), 200)
    # Quest Maps
    elif user.startswith("100000"):
        print(f"[QUEST] USERID {USERID} loading", Quests.QUEST[user] if user in Quests.QUEST else "?", f"({user}).")
        return (get_neighbor_info(user, map), 200)
    # Static Neighbours
    else:
        print(f"[VISIT] USERID {USERID} visiting user: {user}.")
        with saves_lock:
            info = get_neighbor_info(user, map)
            return jsonify(info) if info else ("", 404)
    
## AUCTION HOUSE

# @app.route(__DYNAMIC_ROOT + "/bets/get_bets_list.php", methods=['POST'])
# def get_bets_list():
#     USERID = request.values['USERID']
#     user_key = request.values['user_key']
#     language = request.values['language']
#     data = request.values['data']
# 
#     if not data.startswith("{"):
#         data = data[65:]
#     
#     data = json.loads(data)
#     user_id = data["user_id"]
#     level = data["level"]
# 
#     bets = auction_house.get_auctions(user_id, level)
#     for bet in bets:
#         bet["isPrivate"] =  0
#         bet["isWinning"] =  0
#         bet["won"] =  0
#         bet["finished"] =  0
# 
#     r = {}
#     r["result"] = "success"
#     r["data"] = {"bets": bets}
# 
#     response = json.dumps(r)
#     # print("RESPONSE:")
#     # print(response)
# 
#     return (response, 200)
# 
# @app.route(__DYNAMIC_ROOT + "/bets/get_bet_detail.php", methods=['POST'])
# def get_bet_detail():
#     USERID = request.values['USERID']
#     user_key = request.values['user_key']
#     language = request.values['language']
#     data = request.values['data']
#     
#     if not data.startswith("{"):
#         data = data[65:]
#     
#     data = json.loads(data)
#     uuid = data["uuid"]
#     checkFinish = 0
#     if "checkFinish" in data:
#         checkFinish = data["checkFinish"]
# 
#     bet = auction_house.get_auction_detail(USERID, uuid, checkFinish)
# 
#     print(f"Get bet details for BET UUID {uuid}")
#     print(json.dumps(data, indent="\t"))
# 
#     r = {}
#     r["result"] = "success"
#     r["data"] = bet
# 
#     response = json.dumps(r, indent="\t")
#     print("RESPONSE:")
#     print(response)
# 
#     return (response, 200)
# 
# @app.route(__DYNAMIC_ROOT + "/bets/set_bet.php", methods=['POST'])
# def set_bet():
#     USERID = request.values['USERID']
#     user_key = request.values['user_key']
#     language = request.values['language']
#     data = request.values['data']
# 
#     if not data.startswith("{"):
#         data = data[65:]
#     
#     data = json.loads(data)
#     uuid = data["uuid"]
#     bet_amount = data["bet"]
#     bet_round = data["round"]
# 
#     print(json.dumps(data, indent="\t"))
# 
#     auction_house.set_bet(USERID, uuid, bet_amount, bet_round)
# 
#     r = {}
#     r["result"] = "success"
#     r["data"] = {
#         "betResult": "OK"
#     }
# 
#     response = json.dumps(r)
#     # print("RESPONSE:")
#     # print(response)
# 
#     return (response, 200)

@app.route(__DYNAMIC_ROOT + "/sync_error_track.php", methods=['POST'])
@player_required
def sync_error_track_response():
    USERID = request.values['USERID']
    user_key = request.values['user_key']
    language = request.values['language']

    # print(f"sync_error_track: USERID: {USERID}. --", request.values)
    return ("", 200)

@app.route("/null")
def flash_sync_error_response():
    reasons = {
        "flash_sync_error": "reload On Sync Error",
        "flash_reload_quest": "reload On End Quest",
        "flash_reload_attack": "reload On End Attack",
    }
    reason = reasons.get(request.values.get("sp_ref_cat"), "unknown")
    print("flash_sync_error", reason, ". --", request.values)
    return redirect("/play.html")

@app.route(__DYNAMIC_ROOT + "/command.php", methods=['POST'])
@player_required
def command_response():
    USERID = request.values['USERID']
    user_key = request.values['user_key']
    language = request.values['language']

    # print(f"command: USERID: {USERID}. --", request.values)

    data_str = request.values['data']
    # 64 characters of hash (not checked), a semicolon and the commands
    if data_str[64:65] != ';':
        abort(400)
    data = json.loads(data_str[65:])

    command(USERID, data)
    
    return ({"result": "success"}, 200)

# The world, with the players to fight against
@app.route(__DYNAMIC_ROOT + "/get_continent_ranking.php")
@player_required
def get_continent_ranking_response():
    return jsonify(battles.continent(request.values["USERID"], request.values.get("level_id", 0, type=int)))

@app.route(__DYNAMIC_ROOT + "/get_user_world.php")
@player_required
def get_user_world_response():
    return jsonify({"result": {"world_id": battles.world_id(request.values.get("user_id", ""))}})

# Asked by the page when someone is about to be attacked
@app.route("/battles/refusal")
def battle_refusal():
    USERID = current_player()
    if USERID is None:
        abort(403)
    with saves_lock:
        reason = battles.refusal(USERID, request.args.get("victim", ""))
    return Response(get_texts(request)["refusal_" + reason] if reason else "", mimetype="text/plain")

# Asked by the page from time to time, to tell the player that they were attacked
@app.route("/battles/news")
def battle_news():
    USERID = current_player()
    if USERID is None:
        abort(403)
    with saves_lock:
        return jsonify({"now": timestamp_now(), "attacks": battles.news(USERID, request.args.get("since", 0, type=int))})

# Used by Player's World and Alliance buttons
# I added this so the error message stops appearing
@app.route(__DYNAMIC_ROOT + "/alliance/", methods=['POST'])
@player_required
def alliance():
    USERID = request.values['USERID']
    user_key = request.values['user_key']
    language = request.values['language']
    method = request.values['method']

    # Nobody has an alliance. The world asks for it and only opens if this works
    response = {"success": True} if method == "alliance-info" else {}
    return(response, 200)


########
# MAIN #
########

print (" [+] Running server...")

if __name__ == '__main__':
    try:
        from waitress import serve
    except ImportError:
        print(" [!] waitress is not installed, using the development server.")
        app.run(host=BIND_HOST, port=BIND_PORT, debug=False, threaded=True)
    else:
        print(f" [+] Playing at http://{BIND_HOST}:{BIND_PORT}/")
        # LocalProxyFix decides what to do with the proxy headers
        serve(app, host=BIND_HOST, port=BIND_PORT, threads=_args.threads, ident=None, clear_untrusted_proxy_headers=False)
