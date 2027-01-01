#!/usr/bin/env bash
#
# Installs or updates Social Wars on an Ubuntu/Debian or Oracle Linux server (systemd).
# Run it from a clone of the project, as your normal user:
#
#     bash deploy/install.sh [domain]
#
# With a domain and Caddy installed, it also publishes the game through HTTPS.
# It can be run as many times as needed: saves/ and data/ are never touched.

set -euo pipefail

DOMAIN="${1:-}"
PORT="${PORT:-5055}"
SERVICE=social-war
UNIT="/etc/systemd/system/$SERVICE.service"
PING="/usr/local/bin/$SERVICE-ping"
PING_UNIT="/etc/systemd/system/$SERVICE-ping.service"
CADDYFILE="${CADDYFILE:-/etc/caddy/Caddyfile}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$DIR"

say() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || die "Run it as your normal user, not as root (it uses sudo when needed)."
[[ -z "$DOMAIN" || "$DOMAIN" =~ ^[A-Za-z0-9.-]+$ ]] || die "Not a domain: $DOMAIN"

# What matters, as it is now, before changing anything. The game may be writing, which tar says with a 1
if [ -d saves ] || [ -d data ]; then
    say "Copy of the empires and the accounts"
    mkdir -p "$HOME/social-war-backups"
    chmod 700 "$HOME/social-war-backups"
    copy="$HOME/social-war-backups/$(date +%Y%m%d-%H%M%S).tar.gz"
    (umask 077; tar czf "$copy" $(ls -d saves data 2>/dev/null)) || [ $? -eq 1 ] || die "The copy could not be made. Nothing was changed."
    echo "$copy"
fi

say "Python packages"
if ! python3 -c 'import ensurepip, venv' 2>/dev/null; then
    command -v apt-get >/dev/null || die "Python 3 with venv is needed."
    sudo apt-get update -q
    sudo apt-get install -y -q python3-venv
fi
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt

say "Service $SERVICE"
if [ -f "$UNIT" ] && [ ! -f "$UNIT.before-install" ]; then
    sudo cp "$UNIT" "$UNIT.before-install"
    echo "The previous one was kept at $UNIT.before-install"
fi
mkdir -p saves data
chmod 700 data
sudo tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=Social Wars
After=network-online.target
Wants=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python server.py --host 127.0.0.1 --port $PORT --require-login
Environment=PYTHONUNBUFFERED=1 PYTHONUTF8=1
Restart=always
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --quiet "$SERVICE"
sudo systemctl restart "$SERVICE"

# It asks the game every 30 seconds if it is there, and restarts it if not. Outside $DIR, because root runs it
sudo install -o root -g root -m 755 deploy/ping.sh "$PING"
sudo tee "$PING_UNIT" >/dev/null <<EOF
[Unit]
Description=Keeps Social Wars answering
After=$SERVICE.service

[Service]
ExecStart=$PING $SERVICE $PORT
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --quiet "$SERVICE-ping"
sudo systemctl restart "$SERVICE-ping"

for _ in $(seq 30); do
    if curl -fsS "http://127.0.0.1:$PORT/health" 2>/dev/null; then ok=1; break; fi
    sleep 1
done
[ -n "${ok:-}" ] || die "The game does not answer. See: sudo journalctl -u $SERVICE -n 50"

[ -n "$DOMAIN" ] || { say "Done. Playing at http://127.0.0.1:$PORT/"; exit 0; }

say "HTTPS for $DOMAIN"
command -v caddy >/dev/null || die "Caddy is not installed: https://caddyserver.com/docs/install"
if sudo grep -qF "$DOMAIN" "$CADDYFILE"; then
    echo "Already in $CADDYFILE"
else
    backup="$CADDYFILE.before-$SERVICE"
    sudo cp "$CADDYFILE" "$backup"
    printf '\n%s {\n\treverse_proxy 127.0.0.1:%s\n}\n' "$DOMAIN" "$PORT" | sudo tee -a "$CADDYFILE" >/dev/null
    if ! sudo caddy validate --config "$CADDYFILE" --adapter caddyfile >/dev/null 2>&1; then
        sudo cp "$backup" "$CADDYFILE"
        die "Caddy does not accept the change, it was undone."
    fi
fi

# Caddy can not get the certificate until the domain leads to this server
here="$(curl -4fsS --max-time 10 https://checkip.amazonaws.com || true)"
there="$(getent ahostsv4 "$DOMAIN" | awk 'NR == 1 { print $1 }' || true)"
if [ -n "$here" ] && [ "$here" != "$there" ]; then
    die "$DOMAIN leads to ${there:-nowhere}, but this server is $here.
Change it where you registered the domain, wait a few minutes and run this again."
fi
sudo systemctl reload caddy

for _ in $(seq 30); do
    if curl -fsS --max-time 5 "https://$DOMAIN/health" 2>/dev/null; then
        say "Done. Playing at https://$DOMAIN/"
        exit 0
    fi
    sleep 2
done
die "https://$DOMAIN/ does not answer yet. Check that ports 80 and 443 are open in the
security list of OCI and in the firewall of the server, and see: sudo journalctl -u caddy -n 50"
