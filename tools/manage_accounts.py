"""
Manages the accounts used to play through the network. Run it from the project folder.

    python tools/manage_accounts.py list
    python tools/manage_accounts.py set-password <USERID> <player name>

set-password also gives an account to an empire that had none, for instance one
created before there were accounts. The server does not need to be restarted.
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
with contextlib.redirect_stdout(io.StringIO()):
    import sessions
    sessions.load_saves()

def main(args):
    if args == ["list"]:
        owners = {a["userid"]: a["name"] for a in accounts.all_accounts().values()}
        for save in sessions.all_saves_info():
            print(save["userid"], "|", save["name"], "| level", save["level"], "| account:", owners.get(save["userid"], "-"))
    elif len(args) >= 3 and args[0] == "set-password":
        userid, name = args[1], accounts.clean_name(" ".join(args[2:]))
        if userid not in sessions.all_saves_userid():
            return f"There is no empire {userid}"
        password = getpass.getpass("New password: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
        problem = accounts.check_new(name, password)
        if problem:
            return f"Names take {accounts.NAME_MIN}-{accounts.NAME_MAX} characters, passwords {accounts.PASSWORD_MIN}-{accounts.PASSWORD_MAX}"
        try:
            accounts.set_password(name, password, userid)
        except ValueError as e:
            return str(e)
        print(f"Done. Log in as: {name}")
    else:
        return __doc__

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
