#!/usr/bin/env bash
set -euo pipefail
test -d "${TMPDIR:?Use questlog-stage}"
d=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
mariadb-install-db --no-defaults --datadir="$TMPDIR/db" --auth-root-authentication-method=normal --skip-test-db > "$TMPDIR/init.log" 2>&1 || { tail -30 "$TMPDIR/init.log"; exit 1; }
/usr/sbin/mariadbd --no-defaults --datadir="$TMPDIR/db" --socket="$TMPDIR/m.sock" --pid-file="$TMPDIR/m.pid" --log-error="$TMPDIR/m.log" --skip-networking --skip-log-bin --innodb-buffer-pool-size=32M &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true' EXIT
for attempt in {1..60}; do
  if mysql --no-defaults -uroot --socket="$TMPDIR/m.sock" -NBe "SELECT 1" >/dev/null 2>&1; then break; fi
  sleep .1
done
mysql --no-defaults -uroot --socket="$TMPDIR/m.sock" -e 'CREATE DATABASE moments_rehearsal CHARACTER SET utf8mb4'
PYTHONPATH="$PWD" "${QUESTLOG_PYTHON:-chwebsiteprj/bin/python}" -B "$d/rehearse.py" "$TMPDIR/m.sock" "$@"
