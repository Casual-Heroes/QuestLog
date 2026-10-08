(function () {
  'use strict';

  var overlay = document.getElementById('questlog-create-overlay');
  if (!overlay) return;

  var actions = document.getElementById('questlog-create-actions');
  var postForm = document.getElementById('questlog-global-post-form');
  var title = document.getElementById('questlog-create-title');
  var back = document.getElementById('questlog-create-back');
  var textarea = document.getElementById('questlog-global-post-content');
  var postButton = document.getElementById('questlog-global-post-button');
  var postStatus = document.getElementById('questlog-global-post-status');
  var counter = document.getElementById('questlog-global-post-count');
  var imageInput = document.getElementById('questlog-global-image-input');
  var mediaPreview = document.getElementById('questlog-global-media-preview');
  var gameTag = document.getElementById('questlog-global-game-tag');
  var gameTagName = document.getElementById('questlog-global-game-tag-name');
  var emojiPicker = document.getElementById('questlog-global-emoji-picker');
  var emojiGrid = document.getElementById('questlog-global-emoji-grid');
  var gifPicker = document.getElementById('questlog-global-gif-picker');
  var gifSearch = document.getElementById('questlog-global-gif-search');
  var gifResults = document.getElementById('questlog-global-gif-results');
  var gameWrap = document.getElementById('questlog-global-game-wrap');
  var gameSearch = document.getElementById('questlog-global-game-search');
  var gameResults = document.getElementById('questlog-global-game-results');
  var toast = document.getElementById('questlog-create-toast');

  var images = [];
  var selectedGif = null;
  var selectedGame = null;
  var customEmoji = null;
  var gifTimer = null;
  var gameTimer = null;
  var lastFocus = null;

  var emojiSets = {
    gaming: ['🎮','🕹️','🎯','🏆','⚔️','🛡️','🎲','👾','🤖','💀','🔥','⭐','💎','🗡️','🏹','🧙','🐉','💣','🎪','🧩','🎰','🃏','♟️','🏅','🥇','🎖️','🏴‍☠️','👑','💪','🦾'],
    smileys: ['😀','😂','🤣','😍','🥰','😎','🤔','😤','😭','🥺','😱','🤯','😈','👀','🫡','😴','🤮','🥶','🥵','😏','🤩','😇','🙄','😬','🤪','😵','🫠','🤡','💩','👻'],
    hands: ['👍','👎','✌️','🤞','👊','✊','🫡','👋','🖐️','🤙','🫶','👏','🙌','🤝','🙏','🫰','🤘','🤟','🖖','✋','👆','👇','👈','👉','💪','🦾','🫵','✍️','🤳','💅'],
    hearts: ['❤️','💜','💙','💚','🧡','💛','🖤','🤍','💔','❤️‍🔥','💯','✅','❌','⭕','💢','💥','✨','🌟','💫','🎉','🎊','🏳️‍🌈','🫂','💤','💭','💬','👁️‍🗨️','🔔','📢','🚀'],
    objects: ['⚡','🔫','💰','🍕','🍺','🎵','🎧','📱','💻','🖥️','⌨️','🖱️','🕐','📸','🎬','📺','🔧','⚙️','🧪','🗺️','🌍','🌙','☀️','🌈','❄️','🔑','🏠','🚗','✈️','🛸']
  };

  function csrfToken() {
    return getCSRFToken();
  }

  function secureFetch(url, options) {
    options = options || {};
    options.credentials = 'same-origin';
    options.headers = options.headers || {};
    if (!(options.body instanceof FormData)) {
      options.headers['Content-Type'] = options.headers['Content-Type'] || 'application/json';
    }
    options.headers['X-CSRFToken'] = csrfToken();
    return fetch(url, options);
  }

  function setStatus(message, kind) {
    postStatus.textContent = message || '';
    postStatus.className = 'text-xs ' + (
      kind === 'error' ? 'font-semibold text-rose-400' :
      kind === 'success' ? 'font-semibold text-emerald-400' :
      'text-gray-500'
    );
  }

  function updateComposer() {
    var length = textarea.value.length;
    counter.textContent = length + '/' + textarea.maxLength;
    counter.className = 'ml-1 text-[10px] ' + (length >= textarea.maxLength ? 'text-rose-400' : 'text-gray-600');
    postButton.disabled = !textarea.value.trim() && images.length === 0 && !selectedGif;
  }

  function autoExpand() {
    window.cspSetStyle(textarea, 'height', 'auto');
    var height = Math.min(320, textarea.scrollHeight);
    window.cspSetStyle(textarea, 'height', height + 'px');
    window.cspSetStyle(textarea, 'overflowY', textarea.scrollHeight > 320 ? 'auto' : 'hidden');
  }

  function hidePickers(except) {
    [[emojiPicker, 'emoji'], [gifPicker, 'gif'], [gameWrap, 'game']].forEach(function (entry) {
      if (entry[1] !== except) entry[0].classList.add('hidden');
    });
    if (except !== 'game') gameResults.classList.add('hidden');
  }

  function showMenu() {
    actions.classList.remove('hidden');
    postForm.classList.add('hidden');
    back.classList.add('hidden');
    back.classList.remove('flex');
    title.textContent = 'What would you like to create?';
  }

  function showPost() {
    actions.classList.add('hidden');
    postForm.classList.remove('hidden');
    back.classList.remove('hidden');
    back.classList.add('flex');
    title.textContent = 'Create a post';
    window.setTimeout(function () { textarea.focus(); }, 50);
  }

  function applyPostContext(context) {
    context = context || {};
    var gameName = String(context.gameName || '').trim().slice(0, 100);
    if (gameName) {
      selectedGame = {
        id: context.gameId || null,
        name: gameName,
        steam_id: context.steamId || null
      };
      gameTagName.textContent = gameName;
      gameTag.classList.remove('hidden');
    }
    var suggestedText = String(context.text || '').trim();
    if (suggestedText && !textarea.value.trim()) {
      textarea.value = suggestedText.slice(0, Number(textarea.maxLength) || 1000);
      updateComposer();
      autoExpand();
    }
  }

  window.openQuestlogCreate = function (view, context) {
    lastFocus = document.activeElement;
    overlay.classList.remove('hidden');
    overlay.classList.add('flex');
    window.cspSetStyle(document.body, 'overflow', 'hidden');
    if (view === 'post') {
      applyPostContext(context);
      showPost();
    }
    else showMenu();
  };

  window.openQuestlogPostForGame = function (gameName, options) {
    options = options || {};
    options.gameName = gameName;
    window.openQuestlogCreate('post', options);
  };

  window.closeQuestlogCreate = function () {
    overlay.classList.add('hidden');
    overlay.classList.remove('flex');
    window.cspSetStyle(document.body, 'overflow', '');
    hidePickers();
    if (lastFocus && typeof lastFocus.focus === 'function') lastFocus.focus();
  };

  function insertText(value) {
    var start = textarea.selectionStart;
    var end = textarea.selectionEnd;
    textarea.value = textarea.value.slice(0, start) + value + textarea.value.slice(end);
    textarea.selectionStart = textarea.selectionEnd = start + value.length;
    textarea.focus();
    updateComposer();
    autoExpand();
  }

  function applyFormat(type) {
    var start = textarea.selectionStart;
    var end = textarea.selectionEnd;
    var selected = textarea.value.slice(start, end);
    var formats = {
      bold: ['**', '**', 'bold'],
      italic: ['*', '*', 'italic'],
      underline: ['<u>', '</u>', 'underline']
    };
    var format = formats[type];
    var content = selected || format[2];
    textarea.value = textarea.value.slice(0, start) + format[0] + content + format[1] + textarea.value.slice(end);
    textarea.selectionStart = start + format[0].length;
    textarea.selectionEnd = textarea.selectionStart + content.length;
    textarea.focus();
    updateComposer();
    autoExpand();
  }

  function renderEmojiCategory(category) {
    document.querySelectorAll('.global-emoji-category').forEach(function (button) {
      var active = button.dataset.globalEmojiCategory === category;
      button.className = 'global-emoji-category rounded px-2 py-1 text-xs ' +
        (active ? 'bg-neutral-700 text-white' : 'text-gray-400 hover:bg-neutral-700');
    });
    emojiGrid.replaceChildren();

    if (category === 'custom') {
      if (customEmoji) {
        renderCustomEmoji();
      } else {
        emojiGrid.innerHTML = '<p class="col-span-full py-4 text-center text-xs text-gray-500">Loading custom emoji...</p>';
        fetch('/api/emoji/', {credentials: 'same-origin'})
          .then(function (response) { return response.json(); })
          .then(function (data) {
            customEmoji = (data.emoji || []).filter(function (emoji) { return !emoji.is_sticker; });
            renderCustomEmoji();
          })
          .catch(function () {
            emojiGrid.innerHTML = '<p class="col-span-full py-4 text-center text-xs text-gray-500">Custom emoji are unavailable.</p>';
          });
      }
      return;
    }

    (emojiSets[category] || []).forEach(function (emoji) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'rounded p-1 text-xl transition hover:bg-neutral-700';
      button.textContent = emoji;
      button.addEventListener('click', function () { insertText(emoji); });
      emojiGrid.appendChild(button);
    });
  }

  function renderCustomEmoji() {
    emojiGrid.replaceChildren();
    if (!customEmoji.length) {
      emojiGrid.innerHTML = '<p class="col-span-full py-4 text-center text-xs text-gray-500">No custom emoji yet.</p>';
      return;
    }
    customEmoji.forEach(function (emoji) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'flex items-center justify-center rounded p-1 transition hover:bg-neutral-700';
      button.title = ':' + emoji.shortcode + ':';
      var image = document.createElement('img');
      image.src = emoji.image_url;
      image.alt = ':' + emoji.shortcode + ':';
      image.className = 'h-8 w-8 object-contain';
      button.appendChild(image);
      button.addEventListener('click', function () { insertText(':' + emoji.shortcode + ':'); });
      emojiGrid.appendChild(button);
    });
  }

  function renderGifs(gifs) {
    gifResults.replaceChildren();
    if (!gifs.length) {
      gifResults.innerHTML = '<p class="col-span-full py-5 text-center text-xs text-gray-500">No GIFs found.</p>';
      return;
    }
    gifs.forEach(function (gif) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'overflow-hidden rounded transition hover:ring-2 hover:ring-purple-500';
      var image = document.createElement('img');
      image.src = gif.preview;
      image.alt = 'GIF';
      image.loading = 'lazy';
      image.className = 'h-28 w-full object-cover';
      button.appendChild(image);
      button.addEventListener('click', function () {
        selectedGif = {url: gif.url, preview: gif.preview};
        images = [];
        gifPicker.classList.add('hidden');
        renderMedia();
        updateComposer();
      });
      gifResults.appendChild(button);
    });
  }

  function loadGifs(query) {
    gifResults.innerHTML = '<p class="col-span-full py-5 text-center text-xs text-gray-500">Loading GIFs...</p>';
    var url = query && query.length >= 2
      ? '/api/gifs/search/?q=' + encodeURIComponent(query)
      : '/api/gifs/trending/';
    fetch(url, {credentials: 'same-origin'})
      .then(function (response) { return response.json(); })
      .then(function (data) { renderGifs(data.results || []); })
      .catch(function () {
        gifResults.innerHTML = '<p class="col-span-full py-5 text-center text-xs text-gray-500">GIFs are unavailable.</p>';
      });
  }

  function renderGameResults(games) {
    gameResults.replaceChildren();
    if (!games.length) {
      gameResults.innerHTML = '<p class="p-3 text-center text-xs text-gray-500">No games found.</p>';
      gameResults.classList.remove('hidden');
      return;
    }
    games.forEach(function (game) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left transition hover:bg-neutral-800';
      if (game.cover_url) {
        var image = document.createElement('img');
        image.src = game.cover_url;
        image.alt = '';
        image.className = 'h-10 w-8 flex-shrink-0 rounded object-cover';
        button.appendChild(image);
      }
      var copy = document.createElement('span');
      copy.className = 'min-w-0 flex-1';
      var name = document.createElement('span');
      name.className = 'block truncate text-sm font-semibold text-white';
      name.textContent = game.name;
      var meta = document.createElement('span');
      meta.className = 'block truncate text-xs text-gray-500';
      meta.textContent = [game.platforms, game.release_year].filter(Boolean).join(' · ');
      copy.appendChild(name);
      copy.appendChild(meta);
      button.appendChild(copy);
      button.addEventListener('click', function () {
        selectedGame = {id: game.id, name: game.name, steam_id: game.steam_id || null};
        gameTagName.textContent = game.name;
        gameTag.classList.remove('hidden');
        gameWrap.classList.add('hidden');
        gameResults.classList.add('hidden');
        gameSearch.value = '';
      });
      gameResults.appendChild(button);
    });
    gameResults.classList.remove('hidden');
  }

  function searchGames(query) {
    clearTimeout(gameTimer);
    if (!query || query.trim().length < 2) {
      gameResults.classList.add('hidden');
      return;
    }
    gameTimer = window.setTimeout(function () {
      gameResults.innerHTML = '<p class="p-3 text-center text-xs text-gray-500">Searching...</p>';
      gameResults.classList.remove('hidden');
      fetch('/api/igdb/search/?q=' + encodeURIComponent(query.trim()), {credentials: 'same-origin'})
        .then(function (response) { return response.json(); })
        .then(function (data) { renderGameResults(data.games || []); })
        .catch(function () {
          gameResults.innerHTML = '<p class="p-3 text-center text-xs text-gray-500">Game search is unavailable.</p>';
        });
    }, 350);
  }

  function removeMediaButton(label, handler) {
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'absolute -right-1 -top-1 flex h-6 w-6 items-center justify-center rounded-full bg-rose-600 text-xs text-white shadow hover:bg-rose-500';
    button.setAttribute('aria-label', label);
    button.innerHTML = '<i class="fas fa-times"></i>';
    button.addEventListener('click', handler);
    return button;
  }

  function renderMedia() {
    mediaPreview.replaceChildren();
    if (!images.length && !selectedGif) {
      mediaPreview.classList.add('hidden');
      return;
    }
    mediaPreview.classList.remove('hidden');
    var grid = document.createElement('div');
    grid.className = 'flex flex-wrap gap-2';
    if (selectedGif) {
      var gifWrap = document.createElement('div');
      gifWrap.className = 'relative';
      var gifImage = document.createElement('img');
      gifImage.src = selectedGif.preview;
      gifImage.alt = 'Selected GIF';
      gifImage.className = 'max-h-40 rounded-xl object-cover';
      gifWrap.appendChild(gifImage);
      gifWrap.appendChild(removeMediaButton('Remove GIF', function () {
        selectedGif = null;
        renderMedia();
        updateComposer();
      }));
      grid.appendChild(gifWrap);
    } else {
      images.forEach(function (imageData, index) {
        var wrap = document.createElement('div');
        wrap.className = 'relative';
        var image = document.createElement('img');
        image.src = imageData.thumbnail_url || imageData.image_url;
        image.alt = 'Selected upload';
        image.className = 'h-24 w-24 rounded-xl object-cover';
        wrap.appendChild(image);
        wrap.appendChild(removeMediaButton('Remove image', function () {
          images.splice(index, 1);
          renderMedia();
          updateComposer();
        }));
        grid.appendChild(wrap);
      });
    }
    mediaPreview.appendChild(grid);
  }

  async function uploadImages(files) {
    var maxImages = parseInt(postForm.dataset.maxImages || '4', 10);
    var selected = Array.from(files).slice(0, Math.max(0, maxImages - images.length));
    if (!selected.length) return;
    selectedGif = null;
    setStatus('Uploading...', 'working');
    for (var i = 0; i < selected.length; i += 1) {
      var formData = new FormData();
      formData.append('image', selected[i]);
      try {
        var response = await secureFetch('/api/upload/image/', {method: 'POST', body: formData});
        var data = await response.json();
        if (!response.ok || !data.success) throw new Error(data.error || 'Upload failed.');
        images.push(data);
      } catch (error) {
        setStatus(error.message || 'Upload failed.', 'error');
        break;
      }
    }
    if (postStatus.textContent === 'Uploading...') setStatus('');
    renderMedia();
    updateComposer();
  }

  function resetPost() {
    textarea.value = '';
    window.cspSetStyle(textarea, 'height', '');
    images = [];
    selectedGif = null;
    selectedGame = null;
    imageInput.value = '';
    gameTag.classList.add('hidden');
    gameTagName.textContent = '';
    gameSearch.value = '';
    gifSearch.value = '';
    renderMedia();
    hidePickers();
    setStatus('');
    updateComposer();
  }

  async function submitPost(event) {
    event.preventDefault();
    var content = textarea.value.trim();
    if (!content && !images.length && !selectedGif) return;

    postButton.disabled = true;
    postButton.innerHTML = '<i class="fas fa-circle-notch fa-spin text-[10px]"></i> Posting';
    setStatus('Publishing...', 'working');

    var body = {content: content, post_type: 'text'};
    if (selectedGif) {
      body.post_type = 'gif';
      body.gif_url = selectedGif.url;
      body.gif_thumbnail = selectedGif.preview;
    } else if (images.length) {
      body.post_type = 'image';
      body.media_urls = images;
    }
    if (selectedGame) {
      body.game_tag_id = selectedGame.id;
      body.game_tag_name = selectedGame.name;
      if (selectedGame.steam_id) body.game_tag_steam_id = selectedGame.steam_id;
    }

    try {
      var response = await secureFetch('/api/posts/', {
        method: 'POST',
        body: JSON.stringify(body)
      });
      var data = await response.json();
      if (!response.ok || !data.success) throw new Error(data.error || 'Could not publish your post.');
      resetPost();
      window.closeQuestlogCreate();
      toast.classList.remove('hidden');
      window.setTimeout(function () { toast.classList.add('hidden'); }, 3500);
      window.dispatchEvent(new CustomEvent('questlog:post-created', {detail: data.post}));
    } catch (error) {
      setStatus(error.message || 'Could not publish your post.', 'error');
    } finally {
      postButton.innerHTML = '<i class="fas fa-paper-plane text-[10px]"></i> Post';
      updateComposer();
    }
  }

  overlay.querySelectorAll('[data-questlog-create-close]').forEach(function (button) {
    button.addEventListener('click', window.closeQuestlogCreate);
  });
  overlay.querySelector('[data-questlog-create-post]').addEventListener('click', showPost);
  back.addEventListener('click', showMenu);
  overlay.addEventListener('mousedown', function (event) {
    if (event.target === overlay) window.closeQuestlogCreate();
  });
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && !overlay.classList.contains('hidden')) window.closeQuestlogCreate();
  });

  textarea.addEventListener('input', function () {
    setStatus('');
    updateComposer();
    autoExpand();
  });
  textarea.addEventListener('keydown', function (event) {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') submitPost(event);
  });
  textarea.addEventListener('paste', function (event) {
    var files = Array.from(event.clipboardData ? event.clipboardData.items : [])
      .filter(function (item) { return item.kind === 'file' && item.type.indexOf('image/') === 0; })
      .map(function (item) { return item.getAsFile(); })
      .filter(Boolean);
    if (!files.length) return;
    event.preventDefault();
    uploadImages(files);
  });
  if (typeof window.attachMention === 'function') window.attachMention(textarea);

  postForm.addEventListener('submit', submitPost);
  imageInput.addEventListener('change', function () {
    uploadImages(imageInput.files);
    imageInput.value = '';
  });
  document.querySelectorAll('[data-global-format]').forEach(function (button) {
    button.addEventListener('click', function (event) {
      event.preventDefault();
      applyFormat(button.dataset.globalFormat);
    });
  });
  document.getElementById('questlog-global-clear-game').addEventListener('click', function () {
    selectedGame = null;
    gameTag.classList.add('hidden');
  });

  document.getElementById('questlog-global-emoji-toggle').addEventListener('click', function () {
    var opening = emojiPicker.classList.contains('hidden');
    hidePickers(opening ? 'emoji' : null);
    emojiPicker.classList.toggle('hidden', !opening);
    if (opening) renderEmojiCategory('gaming');
  });
  document.querySelectorAll('[data-global-emoji-category]').forEach(function (button) {
    button.addEventListener('click', function () { renderEmojiCategory(button.dataset.globalEmojiCategory); });
  });

  document.getElementById('questlog-global-gif-toggle').addEventListener('click', function () {
    var opening = gifPicker.classList.contains('hidden');
    hidePickers(opening ? 'gif' : null);
    gifPicker.classList.toggle('hidden', !opening);
    if (opening) {
      gifSearch.focus();
      loadGifs(gifSearch.value.trim());
    }
  });
  gifSearch.addEventListener('input', function () {
    clearTimeout(gifTimer);
    gifTimer = window.setTimeout(function () { loadGifs(gifSearch.value.trim()); }, 350);
  });

  document.getElementById('questlog-global-game-toggle').addEventListener('click', function () {
    var opening = gameWrap.classList.contains('hidden');
    hidePickers(opening ? 'game' : null);
    gameWrap.classList.toggle('hidden', !opening);
    if (opening) gameSearch.focus();
  });
  gameSearch.addEventListener('input', function () { searchGames(gameSearch.value); });

  updateComposer();
})();
