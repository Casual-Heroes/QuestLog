const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const page = fs.readFileSync(
  'app/communities_social/templates/questlog_web/community_detail.html', 'utf8',
);
const eventsPanel = {id: 'communityPanelEvents'};
const wallPanel = {id: 'communityPanelWall'};
const eventSection = {
  parentElement: page.indexOf('id="communityEventContent"') < page.indexOf('id="communityPanelWall"')
    ? eventsPanel : wallPanel,
};
eventsPanel.prepend = wallPanel.prepend = function(section) { section.parentElement = this; };
const games = {};
const gamePanel = {append() {}};
const nodes = {
  communityPanelEvents: eventsPanel,
  communityPanelWall: wallPanel,
  communityEventContent: eventSection,
  gamesSection: games,
  communityOverviewGames: gamePanel,
};
const context = vm.createContext({
  window: {location: {hash: ""}},
  document: {querySelectorAll: () => [], getElementById: id => nodes[id]},
});
const start = page.indexOf('  const communityTabs = ');
const end = page.indexOf('\n  };', page.indexOf('window.selectCommunityTab', start));
assert(start >= 0 && end > start, 'Locate the real community tab selector');
vm.runInContext(page.slice(start, end + 5), context);
for (const tab of ['events', 'wall']) {
  context.window.selectCommunityTab(tab, {updateHistory: false, load: false});
  assert.equal(eventSection.parentElement.id, eventsPanel.id,
    'The schedule must stay in Events when Posts is selected');
}

for (const [hash, tab] of [['#post-42', 'wall'], ['#wall', 'wall'], ['#events', 'events'], ['#event-42', 'events']]) {
  context.window.location.hash = hash;
  assert.equal(vm.runInContext('communityTabFromHash()', context), tab);
}

context.window.location.hash = '';
for (const [kind, tab, focus] of [['posts', 'wall', 'post'], ['events', 'events', 'event']]) {
  context.window.location.pathname = '/communities/example/' + kind + '/393/';
  assert.equal(vm.runInContext('communityTabFromHash()', context), tab);
  assert.equal(vm.runInContext('communityBase()', context), '/communities/example/');
  assert.equal(vm.runInContext('focusQuery("' + focus + '")', context), 'focus=393');
}
context.window.location.pathname = '/gamer-hubs/one/';
context.window.location.hash = '#post-393';
assert.equal(vm.runInContext('focusQuery("post")', context), 'focus=393');
assert.equal(vm.runInContext('focusQuery("event")', context), '');

if (process.argv.includes('--stdin')) {
  const scripts = JSON.parse(fs.readFileSync(0, 'utf8'));
  for (const script of scripts) {
    // Compile without executing the page or accessing the network.
    new vm.Script(script);
  }
}
