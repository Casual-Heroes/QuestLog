(function () {
  'use strict';

  var sequence = 0;
  var enhanced = new WeakMap();

  function eligible(select) {
    if (!(select instanceof HTMLSelectElement)) return false;
    if (select.multiple || select.size > 1 || select.hasAttribute('data-native-select')) return false;
    return select.hasAttribute('data-combobox');
  }

  function make(tag, className) {
    var element = document.createElement(tag);
    element.className = className;
    return element;
  }

  function enhance(select) {
    if (enhanced.has(select) || !eligible(select)) return;

    var id = 'ql-combobox-' + (++sequence);
    var wrapper = make('span', 'ql-combobox');
    var button = make('button', 'ql-combobox-button');
    var value = make('span', 'ql-combobox-value');
    var chevron = make('span', 'ql-combobox-chevron');
    var panel = make('span', 'ql-combobox-panel');
    var search = make('input', 'ql-combobox-search');
    var options = make('span', 'ql-combobox-options');

    button.type = 'button';
    button.setAttribute('role', 'combobox');
    button.setAttribute('aria-haspopup', 'listbox');
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-controls', id);
    chevron.setAttribute('aria-hidden', 'true');
    chevron.textContent = '▼';
    search.type = 'search';
    search.autocomplete = 'off';
    search.setAttribute('aria-label', 'Search options');
    options.id = id;
    options.setAttribute('role', 'listbox');

    button.appendChild(value);
    button.appendChild(chevron);
    panel.appendChild(search);
    panel.appendChild(options);
    wrapper.appendChild(button);
    wrapper.appendChild(panel);
    select.insertAdjacentElement('afterend', wrapper);
    select.classList.add('ql-combobox-native');

    var state = { wrapper: wrapper, button: button, value: value, search: search, options: options };
    enhanced.set(select, state);

    function close(restoreFocus) {
      wrapper.dataset.open = 'false';
      wrapper.classList.remove('ql-combobox-up');
      wrapper.classList.remove('ql-combobox-align-right');
      button.setAttribute('aria-expanded', 'false');
      if (restoreFocus) button.focus();
    }

    function choose(option) {
      if (!option || option.disabled) return;
      select.value = option.value;
      select.dispatchEvent(new Event('change', { bubbles: true }));
      sync(select);
      close(true);
    }

    function render(query) {
      var needle = String(query || '').trim().toLowerCase();
      options.replaceChildren();
      var visible = Array.from(select.options).filter(function (option) {
        return !needle || option.text.toLowerCase().includes(needle);
      });
      visible.forEach(function (option) {
        var row = make('button', 'ql-combobox-option');
        row.type = 'button';
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', option.selected ? 'true' : 'false');
        row.disabled = option.disabled;
        row.textContent = option.text;
        row.addEventListener('click', function () { choose(option); });
        row.addEventListener('keydown', function (event) {
          var rows = Array.from(options.querySelectorAll('.ql-combobox-option:not(:disabled)'));
          var index = rows.indexOf(row);
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            var offset = event.key === 'ArrowDown' ? 1 : -1;
            rows[(index + offset + rows.length) % rows.length].focus();
          } else if (event.key === 'Escape') {
            event.preventDefault();
            close(true);
          }
        });
        options.appendChild(row);
      });
      if (!visible.length) {
        var empty = make('span', 'ql-combobox-empty');
        empty.textContent = 'No matching options';
        options.appendChild(empty);
      }
    }

    state.render = render;

    button.addEventListener('click', function () {
      var opening = wrapper.dataset.open !== 'true';
      closeAll(wrapper);
      if (!opening || button.disabled) return;
      wrapper.dataset.open = 'true';
      button.setAttribute('aria-expanded', 'true');
      wrapper.classList.toggle(
        'ql-combobox-up',
        window.innerHeight - button.getBoundingClientRect().bottom < 300
      );
      wrapper.classList.toggle(
        'ql-combobox-align-right',
        panel.getBoundingClientRect().right > window.innerWidth - 8
      );
      search.value = '';
      render('');
      search.focus();
    });
    search.addEventListener('input', function () { render(search.value); });
    search.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        event.preventDefault();
        close(true);
      } else if (event.key === 'ArrowDown') {
        event.preventDefault();
        var first = options.querySelector('.ql-combobox-option:not(:disabled)');
        if (first) first.focus();
      } else if (event.key === 'Enter') {
        var firstOption = options.querySelector('.ql-combobox-option:not(:disabled)');
        if (firstOption) {
          event.preventDefault();
          firstOption.click();
        }
      }
    });
    select.addEventListener('change', function () { sync(select); });
    select.addEventListener('focus', function () { button.focus(); });
    if (select.form) {
      select.form.addEventListener('reset', function () {
        window.setTimeout(function () { sync(select); }, 0);
      });
    }
    new MutationObserver(function () { sync(select); }).observe(select, {
      childList: true, subtree: true, attributes: true,
    });
    sync(select);
  }

  function sync(select) {
    var state = enhanced.get(select);
    if (!state) {
      enhance(select);
      return;
    }
    var selected = select.options[select.selectedIndex];
    state.value.textContent = selected ? selected.text : 'Choose an option';
    state.button.disabled = select.disabled;
    state.button.setAttribute('aria-disabled', select.disabled ? 'true' : 'false');
    state.button.setAttribute('aria-label', (select.getAttribute('aria-label') || 'Choose option') + ': ' + state.value.textContent);
    if (state.wrapper.dataset.open === 'true') {
      state.render(state.search.value);
    }
  }

  function closeAll(except) {
    document.querySelectorAll('.ql-combobox[data-open="true"]').forEach(function (wrapper) {
      if (wrapper === except) return;
      wrapper.dataset.open = 'false';
      wrapper.classList.remove('ql-combobox-up');
      wrapper.classList.remove('ql-combobox-align-right');
      var button = wrapper.querySelector('.ql-combobox-button');
      if (button) button.setAttribute('aria-expanded', 'false');
    });
  }

  function scan(root) {
    if (root instanceof HTMLSelectElement) enhance(root);
    if (root && root.querySelectorAll) root.querySelectorAll('select').forEach(enhance);
  }

  document.addEventListener('click', function (event) {
    if (!event.target.closest('.ql-combobox')) closeAll();
  });
  document.addEventListener('DOMContentLoaded', function () {
    scan(document);
    new MutationObserver(function (records) {
      records.forEach(function (record) {
        if (record.target instanceof HTMLSelectElement) enhance(record.target);
        record.addedNodes.forEach(scan);
      });
    }).observe(document.body, { childList: true, subtree: true });
  });

  window.QuestLogCombobox = {
    refresh: function (selectOrRoot) {
      if (selectOrRoot instanceof HTMLSelectElement) {
        sync(selectOrRoot);
      } else {
        scan(selectOrRoot || document);
      }
    },
  };
})();
