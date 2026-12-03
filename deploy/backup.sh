#!/usr/bin/env bash
# Daily backup of the local SQLite state (send logs and wrong-recipient reports).
# Losing campana_sms/data or demanda_inducida/data would make the jobs email the same people again.
# Install: sudo cp deploy/backup.sh /usr/local/bin/sism-backup && sudo chmod 750 /usr/local/bin/sism-backup
#          echo '30 23 * * * sism /usr/local/bin/sism-backup' | sudo tee /etc/cron.d/sism-backup
set -euo pipefail
BASE=/opt/sism/agente_ia
DEST=/var/backups/sism/$(date +%F)
mkdir -p "$DEST"
for db in "$BASE"/*/data/*.sqlite3; do
  [ -f "$db" ] || continue
  proyecto=$(basename "$(dirname "$(dirname "$db")")")
  sqlite3 "$db" ".backup '$DEST/${proyecto}_$(basename "$db")'"
done
find /var/backups/sism -maxdepth 1 -type d -mtime +30 -exec rm -rf {} +
