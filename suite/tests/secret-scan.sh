#!/usr/bin/env bash
# Scan only the committed public tree; never scan the operator's instance.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir "$TMP/snapshot" "$TMP/negative"
git -C "$ROOT" archive HEAD | tar -xf - -C "$TMP/snapshot"
# Construct a synthetic token at runtime so the tracked test is not itself a leak.
token="ghp_$(printf 'aB3cD4eF5gH6iJ7kL8mN9oP0qR1sT2uV3wX4')"
printf 'github_token = "%s"\n' "$token" > "$TMP/negative/fixture.txt"
set +e
gitleaks dir "$TMP/negative" --redact=100 --no-banner --exit-code 23 > "$TMP/negative.log" 2>&1
result=$?
set -e
if [ "$result" -ne 23 ] || grep -Fq "$token" "$TMP/negative.log"; then
    echo "Secret scanner negative control failed or was not redacted" >&2
    exit 1
fi
gitleaks dir "$TMP/snapshot" --redact=100 --no-banner
