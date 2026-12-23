#!/bin/sh
set -eu
umask 077

# A single unquoted alphanumeric value cannot add configuration directives.
password=$(cat /run/copyparty-password)
case "$password" in
  ''|*[!a-zA-Z0-9]*) echo 'Invalid Copyparty password file.' >&2; exit 1 ;;
esac
if [ "${#password}" -lt 24 ] || [ "${#password}" -gt 64 ]; then
  echo 'Invalid Copyparty password length.' >&2
  exit 1
fi

cat > /cfg/copyparty.conf <<CONF
[global]
  usernames
  hist: /cfg/hists/

[accounts]
  operator: $password

[/]
  /w
  accs:
    rw: operator
CONF
unset password
exec /bin/ash /z/cpp.sh -c /z/initcfg
