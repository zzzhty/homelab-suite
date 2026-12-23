#!/usr/bin/env bash
# Disposable CI runner only: starts fresh synthetic containers on loopback 2283.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
instance=$(mktemp -d)
project="immich-smoke-${GITHUB_RUN_ID:-$$}"
compose=(docker compose --env-file /dev/null -f compose.yaml -p "homelab-$project" --profile immich)
cleanup() {
    HOMELAB_INSTANCE_DIR="$instance" HOMELAB_UID="$(id -u)" HOMELAB_GID="$(id -g)" \
        "${compose[@]}" down --volumes --remove-orphans >/dev/null
    docker volume rm "homelab-$project-instance-owner" >/dev/null 2>&1 || true
    rm -rf -- "$instance"
}
trap cleanup EXIT
args=(--instance "$instance" --project "$project")
openssl rand -hex 16 > "$instance/immich-db-password"
./homelab validate "${args[@]}" immich
./homelab plan "${args[@]}" immich
./homelab apply "${args[@]}" immich
curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:2283/api/server/ping |
    python3 -c 'import json,sys; assert json.load(sys.stdin)["res"] == "pong"'
for service in immich immich-database immich-redis immich-machine-learning; do
    id=$(docker ps -q --filter "label=com.docker.compose.project=homelab-$project" \
        --filter "label=com.docker.compose.service=$service")
    test -n "$id"
    if [ "$service" = immich ]; then
        test "$(docker port "$id" 2283/tcp)" = '127.0.0.1:2283'
    else
        test -z "$(docker port "$id")"
    fi
done
for volume in immich-media immich-database immich-redis immich-model-cache; do
    test "$(docker volume inspect --format '{{ index .Labels "com.docker.compose.project" }}' \
        "homelab-${project}_${volume}")" = "homelab-$project"
done
for service in homepage copyparty qbittorrent libretv; do
    test -z "$(docker ps -aq --filter "label=com.docker.compose.project=homelab-$project" \
        --filter "label=com.docker.compose.service=$service")"
done
./homelab stop "${args[@]}" immich
test -z "$(docker ps -q --filter "label=com.docker.compose.project=homelab-$project")"
# State and its owner survive stop; re-apply uses the same project.
./homelab apply "${args[@]}" immich
curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:2283/api/server/ping -o /dev/null
