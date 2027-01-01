"""
Manages the accounts used to play through the network. Run it from the project folder.

    python tools/manage_accounts.py list
    python tools/manage_accounts.py set-password <USERID> <player name>
    python tools/manage_accounts.py create-admin <name>
    python tools/manage_accounts.py google <client ID>

set-password also gives an account to an empire that had none, for instance one
created before there were accounts.

create-admin creates an administrator, who can give cash and resources to the players
at /admin. Use it again to change a forgotten password.

google lets the players enter and recover their password with their Google account. It asks for the
client secret. See deploy/README.md. With "off" in place of the client ID, it stops.

The server does not need to be restarted.
"""
import contextlib
import getpass
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import accounts
import google
with contextlib.redirect_stdout(io.StringIO()):
    import sessions
    sessions.load_saves()

LIMITS = f"Names take {accounts.NAME_MIN}-{accounts.NAME_MAX} characters, passwords {accounts.PASSWORD_MIN}-{accounts.PASSWORD_MAX}"

def ask_password(what="New password"):
    return getpass.getpass(what + ": ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")

def main(args):
    if args == ["list"]:
        owners = {a["userid"]: a["name"] for a in accounts.all_accounts().values()}
        for save in sessions.all_saves_info():
            print(save["userid"], "|", save["name"], "| level", save["level"], "| account:", owners.get(save["userid"], "-"))
    elif len(args) >= 3 and args[0] == "set-password":
        userid, name = args[1], accounts.clean_name(" ".join(args[2:]))
        if userid not in sessions.all_saves_userid():
            return f"There is no empire {userid}"
        password = ask_password()
        if accounts.check_new(name, password):
            return LIMITS
        try:
            accounts.set_password(name, password, userid)
        except ValueError as e:
            return str(e)
        print(f"Done. Log in as: {name}")
    elif len(args) >= 2 and args[0] == "create-admin":
        name = accounts.clean_name(" ".join(args[1:]))
        password = ask_password()
        if accounts.check_new(name, password):
            return LIMITS
        accounts.set_admin(name, password)
        print(f"Done. {name} is an administrator: log in and go to /admin")
    elif len(args) == 2 and args[0] == "google":
        if args[1] == "off":
            google.configure("", "")
            print("Done. Google is no longer used")
        elif not args[1].endswith(".apps.googleusercontent.com"):
            return "The client ID ends in .apps.googleusercontent.com"
        else:
            secret = ask_password("Client secret").strip()
            if not secret:
                return "The client secret is missing"
            google.configure(args[1], secret)
            print("Done. The login page now has the Google button")
    else:
        return __doc__

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
