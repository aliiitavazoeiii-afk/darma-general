#!/usr/bin/env bash
# Additive migration, backup, previous image retention and web-only rollback.
set -euo pipefail
cd /opt/darma-general
STATE=backups/v158-rollback-image.txt
rollback() {
    test -s "$STATE"
    local saved_tag service_tag
    read -r saved_tag service_tag < "$STATE"
    docker image inspect "$saved_tag" >/dev/null
    docker image tag "$saved_tag" "$service_tag"
    docker compose up -d --no-deps --no-build --force-recreate web
    echo "V158_WEB_ROLLBACK=READY (history table preserved; old app does not record new modern handoffs)"
}
if [[ "${1:-}" == rollback ]]; then rollback; exit 0; fi
[[ "$(git branch --show-current)" == v158-tailor-delivery-person-history ]]
git merge-base --is-ancestor 7ab5f833e78c1314b52f6674937121b970e64419 HEAD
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
SAVED_TAG="darma-v157-rollback:$STAMP"
docker image tag "$OLD_ID" "$SAVED_TAG"
BACKUP="backups/pre-v158-history-$STAMP.sql"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP"
test -s "$BACKUP"
echo "BACKUP=$BACKUP"
printf '%s %s\n' "$SAVED_TAG" "$SERVICE_TAG" > "$STATE"
docker compose build web
docker compose run --rm --entrypoint python web manage.py check
docker compose run --rm --entrypoint python web manage.py makemigrations --check --dry-run
docker compose run --rm --entrypoint python web manage.py shell -c "from django.db import connection; from django.db.migrations.executor import MigrationExecutor; from django.template.loader import get_template; from django.urls import reverse; e=MigrationExecutor(connection); p=e.migration_plan(e.loader.graph.leaf_nodes()); assert len(p)==1 and not p[0][1] and p[0][0].app_label=='core' and p[0][0].name=='0027_tailor_delivery_history_v158',p; get_template('core/tailor_delivery_history_v158.html'); get_template('core/person_payment_history_v158.html'); assert reverse('person_payment_history')=='/payments/person-history/'"
# Stop the old application before migration to avoid an unaudited handoff window.
trap 'code=$?; trap - ERR; echo "V158 deployment failed; restoring previous web image" >&2; rollback || true; exit "$code"' ERR
docker compose stop web
docker compose run --rm --entrypoint python web manage.py migrate --noinput
docker compose up -d --no-deps --no-build --force-recreate web
# Wait for the standard entrypoint migrations/static initialization to finish.
for i in $(seq 1 30); do
  if docker compose exec -T web python -c "import socket; s=socket.create_connection(('127.0.0.1',8000),2); s.close()" >/dev/null 2>&1; then break; fi
  sleep 2
done
docker compose exec -T web python -c "import socket; s=socket.create_connection(('127.0.0.1',8000),2); s.close()"
docker compose exec -T web python manage.py check
docker compose exec -T web python manage.py migrate --check
docker compose exec -T web python manage.py shell -c "from core.models import TailorDeliveryHistory; print('HISTORY_ROWS=',TailorDeliveryHistory.objects.count())"
trap - ERR
echo "V158_HISTORY=READY"
echo "BACKUP=$BACKUP"
echo "ROLLBACK_IMAGE=$SAVED_TAG"
