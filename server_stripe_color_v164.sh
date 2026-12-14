#!/usr/bin/env bash
set -euo pipefail
cd /opt/darma-general
STATE=backups/v164-rollback-image.txt
restore_image() {
    local saved_tag service_tag
    read -r saved_tag service_tag < "$STATE"
    docker image tag "$saved_tag" "$service_tag"
    docker compose up -d --no-deps --no-build --force-recreate web
}
safe_rollback() {
    test -s "$STATE" || return 1
    docker compose stop web || return 1
    restore_image
}
if [[ "${1:-}" == rollback ]]; then
    safe_rollback
    echo "V164_WEB_ROLLBACK=READY"
    exit 0
fi
[[ "$(git branch --show-current)" == v164-stripe-color-price ]]
git merge-base --is-ancestor 338e760308a3423225c9b070e225be1a7c6b2731 HEAD
git diff --quiet -- . ':(exclude)Caddyfile'
git diff --cached --quiet -- . ':(exclude)Caddyfile'
docker compose config -q
umask 077
mkdir -p backups
CID=$(docker compose ps -q web)
test -n "$CID"
OLD_ID=$(docker inspect --format '{{.Image}}' "$CID")
SERVICE_TAG=$(docker inspect --format '{{.Config.Image}}' "$CID")
STAMP=$(date +%Y%m%d-%H%M%S)
SAVED_TAG="darma-v163-rollback:$STAMP"
docker image tag "$OLD_ID" "$SAVED_TAG"
BACKUP="backups/pre-v164-stripe-$STAMP.sql"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP"
test -s "$BACKUP"
echo "BACKUP=$BACKUP"
printf '%s %s\n' "$SAVED_TAG" "$SERVICE_TAG" > "$STATE"
docker compose build web
docker compose run --rm --entrypoint python web manage.py check
docker compose run --rm --entrypoint python web manage.py makemigrations --check --dry-run
docker compose run --rm --entrypoint python web manage.py shell -c "from django.db import connection; from django.db.migrations.executor import MigrationExecutor; from django.template.loader import get_template; e=MigrationExecutor(connection); p=e.migration_plan(e.loader.graph.leaf_nodes()); assert not p,p; get_template('core/daily_report_v45.html'); get_template('core/tapsi_shop_v142.html')"
trap 'code=$?; trap - ERR; echo "V164 deployment failed before completion; restore previous web image" >&2; safe_rollback || true; exit "$code"' ERR
docker compose stop web
# V161 uses existing JSON field; no schema migration or data migration.
docker compose up -d --no-deps --no-build --force-recreate web
for i in $(seq 1 30); do
  if docker compose exec -T web python -c "import socket; s=socket.create_connection(('127.0.0.1',8000),2); s.close()" >/dev/null 2>&1; then break; fi
  sleep 2
done
docker compose exec -T web python -c "import socket; s=socket.create_connection(('127.0.0.1',8000),2); s.close()"
docker compose exec -T web python manage.py check
docker compose exec -T web python manage.py migrate --check
docker compose exec -T web python manage.py reprice_stripe_v164 --apply
trap - ERR
echo "V164_STRIPE_PRICE=READY"
echo "BACKUP=$BACKUP"
