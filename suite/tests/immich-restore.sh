#!/usr/bin/env bash
# Only run on a disposable Docker CI runner. All data is generated here.
set -euo pipefail
if [[ ${GITHUB_ACTIONS:-} != true || ${RUNNER_ENVIRONMENT:-} != github-hosted ]]; then
    echo 'This synthetic restore only runs on a GitHub-hosted Actions runner.' >&2
    exit 1
fi
unset DOCKER_HOST DOCKER_CONTEXT
umask 077
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
project="homelab-im-restore-$(openssl rand -hex 6)"
src="$project-src"
dst="$project-dst"
mkdir "$scratch/src" "$scratch/dst"
openssl rand -hex 16 > "$scratch/src/immich-db-password"
openssl rand -hex 16 > "$scratch/dst/immich-db-password"

compose() {
    local name=$1 side=$2
    shift 2
    HOMELAB_INSTANCE_DIR="$scratch/$side" HOMELAB_UID="$(id -u)" HOMELAB_GID="$(id -g)" \
        HOMELAB_IMMICH_DB_PASSWORD="$(cat "$scratch/$side/immich-db-password")" \
        docker compose --env-file /dev/null -f compose.yaml -p "$name" --profile immich "$@"
}

cleanup() {
    compose "$dst" dst down --volumes --remove-orphans >/dev/null || true
    compose "$src" src down --volumes --remove-orphans >/dev/null || true
    docker volume rm "$src-instance-owner" >/dev/null 2>&1 || true
    rm -rf -- "$scratch"
}
trap cleanup EXIT

./homelab apply --instance "$scratch/src" --project "${src#homelab-}" immich
python3 tests/immich-fixture.py seed "$scratch/receipt.json"

# Freeze application writers first, keep PostgreSQL online for a logical dump.
compose "$src" src stop immich
compose "$src" src exec -T immich-database \
    pg_dump --clean --if-exists --username=immich --dbname=immich > "$scratch/db.sql"
compose "$src" src run -T --rm --no-deps --entrypoint tar immich -C /data -cf - . > "$scratch/media.tar"
test -s "$scratch/db.sql"
test -s "$scratch/media.tar"

# The target's database and media are fresh, and its server has not started yet.
compose "$dst" dst up -d --wait --wait-timeout 120 immich-database
sed "s/SELECT pg_catalog.set_config('search_path', '', false);/SELECT pg_catalog.set_config('search_path', 'public, pg_catalog', true);/g" \
    "$scratch/db.sql" |
    compose "$dst" dst exec -T immich-database \
        psql --quiet --single-transaction --set ON_ERROR_STOP=on --username=immich --dbname=immich
compose "$dst" dst run -T --rm --no-deps --entrypoint tar immich -C /data -xf - < "$scratch/media.tar"
compose "$dst" dst up -d --wait --wait-timeout 180 immich
python3 tests/immich-fixture.py verify "$scratch/receipt.json"

target_id=$(compose "$dst" dst ps -q immich)
test -n "$target_id"
test "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$target_id")" = "$dst"
test "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$target_id")" = immich
test "$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}'     "$target_id")" = "${dst}_immich-media"
original=$(python3 tests/immich-fixture.py original-path "$scratch/receipt.json")
docker exec "$target_id" test -f "$original"
docker exec "$target_id" mv -- "$original" "$original.fixture-hidden"
docker exec "$target_id" test ! -e "$original"
python3 tests/immich-fixture.py missing "$scratch/receipt.json"
docker exec "$target_id" mv -- "$original.fixture-hidden" "$original"
python3 tests/immich-fixture.py verify "$scratch/receipt.json"
