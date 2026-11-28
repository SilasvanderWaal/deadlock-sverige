#!/usr/bin/env bash
# Hämtar senaste versionen och startar om bara om något ändrats. Körs av deadlock-sverige-update.timer var 5:e minut.
# Ny avbild => säkerhetskopia först, eftersom en ny version kan migrera databasen (db.init vid start).
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE=(docker compose -f compose.prod.yml)
set -a; source .env; set +a
IMAGE="${FORBUND_IMAGE:?Sätt FORBUND_IMAGE i .env}:${FORBUND_TAG:-latest}"

git pull --ff-only --quiet            # compose-fil och skript följer main
old=$(docker image inspect -f '{{.Id}}' "$IMAGE" 2>/dev/null || echo none)
"${COMPOSE[@]}" pull --quiet
new=$(docker image inspect -f '{{.Id}}' "$IMAGE")

if [[ "$old" != "$new" ]]; then
  echo "Ny version: $(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$IMAGE" 2>/dev/null || echo okänd)"
  [[ -f data/forbund.db ]] && deploy/backup.sh pre-deploy
fi
"${COMPOSE[@]}" up -d --remove-orphans   # gör ingenting om inget ändrats
docker image prune -f >/dev/null
