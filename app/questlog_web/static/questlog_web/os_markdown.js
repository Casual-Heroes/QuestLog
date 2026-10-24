(function () {
  'use strict';

  function escapeHtml(value) {
    return String(value || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function inlineMarkdown(value) {
    const code = [];
    let text = escapeHtml(value).replace(/`([^`\n]+)`/g, function (_, content) {
      code.push('<code>' + content + '</code>');
      return '\uE000' + (code.length - 1) + '\uE001';
    });
    text = text
      .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s<>()]+)\)/g,
        '<a href="$2" target="_blank" rel="noopener noreferrer nofollow">$1</a>')
      .replace(/\*\*([^\n*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/__([^\n_]+)__/g, '<strong>$1</strong>')
      .replace(/~~([^\n~]+)~~/g, '<del>$1</del>')
      .replace(/(^|[^*])\*([^\n*]+)\*/g, '$1<em>$2</em>')
      .replace(/(^|[^_])_([^\n_]+)_/g, '$1<em>$2</em>');
    return text.replace(/\uE000(\d+)\uE001/g, function (_, index) {
      return code[Number(index)] || '';
    });
  }

  function renderMarkdown(source) {
    const lines = String(source || '').replace(/\r\n?/g, '\n').split('\n');
    const output = [];
    let paragraph = [];
    let listType = '';
    let inCode = false;
    let codeLines = [];

    function closeParagraph() {
      if (!paragraph.length) return;
      output.push('<p>' + paragraph.map(inlineMarkdown).join('<br>') + '</p>');
      paragraph = [];
    }
    function closeList() {
      if (!listType) return;
      output.push('</' + listType + '>');
      listType = '';
    }
    lines.forEach(function (line) {
      if (/^```/.test(line)) {
        closeParagraph(); closeList();
        if (inCode) {
          output.push('<pre><code>' + escapeHtml(codeLines.join('\n')) + '</code></pre>');
          codeLines = [];
        }
        inCode = !inCode;
        return;
      }
      if (inCode) { codeLines.push(line); return; }
      if (!line.trim()) { closeParagraph(); closeList(); return; }
      const heading = line.match(/^(#{1,3})\s+(.+)$/);
      if (heading) {
        closeParagraph(); closeList();
        const level = heading[1].length;
        output.push('<h' + level + '>' + inlineMarkdown(heading[2]) + '</h' + level + '>');
        return;
      }
      if (/^\s*([-*_])(?:\s*\1){2,}\s*$/.test(line)) {
        closeParagraph(); closeList(); output.push('<hr>'); return;
      }
      const unordered = line.match(/^\s*[-+*]\s+(.+)$/);
      const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
      if (unordered || ordered) {
        closeParagraph();
        const requested = unordered ? 'ul' : 'ol';
        if (listType !== requested) { closeList(); output.push('<' + requested + '>'); listType = requested; }
        output.push('<li>' + inlineMarkdown((unordered || ordered)[1]) + '</li>');
        return;
      }
      const quote = line.match(/^\s*>\s?(.*)$/);
      if (quote) {
        closeParagraph(); closeList();
        output.push('<blockquote>' + inlineMarkdown(quote[1]) + '</blockquote>');
        return;
      }
      closeList();
      paragraph.push(line);
    });
    if (inCode) output.push('<pre><code>' + escapeHtml(codeLines.join('\n')) + '</code></pre>');
    closeParagraph(); closeList();
    return output.join('');
  }

  function wrapSelection(textarea, before, after, fallback) {
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const selected = textarea.value.slice(start, end) || fallback;
    textarea.setRangeText(before + selected + after, start, end, 'select');
    textarea.focus();
    textarea.dispatchEvent(new Event('input', {bubbles: true}));
  }

  function prefixLines(textarea, prefix) {
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const selected = textarea.value.slice(start, end) || 'List item';
    const replacement = selected.split('\n').map(function (line, index) {
      return (prefix === '1. ' ? (index + 1) + '. ' : prefix) + line;
    }).join('\n');
    textarea.setRangeText(replacement, start, end, 'select');
    textarea.focus();
    textarea.dispatchEvent(new Event('input', {bubbles: true}));
  }

  function enhanceTextarea(textarea) {
    if (textarea.dataset.osMarkdownInput === 'true') return;
    textarea.dataset.osMarkdownInput = 'true';
    const toolbar = document.createElement('div');
    toolbar.className = 'os-md-toolbar';
    toolbar.setAttribute('aria-label', 'Markdown formatting');
    const actions = [
      ['B', 'Bold', function () { wrapSelection(textarea, '**', '**', 'bold text'); }],
      ['I', 'Italic', function () { wrapSelection(textarea, '*', '*', 'italic text'); }],
      ['H', 'Heading', function () { prefixLines(textarea, '## '); }],
      ['•', 'Bulleted list', function () { prefixLines(textarea, '- '); }],
      ['1.', 'Numbered list', function () { prefixLines(textarea, '1. '); }],
      ['❝', 'Quote', function () { prefixLines(textarea, '> '); }],
      ['<>', 'Code', function () { wrapSelection(textarea, '`', '`', 'code'); }],
      ['🔗', 'Link', function () { wrapSelection(textarea, '[', '](https://)', 'link text'); }]
    ];
    actions.forEach(function (action) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = action[0];
      button.title = action[1];
      button.setAttribute('aria-label', action[1]);
      button.classList.add('os-md-format');
      button.addEventListener('click', action[2]);
      toolbar.appendChild(button);
    });
    const previewButton = document.createElement('button');
    previewButton.type = 'button';
    previewButton.textContent = 'Preview';
    previewButton.title = 'Toggle Markdown preview';
    toolbar.appendChild(previewButton);
    const preview = document.createElement('div');
    preview.className = 'os-md-preview hidden';
    preview.setAttribute('aria-live', 'polite');
    function updatePreview() {
      preview.innerHTML = textarea.value.trim()
        ? renderMarkdown(textarea.value)
        : '<span class="os-md-preview-empty">Nothing to preview yet.</span>';
    }
    function setPreview(opening) {
      wrapper.classList.toggle('is-preview', opening);
      preview.classList.toggle('hidden', !opening);
      previewButton.setAttribute('aria-pressed', opening ? 'true' : 'false');
      previewButton.textContent = opening ? 'Write' : 'Preview';
      previewButton.title = opening
        ? 'Edit the Markdown source'
        : 'Render a Markdown preview';
      if (opening) updatePreview();
    }
    previewButton.addEventListener('click', function () {
      setPreview(!wrapper.classList.contains('is-preview'));
    });
    textarea.addEventListener('input', function () {
      if (!preview.classList.contains('hidden')) updatePreview();
    });
    const wrapper = document.createElement('div');
    wrapper.className = 'os-md-editor';
    Array.from(textarea.classList).forEach(function (className) {
      if (/(^|:)col-span-/.test(className)) {
        wrapper.classList.add(className);
        textarea.classList.remove(className);
      }
    });
    textarea.parentNode.insertBefore(wrapper, textarea);
    wrapper.appendChild(toolbar);
    wrapper.appendChild(textarea);
    wrapper.appendChild(preview);
    setPreview(Boolean(textarea.value.trim()));
  }

  function initialize(root) {
    if (!root) return;
    root.querySelectorAll('textarea').forEach(enhanceTextarea);
    root.querySelectorAll('[data-os-markdown], .whitespace-pre-line').forEach(function (node) {
      if (node.dataset.osMarkdownRendered === 'true') return;
      let target = node;
      if (node.tagName === 'P') {
        target = document.createElement('div');
        Array.from(node.attributes).forEach(function (attribute) {
          target.setAttribute(attribute.name, attribute.value);
        });
        node.replaceWith(target);
      }
      target.innerHTML = renderMarkdown(node.textContent || '');
      target.dataset.osMarkdownRendered = 'true';
      target.classList.remove('whitespace-pre-line');
    });
  }

  window.QuestLogOsMarkdown = {render: renderMarkdown, initialize: initialize};
  document.querySelectorAll('[data-os-markdown-root]').forEach(initialize);
}());
