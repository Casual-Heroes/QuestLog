(function () {
  'use strict';

  function gameNames(section) {
    return String(section.dataset.activityGames || '')
      .split('||').map(function (name) { return name.trim(); }).filter(Boolean);
  }

  function postUrl(post) {
    return '/post/' + encodeURIComponent(post.public_id) + '/';
  }

  function formatTime(timestamp) {
    if (!timestamp) return '';
    var date = new Date(Number(timestamp) * 1000);
    return date.toLocaleDateString(undefined, {month: 'short', day: 'numeric'});
  }

  function makeText(tag, className, value) {
    var node = document.createElement(tag);
    node.className = className;
    node.textContent = value || '';
    return node;
  }

  function renderPost(post) {
    var card = document.createElement('a');
    card.href = postUrl(post);
    card.className = 'group flex min-w-0 gap-3 rounded-xl border border-neutral-800 bg-neutral-950/70 p-4 transition hover:border-indigo-600/60';

    var avatar = document.createElement('div');
    avatar.className = 'flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-full bg-neutral-800 text-xs font-black text-neutral-300';
    if (post.author && post.author.avatar_url) {
      var image = document.createElement('img');
      image.src = post.author.avatar_url;
      image.alt = '';
      image.loading = 'lazy';
      image.className = 'h-full w-full object-cover';
      image.addEventListener('error', function () { image.remove(); avatar.textContent = '?'; });
      avatar.appendChild(image);
    } else {
      avatar.textContent = String(post.author && (post.author.display_name || post.author.username) || '?').slice(0, 1).toUpperCase();
    }
    card.appendChild(avatar);

    var body = document.createElement('div');
    body.className = 'min-w-0 flex-1';
    var meta = document.createElement('div');
    meta.className = 'flex min-w-0 items-center gap-2 text-xs';
    meta.appendChild(makeText('strong', 'truncate text-white', post.author && (post.author.display_name || post.author.username) || 'QuestLog player'));
    meta.appendChild(makeText('span', 'shrink-0 text-neutral-600', formatTime(post.created_at)));
    body.appendChild(meta);
    if (post.game_tag_name) body.appendChild(makeText('span', 'mt-1 inline-flex rounded-full border border-indigo-800/70 bg-indigo-950/50 px-2 py-0.5 text-[9px] font-black uppercase tracking-wide text-indigo-200', post.game_tag_name));
    body.appendChild(makeText('p', 'mt-2 line-clamp-3 break-words text-sm leading-5 text-neutral-300 group-hover:text-white', post.content || 'Shared a game update.'));
    body.appendChild(makeText('p', 'mt-3 text-[10px] font-bold text-neutral-500', (post.like_count || 0) + ' likes · ' + (post.comment_count || 0) + ' comments'));
    card.appendChild(body);
    return card;
  }

  function renderEmpty(container, game) {
    container.replaceChildren();
    var empty = makeText('p', 'col-span-full rounded-xl border border-dashed border-neutral-700 bg-black/20 px-4 py-7 text-center text-sm text-neutral-500', game ? 'No one has posted about ' + game + ' yet.' : 'No game posts yet. Start the conversation here.');
    container.appendChild(empty);
  }

  async function loadSection(section) {
    var games = gameNames(section);
    var params = new URLSearchParams({per_page: '4', mode: 'latest'});
    games.forEach(function (game) { params.append('game', game); });
    var container = section.querySelector('[data-context-activity-posts]');
    try {
      var response = await fetch('/api/posts/global/?' + params.toString(), {credentials: 'same-origin'});
      if (!response.ok) throw new Error('Activity unavailable');
      var payload = await response.json();
      container.replaceChildren();
      if (!(payload.posts || []).length) return renderEmpty(container, games.length === 1 ? games[0] : '');
      payload.posts.forEach(function (post) { container.appendChild(renderPost(post)); });
    } catch (error) {
      renderEmpty(container, '');
    }
  }

  function contextualText(button) {
    var url = String(button.dataset.contextPostUrl || '').trim();
    return url ? 'Sharing from QuestLog: ' + new URL(url, window.location.origin).href : '';
  }

  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-context-post-game]');
    if (!button) return;
    event.preventDefault();
    if (typeof window.openQuestlogPostForGame === 'function') {
      window.openQuestlogPostForGame(button.dataset.contextPostGame, {text: contextualText(button)});
    }
  });

  function loadAll() {
    document.querySelectorAll('[data-context-activity]').forEach(loadSection);
  }
  document.addEventListener('DOMContentLoaded', loadAll);
  window.addEventListener('questlog:post-created', loadAll);
})();
