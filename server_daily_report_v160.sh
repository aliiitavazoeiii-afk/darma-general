#!/usr/bin/env bash
set -euo pipefail
cd /opt/darma-general
STATE=backups/v160-rollback-image.txt
restore_image() {
    local saved_tag service_tag
    read -r saved_tag service_tag < "$STATE"
    docker image tag "$saved_tag" "$service_tag"
    docker compose up -d --no-deps --no-build --force-recreate web
}
rollback_is_safe() {
    local exists result
    exists=$(docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' <<'SQL'
SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='core_saleline' AND column_name='report_edit_data');
SQL
) || return 1
    if [[ "$exists" == f ]]; then return 0; fi
    [[ "$exists" == t ]] || return 1
    result=$(docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' <<'SQL'
SELECT CASE WHEN EXISTS(SELECT 1 FROM core_saleline WHERE report_edit_data <> '{}'::jsonb) THEN 'UNSAFE' ELSE 'SAFE' END;
SQL
) || return 1
    [[ "$result" == SAFE ]]
}
safe_rollback() {
    test -s "$STATE" || return 1
    docker compose stop web || return 1
    if ! rollback_is_safe; then
        echo "ROLLBACK_REFUSED: edited daily sales exist or safety check failed. Preserve data and use a forward fix." >&2
        docker compose up -d --no-deps --no-build web || true
        return 1
    fi
    restore_image
}
if [[ "${1:-}" == rollback ]]; then
    safe_rollback
    echo "V160_WEB_ROLLBACK=READY"
    exit 0
fi
[[ "$(git branch --show-current)" == v160-daily-report-edit-colors ]]
git merge-base --is-ancestor 6acd5a463ee7c6d196d0b600df963786c4f227af HEAD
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
SAVED_TAG="darma-v158-rollback:$STAMP"
docker image tag "$OLD_ID" "$SAVED_TAG"
BACKUP="backups/pre-v160-sales-$STAMP.sql"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP"
test -s "$BACKUP"
echo "BACKUP=$BACKUP"
printf '%s %s\n' "$SAVED_TAG" "$SERVICE_TAG" > "$STATE"
docker compose build web
docker compose run --rm --entrypoint python web manage.py check
docker compose run --rm --entrypoint python web manage.py makemigrations --check --dry-run
docker compose run --rm --entrypoint python web manage.py shell -c "from django.db import connection; from django.db.migrations.executor import MigrationExecutor; from django.template.loader import get_template; e=MigrationExecutor(connection); p=e.migration_plan(e.loader.graph.leaf_nodes()); assert len(p)==1 and not p[0][1] and p[0][0].app_label=='core' and p[0][0].name=='0028_daily_report_color_prices_v160',p; get_template('core/daily_report_v45.html'); get_template('core/daily_sale_edit_v160.html')"
trap 'code=$?; trap - ERR; echo "V160 deployment failed before completion; restore previous web image" >&2; safe_rollback || true; exit "$code"' ERR
docker compose stop web
docker compose run --rm --entrypoint python web manage.py migrate --noinput
docker compose up -d --no-deps --no-build --force-recreate web
for i in $(seq 1 30); do
  if docker compose exec -T web python -c "import socket; s=socket.create_connection(('127.0.0.1',8000),2); s.close()" >/dev/null 2>&1; then break; fi
  sleep 2
done
docker compose exec -T web python -c "import socket; s=socket.create_connection(('127.0.0.1',8000),2); s.close()"
docker compose exec -T web python manage.py check
docker compose exec -T web python manage.py migrate --check
trap - ERR
echo "V160_DAILY_REPORT=READY"
echo "BACKUP=$BACKUP"
