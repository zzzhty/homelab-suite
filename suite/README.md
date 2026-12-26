# Homelab Suite starter

A single-host Docker Compose starter for a local Homepage and authenticated
Copyparty file access. This subtree is isolated from other checkouts and deploy
commands. It does not install services on the host, use sudo, or configure
remote access. Use a trusted Docker context targeting your local Linux host.

## Guided setup

Run these commands from this directory with Python 3.11 or newer as a
non-root user. Both setup commands work offline without the Docker daemon.

| Command | Result |
| --- | --- |
| `./homelab template` | Print a valid TOML example without writing files |
| `./homelab template --project files smb` | Print a template for an authenticated SMB share |
| `./homelab template --project vault vaultwarden` | Print a dedicated Vaultwarden and HTTPS gateway template |
| `./homelab template --instance "$HOME/my-lab"` | Write only a private configuration file |
| `./homelab onboard` | Choose a destination, project, apps, ports and storage interactively |
| `./homelab onboard --instance "$HOME/my-lab"` | Review an edited template or start the wizard at that location |

Choose an absolute path outside Git with an existing parent. Use a new
directory or an empty directory owned by you with mode 0700. The wizard
also accepts a directory containing only a private, valid `private.toml`.
It preserves that file, including comments. It refuses initialized instances.
Use a **new project name**. This tool cannot recover lost secrets or inspect
existing Docker projects.

Press Enter to accept each default. Enter service names separated by spaces
or commas. For a storage prompt, `-` uses the original directory. A name
selects a [role-specific directory](#storage). Review the summary and type
`y` to create the files. Enter at the final prompt cancels without changes.
Check port availability yourself before deploying.

Setup creates only the required directories and generates separate random
password files for Copyparty, SMB, LibreTV, qBittorrent and the Immich database
when selected. Files stay in the instance with mode 0600. The wizard never
prints their contents. qBittorrent starts with its own temporary login.
Use [credential sync](#credential-sync) to authorize its first password change.

For a dedicated vault, choose `vaultwarden` in the wizard or `template`.
Both write `services = ["vaultwarden", "gateway"]`. Keep both names if
editing the template by hand. Setup uses OpenSSL to generate a one-day
self-signed localhost certificate for testing.
It does not install a trust anchor, enable sign-ups or create an account.
Supply trusted TLS material for ongoing use.

After setup, run the printed plan command with Docker Compose installed.
For the default location:

```sh
./homelab plan --instance "$HOME/homelab-instance" --private-config
```

Only after reviewing the plan, replace `plan` with `apply` to start services.
Use `status` and `stop` with the same options. Keep your original instance
directory and credentials. Do not rerun setup to update a deployment.

## Try it on a test machine

Requirements: Linux, a non-root account, Python 3.11+, Docker Compose, a
trusted local Docker engine for `apply` and `status`, and OpenSSL for the
initial password. Run from this directory. Ports 3000 and 8200 must be free;
both are bound to loopback. Use [private configuration](#private-configuration)
to change them.

```sh
umask 077
instance=$(mktemp -d)
mkdir "$instance/files"
openssl rand -hex 16 > "$instance/copyparty-password"

./homelab validate --instance "$instance" --project demo
./homelab plan --instance "$instance" --project demo
./homelab apply --instance "$instance" --project demo
./homelab status --instance "$instance" --project demo
```

Open Homepage at `http://127.0.0.1:3000/` and Copyparty at
`http://127.0.0.1:8200/`. The Copyparty account is `operator`; read the
generated password from the instance file without pasting it into logs or Git.
The account can read and write the instance's `files/` directory. There is no
IP-based login, trusted identity header, public bind, or Docker socket mount.

`plan` renders and validates the Compose configuration without contacting the
Docker daemon. It shows the selected services (all four for `immich`), their
published host and container ports with protocol, and their persistent mounts.
For example, `Bind: storage/files/shared -> /w (rw)` shows a writable
Copyparty mount. Bind sources are relative to the instance, except for
`./components/` sources, which are relative to this suite. Named volumes use
the actual Docker volume name, not the Compose volume key. Mount targets are
inside the container; `ro` means read-only and `rw` means read-write.

The plan omits passwords, TLS mounts, absolute host paths and environment
variables. Argument errors show usage without echoing supplied values; use
`--help` to check the syntax. If Compose cannot render a plan, run `validate`
privately for more details. In either selection mode, `plan` compares the
selected services' ports and mounts with their last successful local apply.
It reports any pending attempt separately. With no successful history, the
baseline is unknown; this does not mean Docker is empty. `plan` never checks
live containers or port availability, claims a project, pulls images, or
writes to the instance.

`status` reports container state, not an application health verdict. To run
only the Homepage, add `homepage` after the options; its file-service link
is then just a link, not evidence that Copyparty is running. To stop both
services without removing data or supplying app passwords, use:

```sh
./homelab stop --instance "$instance" --project demo
```

### Project ownership

On the first claim, `apply` binds the project name to the instance's absolute
path on the selected Docker engine. The binding is an empty named Docker
volume (`homelab-<project>-instance-owner`) labeled with a hash of the path,
not its contents or credentials. Later `apply`, `status`, and `stop` reject a
different path. Once created, the marker stays after `stop` or a failed
Compose up. Keep the instance directory in place; do not prune the marker.

The CLI does not adopt projects with existing Compose resources but no marker.
To recover or retire one, verify its project and instance and follow its own
recovery procedure. Do not use raw Compose to bypass an `apply` refusal. For
a new isolated deployment, choose a new project name and instance directory;
free the loopback ports if needed.

### Recover from an apply refusal or failure

Keep one project per instance. `apply` compares the selected storage with
its successful baseline and checks the original ownership marker and Docker
storage. It also checks the exact names of the selected networks before
writing: an existing network must have the expected Compose project and
network labels. Ambiguous or conflicting matches block apply.

Changing a saved bind source, removing an override that selected a
nondefault directory, losing or replacing an identified named volume, or
renaming the project in place can block apply. Port-only changes show a diff
and can proceed if these checks pass. Services you did not select are not
reconciled, and their saved settings are retained.

1. Keep the original instance path, project suffix, checkout location and
   trusted local Docker context. Run `plan` with the proposed settings to
   compare them with the last successful apply. If the settings would switch
   storage, restore the original directory selection rather than creating a
   missing default directory or moving the data.
2. `apply` writes private history to `.homelab/homelab-<project>.json` inside
   the instance, before claiming or changing any Docker resources. A Docker
   write command retains the instance lock while it is running, even if
   the launcher exits. A failed Compose run keeps the previous success and
   the pending selection. If the marker and partial resources still match,
   retry with the same pending selection, ports and mounts. If the initial
   claim was interrupted before confirmation, retry the same settings on
   the original engine. The CLI requires an empty Compose project. If a
   marker exists, it must match the instance. Unsupported history schemas
   are rejected without modification.
   Consult the private record if you need to recover the settings; do not
   edit or remove the record or marker to clear a refusal.

   If `apply` reports that history was replaced but could not be synced, the
   new record may already be visible but is not confirmed durable. Check
   instance storage before retrying. A failed apply does not roll back
   containers; inspect status and application logs privately because raw
   Compose apply diagnostics are suppressed.
3. If TOML, history or application credentials are damaged, use the original
   instance path and project suffix for `status` or `stop`, adding the desired
   service names as needed:

   ```sh
   ./homelab status --instance "$instance" --project demo
   ./homelab stop --instance "$instance" --project demo copyparty
   ```

   Restore configuration and data only from a verified recovery source. For
   a missing marker outside the initial-claim retry above, missing volume,
   conflicting owner or ambiguous inventory, stop and investigate on the
   original engine. Preserve the instance, evidence and named volumes; do not
   prune them or run an older CLI to bypass the check.

An existing project without valid local apply history is not adopted, even
if the ownership marker matches. Preserve the original project and recover
its state separately; do not initialize a new history over existing data.

The guard checks mount paths, access modes and Docker metadata. It does not
verify file contents, prove continuity of a bind directory replaced at the
same path, or distinguish volumes if their checked Docker metadata is
identical. Avoid concurrent raw Docker changes. Keep separate backups; there
is no automatic backup or rollback. Never reuse test credentials in a real
deployment.

## Private configuration

With Python 3.11 or later, keep a reusable selection in the existing private
instance directory. For the test instance above, create a new file named
`private.toml` with mode 0600. Do not overwrite an existing deployment's file.

```toml
project = "demo"
services = ["homepage", "copyparty"]
```

```sh
./homelab validate --instance "$instance" --private-config
./homelab plan --instance "$instance" --private-config
```

Use the same options for `apply`, `status` and `stop`. Inspect the plan before
applying. Selecting `immich` includes its dependencies. Removing a name from
this file does not stop that service.
Keep the vault in a dedicated instance as described below.

See [private.example.toml](private.example.toml) for a complete file.
`project` and a nonempty list of unique `services` are required. Other than
the two optional tables below, unknown keys are rejected. The file must be
owned by the caller, at most 16 KiB, and cannot be a symlink. Do not include
passwords, TLS keys, arbitrary paths, environment variables or shell commands.

<a id="web-ports"></a>

### Service ports

The optional `[ports]` table assigns unique host ports from 1024 to 65535.
The defaults are homepage 3000, copyparty 8200, qbittorrent 8080, libretv
8899, immich 2283, smb 1445 and gateway 8443. Configure selected services only. All
bindings stay on 127.0.0.1. The qBittorrent Web UI uses the same port
inside and outside the container for Host validation. Other internal
service ports are unchanged. The CLI does not check for occupied ports.

If you use a **custom qBittorrent port**, earlier versions used 8080 inside
the container even with a custom host port. Finish any pending apply using
the original version first. Review the port change with `plan`, then run
`apply` with the same instance, project and storage before checking logins.
Keep Host validation enabled. The default port 8080 needs no migration.

Homepage's allowed host and Copyparty link follow the configured ports.
Vaultwarden has no published backend port. To change its HTTPS origin, select
both `vaultwarden` and `gateway` and set `ports.gateway`. Update clients to
use the new localhost URL. No private network or passwordless access is enabled.

### Storage

Use the optional `[storage]` table for a fresh instance. Names must start with
a lowercase letter or digit and contain only lowercase letters, digits,
underscores or hyphens (48 characters maximum).

| Key | Default inside the instance | With a configured name |
| --- | --- | --- |
| `files` | `files` | `storage/files/<name>` |
| `smb_share` | `smb-share` | `storage/smb_share/<name>` |
| `downloads` | `downloads` | `storage/downloads/<name>` |
| `qbittorrent_config` | `qbittorrent-config` | `storage/qbittorrent_config/<name>` |

For example, for `files = "shared"`, run `mkdir -p "$instance/storage/files/shared"`
under `umask 077`. Prepare every directory as the instance owner (0700).
Symlinks are rejected. Credentials, TLS files, vault storage and Immich volumes
retain their original locations. Run `plan` to preview a storage edit.
Removing a name proposes the default directory; it does not move data.
`apply` refuses an edit that would switch a previously applied mount.
See [apply recovery](#recover-from-an-apply-refusal-or-failure) before retrying.

Use `--private-config` to read the project, services and overrides from
`private.toml`, or use `--project` with optional service arguments. Explicit
`--project` ignores the file and uses default ports and storage for `plan` and
`apply`; it does not bypass the guard. If the file becomes unreadable, use the
original instance path and `--project demo homepage` to check or stop just
Homepage. The project suffix appears in Docker resource names and plan
output; choose a non-identifying one.

## Credential sync

Keep one private file per login in the instance directory. The files hold the
passwords you want the services to accept. Never put passwords in
`private.toml`, shell arguments, shared storage or Git. Each file must be
owned by you, mode 0600, with a single 24–64 character alphanumeric password
and an optional final newline. Use a different random value for each service.

| Service | Instance file | What `--sync` changes on a mismatch |
| --- | --- | --- |
| Copyparty | `copyparty-password` | Recreates the container with the new `operator` login |
| SMB | `smb-password` | Recreates the container with the new `homelab` login for `share` |
| LibreTV | `libretv-password` | Recreates the container with the new access password |
| qBittorrent | `qbittorrent-password` | Changes the `admin` Web UI password through the authenticated API |

The command leaves host Samba, Homepage, Vaultwarden accounts and TLS
material alone. Immich account recovery and database rotation are separate.
Keep the existing `immich-db-password` for an initialized database.

### Check and update logins

Use a trusted local Docker engine on a Unix socket and the original instance.
The services must already be running after a successful apply. The command
checks project ownership, history, mounts, image references and loopback
ports. It refuses pending deployments and never starts a stopped service.

```sh
instance="$HOME/homelab-media"
./homelab credentials --instance "$instance" --private-config --check
```

The default is `--check`. It attempts real logins without changing configuration,
passwords or containers. A login may create a session or count toward an
application's failed-login limit. Avoid repeated polling. Exit status 0 means
all checked logins matched, 1 means a confirmed mismatch, and 2 means the
operation was refused or could not be confirmed. A network failure, rate
limit or blocked login never authorizes a password change.

With `--private-config`, omit service names to check all supported logins in
the template, or name a subset to check or update only those services.
With `--project`, list the services explicitly if using anything beyond
the defaults. The default pair includes only one managed login, Copyparty.

To rotate a password, keep the current value in secure recovery storage.
Replace the corresponding private file with a newly generated value using
a private editor or password manager. Finish editing before running the
command. The following example updates only Copyparty in the media instance.

```sh
./homelab credentials --instance "$instance" --private-config --sync copyparty
```

Sync checks the selected services before writing, skips matches and verifies
changed logins. If the targets change during authorization, check them again
before retrying. Recreating a service interrupts its connections. Changing a
file on disk alone may leave the running login unchanged. Ordinary `apply`
can pick up a new file or environment value when it creates a container,
so keep the files current. Use `credentials` to verify the running result.

### qBittorrent authorization

For a new installation, retrieve the temporary `admin` password privately
from this instance's qBittorrent startup log. For an existing installation
use the current `admin` password. If the instance predates the generated
`qbittorrent-password`, prepare that private target file first. For example,
in a private instance that has no such file yet, use
`(umask 077; set -C; openssl rand -hex 24 > "$instance/qbittorrent-password")`.
Ordinary `apply` does not use it or reset the account.

```sh
./homelab credentials --instance "$instance" --private-config --sync qbittorrent
```

The hidden prompt appears only on a mismatch. For unattended use, pipe the
current password from a trusted secret manager with
`--qbittorrent-current-stdin`. Supply one line without putting it on the
command line. The CLI never reads container logs, clears account settings
or writes a session file. If the username has changed or access is lost,
use qBittorrent's own recovery procedure.

### Recover a failed sync

Changes across services are not atomic. If qBittorrent needs an update, it
is authorized and verified before any containers are recreated. A later
failure can leave that change in effect. Keep both old and new passwords
available until verification succeeds.

- On an authorization error, check the account, port and service status.
  If an API update was interrupted, run `credentials --check` before retrying.
- A failed recreation or post-restart check leaves an incomplete apply.
  Run `plan` and follow [apply recovery](#recover-from-an-apply-refusal-or-failure).
  Retry the exact services listed by `Applying selected services`. With
  custom settings, temporarily limit the template to that selection and its
  corresponding port and storage entries. Restore the full template after
  recovery, then check the logins again.
- To revert a credential, restore its previous private value and sync that
  service again. qBittorrent requires the password that currently works.

## Verify

From this directory, run `python3 -B -m unittest discover -s tests`. These
tests use a fake Docker engine and real Compose for offline model checks.

The [container workflow](../.github/workflows/homelab-starter.yml) has three
container jobs plus a redacted secret scan of the committed public tree. Run container checks only on disposable runners:

- `starter`: `bash tests/smoke.sh` checks loopback access, authentication,
  selective credential sync, the storage guard, SMB share isolation and
  Vaultwarden HTTPS discovery.
  The SMB test uses the client included in the pinned server image.
- `immich`: `bash tests/immich-smoke.sh` checks startup and repeat apply.
- `immich-restore`: `bash tests/immich-restore.sh` requires a GitHub-hosted
  Actions runner and exercises a synthetic database and media restore.

Run `bash tests/secret-scan.sh` with Gitleaks on PATH to repeat the redacted scan
and its synthetic failure check. The scan requires a committed snapshot.

See the [roadmap](../ROADMAP.md#verification-and-release) for sign-off gates
and which results have been recorded.

## Optional apps

Omitting service names still selects only Homepage and Copyparty. The apps
below are deliberately omitted from the default Homepage links.

- **qBittorrent**: prepare private configuration and download directories, then
  explicitly select it. It exposes only the Web UI at `http://127.0.0.1:8080/`;
  incoming peer ports are not published. For initial sign-in, get the temporary
  `admin` password from this instance's container logs and use it with
  [credential sync](#qbittorrent-authorization). Do not share the logs or reuse
  an existing deployment's config.
  See the [image documentation](https://docs.linuxserver.io/images/docker-qbittorrent/#application-setup).
- **LibreTV**: put a newly generated password in the private instance directory.
  The app reads it from its container environment, which Docker administrators
  can inspect. It listens at `http://127.0.0.1:8899/` and includes no sources.

```sh
umask 077
mkdir "$instance/qbittorrent-config" "$instance/downloads"
openssl rand -hex 16 > "$instance/libretv-password"  # new instance only
./homelab plan --instance "$instance" --project demo qbittorrent libretv
./homelab apply --instance "$instance" --project demo qbittorrent libretv
./homelab status --instance "$instance" --project demo qbittorrent libretv
./homelab stop --instance "$instance" --project demo qbittorrent libretv
```

Select the optional apps explicitly for status and stop as well. Use a disposable
host for testing if the listed ports are already used. This does not migrate an
existing download queue, media sources, browser state, or home credentials.

### SMB file sharing

Choose `smb` alone or with other non-vault apps. The container serves one
read/write share named `share` on TCP `127.0.0.1:1445`. It requires encrypted
SMB3 and the account `homelab`. Anonymous access and following symlinks are
disabled. Host Samba accounts, ports and shares are left alone.

For a new instance, run these commands from the suite directory. Edit
`ports.smb` or `storage.smb_share` in the generated template before onboarding
if you need a different port or folder.

```sh
instance="$HOME/homelab-files"
./homelab template --instance "$instance" --project files smb
./homelab onboard --instance "$instance"
./homelab plan --instance "$instance" --private-config
```

After reviewing the plan, start the service and connect from the same host
with a recent Samba client. The CLI waits for the Samba daemon to respond.
Substitute your chosen port if you changed it.

```sh
./homelab apply --instance "$instance" --private-config
./homelab status --instance "$instance" --private-config
PASSWD_FILE="$instance/smb-password" smbclient //127.0.0.1/share \
  -p 1445 -U homelab --client-protection=encrypt
```

The default share is `$instance/smb-share` (0700), separate from Copyparty's
`files` directory. Only the shared directory is writable on the host. The
container maps the SMB account to your user and group IDs and reads
`$instance/smb-password` (0600) at startup. Keep it outside the share.

To add SMB to an existing non-vault instance, create the private directory
and password file before selecting `smb`. Generate a new password with
`openssl rand -hex 24` under `umask 077`. Never overwrite an existing
password. Review the plan before applying.
Use `./homelab stop --instance "$instance" --private-config` to stop all
services selected in the template. The shared files stay in place.

### Immich

Select `immich` to start a fresh photo library. Port 2283 must be free, and the
runner must meet [Immich's requirements](https://docs.immich.app/install/requirements/).
Use a durable, private instance directory, not a temporary directory, for
anything you intend to keep:

```sh
umask 077
openssl rand -hex 16 > "$instance/immich-db-password"  # once, new instance only
./homelab plan --instance "$instance" --project demo immich
./homelab apply --instance "$instance" --project demo immich
./homelab status --instance "$instance" --project demo immich
./homelab stop --instance "$instance" --project demo immich
```

Open `http://127.0.0.1:2283/` locally and complete the initial administrator
setup before making the service reachable by others. The generated file is
the database password, not the Web UI password. Docker administrators can
inspect the container environment. Keep the file with the instance; changing
it does not rotate credentials in an initialized database.

Only the server publishes a loopback port. PostgreSQL, Valkey and the
CPU machine-learning service use an unpublished network separate from the
other apps. `apply` waits for Immich and its dependencies; `status` shows
Compose state. The media and database are distinct project-owned Docker
volumes, alongside separate Valkey state and model cache. Both media and
database must be preserved for a library to be restorable; a healthy server
or a database dump alone does not prove original photos are present.
`stop` retains these volumes. Do not use volume pruning or `down --volumes`
on a deployment you intend to keep. This does not adopt, upgrade, migrate, or
back up an existing Immich library. The disposable CI smoke test verifies
startup and restart, not backup or restore.

The separate disposable CI restore test creates a synthetic photo and album at
the pinned version, freezes source application writes, and restores a paired
logical database dump and media archive into a different, fresh project. It
requires matching album membership, asset metadata and original SHA-256, then
removes only the restored original and checks that metadata remains usable
while the original returns HTTP 404. Putting the file back must restore the
same SHA-256. This is not a production backup command, an upgrade
test, or evidence that an existing library can be migrated.

### Vaultwarden and the TLS gateway

These components are opt-in and managed separately. The vault has a private
network and no published HTTP port. The Caddy example exposes only the vault
at `https://localhost:8443` on IPv4 loopback. It does not publish the other
applications. The instance directory must be outside Git and separate from
the source tree. Use a dedicated project and private instance for a vault.

The example below creates a new instance with a disposable certificate.
Applying both services waits for the backend health check. The first check
can take about a minute. The final request tests the HTTPS gateway.
For ongoing use, supply a trusted server certificate and private key for
localhost in `tls/server.crt` and `tls/server.key`. Keep the
signing authority, credentials, backup repository and recovery key separate.
Never put real instance files in a checkout.

```sh
instance="$HOME/homelab-vault"
./homelab template --instance "$instance" --project vault vaultwarden
./homelab onboard --instance "$instance"
./homelab plan --instance "$instance" --private-config
# Review the plan before continuing.
./homelab apply --instance "$instance" --private-config
./homelab status --instance "$instance" --private-config
curl --noproxy '*' -4 --cacert "$instance/tls/server.crt" --retry 8 --retry-all-errors \
  --fail https://localhost:8443/alive
```

A new vault is empty. Signup, invitations, admin access and mobile push
are disabled. Account enrollment requires a separate, controlled provisioning
step. No other service receives access to vault data. Use
`./homelab stop --instance "$instance" --private-config` to stop both services.
With explicit `--project` commands, `vaultwarden` still selects only the backend.
Name `vaultwarden gateway` together to manage the pair.
Keep the instance and its Docker ownership marker for subsequent use.

#### Vault data recovery

Use an initialized, private local Restic repository dedicated to one vault.
Use absolute paths for the repository and its owner-only password file.
Keep an offline copy of that password outside the vault. Never initialize
over an existing repository. Run from the suite directory as the data owner.

```bash
recovery=(--instance "$instance" --repository "$repository" --password-file "$password_file")
python3 -IB vault_backup.py backup "${recovery[@]}"
python3 -IB vault_backup.py verify "${recovery[@]}"
python3 -IB vault_backup.py restore "${recovery[@]}" --snapshot latest
```

The command copies committed SQLite state, attachments, Send files, the server
signing key and optional configuration. A concurrent database commit during
collection invalidates the attempt. Retry when idle. Verify performs a temporary
restore and checks the database and attachment references. Restore writes into
a new private directory under the instance and never replaces the live data.
Back up gateway certificates and deployment settings separately. Scheduling,
account recovery, rotation and a production cutover are operator decisions.
