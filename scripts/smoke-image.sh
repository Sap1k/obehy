#!/usr/bin/env bash
# Tries a built image before it is published. Usage: smoke-image.sh server|worker|web <image>
set -euo pipefail

target=$1 image=$2
run() { docker run --rm "$@"; }

case $target in
server)
    run "$image" release fetch --help
    run --entrypoint sh "$image" -c \
        'date && test -w /app/data/releases && cd /app/deploy && test -x obehy-start && test -x obehy-nightly && test -x obehy-release-update'
    ;;
worker)
    # The worker finds its manifests, policy and SQL under /app as in the repository.
    run "$image" worker --help
    run --entrypoint sh "$image" -c \
        'date && test -w /app/data/rt-raw && ls /app/src/obehy/data/realtime/sources/duk.toml'
    ;;
web)
    # As on the server: started before the API, which later comes back at another address.
    trap 'docker rm -f smoke-web smoke-api smoke-other >/dev/null 2>&1; docker network rm smoke >/dev/null' EXIT
    docker network create smoke >/dev/null
    status() { # <path> <expected status>
        for _ in $(seq 30); do
            got=$(curl -s -o /dev/null -w '%{http_code}' "http://localhost:18080$1" || true)
            [ "$got" != "$2" ] || { echo "$1: $got"; return; }
            sleep 1
        done
        echo "$1: $got instead of $2"
        docker logs smoke-web
        exit 1
    }
    api() { # <name>
        docker run -d --name "$1" --network smoke --network-alias "$2" --entrypoint sh "$image" -c \
            "echo 'server { listen 8000; location / { return 200 ok; } }' >/etc/nginx/conf.d/default.conf
             exec nginx -g 'daemon off;'" >/dev/null
    }
    docker run -d --name smoke-web --network smoke -p 18080:80 -v "${RUNNER_TEMP:-/tmp}:/srv:ro" "$image" >/dev/null
    status / 200
    status /odjezdy/x 200
    curl -s http://localhost:18080/soukromi | grep -q '<h1>Ochrana soukromí</h1>'
    curl -s http://localhost:18080/privacy | grep -q '<h1>Privacy</h1>'
    status /api/v1/status 502
    api smoke-api api
    status /api/v1/status 200
    docker rm -f smoke-api >/dev/null
    api smoke-other other # takes the old address
    api smoke-api api
    docker rm -f smoke-other >/dev/null
    status /api/v1/status 200
    # The log tells who asked for which part, and nothing of what they searched for or where they are.
    curl -s -o /dev/null -H 'CF-Connecting-IP: 192.0.2.7' -e 'http://localhost/secret' \
        'http://localhost:18080/api/v1/stop-places/secret/departures?near=secret'
    curl -s -o /dev/null 'http://localhost:18080/odjezdy/secret?q=secret'
    log=$(docker exec smoke-web cat /var/log/obehy/access.log)
    grep -E '^192\.0\.2\.7 .* GET /api/v1/stop-places 200 ' <<<"$log"
    grep -E ' GET /odjezdy 200 ' <<<"$log"
    if { echo "$log"; docker logs smoke-web 2>&1; } | grep secret; then
        echo "the logs hold what was asked"
        exit 1
    fi
    ;;
esac
