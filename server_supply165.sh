#!/usr/bin/env bash
set -euo pipefail
cd /opt/darma-general
base=990216860d6e8bb6f0cfbd23bf559280a877ed39
target="$(git rev-parse "${1:?missing revision}^{commit}")"
old="$(git rev-parse HEAD)"
branch="$(git symbolic-ref --quiet --short HEAD)"
if [[ "$old" != "$base" && "$old" != "$target" ]]; then
    echo "STOP: unexpected revision $old"; exit 1
fi
git merge-base --is-ancestor "$base" "$target"
echo "=== LOCAL FILE STATUS ==="
git status --short --untracked-files=no
if [[ "$old" != "$target" ]]; then
    echo "=== API CHECK ON RUNNING V164 ==="
    { git show "$target:core/supply_v81.py" | sed 's/^from \.digikala_client_v40/from core.digikala_client_v40/'; cat <<'PYTHON'
with tempfile.TemporaryDirectory() as work:
    ROOT = Path(work)
    print(json.dumps(collect(True), ensure_ascii=False))
PYTHON
    } | docker compose exec -T web python manage.py shell || echo "Probe unavailable"
fi
if ! git -c core.fileMode=false diff --quiet HEAD -- . || ! git diff --cached --quiet; then
    echo "STOP: local content changes. No files replaced."
    git -c core.fileMode=false diff --stat HEAD
    exit 1
fi
docker compose exec -T web python manage.py migrate --check
umask 077
mkdir -p /var/backups/darma
backup="/var/backups/darma/pre165-$(date +%Y%m%d-%H%M%S).dump"
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$backup"
docker compose exec -T db pg_restore -l < "$backup" >/dev/null
echo "Backup $backup"
if [ "$old" != "$target" ]; then
    git switch -c "deploy/supply165-${target:0:8}" "$target"
fi
rollback() {
    trap - ERR
    echo "Deployment failed. Restoring previous web version."
    git switch "$branch"
    docker compose up -d --no-deps --build web
    exit 1
}
trap rollback ERR
docker compose build web
docker compose run --rm --no-deps --entrypoint python web manage.py migrate --check
docker compose run --rm --no-deps --entrypoint python web manage.py check
docker compose run --rm --no-deps --entrypoint python web manage.py shell -c 'from django.template.loader import get_template; from django.urls import resolve; get_template("core/supply81.html"); assert resolve("/digikala/supply/").url_name=="supply81"'
docker compose up -d --no-deps web
healthy=0
for n in {1..30}; do
    if docker compose exec -T web python -c 'import http.client as h; c=h.HTTPConnection("127.0.0.1",8000,timeout=3); c.request("GET","/digikala/supply/",headers={"Host":"gozaresh.filmjadiid.ir","X-Forwarded-Proto":"https"}); assert c.getresponse().status in (301,302)' 2>/dev/null; then
        healthy=1; break
    fi
    sleep 2
done
test "$healthy" = 1
trap - ERR
echo "WEB OK $target"
docker compose exec -T web python manage.py supply81 --probe
