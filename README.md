# Homelab Suite

Run selected services on a single Linux host with Docker Compose. Keep the
instance, credentials and data outside the source tree.

See the [development roadmap](ROADMAP.md) for planned changes and acceptance criteria.

## First run

Use Python 3.11+ as a non-root user on Linux. From the repository root:

```sh
./suite/homelab onboard
```

Accept the defaults to prepare Homepage and Copyparty in a new private
directory. The wizard previews its choices before writing, generates
password files locally and prints a `plan` command. It never starts Docker.

- Choose [`smb`](suite/README.md#smb-file-sharing) for a private SMB3 share
  on `127.0.0.1:1445`. It has its own directory and password.
- Choose [`vaultwarden`](suite/README.md#vaultwarden-and-the-tls-gateway) in a
  separate instance. The wizard includes Caddy at `https://localhost:8443`
  and uses OpenSSL to generate a temporary test certificate.

Prefer editing a template? Choose an unused path outside Git, edit the
generated TOML and run setup to prepare only the selected resources.

```sh
instance="$HOME/homelab-media"
./suite/homelab template --instance "$instance" --project media homepage copyparty libretv
# Edit "$instance/private.toml" before continuing.
./suite/homelab onboard --instance "$instance"
./suite/homelab plan --instance "$instance" --private-config
```

- [Guided setup](suite/README.md#guided-setup) covers choices, cancellation and recovery.
- [Private configuration](suite/README.md#private-configuration) describes ports and storage.
- [Credential sync](suite/README.md#credential-sync) checks running Copyparty, LibreTV,
  SMB and qBittorrent logins and applies password changes on request.
- [Optional apps](suite/README.md#optional-apps) also covers qBittorrent, LibreTV and Immich.

Once the instance is running, check its logins from the repository root.
Keep each password in its own private instance file. Replace `--check` with
`--sync` only when you intend to update mismatched logins.

```sh
./suite/homelab credentials --instance "$HOME/homelab-media" --private-config --check
```

## Preview a disposable instance

Use Python 3.11+, Docker Compose and OpenSSL as a non-root user. From the
repository root, run the following in a shell. No containers are started.

```sh
umask 077
instance=$(mktemp -d)
mkdir "$instance/files"
install -m 600 suite/private.example.toml "$instance/private.toml"
openssl rand -hex 16 > "$instance/copyparty-password"
./suite/homelab plan --instance "$instance" --private-config
```

Review the selected services, published ports and storage mounts in the offline
plan before using `apply`. The plan compares settings with the last successful
local apply, not with live containers. Bind sources are relative paths; the
plan omits credentials and TLS mounts. Use a durable private instance for a
real deployment; keep its original path and project. See
[apply recovery](suite/README.md#recover-from-an-apply-refusal-or-failure)
if storage changes, apply fails, or local history is missing.

## Tests

Run `python3 -B -m unittest discover -s suite/tests` with Docker Compose
installed; no Docker daemon is needed. See [container checks](suite/README.md#verify)
for the disposable runners, including the GitHub-hosted requirement for
Immich restore. Current acceptance status is in the [roadmap](ROADMAP.md#verification-and-release).
