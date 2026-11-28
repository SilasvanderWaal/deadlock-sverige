#!/usr/bin/env bash
# Konsekvent kopia av SQLite-databasen medan boten kör (sqlite3:s backup-API, inte cp).
# Användning: deploy/backup.sh [etikett]   Sparas i data/backups/, de 30 senaste behålls.
set -euo pipefail
cd "$(dirname "$0")/.."

label="${1:-nightly}"
mkdir -p data/backups
docker compose -f compose.prod.yml run --rm --no-deps -T -e LABEL="$label" bot python - <<'EOF'
import os, sqlite3, time
src = sqlite3.connect(os.environ["DB_PATH"])
target = f"/app/data/backups/forbund-{time.strftime('%Y%m%d-%H%M%S')}-{os.environ['LABEL']}.db"
dst = sqlite3.connect(target)
src.backup(dst)
dst.close(); src.close()
print("Säkerhetskopia:", target)
EOF
ls -1t data/backups/forbund-*.db | tail -n +31 | xargs -r rm --
