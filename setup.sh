#!/usr/bin/env bash
set -euo pipefail
apt update && apt -y upgrade
apt -y install ca-certificates curl git nano ufw cron
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker cron
ufw allow 22/tcp; ufw allow 80/tcp; ufw allow 443/tcp; ufw --force enable
mkdir -p /opt/shopbot
echo "完了。/opt/shopbot で git clone してください。"