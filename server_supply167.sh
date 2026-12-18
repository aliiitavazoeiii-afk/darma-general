#!/usr/bin/env bash
set -euo pipefail
cd /opt/darma-general
base=2ec0bac9032dcc99bb26dcace1abf96444fa75d4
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
if ! git -c core.fileMode=false diff --quiet HEAD -- . ':(exclude)Caddyfile' || ! git diff --cached --quiet; then
    echo "STOP: local content changes. No files replaced."
    git -c core.fileMode=false diff --stat HEAD
    exit 1
fi
docker compose exec -T web python manage.py migrate --check
umask 077
mkdir -p /var/backups/darma
backup="/var/backups/darma/pre167-$(date +%Y%m%d-%H%M%S).dump"
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$backup"
docker compose exec -T db pg_restore -l < "$backup" >/dev/null
echo "Backup $backup"
if [ "$old" != "$target" ]; then
    git switch -c "deploy/supply167-${target:0:8}" "$target"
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
docker compose exec -T web python manage.py shell <<'PY'
from core.models import SaleLine
from core.supply_v81 import read
from django.utils import timezone
from django.db.models import Sum
from datetime import timedelta
today=timezone.localdate()
q=SaleLine.objects.filter(day__date__gte=today-timedelta(days=28),day__date__lt=today,product_size__product__brand__name='دارما',quantity__gt=0)
print('DAYS',q.values('day__date').distinct().count())
for code,n in q.values_list('product_size__product__code').annotate(n=Sum('quantity')).order_by('-n')[:5]:
    print(code,n,list(q.filter(product_size__product__code=code).values_list('product_size__size__name').annotate(n=Sum('quantity')).order_by('product_size__size__name')))
snap=read('latest.json')
print('READY',snap.get('ready'))
print('UNRESOLVED',[(r['pk'],r['total']) for r in snap.get('rows',[]) if r['total'] and r['tomorrow'] is None])
PY
