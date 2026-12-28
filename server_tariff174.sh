#!/usr/bin/env bash
# Installs only the tariff feature, inactive, then previews an explicit date.
set -euo pipefail
cd /opt/darma-general
start="${1:?Usage: bash server_tariff174.sh YYYY-MM-DD}"
[[ "$start" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]
base=242cc7265af21ec1899df064b89f77adf681b1df
# Fetch a named branch, not main or the separate V173 correction.
git fetch origin feat/v174-digikala-tariff
target=$(git rev-parse FETCH_HEAD)
old=$(git rev-parse HEAD)
original_branch=$(git symbolic-ref --quiet --short HEAD || true)
paths=(core/finance.py core/management/commands/digikala_tariff_v174.py core/test_digikala_tariff_v174.py server_tariff174.sh)
echo "CURRENT $old TARGET $target"
git merge-base --is-ancestor "$base" "$old" || { echo 'STOP: server revision is not descended from V172'; exit 1; }
git -c core.fileMode=false diff --quiet HEAD -- . ':(exclude)Caddyfile' && git diff --cached --quiet || { echo 'STOP: local changes outside Caddyfile or staged changes'; exit 1; }
git diff --quiet "$base" "$target" -- Caddyfile || { echo 'STOP: unexpected Caddyfile change'; exit 1; }
if ! git diff --quiet "$old" "$target" -- "${paths[@]}"; then
    git diff --quiet "$base" "$old" -- "${paths[@]}" || { echo 'STOP: finance files differ from known baseline; send current revision'; exit 1; }
    for p in "${paths[@]}"; do
        if ! git ls-files --error-unmatch "$p" >/dev/null 2>&1 && [[ -e "$p" ]]; then echo "STOP: untracked $p"; exit 1; fi
    done
fi
umask 077
mkdir -p /var/backups/darma
backup="/var/backups/darma/pre-tariff174-$(date +%Y%m%d-%H%M%S).dump"
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$backup"
docker compose exec -T db pg_restore -l < "$backup" >/dev/null
echo "BACKUP $backup"
rollback() {
    trap - ERR
    echo 'STOP: test or deployment failed; restoring previous code (not the database).'
    git cherry-pick --abort 2>/dev/null || true
    if [[ -n "$original_branch" ]]; then git switch "$original_branch"; else git switch --detach "$old"; fi
    docker compose up -d --no-deps --build web
    exit 1
}
trap rollback ERR
if ! git diff --quiet "$old" "$target" -- "${paths[@]}"; then
    git switch -c "deploy/tariff174-$(date +%Y%m%d-%H%M%S)"
    if [[ "$old" == "$base" ]]; then
        git merge --ff-only "$target"
    else
        GIT_COMMITTER_NAME="${GIT_COMMITTER_NAME:-Darma Deploy}" \
        GIT_COMMITTER_EMAIL="${GIT_COMMITTER_EMAIL:-deploy@darma.local}" \
        git cherry-pick "$base..$target"
    fi
fi
docker compose build web
docker compose run --rm --no-deps --entrypoint python web manage.py migrate --check
docker compose run --rm --no-deps --entrypoint python web manage.py check
# Fresh test schemas must not execute historical data migrations, which assume
# the production catalog has already been seeded. The regular migrate --check
# above still verifies the actual live schema; all regression tests run in a
# separate, uniquely named PostgreSQL database built from current models.
docker compose run --rm --no-deps --entrypoint python web manage.py shell -c '
from uuid import uuid4
from django.conf import settings
from django.db import connections
from django.core.management import call_command
db = connections["default"].settings_dict
test_name = "test_darma174_" + uuid4().hex[:16]
assert test_name != db["NAME"] and len(settings.DATABASES) == 1
db["TEST"]["NAME"] = test_name
db["TEST"]["MIGRATE"] = False
settings.DATABASES["default"]["TEST"].update(db["TEST"])
print("ISOLATED_TEST_DATABASE", test_name)
call_command("test", "core.test_digikala_tariff_v174", interactive=False, verbosity=2)
'
docker compose up -d --no-deps web
healthy=0
for n in {1..30}; do
    if docker compose exec -T web python -c 'import http.client as h; c=h.HTTPConnection("127.0.0.1",8000,timeout=3); c.request("GET","/digikala/orders/",headers={"Host":"gozaresh.filmjadiid.ir","X-Forwarded-Proto":"https"}); assert c.getresponse().status in (301,302)' 2>/dev/null; then healthy=1; break; fi
    sleep 2
done
test "$healthy" = 1
trap - ERR
echo "WEB OK $(git rev-parse HEAD)"
# This command is read-only unless --apply is explicitly provided later.
docker compose exec -T web python manage.py digikala_tariff_v174 --from-date "$start"
