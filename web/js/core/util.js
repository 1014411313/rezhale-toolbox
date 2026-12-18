/* core/util.js — DOM 与格式化小工具。无依赖。 */
(function (XJ) {
  'use strict';

  var ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
      return ESC[c];
    });
  }

  /** el('div.glass#id', {attr}, child...) */
  function el(spec, props) {
    var parts = String(spec).split(/(?=[.#])/);
    var tag = parts[0] || 'div';
    var node = document.createElement(tag);
    var id = null;
    var classes = [];
    for (var i = 1; i < parts.length; i++) {
      var p = parts[i];
      if (p.charAt(0) === '#') id = p.slice(1);
      else classes.push(p.slice(1));
    }
    if (classes.length) node.className = classes.join(' ');
    if (id) node.id = id;

    var args = Array.prototype.slice.call(arguments, 2);
    if (props && typeof props === 'object' && !(props instanceof Node) && !Array.isArray(props)) {
      Object.keys(props).forEach(function (key) {
        var v = props[key];
        if (v == null || v === false) return;
        if (key === 'class') node.className += (node.className ? ' ' : '') + v;
        else if (key === 'text') node.textContent = v;
        else if (key === 'html') node.innerHTML = v;
        else if (key === 'style' && typeof v === 'object') Object.assign(node.style, v);
        else if (key.slice(0, 2) === 'on' && typeof v === 'function') {
          node.addEventListener(key.slice(2).toLowerCase(), v);
        } else if (key === 'dataset') Object.assign(node.dataset, v);
        else node.setAttribute(key, v === true ? '' : v);
      });
    } else {
      // 第二个参数不是属性对象时，它就是第一个子节点
      args = Array.prototype.slice.call(arguments, 1);
    }

    args.forEach(function (child) {
      if (child == null || child === false) return;
      if (Array.isArray(child)) {
        child.forEach(function (c) {
          if (c != null) node.appendChild(c instanceof Node ? c : document.createTextNode(esc(c)));
        });
      } else {
        node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
      }
    });
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  }

  function on(target, type, fn, opts) {
    target.addEventListener(type, fn, opts);
    return function () {
      target.removeEventListener(type, fn, opts);
    };
  }

  function clamp(v, min, max) {
    return Math.min(max, Math.max(min, v));
  }

  function num(v, digits) {
    if (v == null || v === '' || isNaN(Number(v))) return '—';
    var n = Number(v);
    return n.toLocaleString('zh-CN', {
      minimumFractionDigits: 0,
      maximumFractionDigits: digits == null ? 1 : digits
    });
  }

  function fixed(v, digits) {
    if (v == null || v === '' || isNaN(Number(v))) return '—';
    return Number(v).toFixed(digits == null ? 1 : digits);
  }

  /** 每帧最多执行一次 */
  function rafThrottle(fn) {
    var queued = false;
    return function () {
      if (queued) return;
      queued = true;
      requestAnimationFrame(function () {
        queued = false;
        fn();
      });
    };
  }

  function debounce(fn, ms) {
    var timer = 0;
    return function () {
      var args = arguments;
      clearTimeout(timer);
      timer = setTimeout(function () {
        fn.apply(null, args);
      }, ms || 120);
    };
  }

  XJ.util = {
    el: el,
    esc: esc,
    clear: clear,
    on: on,
    clamp: clamp,
    num: num,
    fixed: fixed,
    rafThrottle: rafThrottle,
    debounce: debounce
  };
})(window.XJ = window.XJ || {});