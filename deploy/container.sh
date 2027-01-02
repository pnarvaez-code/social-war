#!/bin/sh
# Starts the game inside a container (see Dockerfile)
set -eu

# Without a volume everything would be lost in the next deployment, so it is better not to start
if [ -n "${FLY_APP_NAME:-}" ] && ! grep -q ' /data ' /proc/mounts; then
    echo "ERROR: there is no volume in /data. The accounts and the empires would be lost. See deploy/README.md" >&2
    exit 1
fi

mkdir -p /data/saves /data/private
chmod 700 /data/private
exec python server.py --host 0.0.0.0 --port 8080 --require-login ${CLIENT_IP_HEADER:+--client-ip-header "$CLIENT_IP_HEADER"}
