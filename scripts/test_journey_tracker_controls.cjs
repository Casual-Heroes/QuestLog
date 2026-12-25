const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const template = fs.readFileSync(path.join(
    __dirname, '../app/questlog_web/templates/questlog_web/sl_run_detail.html'
), 'utf8');

function codeBetween(start, end) {
    const begin = template.indexOf(start);
    const finish = template.indexOf(end, begin);
    assert.ok(begin >= 0 && finish > begin);
    return template.slice(begin, finish);
}

async function run() {
    const button = {disabled: false};
    const notice = {
        hidden: true,
        textContent: 'This Journey is tracked by Alfador Desktop. Open it there and choose Continue tracking.',
        classList: {toggle(name, hidden) { assert.equal(name, 'hidden'); notice.hidden = hidden; }},
    };
    const bossList = {innerHTML: ''};
    const itemList = {innerHTML: ''};
    const elements = {'native-tracker-notice': notice, 'boss-list': bossList, 'item-list': itemList};
    let reads = 0;
    let writes = 0;
    const context = vm.createContext({
        document: {
            getElementById: id => elements[id],
            querySelectorAll: selector => selector === '[data-legacy-tracker-control]' ? [button] : [],
        },
        IS_OWNER: true,
        IS_ACTIVE: true,
        trackerOwnsGameplay: false,
        trackerStatusRequest: 2,
        trackerOwnershipRequest: 1,
        activeBossTab: '__all__',
        bossSearch: '',
        allBosses: {Region: [{key: 'boss1', name: 'Fixture boss', region: 'Region', tier: 'field'}]},
        bossData: {},
        bossDeathCountsByKey: {boss1: 2},
        currentFocusBossKey: '',
        allItems: [{name: 'Fixture item', type: 'weapon', status_id: 1}],
        currentFilter: 'all',
        itemSearch: '',
        TYPE_LABELS: {weapon: 'Weapon'},
        esc: value => value,
        escJs: value => value,
        loadBossRegistry() {},
        loadStatus() { reads++; },
        send: async (url, options) => {
            writes++;
            assert.equal(url, '/fixture');
            assert.equal(options.method, 'POST');
            return new Response(JSON.stringify({error: 'independent_tracker_controls_this_journey'}), {status: 409});
        },
    });
    vm.runInContext([
        codeBetween('function renderBossTab(region)', '// ── Boss focus'),
        codeBetween('function renderItems()', 'function filterItems'),
        codeBetween('function canEditLegacyTracking()', 'function trackerApiJson'),
    ].join('\n'), context);
    const request = () => vm.runInContext("legacyTrackerRequest(send, '/fixture', {method: 'POST'})", context);

    assert.equal(context.canEditLegacyTracking(), true);
    await assert.rejects(request(), {message: notice.textContent});
    assert.equal(button.disabled, true);
    assert.equal(notice.hidden, false);
    assert.match(bossList.innerHTML, /Fixture boss/);
    assert.match(itemList.innerHTML, /Fixture item/);
    assert.doesNotMatch(bossList.innerHTML + itemList.innerHTML, /data-csp-click/);
    await assert.rejects(request(), /Tracking controls are unavailable here/);
    assert.equal(writes, 1);
    assert.equal(reads, 1);
    assert.equal(context.trackerOwnershipRequest, 2);

    context.setTrackerOwnership(false);
    assert.equal(button.disabled, false);
    assert.equal(notice.hidden, true);
    assert.match(bossList.innerHTML, /tapBoss/);
    assert.match(itemList.innerHTML, /toggleItemEl/);
    assert.match(itemList.innerHTML, /removeItemEl/);

    context.IS_OWNER = false;
    await assert.rejects(request(), /Tracking controls are unavailable here/);
    assert.equal(writes, 1);

    context.IS_OWNER = true;
    context.send = async () => new Response(JSON.stringify({error: 'another_conflict'}), {status: 409});
    const unrelatedConflict = await request();
    assert.equal((await unrelatedConflict.json()).error, 'another_conflict');
    assert.equal(notice.hidden, true);
    console.log('PASS Journey browser tracking ownership, item and boss controls, read-only access and conflict recovery');
}

run().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
