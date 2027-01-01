#!/bin/bash
# Rehearse the reviewed archive, never an unverified caller-selected tar.
set -euo pipefail
umask 077
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONPATH PYTHONOPTIMIZE
op=$(realpath "$(dirname "$0")")
review=/srv/ch-webserver/runtime_data/reviews/20270101-research-release04
expected=a3235211ac11ef76ecb9284efd7cd59a6e2abf7b04cb9cc4aa695eeabc9bbed3
[[ $TMPDIR == /mnt/gamestoreage2/DiscordBots/questlog-tmp/staging/run.* ]]
[[ $(realpath "$TMPDIR") == "$TMPDIR" ]]
(cd "$review";sha256sum --strict --quiet -c OPERATOR.sha256)
mkdir "$TMPDIR/release" "$TMPDIR/website"
cp "$op"/{inside.sh,fixture.sh,probe.py} "$TMPDIR/"
cp "$review"/{prepared-research/registry-after.json,world.json} "$TMPDIR/"
cp "$1/release.tar" "$TMPDIR/release.tar"
cd "$TMPDIR"
echo "$expected  release.tar" |sha256sum --strict -c -
tar --no-same-owner -xf release.tar -C release
git -C /srv/ch-webserver archive d6f6cc8f6111684a9ac2b80c6f7fc524998a56e8 |tar -xf - -C website
unshare --user --map-root-user --mount --net --propagation private bash "$TMPDIR/inside.sh" overlay
test -e website/app/api/new_endpoint.py
test ! -e release/app/api/new_endpoint.py
echo "PASS host changes stayed outside the extracted release"
