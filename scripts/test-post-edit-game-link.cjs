const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('app/communities_social/templates/questlog_web/partials/post_card.html', 'utf8');
const start = html.indexOf('let _editGameSearchTimeout');
const end = html.indexOf('function selectEditGameTag(', start);
class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.classList = {add() {}, remove() {}};
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  set innerHTML(_) { throw new Error('Markup must not be assigned for search results'); }
  addEventListener(event, listener) {
    assert.equal(event, 'click');
    this.click = listener;
  }
}

async function main() {
  const result = new Element('div');
  const selection = [];
  const name = "Example \"Deluxe\" <edition> & Friend's";
  const cover = 'https://example.invalid/cover.jpg';
  const year = '<unknown>';
  const games = [{id: 42, name, cover_url: cover, steam_id: 7, release_year: year},
    {id: 43, name: 'No cover'}];
  let scheduled;
  const context = vm.createContext({
    clearTimeout() {},
    setTimeout(callback) { scheduled = callback; return 1; },
    document: {createElement: tag => new Element(tag), getElementById: () => result},
    fetch: async () => ({json: async () => ({games})}),
    selectEditGameTag: (...args) => selection.push(...args),
  });
  vm.runInContext(html.slice(start, end), context);
  context.searchEditGames(12, 'Example');
  await scheduled();
  assert.equal(result.children.length, 2);
  const [row, withoutCover] = result.children;
  assert.equal(row.children[0].src, cover);
  assert.equal(row.children[1].children[0].textContent, name);
  assert.equal(row.children[2].textContent, year);
  assert.equal(withoutCover.children[0].tag, 'div');
  row.click();
  assert.deepEqual(selection, [12, 42, name, 7, cover]);
}
main().catch(error => { console.error(error); process.exitCode = 1; });
