#!/bin/sh
set -eu

: "${DASHBOARD_USER:?DASHBOARD_USER is required}"
: "${DASHBOARD_PASSWORD:?DASHBOARD_PASSWORD is required}"
: "${DASHBOARD_TLS_NAME:?DASHBOARD_TLS_NAME is required}"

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

if printf '%s' "$DASHBOARD_TLS_NAME" | grep -Eq '^[0-9]+(\.[0-9]+){3}$'; then
    SAN="IP:$DASHBOARD_TLS_NAME"
elif printf '%s' "$DASHBOARD_TLS_NAME" | grep -Eq '^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$'; then
    SAN="DNS:$DASHBOARD_TLS_NAME"
else
    echo "DASHBOARD_TLS_NAME must be an IPv4 address or DNS hostname." >&2
    exit 1
fi

if [ -n "${DASHBOARD_TLS_ALT_NAME:-}" ]; then
    if ! printf '%s' "$DASHBOARD_TLS_ALT_NAME" | grep -Eq '^[0-9]+(\.[0-9]+){3}$'; then
        echo "DASHBOARD_TLS_ALT_NAME must be an IPv4 address when set." >&2
        exit 1
    fi
    SAN="$SAN,IP:$DASHBOARD_TLS_ALT_NAME"
fi

CERT_IDENTITY="$DASHBOARD_TLS_NAME|${DASHBOARD_TLS_ALT_NAME:-}"
mkdir -p /etc/nginx/ssl
chmod 700 /etc/nginx/ssl
if [ ! -s /etc/nginx/ssl/dashboard.key ] || \
   [ ! -s /etc/nginx/ssl/dashboard.crt ] || \
   [ ! -f /etc/nginx/ssl/dashboard-name ] || \
   [ "$(cat /etc/nginx/ssl/dashboard-name)" != "$CERT_IDENTITY" ]; then
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
        -keyout /etc/nginx/ssl/dashboard.key \
        -out /etc/nginx/ssl/dashboard.crt \
        -subj "/CN=$DASHBOARD_TLS_NAME" \
        -addext "subjectAltName=$SAN"
    printf '%s\n' "$CERT_IDENTITY" > /etc/nginx/ssl/dashboard-name
fi
chmod 640 /etc/nginx/ssl/dashboard.key
chown root:nginx /etc/nginx/ssl/dashboard.key
chmod 644 /etc/nginx/ssl/dashboard.crt

printf '%s\n' "$DASHBOARD_PASSWORD" | htpasswd -m -i -c /etc/nginx/.htpasswd "$DASHBOARD_USER"
chown root:nginx /etc/nginx/.htpasswd
chmod 640 /etc/nginx/.htpasswd

exec "$@"
