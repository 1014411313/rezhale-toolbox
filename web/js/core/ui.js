/* core/ui.js — 统一组件。页面只准用这些，保证视觉与交互一致。 */
(function (XJ) {
  'use strict';

  var u = XJ.util;
  var el = u.el;

  function page(title, sub) {
    var root = el('section.page', { role: 'region', 'aria-label': title || '' });
    var body = el('div.page-body');
    root.appendChild(body);
    if (sub) root.dataset.sub = sub;
    return { root: root, body: body };
  }

  function card(opts) {
    opts = opts || {};
    var node = el('div.glass', {
      class: [opts.compact ? 'compact' : '', opts.tight ? 'tight' : '', opts.className || '']
        .filter(Boolean)
        .join(' ')
    });
    if (opts.title || opts.badge || opts.side) {
      var head = el('div.card-head');
      head.appendChild(
        opts.title ? el('h2', { text: opts.title }) : el('span')
      );
      var side = el('div.head-side');
      if (opts.badge) side.appendChild(badge(opts.badge.text, opts.badge.kind));
      if (opts.side) side.appendChild(opts.side);
      head.appendChild(side);
      node.appendChild(head);
    }
    if (opts.sub) node.appendChild(el('div.card-sub', { text: opts.sub }));
    return node;
  }

  function badge(text, kind) {
    return el('span.badge', { class: kind || '', text: text });
  }

  function row(opts) {
    opts = opts || {};
    var node = el('div.row', { class: opts.last ? 'last' : '' });
    var main = el('div.row-main');
    if (opts.title) main.appendChild(el('div.row-title', { text: opts.title }));
    if (opts.desc) main.appendChild(el('div.row-desc', { text: opts.desc }));
    node.appendChild(main);
    var side = el('div.row-side');
    if (opts.control) side.appendChild(opts.control);
    node.appendChild(side);
    if (opts.onClick) {
      node.style.cursor = 'pointer';
      node.setAttribute('role', 'button');
      node.tabIndex = 0;
      node.addEventListener('click', function (e) {
        if (e.target.closest('[role=switch],button,input,select')) return;
        opts.onClick();
      });
      node.addEventListener('keydown', function (e) {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        if (e.target !== node) return;
        e.preventDefault();
        opts.onClick();
      });
    }
    return node;
  }

  function statline(title, value) {
    var node = el('div.statline');
    node.appendChild(el('span', { text: title }));
    node.appendChild(
      value instanceof Node ? value : el('strong', { text: value == null ? '—' : value })
    );
    return node;
  }

  function toggle(opts) {
    opts = opts || {};
    var btn = el('button.switch', {
      type: 'button',
      role: 'switch',
      'aria-checked': String(!!opts.checked),
      'aria-label': opts.label || '开关'
    });
    if (opts.disabled) btn.disabled = true;
    btn.addEventListener('click', function () {
      if (btn.disabled || !opts.onChange) return;
      var next = btn.getAttribute('aria-checked') !== 'true';
      btn.setAttribute('aria-checked', String(next));
      opts.onChange(next);
    });
    return btn;
  }

  /** items: [{label, value, disabled, hint}] */
  function chips(opts) {
    opts = opts || {};
    var wrap = el('div.chips', { role: opts.multi ? 'group' : 'radiogroup' });
    var current = opts.value;
    (opts.items || []).forEach(function (item) {
      var pressed = opts.multi
        ? (Array.isArray(current) && current.indexOf(item.value) >= 0)
        : current === item.value;
      var btn = el('button', {
        type: 'button',
        'aria-pressed': String(pressed),
        role: opts.multi ? 'checkbox' : 'radio',
        'aria-checked': String(pressed),
        title: item.hint || ''
      }, item.label);
      if (opts.multi) btn.setAttribute('aria-checked', String(pressed));
      if (item.disabled) btn.disabled = true;
      btn.addEventListener('click', function () {
        if (btn.disabled || !opts.onChange) return;
        if (opts.multi) {
          var list = [];
          wrap.querySelectorAll('button[aria-pressed=true]').forEach(function (b) {
            list.push(b.dataset.value);
          });
          var at = list.indexOf(item.value);
          if (at >= 0) list.splice(at, 1);
          else list.push(item.value);
          wrap.querySelectorAll('button').forEach(function (b) {
            var on = list.indexOf(b.dataset.value) >= 0;
            b.setAttribute('aria-pressed', String(on));
            b.setAttribute('aria-checked', String(on));
          });
          opts.onChange(list);
        } else {
          wrap.querySelectorAll('button').forEach(function (b) {
            var on = b === btn;
            b.setAttribute('aria-pressed', String(on));
            b.setAttribute('aria-checked', String(on));
          });
          opts.onChange(item.value);
        }
      });
      btn.dataset.value = item.value;
      wrap.appendChild(btn);
    });
    return wrap;
  }

  function segmented(opts) {
    opts = opts || {};
    var wrap = el('div.segmented', { role: 'tablist' });
    (opts.items || []).forEach(function (item) {
      var btn = el('button', {
        type: 'button',
        role: 'tab',
        'aria-selected': String(item.value === opts.value)
      }, item.label);
      btn.dataset.value = item.value;
      btn.addEventListener('click', function () {
        wrap.querySelectorAll('button').forEach(function (b) {
          b.setAttribute('aria-selected', String(b === btn));
        });
        if (opts.onChange) opts.onChange(item.value);
      });
      wrap.appendChild(btn);
    });
    return wrap;
  }

  function range(opts) {
    opts = opts || {};
    var wrap = el('div');
    var input = el('input', {
      type: 'range',
      min: opts.min,
      max: opts.max,
      step: opts.step || 1,
      value: opts.value,
      'aria-label': opts.label || '滑杆'
    });
    if (opts.disabled) input.disabled = true;
    wrap.appendChild(input);
    if (opts.ends) {
      var ends = el('div.range-ends');
      ends.appendChild(el('span', { text: opts.ends[0] }));
      ends.appendChild(el('span', { text: opts.ends[1] }));
      wrap.appendChild(ends);
    }
    if (opts.onInput) {
      input.addEventListener('input', function () {
        opts.onInput(Number(input.value));
      });
    }
    wrap.input = input;
    return wrap;
  }

  function bigValue(opts) {
    opts = opts || {};
    var node = el('div.big-value', { class: 'num', text: opts.value == null ? '—' : String(opts.value) });
    if (opts.unit) node.appendChild(el('small', { text: opts.unit }));
    if (opts.label) {
      var wrap = el('div');
      wrap.appendChild(node);
      wrap.appendChild(el('div.hero-label', { text: opts.label }));
      return wrap;
    }
    return node;
  }

  function metrics(items) {
    var dl = el('dl.metrics');
    (items || []).forEach(function (item) {
      var group = el('div.metric');
      group.appendChild(el('dt', { text: item.label }));
      var dd = el('dd', { class: 'num' }, item.value == null ? '—' : String(item.value));
      if (item.unit) dd.appendChild(el('small', { text: item.unit }));
      group.appendChild(dd);
      dl.appendChild(group);
    });
    return dl;
  }

  function button(opts) {
    opts = opts || {};
    var btn = el('button.btn', {
      type: 'button',
      class: [opts.kind || '', opts.wide ? 'wide' : ''].filter(Boolean).join(' ')
    }, opts.text || '');
    if (opts.disabled) btn.disabled = true;
    if (opts.title) btn.title = opts.title;
    if (opts.onClick) btn.addEventListener('click', opts.onClick);
    return btn;
  }

  function input(opts) {
    opts = opts || {};
    var node = el('input', {
      type: opts.type || 'text',
      value: opts.value == null ? '' : opts.value,
      placeholder: opts.placeholder || '',
      inputmode: opts.inputmode,
      min: opts.min,
      max: opts.max,
      'aria-label': opts.label || opts.placeholder || ''
    });
    if (opts.disabled) node.disabled = true;
    if (opts.onInput) node.addEventListener('input', function () { opts.onInput(node.value); });
    if (opts.onChange) node.addEventListener('change', function () { opts.onChange(node.value); });
    return node;
  }

  function details(opts) {
    opts = opts || {};
    var node = el('details.glass', { class: opts.compact ? 'compact' : '' });
    node.appendChild(el('summary', { text: opts.title || '' }));
    var body = el('div.details-body');
    if (opts.body) body.appendChild(opts.body);
    node.appendChild(body);
    if (opts.open) node.open = true;
    return node;
  }

  function sheet(opts) {
    opts = opts || {};
    var overlay = el('div.sheet', { role: 'dialog', 'aria-modal': 'true' });
    var panel = el('div.sheet-panel');
    panel.appendChild(el('div.sheet-title', { text: opts.title || '' }));
    var body = el('div.sheet-body');
    if (opts.body) {
      if (opts.body instanceof Node) body.appendChild(opts.body);
      else body.textContent = String(opts.body);
    }
    panel.appendChild(body);
    var actions = el('div.sheet-actions');
    (opts.actions || []).forEach(function (action) {
      actions.appendChild(button({
        text: action.text,
        kind: action.kind || 'secondary',
        wide: true,
        onClick: function () {
          close();
          if (action.onClick) action.onClick();
        }
      }));
    });
    panel.appendChild(actions);
    overlay.appendChild(panel);

    function close() {
      overlay.remove();
      document.removeEventListener('keydown', onKey);
    }
    function onKey(e) {
      if (e.key === 'Escape') close();
    }
    overlay.addEventListener('click', function (e) {
      if (e.target === overlay) close();
    });
    document.addEventListener('keydown', onKey);
    document.body.appendChild(overlay);
    return { close: close, el: overlay };
  }

  function confirm(opts) {
    opts = opts || {};
    return new Promise(function (resolve) {
      var done = false;
      var s = sheet({
        title: opts.title || '确认操作',
        body: opts.body || '',
        actions: [
          { text: opts.cancelText || '取消', kind: 'secondary', onClick: function () { done = true; resolve(false); } },
          {
            text: opts.confirmText || '确认',
            kind: opts.danger ? 'danger' : 'primary',
            onClick: function () { done = true; resolve(true); }
          }
        ]
      });
      var observer = new MutationObserver(function () {
        if (!document.body.contains(s.el) && !done) {
          observer.disconnect();
          resolve(false);
        }
      });
      observer.observe(document.body, { childList: true });
    });
  }

  var toastTimer = 0;
  function toast(text, kind) {
    var node = document.getElementById('toast');
    if (!node) return;
    node.textContent = text;
    node.className = 'show' + (kind ? ' ' + kind : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      node.className = '';
    }, kind === 'err' ? 4200 : 2600);
  }

  function skeleton(lines) {
    var node = el('div.skeleton', { 'aria-hidden': 'true' });
    for (var i = 0; i < (lines || 3); i++) node.appendChild(el('i'));
    return node;
  }

  function empty(text, actionText, onAction) {
    var node = el('div.empty');
    node.appendChild(el('div', { text: text }));
    if (actionText && onAction) {
      node.appendChild(button({ text: actionText, onClick: onAction }));
    }
    return node;
  }

  XJ.ui = {
    page: page,
    card: card,
    badge: badge,
    row: row,
    statline: statline,
    toggle: toggle,
    chips: chips,
    segmented: segmented,
    range: range,
    bigValue: bigValue,
    metrics: metrics,
    button: button,
    input: input,
    details: details,
    sheet: sheet,
    confirm: confirm,
    toast: toast,
    skeleton: skeleton,
    empty: empty
  };
})(window.XJ = window.XJ || {});