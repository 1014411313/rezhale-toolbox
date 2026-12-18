/* core/router.js — 路由、返回栈、滚动位置、页面挂载/卸载。 */
(function (XJ) {
  'use strict';

  var MAIN = [
    { id: 'overview', label: '总览', subs: [] },
    { id: 'charge', label: '充电', subs: ['power', 'manage', 'dtbo'] },
    { id: 'scenes', label: '场景', subs: ['main', 'bypass', 'game'] },
    { id: 'look', label: '外观', subs: ['main', 'rear'] },
    {
      id: 'tools',
      label: '工具',
      subs: ['main', 'diagnostic', 'dtbo', 'logs', 'update', 'about', 'capabilities', 'uninstall']
    }
  ];

  var TITLES = {
    overview: '设备总览',
    charge: '电池与充电',
    scenes: '温控与场景',
    look: '外观与背屏',
    tools: '工具与诊断'
  };

  var SUB_TITLES = {
    'charge.power': '充电功率',
    'charge.manage': '电池管理',
    'charge.dtbo': 'DTBO 高级工具',
    'scenes.main': '场景策略',
    'scenes.bypass': '旁路供电',
    'scenes.game': '游戏场景',
    'look.main': '界面与材质',
    'look.rear': '背屏卡片',
    'tools.main': '工具箱',
    'tools.diagnostic': '诊断与反馈',
    'tools.dtbo': 'DTBO 高级工具',
    'tools.logs': '运行日志',
    'tools.update': '版本与更新',
    'tools.about': '关于工具箱',
    'tools.capabilities': '设备与权限',
    'tools.uninstall': '卸载与恢复'
  };

  var host = null;
  var ctx = null;
  var current = { page: 'overview', sub: '' };
  var stack = [];
  var mounted = null;
  var scrollMemory = Object.create(null);
  var listeners = [];

  function normalize(page, sub) {
    var def = MAIN.filter(function (item) { return item.id === page; })[0] || MAIN[0];
    var next = sub && def.subs.indexOf(sub) >= 0 ? sub : (def.subs[0] || '');
    return { page: def.id, sub: next };
  }

  function hashOf(route) {
    return '#/' + route.page + (route.sub ? '/' + route.sub : '');
  }

  function titleOf(route) {
    if (route.sub) {
      var subTitle = SUB_TITLES[route.page + '.' + route.sub];
      if (subTitle) return subTitle;
    }
    return TITLES[route.page] || '热炸了工具箱';
  }

  function rememberScroll() {
    scrollMemory[current.page + '.' + current.sub] = window.scrollY || 0;
  }

  function render(route) {
    var mod = XJ.pages[route.page];
    if (!mod || typeof mod.mount !== 'function') {
      host.replaceChildren(XJ.ui.empty('页面模块未注册：' + route.page));
      return;
    }

    if (mounted && typeof mounted.unmount === 'function') {
      try {
        mounted.unmount();
      } catch (e) {
        console.error('[router] unmount failed', e);
      }
    }
    mounted = null;
    // 页面通过 ctx.onCleanup 注册的监听统一在此释放，避免切页后泄漏
    if (ctx && Array.isArray(ctx._cleanups)) {
      ctx._cleanups.forEach(function (fn) {
        try {
          fn();
        } catch (e) {
          console.error('[router] cleanup failed', e);
        }
      });
      ctx._cleanups = null;
    }

    host.replaceChildren();
    var pageCtx = Object.create(ctx);
    pageCtx.route = { page: route.page, sub: route.sub };
    try {
      mounted = mod.mount(host, pageCtx) || null;
    } catch (e) {
      console.error('[router] mount failed', e);
      host.replaceChildren(XJ.ui.empty('页面渲染失败：' + e));
      mounted = null;
    }

    var heading = document.getElementById('app-heading');
    var kicker = document.getElementById('app-kicker');
    if (heading) heading.textContent = titleOf(route);
    if (kicker) {
      kicker.textContent = route.sub
        ? (TITLES[route.page] || '')
        : (MAIN.filter(function (m) { return m.id === route.page; })[0] || {}).label || '';
    }

    document.querySelectorAll('.nav button').forEach(function (btn) {
      btn.setAttribute('aria-current', btn.dataset.page === route.page ? 'page' : 'false');
    });

    var top = scrollMemory[route.page + '.' + route.sub] || 0;
    requestAnimationFrame(function () {
      window.scrollTo({ top: top, behavior: 'instant' in document.documentElement.style ? 'instant' : 'auto' });
      if (XJ.glass) XJ.glass.schedule();
    });

    listeners.forEach(function (fn) {
      try {
        fn(route);
      } catch (e) {
        console.error('[router] listener failed', e);
      }
    });
  }

  function apply(route, push) {
    if (route.page === current.page && route.sub === current.sub) return;
    rememberScroll();
    if (push) stack.push({ page: current.page, sub: current.sub });
    current = route;
    if (location.hash !== hashOf(route)) {
      history.pushState({ xj: hashOf(route) }, '', hashOf(route));
    }
    render(route);
  }

  function parseHash() {
    var raw = (location.hash || '').replace(/^#\/?/, '');
    var parts = raw.split('/').filter(Boolean);
    return normalize(parts[0] || 'overview', parts[1] || '');
  }

  function go(page, sub) {
    apply(normalize(page, sub), true);
  }

  function replace(page, sub) {
    apply(normalize(page, sub), false);
  }

  function back() {
    var prev = stack.pop();
    if (!prev) {
      replace('overview');
      return;
    }
    current = { page: prev.page, sub: prev.sub };
    if (location.hash !== hashOf(current)) {
      history.replaceState({ xj: hashOf(current) }, '', hashOf(current));
    }
    render(current);
  }

  function init(hostEl, context) {
    host = hostEl;
    ctx = context;
    current = parseHash();
    render(current);

    window.addEventListener('hashchange', function () {
      var route = parseHash();
      if (route.page === current.page && route.sub === current.sub) return;
      rememberScroll();
      current = route;
      render(route);
    });

    window.addEventListener('popstate', function () {
      var route = parseHash();
      if (route.page === current.page && route.sub === current.sub) return;
      rememberScroll();
      current = route;
      render(route);
    });
  }

  XJ.router = {
    MAIN: MAIN,
    init: init,
    go: go,
    replace: replace,
    back: back,
    current: function () { return { page: current.page, sub: current.sub }; },
    titleOf: titleOf,
    onChange: function (fn) { listeners.push(fn); }
  };
})(window.XJ = window.XJ || {});