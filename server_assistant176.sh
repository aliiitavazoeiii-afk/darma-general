#!/usr/bin/env bash
set -euo pipefail
cd /opt/darma-general
base=03fdd4e72b1f94db6b1522efc06f3fcddcc25d26
git fetch origin feat/v176-assistant
target=$(git rev-parse FETCH_HEAD)
old=$(git rev-parse HEAD)
original_branch=$(git symbolic-ref --quiet --short HEAD || true)
echo "CURRENT $old TARGET $target"
if [[ "$old" != "7f04de1c3db6c3630fd2c63e72e265ee58fa081b" && "$old" != "eef25beb909d4ce2140d44428f370b2a0d114f4e" && "$old" != "$base" && "$old" != "$target" && "$old" != "724336cae9fa649f0d9476f65bbb74952a2a2736" ]]; then
    echo "STOP: unexpected running commit; no code or database changed"
    exit 1
fi
git merge-base --is-ancestor "$base" "$target"
git -c core.fileMode=false diff --quiet HEAD -- . ':(exclude)Caddyfile' && git diff --cached --quiet || {
    echo 'STOP: local changes outside Caddyfile or staged changes'; exit 1;
}
git diff --quiet "$old" "$target" -- Caddyfile
docker compose exec -T web python manage.py migrate --check
umask 077
mkdir -p /var/backups/darma
backup="/var/backups/darma/pre-assistant176-$(date +%Y%m%d-%H%M%S).dump"
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$backup"
docker compose exec -T db pg_restore -l < "$backup" >/dev/null
echo "BACKUP $backup"
rollback() {
    trap - ERR
    echo 'STOP: restoring previous web code; database backup is NOT restored.'
    if [[ -n "$original_branch" ]]; then git switch "$original_branch"; else git switch --detach "$old"; fi
    if [[ "$web_stopped" == 1 ]]; then docker compose up -d --no-deps --build web; else docker compose build web; fi
    exit 1
}
web_stopped=0
trap rollback ERR
if [[ "$old" != "$target" ]]; then
    git switch -c "deploy/assistant176-$(date +%Y%m%d-%H%M%S)"
    git merge --ff-only "$target"
fi
docker compose build web
docker compose run --rm --no-deps --entrypoint python web manage.py check
# A uniquely named empty test database: skip legacy catalog-dependent data
# migrations, not any of these regression tests. No test writes to live DB.
docker compose run --rm --no-deps --entrypoint python web manage.py shell -c '
# This one-off container bypasses entrypoint.sh. Build its own manifest
# before the test client renders any page, as in the production container.
import subprocess, sys
subprocess.run([sys.executable, "manage.py", "collectstatic", "--noinput", "--verbosity", "0"], check=True)
from django.contrib.staticfiles.storage import staticfiles_storage
print("STATIC_READY", staticfiles_storage.url("core/darma-favicon-v135.svg"))
from uuid import uuid4
from django.conf import settings
from django.db import connections
from django.core.management import call_command
db=connections["default"].settings_dict
name="test_darma176_"+uuid4().hex[:16]
assert name != db["NAME"] and len(settings.DATABASES)==1
db["TEST"]["NAME"]=name
db["TEST"]["MIGRATE"]=False
settings.DATABASES["default"]["TEST"].update(db["TEST"])
print("ISOLATED_TEST_DATABASE",name)
call_command("test","core.test_assistant_v176","core.test_assistant_page_v176","core.test_darma_office_v175","core.test_production_inline_v138",
 "core.test_production_workspace_v131.ProductionWorkspaceV131Tests.test_page_is_read_only_and_contains_complete_linked_form",
 "core.test_digikala_tariff_v174",interactive=False,verbosity=2)
'
# Prevent concurrent stock edits during the before/after check and migration.
web_stopped=1
docker compose stop web
snapshot() {
    docker compose run --rm --no-deps --entrypoint python web manage.py shell -c '
from hashlib import sha256
import json
from core.models import StockBalance, InventoryMovement
from core.inventory_valuation_v17 import finished_inventory_value_v17
rows=list(StockBalance.objects.order_by("pk").values_list("pk","brand_id","size_id","color_id","location_id","qty"))
print("OFFICE175_SNAPSHOT",json.dumps({"rows":len(rows),"qty":sum(r[-1] for r in rows),"hash":sha256(repr(rows).encode()).hexdigest(),"value":finished_inventory_value_v17(),"moves":InventoryMovement.objects.count()},sort_keys=True))
' | grep '^OFFICE175_SNAPSHOT '
}
before=$(snapshot)
echo "BEFORE $before"
docker compose run --rm --no-deps --entrypoint python web manage.py migrate --noinput
docker compose run --rm --no-deps --entrypoint python web manage.py migrate --check
after=$(snapshot)
echo "AFTER $after"
test "$before" = "$after"
docker compose run --rm --no-deps --entrypoint python web manage.py shell -c '
from core.models import StockLocation, StockBalance
from django.db.models import Sum
from core.finance import digikala_tariff_v174_start
from django.template.loader import get_template
for name in ("core/inventory_v19.html","core/inventory_operations.html","core/material_report_v131.html","core/inventory_history_v157.html"):
    get_template(name)
assert StockLocation.objects.filter(key="office").exists()
assert digikala_tariff_v174_start() is not None, "V174 tariff not active"
rows=list(StockBalance.objects.filter(brand__name="دارما").values("location__key").annotate(qty=Sum("qty")))
print("DARMA_LOCATIONS",rows)
print("TARIFF_ACTIVE_FROM",digikala_tariff_v174_start())
get_template("core/assistant_v176.html")
'
docker compose up -d --no-deps web
healthy=0
for n in {1..30}; do
    if docker compose exec -T web python -c 'import http.client as h; c=h.HTTPConnection("127.0.0.1",8000,timeout=3); c.request("GET","/assistant/",headers={"Host":"gozaresh.filmjadiid.ir","X-Forwarded-Proto":"https"}); assert c.getresponse().status in (200,301,302)' 2>/dev/null; then healthy=1; break; fi
    sleep 2
done
test "$healthy" = 1
trap - ERR
docker compose exec -T web python manage.py assistant_daily
install -m 0644 deploy/darma-assistant.service /etc/systemd/system/darma-assistant.service
install -m 0644 deploy/darma-assistant.timer /etc/systemd/system/darma-assistant.timer
systemctl daemon-reload
systemctl enable --now darma-assistant.timer
systemctl is-active darma-assistant.timer
echo "===== DARMA V176 SUCCESS $(git rev-parse HEAD) ====="

