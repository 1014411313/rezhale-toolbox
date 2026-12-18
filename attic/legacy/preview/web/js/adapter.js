/* adapter.js — 设计稿（1:1 保留）与真实状态之间的唯一接线层。
 *
 * 职责边界：
 *   1. 显示：把 device/config 的真实值写进设计稿原有节点，不新增布局；
 *   2. 写入：把设计稿的开关/下拉/滑块/按钮接到 config.set → apply，拿真实结果；
 *   3. 状态：没有原生桥（mock）时明确标注“示例数据”；apply 返回 pending 时显示“已保存，未生效”。
 * 设计稿自带的演示 toast 在捕获阶段被接管控件拦截，避免“双写”和假成功。 */
(function () {
  'use strict';

  var XJ = window.XJ;
  if (!XJ || !XJ.state || !XJ.api) return;

  var api = XJ.api;
  var state = XJ.state;
  var q = function (sel, root) { return (root || document).querySelector(sel); };
  var qa = function (sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  };

  var MODE_LABEL = {
    stock: '系统默认',
    unlimited: '无限制',
    level_1: '一档 · ≤30℃',
    level_2: '二档 · ≤35℃',
    level_3: '三档 · ≤40℃',
    level_4: '四档 · ≤45℃',
    level_5: '五档 · ≤50℃'
  };
  var SELECT_TO_CONFIG = { default: 'stock' };
  var CONFIG_TO_SELECT = { stock: 'default' };

  function modeLabel(mode) { return MODE_LABEL[mode] || MODE_LABEL.stock; }
  function toConfigMode(v) { return SELECT_TO_CONFIG[v] || v; }
  function toSelectMode(v) { return CONFIG_TO_SELECT[v] || v; }

  function cfg() { return state.data.config || {}; }
  function dev() { return state.data.device || {}; }
  function bat() { return (dev() && dev().battery) || null; }
  function caps() { return (dev() && dev().caps) || {}; }
  function thermalLive() { return (dev() && dev().thermal) || null; }

  /* ------------------------------------------------------------------ 提示 */
  function toast(text, kind) {
    var node = document.getElementById('toast');
    if (!node) return;
    node.textContent = text;
    node.hidden = false;
    node.dataset.kind = kind || 'info';
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { node.hidden = true; }, kind === 'err' ? 4200 : 2600);
  }

  // 功率控件有未保存的本地编辑时，轮询刷新不回写标签/滑块，避免把用户正在拖的值改掉
  var powerDirty = false;

  /* ----------------------------------------------------------- 写入闭环 */
  var busy = Object.create(null);

  function write(path, value, target) {
    if (busy[path]) return Promise.resolve(null);
    busy[path] = true;
    markBusy(path, true);

    var patch = {};
    patch[path] = value;

    return api.configSet(patch).then(function (res) {
      if (!res.ok) {
        busy[path] = false;
        markBusy(path, false);
        toast(res.err || '保存失败，修改未写入', 'err');
        return res;
      }
      var rejected = (res.data && res.data.rejected) || [];
      if (rejected.length) {
        busy[path] = false;
        markBusy(path, false);
        toast('保存被拒绝：' + rejected[0].reason, 'err');
        return res;
      }
      return api.apply({ target: target || path, value: value }).then(function (out) {
        busy[path] = false;
        markBusy(path, false);
        var data = (out && out.data) || {};
        var applied = !!(out && out.ok && data.accepted !== false && !data.pending);
        if (applied) {
          state.setPath(state.data.config, path, value);
          toast('已生效' + (data.reason ? '：' + data.reason : ''), 'ok');
        } else {
          toast('已保存，未生效' + (data.reason ? '：' + data.reason : ''), 'warn');
        }
        return out;
      });
    });
  }

  function markBusy(path, on) {
    qa('[data-xj-path="' + path + '"]').forEach(function (node) {
      node.disabled = on;
      node.style.opacity = on ? '0.55' : '';
    });
  }

  /* -------------------------------------------------- 一、总览（home） */
  function syncHome() {
    var b = bat();
    if (!b) return;

    var percent = q('#home .percent');
    if (percent) {
      var unit = percent.querySelector('small');
      percent.textContent = b.soc == null ? '—' : String(b.soc);
      if (unit) percent.appendChild(unit);
    }
    var fill = q('#home .battery i');
    if (fill) fill.style.width = Math.max(0, Math.min(100, b.soc || 0)) + '%';
    var rail = q('#home .rail i');
    if (rail) rail.style.width = Math.max(0, Math.min(100, b.soc || 0)) + '%';

    var hero = q('#home .hero-status');
    if (hero) hero.textContent = (b.status || '未知') + (b.proto && b.proto !== '—' ? ' · ' + b.proto : '');

    num('#home .metrics div:nth-child(1) dd', b.powerW, 1, 'W');
    num('#home .metrics div:nth-child(2) dd', b.tempC, 1, '℃');
    num('#home .metrics div:nth-child(3) dd', b.soh, 0, '%');

    var stat = qa('#home .statline strong');
    if (stat[0]) stat[0].textContent = modeLabel((thermalLive() && thermalLive().mode) || (cfg().thermal || {}).mode);
    if (stat[1] && cfg().charge && cfg().charge.power) {
      stat[1].textContent = cfg().charge.power.target === 'full'
        ? '全速'
        : '自定义 ' + cfg().charge.power.target + ' W';
    }
    if (stat[2]) stat[2].textContent = thermalLive() && thermalLive().bypassActive ? '已生效' : '未生效';

    var more = qa('#home details:nth-of-type(1) .metrics dd');
    if (more.length >= 6) {
      num('#home details:nth-of-type(1) .metrics div:nth-child(1) dd', b.voltageV, 2, 'V');
      num('#home details:nth-of-type(1) .metrics div:nth-child(2) dd', b.currentA, 2, 'A');
      num('#home details:nth-of-type(1) .metrics div:nth-child(3) dd', b.cycles, 0, '');
      num('#home details:nth-of-type(1) .metrics div:nth-child(4) dd', b.remainMah, 0, 'mAh');
      num('#home details:nth-of-type(1) .metrics div:nth-child(5) dd', b.fullMah, 0, 'mAh');
      num('#home details:nth-of-type(1) .metrics div:nth-child(6) dd', b.designMah, 0, 'mAh');
    }
    var life = qa('#home details:nth-of-type(1) .statline strong')[0];
    if (life) {
      life.textContent = (b.soh == null ? '—' : b.soh + '%') + ' / ' +
        (cfg().battery && cfg().battery.cycleMask && cfg().battery.cycleMask.enabled
          ? cfg().battery.cycleMask.value
          : '未设置');
    }

    var zones = (thermalLive() && thermalLive().zones) || [];
    var zoneLine = qa('#home details:nth-of-type(2) .statline strong')[0];
    if (zoneLine && zones.length) {
      zoneLine.textContent = zones.slice(0, 3).map(function (z) {
        return Number(z.tempC).toFixed(1);
      }).join(' / ') + ' ℃';
    }
    var runLine = qa('#home details:nth-of-type(2) .statline strong')[1];
    if (runLine) {
      runLine.textContent = (caps().root ? '守护运行中' : '未授权 Root') + ' / 控制层未接入';
    }

    var model = q('#home details:nth-of-type(3) .statline strong');
    if (model) model.textContent = ((dev().device || {}).model || '未读取') + ' / ' + ((dev().device || {}).os || '未读取');
    var version = qa('#home details:nth-of-type(3) .statline strong')[1];
    if (version) version.textContent = (dev().device || {}).appVersion || '—';
    var env = qa('#home details:nth-of-type(3) .statline strong')[2];
    if (env) env.textContent = caps().root ? ('Root · ' + (caps().rootKind || '已授权')) : '未授权 Root';
  }

  /* --------------------------------------------------- 二、充电（charge） */
  function syncCharge() {
    var b = bat();
    if (b) {
      var badge = q('#power .panel-head .badge');
      if (badge) {
        badge.textContent = b.charging ? '正在充电' : (b.status || '未充电');
        badge.className = 'badge ' + (b.charging ? 'good' : '');
      }
      num('#power .big-value', b.powerW, 1, 'W');
      num('#power .metrics div:nth-child(1) dd', b.voltageV, 2, 'V');
      num('#power .metrics div:nth-child(2) dd', b.currentA, 2, 'A');
      num('#power .metrics div:nth-child(3) dd', b.tempC, 1, '℃');

      var health = qa('#battery .big-value');
      if (health[0]) num(health[0], b.soh, 0, '%');
      if (health[1]) num(health[1], b.cycles, 0, '次');
      var capLine = qa('#battery .statline strong')[0];
      if (capLine) capLine.textContent = fmt(b.fullMah) + ' / ' + fmt(b.designMah) + ' mAh';
      var sohLine = qa('#battery .statline strong')[1];
      if (sohLine) sohLine.textContent = b.soh == null ? '—' : b.soh + '%';
    }

    var c = cfg();
    var power = (c.charge && c.charge.power) || { enabled: true, target: 40 };
    if (!powerDirty) {
      var label = q('#power-label');
      if (label) label.textContent = power.target === 'full' ? '全速' : '自定义 ' + power.target + ' W';
      qa('#power-mode button').forEach(function (btn) {
        btn.setAttribute('aria-pressed', String(
          (btn.dataset.mode === 'full') === (power.target === 'full')
        ));
      });
      var range = q('#power-range');
      if (range && power.target !== 'full') range.value = power.target;
      qa('#power-presets button').forEach(function (btn) {
        btn.setAttribute('aria-pressed', String(Number(btn.dataset.watts) === Number(power.target)));
      });
    }

    var bypassBadge = q('#power .glass.compact .panel-head .badge');
    if (bypassBadge) {
      var active = thermalLive() && thermalLive().bypassActive;
      bypassBadge.textContent = active ? '已生效' : '未生效';
      bypassBadge.className = 'badge ' + (active ? 'good' : '');
    }

    var bcfg = c.battery || {};
    setSwitch('#battery [aria-label="电池解容"]', bcfg.unlock, 'battery.unlock');
    setSwitch('#battery [aria-label="云控屏蔽"]', bcfg.cloudBlock, 'battery.cloudBlock');
    var pps = q('#battery [aria-label="公版PPS解锁不可用"]');
    if (pps) {
      var ppsOk = caps().freepps === true;
      pps.dataset.xjPath = 'battery.freepps';
      pps.setAttribute('aria-checked', String(ppsOk && !!bcfg.freepps));
      pps.disabled = !ppsOk;
      var desc = pps.closest('.setting-row') && pps.closest('.setting-row').querySelector('p');
      if (desc) desc.textContent = ppsOk ? '使用公版 PPS 驱动' : '当前底层能力未确认，暂不可用';
    }

    // 设计稿没有“重新同步”入口：在解容行右侧补一个小按钮，复用同一写路径
    var unlockRow = q('#battery [aria-label="电池解容"]') &&
      q('#battery [aria-label="电池解容"]').closest('.setting-row');
    if (unlockRow && !unlockRow.querySelector('[data-xj-sync]')) {
      var syncBtn = document.createElement('button');
      syncBtn.type = 'button';
      syncBtn.className = 'link';
      syncBtn.dataset.xjSync = '1';
      syncBtn.textContent = '重新同步';
      syncBtn.style.marginRight = '6px';
      syncBtn.addEventListener('click', function (event) {
        event.stopPropagation();
        var enabled = !!(cfg().battery && cfg().battery.unlock);
        write('battery.unlock', enabled, 'battery.unlock').then(function () {
          toast(enabled ? '已请求重新同步解容' : '解容未开启，无需同步',
            enabled ? 'warn' : 'info');
        });
      });
      var side = unlockRow.querySelector('.switch');
      if (side && side.parentNode) side.parentNode.insertBefore(syncBtn, side);
      else unlockRow.appendChild(syncBtn);
    }

    var maskInput = q('#battery [aria-label="目标循环次数"]');
    if (maskInput && bcfg.cycleMask && bcfg.cycleMask.enabled) maskInput.value = bcfg.cycleMask.value;

    var batBadge = q('#battery .panel-head .badge');
    if (batBadge) {
      var supported = caps().battery !== false;
      batBadge.textContent = supported ? '能力已识别' : '能力未识别';
      batBadge.className = 'badge ' + (supported ? 'good' : 'warn');
    }
  }

  /* --------------------------------------------- 三、场景（scenes） */
  function syncScenes() {
    var c = cfg();
    var t = thermalLive();
    var mode = (t && t.mode) || (c.thermal && c.thermal.mode) || 'stock';

    var strong = q('#scenes .scenario strong');
    if (strong) strong.textContent = modeLabel(mode);

    var badge = q('#scenes .panel-head .badge');
    if (badge) {
      var charging = bat() && bat().charging;
      badge.textContent = charging ? '亮屏充电' : '未充电';
      badge.className = 'badge ' + (charging ? 'good' : '');
    }

    setSwitch('#scenes [aria-label="场景引擎"]', (c.thermal || {}).enabled, 'thermal.enabled');
    setSwitch('#scenes [aria-label="游戏场景"]', (c.scene || {}).game && c.scene.game.enabled, 'scene.game.enabled');
    setSwitch('#scenes [aria-label="游戏三倍速"]', (c.boost || {}).triple, 'boost.triple');
    setSwitch('#scenes [aria-label="游戏时旁路"]', (c.scene || {}).game && c.scene.game.bypass, 'scene.game.bypass');
    setSwitch('#power [aria-label="手动旁路"]', (c.bypass || {}).mode === 'manual', 'bypass.mode');

    [
      ['select[aria-label="日常温控档位"]', (c.thermal || {}).mode],
      ['select[aria-label="亮屏充电档位"]', ((c.scene || {}).charge || {}).screenOn],
      ['select[aria-label="息屏充电档位"]', ((c.scene || {}).charge || {}).screenOff],
      ['select[aria-label="游戏温控档位"]', ((c.scene || {}).game || {}).level]
    ].forEach(function (item) {
      var sel = q('#scenes ' + item[0]);
      if (sel && item[1]) sel.value = toSelectMode(item[1]);
    });

    var fps = q('#fps');
    if (fps) fps.value = ((c.scene || {}).game || {}).fps || 0;

    var pair = qa('#bypass-settings .pair input');
    if (pair[0]) pair[0].value = (c.bypass || {}).tempOn || 0;
    if (pair[1]) pair[1].value = (c.bypass || {}).tempOff || 0;
    var socInput = q('#bypass-soc');
    if (socInput) socInput.value = (c.bypass || {}).socThreshold || 0;
  }

  /* ------------------------------------------- 四、个性化（appearance） */
  function syncLook() {
    var look = cfg().look || {};
    if (look.accent) {
      document.documentElement.style.setProperty('--accent', look.accent);
      qa('#appearance .swatches [data-color]').forEach(function (btn) {
        btn.classList.toggle('active',
          btn.dataset.color.toLowerCase() === String(look.accent).toLowerCase());
      });
      var picker = q('#appearance .swatches input[type=color]');
      if (picker && /^#[0-9a-f]{6}$/i.test(look.accent)) picker.value = look.accent;
    }
    var glass = look.glass == null ? 1 : look.glass;
    qa('#materials button').forEach(function (btn) {
      btn.setAttribute('aria-pressed', String(
        (btn.dataset.material === 'simple') === (glass === 0)
      ));
    });
    var strength = q('#glass-strength');
    if (strength) strength.value = glass === 0 ? 20 : glass === 1 ? 80 : 135;

    var rear = cfg().rear || {};
    var rearSwitch = q('#appearance [aria-label="背屏卡片"]');
    if (rearSwitch) {
      rearSwitch.dataset.xjPath = 'rear.enabled';
      rearSwitch.setAttribute('aria-checked', String(!!rear.enabled));
      var supported = rear.supported !== false && caps().rear !== false;
      rearSwitch.disabled = !supported;
      rearSwitch.title = supported ? '' : '本机无背屏宿主';
    }

    var b = bat();
    var teaserNumber = q('.rear-number');
    if (teaserNumber && b) {
      var small = teaserNumber.querySelector('small');
      teaserNumber.textContent = 'ϟ ' + (b.soc == null ? '—' : b.soc);
      if (small) teaserNumber.appendChild(small);
    }
    var teaserData = q('.rear-data');
    if (teaserData && b) {
      teaserData.textContent = [
        b.tempC == null ? '—' : Number(b.tempC).toFixed(1) + '℃',
        (b.soc == null ? '—' : b.soc) + '%',
        b.voltageV == null ? '—' : Number(b.voltageV).toFixed(2) + 'V',
        b.currentA == null ? '—' : Number(b.currentA).toFixed(2) + 'A'
      ].join('　|　');
    }
  }

  /* ------------------------------------------------------ 五、工具（tools） */
  /* 设计稿的工具项是「二级页」(#secondary-view)，不是弹层。
     这里等它出现后，把真实诊断/日志追加到同一页里，不改它的排版。 */
  function afterSecondary(kind, tries) {
    var view = document.getElementById('secondary-view');
    if (!view) {
      if (tries > 0) setTimeout(function () { afterSecondary(kind, tries - 1); }, 70);
      return;
    }
    if (view.dataset.xjKind === kind) return;
    view.dataset.xjKind = kind;

    var box = document.createElement('div');
    box.className = 'secondary-status';
    // 底部悬浮导航会盖住页尾内容：给注入块留出安全距离
    box.style.marginBottom = '104px';
    view.appendChild(box);

    if (kind === 'diagnostic') return fillDiagnostic(box);
    if (kind === 'logs') return fillLogs(box);
    if (kind === 'dtbo') return fillDtbo(box);
    if (kind === 'updates') return fillUpdates(box);
    if (kind === 'capabilities') return fillCaps(box);
    if (kind === 'uninstall') return fillUninstall(box);

    box.remove();
  }

  function line(parent, name, value) {
    var row = document.createElement('div');
    row.className = 'secondary-log';
    if (name) {
      var strong = document.createElement('strong');
      strong.textContent = name;
      row.appendChild(strong);
    }
    var span = document.createElement('span');
    span.textContent = value == null ? '—' : value;
    row.appendChild(span);
    parent.appendChild(row);
    return row;
  }

  function actionButton(text, kind, onClick) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = kind === 'primary' ? 'primary' : 'link';
    btn.textContent = text;
    btn.style.marginTop = '10px';
    btn.addEventListener('click', onClick);
    return btn;
  }

  function mockNote(parent, res) {
    if (res && res.data && res.data.mode === 'mock') {
      var note = document.createElement('p');
      note.className = 'muted';
      note.textContent = '预览环境：以上为示例结果，未读取真实设备。';
      parent.appendChild(note);
    }
  }

  function fillDiagnostic(box) {
    box.textContent = '正在读取真实诊断…';
    api.diagRun().then(function (res) {
      box.replaceChildren();
      if (!res.ok) {
        box.textContent = '诊断失败：' + (res.err || '接口不可用');
        return;
      }
      (res.data.checks || []).forEach(function (c) {
        line(box, (c.ok ? '正常 · ' : '异常 · ') + c.name, c.detail);
      });
      mockNote(box, res);
      var copy = actionButton('复制诊断结果', 'primary', function () {
        var text = (res.data.checks || []).map(function (c) {
          return (c.ok ? '[OK] ' : '[!!] ') + c.name + '：' + c.detail;
        }).join('\n');
        api.share(text).then(function (r) {
          var mock = r.ok && r.data && r.data.mode === 'mock';
          toast(r.ok ? (mock ? '预览环境：未调用系统分享' : '已交给系统分享') : (r.err || '复制失败'),
            r.ok && !mock ? 'ok' : (r.ok ? 'warn' : 'err'));
        });
      });
      box.appendChild(copy);
      try { window.scheduleGlass && window.scheduleGlass(); } catch (e) { }
    });
  }

  function fillLogs(box) {
    box.textContent = '正在读取日志…';
    api.logTail(120).then(function (res) {
      box.replaceChildren();
      var pre = document.createElement('pre');
      pre.style.cssText = 'white-space:pre-wrap;word-break:break-word;max-height:42vh;overflow:auto;font-size:10.5px;line-height:1.7;margin:0';
      pre.textContent = res.ok && res.data && res.data.lines && res.data.lines.length
        ? res.data.lines.join('\n')
        : '暂无日志';
      box.appendChild(pre);
      mockNote(box, res);
      var copy = actionButton('复制日志', 'primary', function () {
        api.share(pre.textContent || '').then(function (r) {
          var mock = r.ok && r.data && r.data.mode === 'mock';
          toast(r.ok ? (mock ? '预览环境：未调用系统分享' : '已交给系统分享') : (r.err || '复制失败'),
            r.ok && !mock ? 'ok' : (r.ok ? 'warn' : 'err'));
        });
      });
      box.appendChild(copy);
      try { window.scheduleGlass && window.scheduleGlass(); } catch (e) { }
    });
  }

  function fillDtbo(box) {
    box.replaceChildren();
    var cfgDtbo = cfg().dtbo || {};
    line(box, '活动槽', cfgDtbo.slot || '未读取');
    line(box, '待刷镜像', cfgDtbo.image || '未选择');
    line(box, '备份目录', cfgDtbo.backupDir || '未设置');
    line(box, '系统范围', '需真机校验；非目标系统不支持内置解容镜像');

    var warn = document.createElement('p');
    warn.className = 'muted';
    warn.textContent = '刷写会修改系统分区。控制层未接入时，下面的动作只会保存意图，不会写入分区。';
    box.appendChild(warn);

    box.appendChild(actionButton('备份当前分区', 'primary', function () {
      if (!window.confirm('备份当前 DTBO 分区？\n只采集此刻内容，不能认定为原厂镜像。')) return;
      api.apply({ target: 'dtbo.backup', value: { dir: cfgDtbo.backupDir } }).then(function (out) {
        var data = (out && out.data) || {};
        var applied = !!(out && out.ok && data.accepted !== false && !data.pending);
        toast(applied ? '备份已提交' : '已记录备份意图，未执行' + (data.reason ? '：' + data.reason : ''),
          applied ? 'ok' : 'warn');
      });
    }));

    box.appendChild(actionButton('刷入镜像（两次确认）', '', function () {
      if (!cfgDtbo.image) {
        toast('请先选择镜像文件', 'warn');
        return;
      }
      if (!window.confirm('第一次确认\n目标镜像：' + cfgDtbo.image +
        '\n刷写会修改系统分区，异常时可能需要线刷恢复。继续？')) return;
      if (!window.confirm('第二次确认\n确认已备份并清楚恢复路径？')) return;
      api.apply({ target: 'dtbo.flash', value: { image: cfgDtbo.image, slot: cfgDtbo.slot } })
        .then(function (out) {
          var data = (out && out.data) || {};
          var applied = !!(out && out.ok && data.accepted !== false && !data.pending);
          toast(applied ? '刷入已提交' : '已保存刷入意图，分区未改动' + (data.reason ? '：' + data.reason : ''),
            applied ? 'ok' : 'warn');
        });
    }));
  }

  function fillUpdates(box) {
    box.textContent = '正在检查更新…';
    api.updateCheck().then(function (res) {
      box.replaceChildren();
      if (!res.ok) {
        box.textContent = '检查更新失败：' + (res.err || '接口不可用');
        return;
      }
      var d = res.data || {};
      line(box, '当前版本', ((dev().device || {}).appVersion) || d.version || '—');
      line(box, '最新版本', d.latest || '—');
      line(box, '状态', d.hasUpdate ? '有可用更新' : (d.mode === 'mock' ? '预览结果：未联网检查' : '已是最新'));
      if (d.changelog) {
        var p = document.createElement('p');
        p.className = 'muted';
        p.textContent = d.changelog;
        box.appendChild(p);
      }
      mockNote(box, res);
      try { window.scheduleGlass && window.scheduleGlass(); } catch (e) { }
    });
  }

  function fillCaps(box) {
    box.replaceChildren();
    var c = caps();
    var d = dev().device || {};
    line(box, '型号 / 系统', (d.model || '未读取') + ' / ' + (d.os || '未读取'));
    line(box, 'Root', c.root ? (c.rootKind || '已授权') : '未授权');
    line(box, '电池节点', c.battery ? '可读' : '不可读');
    line(box, '温区节点', c.thermal ? '可读' : '不可读');
    line(box, '背屏宿主', c.rear ? '已安装' : '未检测到');
    line(box, '公版 PPS', c.freepps ? '能力可用' : '能力未识别');
    var note = document.createElement('p');
    note.className = 'muted';
    note.textContent = '未知能力显示为未读取/未识别，不会写成已开启。';
    box.appendChild(note);
  }

  function fillUninstall(box) {
    box.replaceChildren();
    ['关闭电池解容与云控屏蔽', '关闭背屏卡片', '恢复被修改的充电与温控设置',
      '在 Root 管理器里移除模块', '重启后确认节点已恢复'].forEach(function (text, i) {
        line(box, (i + 1) + '. ' + text, '');
      });
    var warn = document.createElement('p');
    warn.className = 'muted';
    warn.textContent = '应用不提供“一键删除模块文件”；恢复由模块卸载流程完成，避免跳过回滚。';
    box.appendChild(warn);
  }

  /* ------------------------------------------------------------ 小工具 */
  function setSwitch(sel, checked, path) {
    var node = q(sel);
    if (!node) return;
    if (path) node.dataset.xjPath = path;
    node.setAttribute('aria-checked', String(!!checked));
  }

  function num(selOrNode, value, digits, unit) {
    var node = typeof selOrNode === 'string' ? q(selOrNode) : selOrNode;
    if (!node) return;
    var small = node.querySelector('small');
    if (!small && unit) {
      small = document.createElement('small');
      node.appendChild(small);
    }
    node.textContent = (value == null || isNaN(Number(value)))
      ? '—'
      : Number(value).toFixed(digits == null ? 1 : digits);
    if (small && unit) {
      small.textContent = unit;
      node.appendChild(small);
    }
  }

  function fmt(value) {
    if (value == null || isNaN(Number(value))) return '—';
    return Number(value).toLocaleString('zh-CN');
  }

  /* --------------------------------------------------------- 事件接管 */
  var SWITCHES = {
    '场景引擎': { path: 'thermal.enabled' },
    '游戏场景': { path: 'scene.game.enabled' },
    '游戏三倍速': { path: 'boost.triple' },
    '游戏时旁路': { path: 'scene.game.bypass' },
    '手动旁路': { path: 'bypass.mode', bypass: true },
    '电池解容': { path: 'battery.unlock', after: 'charge' },
    '云控屏蔽': { path: 'battery.cloudBlock' },
    '公版PPS解锁不可用': { path: 'battery.freepps', requires: 'freepps' },
    '背屏卡片': { path: 'rear.enabled', after: 'look' }
  };

  document.addEventListener('click', function (event) {
    var sw = event.target.closest && event.target.closest('[role=switch]');
    if (!sw) return;
    var spec = SWITCHES[sw.getAttribute('aria-label') || ''];
    if (!spec) return;
    event.stopPropagation();
    event.preventDefault();
    if (sw.disabled) return;
    if (spec.requires && caps()[spec.requires] !== true) {
      toast('该能力未识别，不能开启', 'warn');
      return;
    }
    var next = sw.getAttribute('aria-checked') !== 'true';
    var value = spec.bypass ? (next ? 'manual' : 'off') : next;
    sw.setAttribute('aria-checked', String(next));
    write(spec.path, value, spec.path).then(syncAll);
  }, true);

  document.addEventListener('change', function (event) {
    var target = event.target;
    var sel = target.closest && target.closest('#scenes select.gear');
    if (sel) {
      var map = {
        '日常温控档位': 'thermal.mode',
        '亮屏充电档位': 'scene.charge.screenOn',
        '息屏充电档位': 'scene.charge.screenOff',
        '游戏温控档位': 'scene.game.level'
      };
      var path = map[sel.getAttribute('aria-label') || ''];
      if (!path) return;
      event.stopPropagation();
      write(path, toConfigMode(sel.value), path).then(syncAll);
      return;
    }

    if (target.id === 'fps') {
      var fps = Math.max(0, Math.min(144, Number(target.value) || 0));
      write('scene.game.fps', fps, 'scene.game.fps');
      return;
    }

    var pair = qa('#bypass-settings .pair input');
    if (pair.indexOf(target) >= 0) {
      var on = Number(pair[0].value) || 0;
      var off = Number(pair[1].value) || 0;
      if (on > 0 && off >= on) {
        toast('回落温度必须低于开启温度，规则未保存', 'err');
        return;
      }
      write('bypass.tempOn', on, 'bypass.mode');
      write('bypass.tempOff', off, 'bypass.mode');
      return;
    }

    if (target.id === 'bypass-soc') {
      write('bypass.socThreshold', Math.max(0, Math.min(100, Number(target.value) || 0)), 'bypass.mode');
      return;
    }

    if (target.type === 'color' && target.closest('#appearance')) {
      write('look.accent', String(target.value).toUpperCase(), 'look.accent').then(syncLook);
    }
  }, true);

  document.addEventListener('click', function (event) {
    // 功率模式 chips / 预设：只做本地编辑，点“应用设置”才写入
    var modeChip = event.target.closest && event.target.closest('#power-mode button');
    if (modeChip) {
      powerDirty = true;
      qa('#power-mode button').forEach(function (btn) {
        btn.setAttribute('aria-pressed', String(btn === modeChip));
      });
      var label = q('#power-label');
      var rangeEl = q('#power-range');
      if (label) {
        label.textContent = modeChip.dataset.mode === 'full'
          ? '全速'
          : '自定义 ' + (rangeEl ? rangeEl.value : 40) + ' W';
      }
      if (modeChip.dataset.mode !== 'full') return;
      event.stopPropagation();
      return;
    }
    var preset = event.target.closest && event.target.closest('#power-presets button');
    if (preset) {
      powerDirty = true;
      var rangeNode = q('#power-range');
      if (rangeNode) rangeNode.value = preset.dataset.watts;
      qa('#power-presets button').forEach(function (btn) {
        btn.setAttribute('aria-pressed', String(btn === preset));
      });
      var pl = q('#power-label');
      if (pl) pl.textContent = '自定义 ' + preset.dataset.watts + ' W';
      return;
    }
    // 功率：应用设置
    var powerBtn = event.target.closest && event.target.closest('#power .primary');
    if (powerBtn) {
      event.stopPropagation();
      event.preventDefault();
      applyPower();
      return;
    }

    // 循环伪装：应用 / 清除
    var maskBtns = qa('#battery details .pair button');
    if (maskBtns.indexOf(event.target) >= 0) {
      event.stopPropagation();
      event.preventDefault();
      applyCycleMask(maskBtns[1] === event.target);
      return;
    }

    // 恢复默认外观
    var resetBtn = q('#appearance > .primary.secondary');
    if (resetBtn && resetBtn === event.target) {
      event.stopPropagation();
      event.preventDefault();
      resetLook();
      return;
    }

    // 主题色点
    var swatch = event.target.closest && event.target.closest('#appearance [data-color]');
    if (swatch) {
      event.stopPropagation();
      write('look.accent', swatch.dataset.color.toUpperCase(), 'look.accent').then(syncLook);
      return;
    }

    // 材质：液态 / 毛玻璃
    var material = event.target.closest && event.target.closest('#materials button');
    if (material) {
      event.stopPropagation();
      write('look.glass', material.dataset.material === 'simple' ? 0 : 1, 'look.glass')
        .then(function () {
          syncLook();
          try { window.scheduleGlass && window.scheduleGlass(); } catch (e) { }
        });
      return;
    }

    // 工具页弹层：诊断 / 日志
    var dialogBtn = event.target.closest && event.target.closest('[data-dialog]');
    if (dialogBtn) {
      var kind = dialogBtn.dataset.dialog;
      var BOUND = ['diagnostic', 'logs', 'dtbo', 'updates', 'capabilities', 'uninstall'];
      if (BOUND.indexOf(kind) >= 0) afterSecondary(kind, 8);
    }
  }, true);

  document.addEventListener('input', function (event) {
    if (event.target.id === 'power-range') {
      powerDirty = true;
      var plabel = q('#power-label');
      if (plabel) plabel.textContent = '自定义 ' + event.target.value + ' W';
      qa('#power-mode button').forEach(function (btn) {
        btn.setAttribute('aria-pressed', String(btn.dataset.mode === 'custom'));
      });
    }
    if (event.target.id === 'glass-strength') {
      var v = Number(event.target.value);
      var glass = v < 45 ? 0 : v < 110 ? 1 : 2;
      clearTimeout(event.target._t);
      event.target._t = setTimeout(function () {
        write('look.glass', glass, 'look.glass').then(function () {
          syncLook();
          try { window.scheduleGlass && window.scheduleGlass(); } catch (e) { }
        });
      }, 450);
    }
  }, true);

  /* ---------------------------------------------------------- 组合动作 */
  function applyPower() {
    if (busy['charge.power']) return;
    var fullBtn = q('#power-mode [data-mode="full"]');
    var full = fullBtn && fullBtn.getAttribute('aria-pressed') === 'true';
    var range = q('#power-range');
    var target = full ? 'full' : Math.max(5, Math.min(120, Number(range ? range.value : 40)));

    busy['charge.power'] = true;
    var patch = {};
    patch['charge.power.target'] = target;
    patch['charge.power.enabled'] = true;

    api.configSet(patch).then(function (res) {
      busy['charge.power'] = false;
      if (!res.ok) {
        toast(res.err || '保存失败', 'err');
        return;
      }
      var rejected = (res.data && res.data.rejected) || [];
      if (rejected.length) {
        toast('保存被拒绝：' + rejected[0].reason, 'err');
        return;
      }
      api.apply({ target: 'charge.power', value: target }).then(function (out) {
        var data = (out && out.data) || {};
        var applied = !!(out && out.ok && data.accepted !== false && !data.pending);
        state.setPath(state.data.config, 'charge.power', { enabled: true, target: target });
        powerDirty = false;
        toast(applied
          ? '功率上限已生效'
          : '已保存，未生效' + (data.reason ? '：' + data.reason : ''), applied ? 'ok' : 'warn');
        syncAll();
      });
    });
  }

  function applyCycleMask(clear) {
    var input = q('#battery [aria-label="目标循环次数"]');
    var value = clear ? 0 : Number(input && input.value);
    if (!clear && (!value || value < 1 || value > 9999)) {
      toast('请输入 1–9999 之间的次数', 'err');
      return;
    }
    if (busy['battery.cycleMask']) return;
    busy['battery.cycleMask'] = true;

    var patch = {};
    patch['battery.cycleMask.enabled'] = !clear;
    patch['battery.cycleMask.value'] = value;

    api.configSet(patch).then(function (res) {
      busy['battery.cycleMask'] = false;
      if (!res.ok) { toast(res.err || '保存失败', 'err'); return; }
      api.apply({ target: 'battery.cycleMask', value: value }).then(function (out) {
        var data = (out && out.data) || {};
        var applied = !!(out && out.ok && data.accepted !== false && !data.pending);
        state.setPath(state.data.config, 'battery.cycleMask', { enabled: !clear, value: value });
        toast(applied
          ? (clear ? '伪装已清除' : '伪装已生效')
          : '已保存，未生效（控制层未接入）', applied ? 'ok' : 'warn');
        syncAll();
      });
    });
  }

  function resetLook() {
    var patch = {
      'look.theme': 'aurora',
      'look.accent': '#376784',
      'look.glass': 1,
      'look.scale': 1
    };
    api.configSet(patch).then(function (res) {
      if (!res.ok) { toast(res.err || '恢复失败', 'err'); return; }
      Object.keys(patch).forEach(function (key) {
        state.setPath(state.data.config, key, patch[key]);
      });
      toast('已恢复默认外观', 'ok');
      syncLook();
      try { window.scheduleGlass && window.scheduleGlass(); } catch (e) { }
    });
  }

  /* ------------------------------------------- 折射：降尺寸 + 失败降级 */
  function shrinkWallpaper() {
    var img = document.getElementById('wallpaper');
    if (!img || !img.src || img.src.indexOf('data:image/svg+xml') !== 0) return;
    try {
      var svg = decodeURIComponent(img.src.split(',')[1]);
      // 手机 WebView 的 GPU 纹理内存很紧：把背景纹理降到 720×750，折射仍可用
      var smaller = svg
        .replace(/width="\d+"/, 'width="720"')
        .replace(/height="\d+"/, 'height="750"')
        .replace(/viewBox="[^"]*"/, 'viewBox="0 0 1440 1500"');
      if (smaller === svg) return;
      img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(smaller);
    } catch (e) {
      /* 降尺寸失败就保持原样，不影响功能 */
    }
  }

  function probeRefraction() {
    var img = document.getElementById('wallpaper');
    if (!img) return;
    var ok = false;
    try {
      var c = document.createElement('canvas');
      var g = c.getContext('webgl', { alpha: true, depth: false, stencil: false });
      if (g) {
        var tex = g.createTexture();
        g.bindTexture(g.TEXTURE_2D, tex);
        g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, g.RGBA, g.UNSIGNED_BYTE, img);
        ok = g.getError() === 0;
      }
    } catch (e) {
      ok = false;
    }
    if (!ok) {
      // 纹理上传失败（OOM）→ 直接切毛玻璃，保证卡片可读
      document.body.dataset.material = 'simple';
      qa('#materials button').forEach(function (btn) {
        btn.setAttribute('aria-pressed', String(btn.dataset.material === 'simple'));
      });
      toast('当前设备不支持折射，已切到毛玻璃（可在个性化里再试）', 'warn');
    }
  }

  /* ------------------------------------------------------------ 总同步 */
  function syncHeader() {
    var pill = q('.preview');
    if (!pill) return;
    var live = state.data.mode === 'live';
    pill.textContent = live ? '设备在线' : '设计预览 · 示例数据';
    pill.title = live ? '数据来自设备实时读取' : '当前没有原生桥，数值为示例';
    var moduleLine = q('#home .panel-head .muted');
    if (moduleLine) {
      var d = dev().device || {};
      moduleLine.textContent = (d.moduleVersion && d.moduleVersion !== '--')
        ? 'HyperOS · 模块 ' + d.moduleVersion
        : 'HyperOS · App ' + (d.appVersion || '—');
    }
    var badge = q('#home .panel-head .badge');
    if (badge) {
      badge.textContent = live ? '设备在线' : '示例数据';
      badge.className = 'badge ' + (live ? 'good' : '');
    }
  }

  function syncAll() {
    syncHeader();
    syncHome();
    syncCharge();
    syncScenes();
    syncLook();
    try { window.scheduleGlass && window.scheduleGlass(); } catch (e) { }
  }

  /* ---------------------------------------------------------------- 启动 */
  function boot() {
    state.load().then(function () {
      if (!state.data.config || !state.data.device) {
        toast('状态读取失败：' + (state.data.error || '未知原因') + '（保持示例数据）', 'err');
        return;
      }
      syncAll();
      shrinkWallpaper();
      setTimeout(probeRefraction, 1200);

      var timer = setInterval(function () {
        if (document.hidden) return;
        state.refresh().then(function (res) {
          if (res.ok) { syncHome(); syncCharge(); syncScenes(); }
        });
      }, 3000);

      document.addEventListener('visibilitychange', function () {
        if (document.hidden) {
          clearInterval(timer);
          timer = 0;
        } else if (!timer) {
          state.refresh().then(syncAll);
          timer = setInterval(function () {
            if (!document.hidden) state.refresh();
          }, 3000);
        }
      });
    });
  }

  if (document.readyState === 'complete') setTimeout(boot, 0);
  else window.addEventListener('load', function () { setTimeout(boot, 0); });
})();