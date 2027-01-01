"""
Sends mail from a Gmail account, to recover forgotten passwords. Optional: tools/manage_accounts.py mail keeps in
data/mail.json the address, its app password (not the one of the Google account) and the address of the game. Private!
"""
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from accounts import private_open
from bundle import DATA_DIR

CONFIG_FILE = os.path.join(DATA_DIR, "mail.json")
HOST, PORT = "smtp.gmail.com", 587
SECONDS = 20

def config() -> dict:
    "Always read: tools/manage_accounts.py may have changed it. None if there is no mail"
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if data["address"] and data["password"] and data["url"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None

def configure(settings: dict):
    with private_open(CONFIG_FILE) as f:
        json.dump(settings, f, indent=4)

def send(settings: dict, to: str, subject: str, text: str, html: str = None):
    "Raises OSError (also smtplib.SMTPException) if it could not be sent"
    message = EmailMessage()
    message["From"] = f"Social Wars <{settings['address']}>"
    message["To"] = to
    message["Subject"] = subject
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid(domain=settings["address"].split("@")[1])
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")
    with smtplib.SMTP(HOST, PORT, timeout=SECONDS) as server:
        # Checks the certificate, and fails if there is no TLS: the password never travels in the open
        server.starttls(context=ssl.create_default_context())
        server.login(settings["address"], settings["password"])
        server.send_message(message)
