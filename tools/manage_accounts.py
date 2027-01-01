"""
Manages the accounts used to play through the network. Run it from the project folder.

    python tools/manage_accounts.py list
    python tools/manage_accounts.py set-password <USERID> <player name>
    python tools/manage_accounts.py create-admin <name>
    python tools/manage_accounts.py google <client ID>
    python tools/manage_accounts.py mail <Gmail address> <https://address of the game>
    python tools/manage_accounts.py email <USERID> <address>

set-password also gives an account to an empire that had none, for instance one
created before there were accounts.

create-admin creates an administrator, who can give cash and resources to the players
at /admin. Use it again to change a forgotten password.

google lets the players enter and recover their password with their Google account. It asks for the
client secret. See deploy/README.md. With "off" in place of the client ID, it stops.

mail lets the players recover their password by email. It asks for the app password of that Gmail account, which is not
seen while it is written, and sends a test message before keeping it. With "off" in place of the address, it stops.

email gives an address to the account of an empire, without the player having to confirm it. Be sure that it is theirs:
who reads that mailbox can change the password.

The server does not need to be restarted.
"""
import contextlib
import getpass
import io
import os
import re
import smtplib
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import accounts
import google
import mail
import recovery
with contextlib.redirect_stdout(io.StringIO()):
    import sessions
    sessions.load_saves()

LIMITS = f"Names take {accounts.NAME_MIN}-{accounts.NAME_MAX} characters, passwords {accounts.PASSWORD_MIN}-{accounts.PASSWORD_MAX}"

def ask_password(what="New password"):
    return getpass.getpass(what + ": ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")

def copy_accounts():
    path = accounts.backup()
    if path:
        print("Copia de las cuentas / Copy of the accounts:", path)

def set_mail(address, url):
    address = recovery.clean_email(address)
    if not address:
        return "Esa dirección de Gmail no es válida / Not a valid Gmail address"
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?/?|http://(localhost|127\.0\.0\.1)(:\d+)?/?", url):
        return "La dirección del juego debe ser como https://ejemplo.com / The address of the game must be like https://example.com"
    password = "".join(ask_password("Contraseña de aplicación de Google (no se verá) / Google app password (hidden)").split())
    if not re.fullmatch(r"[A-Za-z]{16}", password):
        return ("No se guardó nada: una contraseña de aplicación tiene 16 letras. No es la de tu cuenta de Google.\n"
            "Nothing was kept: an app password has 16 letters. It is not the one of your Google account.")
    settings = {"address": address, "password": password, "url": url.rstrip("/")}
    print("Enviando un mensaje de prueba / Sending a test message...")
    try:
        mail.send(settings, address, "Social Wars: prueba / test", "El correo funciona. / The mail works.\n")
    except smtplib.SMTPAuthenticationError:
        return ("No se guardó nada: Google no aceptó la dirección o la contraseña de aplicación.\n"
            "Nothing was kept: Google did not accept the address or the app password.")
    except OSError as e:
        return f"No se guardó nada: no se pudo enviar / Nothing was kept: it could not be sent ({type(e).__name__}: {e})"
    copy_accounts()
    mail.configure(settings)
    print(f"Listo. Mira si llegó a {address} / Done. Check that it arrived")

def set_email(userid, address):
    account, address = accounts.by_userid(userid), recovery.clean_email(address)
    if not account:
        return f"El imperio {userid} no tiene cuenta / The empire {userid} has no account"
    if account.get("admin"):
        return "La cuenta de administrador no se recupera por correo / Administrators do not recover the password by email"
    if not address:
        return "Ese correo no es válido / Not a valid address"
    owner = accounts.by_email(address)
    if owner and owner["userid"] != userid:
        return "Ese correo ya es de otro imperio / That address is already of another empire"
    copy_accounts()
    accounts.change(account["name"], email=address)
    print(f"Listo / Done: {account['name']}")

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
    elif args == ["mail", "off"]:
        mail.configure({})
        print("Listo: ya no se usa el correo / Done. The mail is no longer used")
    elif len(args) == 3 and args[0] == "mail":
        return set_mail(args[1], args[2])
    elif len(args) == 3 and args[0] == "email":
        return set_email(args[1], args[2])
    else:
        return __doc__

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
