#!/usr/bin/env bash
set -euo pipefail
cd /opt/darma-general
base=893bb5d2ca61d7b20d258b16a2004986785d1433
target="$(git rev-parse "${1:?missing revision}^{commit}")"
old="$(git rev-parse HEAD)"
branch="$(git symbolic-ref --quiet --short HEAD)"
if [[ "$old" != "634cc6415c6178114b947cffbf2e471e9a5638bb" && "$old" != "$base" && "$old" != "$target" ]]; then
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
backup="/var/backups/darma/pre170-$(date +%Y%m%d-%H%M%S).dump"
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$backup"
docker compose exec -T db pg_restore -l < "$backup" >/dev/null
echo "Backup $backup"
if [ "$old" != "$target" ]; then
    git switch -c "deploy/supply170-${target:0:8}" "$target"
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
docker compose run --rm --no-deps --entrypoint python web manage.py shell -c 'from django.template.loader import get_template; from django.urls import resolve; get_template("core/digikala_orders_v43.html"); assert resolve("/digikala/orders/").url_name=="digikala_orders"'
docker compose up -d --no-deps web
healthy=0
for n in {1..30}; do
    if docker compose exec -T web python -c 'import http.client as h; c=h.HTTPConnection("127.0.0.1",8000,timeout=3); c.request("GET","/digikala/orders/",headers={"Host":"gozaresh.filmjadiid.ir","X-Forwarded-Proto":"https"}); assert c.getresponse().status in (301,302)' 2>/dev/null; then
        healthy=1; break
    fi
    sleep 2
done
test "$healthy" = 1
trap - ERR
echo "WEB OK $target"
docker compose exec -T web python manage.py shell <<'PY'
from core.digikala_center_v44 import get_daily_orders_center
from core.digikala_client_v40 import get_json
from core.digikala_shared_v44 import paginated_get
from django.utils import timezone
from datetime import datetime,timedelta
from collections import Counter
from zoneinfo import ZoneInfo
tz=ZoneInfo('Asia/Tehran')
day=timezone.now().astimezone(tz).date()
print('CHECK170',timezone.localtime().isoformat(),day)
b=get_daily_orders_center(force=True)
print('BOARD',{k:v for k,v in b.items() if k.endswith('_total') or k=='date_split_ok'})
m=get_json('/open-api/v1/commitments/metadata')['data']
print('META',{k:v for k,v in m.get('summary_statistics',{}).items() if isinstance(v,(int,float))})
for i in (0,1,2):
    dt=str(day+timedelta(days=i))
    try:
        rows=paginated_get('/open-api/v1/commitments',params={'search[from_commitment_date]':dt,'search[to_commitment_date]':dt,'sort':'variant_id','order':'asc'},size=50,max_pages=20,workers=2)
        print('FILTER',dt,len(rows),{k:sum(int(r['commitment'].get(k) or 0) for r in rows) for k in ['today','delayed','nextDays','all']})
    except Exception as exc:
        print('FILTER',dt,type(exc).__name__,getattr(exc,'status_code',None))
counts=Counter()
seen=set()
for page in range(1,81):
    data=get_json(f'/open-api/v1/orders?page={page}&size=10',timeout=10)['data']
    pager=data['pager']
    for r in data['items']:
        if r['order_item_id'] in seen: continue
        seen.add(r['order_item_id'])
        dt=datetime.fromisoformat(r['commitment_date']).astimezone(tz).date().isoformat() if r.get('commitment_date') else '?'
        counts[dt,bool(r.get('warehouse_status_at'))]+=int(r['quantity'])
    if page>=int(pager['total_pages']): break
print('ORDERS date / has_warehouse_status_at / qty',sorted(counts.items()))
print('UNIQUE_ROWS',len(seen),'EXPECTED',pager['total_rows'])
PY
