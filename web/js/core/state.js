/* core/state.js — 四层状态：device(真实) / config(已保存) / draft(未保存) / preview(仅展示)。 */
(function (XJ) {
  'use strict';

  var api = XJ.api;

  var state = {
    ready: false,
    error: '',
    mode: 'mock',
    device: null,      // machine.status() 的 device/battery/thermal/caps
    config: null,
    draft: Object.create(null),
    preview: { rearSoc: 82, rearCharging: true, rearPlaying: true },
    busy: Object.create(null),
    diag: null,
    log: null
  };

  var listeners = [];

  function emit(kind, detail) {
    listeners.forEach(function (fn) {
      try {
        fn(kind, detail);
      } catch (e) {
        console.error('[state] listener failed', e);
      }
    });
  }

  function subscribe(fn) {
    listeners.push(fn);
    return function () {
      listeners = listeners.filter(function (item) { return item !== fn; });
    };
  }

  function clone(value) {
    return value == null ? value : JSON.parse(JSON.stringify(value));
  }

  /* --------------------------------------------------------- 路径读写 */
  function getPath(obj, path) {
    if (!obj) return undefined;
    var parts = path.split('.');
    var cur = obj;
    for (var i = 0; i < parts.length; i++) {
      if (cur == null) return undefined;
      cur = cur[parts[i]];
    }
    return cur;
  }

  function setPath(obj, path, value) {
    var parts = path.split('.');
    var cur = obj;
    for (var i = 0; i < parts.length - 1; i++) {
      if (cur[parts[i]] == null || typeof cur[parts[i]] !== 'object') cur[parts[i]] = {};
      cur = cur[parts[i]];
    }
    cur[parts[parts.length - 1]] = value;
    return obj;
  }

  /** 显示值：草稿优先，其次已保存配置 */
  function value(path) {
    var draft = state.draft[path];
    if (draft !== undefined) return draft;
    return getPath(state.config, path);
  }

  function hasDraft(path) {
    return state.draft[path] !== undefined;
  }

  function draftCount() {
    return Object.keys(state.draft).length;
  }

  function setDraft(path, next) {
    var saved = getPath(state.config, path);
    if (JSON.stringify(saved) === JSON.stringify(next)) delete state.draft[path];
    else state.draft[path] = next;
    emit('draft', path);
  }

  function clearDraft(path) {
    if (path == null) state.draft = Object.create(null);
    else delete state.draft[path];
    emit('draft', path);
  }

  /* ------------------------------------------------------------ 加载 */
  function load() {
    return Promise.all([api.status(), api.configGet(), api.rearGet()])
      .then(function (results) {
        var status = results[0];
        var config = results[1];
        var rear = results[2];

        if (!status.ok) throw new Error(status.err || '状态读取失败');
        if (!config.ok) throw new Error(config.err || '配置读取失败');

        state.device = status.data;
        state.config = config.data;
        state.mode = (status.data && status.data.mode) || 'mock';
        if (rear.ok && rear.data) {
          setPath(state.config, 'rear.supported', rear.data.supported !== false);
        }
        state.ready = true;
        state.error = '';
        emit('load');
        return state;
      })
      .catch(function (err) {
        state.ready = true;
        state.error = String(err && err.message ? err.message : err);
        emit('error', state.error);
        return state;
      });
  }

  /** 只刷新设备读数（轮询用），不动配置与草稿 */
  function refresh() {
    return api.status().then(function (res) {
      if (res.ok) {
        state.device = res.data;
        emit('device');
      }
      return res;
    });
  }

  /* ------------------------------------------------- 提交草稿（部分成功可见） */
  function commit(paths) {
    var keys = paths && paths.length ? paths : Object.keys(state.draft);
    if (!keys.length) return Promise.resolve({ applied: [], rejected: [] });

    var patch = Object.create(null);
    keys.forEach(function (key) {
      patch[key] = state.draft[key];
    });

    keys.forEach(function (key) {
      state.busy[key] = true;
    });
    emit('busy');

    return api.configSet(patch).then(function (res) {
      keys.forEach(function (key) { delete state.busy[key]; });

      if (!res.ok) {
        emit('busy');
        return { ok: false, err: res.err || '保存失败', applied: [], rejected: keys.map(function (key) {
          return { key: key, reason: res.err || '保存失败' };
        }) };
      }

      var applied = (res.data && res.data.applied) || [];
      var rejected = (res.data && res.data.rejected) || [];

      applied.forEach(function (key) {
        setPath(state.config, key, patch[key]);
        // 保存期间用户可能又改了同一个键：只有草稿仍是本次快照时才清除，
        // 否则保留新输入并继续标记为未保存，避免静默丢弃。
        if (JSON.stringify(state.draft[key]) === JSON.stringify(patch[key])) {
          delete state.draft[key];
        }
      });
      rejected.forEach(function (item) {
        if (JSON.stringify(state.draft[item.key]) === JSON.stringify(patch[item.key])) {
          delete state.draft[item.key];
        }
      });

      emit('busy');
      emit('commit', { applied: applied, rejected: rejected });
      return { ok: rejected.length === 0, applied: applied, rejected: rejected };
    });
  }

  /** 应用意图：配置已保存 ≠ 已生效，这里只拿真实结果 */
  function apply(intent) {
    var key = intent && intent.target;
    if (key) {
      state.busy[key] = true;
      emit('busy');
    }
    return api.apply(intent).then(function (res) {
      if (key) delete state.busy[key];
      emit('busy');
      return res;
    });
  }

  function isBusy(key) {
    if (key) return !!state.busy[key];
    return Object.keys(state.busy).length > 0;
  }

  XJ.state = {
    data: state,
    subscribe: subscribe,
    load: load,
    refresh: refresh,
    value: value,
    getPath: getPath,
    setPath: setPath,
    setDraft: setDraft,
    clearDraft: clearDraft,
    hasDraft: hasDraft,
    draftCount: draftCount,
    commit: commit,
    apply: apply,
    isBusy: isBusy,
    clone: clone
  };
})(window.XJ = window.XJ || {});