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
git diff --quiet "$old" "$target" -- Caddyfile || { echo "STOP: Caddyfile conflict"; exit 1; }
umask 077
mkdir -p /var/backups/darma
cp Caddyfile "$(mktemp /var/backups/darma/Caddyfile.XXXXXXXX)"
echo "=== AUTH CHECK ==="
read -r -p "Digikala seller code: " seller </dev/tty
[[ "$seller" =~ ^[a-zA-Z0-9_-]{1,80}$ ]] || { echo "Invalid seller code"; exit 1; }
{ git show "$target:core/digikala_client_v40.py"; echo; cat <<'PYTHON'
import sys
dk = sys.modules[__name__]
original = dk._request_once
def trace(method, path, **kwargs):
    status, data = original(method, path, **kwargs)
    print(method, path.split('?')[0], status, 'Invalid User-Agent' if _agent_error(data) else '')
    return status, data
dk._request_once = trace
try:
    dk.get_json('/open-api/v1/commitments?page=1&size=1')
except Exception as exc:
    print('AUTH CHECK FAILED', type(exc).__name__, getattr(exc,'status_code',None))
    raise SystemExit(1)
dk._atomic_write(dk.SECRET_DIR / 'seller_code.txt', os.environ['DIGIKALA_SELLER_CODE'])
print('AUTH OK')
PYTHON
} | docker compose exec -T -e DIGIKALA_SELLER_CODE="$seller" web python -
if ! git -c core.fileMode=false diff --quiet HEAD -- . ':(exclude)Caddyfile' || ! git diff --cached --quiet; then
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
