#!/usr/bin/env bash
#
# Keeps the game answering: a ping every 30 seconds, and a restart after 3 in a row without an answer.
# deploy/install.sh installs it as the service social-war-ping:   ping.sh <service> <port>
#
# What somebody stopped with "systemctl stop" is left alone.

set -u

SERVICE="$1"
URL="http://127.0.0.1:$2/health"
EVERY="${EVERY:-30}"
failures=0

state() { systemctl show -p ActiveState --value "$1" 2>/dev/null; }

echo "A ping to $URL every $EVERY seconds"
while sleep "$EVERY"; do
    for name in "$SERVICE" caddy; do
        if [ "$(state "$name")" = failed ]; then
            echo "$name had failed: starting it"
            systemctl reset-failed "$name"
            systemctl start "$name"
        fi
    done

    if [ "$(state "$SERVICE")" != active ] || curl -fsS --max-time 10 -o /dev/null "$URL" 2>/dev/null; then
        failures=0
        continue
    fi
    failures=$((failures + 1))
    echo "No answer ($failures of 3)"
    if [ "$failures" -ge 3 ]; then
        echo "Restarting $SERVICE"
        systemctl restart "$SERVICE"
        failures=0
    fi
done
