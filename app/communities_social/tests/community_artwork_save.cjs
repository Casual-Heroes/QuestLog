const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const template = fs.readFileSync(process.argv[2], 'utf8');
const start = template.indexOf('async function uploadCommunityImage(');
const end = template.indexOf('async function testEditCommunityWebhook(', start);
assert(start >= 0 && end > start, 'Locate the Player Hub settings save handler');

const MB = 1024 * 1024;
const uploadPath = field => `/api/upload/community/42/${field}/`;
const profilePath = '/api/communities/42/';
const icon = {size: MB, type: 'image/png'};
const banner = {size: 4 * MB, type: 'image/png'};

function editor() {
  const saved = {icon: '/media/old-icon.webp', banner: '/media/old-banner.webp'};
  const requests = [];
  const nodes = new Map();
  for (const field of ['Icon', 'Banner']) {
    const input = {
      files: [],
      dataset: {previewTarget: `edit${field}Preview`},
      set value(value) {
        assert.equal(value, '');
        this.files = [];
      },
    };
    nodes.set(`edit${field}File`, input);
    nodes.set(`edit${field}Preview`, {classList: {remove() {}}});
  }
  nodes.set('editCommunityId', {value: '42'});

  class FormData {
    append(name, file) {
      assert.equal(name, 'image');
      this.file = file;
    }
  }

  const context = vm.createContext({
    document: {
      getElementById(id) {
        if (!nodes.has(id)) nodes.set(id, {value: ''});
        return nodes.get(id);
      },
    },
    FormData,
    editSelectedTags: [],
    _editGuildGameSel: null,
    _editMainGame: 'Final Fantasy XIV',
    _editGames: [],
    async csrfFetch(url, options) {
      requests.push(url);
      if (url === profilePath) {
        assert.equal(options.method, 'PUT');
        assert.deepEqual(JSON.parse(options.body).games, ['Final Fantasy XIV']);
        return {ok: true, json: async () => ({success: true})};
      }
      assert.equal(options.method, 'POST');
      const field = url === uploadPath('icon') ? 'icon' : 'banner';
      assert.equal(url, uploadPath(field));
      const limit = field === 'icon' ? 2 : 5;
      const oversized = options.body.file.size > limit * MB;
      if (!oversized) saved[field] = `/media/new-${field}.webp`;
      return {
        ok: !oversized,
        status: oversized ? 400 : 200,
        headers: {get: () => 'application/json'},
        json: async () => oversized
          ? {error: `File too large. Maximum size is ${limit}MB.`}
          : {success: true, [`${field}_url`]: saved[field]},
      };
    },
  });

  async function save() {
    await vm.runInContext(template.slice(start, end) + '\nsaveEditCommunity()', context);
    assert.equal(nodes.get('editSaveBtn').disabled, false);
    return nodes.get('communitySettingsStatus').textContent;
  }

  return {nodes, requests, saved, save};
}

(async () => {
  const retry = editor();
  retry.nodes.get('editIconFile').files = [{size: 2 * MB + 1}];
  retry.nodes.get('editBannerFile').files = [banner];
  const partial = await retry.save();
  assert.deepEqual(retry.requests, [uploadPath('icon'), uploadPath('banner')]);
  assert.match(partial, /Icon could not be saved.*2MB/);
  assert.match(partial, /Banner saved/);
  assert.match(partial, /Other profile changes still need to be saved/);
  assert.equal(retry.saved.icon, '/media/old-icon.webp');
  assert.equal(retry.saved.banner, '/media/new-banner.webp');
  assert.equal(retry.nodes.get('editBannerPreview').src, retry.saved.banner);

  retry.requests.length = 0;
  retry.nodes.get('editIconFile').files = [icon];
  assert.match(await retry.save(), /Icon saved.*Profile saved/);
  assert.deepEqual(retry.requests, [uploadPath('icon'), profilePath]);

  const badBanner = editor();
  badBanner.nodes.get('editIconFile').files = [icon];
  badBanner.nodes.get('editBannerFile').files = [{size: 5 * MB + 1}];
  const rejected = await badBanner.save();
  assert.match(rejected, /Icon saved.*Banner could not be saved.*5MB/);
  assert.equal(badBanner.saved.banner, '/media/old-banner.webp');
  assert.deepEqual(badBanner.requests, [uploadPath('icon'), uploadPath('banner')]);

  const valid = editor();
  valid.nodes.get('editIconFile').files = [icon];
  valid.nodes.get('editBannerFile').files = [banner];
  assert.match(await valid.save(), /Icon saved.*Banner saved.*Profile saved/);
  assert.deepEqual(valid.requests, [uploadPath('icon'), uploadPath('banner'), profilePath]);
  assert.equal(valid.saved.icon, '/media/new-icon.webp');
  assert.equal(valid.saved.banner, '/media/new-banner.webp');

  const profileOnly = editor();
  assert.equal(await profileOnly.save(), 'Profile saved.');
  assert.deepEqual(profileOnly.requests, [profilePath]);
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
