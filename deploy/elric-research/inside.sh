set -euo pipefail
umask 077
[[ $(readlink /proc/self/ns/mnt) != "$(readlink /proc/1/ns/mnt)" ]] || exit 1
[[ $(id -u) == 0 ]] && awk '$1==0 && $2!=0 && $3==1{ok=1} END{exit !ok}' /proc/self/uid_map || exit 1
source_root=/srv/ch-webserver
cd "$TMPDIR"
if [[ ${1-} == overlay ]]; then
    mount --bind "$TMPDIR/website" "$source_root"
    test "$source_root" -ef "$TMPDIR/website"
    test -e "$source_root/app/ffxiv/tests/test_landing_maintenance.py"
    echo 'PASS disposable #275 site mounted before service overlay'
fi
mount --bind "$TMPDIR/release" "$source_root"
mount -o remount,bind,ro "$source_root"
cd "$source_root"
test "$PWD" -ef "$TMPDIR/release"
findmnt -n -o OPTIONS -T "$PWD" |grep -qE '(^|,)ro(,|$)'
mountpoint -q "$source_root"
if [[ ${1-} == overlay ]]; then
    mkdir "$TMPDIR"/{external-cache,external-logs}
    mount --bind "$TMPDIR/external-cache" "$source_root/cache"
    mount --bind "$TMPDIR/external-logs" "$source_root/logs"
    touch cache/proof logs/proof
    if touch app/write-test 2>/dev/null; then exit 1; fi
    test ! -e app/ffxiv/tests/test_landing_maintenance.py
    # Website edits during service lifetime, plus a simulated new game and route.
    mkdir -p "$TMPDIR"/website/app/{api,new_game}
    echo 'def endpoint(): pass' > "$TMPDIR/website/app/api/new_endpoint.py"
    echo 'GAME = "new"' > "$TMPDIR/website/app/new_game/views.py"
    echo 'changed' >> "$TMPDIR/website/app/ffxiv/templates/ffxiv.html"
    echo '# new view' >> "$TMPDIR/website/app/ffxiv/views_landing.py"
    test ! -e app/api/new_endpoint.py
    test ! -e app/new_game/views.py
    echo "PASS read-only service root, writable logs and cache, concurrent design, API and game edits"
fi
source "$TMPDIR/fixture.sh"
export PYTHONPYCACHEPREFIX="$TMPDIR/clean-pycache"
export PYTHONPATH="$PWD"
check=deploy/bin/check-alfador-lookup-continuity.py
if [[ ${1-} == drift ]];then
    if "$py" -B "$check" --registry "$TMPDIR/registry-after.json" --pre-cutover-root "$PWD" >"$TMPDIR/drift.log" 2>&1;then exit 1;fi
    for g in elden_ring err elden_ring_convergence ffxiv;do grep -Fx "FAIL $g: native_dependency_changed" "$TMPDIR/drift.log";done
    echo "PASS isolated source drift still denied"
    exit 0
fi
"$py" -B "$check" --registry "$TMPDIR/registry-after.json" --pre-cutover-root "$PWD"
"$py" -B "$TMPDIR/probe.py" "$TMPDIR"
"$py" -B "$check" --registry "$TMPDIR/registry-after.json"
