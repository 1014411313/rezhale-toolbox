/* pages/scenes.js — 温控与场景：场景策略(main) / 旁路供电(bypass) / 游戏场景(game)。
 * 只用 ui.* 与 u.el；显示值一律 ctx.draft()，编辑一律 ctx.actions.setDraft()。 */
(function (XJ) {
  'use strict';

  var u = XJ.util;
  var ui = XJ.ui;

  /* ------------------------------------------------------------ 常量与映射 */
  var MODE_CODES = ['stock', 'unlimited', 'level_1', 'level_2', 'level_3', 'level_4', 'level_5'];

  var MODE_LABEL = {
    stock: '系统默认',
    unlimited: '无限制',
    level_1: '一档',
    level_2: '二档',
    level_3: '三档',
    level_4: '四档',
    level_5: '五档'
  };

  /* 契约注释写 level1..level5，api/参考实现用 level_1..level_5；两者都认 */
  function canonMode(value) {
    if (typeof value !== 'string') return '';
    var hit = /^level[_-]?([1-5])$/i.exec(value);
    return hit ? 'level_' + hit[1] : value;
  }

  function labelMode(value) {
    if (value == null || value === '') return '未读取';
    var key = canonMode(value);
    return MODE_LABEL[key] || key;
  }

  function modeItems(codes) {
    return codes.map(function (code) {
      return { label: MODE_LABEL[code], value: code };
    });
  }

  var MODE_ITEMS = modeItems(MODE_CODES);              /* 系统默认 + 无限制 + 1..5 */
  var LEVEL_ITEMS = modeItems(MODE_CODES.slice(1));    /* 无限制 + 1..5 */
  var FIVE_LEVEL_ITEMS = modeItems(MODE_CODES.slice(2)); /* 1..5 */

  var FPS_ITEMS = [
    { label: '不改', value: 0, hint: '保持系统当前刷新率' },
    { label: '60 Hz', value: 60 },
    { label: '90 Hz', value: 90 },
    { label: '120 Hz', value: 120 }
  ];

  var BYPASS_MODE_ITEMS = [
    { label: '关闭', value: 'off' },
    { label: '手动', value: 'manual' },
    { label: '自动', value: 'auto' }
  ];

  var MAIN_KEYS = [
    'thermal.enabled',
    'thermal.mode',
    'scene.charge.enabled',
    'scene.charge.screenOn',
    'scene.charge.screenOff',
    'scene.schedule.enabled',
    'scene.schedule.from',
    'scene.schedule.to',
    'scene.schedule.level',
    'boost.triple'
  ];

  var BYPASS_KEYS = [
    'bypass.mode',
    'bypass.tempOn',
    'bypass.tempOff',
    'bypass.socThreshold',
    'bypass.currentA'
  ];

  var GAME_KEYS = [
    'scene.game.enabled',
    'scene.game.level',
    'scene.game.apps',
    'scene.game.fps',
    'scene.game.bypass'
  ];

  var PKG_RE = /^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$/;

  /* ---------------------------------------------------------------- 小工具 */
  function thermalCap(ctx) {
    var caps = (ctx.state.device && ctx.state.device.caps) || {};
    var value = caps.thermal;
    if (value === true) return { ok: true, text: '温控节点可读', kind: 'good' };
    if (value === false) return { ok: false, text: '温控不可用', kind: 'bad' };
    return { ok: null, text: '能力未读取', kind: 'warn' };
  }

  function capBlocks(cap) {
    if (cap.ok === true) return '';
    if (cap.ok === false) return '温控节点不可用：只能查看，不能写入配置。';
    return '温控能力未读取：无法确认写入是否可用，已禁用保存。';
  }

  function msgLine() {
    var node = u.el('div.note');
    node.setAttribute('aria-live', 'polite');
    return node;
  }

  function setMsg(node, text, kind) {
    if (!node) return;
    node.textContent = text || '';
    node.className = kind === 'bad' ? 'warning danger'
      : kind === 'warn' ? 'warning'
        : 'note';
  }

  function toggleNode(host, node, show) {
    if (!host || !node) return;
    var inside = host.contains(node);
    if (show && !inside) host.appendChild(node);
    else if (!show && inside) host.removeChild(node);
  }

  /**
   * 数字输入：允许跨分钟的键盘输入，失焦时收敛到 min..max。
   * opts: {label,path,min,max,digits,value,write,onState}
   */
  function numberField(opts) {
    var digits = opts.digits || 0;
    var pow = Math.pow(10, digits);
    var current = opts.value;
    var field = { invalid: false };

    function round(n) {
      if (n == null || !isFinite(n)) return current;
      return Math.round(n * pow) / pow;
    }

    function apply(n) {
      current = n;
      opts.write(n);
    }

    var wrap = u.el('div');
    wrap.appendChild(u.el('label', { text: opts.label }));

    var input = ui.input({
      type: 'number',
      min: opts.min,
      max: opts.max,
      value: current == null ? '' : String(current),
      label: opts.label,
      onInput: function (raw) {
        var text = String(raw == null ? '' : raw).trim();
        var n = Number(text);
        var ok = text !== '' && isFinite(n) && n >= opts.min && n <= opts.max;
        field.invalid = !ok;
        if (ok && text !== '') apply(n);
        if (opts.onState) opts.onState(field);
      },
      onChange: function (raw) {
        var text = String(raw == null ? '' : raw).trim();
        var n = Number(text);
        if (text === '' || !isFinite(n)) {
          input.value = current == null ? '' : String(current);
        } else {
          n = round(Math.min(opts.max, Math.max(opts.min, n)));
          if (n !== current) apply(n);
          input.value = String(n);
        }
        field.invalid = false;
        if (opts.onState) opts.onState(field);
      }
    });
    if (opts.digits) input.setAttribute('step', String(1 / pow));
    wrap.appendChild(input);

    field.wrap = wrap;
    field.input = input;
    field.value = function () { return current; };
    return field;
  }

  function numOr(ctx, path, fallback) {
    var raw = ctx.draft(path);
    var n = Number(raw);
    return raw == null || raw === '' || !isFinite(n) ? fallback : n;
  }

  /* -------------------------------------------------------------- 页面注册 */
  XJ.pages = XJ.pages || {};
  XJ.pages.scenes = {
    id: 'scenes',
    title: '温控',

    mount: function (host, ctx) {
      var page = ui.page('温控与场景');
      host.appendChild(page.root);

      var sub = ctx.route.sub || 'main';

      page.body.appendChild(
        ui.segmented({
          items: [
            { label: '场景策略', value: 'main' },
            { label: '旁路供电', value: 'bypass' },
            { label: '游戏场景', value: 'game' }
          ],
          value: sub,
          onChange: function (value) {
            if (value === sub) return;
            ctx.router.replace('scenes', value);
          }
        })
      );

      var body = u.el('div');
      page.body.appendChild(body);

      var openSheet = null;      /* 当前弹出的底部弹层 */
      var running = false;       /* 本页正在提交/应用 */
      var appsCache = null;      /* {ok, apps:[], err} */
      var dirtyWatcher = null;   /* 未保存计数刷新 */

      var cap = thermalCap(ctx);

      /* ------------------------------------------------------ 写盘通用流程 */
      /* 保存流程：commit(keys) → 成功才 apply(intent)；失败保留输入并给原因 */
      function runWrite(opts) {
        if (running) return;
        if (opts.busy && opts.busy()) return;
        var why = opts.validate ? opts.validate() : '';
        if (why) {
          setMsg(opts.msg, why, cap.ok === false ? 'bad' : 'warn');
          ui.toast(why, 'warn');
          return;
        }

        var keys = opts.keys ? opts.keys() : [];
        var intent = opts.apply ? opts.apply() : null;
        var snapshot = Object.create(null);
        keys.forEach(function (key) { snapshot[key] = ctx.draft(key); });

        var committed = false;
        running = true;
        opts.begin('执行中…');

        function done() {
          if (!running) return;
          running = false;
          opts.end();
        }

        function restore() {
          Object.keys(snapshot).forEach(function (key) {
            ctx.actions.setDraft(key, snapshot[key]);
          });
        }

        ctx.actions.commit(keys)
          .then(function (res) {
            var rejected = (res && res.rejected) || [];
            if (!res || res.ok === false || rejected.length) {
              restore();
              done();
              var reason = rejected.length
                ? rejected.map(function (item) {
                  return (item.key || '配置') + '：' + (item.reason || '被拒绝');
                }).join('；')
                : ((res && res.err) || '保存失败');
              setMsg(opts.msg, '保存失败，输入已保留：' + reason, 'bad');
              ui.toast('保存失败：' + reason, 'err');
              return;
            }

            committed = true;

            if (!intent) {
              done();
              setMsg(opts.msg, '配置已保存。' + (opts.savedNote || '是否生效取决于控制层。'), 'warn');
              ui.toast('配置已保存', 'ok');
              return;
            }

            opts.begin('应用中…');
            setMsg(opts.msg, '配置已保存，正在下发应用意图…', 'warn');
            return ctx.actions.apply(intent).then(function (ar) {
              done();
              var data = (ar && ar.data) || {};
              if (!ar || !ar.ok) {
                setMsg(opts.msg,
                  '已保存，但应用失败：' + ((ar && ar.err) || '原因未返回') + '。配置已保留，可稍后重新点应用。', 'bad');
                ui.toast('应用失败', 'err');
              } else if (data.accepted === false) {
                setMsg(opts.msg, '已保存，应用被拒绝：' + (data.reason || '原因未返回') + '。', 'bad');
                ui.toast('应用被拒绝', 'err');
              } else if (data.pending) {
                setMsg(opts.msg,
                  '已保存，未生效：控制层未接入' + (data.reason ? '（' + data.reason + '）' : '') + '。', 'warn');
                ui.toast('已保存，未生效：控制层未接入', 'warn');
              } else {
                setMsg(opts.msg, '已保存，并已下发应用意图（目标 '
                  + (opts.applyLabel || intent.target) + '）。', 'ok');
                ui.toast('已保存并应用', 'ok');
              }
            });
          })
          .catch(function (err) {
            if (!committed) restore();
            done();
            setMsg(opts.msg, '执行出错：' + err + '。输入已保留，可重试。', 'bad');
            ui.toast('执行出错', 'err');
          });
      }

      function makeDirtyWatcher(node, keys) {
        return function () {
          var count = 0;
          keys.forEach(function (key) { if (ctx.hasDraft(key)) count += 1; });
          node.textContent = count
            ? '有 ' + count + ' 项修改尚未保存。'
            : '当前没有未保存的修改。';
        };
      }

      /* ============================================================ main */
      function renderMain() {
        body.replaceChildren();

        var dev = ctx.state.device || {};
        var thermal = dev.thermal || {};

        /* ---------- 范围 ---------- */
        var scope = ui.card({ title: '范围', badge: { text: cap.text, kind: cap.kind } });
        scope.appendChild(ui.statline('当前生效档位', thermal.mode ? labelMode(thermal.mode) : '未读取'));
        scope.appendChild(ui.statline('旁路供电', thermal.bypassActive === true
          ? '已生效'
          : thermal.bypassActive === false ? '未生效' : '未读取'));
        scope.appendChild(u.el('div.note', {
          text: '这两行读的是设备当前生效值；下面各卡的修改只是草稿，保存并应用后才会写入配置。'
        }));
        body.appendChild(scope);

        /* ---------- 场景引擎 ---------- */
        var engine = ui.card({ title: '场景引擎', compact: true });
        engine.appendChild(ui.row({
          title: '启用场景引擎',
          desc: '按充电、定时、游戏场景自动切换温控档位；关闭后只使用普通档位',
          control: ui.toggle({
            checked: ctx.draft('thermal.enabled') === true,
            label: '启用场景引擎',
            onChange: function (on) {
              ctx.actions.setDraft('thermal.enabled', on);
              sync();
            }
          })
        }));
        body.appendChild(engine);

        /* ---------- 普通场景 ---------- */
        var normal = ui.card({ title: '普通场景' });
        normal.appendChild(u.el('div.row-desc', { text: '不在充电、定时窗口或游戏内时使用的档位。' }));
        normal.appendChild(ui.chips({
          items: MODE_ITEMS,
          value: canonMode(ctx.draft('thermal.mode')),
          onChange: function (value) {
            ctx.actions.setDraft('thermal.mode', value);
            sync();
          }
        }));
        body.appendChild(normal);

        /* ---------- 充电场景 ---------- */
        var charge = ui.card({ title: '充电场景' });
        charge.appendChild(ui.row({
          title: '启用充电场景',
          desc: '充电时套用单独档位，减少充电温升',
          control: ui.toggle({
            checked: ctx.draft('scene.charge.enabled') === true,
            label: '启用充电场景',
            onChange: function (on) {
              ctx.actions.setDraft('scene.charge.enabled', on);
              sync();
            }
          })
        }));
        charge.appendChild(u.el('div.row-title', { text: '亮屏充电档位' }));
        charge.appendChild(ui.chips({
          items: LEVEL_ITEMS,
          value: canonMode(ctx.draft('scene.charge.screenOn')),
          onChange: function (value) {
            ctx.actions.setDraft('scene.charge.screenOn', value);
            sync();
          }
        }));
        charge.appendChild(u.el('div.row-title', { text: '息屏充电档位' }));
        charge.appendChild(ui.chips({
          items: FIVE_LEVEL_ITEMS,
          value: canonMode(ctx.draft('scene.charge.screenOff')),
          onChange: function (value) {
            ctx.actions.setDraft('scene.charge.screenOff', value);
            sync();
          }
        }));
        charge.appendChild(u.el('div.note', {
          text: '亮屏可选「无限制」，息屏只提供一档到五档；未选中的档位不会写入。'
        }));
        body.appendChild(charge);

        /* ---------- 定时窗口 ---------- */
        var fields = [];
        function fieldState() { sync(); }

        var schedule = ui.card({ title: '定时窗口' });
        schedule.appendChild(ui.row({
          title: '启用定时窗口',
          desc: '在指定小时区间内套用固定档位',
          control: ui.toggle({
            checked: ctx.draft('scene.schedule.enabled') === true,
            label: '启用定时窗口',
            onChange: function (on) {
              ctx.actions.setDraft('scene.schedule.enabled', on);
              sync();
            }
          })
        }));

        var pair = u.el('div.pair');
        var fromField = numberField({
          label: '开始（时）',
          min: 0,
          max: 23,
          digits: 0,
          value: numOr(ctx, 'scene.schedule.from', 0),
          write: function (n) { ctx.actions.setDraft('scene.schedule.from', n); },
          onState: fieldState
        });
        var toField = numberField({
          label: '结束（时）',
          min: 0,
          max: 23,
          digits: 0,
          value: numOr(ctx, 'scene.schedule.to', 0),
          write: function (n) { ctx.actions.setDraft('scene.schedule.to', n); },
          onState: fieldState
        });
        fields.push(fromField, toField);
        pair.appendChild(fromField.wrap);
        pair.appendChild(toField.wrap);
        schedule.appendChild(pair);

        schedule.appendChild(u.el('div.note', {
          text: '单位是 24 小时制的小时（0–23），允许跨零点，例如 23 → 7 表示 23 点到次日 7 点；起止相同表示窗口不生效。'
        }));

        schedule.appendChild(u.el('div.row-title', { text: '窗口内档位' }));
        schedule.appendChild(ui.chips({
          items: LEVEL_ITEMS,
          value: canonMode(ctx.draft('scene.schedule.level')),
          onChange: function (value) {
            ctx.actions.setDraft('scene.schedule.level', value);
            sync();
          }
        }));
        body.appendChild(schedule);

        /* ---------- 游戏加速（系统属性） ---------- */
        var boost = ui.card({ title: '游戏加速' });
        boost.appendChild(ui.row({
          title: '开启游戏加速',
          desc: '写入系统属性 debug.game.video.support / debug.game.video.speed，交给系统游戏加速通路',
          control: ui.toggle({
            checked: ctx.draft('boost.triple') === true,
            label: '开启游戏加速',
            onChange: function (on) {
              ctx.actions.setDraft('boost.triple', on);
              sync();
            }
          })
        }));
        boost.appendChild(u.el('div.note', {
          text: '这一项改的是系统属性，不经过 K5 控制层；是否真正生效取决于机型属性支持。'
        }));
        body.appendChild(boost);

        /* ---------- 二级入口 ---------- */
        var entries = ui.card({ title: '更多场景', compact: true });
        entries.appendChild(ui.row({
          title: '旁路供电',
          desc: '边充边用时绕过电池，降低充电发热',
          control: ui.button({
            text: '进入',
            kind: 'secondary',
            onClick: function () { ctx.router.replace('scenes', 'bypass'); }
          })
        }));
        entries.appendChild(ui.row({
          title: '游戏场景',
          desc: '游戏档位、刷新率与游戏应用名单',
          last: true,
          control: ui.button({
            text: '进入',
            kind: 'secondary',
            onClick: function () { ctx.router.replace('scenes', 'game'); }
          })
        }));
        body.appendChild(entries);

        /* ---------- 写入方式 ---------- */
        var write = ui.card({ title: '写入方式' });
        write.appendChild(u.el('div.note', {
          text: '配置保存 ≠ 硬件生效：点下面的按钮会先把草稿写入配置（commit），写入成功后才下发一次 '
            + 'apply({target:"thermal.mode"})。保存过程中按钮显示「执行中」且不可重复点击。'
        }));
        var msg = msgLine();
        var btn = ui.button({
          text: '保存并应用',
          kind: 'primary',
          wide: true,
          onClick: function () { runWrite(spec()); }
        });
        var dirtyLine = u.el('div.note');
        write.appendChild(btn);
        write.appendChild(msg);
        write.appendChild(dirtyLine);
        body.appendChild(write);

        function validate() {
          var blocked = capBlocks(cap);
          if (blocked) return blocked;
          var bad = fields.some(function (field) { return field.invalid; });
          if (bad) return '定时窗口的开始/结束必须是 0–23 的整数小时。';
          return '';
        }

        function sync() {
          var why = validate();
          btn.textContent = running ? btn.dataset.stage || '执行中…' : '保存并应用';
          btn.disabled = running || !!why;
          if (!running && why) setMsg(msg, why, cap.ok === false ? 'bad' : 'warn');
        }

        function spec() {
          return {
            msg: msg,
            keys: function () {
              return MAIN_KEYS.filter(function (key) { return ctx.hasDraft(key); });
            },
            validate: validate,
            apply: function () {
              return {
                target: 'thermal.mode',
                value: canonMode(ctx.draft('thermal.mode')) || 'stock'
              };
            },
            applyLabel: '温控档位 thermal.mode',
            busy: function () { return running; },
            begin: function (text) {
              btn.dataset.stage = text;
              btn.textContent = text;
              btn.disabled = true;
            },
            end: sync
          };
        }

        dirtyWatcher = makeDirtyWatcher(dirtyLine, MAIN_KEYS);
        dirtyWatcher();
        sync();
        if (capBlocks(cap)) setMsg(msg, capBlocks(cap), cap.ok === false ? 'bad' : 'warn');
        XJ.glass.schedule();
      }

      /* ========================================================== bypass */
      function renderBypass() {
        body.replaceChildren();

        var thermal = (ctx.state.device && ctx.state.device.thermal) || {};
        var active = thermal.bypassActive;

        var head = ui.card({
          title: '旁路供电',
          badge: {
            text: active === true ? '已生效' : active === false ? '未生效' : '未读取',
            kind: active === true ? 'good' : active === false ? 'plain' : 'warn'
          },
          sub: '充电电流绕过电池直接供给系统'
        });
        if (active === true) {
          head.appendChild(u.el('div.note', { text: '设备读数显示旁路当前已生效。' }));
        } else if (active === false) {
          head.appendChild(u.el('div.note', { text: '设备读数显示旁路当前未生效；配置生效与否以此为准，不以保存成功为准。' }));
        } else {
          head.appendChild(u.el('div.note', { text: '未读取到旁路生效状态：不能确认是否生效。' }));
        }
        body.appendChild(head);

        var fields = [];

        /* ---------- 模式 ---------- */
        var modeCard = ui.card({ title: '模式' });
        modeCard.appendChild(ui.chips({
          items: BYPASS_MODE_ITEMS,
          value: ctx.draft('bypass.mode') || 'off',
          onChange: function (value) {
            ctx.actions.setDraft('bypass.mode', value);
            syncMode();
            sync();
          }
        }));

        var manualNote = u.el('div.warning', {
          text: '手动模式只降低充电电流：降低电流不等同断开电池。电流降到很低也不代表电池被物理断开，仍需关注温升与电量。'
        });
        var offNote = u.el('div.note', {
          text: '关闭：充电电流与充电路径完全交回系统，不做任何干预。'
        });

        var autoBox = u.el('div');
        autoBox.appendChild(u.el('div.note', {
          text: '自动模式：温度高于「开启温度」时进入旁路，低于「关闭温度」后退出；电量达到阈值也不再旁路。'
            + '允许范围：开启 20–60℃、关闭 10–59℃、阈值 0–100%、电流 0.1–2.0A（步进 0.1）。'
        }));

        var pairA = u.el('div.pair');
        var onField = numberField({
          label: '开启温度（℃）',
          min: 20,
          max: 60,
          digits: 1,
          value: numOr(ctx, 'bypass.tempOn', 42),
          write: function (n) { ctx.actions.setDraft('bypass.tempOn', n); },
          onState: function () { syncLink(); sync(); }
        });
        var offField = numberField({
          label: '关闭温度（℃）',
          min: 10,
          max: 59,
          digits: 1,
          value: numOr(ctx, 'bypass.tempOff', 39),
          write: function (n) { ctx.actions.setDraft('bypass.tempOff', n); },
          onState: function () { syncLink(); sync(); }
        });
        fields.push(onField, offField);
        pairA.appendChild(onField.wrap);
        pairA.appendChild(offField.wrap);
        autoBox.appendChild(pairA);

        var pairB = u.el('div.pair');
        var socField = numberField({
          label: '电量阈值（%）',
          min: 0,
          max: 100,
          digits: 0,
          value: numOr(ctx, 'bypass.socThreshold', 80),
          write: function (n) { ctx.actions.setDraft('bypass.socThreshold', n); },
          onState: function () { sync(); }
        });
        var ampField = numberField({
          label: '旁路电流（A）',
          min: 0.1,
          max: 2,
          digits: 1,
          value: numOr(ctx, 'bypass.currentA', 0.5),
          write: function (n) { ctx.actions.setDraft('bypass.currentA', n); },
          onState: function () { sync(); }
        });
        fields.push(socField, ampField);
        pairB.appendChild(socField.wrap);
        pairB.appendChild(ampField.wrap);
        autoBox.appendChild(pairB);

        var linkMsg = u.el('div.warning danger');
        autoBox.appendChild(linkMsg);

        modeCard.appendChild(manualNote);
        modeCard.appendChild(offNote);
        modeCard.appendChild(autoBox);
        body.appendChild(modeCard);

        /* ---------- 写入方式 ---------- */
        var write = ui.card({ title: '写入方式' });
        write.appendChild(u.el('div.note', {
          text: '点「保存并应用」先写入配置（commit），成功后才下发 apply({target:"bypass.mode"})；'
            + '保存过程中按钮显示「执行中」，不可重复点击。'
        }));
        var msg = msgLine();
        var btn = ui.button({
          text: '保存并应用',
          kind: 'primary',
          wide: true,
          onClick: function () { runWrite(spec()); }
        });
        var dirtyLine = u.el('div.note');
        write.appendChild(btn);
        write.appendChild(msg);
        write.appendChild(dirtyLine);
        body.appendChild(write);

        function effectiveMode() {
          return ctx.draft('bypass.mode') || 'off';
        }

        function syncMode() {
          var mode = effectiveMode();
          toggleNode(modeCard, manualNote, mode === 'manual');
          toggleNode(modeCard, offNote, mode === 'off');
          toggleNode(modeCard, autoBox, mode === 'auto');
        }

        function linkOk() {
          var on = onField.value();
          var off = offField.value();
          return off < on;
        }

        function syncLink() {
          var show = effectiveMode() === 'auto' && !linkOk();
          linkMsg.textContent = '关闭温度（' + offField.value() + '℃）必须低于开启温度（'
            + onField.value() + '℃），当前不满足，已禁用保存。';
          toggleNode(autoBox, linkMsg, show);
        }

        function validate() {
          var blocked = capBlocks(cap);
          if (blocked) return blocked;
          var bad = fields.some(function (field) { return field.invalid; });
          if (bad) return '参数超出允许范围：温度 20–60℃ / 10–59℃，阈值 0–100%，电流 0.1–2.0A。';
          if (effectiveMode() === 'auto' && !linkOk()) {
            return '联动校验未通过：关闭温度必须低于开启温度。';
          }
          return '';
        }

        function sync() {
          var why = validate();
          btn.textContent = running ? btn.dataset.stage || '执行中…' : '保存并应用';
          btn.disabled = running || !!why;
          if (!running && why) setMsg(msg, why, cap.ok === false ? 'bad' : 'warn');
        }

        function spec() {
          return {
            msg: msg,
            keys: function () {
              return BYPASS_KEYS.filter(function (key) { return ctx.hasDraft(key); });
            },
            validate: validate,
            apply: function () {
              return { target: 'bypass.mode', value: effectiveMode() };
            },
            applyLabel: '旁路模式 bypass.mode',
            busy: function () { return running; },
            begin: function (text) {
              btn.dataset.stage = text;
              btn.textContent = text;
              btn.disabled = true;
            },
            end: sync
          };
        }

        syncMode();
        syncLink();
        dirtyWatcher = makeDirtyWatcher(dirtyLine, BYPASS_KEYS);
        dirtyWatcher();
        sync();
        if (capBlocks(cap)) setMsg(msg, capBlocks(cap), cap.ok === false ? 'bad' : 'warn');
        XJ.glass.schedule();
      }

      /* ============================================================ game */
      function renderGame() {
        body.replaceChildren();

        /* ---------- 开关 ---------- */
        var toggles = ui.card({ title: '游戏场景', compact: true });
        toggles.appendChild(ui.row({
          title: '启用游戏场景',
          desc: '检测到名单内的游戏在前台时套用下方档位',
          control: ui.toggle({
            checked: ctx.draft('scene.game.enabled') === true,
            label: '启用游戏场景',
            onChange: function (on) {
              ctx.actions.setDraft('scene.game.enabled', on);
              sync();
            }
          })
        }));
        toggles.appendChild(ui.row({
          title: '游戏内旁路供电',
          desc: '游戏时进入旁路，减少边充边玩的充电发热',
          last: true,
          control: ui.toggle({
            checked: ctx.draft('scene.game.bypass') === true,
            label: '游戏内旁路供电',
            onChange: function (on) {
              ctx.actions.setDraft('scene.game.bypass', on);
              sync();
            }
          })
        }));
        body.appendChild(toggles);

        /* ---------- 档位与刷新率 ---------- */
        var levelCard = ui.card({ title: '游戏档位' });
        levelCard.appendChild(u.el('div.row-title', { text: '温控档位' }));
        levelCard.appendChild(ui.chips({
          items: LEVEL_ITEMS,
          value: canonMode(ctx.draft('scene.game.level')),
          onChange: function (value) {
            ctx.actions.setDraft('scene.game.level', value);
            sync();
          }
        }));
        levelCard.appendChild(u.el('div.row-title', { text: '屏幕刷新率' }));
        levelCard.appendChild(ui.chips({
          items: FPS_ITEMS,
          value: numOr(ctx, 'scene.game.fps', 0),
          onChange: function (value) {
            ctx.actions.setDraft('scene.game.fps', Number(value));
            sync();
          }
        }));
        levelCard.appendChild(u.el('div.note', {
          text: '「不改」保持系统当前刷新率；切换是否真正生效取决于机型与系统显示服务。'
        }));
        body.appendChild(levelCard);

        /* ---------- 游戏应用 ---------- */
        var appsCard = ui.card({
          title: '游戏应用',
          side: ui.button({
            text: '选择应用',
            kind: 'secondary',
            onClick: function () { openAppsSheet(paintApps); }
          })
        });
        var appsSummary = u.el('div.note');
        var appsList = u.el('div.list');
        appsCard.appendChild(appsSummary);
        appsCard.appendChild(appsList);
        body.appendChild(appsCard);

        /* ---------- 写入方式 ---------- */
        var write = ui.card({ title: '写入方式' });
        write.appendChild(u.el('div.note', {
          text: '游戏场景只写配置（commit）：场景引擎下次识别到游戏时读取。当前控制层未接入，保存不等于已生效。'
        }));
        var msg = msgLine();
        var btn = ui.button({
          text: '保存配置',
          kind: 'primary',
          wide: true,
          onClick: function () { runWrite(spec()); }
        });
        var dirtyLine = u.el('div.note');
        write.appendChild(btn);
        write.appendChild(msg);
        write.appendChild(dirtyLine);
        body.appendChild(write);

        function appsValue() {
          var list = ctx.draft('scene.game.apps');
          return Array.isArray(list) ? list.slice() : [];
        }

        function labelOf(pkg) {
          if (appsCache && appsCache.ok) {
            var hit = appsCache.apps.filter(function (app) { return app.pkg === pkg; })[0];
            if (hit && hit.label) return hit.label;
          }
          return pkg;
        }

        function paintApps() {
          var list = appsValue();
          appsSummary.textContent = list.length
            ? '已选 ' + list.length + ' 个应用：前台运行时套用上方档位。'
            : '还没有选择游戏应用；名单为空时游戏场景不会触发。';

          appsList.replaceChildren();
          if (!list.length) {
            appsList.appendChild(ui.empty('未添加任何游戏应用。点右上角「选择应用」添加，或手动输入完整包名。'));
            return;
          }
          list.forEach(function (pkg) {
            var btnRow = u.el('button', { type: 'button' });
            btnRow.appendChild(u.el('span', { text: labelOf(pkg) }));
            btnRow.appendChild(u.el('small', { text: pkg }));
            btnRow.addEventListener('click', function () {
              var at = list.indexOf(pkg);
              if (at < 0) return;
              var next = list.slice();
              next.splice(at, 1);
              ctx.actions.setDraft('scene.game.apps', next);
              paintApps();
              sync();
              ui.toast('已移出草稿：' + pkg, 'info');
            });
            appsList.appendChild(btnRow);
          });
          appsList.appendChild(u.el('div.note', { text: '点任意一行的应用可移出名单（写入草稿，保存后生效）。' }));
        }

        function validate() {
          var blocked = capBlocks(cap);
          if (blocked) return blocked;
          return '';
        }

        function sync() {
          var why = validate();
          btn.textContent = running ? btn.dataset.stage || '执行中…' : '保存配置';
          btn.disabled = running || !!why;
          if (!running && why) setMsg(msg, why, cap.ok === false ? 'bad' : 'warn');
        }

        function spec() {
          return {
            msg: msg,
            keys: function () {
              return GAME_KEYS.filter(function (key) { return ctx.hasDraft(key); });
            },
            validate: validate,
            apply: null,
            savedNote: '游戏场景与刷新率由控制层读取生效，当前控制层未接入，未生效。',
            busy: function () { return running; },
            begin: function (text) {
              btn.dataset.stage = text;
              btn.textContent = text;
              btn.disabled = true;
            },
            end: sync
          };
        }

        paintApps();
        dirtyWatcher = makeDirtyWatcher(dirtyLine, GAME_KEYS);
        dirtyWatcher();
        sync();
        if (capBlocks(cap)) setMsg(msg, capBlocks(cap), cap.ok === false ? 'bad' : 'warn');
        XJ.glass.schedule();
      }

      /* -------------------------------------------------- 游戏应用选择弹层 */
      function openAppsSheet(afterChange) {
        if (openSheet) return;

        var selected = (function () {
          var list = ctx.draft('scene.game.apps');
          return Array.isArray(list) ? list.slice() : [];
        })();
        var query = '';

        var wrap = u.el('div');
        var search = ui.input({
          type: 'text',
          placeholder: '搜索应用名称或包名',
          label: '搜索应用',
          onInput: function (value) {
            query = String(value || '');
            paint();
          }
        });
        wrap.appendChild(search);

        var countLine = u.el('div.note');
        wrap.appendChild(countLine);

        var holder = u.el('div.list');
        wrap.appendChild(holder);

        wrap.appendChild(u.el('div.row-title', { text: '手动添加包名' }));
        var manualMsg = u.el('div.note');
        var pkgInput = ui.input({
          type: 'text',
          placeholder: 'com.example.game',
          label: '完整包名',
          onInput: function () { setMsg(manualMsg, '', 'note'); }
        });
        wrap.appendChild(pkgInput);
        var addBtn = ui.button({
          text: '添加到已选',
          kind: 'secondary',
          wide: true,
          onClick: function () {
            var pkg = String(pkgInput.value || '').trim();
            if (!PKG_RE.test(pkg)) {
              setMsg(manualMsg, '包名格式不正确：需要类似 com.example.game 的完整包名。', 'bad');
              return;
            }
            if (selected.indexOf(pkg) < 0) selected.push(pkg);
            pkgInput.value = '';
            setMsg(manualMsg, '已添加 ' + pkg + '；点「完成」写入草稿。', 'warn');
            paint();
          }
        });
        wrap.appendChild(addBtn);
        wrap.appendChild(manualMsg);
        wrap.appendChild(u.el('div.note', {
          text: '列表来自系统已安装应用；空列表或读取失败时可手动输入包名。取消不会改动任何配置。'
        }));

        var sheet = ui.sheet({
          title: '选择游戏应用',
          body: wrap,
          actions: [
            { text: '取消', kind: 'secondary' },
            {
              text: '完成',
              kind: 'primary',
              onClick: function () {
                ctx.actions.setDraft('scene.game.apps', selected.slice());
                if (openSheet === sheet) openSheet = null;
                if (afterChange) afterChange();
                ui.toast(selected.length ? '已写入草稿：' + selected.length + ' 个应用' : '已清空游戏应用', 'ok');
              }
            }
          ]
        });
        openSheet = sheet;

        /* 弹层被取消/遮罩/Esc 关闭时清掉引用，避免卸载时残留 */
        var observer = new MutationObserver(function () {
          if (!document.body.contains(sheet.el)) {
            observer.disconnect();
            if (openSheet === sheet) openSheet = null;
          }
        });
        observer.observe(document.body, { childList: true });

        function updateCount() {
          countLine.textContent = '已选 ' + selected.length + ' 个应用。';
        }

        function matches(app) {
          var q = query.trim().toLowerCase();
          if (!q) return true;
          return String(app.label || '').toLowerCase().indexOf(q) >= 0
            || String(app.pkg || '').toLowerCase().indexOf(q) >= 0;
        }

        function paint() {
          updateCount();
          holder.replaceChildren();

          if (!appsCache) {
            holder.appendChild(ui.skeleton(4));
            return;
          }
          if (!appsCache.ok) {
            holder.appendChild(ui.empty(
              '应用列表读取失败：' + (appsCache.err || '原因未返回') + '。可直接手动输入包名。',
              '重试',
              load
            ));
            return;
          }
          var list = appsCache.apps.filter(matches);
          if (!list.length) {
            holder.appendChild(ui.empty(
              appsCache.apps.length
                ? '没有匹配「' + query + '」的应用。'
                : '系统没有返回可选应用。可在下方手动输入完整包名。'
            ));
            return;
          }
          list.forEach(function (app) {
            var on = selected.indexOf(app.pkg) >= 0;
            var row = u.el('button', { type: 'button', 'aria-pressed': String(on) });
            row.appendChild(u.el('span', { text: app.label || app.pkg }));
            row.appendChild(u.el('small', { text: app.pkg }));
            row.addEventListener('click', function () {
              var at = selected.indexOf(app.pkg);
              if (at >= 0) selected.splice(at, 1);
              else selected.push(app.pkg);
              row.setAttribute('aria-pressed', String(selected.indexOf(app.pkg) >= 0));
              updateCount();
            });
            holder.appendChild(row);
          });
        }

        function load() {
          appsCache = null;
          paint();
          ctx.api.appsList()
            .then(function (res) {
              if (res && res.ok && res.data) {
                appsCache = { ok: true, apps: (res.data.apps || []).slice() };
              } else {
                appsCache = { ok: false, err: (res && res.err) || '接口未返回数据', apps: [] };
              }
            })
            .catch(function (err) {
              appsCache = { ok: false, err: String(err), apps: [] };
            })
            .then(function () {
              paint();
            });
        }

        if (appsCache && appsCache.ok) paint();
        else load();
      }

      /* ---------------------------------------------------------- 渲染分发 */
      if (sub === 'bypass') renderBypass();
      else if (sub === 'game') renderGame();
      else renderMain();

      XJ.glass.schedule();

      var off = XJ.state.subscribe(function (kind) {
        if (kind !== 'draft' && kind !== 'commit' && kind !== 'load') return;
        if (dirtyWatcher) dirtyWatcher();
      });

      return {
        unmount: function () {
          off();
          dirtyWatcher = null;
          if (openSheet) {
            try { openSheet.close(); } catch (e) { /* 已关闭 */ }
            openSheet = null;
          }
        }
      };
    }
  };
})(window.XJ = window.XJ || {});