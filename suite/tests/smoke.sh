#!/usr/bin/env bash
# Disposable runners only. Uses loopback ports 3000, 8200, 8080, 8899, 1445 and 8443.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
instance=$(mktemp -d)
other_instance=$(mktemp -d)
project="smoke-${GITHUB_RUN_ID:-$$}"
vault_project="vault-$(openssl rand -hex 6)"
mkdir "$instance/files"
openssl rand -hex 16 > "$instance/copyparty-password"
printf 'suite-only-content-%s\n' "$$" > "$instance/files/sample.txt"
cleanup() {
    HOMELAB_INSTANCE_DIR="$instance" HOMELAB_UID="$(id -u)" HOMELAB_GID="$(id -g)" \
        docker compose --env-file /dev/null -f compose.yaml -p "homelab-$project" \
            --profile optional --profile smb down --remove-orphans >/dev/null
    docker volume rm "homelab-$project-instance-owner" >/dev/null 2>&1 || true
    HOMELAB_INSTANCE_DIR="$other_instance" HOMELAB_UID="$(id -u)" HOMELAB_GID="$(id -g)" \
        docker compose --env-file /dev/null -f compose.yaml -p "homelab-$vault_project" \
            --profile vaultwarden --profile gateway down --remove-orphans >/dev/null
    docker volume rm "homelab-$vault_project-instance-owner" >/dev/null 2>&1 || true
    rm -rf -- "$instance" "$other_instance"
}
trap cleanup EXIT
args=(--instance "$instance" --project "$project")
./homelab validate "${args[@]}"
./homelab plan "${args[@]}"
./homelab apply "${args[@]}"
./homelab apply "${args[@]}"
for action in apply status stop; do
    if unexpected_result=$(./homelab "$action" --instance "$other_instance" --project "$project" homepage 2>&1); then
        echo "Project accepted a different instance for $action" >&2
        exit 1
    fi
    grep -Fq 'project is not bound to this instance directory' <<< "$unexpected_result"
done
copyparty_request() {
    curl --noproxy '*' -sS --max-time 2 --netrc-file <(
        printf 'machine 127.0.0.1 login operator password %s\n' "$(cat "$instance/copyparty-password")"
    ) "$@"
}
starter_usable() {
    curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:3000/ -o /dev/null &&
        copyparty_request --fail http://127.0.0.1:8200/sample.txt | cmp -s "$instance/files/sample.txt" -
}
ready=false
for _ in {1..60}; do
    if starter_usable; then
        ready=true
        break
    fi
    sleep 2
done
if [ "$ready" != true ]; then
    ./homelab status "${args[@]}"
    exit 1
fi
status=$(curl --noproxy '*' -sS --max-time 3 -o "$instance/anonymous" -w '%{http_code}' \
    http://127.0.0.1:8200/sample.txt)
case "$status" in 401|403|404) ;; *) echo "Anonymous request returned $status" >&2; exit 1 ;; esac
if grep -Fq "$(cat "$instance/files/sample.txt")" "$instance/anonymous"; then
    echo 'Anonymous response included private file content.' >&2
    exit 1
fi
./homelab status "${args[@]}"

# A requested directory swap must leave both files and the running share alone.
alternate="$instance/storage/files/alternate"
mkdir -p "$alternate"
printf 'alternate-only-content-%s\n' "$$" > "$alternate/alternate-only.txt"
config="$instance/private.toml"
private_args=(--instance "$instance" --private-config)
printf 'project="%s"\nservices=["homepage","copyparty"]\nstorage.files="alternate"\n' "$project" > "$config"
if rejection=$(./homelab apply "${private_args[@]}" 2>&1); then
    echo 'Apply accepted a different Copyparty storage directory.' >&2
    exit 1
fi
grep -Fq 'storage change for copyparty at /w' <<< "$rejection"
starter_usable
status=$(copyparty_request -o /dev/null -w '%{http_code}' http://127.0.0.1:8200/alternate-only.txt)
case "$status" in 403|404) ;; *) echo "Alternate file request returned $status" >&2; exit 1 ;; esac
test -r "$instance/files/sample.txt"
test -r "$alternate/alternate-only.txt"
printf 'project="%s"\nservices=["homepage","copyparty"]\n' "$project" > "$config"
./homelab apply "${private_args[@]}"
starter_usable

# The optional apps must not exist after applying the starter defaults.
for service in qbittorrent libretv immich smb vaultwarden gateway; do
    service_status=$(./homelab status "${args[@]}" "$service")
    if grep -Fq "homelab-$project-$service-" <<< "$service_status"; then
        echo "Optional service started by default: $service" >&2
        exit 1
    fi
done
mkdir "$instance/qbittorrent-config" "$instance/downloads"
openssl rand -hex 16 > "$instance/libretv-password"
./homelab apply "${args[@]}" qbittorrent libretv
optional_ready=false
for _ in {1..60}; do
    if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8080/ -o /dev/null &&
       curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8899/api/status |
         python3 -c 'import json,sys; assert json.load(sys.stdin)["passwordRequired"] is True'; then
        optional_ready=true
        break
    fi
    sleep 2
done
if [ "$optional_ready" != true ]; then
    ./homelab status "${args[@]}" qbittorrent libretv
    exit 1
fi
status=$(curl --noproxy '*' -sS --max-time 3 -o /dev/null -w '%{http_code}' \
    http://127.0.0.1:8080/api/v2/torrents/info)
case "$status" in 401|403) ;; *) echo "Anonymous qBittorrent API returned $status" >&2; exit 1 ;; esac

# No source URLs: this normal search request must be denied before any upstream work.
status=$(curl --noproxy '*' -sS --max-time 3 -o /dev/null -w '%{http_code}' \
    -H 'Content-Type: application/json' --data '{"wd":"smoke","sources":[]}' \
    http://127.0.0.1:8899/api/search)
if [ "$status" != 401 ]; then
    echo "Anonymous LibreTV API returned $status" >&2
    exit 1
fi
python3 -c 'import json,sys; json.dump({"password": sys.stdin.read().strip()}, sys.stdout)' \
    < "$instance/libretv-password" |
    curl --noproxy '*' -fsS --max-time 3 -H 'Content-Type: application/json' \
        --data-binary @- --cookie-jar "$instance/libretv-cookies" http://127.0.0.1:8899/api/auth -o /dev/null
curl --noproxy '*' -fsS --max-time 3 --cookie "$instance/libretv-cookies" \
    http://127.0.0.1:8899/api/status |
    python3 -c 'import json,sys; assert json.load(sys.stdin)["verified"] is True'

# Use the pinned image's own SMB client so the runner needs no Samba installation.
mkdir "$instance/smb-share"
ln -s /etc/samba/smb.conf "$instance/smb-share/outside"
openssl rand -hex 16 > "$instance/smb-password"
./homelab apply "${args[@]}" smb
./homelab apply "${args[@]}" smb
smb_id=$(docker ps -q --filter "label=com.docker.compose.project=homelab-$project" \
    --filter "label=com.docker.compose.service=smb")
test "$(docker port "$smb_id" 445/tcp)" = '127.0.0.1:1445'
test "$(docker inspect -f '{{.State.Health.Status}}' "$smb_id")" = healthy
smb_client=(docker exec -e PASSWD_FILE=/run/smb-password "$smb_id" smbclient //127.0.0.1/share
    --client-protection=encrypt -U homelab)
"${smb_client[@]}" -c 'mkdir proof'
test -d "$instance/smb-share/proof"
if docker exec "$smb_id" smbclient //127.0.0.1/share -N -U '%' -c ls ||
    "${smb_client[@]}" -c 'get outside /dev/null'; then
    echo "SMB allowed anonymous access or followed a link outside the share." >&2
    exit 1
fi

# Only this disposable project has a new qBittorrent account. Keep its temporary login off argv and logs.
qb_id=$(docker ps -q --filter "label=com.docker.compose.project=homelab-$project" \
    --filter "label=com.docker.compose.service=qbittorrent")
test -n "$qb_id"
openssl rand -hex 24 > "$instance/qbittorrent-password"
docker logs "$qb_id" 2>&1 | sed -n 's/.*temporary password is provided for this session: //p' | tail -n 1 |
    ./homelab credentials "${args[@]}" --sync --qbittorrent-current-stdin qbittorrent

logins=(copyparty libretv smb qbittorrent)
./homelab credentials "${args[@]}" --check "${logins[@]}"
service_starts() {
    docker ps -q --filter "label=com.docker.compose.project=homelab-$project" |
        xargs docker inspect --format '{{.Name}} {{.State.StartedAt}}' | sort
}
before=$(service_starts)
for service in copyparty libretv smb; do
    openssl rand -hex 24 > "$instance/new"
    mv "$instance/new" "$instance/$service-password"
done
rc=0
./homelab credentials "${args[@]}" --check "${logins[@]}" || rc=$?
test "$rc" = 1
test "$(service_starts)" = "$before"
./homelab credentials "${args[@]}" --sync "${logins[@]}"
after=$(service_starts)
test "$(grep -E -- '-(homepage|qbittorrent)-1 ' <<< "$before")" = \
     "$(grep -E -- '-(homepage|qbittorrent)-1 ' <<< "$after")"
./homelab credentials "${args[@]}" --sync "${logins[@]}"
test "$(service_starts)" = "$after"

./homelab stop "${args[@]}" qbittorrent libretv smb
for service in qbittorrent libretv smb; do
    running=$(docker ps -q --filter "label=com.docker.compose.project=homelab-$project" \
        --filter "label=com.docker.compose.service=$service")
    if [ -n "$running" ]; then
        echo "Optional service still running after stop: $service" >&2
        exit 1
    fi
done
starter_usable

# The setup shortcut must yield a separate HTTPS-only vault with registration off.
./homelab template --instance "$other_instance" --project "$vault_project" vaultwarden
./homelab onboard --instance "$other_instance" <<< y
vault_args=(--instance "$other_instance" --private-config)
./homelab apply "${vault_args[@]}"
vault_url=https://localhost:8443
vault_curl=(curl --noproxy '*' -4 -fsS --max-time 5 --cacert "$other_instance/tls/server.crt")
"${vault_curl[@]}" --retry 15 --retry-all-errors --retry-delay 2 "$vault_url/alive" -o /dev/null
"${vault_curl[@]}" "$vault_url/api/config" | python3 -c '
import json, sys
config = json.load(sys.stdin)
assert config["settings"]["disableUserRegistration"] is True
assert config["environment"]["vault"] == sys.argv[1]
' "$vault_url"
vault_id=$(docker ps -q --filter "label=com.docker.compose.project=homelab-$vault_project" \
    --filter "label=com.docker.compose.service=vaultwarden")
test "$(docker inspect -f '{{.State.Health.Status}}' "$vault_id")" = healthy
test -z "$(docker port "$vault_id")"
./homelab stop "${vault_args[@]}"
