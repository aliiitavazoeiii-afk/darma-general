#!/usr/bin/env bash
set -Eeuo pipefail
cd /opt/darma-general
old=$(git rev-parse HEAD)
branch=$(git branch --show-current)
new=$(git rev-parse "$1^{commit}")
echo "CURRENT $old TARGET $new"
case "$old" in
  1fe6f859c9f38d866324019f36550184005c0bb1|4685d85a83abfb67123ed89e9251c17a6302883f|927c84cc41843ff0f5e1ee776285f870b41aacc6|"$new") ;;
  *) echo 'STOP unexpected revision';exit 1;;
esac
git merge-base --is-ancestor "$old" "$new"
git -c core.fileMode=false diff --quiet HEAD -- . ':(exclude)Caddyfile' && git diff --cached --quiet || { echo 'STOP local edits';exit 1; }
git diff --quiet "$old" "$new" -- Caddyfile core/migrations
docker compose exec -T web python manage.py migrate --check
umask 077
mkdir -p /var/backups/darma
dump=/var/backups/darma/assistant179-$(date +%Y%m%d-%H%M%S).dump
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$dump"
test -s "$dump"
docker compose exec -T db pg_restore -l < "$dump" >/dev/null
echo "BACKUP OK $dump"
if [[ "$old" != "$new" ]];then
    git switch -c "deploy/assistant179-$(date +%Y%m%d-%H%M%S)" "$new"
    rollback(){
        trap - ERR
        echo 'STOP restoring previous web code'
        if [[ -n "$branch" ]];then git switch "$branch";else git switch --detach "$old";fi
        docker compose up -d --build --no-deps web
        exit 1
    }
    trap rollback ERR
    docker compose build web
    check(){ docker compose run --rm -T --no-deps --entrypoint python web "$@"; }
    check -m unittest core.test_forecast179
    check manage.py check
    # The temporary container bypasses entrypoint.sh and has its own STATIC_ROOT.
    docker compose run --rm -T --no-deps --entrypoint sh web -ec '
        python manage.py collectstatic --noinput --verbosity 0
        python manage.py assistant_verify179
    '
    docker compose up -d --no-deps web
    ok=0
    for n in {1..30}; do
        if docker compose exec -T web python -c 'import http.client as h; c=h.HTTPConnection("127.0.0.1",8000,timeout=3); c.request("GET","/assistant/",headers={"Host":"gozaresh.filmjadiid.ir","X-Forwarded-Proto":"https"}); assert c.getresponse().status in (200,301,302)' 2>/dev/null;then ok=1;break;fi
        sleep 2
    done
    test "$ok" = 1
    trap - ERR
fi
cat >/etc/systemd/system/darma-forecast179.service <<'SERVICE'
[Unit]
Description=Darma commitments and stock forecast
After=docker.service
[Service]
Type=oneshot
WorkingDirectory=/opt/darma-general
TimeoutStartSec=10min
ExecStart=/usr/bin/docker compose exec -T -e DARMA_ASSISTANT_POLICY=preview web python manage.py assistant_sync179
SERVICE
cat >/etc/systemd/system/darma-forecast179.timer <<'TIMER'
[Unit]
Description=Darma read-only Digikala refresh
[Timer]
OnBootSec=5min
OnUnitInactiveSec=15min
AccuracySec=30s
[Install]
WantedBy=timers.target
TIMER
systemctl daemon-reload
systemctl enable --now darma-forecast179.timer
systemctl start darma-forecast179.service
journalctl -u darma-forecast179.service -n 8 --no-pager
docker compose exec -T web python manage.py assistant_verify179
echo "V179.2 WEB OK - PREVIEW ONLY"
