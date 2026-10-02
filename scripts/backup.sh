#!/usr/bin/env bash
# Nightly database backup (run from cron on the server). Keeps 14 days.
#   0 3 * * * /opt/homiely-insights/scripts/backup.sh >> /var/log/homiely-backup.log 2>&1
set -euo pipefail

APP_DIR=/opt/homiely-insights
BACKUP_DIR=/opt/backups
KEEP_DAYS=14

mkdir -p "$BACKUP_DIR"
stamp=$(date +%Y-%m-%d_%H%M)
target="$BACKUP_DIR/insights_$stamp.sql.gz"

cd "$APP_DIR"
# Write to a temporary name first, so a failed dump never looks like a good backup.
docker compose exec -T db pg_dump -U homiely -d insights | gzip > "$target.partial"
mv "$target.partial" "$target"

find "$BACKUP_DIR" -name 'insights_*.sql.gz' -mtime +"$KEEP_DAYS" -delete
echo "$(date '+%F %T') backup ok: $target"
