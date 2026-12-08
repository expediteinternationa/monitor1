#!/bin/sh
set -eu

: "${DASHBOARD_USER:?DASHBOARD_USER is required}"
: "${DASHBOARD_PASSWORD:?DASHBOARD_PASSWORD is required}"

if [ "${#DASHBOARD_PASSWORD}" -lt 24 ]; then
    echo "DASHBOARD_PASSWORD must be at least 24 characters." >&2
    exit 1
fi

case "$DASHBOARD_PASSWORD" in
    *REPLACE*|*CHANGE_ME*)
        echo "Replace the example DASHBOARD_PASSWORD before starting the dashboard." >&2
        exit 1
        ;;
esac

if [ -z "$DASHBOARD_USER" ] || [ "${DASHBOARD_USER#*:}" != "$DASHBOARD_USER" ]; then
    echo "DASHBOARD_USER must be non-empty and must not contain a colon." >&2
    exit 1
fi

printf '%s\n' "$DASHBOARD_PASSWORD" | htpasswd -m -i -c /etc/nginx/.htpasswd "$DASHBOARD_USER"
chown root:nginx /etc/nginx/.htpasswd
chmod 640 /etc/nginx/.htpasswd

exec "$@"
