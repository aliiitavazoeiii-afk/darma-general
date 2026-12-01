#!/usr/bin/env bash
set -euo pipefail
cd /opt/darma-general
[[ "$(git branch --show-current)" == v157-inventory-safety-history ]]
git merge-base --is-ancestor f8c01e07e13b97328fa031d91774f9c69fbe446c HEAD
git diff --quiet -- . ':(exclude)Caddyfile'
git diff --cached --quiet -- . ':(exclude)Caddyfile'
docker compose config -q
umask 077
mkdir -p backups
BACKUP="backups/pre-v157-inventory-$(date +%Y%m%d-%H%M%S).sql"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$BACKUP"
test -s "$BACKUP"
echo "BACKUP=$BACKUP"
docker compose build web
docker compose run --rm --entrypoint python web manage.py check
docker compose run --rm --entrypoint python web manage.py makemigrations --check --dry-run
docker compose run --rm --entrypoint python web manage.py shell -c "from django.db import connection; from django.db.migrations.executor import MigrationExecutor; from django.urls import reverse; from django.template.loader import get_template; e=MigrationExecutor(connection); p=e.migration_plan(e.loader.graph.leaf_nodes()); assert all(not back and m.app_label=='core' and m.name=='0026_inventory_history_v157' for m,back in p),p; assert reverse('inventory_history')=='/inventory/history/'; get_template('core/inventory_history_v157.html'); get_template('core/inventory_adjust_preview_v157.html')"
docker compose run --rm --entrypoint python web manage.py migrate --noinput
docker compose up -d --no-deps --no-build --force-recreate web
docker compose exec -T web python manage.py check
docker compose exec -T web python manage.py migrate --check
echo "V157_INVENTORY_SAFETY_HISTORY=READY"
echo "BACKUP=$BACKUP"
