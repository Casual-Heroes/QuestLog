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
