/** Actual asynchronous Steam-card builder, with a minimal DOM and no network. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const file = path.join(__dirname, '../app/questlog_web/templates/questlog_web/partials/member_home.html');
const source = fs.readFileSync(file, 'utf8');
const start = source.indexOf('  function destinationFor(name) {');
const end = source.indexOf('\n  fetch(libraryUrl', start);
assert.ok(start > 0 && end > start);
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; }
  appendChild(child) { this.children.push(child); }
  set innerHTML(_) { throw new Error('Artwork must use DOM properties, not HTML injection'); }
}
const context = vm.createContext({ URLSearchParams, document: { createElement: tag => new Element(tag) } });
vm.runInContext(source.slice(start, end) + '\nglobalThis.actualBuilder = buildCard;', context);
for (const name of ["Tom Clancy's Rainbow Six® Siege", "Tom Clancy's Rainbow Six® Siege X", 'A™ & B℠ <edition>']) {
  const card = context.actualBuilder({ app_id: 359550, name });
  const image = card.children[0];
  const url = new URL(image.src, 'https://questlog.casual-heroes.com');
  assert.equal(url.pathname, '/api/library/cover-fallback/');
  assert.equal(url.searchParams.get('name'), name.replace(/[®™℠]/gu, '').trim());
  assert.equal(url.searchParams.get('sid'), '359550');
  assert.equal(url.searchParams.get('art'), '3');
  assert.equal(image.dataset.steamAppId, '359550');
  assert.equal(image.alt, `${name} cover`);
  assert.equal(card.children.at(-1).textContent, name);
}
assert.equal(context.actualBuilder({ app_id: 'invalid', name: 'Game' }).children.some(c => c.tag === 'img'), false);
console.log('MY_QUESTLOG_STEAM_ARTWORK_OK: actual refreshed cards normalize artwork queries and preserve game identity/display safely.');
