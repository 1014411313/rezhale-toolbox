/* pages/battery.js — 电池：充电功率（power）/ 电池管理（manage）/ DTBO 高级（dtbo）。
 *
 * 三层职责严格分开：
 *   显示 = ctx.draft(路径)（草稿优先，回落到已保存配置）
 *   编辑 = ctx.actions.setDraft（绝不直写 ctx.state.config）
 *   落地 = commit（写配置）+ apply（拿真实结果），pending 一律显示「已保存，未生效」
 */
(function (XJ) {
  'use strict';

  var u = XJ.util;
  var ui = XJ.ui;

  var SUBS = ['power', 'manage', 'dtbo'];

  var TARGET_LABEL = {
    'charge.power.enabled': '功率上限开关',
    'charge.power.target': '功率目标',
    'battery.unlock': '电池解容',
    'battery.pss': 'PSS 优先存储',
    'battery.freepps': '自由 PPS',
    'battery.cloudBlock': '云控屏蔽',
    'battery.fvGuard': '满充电压守护',
    'battery.cycleMask.enabled': '循环伪装开关',
    'battery.cycleMask.value': '伪装循环数值',
    'dtbo.image': '镜像文件'
  };

  function labelOf(key) {
    return TARGET_LABEL[key] || key;
  }

  function setText(node, text) {
    if (!node) return;
    var next = String(text == null ? '' : text);
    if (node.textContent !== next) node.textContent = next;
  }

  function setBadge(node, text, kind) {
    if (!node) return;
    setText(node, text);
    var cls = 'badge' + (kind ? ' ' + kind : '');
    if (node.className !== cls) node.className = cls;
  }

  function setToggle(node, checked) {
    if (!node) return;
    var next = String(!!checked);
    if (node.getAttribute('aria-checked') !== next) node.setAttribute('aria-checked', next);
  }

  function syncChips(wrap, value) {
    if (!wrap) return;
    Array.prototype.forEach.call(wrap.querySelectorAll('button'), function (btn) {
      var on = String(value) === String(btn.dataset.value);
      btn.setAttribute('aria-pressed', String(on));
      btn.setAttribute('aria-checked', String(on));
    });
  }

  function setStat(line, text) {
    if (!line) return;
    var strong = line.querySelector('strong');
    setText(strong, text);
  }

  function setBusy(btn, on, idleText) {
    if (!btn) return;
    btn.disabled = !!on;
    setText(btn, on ? '执行中' : idleText);
  }

  function sohKind(soh) {
    if (soh == null) return 'warn';
    if (soh >= 90) return 'good';
    if (soh >= 80) return 'warn';
    return 'bad';
  }

  /** core 的 ui.sheet/confirm 只接受 Node 作为 body（传字符串会 appendChild 报错），
   *  这里统一包一层；.sheet-body 的 white-space: pre-line 会被子元素继承，\n 仍能换行。 */
  function confirmBody(text) {
    return u.el('div', { text: text });
  }

  /** 结果反馈区：最新一条在最上面，最多保留 5 条 */
  function feedbackLog(holder) {
    var items = [];

    function render() {
      holder.replaceChildren();
      items.forEach(function (item) {
        if (item.kind === 'err') holder.appendChild(u.el('div.warning.danger', { text: item.text }));
        else if (item.kind === 'warn') holder.appendChild(u.el('div.warning', { text: item.text }));
        else holder.appendChild(u.el('div.note', { text: item.text }));
      });
      if (XJ.glass) XJ.glass.schedule();
    }

    return {
      add: function (kind, text) {
        items.unshift({ kind: kind, text: String(text) });
        if (items.length > 5) items.length = 5;
        render();
      },
      replace: function (list) {
        items = list || [];
        render();
      }
    };
  }

  /**
   * 第二步危险确认：必须逐字输入指定文本，「确认」按钮才可用。
   * 只复用 ui.sheet / ui.input / ui.button，不自定义样式。
   */
  function askTypedConfirm(opts) {
    return new Promise(function (resolve) {
      var done = false;
      var observer = null;
      var okBtn = null;

      function finish(value) {
        if (done) return;
        done = true;
        if (observer) observer.disconnect();
        resolve(value);
      }

      var input = ui.input({
        type: 'text',
        placeholder: opts.placeholder || opts.expect,
        label: opts.placeholder || opts.expect,
        onInput: function (value) {
          if (okBtn) okBtn.disabled = String(value).trim() !== opts.expect;
        }
      });

      var bodyNode = u.el('div');
      bodyNode.appendChild(u.el('div', { text: opts.lead || '' }));
      bodyNode.appendChild(input);

      var sheet = ui.sheet({
        title: opts.title || '二次确认',
        body: bodyNode,
        actions: [
          { text: '取消', kind: 'secondary', onClick: function () { finish(false); } },
          { text: opts.confirmText || '确认', kind: 'danger', onClick: function () { finish(true); } }
        ]
      });

      var buttons = sheet.el.querySelectorAll('.sheet-actions button');
      okBtn = buttons[buttons.length - 1];
      if (okBtn) okBtn.disabled = true;

      observer = new MutationObserver(function () {
        if (!done && !document.body.contains(sheet.el)) {
          observer.disconnect();
          finish(false);
        }
      });
      observer.observe(document.body, { childList: true });
    });
  }

  XJ.pages = XJ.pages || {};
  XJ.pages.charge = {
    id: 'charge',
    title: '电池',

    mount: function (host, ctx) {
      var state = ctx.state;
      var disposed = false;
      var activeSync = null;

      var root = ui.page('电池与充电');
      host.appendChild(root.root);

      var sub = (ctx.route && ctx.route.sub) || 'power';
      if (SUBS.indexOf(sub) < 0) sub = 'power';

      root.body.appendChild(
        ui.segmented({
          items: [
            { label: '充电功率', value: 'power' },
            { label: '电池管理', value: 'manage' },
            { label: '高级', value: 'dtbo' }
          ],
          value: sub,
          onChange: function (value) {
            if (value === sub) return;
            ctx.router.replace('charge', value);
          }
        })
      );

      function battery() {
        return (state.device && state.device.battery) || null;
      }

      function caps() {
        return (state.device && state.device.caps) || {};
      }

      /* -------------------------------------------------- 写操作串行执行 */
      var chain = Promise.resolve();

      function serial(task) {
        var run = chain.then(function () { return task(); }, function () { return task(); });
        // 吞掉异常，保证后续任务不被前一次失败阻断
        chain = run.then(function () {}, function () {});
        return run;
      }

      /** 应用意图，并按四种真实结果分别给出文案；绝不把失败说成成功 */
      function applyIntent(fb, intent, texts) {
        texts = texts || {};
        return ctx.actions.apply(intent).then(
          function (res) {
            if (!res || !res.ok) {
              fb.add('err', (res && res.err ? res.err : '应用请求失败') + '；' + (texts.failed || '配置已保存，未生效'));
              return { ok: false, pending: false, applied: false };
            }
            var data = res.data || {};
            if (data.accepted === false) {
              fb.add('err', (data.reason || '被系统拒绝') + '；' + (texts.failed || '配置已保存，未生效'));
              return { ok: false, pending: false, applied: false };
            }
            if (data.pending) {
              fb.add('warn', (texts.pending || '已保存，未生效：') + (data.reason || '控制层未接入'));
              return { ok: true, pending: true, applied: false };
            }
            fb.add('ok', texts.done || '已应用，并已生效');
            return { ok: true, pending: false, applied: true };
          },
          function (err) {
            fb.add('err', '应用请求异常：' + err + '；' + (texts.failed || '配置已保存，未生效'));
            return { ok: false, pending: false, applied: false };
          }
        );
      }

      /** commit 成功后才 apply；被拒/失败逐条显示，且不再发起 apply */
      function submitKeys(fb, keys, intent, texts) {
        texts = texts || {};
        var dirty = (keys || []).filter(function (key) { return ctx.hasDraft(key); });

        return serial(function () {
          var step = dirty.length
            ? ctx.actions.commit(dirty)
            : Promise.resolve({ ok: true, applied: [], rejected: [] });

          return step.then(
            function (res) {
              var rejected = (res && res.rejected) || [];

              rejected.forEach(function (item) {
                fb.add('err', labelOf(item.key) + '：保存被拒（' + (item.reason || '原因未知') + '），界面已保留为未保存草稿');
              });

              if (!res || res.ok === false) {
                if (!rejected.length) {
                  fb.add('err', '保存失败：' + ((res && res.err) || '未知原因') + '；配置未改动');
                }
                return { ok: false, pending: false, applied: false };
              }
              if (rejected.length) {
                return { ok: false, pending: false, applied: false };
              }
              return applyIntent(fb, intent, texts);
            },
            function (err) {
              fb.add('err', '保存异常：' + err + '；配置未改动');
              return { ok: false, pending: false, applied: false };
            }
          );
        });
      }

      /* ================================================== power：充电功率 */
      function renderPower(body) {
        var fbHolder = u.el('div');
        var fb = feedbackLog(fbHolder);
        var saving = false;
        var rememberedCustom = 40;

        (function () {
          var saved = ctx.draft('charge.power.target');
          if (typeof saved === 'number' && saved >= 5 && saved <= 120) rememberedCustom = Math.round(saved);
        })();

        /* -------- 实测功率 -------- */
        var statusBadge = ui.badge('未读取');
        var cardStat = ui.card({ title: '充电功率', side: statusBadge });
        var heroHolder = u.el('div');
        cardStat.appendChild(heroHolder);
        cardStat.appendChild(u.el('div.divider'));
        var powerMetrics = u.el('div');
        cardStat.appendChild(powerMetrics);
        cardStat.appendChild(u.el('div.note', {
          text: '「电池侧实测」指数值取自电池节点（电压 × 电流），与充电器标称功率、系统界面显示的功率都可能不同。'
        }));
        body.appendChild(cardStat);

        /* -------- 功率上限 -------- */
        var targetBadge = ui.badge('—');
        var cardLimit = ui.card({ title: '功率上限', side: targetBadge });

        var enabledToggle = ui.toggle({
          checked: !!ctx.draft('charge.power.enabled'),
          label: '启用功率上限',
          onChange: function (next) {
            ctx.actions.setDraft('charge.power.enabled', next);
            syncLimit();
          }
        });
        cardLimit.appendChild(ui.row({
          title: '启用功率上限',
          desc: '关闭时按系统默认策略充电；开启后按下面的目标限制',
          control: enabledToggle
        }));

        var offNote = u.el('div.note', { text: '上限当前为关闭状态：保存后不会限制充电功率。' });
        cardLimit.appendChild(offNote);

        var modeChips = ui.chips({
          items: [
            { label: '全速', value: 'full' },
            { label: '自定义', value: 'custom' }
          ],
          value: 'full',
          onChange: function (value) {
            if (value === 'full') ctx.actions.setDraft('charge.power.target', 'full');
            else ctx.actions.setDraft('charge.power.target', rememberedCustom);
            syncLimit();
          }
        });
        cardLimit.appendChild(modeChips);

        var customBlock = u.el('div');
        var rangeWrap = ui.range({
          min: 5,
          max: 120,
          step: 1,
          value: rememberedCustom,
          ends: ['5 W', '120 W'],
          label: '功率上限（W）',
          onInput: function (value) {
            rememberedCustom = u.clamp(Math.round(value), 5, 120);
            ctx.actions.setDraft('charge.power.target', rememberedCustom);
            syncLimit();
          }
        });
        customBlock.appendChild(rangeWrap);

        var presetChips = ui.chips({
          items: [10, 25, 40, 67, 90].map(function (n) {
            return { label: n + ' W', value: n };
          }),
          value: rememberedCustom,
          onChange: function (value) {
            rememberedCustom = u.clamp(Math.round(Number(value)), 5, 120);
            ctx.actions.setDraft('charge.power.target', rememberedCustom);
            syncLimit();
          }
        });
        customBlock.appendChild(presetChips);
        cardLimit.appendChild(customBlock);

        cardLimit.appendChild(u.el('div.note', {
          text: '上限不是实际功率：它只是允许的上限，实际功率由协议、温度与充电器共同决定；即使选「全速」，也仍受系统保护（温控、满充保护）约束。'
        }));

        cardLimit.appendChild(u.el('div.divider'));
        var saveBtn = ui.button({ text: '保存并应用', kind: 'primary', wide: true, onClick: doSave });
        cardLimit.appendChild(saveBtn);
        cardLimit.appendChild(fbHolder);
        body.appendChild(cardLimit);

        /* -------- 入口行 -------- */
        var entryCard = ui.card({ compact: true });
        entryCard.appendChild(ui.row({
          title: '电池管理',
          desc: '解容、PSS 隔离、云控屏蔽、循环伪装',
          control: ui.badge('进入', 'plain'),
          last: true,
          onClick: function () { ctx.router.replace('charge', 'manage'); }
        }));
        body.appendChild(entryCard);

        function syncStat() {
          var bat = battery();
          if (!bat) {
            setBadge(statusBadge, '未读取', 'warn');
            heroHolder.replaceChildren(ui.bigValue({ value: '—', unit: 'W', label: '电池侧实测' }));
            powerMetrics.replaceChildren(ui.metrics([
              { label: '电压', value: '—', unit: 'V' },
              { label: '电流', value: '—', unit: 'A' },
              { label: '温度', value: '—', unit: '℃' }
            ]));
            return;
          }
          var charging = bat.charging === true;
          setBadge(statusBadge, bat.status || (charging ? '充电中' : '放电中'), charging ? 'good' : 'plain');
          heroHolder.replaceChildren(ui.bigValue({
            value: bat.powerW == null ? '—' : u.fixed(Math.abs(bat.powerW), 1),
            unit: 'W',
            label: '电池侧实测'
          }));
          powerMetrics.replaceChildren(ui.metrics([
            { label: '电压', value: bat.voltageV == null ? '—' : u.fixed(bat.voltageV, 2), unit: 'V' },
            { label: '电流', value: bat.currentA == null ? '—' : u.fixed(bat.currentA, 2), unit: 'A' },
            { label: '温度', value: bat.tempC == null ? '—' : u.fixed(bat.tempC, 1), unit: '℃' }
          ]));
        }

        function syncLimit() {
          var enabled = !!ctx.draft('charge.power.enabled');
          var target = ctx.draft('charge.power.target');
          var full = target === 'full';
          var n = rememberedCustom;

          if (!full) {
            var parsed = Math.round(Number(target));
            if (isFinite(parsed) && parsed >= 5 && parsed <= 120) n = parsed;
            rememberedCustom = n;
          }

          setToggle(enabledToggle, enabled);
          syncChips(modeChips, full ? 'full' : 'custom');
          syncChips(presetChips, n);
          if (rangeWrap.input && String(rangeWrap.input.value) !== String(n)) {
            rangeWrap.input.value = String(n);
          }
          customBlock.hidden = full;
          offNote.hidden = enabled;
          setBadge(targetBadge, !enabled ? '已关闭' : (full ? '全速' : n + ' W'), 'plain');
        }

        function syncAll() {
          syncStat();
          syncLimit();
          if (XJ.glass) XJ.glass.schedule();
        }

        function doSave() {
          if (saving) return;

          var target = ctx.draft('charge.power.target');
          if (target !== 'full') {
            var n = Number(target);
            if (!isFinite(n) || n < 5 || n > 120) {
              fb.add('err', '自定义功率需在 5–120 W 之间，本次未提交');
              return;
            }
          }

          saving = true;
          setBusy(saveBtn, true);

          var keys = ['charge.power.enabled', 'charge.power.target'];
          submitKeys(fb, keys, {
            target: 'charge.power',
            value: {
              enabled: !!ctx.draft('charge.power.enabled'),
              target: ctx.draft('charge.power.target')
            }
          }, {
            failed: '配置已保存，未生效'
          }).then(done, done);

          function done() {
            saving = false;
            setBusy(saveBtn, false, '保存并应用');
            syncAll();
          }
        }

        syncAll();
        return syncAll;
      }

      /* ================================================== manage：电池管理 */
      function renderManage(body) {
        var fbHolder = u.el('div');
        var fb = feedbackLog(fbHolder);
        var resyncing = false;
        var maskSubmitting = false;

        /* -------- 电池健康 -------- */
        var healthBadge = ui.badge('未读取');
        var cardHealth = ui.card({ title: '电池健康', side: healthBadge });
        var sohHolder = u.el('div');
        cardHealth.appendChild(sohHolder);
        cardHealth.appendChild(u.el('div.divider'));
        var capHolder = u.el('div');
        cardHealth.appendChild(capHolder);
        var cycleHolder = u.el('div');
        cardHealth.appendChild(cycleHolder);
        cardHealth.appendChild(u.el('div.note', {
          text: '「显示循环」是系统对外报出的值，「真实循环」是电池节点原始值；循环伪装只改显示，不改变真实磨损。'
        }));
        body.appendChild(cardHealth);

        /* -------- 电池管理 -------- */
        var cardMgmt = ui.card({ title: '电池管理', badge: { text: '改动即时提交', kind: 'plain' } });
        var toggleRefs = [];

        function addToggle(key, title, desc) {
          var node = ui.toggle({
            checked: !!ctx.draft(key),
            label: title,
            onChange: function (next) {
              ctx.actions.setDraft(key, next);
              syncMgmt();
              submitKeys(fb, [key], { target: key, value: next }, {
                failed: labelOf(key) + '：配置已保存，未生效'
              }).then(syncAll, syncAll);
            }
          });
          var row = ui.row({ title: title, desc: desc, control: node });
          cardMgmt.appendChild(row);
          toggleRefs.push({ key: key, node: node });
          return { node: node, row: row };
        }

        /* 解容：开关 + 重新同步 */
        var unlockToggle = ui.toggle({
          checked: !!ctx.draft('battery.unlock'),
          label: '电池解容',
          onChange: function (next) {
            ctx.actions.setDraft('battery.unlock', next);
            syncMgmt();
            submitKeys(fb, ['battery.unlock'], { target: 'battery.unlock', value: next }, {
              failed: '电池解容：配置已保存，未生效'
            }).then(syncAll, syncAll);
          }
        });
        var resyncBtn = ui.button({ text: '重新同步', kind: 'secondary', onClick: doResync });
        cardMgmt.appendChild(ui.row({
          title: '电池解容',
          desc: '解除容量/充电限制；改动后可点「重新同步」再提交一次',
          control: u.el('div.row-side', {}, unlockToggle, resyncBtn)
        }));
        toggleRefs.push({ key: 'battery.unlock', node: unlockToggle });

        /* PSS 三态 */
        cardMgmt.appendChild(ui.row({
          title: 'PSS 优先存储',
          desc: '关闭 / 解锁 / 守护：控制优先存储栈的隔离策略'
        }));
        var pssChips = ui.chips({
          items: [
            { label: '关闭', value: 'off' },
            { label: '解锁', value: 'on' },
            { label: '守护', value: 'guard' }
          ],
          value: ctx.draft('battery.pss') || 'off',
          onChange: function (value) {
            ctx.actions.setDraft('battery.pss', value);
            syncMgmt();
            submitKeys(fb, ['battery.pss'], { target: 'battery.pss', value: value }, {
              failed: 'PSS 优先存储：配置已保存，未生效'
            }).then(syncAll, syncAll);
          }
        });
        cardMgmt.appendChild(pssChips);

        /* 自由 PPS：能力未识别时禁用 */
        var freepps = addToggle('battery.freepps', '自由 PPS', '能力未读取');
        var freeppsDesc = freepps.row.querySelector('.row-desc');

        addToggle('battery.cloudBlock', '云控屏蔽', '阻断云端下发的充电/容量策略');
        addToggle('battery.fvGuard', '满充电压守护', '限制满充电压上限，降低高压析锂风险');

        var freeppsNote = u.el('div.note');
        cardMgmt.appendChild(freeppsNote);
        body.appendChild(cardMgmt);
        body.appendChild(fbHolder);

        /* -------- 循环次数伪装 -------- */
        var det = ui.details({ title: '循环次数伪装' });
        var detBody = det.querySelector('.details-body');

        var maskToggle = ui.toggle({
          checked: !!ctx.draft('battery.cycleMask.enabled'),
          label: '启用循环伪装',
          onChange: function (next) {
            ctx.actions.setDraft('battery.cycleMask.enabled', next);
            syncMask();
          }
        });
        detBody.appendChild(ui.row({
          title: '启用伪装',
          desc: '开启后系统显示的循环次数被替换为下面的数值',
          control: maskToggle
        }));

        var maskInput = ui.input({
          type: 'number',
          min: 1,
          max: 9999,
          value: '',
          placeholder: '1–9999',
          label: '伪装循环数值',
          onInput: function (raw) {
            if (raw === '') {
              ctx.actions.setDraft('battery.cycleMask.value', 0);
              return;
            }
            var n = Number(raw);
            if (!isFinite(n)) return;
            ctx.actions.setDraft('battery.cycleMask.value', Math.trunc(n));
          }
        });
        var maskField = u.el('div.pair');
        maskField.appendChild(u.el('div', {}, u.el('label', { text: '伪装循环数值' }), maskInput));
        detBody.appendChild(maskField);

        var maskApply = ui.button({ text: '应用', kind: 'primary', onClick: doMaskApply });
        var maskClear = ui.button({ text: '清除伪装', kind: 'secondary', onClick: doMaskClear });
        detBody.appendChild(u.el('div.btn-row', {}, maskApply, maskClear));
        detBody.appendChild(u.el('div.note', {
          text: '「清除伪装」= 关闭开关并把数值归零；控制层未接入时，提交只保存配置，不改变系统显示值。'
        }));
        body.appendChild(det);

        function syncHealth() {
          var bat = battery();
          if (!bat) {
            setBadge(healthBadge, '未读取', 'warn');
            sohHolder.replaceChildren(ui.bigValue({ value: '—', unit: '%', label: 'SOH · 健康度' }));
            capHolder.replaceChildren(u.el('div.note', { text: '未读取到容量数据（能力未识别或节点不可读）。' }));
            cycleHolder.replaceChildren(u.el('div.note', { text: '未读取到循环数据（能力未识别或节点不可读）。' }));
            return;
          }
          setBadge(healthBadge, bat.health || '未读取', sohKind(bat.soh));
          sohHolder.replaceChildren(ui.bigValue({
            value: bat.soh == null ? '—' : u.num(bat.soh, 0),
            unit: '%',
            label: 'SOH · 健康度'
          }));
          capHolder.replaceChildren(ui.metrics([
            { label: '满充容量', value: u.num(bat.fullMah, 0), unit: 'mAh' },
            { label: '设计容量', value: u.num(bat.designMah, 0), unit: 'mAh' },
            { label: '剩余容量', value: u.num(bat.remainMah, 0), unit: 'mAh' }
          ]));

          var shown = bat.cyclesShown == null ? '未读取' : String(bat.cyclesShown);
          var real = bat.cycles == null ? '未读取' : String(bat.cycles);
          var masked = bat.cycles != null && bat.cyclesShown != null && String(bat.cyclesShown) !== String(bat.cycles);

          cycleHolder.replaceChildren();
          cycleHolder.appendChild(ui.statline('显示循环', shown));
          cycleHolder.appendChild(ui.statline('真实循环', real));
          cycleHolder.appendChild(u.el('div.note', {
            text: masked
              ? '「显示循环」与真实循环不一致：伪装正在影响显示值，真实磨损未改变。'
              : '「显示循环」与真实循环一致：当前未检测到伪装痕迹。'
          }));
        }

        function syncMgmt() {
          toggleRefs.forEach(function (ref) {
            setToggle(ref.node, !!ctx.draft(ref.key));
          });
          syncChips(pssChips, ctx.draft('battery.pss') || 'off');

          var freeppsCap = caps().freepps;
          var usable = freeppsCap === true;
          freepps.node.disabled = !usable;
          setText(freeppsDesc, usable
            ? '自由 PPS 策略（能力已识别，可切换）'
            : (freeppsCap === false ? '能力未识别/不可用：本机不支持，开关已禁用'
              : '能力未识别/不可用：未读取到该能力，开关已禁用'));
          setText(freeppsNote, usable
            ? ''
            : '自由 PPS 能力未识别/不可用，无法在本页调整；已保存的配置值保持不变，不会被自动改写。');
          freeppsNote.hidden = usable;
        }

        function syncMask() {
          setToggle(maskToggle, !!ctx.draft('battery.cycleMask.enabled'));
          var value = ctx.draft('battery.cycleMask.value');
          var shown = (value == null || Number(value) === 0) ? '' : String(value);
          if (document.activeElement !== maskInput && maskInput.value !== shown) {
            maskInput.value = shown;
          }
        }

        function syncAll() {
          syncHealth();
          syncMgmt();
          syncMask();
          if (XJ.glass) XJ.glass.schedule();
        }

        function doResync() {
          if (resyncing) return;
          resyncing = true;
          setBusy(resyncBtn, true);
          submitKeys(fb, ['battery.unlock'], {
            target: 'battery.unlock',
            value: !!ctx.draft('battery.unlock')
          }, {
            failed: '电池解容：配置已保存，未生效'
          }).then(done, done);

          function done() {
            resyncing = false;
            setBusy(resyncBtn, false, '重新同步');
            syncAll();
          }
        }

        function doMaskApply() {
          if (maskSubmitting) return;

          var raw = ctx.draft('battery.cycleMask.value');
          var n = Number(raw);
          if (!isFinite(n) || Math.round(n) !== n || n < 1 || n > 9999) {
            fb.add('err', '伪装数值需为 1–9999 的整数，本次未提交');
            return;
          }
          if (!ctx.draft('battery.cycleMask.enabled')) {
            fb.add('warn', '伪装开关是关闭的：数值会保存，但不会显示；需要生效请先打开开关');
          }

          maskSubmitting = true;
          setBusy(maskApply, true);
          submitKeys(fb, ['battery.cycleMask.enabled', 'battery.cycleMask.value'], {
            target: 'battery.cycleMask',
            value: { enabled: !!ctx.draft('battery.cycleMask.enabled'), value: n }
          }, {
            failed: '循环伪装：配置已保存，未生效'
          }).then(done, done);

          function done() {
            maskSubmitting = false;
            setBusy(maskApply, false, '应用');
            syncAll();
          }
        }

        function doMaskClear() {
          if (maskSubmitting) return;

          ctx.actions.setDraft('battery.cycleMask.enabled', false);
          ctx.actions.setDraft('battery.cycleMask.value', 0);

          maskSubmitting = true;
          setBusy(maskClear, true);
          submitKeys(fb, ['battery.cycleMask.enabled', 'battery.cycleMask.value'], {
            target: 'battery.cycleMask',
            value: { enabled: false, value: 0 }
          }, {
            failed: '循环伪装（清除）：配置已保存，未生效'
          }).then(done, done);

          function done() {
            maskSubmitting = false;
            setBusy(maskClear, false, '清除伪装');
            syncAll();
          }
        }

        syncAll();
        return syncAll;
      }

      /* ================================================== dtbo：高级（危险） */
      function renderDtbo(body) {
        var fbHolder = u.el('div');
        var fb = feedbackLog(fbHolder);
        var backupBusy = false;
        var flashBusy = false;
        var pickBusy = false;

        var cardDanger = ui.card({ title: '危险区', badge: { text: '会写系统分区', kind: 'bad' } });
        cardDanger.appendChild(u.el('div.warning.danger', {
          text: '本页操作会修改系统分区。DTBO 承载设备树与部分充电、温控参数，刷入错误镜像可能导致无法开机、充电异常，极端情况需要重刷系统。'
        }));
        cardDanger.appendChild(u.el('div.warning.danger', {
          text: '本期控制层（K5）尚未接入：本页只能查看分区状态与备份流程说明，按钮只会提交意图，不会真正读写分区；返回「未生效」是预期结果。'
        }));
        body.appendChild(cardDanger);

        var capsBadge = ui.badge('未读取');
        var cardState = ui.card({ title: '分区与镜像', side: capsBadge });
        var slotLine = ui.statline('当前 slot', '未读取');
        var imageLine = ui.statline('镜像文件', '未读取');
        var dirLine = ui.statline('备份目录', '未读取');
        cardState.appendChild(slotLine);
        cardState.appendChild(imageLine);
        cardState.appendChild(dirLine);
        cardState.appendChild(u.el('div.note', {
          text: 'slot 与镜像路径来自已保存配置，本页不提供编辑，避免误改指向；镜像请先用「选择镜像文件」显式指定。'
        }));
        body.appendChild(cardState);

        var cardActs = ui.card({ title: '备份与刷入' });
        var backupBtn = ui.button({ text: '备份', kind: 'secondary', onClick: doBackup });
        cardActs.appendChild(ui.row({
          title: '备份当前分区',
          desc: '把当前 slot 的镜像复制到备份目录（只读分区，不写分区）',
          control: backupBtn
        }));

        var pickBtn = ui.button({ text: '选择', kind: 'secondary', onClick: doPick });
        cardActs.appendChild(ui.row({
          title: '选择镜像文件',
          desc: '从设备存储挑选 .img；选择前请核对来源与校验值',
          control: pickBtn
        }));

        var flashBtn = ui.button({ text: '刷入', kind: 'danger', onClick: doFlash });
        cardActs.appendChild(ui.row({
          title: '刷入镜像',
          desc: '两步确认后提交；失败会明确说明分区是否可能被改动',
          control: flashBtn,
          last: true
        }));
        cardActs.appendChild(u.el('div.note', {
          text: '备份是否成功请到备份目录核对文件与大小；本页不代为判定成功。'
        }));
        body.appendChild(cardActs);
        body.appendChild(fbHolder);

        function syncDtbo() {
          var slot = ctx.draft('dtbo.slot');
          var image = ctx.draft('dtbo.image');
          var dir = ctx.draft('dtbo.backupDir');

          setStat(slotLine, slot ? String(slot) : '未读取');
          setStat(imageLine, image ? String(image) : '未选择');
          setStat(dirLine, dir ? String(dir) : '未读取');

          var cap = caps().dtbo;
          if (cap === true) setBadge(capsBadge, '能力已识别', 'good');
          else if (cap === false) setBadge(capsBadge, '能力未识别/不可用', 'warn');
          else setBadge(capsBadge, '能力未读取', 'warn');
          if (XJ.glass) XJ.glass.schedule();
        }

        function doPick() {
          if (pickBusy) return;
          pickBusy = true;
          setBusy(pickBtn, true);

          ctx.api.pickImage().then(
            function (res) {
              pickBusy = false;
              setBusy(pickBtn, false, '选择');
              if (!res || !res.ok) {
                if (res && res.data && res.data.cancelled) {
                  fb.add('warn', '已取消文件选择，镜像路径未改动');
                  return;
                }
                fb.add('err', '镜像选择失败：' + ((res && res.err) || '未知原因') + '；镜像路径未改动');
                return;
              }
              var path = res.data && res.data.path;
              if (!path) {
                fb.add('err', '选择器未返回文件路径；镜像路径未改动');
                return;
              }
              ctx.actions.setDraft('dtbo.image', path);
              fb.add('warn', '已填入镜像路径（未保存、未刷入）：' + path);
              syncDtbo();
            },
            function (err) {
              pickBusy = false;
              setBusy(pickBtn, false, '选择');
              fb.add('err', '镜像选择异常：' + err + '；镜像路径未改动');
            }
          );
        }

        function doBackup() {
          if (backupBusy) return;

          var slot = ctx.draft('dtbo.slot');
          var dir = ctx.draft('dtbo.backupDir');

          ui.confirm({
            title: '备份当前 DTBO 分区',
            body: confirmBody('将读取 slot ' + (slot || '未读取') + ' 的当前镜像，复制到备份目录：\n\n'
              + (dir || '备份目录未读取') + '\n\n'
              + '备份只读取分区、不写分区。本期控制层未接入，提交后不会真正复制文件。'),
            confirmText: '开始备份'
          }).then(function (ok) {
            if (!ok) {
              fb.add('warn', '已取消备份，未读取也未修改分区');
              return;
            }
            backupBusy = true;
            setBusy(backupBtn, true);

            applyIntent(fb, {
              target: 'dtbo.backup',
              value: { slot: slot, backupDir: dir }
            }, {
              pending: '未生效（未备份任何分区）：',
              failed: '未生成备份文件；若原生层已开始复制，请到备份目录人工核对',
              done: '备份请求已被受理；请在备份目录核对文件是否生成（本页不判定成功）'
            }).then(done, done);

            function done() {
              backupBusy = false;
              setBusy(backupBtn, false, '备份');
            }
          });
        }

        function doFlash() {
          if (flashBusy) return;

          var slot = ctx.draft('dtbo.slot');
          var image = ctx.draft('dtbo.image');

          if (!image) {
            fb.add('err', '未选择镜像文件：请先点「选择镜像文件」，本次未执行任何操作，分区未改动');
            return;
          }

          ui.confirm({
            title: '刷入 DTBO 镜像（第 1/2 步）',
            body: confirmBody('即将把镜像写入 dtbo 分区，这会修改系统分区：\n\n'
              + 'slot：' + (slot || '未读取') + '\n'
              + '镜像：' + image + '\n\n'
              + '风险：设备树错误可能导致无法开机、充电/温控异常，恢复需重刷系统或送修。请确认镜像来源可靠并已备份当前分区。'),
            confirmText: '继续',
            danger: true
          }).then(function (ok) {
            if (!ok) return false;
            return askTypedConfirm({
              title: '刷入 DTBO 镜像（第 2/2 步）',
              lead: '为避免误触，请在下方输入「确认刷入」。输入不匹配时「确认刷入」按钮不可用。\n目标 slot：' + (slot || '未读取'),
              expect: '确认刷入',
              placeholder: '确认刷入',
              confirmText: '确认刷入'
            });
          }).then(function (proceed) {
            if (!proceed) return;

            flashBusy = true;
            setBusy(flashBtn, true);

            applyIntent(fb, {
              target: 'dtbo.flash',
              value: { slot: slot, image: image }
            }, {
              pending: '未生效（未修改任何分区）：',
              failed: '未修改分区；若原生层已开始写入，请立即人工核对 dtbo 分区与镜像来源',
              done: '刷入请求已被受理；本页无法确认是否写入，请在下次开机后人工核对分区与系统行为'
            }).then(done, done);

            function done() {
              flashBusy = false;
              setBusy(flashBtn, false, '刷入');
            }
          });
        }

        syncDtbo();
        return syncDtbo;
      }

      /* ------------------------------------------------------------ 装配 */
      var body = u.el('div');
      root.body.appendChild(body);

      if (sub === 'power') activeSync = renderPower(body);
      else if (sub === 'manage') activeSync = renderManage(body);
      else activeSync = renderDtbo(body);

      var off = XJ.state.subscribe(function (kind) {
        if (disposed) return;
        if (kind === 'device' || kind === 'load' || kind === 'commit' || kind === 'draft' || kind === 'busy') {
          if (typeof activeSync === 'function') activeSync();
        }
      });

      if (XJ.glass) XJ.glass.schedule();

      return {
        unmount: function () {
          disposed = true;
          off();
          activeSync = null;
        }
      };
    }
  };
})(window.XJ = window.XJ || {});