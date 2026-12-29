#!/usr/bin/env bash
set -Eeuo pipefail
cd /opt/darma-general
old=$(git rev-parse HEAD)
branch=$(git branch --show-current)
new=$(git rev-parse "$1^{commit}")
case "$old" in
 e3e3aea5b28bb69176139b918286cafd6755a699|8589cb97e6041f7f0bb4fe1c4205c6d2a4fbe99e|"$new") ;;
 *) echo "STOP unexpected version $old";exit 1;;
esac
git merge-base --is-ancestor "$old" "$new"
git -c core.fileMode=false diff --quiet HEAD -- . ':(exclude)Caddyfile' && git diff --cached --quiet || { echo 'STOP local changes';exit 1; }
git diff --quiet "$old" "$new" -- Caddyfile core/migrations
docker compose exec -T web python manage.py migrate --check
umask 077
mkdir -p /var/backups/darma
dump=/var/backups/darma/office178-$(date +%Y%m%d-%H%M%S).dump
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$dump"
test -s "$dump"
docker compose exec -T db pg_restore -l < "$dump" >/dev/null
echo "BACKUP OK $dump"
if [[ "$old" != "$new" ]]; then
    git switch -c "deploy/office178-$(date +%Y%m%d-%H%M%S)" "$new"
    rollback(){
        trap - ERR
        echo 'STOP restoring previous code only'
        if [[ -n "$branch" ]];then git switch "$branch";else git switch --detach "$old";fi
        docker compose up -d --build --no-deps web
        exit 1
    }
    trap rollback ERR
    docker compose build web
    docker compose run --rm -T --no-deps --entrypoint python web manage.py check
    docker compose run --rm -T --no-deps --entrypoint python web - <scripts/test_daily_office178.py
    docker compose up -d --no-deps web
    ok=0
    for n in {1..30}; do
        if docker compose exec -T web python -c 'import http.client as h; c=h.HTTPConnection("127.0.0.1",8000,timeout=3); c.request("GET","/sales/",headers={"Host":"gozaresh.filmjadiid.ir","X-Forwarded-Proto":"https"}); assert c.getresponse().status in (200,301,302)' 2>/dev/null;then ok=1;break;fi
        sleep 2
    done
    test "$ok" = 1
    trap - ERR
fi
docker compose exec -T web python manage.py shell -c 'from core.final_services import daily_stock_location; print("V178 WEB OK")'
docker compose exec -T -e OFFICE_APPLY= web python manage.py shell <scripts/preview_office178.py
