#!/bin/bash
set -euo pipefail
umask 077
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONPATH PYTHONOPTIMIZE
source_root=/srv/ch-webserver
op=$(realpath "$(dirname "$0")")
review=$source_root/runtime_data/reviews/20270101-research-release04
cd "$source_root"
(cd "$review";sha256sum --strict --quiet -c OPERATOR.sha256)
bash deploy/bin/check-ffxiv-tracker-continuity >"$TMPDIR/tracker.log"
cp "$op"/{inside.sh,fixture.sh,probe.py} "$TMPDIR/"
cp "$review"/{prepared-research/registry-after.json,world.json} "$TMPDIR/"
python3 -IB "$op/build.py" "$review"
cd "$TMPDIR"
root=$TMPDIR/release
mkdir -p unrelated/app/{game5,api}
git -C "$source_root" show d6f6cc8f:app/ffxiv/views_landing.py >unrelated/views_landing.py
# Never modify the checked-out site. Simulate additional changes on a separate tree.
cp -r "$root/app/ffxiv/templates" unrelated/
printf 'sample' > unrelated/app/game5/views.py
printf 'sample' > unrelated/app/api/new.py
unshare --user --map-root-user --mount --net --propagation private bash "$TMPDIR/inside.sh"
test ! -e "$root/.env"
test ! -e "$root/.git"
tar --sort=name --numeric-owner --owner=0 --group=0 --mtime=@0 -cf "$TMPDIR/release.tar" -C "$root" .
# Damage only the disposable copy, after exercising the healthy root.
printf '\n# simulated drift\n' >> "$root/app/ffxiv/views_landing.py"
unshare --user --map-root-user --mount --net --propagation private bash "$TMPDIR/inside.sh" drift
if [[ -n ${1-} ]]; then
    test -d "$1" && test ! -e "$1/release.tar"
    cp "$TMPDIR/release.tar" "$1/release.tar"
    (cd "$1" && sha256sum release.tar > release.tar.sha256)
fi
