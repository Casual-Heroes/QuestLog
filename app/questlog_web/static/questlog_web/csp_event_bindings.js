(function () {
  'use strict';

  const EVENT_ATTRIBUTES = {
    click: 'data-csp-click',
    change: 'data-csp-change',
    input: 'data-csp-input',
    submit: 'data-csp-submit',
    keydown: 'data-csp-keydown',
    keyup: 'data-csp-keyup',
    paste: 'data-csp-paste',
    error: 'data-csp-error',
    load: 'data-csp-load',
    focus: 'data-csp-focus',
    blur: 'data-csp-blur',
    mouseover: 'data-csp-mouseover',
    mouseout: 'data-csp-mouseout',
    mousedown: 'data-csp-mousedown',
    contextmenu: 'data-csp-contextmenu',
    drop: 'data-csp-drop',
    dragover: 'data-csp-dragover',
    dragleave: 'data-csp-dragleave'
  };

  const BLOCKED_GLOBALS = new Set([
    'alert', 'confirm', 'eval', 'fetch', 'Function', 'open', 'print',
    'prompt', 'queueMicrotask', 'setInterval', 'setTimeout'
  ]);

  const SAFE_STYLE_PROPERTIES = new Set([
    'animation', 'animationDuration', 'background', 'backgroundImage', 'backgroundPosition',
    'backgroundSize', 'borderColor', 'color', 'cursor', 'display', 'height',
    'left', 'marginLeft', 'maskImage', 'maxHeight', 'opacity', 'overflow',
    'overflowY', 'position', 'top', 'transform', 'transition',
    'webkitMaskImage', 'width'
  ]);
  const runtimeStyleState = new WeakMap();
  const runtimeStyleRules = new Map();
  let runtimeStyleSheet = null;
  let runtimeStyleSequence = 0;

  function trustedNavigationUrl(rawValue, allowExternal) {
    try {
      const destination = new URL(String(rawValue || ''), window.location.origin);
      if (!['https:', 'http:'].includes(destination.protocol)) return null;
      if (!allowExternal && destination.origin !== window.location.origin) return null;
      return destination.href;
    } catch (error) {
      return null;
    }
  }

  function getRuntimeStyleSheet() {
    if (runtimeStyleSheet) return runtimeStyleSheet;
    const nonce = document.querySelector('meta[name="csp-nonce"]')?.content || '';
    const style = document.createElement('style');
    if (nonce) style.nonce = nonce;
    style.dataset.cspRuntimeStyles = 'true';
    document.head.appendChild(style);
    runtimeStyleSheet = style.sheet;
    return runtimeStyleSheet;
  }

  function normalizeStyleValue(value) {
    const normalized = value == null ? '' : String(value).trim();
    if (
      /[{};]/.test(normalized) ||
      /(?:javascript|expression|@import)\s*[:(]/i.test(normalized) ||
      /<\/?style/i.test(normalized)
    ) {
      throw new Error('Unsafe runtime style value was rejected');
    }
    return normalized;
  }

  window.cspSetStyle = function cspSetStyle(element, property, value) {
    if (!element || !SAFE_STYLE_PROPERTIES.has(property)) return;
    let state = runtimeStyleState.get(element);
    if (!state) {
      state = new Map();
      runtimeStyleState.set(element, state);
    }
    const previous = state.get(property);
    if (previous) element.classList.remove(previous);

    const normalized = normalizeStyleValue(value);
    if (!normalized) {
      state.delete(property);
      return;
    }
    const cssProperty = property
      .replace(/^webkit/, '-webkit')
      .replace(/[A-Z]/g, character => `-${character.toLowerCase()}`);
    const ruleKey = `${cssProperty}:${normalized}`;
    let className = runtimeStyleRules.get(ruleKey);
    if (!className) {
      className = `csp-runtime-${runtimeStyleSequence += 1}`;
      getRuntimeStyleSheet().insertRule(
        `.${className}{${cssProperty}:${normalized}!important}`,
        getRuntimeStyleSheet().cssRules.length
      );
      runtimeStyleRules.set(ruleKey, className);
    }
    element.classList.add(className);
    state.set(property, className);
  };

  window.cspGetStyle = function cspGetStyle(element, property) {
    if (!element || !SAFE_STYLE_PROPERTIES.has(property)) return '';
    return window.getComputedStyle(element)[property] || '';
  };

  document.addEventListener('alpine:init', () => {
    if (!window.Alpine || typeof window.Alpine.directive !== 'function') return;
    window.Alpine.directive(
      'show',
      (element, { expression }, { effect, evaluateLater }) => {
        const evaluate = evaluateLater(expression);
        effect(() => {
          evaluate(value => element.classList.toggle('hidden', !value));
        });
      }
    );
  });

  function splitArguments(source) {
    const result = [];
    let current = '';
    let quote = '';
    let escaped = false;
    let depth = 0;

    for (const character of source) {
      if (escaped) {
        current += character;
        escaped = false;
        continue;
      }
      if (character === '\\') {
        current += character;
        escaped = true;
        continue;
      }
      if (quote) {
        current += character;
        if (character === quote) quote = '';
        continue;
      }
      if (character === '"' || character === "'") {
        current += character;
        quote = character;
        continue;
      }
      if (character === '(' || character === '[' || character === '{') depth += 1;
      if (character === ')' || character === ']' || character === '}') depth -= 1;
      if (character === ',' && depth === 0) {
        result.push(current.trim());
        current = '';
      } else {
        current += character;
      }
    }
    if (current.trim()) result.push(current.trim());
    return result;
  }

  function splitActions(source) {
    const result = [];
    let current = '';
    let quote = '';
    let escaped = false;
    let depth = 0;

    for (const character of source) {
      if (escaped) {
        current += character;
        escaped = false;
        continue;
      }
      if (character === '\\') {
        current += character;
        escaped = true;
        continue;
      }
      if (quote) {
        current += character;
        if (character === quote) quote = '';
        continue;
      }
      if (character === '"' || character === "'") {
        current += character;
        quote = character;
        continue;
      }
      if (character === '(' || character === '[' || character === '{') depth += 1;
      if (character === ')' || character === ']' || character === '}') depth -= 1;
      if (character === ';' && depth === 0) {
        if (current.trim()) result.push(current.trim());
        current = '';
      } else {
        current += character;
      }
    }
    if (current.trim()) result.push(current.trim());
    return result;
  }

  function parseString(token) {
    const quote = token[0];
    let result = '';
    for (let index = 1; index < token.length - 1; index += 1) {
      const character = token[index];
      if (character !== '\\') {
        result += character;
        continue;
      }
      index += 1;
      const escaped = token[index];
      const replacements = {
        b: '\b',
        f: '\f',
        n: '\n',
        r: '\r',
        t: '\t',
        v: '\v'
      };
      result += Object.prototype.hasOwnProperty.call(replacements, escaped)
        ? replacements[escaped]
        : escaped;
    }
    return result;
  }

  function resolvePath(root, path) {
    return path.split('.').reduce((value, key) => {
      if (value == null) return undefined;
      return value[key];
    }, root);
  }

  function parseArgument(token, target, event) {
    if (!token) return undefined;
    if ((token[0] === '"' && token[token.length - 1] === '"') ||
        (token[0] === "'" && token[token.length - 1] === "'")) {
      return parseString(token);
    }
    if (token === 'this') return target;
    if (token === 'event') return event;
    if (token === 'true') return true;
    if (token === 'false') return false;
    if (token === 'null') return null;
    if (token === 'undefined') return undefined;
    if (/^-?(?:\d+|\d*\.\d+)$/.test(token)) return Number(token);
    if ((token[0] === '{' && token[token.length - 1] === '}') ||
        (token[0] === '[' && token[token.length - 1] === ']')) {
      return JSON.parse(token);
    }
    if (/^this(?:\.[A-Za-z_$][\w$]*)+$/.test(token)) {
      return resolvePath(target, token.slice(5));
    }
    const numericConversion = token.match(
      /^(parseInt|parseFloat|Number)\((this(?:\.[A-Za-z_$][\w$]*)+)\)(?:\s*\|\|\s*(-?(?:\d+|\d*\.\d+)))?$/
    );
    if (numericConversion) {
      const rawValue = resolvePath(target, numericConversion[2].slice(5));
      const converters = { parseInt: Number.parseInt, parseFloat: Number.parseFloat, Number };
      const converted = converters[numericConversion[1]](rawValue);
      return Number.isNaN(converted) && numericConversion[3] !== undefined
        ? Number(numericConversion[3])
        : converted;
    }
    const elementValue = token.match(
      /^document\.getElementById\((['"])([A-Za-z0-9_:.\-]+)\1\)\.([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)(\.trim\(\))?$/
    );
    if (elementValue) {
      const element = document.getElementById(elementValue[2]);
      const value = resolvePath(element, elementValue[3]);
      return elementValue[4] && typeof value === 'string' ? value.trim() : value;
    }
    const arithmetic = token.match(/^([A-Za-z_$][\w$]*)\s*([+-])\s*(\d+)$/);
    if (arithmetic && typeof window[arithmetic[1]] === 'number') {
      const amount = Number(arithmetic[3]);
      return arithmetic[2] === '+' ? window[arithmetic[1]] + amount : window[arithmetic[1]] - amount;
    }
    if (/^[A-Za-z_$][\w$]*$/.test(token) &&
        Object.prototype.hasOwnProperty.call(window, token)) {
      return window[token];
    }
    throw new Error(`Unsupported CSP action argument: ${token}`);
  }

  function runAction(action, target, event) {
    if (!action || !action.trim()) return undefined;
    const actions = splitActions(action);
    if (actions.length > 1) {
      let result;
      for (const currentAction of actions) {
        result = runAction(currentAction, target, event);
      }
      return result;
    }
    const match = actions[0]?.match(/^([A-Za-z_$][\w$]*)\(([\s\S]*)\)$/);
    if (!match) {
      throw new Error(`Unsupported CSP action: ${action}`);
    }
    const functionName = match[1];
    if (BLOCKED_GLOBALS.has(functionName) ||
        !Object.prototype.hasOwnProperty.call(window, functionName) ||
        typeof window[functionName] !== 'function') {
      throw new Error(`CSP action is not available: ${functionName}`);
    }
    const args = match[2].trim()
      ? splitArguments(match[2]).map(token => parseArgument(token, target, event))
      : [];
    return window[functionName](...args);
  }

  function trySteamArtworkFallback(image) {
    if (!(image instanceof HTMLImageElement)) return false;
    const original = image.dataset.artworkOriginal || image.currentSrc || image.src || '';
    if (!image.dataset.artworkOriginal) image.dataset.artworkOriginal = original;

    const sourceMatch = `${original} ${image.src || ''}`.match(
      /steam(?:static|cdn-a)[^/]*\/(?:store_item_assets\/steam\/)?apps\/(\d+)\//
    );
    const explicitId = String(image.dataset.steamAppId || '').match(/^\d+$/);
    const appId = explicitId ? explicitId[0] : (sourceMatch ? sourceMatch[1] : '');
    if (!appId) return false;

    const candidates = [
      `https://shared.steamstatic.com/store_item_assets/steam/apps/${appId}/library_600x900.jpg`,
      `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/${appId}/library_600x900.jpg`,
      `https://shared.steamstatic.com/store_item_assets/steam/apps/${appId}/header.jpg`
    ];
    const attempted = new Set(
      (image.dataset.artworkAttempts || '').split('|').filter(Boolean)
    );
    attempted.add(image.src);
    const next = candidates.find(candidate => !attempted.has(candidate));
    image.dataset.artworkAttempts = Array.from(attempted).join('|');
    if (!next) {
      image.dataset.artworkFallbackExhausted = 'true';
      return false;
    }
    image.src = next;
    return true;
  }

  function handleEvent(event) {
    const dropZone = event.target.closest('[data-drop-highlight]');
    if (dropZone && event.type === 'dragover') {
      event.preventDefault();
      dropZone.classList.add(dropZone.dataset.dropHighlight);
    }
    if (dropZone && (event.type === 'dragleave' || event.type === 'drop')) {
      dropZone.classList.remove(dropZone.dataset.dropHighlight);
    }
    if (event.target.closest('[data-stop-propagation]')) {
      event.stopPropagation();
    }
    if (event.type === 'submit' && event.target.hasAttribute('data-prevent-submit')) {
      event.preventDefault();
    }
    if (event.type === 'submit' && event.target.dataset.confirm &&
        !window.confirm(event.target.dataset.confirm)) {
      event.preventDefault();
    }
    if (event.type === 'mousedown' && event.target.closest('[data-prevent-mousedown-default]')) {
      event.preventDefault();
    }
    if (event.type === 'click') {
      if (event.target.closest('[data-prevent-default]')) event.preventDefault();
      const confirmButton = event.target.closest('[data-confirm]');
      if (confirmButton && !window.confirm(confirmButton.dataset.confirm)) {
        event.preventDefault();
        event.stopPropagation();
        return;
      }
      const removeButton = event.target.closest('[data-remove-ancestor]');
      if (removeButton) {
        let element = removeButton;
        const levels = Number(removeButton.dataset.removeAncestor) || 1;
        for (let index = 0; index < levels && element; index += 1) element = element.parentElement;
        if (element) element.remove();
      }
      const closestButton = event.target.closest('[data-remove-closest]');
      if (closestButton) {
        const element = closestButton.closest(closestButton.dataset.removeClosest);
        if (element) element.remove();
      }
      const removeTargetButton = event.target.closest('[data-remove-target]');
      if (removeTargetButton) {
        const element = document.getElementById(removeTargetButton.dataset.removeTarget);
        if (element) element.remove();
      }
      const fileButton = event.target.closest('[data-open-file-input]');
      if (fileButton) {
        const input = document.getElementById(fileButton.dataset.openFileInput);
        if (input) input.click();
      }
      const modalButton = event.target.closest('[data-close-modal]');
      if (modalButton) {
        const modal = document.getElementById(modalButton.dataset.closeModal);
        if (modal) modal.classList.add('hidden');
      }
      const openButton = event.target.closest('[data-open-modal]');
      if (openButton) {
        const modal = document.getElementById(openButton.dataset.openModal);
        if (modal) modal.classList.remove('hidden');
      }
      const toggleButton = event.target.closest('[data-toggle-hidden]');
      if (toggleButton) {
        const element = document.getElementById(toggleButton.dataset.toggleHidden);
        if (element) element.classList.toggle('hidden');
      }
      const scrollButton = event.target.closest('[data-scroll-target]');
      if (scrollButton) {
        const element = document.getElementById(scrollButton.dataset.scrollTarget);
        if (element) element.scrollIntoView({ behavior: 'smooth' });
      }
      const valueButton = event.target.closest('[data-set-value-target]');
      if (valueButton) {
        const element = document.getElementById(valueButton.dataset.setValueTarget);
        if (element) {
          element.value = valueButton.dataset.setValue || '';
          if (valueButton.hasAttribute('data-dispatch-input')) {
            element.dispatchEvent(new Event('input', { bubbles: true }));
          }
        }
      }
      const navigateButton = event.target.closest('[data-navigate]');
      if (navigateButton) {
        const destination = trustedNavigationUrl(navigateButton.dataset.navigate, false);
        if (destination) window.location.assign(destination);
      }
      const openUrlButton = event.target.closest('[data-open-url]');
      if (openUrlButton) {
        const destination = trustedNavigationUrl(openUrlButton.dataset.openUrl, true);
        if (destination) {
          const openedWindow = window.open(
            destination,
            openUrlButton.dataset.openTarget || '_blank',
            'noopener,noreferrer'
          );
          if (openedWindow) openedWindow.opener = null;
        }
      }
      const historyBackButton = event.target.closest('[data-history-back]');
      if (historyBackButton) {
        event.preventDefault();
        if (window.history.length > 1) {
          window.history.back();
        } else {
          const destination = trustedNavigationUrl(
            historyBackButton.dataset.historyBackFallback || '/feed/',
            false
          );
          if (destination) window.location.assign(destination);
        }
      }
      if (event.target.closest('[data-reload-page]')) window.location.reload();
      const selfBackdrop = event.target.closest('[data-close-modal-self]');
      if (selfBackdrop && event.target === selfBackdrop) {
        const modal = document.getElementById(selfBackdrop.dataset.closeModalSelf);
        if (modal) modal.classList.add('hidden');
      }
    }
    if (event.type === 'change' && event.target.dataset.toggleFromCheckbox) {
      const element = document.getElementById(event.target.dataset.toggleFromCheckbox);
      if (element) element.classList.toggle('hidden', !event.target.checked);
    }
    if (event.type === 'input' && event.target.dataset.characterCountTarget) {
      const counter = document.getElementById(event.target.dataset.characterCountTarget);
      if (counter) counter.textContent = event.target.value.length;
    }
    if (event.type === 'input' && event.target.dataset.mirrorValueTarget) {
      const mirror = document.getElementById(event.target.dataset.mirrorValueTarget);
      if (mirror) mirror.value = event.target.value;
    }
    if (event.type === 'error') {
      if (event.target instanceof HTMLImageElement &&
          !event.target.dataset.artworkOriginal) {
        event.target.dataset.artworkOriginal = event.target.currentSrc || event.target.src || '';
      }
      if (event.target.dataset.imageFallback &&
          event.target.dataset.imageFallbackAttempted !== 'true') {
        event.target.dataset.imageFallbackAttempted = 'true';
        event.target.src = event.target.dataset.imageFallback;
        return;
      }
      if (trySteamArtworkFallback(event.target)) {
        return;
      }
      if (event.target.dataset.artworkFallbackExhausted === 'true') {
        event.target.classList.add('hidden');
      }
      if (event.target.hasAttribute('data-hide-on-error')) {
        event.target.classList.add('hidden');
      }
      if (event.target.hasAttribute('data-hide-parent-on-error') && event.target.parentElement) {
        event.target.parentElement.classList.add('hidden');
      }
      if (event.target.hasAttribute('data-fallback-on-error')) {
        event.target.classList.add('hidden');
        if (event.target.nextElementSibling) event.target.nextElementSibling.classList.remove('hidden');
      }
      if (event.target.dataset.parentErrorClass && event.target.parentElement) {
        event.target.parentElement.classList.add(...event.target.dataset.parentErrorClass.split(/\s+/));
      }
      if (event.target.dataset.errorShowSelector && event.target.parentElement) {
        const fallback = event.target.parentElement.querySelector(event.target.dataset.errorShowSelector);
        if (fallback) {
          fallback.classList.remove('hidden');
          fallback.classList.add('flex');
        }
      }
      // A remote avatar, cover, or user-uploaded image can disappear long
      // after its URL was saved. Never leave the browser's broken-image icon
      // in the UI when a template has no more specific fallback configured.
      if (event.target instanceof HTMLImageElement) {
        event.target.classList.add('hidden');
      }
    }
    const attribute = EVENT_ATTRIBUTES[event.type];
    if (!attribute) return;
    const target = event.target instanceof Element
      ? event.target.closest(`[${attribute}]`)
      : null;
    if (!target || !target.hasAttribute(attribute)) return;
    try {
      const result = runAction(target.getAttribute(attribute), target, event);
      if (result === false) {
        event.preventDefault();
        event.stopPropagation();
      }
    } catch (error) {
      console.error(error);
    }
  }

  Object.keys(EVENT_ATTRIBUTES).forEach(eventName => {
    document.addEventListener(eventName, handleEvent, true);
  });
})();
