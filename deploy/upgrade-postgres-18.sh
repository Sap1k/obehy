#!/usr/bin/env bash
# One-off: moves the `db` service from PostgreSQL 17 to 18, in place, without a second copy of the
# data (pg_upgrade --link).
#
# Copy the new compose.yaml over the old one first, leave the containers running, and run this next
# to it. Everything is down meanwhile; most of that time goes to rebuilding the text indexes, as
# the new image sorts text by newer rules.
#
# Until pg_upgrade --check has passed, any failure puts the files back and starts the old
# containers again. After that there is no way back to 17: if it fails then, the database has to
# start empty (the timetable loads again from the release; the realtime history is lost).
set -euo pipefail

say() { printf '\n== %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

target=/var/lib/postgresql
tool=obehy-pg-upgrade
base=$(docker compose config --images db)
[[ $base == postgis/postgis:18-* ]] || die "compose.yaml here still runs $base, not PostgreSQL 18"

say "Checking"
old=$(docker compose ps -q db)
[ -n "$old" ] || die "the db container must be running"
volume=$(docker inspect "$old" --format \
    '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}')
[ -n "$volume" ] || die "db is not a PostgreSQL 17 container with its volume at $target/data"
docker compose config | grep -qE "^ +name: \"?$volume\"?$" ||
    die "compose.yaml does not use the volume $volume"

user=$(docker exec "$old" printenv POSTGRES_USER)
sql() { docker exec "$old" psql -XAtq -v ON_ERROR_STOP=1 -U "$user" -d "${2:-postgres}" -c "$1"; }
[ "$(sql "SELECT current_setting('server_version_num')::int / 10000")" = 17 ] || die "the database is not PostgreSQL 17"
[ "$(sql "SELECT oid FROM pg_roles WHERE rolname = current_user")" = 10 ] || die "$user did not create this database cluster"
[ "$(sql "SELECT count(*) FROM pg_tablespace")" = 2 ] || die "extra tablespaces are not supported"
encoding=$(sql "SELECT pg_encoding_to_char(encoding) FROM pg_database WHERE datname = 'template0'")
collate=$(sql "SELECT datcollate FROM pg_database WHERE datname = 'template0'")
ctype=$(sql "SELECT datctype FROM pg_database WHERE datname = 'template0'")
checksums=--no-data-checksums
[ "$(sql "SHOW data_checksums")" = off ] || checksums=--data-checksums
databases=$(sql "SELECT datname FROM pg_database WHERE datallowconn ORDER BY 1")

# Indexes that depend on the C library's text order.
text_indexes="FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind = 'i' AND n.nspname NOT IN ('pg_catalog', 'pg_toast', 'information_schema')
      AND EXISTS (SELECT 1 FROM unnest(i.indcollation) k JOIN pg_collation l ON l.oid = k
                  WHERE l.collprovider IN ('d', 'c') AND l.collname NOT IN ('C', 'POSIX'))"
largest=0
for db in $databases; do
    read -r count total top < <(sql "SELECT count(*), coalesce(sum(pg_relation_size(c.oid)) / 1048576, 0)::bigint,
        coalesce(max(pg_relation_size(c.oid)) / 1048576, 0)::bigint $text_indexes" "$db" | tr '|' ' ')
    echo "$db: $(sql "SELECT pg_size_pretty(pg_database_size('$db'))"), $count text indexes to rebuild ($total MB, largest $top MB)"
    [ "$top" -le "$largest" ] || largest=$top
done
free=$(docker exec "$old" df -Pm "$target/data" | awk 'NR == 2 { print $4 }')
# A rebuild needs room for the new index and for sorting it; the tools' image takes the rest.
needed=$((largest * 2 + 2048))
echo "Free: $free MB, needed: $needed MB"
[ "$free" -ge "$needed" ] || die "not enough free space"
settings=$(sql "SELECT string_agg(name || ' = ' || setting, ', ') FROM pg_file_settings WHERE sourcefile LIKE '%auto.conf'")
[ -z "$settings" ] || echo "Set with ALTER SYSTEM, will NOT be carried over: $settings"

# The vehicle registry is the one thing that neither a release nor time brings back.
for db in $databases; do
    size=$(sql "SELECT coalesce(ceil(sum(pg_total_relation_size(c.oid)) / 1048576), 0)::bigint FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'ref' AND c.relkind = 'r'" "$db")
    [ "$size" -gt 0 ] || continue
    if [ $((free - needed)) -gt "$size" ]; then
        docker exec "$old" pg_dump -U "$user" -d "$db" -n ref -Fc >"ref-$db-17.dump"
        echo "Saved the vehicle registry (schema ref, $size MB) to ref-$db-17.dump"
    else
        echo "NOT saved: the vehicle registry (schema ref of $db, $size MB) does not fit"
    fi
done

say "Downloading the images compose.yaml names"
# The services start with them afterwards; the old ones do not fit the new compose.yaml.
docker compose pull --quiet

say "Building the upgrade image"
docker build -t "$tool" - <<EOF
FROM $base
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-17 postgresql-17-postgis-3
EOF

echo
read -rp "Everything stops now, and there is no full backup. Type 'upgrade' to go on: " answer
[ "$answer" = upgrade ] || die "nothing was changed"

running=$(docker compose ps -q; docker compose ps -q --orphans=true 2>/dev/null || true)
running=$(echo "$running" | sort -u)
in_volume() { docker run --rm -i --user postgres --network none --shm-size 256m -v "$volume:$target" --entrypoint bash "$tool" -euo pipefail -s -- "$@"; }

put_back() {
    trap - EXIT
    say "Putting PostgreSQL 17 back"
    in_volume <<'EOF'
cd /var/lib/postgresql
rm -rf 18
if [ -d 17/docker ]; then
    find 17/docker -mindepth 1 -maxdepth 1 -exec mv -t . {} +
    rmdir 17/docker 17
fi
EOF
    docker start $running >/dev/null
    die "not upgraded; the old containers run again. Keep the old compose.yaml until this works"
}

say "Stopping"
trap put_back EXIT
# The database last, with time to write everything out.
others=$(echo "$running" | grep -v "^$old" || true)
[ -z "$others" ] || docker stop $others >/dev/null
docker stop -t 600 "$old" >/dev/null

say "Preparing PostgreSQL 18"
echo "Warnings about a collation version mismatch are expected: the text indexes are rebuilt below."
in_volume "$user" "$encoding" "$collate" "$ctype" "$checksums" <<'EOF'
cd /var/lib/postgresql
[ "$(cat PG_VERSION)" = 17 ]
mkdir -p 17/docker
chmod 700 17 17/docker
find . -mindepth 1 -maxdepth 1 ! -name 17 -exec mv -t 17/docker {} +
/usr/lib/postgresql/17/bin/pg_controldata 17/docker | grep -E 'cluster state: +shut down$'
/usr/lib/postgresql/18/bin/initdb -D 18/docker --username="$1" --encoding="$2" \
    --lc-collate="$3" --lc-ctype="$4" "$5" >/dev/null
cp 17/docker/pg_hba.conf 18/docker/
EOF

pg_upgrade() {
    in_volume "$user" "$@" <<'EOF'
user=$1
shift
cd /tmp
/usr/lib/postgresql/18/bin/pg_upgrade --link --jobs 2 --username "$user" \
    -b /usr/lib/postgresql/17/bin -B /usr/lib/postgresql/18/bin \
    -d /var/lib/postgresql/17/docker -D /var/lib/postgresql/18/docker \
    -o '-c max_locks_per_transaction=1024' -O '-c max_locks_per_transaction=1024' "$@" || {
    find /var/lib/postgresql/18/docker/pg_upgrade_output.d -name '*.txt' -o -name '*.log' | xargs -r tail -n 40
    exit 1
}
EOF
}
pg_upgrade --check

say "Upgrading"
trap - EXIT
pg_upgrade || die "pg_upgrade failed. Do not start anything; keep the output above"
docker compose up -d --wait db
new=$(docker compose ps -q db)
sql18() { docker exec -i "$new" psql -Xq -v ON_ERROR_STOP=1 -U "$user" -d "$1"; }
echo "SELECT version();" | sql18 postgres

# 18 has started on the shared files, so 17's directory is of no use any more. While it is there,
# every rebuilt index would keep its old copy on the disk.
docker exec -u postgres "$new" rm -rf "$target/17"

for db in $databases; do
    say "$db: extensions"
    sql18 "$db" <<'EOF'
SELECT 'SELECT postgis_extensions_upgrade()' FROM pg_extension WHERE extname = 'postgis' \gexec
SELECT format('ALTER EXTENSION %I UPDATE', name) FROM pg_available_extensions
    WHERE installed_version <> default_version AND name NOT LIKE 'postgis%' \gexec
EOF
    say "$db: text indexes"
    sql18 "$db" <<EOF
\\timing on
\\set ECHO queries
SELECT format('REINDEX INDEX %I.%I', n.nspname, c.relname) $text_indexes ORDER BY pg_relation_size(c.oid) \\gexec
EOF
    echo "ALTER DATABASE \"$db\" REFRESH COLLATION VERSION;" | sql18 "$db"
done

say "Statistics"
docker exec "$new" vacuumdb -U "$user" --all --analyze-in-stages --missing-stats-only

say "Starting everything"
docker compose up -d --remove-orphans
docker image rm "$tool" >/dev/null
docker compose ps
say "Done: PostgreSQL 18. The ref-*.dump files can go once everything looks right"
