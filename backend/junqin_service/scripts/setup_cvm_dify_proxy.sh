#!/usr/bin/env bash
# Run as root on a CVM with the Debian/Ubuntu Nginx site layout.
set -euo pipefail

DIFY_LISTEN_PORT=${DIFY_LISTEN_PORT:-8080}
DIFY_TUNNEL_PORT=${DIFY_TUNNEL_PORT:-18080}
DIFY_SSL_HOST=${DIFY_SSL_HOST:-127.0.0.1}
DIFY_UPSTREAM_HOST=${DIFY_UPSTREAM_HOST:-192.168.2.137}
DIFY_REGEN_CERT=${DIFY_REGEN_CERT:-0}
fail() { echo "$1" >&2; exit 1; }
(( EUID == 0 )) || fail "Run as root."
for port in "$DIFY_LISTEN_PORT" "$DIFY_TUNNEL_PORT"; do
    [[ $port =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 && port != 80 && port != 443 && port != 8010 )) ||
        fail "Invalid or reserved port."
done
[[ $DIFY_LISTEN_PORT != "$DIFY_TUNNEL_PORT" ]] || fail "Use separate proxy and tunnel ports."
[[ $DIFY_REGEN_CERT =~ ^[01]$ ]] || fail "DIFY_REGEN_CERT must be 0 or 1."
validate_host() {
    local host=$1
    [[ $host =~ ^[a-zA-Z0-9.-]+$ ]] || fail "Supply a bare IPv4 address or DNS name."
    if [[ $host =~ ^[0-9.]+$ ]]; then
        [[ $host =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || fail "Invalid IPv4 address."
        IFS=. read -ra octets <<< "$host"
        for octet in "${octets[@]}"; do
            (( 10#$octet <= 255 )) || fail "Invalid IPv4 address."
        done
        echo "IP:${host}"
    else
        local label='[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?'
        [[ $host =~ ^$label(\.$label)*$ ]] || fail "Invalid DNS name."
        echo "DNS:${host}"
    fi
}
san=$(validate_host "$DIFY_SSL_HOST")
validate_host "$DIFY_UPSTREAM_HOST" >/dev/null
command -v nginx >/dev/null || fail "Install Nginx first."
command -v openssl >/dev/null || fail "Install OpenSSL first: apt-get install -y openssl"

site=/etc/nginx/sites-available/junqin_dify_proxy
enabled=/etc/nginx/sites-enabled/junqin_dify_proxy
[[ ! -L $site && ( ! -e $site || -f $site ) ]] || fail "Unexpected file at $site."
if [[ -e $enabled || -L $enabled ]]; then
    [[ -L $enabled && $(readlink -f "$enabled") == "$site" ]] ||
        fail "Unexpected file at $enabled."
fi

ssl_dir=/etc/nginx/ssl
crt=$ssl_dir/junqin_dify_proxy.crt
key=$ssl_dir/junqin_dify_proxy.key
mkdir -p "$ssl_dir"
chmod 700 "$ssl_dir"
tls_stage=$(mktemp -d "$ssl_dir/.junqin_dify.XXXXXX")
stage=
trap 'rm -f -- "$stage" "$tls_stage"/*; rmdir "$tls_stage"' EXIT
renew=0
if [[ ! -s $crt || ! -s $key || $DIFY_REGEN_CERT == 1 ]]; then
    renew=1
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
        -subj "/CN=${DIFY_SSL_HOST}" -addext "subjectAltName=$san" \
        -keyout "$tls_stage/new.key" -out "$tls_stage/new.crt"
    chmod 600 "$tls_stage/new.key" "$tls_stage/new.crt"
    if [[ -f $crt ]]; then cp -p "$crt" "$tls_stage/old.crt"; fi
    if [[ -f $key ]]; then cp -p "$key" "$tls_stage/old.key"; fi
fi

stage=$(mktemp "$site.new.XXXXXX")
cat >"$stage" <<EOF
map \$http_upgrade \$dify_connection_upgrade {
    default upgrade;
    '' '';
}

server {
    listen ${DIFY_LISTEN_PORT} ssl;
    server_name _;
    ssl_certificate /etc/nginx/ssl/junqin_dify_proxy.crt;
    ssl_certificate_key /etc/nginx/ssl/junqin_dify_proxy.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers on;
    error_page 497 https://\$http_host\$request_uri;
    client_max_body_size 50m;

    location = /dify-proxy-health {
        default_type text/plain;
        return 200 "ok\n";
    }

    location / {
        proxy_http_version 1.1;
        proxy_set_header Host \$http_host;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$dify_connection_upgrade;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header Accept-Encoding "";
        proxy_redirect https://${DIFY_UPSTREAM_HOST}/ https://\$http_host/;
        proxy_redirect http://${DIFY_UPSTREAM_HOST}/ https://\$http_host/;
        sub_filter_once off;
        sub_filter_types text/x-component application/json text/javascript application/javascript;
        sub_filter 'wss://${DIFY_UPSTREAM_HOST}' 'wss://\$http_host';
        sub_filter 'ws://${DIFY_UPSTREAM_HOST}' 'wss://\$http_host';
        sub_filter 'https://${DIFY_UPSTREAM_HOST}' 'https://\$http_host';
        sub_filter 'http://${DIFY_UPSTREAM_HOST}' 'https://\$http_host';
        proxy_buffering off;
        proxy_cache off;
        chunked_transfer_encoding on;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
        proxy_pass http://127.0.0.1:${DIFY_TUNNEL_PORT};
    }
}
EOF

backup=
linked=0
if [[ -f $site ]]; then
    backup=$(mktemp "$site.bak.XXXXXX")
    cp -p "$site" "$backup"
    echo "Previous Dify site saved at $backup."
fi
rollback() {
    trap - ERR
    if (( renew )); then
        for ext in crt key; do
            if [[ -f $tls_stage/old.$ext ]]; then
                mv -f "$tls_stage/old.$ext" "$ssl_dir/junqin_dify_proxy.$ext"
            else
                rm -f "$ssl_dir/junqin_dify_proxy.$ext"
            fi
        done
    fi
    if (( linked )); then unlink "$enabled"; fi
    if [[ -n $backup ]]; then
        mv -f "$backup" "$site"
    else
        rm -f "$site"
    fi
    fail "Dify proxy setup failed. Restored previous configuration."
}
trap rollback ERR
if (( renew )); then
    mv -f "$tls_stage/new.key" "$key"
    mv -f "$tls_stage/new.crt" "$crt"
fi
mv -f "$stage" "$site"
if [[ ! -L $enabled ]]; then
    ln -s "$site" "$enabled"
    linked=1
fi
nginx -t
if systemctl is-active --quiet nginx.service; then
    systemctl reload nginx.service
else
    systemctl start nginx.service
fi
trap - ERR
echo "Dify HTTPS proxy ready on port $DIFY_LISTEN_PORT, tunnel on loopback port $DIFY_TUNNEL_PORT."
