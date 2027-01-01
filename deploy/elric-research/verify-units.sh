#!/bin/bash
set -euo pipefail
umask 077
: "${TMPDIR:?Run through questlog-stage}"
dir="$TMPDIR/units"
mkdir "$dir"
op=$(realpath "$(dirname "$0")")
grep -Fxq "BindReadOnlyPaths=/var/lib/questlog-research/2710f6a9-01:/srv/ch-webserver" "$op/99-elric-research.conf"
[[ $(grep -c "^BindReadOnlyPaths=" "$op/99-elric-research.conf") == 1 ]]
for component in ai-research ai-research-control ffxiv-world ffxiv-world-control; do
    unit="questlog-$component.service"
    cp "/etc/systemd/system/$unit" "$dir/"
    mkdir "$dir/$unit.d"
    if [[ -d "/etc/systemd/system/$unit.d" ]]; then
        cp /etc/systemd/system/"$unit".d/*.conf "$dir/$unit.d/"
    fi
    cp "$op/99-elric-research.conf" "$dir/$unit.d/"
done
SYSTEMD_UNIT_PATH="$dir:" systemd-analyze verify --man=no "$dir"/*.service
echo 'PASS systemd syntax for four isolated service definitions'
