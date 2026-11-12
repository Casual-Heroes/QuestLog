#!/bin/bash
# Run ON SERVER B as root. Emits paths only, never private key material.
set -euo pipefail
umask 077
if [ "$(/usr/bin/id -u)" != 0 ]; then
    echo 'Run this script with sudo on Server B.' >&2
    exit 1
fi
core_user=$(/usr/bin/systemctl show alfador-core.service -p User --value)
if [[ ! "$core_user" =~ ^[a-z_][a-z0-9_-]*$ ]] || [ "$core_user" = root ]; then
    echo 'Inspect the real non-root Alfador service identity before provisioning.' >&2
    exit 1
fi
core_gid=$(/usr/bin/id -g "$core_user")
core_pki=/etc/alfador-core/mtls
if [ ! -d /etc/alfador-core ] || [ -L /etc/alfador-core ] ||
   [ "$(/usr/bin/stat -c %u /etc/alfador-core)" != 0 ]; then
    echo 'Expected an existing root-owned /etc/alfador-core directory.' >&2
    exit 1
fi
core_parent_mode=$(/usr/bin/stat -c %a /etc/alfador-core)
if (( (8#$core_parent_mode & 0022) != 0 )); then
    echo 'The parent configuration directory must not be group/other writable.' >&2
    exit 1
fi
if [ -e "$core_pki/client.key" ] || [ -L "$core_pki/client.key" ] ||
   [ -e "$core_pki/client.csr" ] || [ -L "$core_pki/client.csr" ] || [ -L "$core_pki" ]; then
    echo 'Existing key, CSR or symlink found; refusing to overwrite.' >&2
    exit 1
fi
/usr/bin/install -d -m 0700 -o "$core_user" -g "$core_gid" "$core_pki"
/usr/sbin/runuser -u "$core_user" -- /usr/bin/openssl req -new -newkey rsa:3072 -noenc \
    -keyout "$core_pki/client.key" -out "$core_pki/client.csr" \
    -subj '/CN=alfador-core-server-b' \
    -addext 'subjectAltName=URI:urn:alfador:workload:alfador-core-server-b' \
    -addext 'extendedKeyUsage=clientAuth' \
    -addext 'basicConstraints=critical,CA:FALSE' >/dev/null 2>&1
echo 'Created Server B public CSR: /etc/alfador-core/mtls/client.csr'
echo 'Keep /etc/alfador-core/mtls/client.key on Server B. Never send or paste it.'
echo 'Send only the public CSR to Server A for reviewed signing.'
