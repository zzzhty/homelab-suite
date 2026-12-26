#!/bin/sh
set -eu
umask 077

# Match the instance owner without changing permissions on the host share.
if ! id homelab >/dev/null 2>&1; then
    group=$(getent group "$2" | cut -d: -f1)
    if [ -z "$group" ]; then
        group=homelab
        addgroup -g "$2" "$group"
    fi
    adduser -D -H -u "$1" -G "$group" -s /sbin/nologin homelab
fi
mkdir -p /var/lib/samba/private /run/samba

password=$(cat /run/smb-password)
case "$password" in
    ''|*[!a-zA-Z0-9]*) echo 'Invalid SMB password file.' >&2; exit 1 ;;
esac
if [ "${#password}" -lt 24 ] || [ "${#password}" -gt 64 ]; then
    echo 'Invalid SMB password length.' >&2
    exit 1
fi
printf '%s\n%s\n' "$password" "$password" | smbpasswd -s -a homelab
unset password
exec smbd --foreground --no-process-group --debug-stdout
