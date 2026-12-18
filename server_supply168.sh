#!/usr/bin/env bash
set -euo pipefail
cd /opt/darma-general
base=2f928f065fee9dac5869210a4cbe10c70e70687d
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
backup="/var/backups/darma/pre168-$(date +%Y%m%d-%H%M%S).dump"
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$backup"
docker compose exec -T db pg_restore -l < "$backup" >/dev/null
echo "Backup $backup"
if [ "$old" != "$target" ]; then
    git switch -c "deploy/supply168-${target:0:8}" "$target"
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
from core.models import SaleLine,StockBalance,ProductCode
from core.supply_v81 import read
from django.utils import timezone
from django.db.models import Sum
from datetime import timedelta
today=timezone.localdate()
codes=['pack 5','rah-110','rahrah-01','400','D 220']
for offset in (0,28):
    end=today-timedelta(days=offset)
    start=end-timedelta(days=28)
    q=SaleLine.objects.filter(day__date__gte=start,day__date__lt=end,product_size__product__brand__name='دارما',quantity__gt=0)
    print('PERIOD',start,end-timedelta(days=1),'DAYS',q.values('day__date').distinct().count())
    print('DAILY',[(str(d),n) for d,n in q.values_list('day__date').annotate(n=Sum('quantity')).order_by('day__date')])
    for code in codes:
        print(code,dict(q.filter(product_size__product__code=code).values_list('product_size__size__name').annotate(n=Sum('quantity')).order_by('product_size__size__name')))
for p in ProductCode.objects.filter(brand__name='دارما',code__in=codes):
    print('RECIPE',p.code,p.pack_qty,list(p.composition.values_list('color__name','qty')))
for loc in ('khorshid','home'):
    q=StockBalance.objects.filter(brand__name='دارما',location__key=loc).exclude(qty=0)
    for size in sorted(set(q.values_list('size__name',flat=True))):
        print(loc,size,dict(q.filter(size__name=size).values_list('color__name','qty')))
for r in read('latest.json').get('rows',[]):
    if r['total'] or r['free']:
        print(r['pk'],r['title'].split('گارانتی')[0], 'OPEN',r['total'],'FREE',r['free'],'TOM',r['tomorrow'])
PY
