/** Exercise the actual recent-cover lifecycle including successful SVG misses. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../app/questlog_web/templates/questlog_web/partials/member_home.html'), 'utf8');
const start = source.indexOf("(function () {\n  const region = document.getElementById('my-questlog-recent-games');");
const end = source.indexOf('\n})();', start) + '\n})();'.length;
assert.ok(start > 0 && end > start);
const origin = 'https://questlog.casual-heroes.com';
const placeholder = origin + '/static/questlog_web/img/game-cover-placeholder.svg';
const steam = 'https://shared.steamstatic.com/store_item_assets/steam/apps/359550/library_600x900.jpg';
class Image {
  constructor(src, id = '359550') { this.src = src; this.dataset = { steamAppId: id }; this.complete = true; this.naturalWidth = 600; this.isConnected = true; }
  getAttribute(name) { return name === 'src' ? this.src : null; }
}
function run(image, response, pending = false) {
  const handlers = {}; const requests = []; let release;
  const region = { dataset: { needsSync: '0' }, addEventListener: (n, f) => handlers[n] = f, querySelectorAll: () => [image] };
  const context = { HTMLImageElement: Image, URL, window: { location: { origin } }, document: { getElementById: () => region }, fetch: (url, options) => {
    requests.push({url, options});
    return pending ? new Promise(resolve => release = () => resolve(response)) : Promise.resolve(response);
  } };
  vm.runInNewContext(source.slice(start, end), context);
  return { handlers, requests, release: () => release() };
}
const tick = () => new Promise(setImmediate);
(async () => {
  const image = new Image('/api/library/cover-fallback/?name=Rainbow&sid=359550&art=3');
  const a = run(image, {ok:true, url:placeholder}); await tick();
  assert.equal(image.src, steam, 'HTTP-success placeholder must fall back to real Steam art');
  assert.equal(a.requests[0].options.credentials, 'omit');
  assert.equal(a.requests[0].options.headers.Range, 'bytes=0-0');
  a.handlers.load({target:image}); await tick(); assert.equal(a.requests.length,1, 'Steam success must not start another lookup');
  const good = new Image('/api/library/cover-fallback/?name=Rainbow&sid=359550');
  run(good, {ok:true,url:origin+'/media/game_artwork/igdb/t_cover_big/co3g7q.jpg'}); await tick();
  assert.equal(good.src,origin+'/media/game_artwork/igdb/t_cover_big/co3g7q.jpg','Use the resolved image instead of repeating an inconsistent cached lookup');
  for (const src of ['/api/game-artwork/igdb/t_cover_big/cobwn8.jpg','/media/custom.jpg','https://foreign.invalid/api/library/cover-fallback/']) {
    assert.equal(run(new Image(src),{ok:true,url:placeholder}).requests.length,0, 'Exact overrides and other hosts must stay untouched');
  }
  const late = new Image('/api/library/cover-fallback/?name=Rainbow');
  const b = run(late,{ok:true,url:placeholder},true); late.src='/media/newer-cover.jpg'; b.release(); await tick(); assert.equal(late.src,'/media/newer-cover.jpg');
  const removed = new Image('/api/library/cover-fallback/?name=Rainbow');
  const c = run(removed,{ok:true,url:placeholder},true); removed.isConnected=false; c.release(); await tick(); assert.notEqual(removed.src,steam);
  assert.equal(run(new Image('/api/library/cover-fallback/?name=Rainbow','invalid'),{ok:true,url:placeholder}).requests.length,0);
  console.log('MY_QUESTLOG_STEAM_PLACEHOLDER_OK: successful misses, valid covers, exact overrides, bounded public probe, stale/detached results and finite fallback.');
})().catch(e => { console.error(e); process.exitCode=1; });
