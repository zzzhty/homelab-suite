# Homelab Suite roadmap

The [operator guide](suite/README.md) describes the current supported workflow.
The baseline provides guided setup, offline effective plans, storage and project
ownership guards, private apply history, and recovery instructions.
The [SMB share](suite/README.md#smb-file-sharing) and
[Vaultwarden with Caddy](suite/README.md#vaultwarden-and-the-tls-gateway)
are opt-in and publish only on loopback. The three
[container CI jobs](.github/workflows/homelab-starter.yml) exercise startup,
repeat apply, storage refusal, SMB access controls, vault discovery and the
synthetic Immich restore.

## Verification and release

- Keep the unit tests, container jobs and redacted source secret scan passing.
- Before a release, document incompatible changes and operator recovery steps.
  Never use an older unguarded CLI to bypass a refusal.
- Production deployment and live upgrades require separate acceptance.

## Next · Private HTTPS access

- Extend the [gateway](suite/components/gateway/Caddyfile) with explicit
  private listen addresses, allowed peers and TLS material supplied outside
  Git. Keep loopback defaults, service authentication and vault isolation.
- Start with one HTTPS route. Test authorized and rejected clients, forged
  forwarding headers, invalid certificates and rollback. Verify vault discovery,
  login, sync and attachment downloads from each supported origin.
- Expand to the other web applications only after those checks pass. Keep
  monitoring read-only. Treat any passwordless policy as a separate opt-in
  feature with account-level tests.

**Acceptance:** A disposable network test proves denied clients cannot reach
a backend, old defaults remain local and a failed change leaves a working
recovery path. Verify real private-network clients separately before deployment.

## Next application work

| Area | Deliverable | Acceptance |
| --- | --- | --- |
| Homepage and LibreTV | Derive links from selected endpoints and allow instance-owned source lists | Custom ports resolve correctly. No real URLs or credentials appear in public fixtures or plan output. |
| Copyparty | Explicit account and share permissions | A restricted account cannot read another share, credential files or database dumps. |
| qBittorrent | Optional watch directory and explicit peer bindings | Web UI stays private. Verify both TCP and UDP, including the disabled default. |
| Credentials | Document credential sources and controlled rotation per application | Test rotation failure and recovery without exposing secrets. Keep database password changes separate from account resets. |

## Before supporting production upgrades

Pair an Immich database dump with media from the same recovery point.
Extend the [restore exercise](suite/tests/immich-restore.sh) to verify original
files, albums and account access after a supported version change. Document
vault recovery including the separately held TLS and instance settings.
Demonstrate a failed upgrade and recovery in isolation before offering it
to existing installations.

## Development and release checks

- Develop on focused branches from `main`. Keep the template, wizard, parser
  and [example](suite/private.example.toml) consistent whenever a field changes.
- Use synthetic inputs and disposable projects. Run
  `python3 -B -m unittest discover -s suite/tests` locally and the
  [container checks](.github/workflows/homelab-starter.yml) on disposable runners.
- Review the public tree for credentials and personal identifiers. Publish
  release notes covering compatibility, recovery and any operator action.
  Production deployment remains a separate decision.
