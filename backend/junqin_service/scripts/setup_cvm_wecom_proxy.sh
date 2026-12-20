#!/usr/bin/env bash
# Run as root on the CVM. Pass PROXY_TOKEN in the environment, never in argv.
set -euo pipefail

LISTEN_PORT=${LISTEN_PORT:-80}
TUNNEL_PORT=${TUNNEL_PORT:-18000}
PUBLIC_WEB_MODE=${PUBLIC_WEB_MODE:-0}
fail() { echo "$1" >&2; exit 1; }
[[ $PUBLIC_WEB_MODE == 0 || $PUBLIC_WEB_MODE == 1 ]] || fail "PUBLIC_WEB_MODE must be 0 or 1."
(( EUID == 0 )) || fail "Run as root."
[[ ${PROXY_TOKEN:-} =~ ^[a-zA-Z0-9._~+/=-]+$ ]] || fail "Missing or invalid PROXY_TOKEN."
for port in "$LISTEN_PORT" "$TUNNEL_PORT"; do
    [[ $port =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 && port != 8010 )) ||
        fail "Invalid or reserved port."
done
[[ $LISTEN_PORT != "$TUNNEL_PORT" ]] || fail "Use separate proxy and tunnel ports."

export -n PROXY_TOKEN
if ! command -v nginx >/dev/null; then
    apt-get update
    apt-get install -y nginx ca-certificates
fi

site=/etc/nginx/sites-available/junqin_wecom_proxy
enabled=/etc/nginx/sites-enabled/junqin_wecom_proxy
default=/etc/nginx/sites-enabled/default
keepalive=/etc/ssh/sshd_config.d/99-wecom-tunnel.conf
if [[ -e $enabled || -L $enabled ]]; then
    [[ -L $enabled && $(readlink -f "$enabled") == "$site" ]] ||
        fail "Unexpected file at $enabled."
fi
mkdir -p /etc/ssh/sshd_config.d
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT

tunnel_location() {
    printf '    location %s {\n' "$1"
    if [[ -n ${2:-} ]]; then
        printf '        limit_req zone=%s burst=%s nodelay;\n' "$2" "$3"
    fi
    cat <<EOF
        proxy_read_timeout 65s;
        proxy_set_header Host \$http_host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_pass http://127.0.0.1:${TUNNEL_PORT};
    }

EOF
}

render_site() {
    if [[ $PUBLIC_WEB_MODE == 1 ]]; then
        cat <<'EOF'
limit_req_zone $binary_remote_addr zone=junqin_ai:10m rate=15r/m;
limit_req_zone $binary_remote_addr zone=junqin_api:10m rate=120r/m;

EOF
    fi
    cat <<EOF
server {
    listen ${LISTEN_PORT} default_server;
    server_name _;
EOF
    if [[ $PUBLIC_WEB_MODE == 1 ]]; then
        printf '    client_max_body_size 15m;\n    limit_req_status 429;\n'
    fi
    cat <<EOF

    location = /proxy-health {
        default_type text/plain;
        return 200 "ok\n";
    }

    location /qyapi/ {
        # WeCom sends credentials in query parameters.
        access_log off;
        error_log /dev/null;
        if (\$http_x_proxy_token != "${PROXY_TOKEN}") { return 403; }
        proxy_set_header X-Proxy-Token "";
        proxy_set_header Host qyapi.weixin.qq.com;
        proxy_ssl_server_name on;
        proxy_ssl_verify on;
        proxy_ssl_verify_depth 3;
        proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;
        proxy_pass https://qyapi.weixin.qq.com/;
    }

EOF
    tunnel_location /api/junqin/wecom/
    if [[ $PUBLIC_WEB_MODE == 1 ]]; then
        tunnel_location '= /api/junqin/portal/chat' junqin_ai 8
        tunnel_location '= /api/junqin/dify/chat' junqin_ai 8
        tunnel_location /api/ junqin_api 40
        tunnel_location '= /'
        tunnel_location '= /health'
        tunnel_location /portal/
        tunnel_location /workbench/
        tunnel_location /arch/
        tunnel_location /wechat_app/
        tunnel_location /junqin_web/
    else
        tunnel_location /wechat_app/h5/
        tunnel_location /junqin_web/assets/
    fi
    cat <<'EOF'
    location / { return 404; }
}
EOF
}
render_site >"$stage/site"
printf 'ClientAliveInterval 30\nClientAliveCountMax 3\n' >"$stage/keepalive"

# Only disable a conflicting stock package site. Leave custom sites alone.
if [[ -L $default && $(readlink -f "$default") == /etc/nginx/sites-available/default ]] &&
    grep -Eq "^[[:space:]]*listen[[:space:]]+$LISTEN_PORT[[:space:]]+default_server" "$default"; then
    checksum=$(dpkg-query -W -f='${Conffiles}\n' nginx-common |
        awk '$1 == "/etc/nginx/sites-available/default" {print $2}')
    [[ $checksum == "$(md5sum "$default" | cut -d' ' -f1)" ]] ||
        fail "Custom default site detected. Choose another LISTEN_PORT."
    touch "$stage/disable-default"
fi
[[ ! -f $site ]] || cp -p "$site" "$stage/old-site"
[[ ! -f $keepalive ]] || cp -p "$keepalive" "$stage/old-keepalive"
rollback() {
    rm -f "$site" "$keepalive"
    [[ ! -e $stage/linked ]] || unlink "$enabled"
    [[ ! -L $stage/default ]] || mv "$stage/default" "$default"
    [[ ! -f $stage/old-site ]] || mv "$stage/old-site" "$site"
    [[ ! -f $stage/old-keepalive ]] || mv "$stage/old-keepalive" "$keepalive"
    fail "Setup failed. Restored previous configuration."
}
trap rollback ERR
install -m 600 "$stage/site" "$site"
install -m 644 "$stage/keepalive" "$keepalive"
if [[ ! -L $enabled ]]; then
    ln -s "$site" "$enabled"
    touch "$stage/linked"
fi
[[ ! -e $stage/disable-default ]] || mv "$default" "$stage/default"
nginx -t
sshd -t
trap - ERR

systemctl reload ssh.service
systemctl enable nginx.service
if systemctl is-active --quiet nginx.service; then
    systemctl reload nginx.service
else
    systemctl start nginx.service
fi
echo "WeCom proxy ready on port $LISTEN_PORT, tunnel on loopback port $TUNNEL_PORT."
