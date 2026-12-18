/* pages/look.js — 外观与背屏。
 * 二级页：main（界面与材质）/ rear（背屏卡片）。
 * 规则：显示值一律 ctx.draft()，编辑一律 ctx.actions.setDraft()，落盘靠 commit，
 *       真正生效靠 apply；预览（缩放/玻璃/主色/背屏模拟）绝不写入 config。 */
(function (XJ) {
  'use strict';

  var u = XJ.util;
  var ui = XJ.ui;
  var el = u.el;

  /* ----------------------------------------------------------------- 固定表 */

  // 主题 → 主色（主题切换时同步写入 look.accent）
  var THEMES = [
    { value: 'aurora', label: '极光', accent: '#38BDF8' },
    { value: 'holo', label: '全息', accent: '#C084FC' },
    { value: 'neon', label: '暗黑霓虹', accent: '#A78BFA' },
    { value: 'iridescent', label: '幻彩', accent: '#F472B6' },
    { value: 'cyber', label: '赛博', accent: '#22D3EE' },
    { value: 'lava', label: '熔岩', accent: '#FB923C' },
    { value: 'ice', label: '冰川', accent: '#7DD3FC' },
    { value: 'silver', label: '月海', accent: '#CBD5E1' }
  ];

  // 强调色色点（与主题主色同源，避免出现未定义的颜色）
  var ACCENTS = THEMES.map(function (item) { return item.accent; });

  // 背屏可选字段（14 项，最多同时 4 项）
  var FIELDS = [
    { value: 'temp', label: '温度' },
    { value: 'soc', label: '电量' },
    { value: 'volt', label: '电压' },
    { value: 'current', label: '电流' },
    { value: 'power', label: '功率' },
    { value: 'status', label: '状态' },
    { value: 'design', label: '设计容量' },
    { value: 'full', label: '满充容量' },
    { value: 'health', label: '健康度' },
    { value: 'cycle', label: '循环' },
    { value: 'spoof', label: '伪装' },
    { value: 'protocol', label: '协议' },
    { value: 'remaining', label: '剩余容量' },
    { value: 'life', label: '寿命' }
  ];
  var FIELD_LABEL = {};
  FIELDS.forEach(function (item) { FIELD_LABEL[item.value] = item.label; });

  var FONT_SCALES = [
    { value: 0.85, label: '小 0.85' },
    { value: 1, label: '标准 1.0' },
    { value: 1.2, label: '大 1.2' }
  ];

  var LOOK_KEYS = ['look.theme', 'look.accent', 'look.glass', 'look.scale', 'look.background'];
  var LOOK_LABEL = {
    'look.theme': '主题',
    'look.accent': '强调色',
    'look.glass': '玻璃质感',
    'look.scale': '缩放',
    'look.background': '背景'
  };

  var REAR_KEYS = ['rear.enabled', 'rear.fields', 'rear.fontScale', 'rear.accent', 'rear.bg'];
  var REAR_LABEL = {
    'rear.enabled': '背屏开关',
    'rear.keepOn': '息屏保持',
    'rear.fields': '显示字段',
    'rear.fontScale': '字号',
    'rear.accent': '主色',
    'rear.bg': '背景'
  };

  function accentOf(theme) {
    for (var i = 0; i < THEMES.length; i++) {
      if (THEMES[i].value === theme) return THEMES[i].accent;
    }
    return THEMES[0].accent;
  }

  function hasOwn(obj, key) {
    return !!obj && Object.prototype.hasOwnProperty.call(obj, key);
  }

  function fileName(path) {
    var text = String(path == null ? '' : path);
    var parts = text.split('/');
    return parts[parts.length - 1] || text;
  }

  function subNav(ctx, active) {
    var wrap = el('div', { style: { marginBottom: 'var(--sp-4)' } });
    wrap.appendChild(ui.segmented({
      items: [
        { label: '界面', value: 'main' },
        { label: '背屏', value: 'rear' }
      ],
      value: active,
      onChange: function (next) {
        if (next === active) return;
        ctx.router.replace('look', next);
      }
    }));
    return wrap;
  }

  /** 颜色 → rgba()；非法值回落到主题色 */
  function toRgba(color, alpha, fallback) {
    var hex = String(color == null ? '' : color).trim();
    if (hex.charAt(0) === '#') hex = hex.slice(1);
    if (hex.length === 3) hex = hex.charAt(0) + hex.charAt(0) + hex.charAt(1) + hex.charAt(1) + hex.charAt(2) + hex.charAt(2);
    if (hex.length !== 6 || /[^0-9a-f]/i.test(hex)) {
      hex = String(fallback || '').trim();
      if (hex.charAt(0) === '#') hex = hex.slice(1);
      if (hex.length === 3) hex = hex.charAt(0) + hex.charAt(0) + hex.charAt(1) + hex.charAt(1) + hex.charAt(2) + hex.charAt(2);
      if (hex.length !== 6 || /[^0-9a-f]/i.test(hex)) return 'rgba(255,255,255,' + alpha + ')';
    }
    var n = parseInt(hex, 16);
    return 'rgba(' + ((n >> 16) & 255) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',' + alpha + ')';
  }

  /* ==================================================================== main */

  function mountMain(host, ctx) {
    var state = ctx.state;
    var root = ui.page('外观与背屏', 'main');
    host.appendChild(root.root);
    root.body.appendChild(subNav(ctx, 'main'));

    var localBusy = false;
    var syncers = [];

    function hasApplyLook() {
      return !!(window.XJ && typeof window.XJ.applyLook === 'function');
    }

    function isBusy() {
      return localBusy || !!state.busy['look.theme'];
    }

    function draftAccent() {
      var value = ctx.draft('look.accent');
      return value == null || value === '' ? THEMES[0].accent : String(value);
    }

    function draftScale() {
      var value = Number(ctx.draft('look.scale'));
      return isFinite(value) ? value : 1;
    }

    function draftGlass() {
      var value = Number(ctx.draft('look.glass'));
      return value === 0 || value === 1 || value === 2 ? value : 1;
    }

    /** 即时预览：草稿值（可覆盖）交给外壳，不落盘 */
    function preview(overrides) {
      if (!hasApplyLook()) return;
      var look = {
        theme: ctx.draft('look.theme'),
        accent: ctx.draft('look.accent'),
        glass: draftGlass(),
        scale: draftScale(),
        background: ctx.draft('look.background')
      };
      if (overrides) {
        Object.keys(overrides).forEach(function (key) { look[key] = overrides[key]; });
      }
      window.XJ.applyLook(look);
    }

    function applySaved() {
      if (!hasApplyLook()) return;
      if (state.config && state.config.look) window.XJ.applyLook(state.config.look);
    }

    function sync() {
      syncers.forEach(function (fn) {
        try { fn(); } catch (e) { /* 单个同步失败不影响其它控件 */ }
      });
    }

    /* ---------------------------------------------------------- 主题 */
    var themeValue = ctx.draft('look.theme');
    var themeCard = ui.card({ title: '主题', sub: '切换主题会同时把对应主色写入强调色' });
    themeCard.appendChild(ui.chips({
      items: THEMES.map(function (item) {
        return { value: item.value, label: item.label, hint: item.value + ' · ' + item.accent };
      }),
      value: themeValue,
      onChange: function (next) {
        ctx.actions.setDraft('look.theme', next);
        var accent = accentOf(next);
        if (accent) ctx.actions.setDraft('look.accent', accent);
        sync();
        preview();
      }
    }));
    root.body.appendChild(themeCard);

    /* -------------------------------------------------------- 强调色 */
    var accentCard = ui.card({ title: '强调色', sub: '作用于按钮、进度条、背屏预览' });
    var accentBadge = ui.badge(String(draftAccent()), 'accent');
    var accentInput = ui.input({
      type: 'color',
      value: draftAccent(),
      label: '强调色',
      onInput: function (value) {
        ctx.actions.setDraft('look.accent', value);
        sync();
        preview();
      }
    });
    accentInput.style.width = 'var(--sp-7)';
    accentInput.style.height = 'var(--sp-7)';
    accentInput.style.padding = '0';
    accentInput.style.borderRadius = 'var(--r-xs)';
    accentCard.appendChild(ui.row({
      title: '自定义颜色',
      desc: '点右侧取色器，或直接点下方色点',
      control: accentInput
    }));

    var dotWrap = el('div.chips', { role: 'group', 'aria-label': '常用强调色' });
    ACCENTS.forEach(function (hex) {
      var btn = el('button', {
        type: 'button',
        'aria-pressed': 'false',
        'aria-label': '强调色 ' + hex,
        title: hex
      });
      btn.dataset.value = hex;
      btn.style.width = 'var(--sp-6)';
      btn.style.height = 'var(--sp-6)';
      btn.style.minHeight = 'var(--sp-6)';
      btn.style.padding = '0';
      btn.style.borderRadius = '50%';
      btn.style.backgroundColor = hex;
      btn.addEventListener('click', function () {
        ctx.actions.setDraft('look.accent', hex);
        sync();
        preview();
      });
      dotWrap.appendChild(btn);
    });
    accentCard.appendChild(dotWrap);

    function syncAccent() {
      var value = draftAccent();
      accentBadge.textContent = value.toUpperCase();
      if (accentInput.value.toLowerCase() !== value.toLowerCase()) accentInput.value = value;
      dotWrap.querySelectorAll('button').forEach(function (btn) {
        var on = String(btn.dataset.value).toLowerCase() === value.toLowerCase();
        btn.setAttribute('aria-pressed', String(on));
        btn.style.boxShadow = on
          ? '0 0 0 2px var(--accent)'
          : 'inset 0 0 0 1px var(--glass-line)';
      });
    }
    accentCard.appendChild(el('div.note', {
      text: '强调色会立即预览；只有点「立即应用」保存成功后，才会在下次启动时保持。'
    }));
    syncers.push(syncAccent);
    root.body.appendChild(accentCard);

    /* ---------------------------------------------------- 玻璃质感 */
    var glassCard = ui.card({ title: '玻璃质感' });
    var glassSeg = ui.segmented({
      items: [
        { label: '微弱', value: 0 },
        { label: '标准', value: 1 },
        { label: '明显', value: 2 }
      ],
      value: draftGlass(),
      onChange: function (next) {
        ctx.actions.setDraft('look.glass', Number(next));
        preview();
      }
    });
    glassCard.appendChild(glassSeg);
    glassCard.appendChild(el('div.note', {
      text: '档位越高折射越明显；低性能设备会自动降级为毛玻璃，功能不受影响。'
    }));
    root.body.appendChild(glassCard);

    /* --------------------------------------------------------- 缩放 */
    var scaleBadge = ui.badge(Math.round(draftScale() * 100) + '%', 'accent');
    var scaleCard = ui.card({ title: '缩放', side: scaleBadge });
    var scaleRange = ui.range({
      min: 0.85,
      max: 1.15,
      step: 0.01,
      value: draftScale(),
      label: '界面缩放',
      ends: ['85%', '115%'],
      onInput: function (value) {
        ctx.actions.setDraft('look.scale', value);
        scaleBadge.textContent = Math.round(value * 100) + '%';
        preview();
        syncDirty();
      }
    });
    scaleCard.appendChild(scaleRange);
    scaleCard.appendChild(el('div.note', { text: '缩放同时影响字号与卡片间距，仅在预览中即时生效。' }));
    syncers.push(function () {
      var percent = Math.round(draftScale() * 100) + '%';
      scaleBadge.textContent = percent;
      var input = scaleRange.input;
      if (input && Number(input.value) !== draftScale()) input.value = String(draftScale());
    });
    root.body.appendChild(scaleCard);

    /* --------------------------------------------------------- 背景 */
    var bgCard = ui.card({ title: '背景' });
    var bgName = el('div.row-title', { text: '' });
    bgCard.appendChild(ui.row({
      title: '当前背景',
      desc: '图片仅本地使用，不上传',
      control: bgName
    }));

    var pickBtn = ui.button({ text: '选择图片', kind: 'secondary' });
    var resetBtn = ui.button({ text: '恢复默认', kind: 'secondary' });
    var bgButtons = el('div', { style: { display: 'flex', gap: 'var(--sp-2)', marginTop: 'var(--sp-3)' } });
    pickBtn.style.flex = '1';
    resetBtn.style.flex = '1';
    bgButtons.appendChild(pickBtn);
    bgButtons.appendChild(resetBtn);
    bgCard.appendChild(bgButtons);

    var bgStatus = el('div.note', { text: '' });
    bgCard.appendChild(bgStatus);

    function bgLabel() {
      var value = ctx.draft('look.background');
      if (value == null || value === '' || value === 'default') return '深色流光（默认）';
      return fileName(value);
    }

    function syncBg() {
      bgName.textContent = bgLabel();
    }

    pickBtn.addEventListener('click', function () {
      if (isBusy()) return;
      pickBtn.disabled = true;
      pickBtn.textContent = '选择中…';
      bgStatus.textContent = '正在打开系统图片选择器…';
      ctx.api.pickImage().then(function (res) {
        var data = (res && res.data) || {};
        if (res && res.ok && data.path) {
          ctx.actions.setDraft('look.background', data.path);
          syncBg();
          preview();
          bgStatus.textContent = '已选择：' + fileName(data.path) + '（未保存，仅预览）';
          ui.toast('已选择背景图片，记得点「立即应用」', 'info');
          syncDirty();
        } else if (data.cancelled) {
          bgStatus.textContent = '已取消选择' + (res && res.err ? '：' + res.err : '') + '。当前仍使用「' + bgLabel() + '」。';
          ui.toast('已取消选择图片', 'info');
        } else {
          var reason = (res && res.err) || '未知原因';
          bgStatus.textContent = '选择图片失败：' + reason + '。可改用「恢复默认」或稍后重试。';
          ui.toast('选择图片失败：' + reason, 'err');
        }
      }).catch(function (err) {
        bgStatus.textContent = '选择图片失败：' + err + '。可改用「恢复默认」。';
        ui.toast('选择图片失败', 'err');
      }).then(function () {
        pickBtn.disabled = false;
        pickBtn.textContent = '选择图片';
      });
    });

    resetBtn.addEventListener('click', function () {
      ctx.actions.setDraft('look.background', 'default');
      syncBg();
      preview();
      bgStatus.textContent = '已切回深色流光（默认）背景，保存后生效。';
      syncDirty();
    });

    syncers.push(syncBg);
    root.body.appendChild(bgCard);

    /* ------------------------------------------------------- 应用区 */
    var applyCard = ui.card({ compact: true, title: '应用' });
    var applyBtn = ui.button({ text: '立即应用', kind: 'primary', wide: true, onClick: doCommit });
    applyCard.appendChild(applyBtn);
    var dirtyNote = el('div.note', { text: '' });
    applyCard.appendChild(dirtyNote);
    var statusNote = el('div.note', { text: '' });
    applyCard.appendChild(statusNote);
    root.body.appendChild(applyCard);

    if (!hasApplyLook()) {
      applyCard.appendChild(el('div.note', {
        text: '当前外壳未提供即时预览接口（XJ.applyLook），改动会在保存后由外壳自行刷新。'
      }));
    }

    function setBusy(next) {
      localBusy = next;
      applyBtn.disabled = next;
      applyBtn.textContent = next ? '执行中…' : '立即应用';
    }

    function syncDirty() {
      var count = LOOK_KEYS.filter(function (key) { return ctx.hasDraft(key); }).length;
      dirtyNote.textContent = count
        ? '有 ' + count + ' 项未保存的修改（预览中，未写入配置）'
        : '全部外观设置已保存';
      if (!localBusy) {
        applyBtn.disabled = isBusy();
        applyBtn.textContent = isBusy() ? '执行中…' : '立即应用';
      }
    }

    function doCommit() {
      if (isBusy()) return;
      var keys = LOOK_KEYS.filter(function (key) { return ctx.hasDraft(key); });
      if (!keys.length) {
        applySaved();
        statusNote.textContent = '没有未保存的修改，已按已保存配置重新应用。';
        ui.toast('没有需要保存的修改', 'info');
        sync();
        return;
      }

      setBusy(true);
      statusNote.textContent = '正在保存…';
      ctx.actions.commit(keys).then(function (res) {
        setBusy(false);
        var applied = (res && res.applied) || [];
        var rejected = (res && res.rejected) || [];

        if (rejected.length) {
          statusNote.textContent = '未保存：' + rejected.map(function (item) {
            return (LOOK_LABEL[item.key] || item.key) + '（' + (item.reason || '未知原因') + '）';
          }).join('；') + '。修改仍保留在界面上，可调整后重试。';
          ui.toast('有 ' + rejected.length + ' 项未保存', 'err');
          sync();
          return;
        }
        if (!applied.length) {
          statusNote.textContent = '保存失败：' + ((res && res.err) || '未知原因') + '。修改仍保留，可重试。';
          ui.toast('保存失败', 'err');
          sync();
          return;
        }

        applySaved();
        statusNote.textContent = '已保存 ' + applied.length + ' 项并已应用。';
        ui.toast('外观已保存并应用', 'ok');
        sync();
      }).catch(function (err) {
        setBusy(false);
        statusNote.textContent = '保存失败：' + err + '。修改仍保留，可重试。';
        ui.toast('保存失败：' + err, 'err');
        sync();
      });
    }

    syncers.push(syncDirty);
    sync();
    statusNote.textContent = '提示：缩放、玻璃质感、强调色、背景会即时预览；点「立即应用」才写入配置。';

    var off = XJ.state.subscribe(function (kind) {
      // 其它页面/外壳改了配置时，同步一次控件状态（不改草稿）
      if (kind === 'commit' || kind === 'busy') sync();
    });

    return {
      unmount: function () {
        if (off) off();
        // 离开页面时把预览回滚为已保存配置，避免“看得到但没保存”的错觉
        applySaved();
      }
    };
  }

  /* ==================================================================== rear */

  function mountRear(host, ctx) {
    var state = ctx.state;
    var root = ui.page('外观与背屏', 'rear');
    host.appendChild(root.root);
    root.body.appendChild(subNav(ctx, 'rear'));

    var localBusy = false;
    var alive = true;

    function rearConfig() {
      return (state.config && state.config.rear) || {};
    }

    function battery() {
      return (state.device && state.device.battery) || null;
    }

    function previewState() {
      return state.preview || {};
    }

    function rearSupported() {
      var cfg = rearConfig();
      if (hasOwn(cfg, 'supported')) {
        if (cfg.supported === false) return false;
        if (cfg.supported === true) return true;
      }
      var caps = (state.device && state.device.caps) || {};
      if (caps.rear === false) return false;
      if (caps.rear === true) return true;
      return null; // 未确认
    }

    function isBusy() {
      return localBusy || !!state.busy['rear.enabled'] || !!state.busy['rear'];
    }

    function draftFields() {
      var list = ctx.draft('rear.fields');
      var out = [];
      if (Array.isArray(list)) {
        list.forEach(function (value) {
          if (FIELD_LABEL[value] && out.indexOf(value) < 0) out.push(value);
        });
      }
      return out.slice(0, 4);
    }

    function draftFontScale() {
      var value = Number(ctx.draft('rear.fontScale'));
      return value === 0.85 || value === 1 || value === 1.2 ? value : 1;
    }

    function draftAccent() {
      var value = ctx.draft('rear.accent');
      return value == null || value === '' ? accentOf(undefined) : String(value);
    }

    /** 契约路径 rear.bg；仅兼容旧数据里的 rear.background */
    function rearBgValue() {
      var value = ctx.draft('rear.bg');
      if (value === undefined) value = ctx.draft('rear.background');
      if (value === undefined) {
        var cfg = rearConfig();
        value = cfg.background !== undefined ? cfg.background : cfg.bg;
      }
      return value;
    }

    function rearBgLabel() {
      var value = rearBgValue();
      if (value == null || value === '' || value === 'default') return '深色流光（默认）';
      return fileName(value);
    }

    function fieldText(key) {
      var bat = battery();
      var pv = previewState();
      var soc = Number(pv.rearSoc);
      if (!isFinite(soc)) soc = bat && bat.soc != null ? Number(bat.soc) : 0;
      var charging = !!pv.rearCharging;
      if (!bat) return { label: FIELD_LABEL[key] || key, text: '未读取' };
      switch (key) {
        case 'temp':
          return { label: '温度', text: bat.tempC == null ? '未读取' : u.fixed(bat.tempC, 1) + ' ℃' };
        case 'soc':
          return { label: '电量', text: u.clamp(Math.round(soc), 0, 100) + ' %' };
        case 'volt':
          return { label: '电压', text: bat.voltageV == null ? '未读取' : u.fixed(bat.voltageV, 2) + ' V' };
        case 'current':
          return { label: '电流', text: bat.currentA == null ? '未读取' : u.fixed(bat.currentA, 2) + ' A' };
        case 'power':
          return { label: '功率', text: bat.powerW == null ? '未读取' : u.fixed(Math.abs(bat.powerW), 1) + ' W' };
        case 'status':
          return { label: '状态', text: charging ? '充电中' : '放电中' };
        case 'design':
          return { label: '设计容量', text: u.num(bat.designMah, 0) + ' mAh' };
        case 'full':
          return { label: '满充容量', text: u.num(bat.fullMah, 0) + ' mAh' };
        case 'health':
          return { label: '健康度', text: bat.health || '未读取' };
        case 'cycle':
          return { label: '循环', text: bat.cycles == null ? '未读取' : bat.cycles + ' 次' };
        case 'protocol':
          return { label: '协议', text: bat.proto || '未读取' };
        case 'remaining':
          return { label: '剩余容量', text: u.num(bat.remainMah, 0) + ' mAh' };
        case 'life':
          return { label: '寿命', text: bat.soh == null ? '未读取' : bat.soh + ' %' };
        case 'spoof':
          return { label: '伪装', text: '未读取' };
        default:
          return { label: key, text: '未读取' };
      }
    }

    /* --------------------------------------------------------- 预览卡片 */
    var supported = rearSupported();
    var supportedBadge = supported === false
      ? { text: '本机无背屏', kind: 'warn' }
      : (supported === true ? { text: '已支持', kind: 'good' } : { text: '能力未确认', kind: 'plain' });

    var previewCard = ui.card({
      title: '预览',
      badge: supportedBadge,
      sub: '仅示意，不改变真实背屏'
    });
    var rearHost = el('div.rear-host');
    var rearFrame = el('div.rear-frame');
    var canvas = el('canvas', { role: 'img', 'aria-label': '背屏卡片预览（示意）', title: '背屏卡片预览（示意）' });
    rearFrame.appendChild(canvas);
    rearHost.appendChild(rearFrame);
    previewCard.appendChild(rearHost);
    if (supported === false) {
      previewCard.appendChild(el('div.note', {
        text: '系统未检测到背屏宿主，下面的预览与设置仍可调整，但不会作用到真实设备。'
      }));
    }
    root.body.appendChild(previewCard);

    /* ------------------------------------------------------------ 绘制 */
    var W = 976;
    var H = 596;
    var SAFE = 0.3033;              // 左侧挖孔安全区宽度占比（0–30.33% 纯黑）
    var DPR = Math.min(window.devicePixelRatio || 1, 2);
    var ctx2d = null;
    var tokenCache = null;
    var bgImage = { src: '', ready: false, el: null };
    var frameId = 0;
    var lastPaint = 0;
    var mq = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;

    function reducedMotion() {
      return !!(mq && mq.matches);
    }

    canvas.width = Math.round(W * DPR);
    canvas.height = Math.round(H * DPR);

    try {
      ctx2d = canvas.getContext('2d');
    } catch (e) {
      ctx2d = null;
    }

    if (!ctx2d) {
      rearFrame.appendChild(ui.empty('当前环境不支持 canvas 预览'));
      return {
        unmount: function () { alive = false; }
      };
    }

    function tokens() {
      if (tokenCache) return tokenCache;
      var cs = window.getComputedStyle(document.documentElement);
      function read(name, fallback) {
        var value = (cs.getPropertyValue(name) || '').trim();
        return value || fallback;
      }
      // 兜底值仅取自 tokens.css，防止 getComputedStyle 读不到时画不出字
      // 背屏面板固定纯黑底，前景必须用高对比白系；
      // 这里刻意不读浅色界面的 --ink，否则会出现黑底黑字。
      tokenCache = {
        ink: '#ffffff',
        ink2: 'rgba(255, 255, 255, 0.72)',
        ink3: 'rgba(255, 255, 255, 0.5)',
        font: read('--font', 'system-ui, sans-serif'),
        accent: read('--accent', '#38bdf8')
      };
      return tokenCache;
    }

    function setBgImage(src) {
      var value = src == null ? '' : String(src);
      if (value === '' || value === 'default') {
        bgImage.src = '';
        bgImage.ready = false;
        bgImage.el = null;
        return;
      }
      if (bgImage.src === value) return;
      bgImage.src = value;
      bgImage.ready = false;
      var img = new Image();
      img.onload = function () {
        if (!alive || bgImage.src !== value) return;
        bgImage.el = img;
        bgImage.ready = true;
        redraw();
      };
      img.onerror = function () {
        if (bgImage.src !== value) return;
        bgImage.ready = false;
        bgImage.el = null;
        redraw();
      };
      img.src = value;
    }

    function draw(ts) {
      if (!ctx2d) return;
      var c = ctx2d;
      var T = tokens();
      var accent = draftAccent();
      var fontScale = draftFontScale();
      var pv = previewState();
      var soc = Number(pv.rearSoc);
      if (!isFinite(soc)) soc = 82;
      soc = u.clamp(soc, 0, 100);
      var charging = !!pv.rearCharging;
      var bat = battery();
      var time = reducedMotion() ? 0 : (typeof ts === 'number' ? ts : 0);

      c.setTransform(DPR, 0, 0, DPR, 0, 0);
      c.clearRect(0, 0, W, H);
      // 背屏物理黑底（不是主题色）
      c.fillStyle = '#000000';
      c.fillRect(0, 0, W, H);

      var contentX = W * SAFE;
      var cx = contentX + (W - contentX) / 2;
      var cy = H * 0.5 + 4;
      var r = 132;

      // 内容区裁剪：左侧挖孔区保持纯黑
      c.save();
      c.beginPath();
      c.rect(contentX, 0, W - contentX, H);
      c.clip();

      // 自定义背景图（仅内容区，压暗后保证读数可读）
      if (bgImage.ready && bgImage.el) {
        var bw = bgImage.el.width || 1;
        var bh = bgImage.el.height || 1;
        var cover = Math.max((W - contentX) / bw, H / bh);
        var dw = bw * cover;
        var dh = bh * cover;
        c.globalAlpha = 0.85;
        c.drawImage(bgImage.el, contentX + (W - contentX - dw) / 2, (H - dh) / 2, dw, dh);
        c.globalAlpha = 1;
        c.fillStyle = 'rgba(0,0,0,0.44)';
        c.fillRect(contentX, 0, W - contentX, H);
      }

      /* ---------- 顶部状态胶囊 ---------- */
      var capText = (charging ? '充电中' : '放电中') + ' · ' + Math.round(soc) + '%';
      var capFont = Math.round(17 * fontScale);
      c.font = '600 ' + capFont + 'px ' + T.font;
      var capTextW = c.measureText(capText).width;
      var capH = capFont + 18;
      var capW = capTextW + 44;
      var capX = u.clamp(cx, contentX + capW / 2 + 16, W - capW / 2 - 16);
      var capY = 22;
      c.beginPath();
      var capR = capH / 2;
      c.moveTo(capX - capW / 2 + capR, capY);
      c.lineTo(capX + capW / 2 - capR, capY);
      c.arc(capX + capW / 2 - capR, capY + capR, capR, -Math.PI / 2, Math.PI / 2);
      c.lineTo(capX - capW / 2 + capR, capY + capH);
      c.arc(capX - capW / 2 + capR, capY + capR, capR, Math.PI / 2, Math.PI * 1.5);
      c.closePath();
      c.fillStyle = toRgba(accent, 0.16, T.accent);
      c.fill();
      c.lineWidth = 1;
      c.strokeStyle = toRgba(accent, 0.42, T.accent);
      c.stroke();
      c.fillStyle = T.ink;
      c.textAlign = 'center';
      c.textBaseline = 'middle';
      c.fillText(capText, capX, capY + capH / 2 + 1);

      /* ---------- 中心功率光环 ---------- */
      // 轨道
      c.beginPath();
      c.arc(cx, cy, r, 0, Math.PI * 2);
      c.lineWidth = 12;
      c.strokeStyle = toRgba(accent, 0.16, T.accent);
      c.stroke();

      // 液面（电量填充，裁到圆内）
      var frac = soc / 100;
      var level = cy + r - 2 * r * frac;
      c.save();
      c.beginPath();
      c.arc(cx, cy, r - 6, 0, Math.PI * 2);
      c.clip();
      c.beginPath();
      var phase = time / 1000 * 1.6;
      var step = 14;
      c.moveTo(cx - r, level);
      for (var x = cx - r; x <= cx + r; x += step) {
        var wave = Math.sin((x - cx) * 0.045 + phase) * 5 + Math.sin((x - cx) * 0.02 - phase * 0.7) * 2.5;
        c.lineTo(x, level + wave);
      }
      c.lineTo(cx + r, cy + r);
      c.lineTo(cx - r, cy + r);
      c.closePath();
      c.fillStyle = toRgba(accent, 0.2, T.accent);
      c.fill();
      c.restore();

      // 进度弧
      c.beginPath();
      c.arc(cx, cy, r, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * frac, false);
      c.lineWidth = 12;
      c.lineCap = 'round';
      c.strokeStyle = accent;
      c.shadowColor = toRgba(accent, 0.55, T.accent);
      c.shadowBlur = 16;
      c.stroke();
      c.shadowBlur = 0;
      c.lineCap = 'butt';

      // 中心功率数字
      var powerText = bat && bat.powerW != null ? u.fixed(Math.abs(bat.powerW), 1) : '—';
      var bigFont = Math.round(66 * fontScale);
      var unitFont = Math.round(24 * fontScale);
      c.textAlign = 'center';
      c.textBaseline = 'middle';
      c.fillStyle = T.ink;
      c.font = '700 ' + bigFont + 'px ' + T.font;
      var powerW = c.measureText(powerText).width;
      c.font = '600 ' + unitFont + 'px ' + T.font;
      var unitW = c.measureText('W').width;
      var totalW = powerW + unitW + 8;
      var startX = cx - totalW / 2;
      c.font = '700 ' + bigFont + 'px ' + T.font;
      c.textAlign = 'left';
      c.fillText(powerText, startX, cy - 8);
      c.fillStyle = T.ink2;
      c.font = '600 ' + unitFont + 'px ' + T.font;
      c.fillText('W', startX + powerW + 8, cy - 8 + bigFont * 0.26);

      c.textAlign = 'center';
      c.fillStyle = T.ink3;
      c.font = '500 ' + Math.round(16 * fontScale) + 'px ' + T.font;
      c.fillText('实时功率', cx, cy + 44);

      /* ---------- 四角数据（按所选字段顺序） ---------- */
      var fields = draftFields();
      var padX = 26;
      var corners = [
        { x: contentX + padX, y: 96, align: 'left' },
        { x: W - padX, y: 96, align: 'right' },
        { x: contentX + padX, y: H - 70, align: 'left' },
        { x: W - padX, y: H - 70, align: 'right' }
      ];
      fields.forEach(function (key, i) {
        var slot = corners[i];
        if (!slot) return;
        var item = fieldText(key);
        c.textAlign = slot.align;
        c.textBaseline = 'alphabetic';
        c.fillStyle = T.ink3;
        c.font = '500 ' + Math.round(15 * fontScale) + 'px ' + T.font;
        c.fillText(item.label, slot.x, slot.y);
        c.fillStyle = T.ink;
        c.font = '600 ' + Math.round(24 * fontScale) + 'px ' + T.font;
        c.fillText(item.text, slot.x, slot.y + Math.round(30 * fontScale));
      });

      // 未选的角落位置留白，不画占位符（避免伪造数据）

      c.restore();
    }

    function redraw() {
      draw(Date.now());
    }

    function loop(ts) {
      if (!alive) return;
      frameId = window.requestAnimationFrame(loop);
      if (document.hidden) return;
      if (ts - lastPaint < 40) return; // 约 25fps，够用且省电
      lastPaint = ts;
      draw(ts);
    }

    function startLoop() {
      if (!alive) return;
      if (reducedMotion()) {
        stopLoop();
        redraw();
        return;
      }
      if (frameId) return;
      lastPaint = 0;
      frameId = window.requestAnimationFrame(loop);
    }

    function stopLoop() {
      if (frameId) window.cancelAnimationFrame(frameId);
      frameId = 0;
    }

    function onVisibility() {
      if (document.hidden) stopLoop();
      else startLoop();
    }

    function onMotionPref() {
      if (reducedMotion()) {
        stopLoop();
        redraw();
      } else {
        startLoop();
      }
    }

    document.addEventListener('visibilitychange', onVisibility);
    if (mq && mq.addEventListener) mq.addEventListener('change', onMotionPref);
    else if (mq && mq.addListener) mq.addListener(onMotionPref);

    setBgImage(rearBgValue());
    startLoop();
    redraw(); // 首帧同步画一次，避免 rAF 被后台节流时闪黑

    /* ----------------------------------------------------- 开关（enabled） */
    var switchCard = ui.card({ title: '背屏卡片' });
    var enabledRow = ui.row({
      title: '启用背屏卡片',
      desc: '关闭后背屏恢复系统默认显示',
      control: ui.toggle({
        checked: !!ctx.draft('rear.enabled'),
        label: '启用背屏卡片',
        onChange: function (next) {
          ctx.actions.setDraft('rear.enabled', next);
          sync();
          redraw();
        }
      })
    });
    switchCard.appendChild(enabledRow);

    if (hasOwn(rearConfig(), 'keepOn')) {
      switchCard.appendChild(ui.row({
        title: '息屏保持',
        desc: '屏幕熄灭后仍保持卡片显示',
        last: true,
        control: ui.toggle({
          checked: !!ctx.draft('rear.keepOn'),
          label: '息屏保持',
          onChange: function (next) {
            ctx.actions.setDraft('rear.keepOn', next);
            sync();
          }
        })
      }));
    } else {
      switchCard.appendChild(el('div.note', {
        text: '当前配置中没有「息屏保持」项，只有启用开关可用。'
      }));
    }
    root.body.appendChild(switchCard);

    /* ------------------------------------------------------- 显示内容 */
    var fieldsCard = ui.card({ title: '显示内容', sub: '最多 4 项，按顺序显示在四角' });
    var fieldsWrap = el('div');
    fieldsCard.appendChild(fieldsWrap);

    function renderFieldChips(value) {
      fieldsWrap.replaceChildren();
      fieldsWrap.appendChild(ui.chips({
        multi: true,
        items: FIELDS.map(function (item) { return { value: item.value, label: item.label }; }),
        value: value,
        onChange: function (next) {
          if (next.length > 4) {
            ui.toast('最多只能选 4 项，本次修改未生效', 'warn');
            renderFieldChips(value);
            return;
          }
          // 保持用户点选顺序：旧顺序在前，新加的追加在后
          var merged = [];
          value.forEach(function (key) {
            if (next.indexOf(key) >= 0 && merged.indexOf(key) < 0) merged.push(key);
          });
          next.forEach(function (key) {
            if (merged.indexOf(key) < 0) merged.push(key);
          });
          ctx.actions.setDraft('rear.fields', merged);
          renderFieldChips(merged);
          sync();
          redraw();
        }
      }));
    }
    renderFieldChips(draftFields());
    fieldsCard.appendChild(el('div.note', {
      text: '四角顺序：左上 → 右上 → 左下 → 右下；未选的位置留空。'
    }));
    root.body.appendChild(fieldsCard);

    /* ------------------------------------------------- 字号 / 主色 / 背景 */
    var styleCard = ui.card({ title: '字号与配色' });
    styleCard.appendChild(ui.row({
      title: '字号',
      desc: '背屏读数整体缩放',
      control: ui.chips({
        items: FONT_SCALES,
        value: draftFontScale(),
        onChange: function (next) {
          ctx.actions.setDraft('rear.fontScale', Number(next));
          sync();
          redraw();
        }
      })
    }));

    var colorInput = ui.input({
      type: 'color',
      value: draftAccent(),
      label: '背屏主色',
      onInput: function (value) {
        ctx.actions.setDraft('rear.accent', value);
        sync();
        redraw();
      }
    });
    colorInput.style.width = 'var(--sp-7)';
    colorInput.style.height = 'var(--sp-7)';
    colorInput.style.padding = '0';
    colorInput.style.borderRadius = 'var(--r-xs)';
    styleCard.appendChild(ui.row({ title: '主色', desc: '光环与状态胶囊的颜色', control: colorInput }));

    var colorBadge = ui.badge(String(draftAccent()).toUpperCase(), 'accent');
    styleCard.appendChild(ui.statline('当前主色', colorBadge));

    var bgName = el('div.row-title', { text: rearBgLabel() });
    styleCard.appendChild(ui.row({ title: '背景', desc: '深色流光或自选图片', control: bgName }));

    var pickBtn = ui.button({ text: '选择图片', kind: 'secondary' });
    var resetBtn = ui.button({ text: '恢复默认', kind: 'secondary' });
    var bgButtons = el('div', { style: { display: 'flex', gap: 'var(--sp-2)', marginTop: 'var(--sp-3)' } });
    pickBtn.style.flex = '1';
    resetBtn.style.flex = '1';
    bgButtons.appendChild(pickBtn);
    bgButtons.appendChild(resetBtn);
    styleCard.appendChild(bgButtons);
    var bgStatus = el('div.note', { text: '' });
    styleCard.appendChild(bgStatus);

    pickBtn.addEventListener('click', function () {
      if (isBusy()) return;
      pickBtn.disabled = true;
      pickBtn.textContent = '选择中…';
      bgStatus.textContent = '正在打开系统图片选择器…';
      ctx.api.pickImage().then(function (res) {
        var data = (res && res.data) || {};
        if (res && res.ok && data.path) {
          ctx.actions.setDraft('rear.bg', data.path);
          bgName.textContent = rearBgLabel();
          setBgImage(data.path);
          redraw();
          bgStatus.textContent = '已选择：' + fileName(data.path) + '（未保存，仅预览）';
          ui.toast('已选择背屏背景，记得点「应用到背屏」', 'info');
          sync();
        } else if (data.cancelled) {
          bgStatus.textContent = '已取消选择' + (res && res.err ? '：' + res.err : '') + '。当前仍使用「' + rearBgLabel() + '」。';
          ui.toast('已取消选择图片', 'info');
        } else {
          var reason = (res && res.err) || '未知原因';
          bgStatus.textContent = '选择图片失败：' + reason + '。可改用「恢复默认」或稍后重试。';
          ui.toast('选择图片失败：' + reason, 'err');
        }
      }).catch(function (err) {
        bgStatus.textContent = '选择图片失败：' + err + '。可改用「恢复默认」。';
        ui.toast('选择图片失败', 'err');
      }).then(function () {
        pickBtn.disabled = false;
        pickBtn.textContent = '选择图片';
      });
    });

    resetBtn.addEventListener('click', function () {
      ctx.actions.setDraft('rear.bg', 'default');
      bgName.textContent = rearBgLabel();
      setBgImage('');
      redraw();
      bgStatus.textContent = '已切回深色流光（默认）背景，保存后生效。';
      sync();
    });

    styleCard.appendChild(el('div.note', {
      text: '配色与字号会立即反映在上方预览；保存后才会下发到背屏。'
    }));
    root.body.appendChild(styleCard);

    /* ---------------------------------------------------------- 模拟控制 */
    var simCard = ui.card({
      title: '模拟预览',
      badge: { text: '不改配置', kind: 'plain' },
      sub: '只重绘预览，不会写入配置，也不会下发到设备'
    });
    var socBadge = ui.badge(String(Math.round(Number(previewState().rearSoc) || 0)) + '%', 'plain');
    simCard.appendChild(ui.row({ title: '模拟电量', control: socBadge }));
    simCard.appendChild(ui.range({
      min: 0,
      max: 100,
      step: 1,
      value: u.clamp(Number(previewState().rearSoc) || 0, 0, 100),
      label: '模拟电量',
      ends: ['0%', '100%'],
      onInput: function (value) {
        if (!state.preview) state.preview = { rearSoc: 82, rearCharging: true, rearPlaying: true };
        state.preview.rearSoc = u.clamp(Math.round(value), 0, 100);
        socBadge.textContent = state.preview.rearSoc + '%';
        redraw();
      }
    }));
    simCard.appendChild(ui.row({
      title: '充电 / 放电',
      desc: '影响状态胶囊与「状态」字段显示',
      control: ui.segmented({
        items: [
          { label: '充电', value: true },
          { label: '放电', value: false }
        ],
        value: !!previewState().rearCharging,
        onChange: function (next) {
          if (!state.preview) state.preview = { rearSoc: 82, rearCharging: true, rearPlaying: true };
          state.preview.rearCharging = !!next;
          redraw();
        }
      })
    }));
    root.body.appendChild(simCard);

    /* -------------------------------------------------------- 应用到背屏 */
    var applyCard = ui.card({ compact: true, title: '应用' });
    var applyBtn = ui.button({ text: '应用到背屏', kind: 'primary', wide: true, onClick: doApply });
    applyCard.appendChild(applyBtn);
    var dirtyNote = el('div.note', { text: '' });
    applyCard.appendChild(dirtyNote);
    var statusNote = el('div.note', {
      text: supported === false ? '本机无背屏：可以保存配置，但不会生效。' : ''
    });
    applyCard.appendChild(statusNote);
    root.body.appendChild(applyCard);

    function rearKeys() {
      var keys = REAR_KEYS.slice();
      if (hasOwn(rearConfig(), 'keepOn')) keys.push('rear.keepOn');
      return keys;
    }

    function setBusy(next) {
      localBusy = next;
      applyBtn.disabled = next;
      applyBtn.textContent = next ? '执行中…' : '应用到背屏';
    }

    function sync() {
      var keys = rearKeys();
      var count = keys.filter(function (key) { return ctx.hasDraft(key); }).length;
      dirtyNote.textContent = count
        ? '有 ' + count + ' 项未保存的修改'
        : '全部背屏设置已保存';
      var accent = draftAccent();
      colorBadge.textContent = accent.toUpperCase();
      if (colorInput.value.toLowerCase() !== accent.toLowerCase()) colorInput.value = accent;
      bgName.textContent = rearBgLabel();
      if (!localBusy) {
        applyBtn.disabled = isBusy();
        applyBtn.textContent = isBusy() ? '执行中…' : '应用到背屏';
      }
    }

    function doApply() {
      if (isBusy()) return;
      var keys = rearKeys().filter(function (key) { return ctx.hasDraft(key); });
      if (!keys.length) {
        statusNote.textContent = '没有未保存的修改，未下发。';
        ui.toast('没有需要保存的修改', 'info');
        sync();
        return;
      }

      setBusy(true);
      statusNote.textContent = '正在保存…';
      ctx.actions.commit(keys).then(function (res) {
        var applied = (res && res.applied) || [];
        var rejected = (res && res.rejected) || [];
        if (rejected.length) {
          setBusy(false);
          statusNote.textContent = '未保存：' + rejected.map(function (item) {
            return (REAR_LABEL[item.key] || item.key) + '（' + (item.reason || '未知原因') + '）';
          }).join('；') + '。修改仍保留，可调整后重试。';
          ui.toast('有 ' + rejected.length + ' 项未保存', 'err');
          sync();
          return;
        }
        if (!applied.length) {
          setBusy(false);
          statusNote.textContent = '保存失败：' + ((res && res.err) || '未知原因') + '。修改仍保留，可重试。';
          ui.toast('保存失败', 'err');
          sync();
          return;
        }

        statusNote.textContent = '已保存 ' + applied.length + ' 项，正在下发…';
        var value = {
          enabled: ctx.draft('rear.enabled'),
          fields: ctx.draft('rear.fields'),
          fontScale: ctx.draft('rear.fontScale'),
          accent: ctx.draft('rear.accent'),
          bg: rearBgValue()
        };
        if (hasOwn(rearConfig(), 'keepOn')) value.keepOn = ctx.draft('rear.keepOn');

        return ctx.actions.apply({ target: 'rear', value: value }).then(function (out) {
          setBusy(false);
          if (out && out.ok) {
            var data = out.data || {};
            if (data.accepted === false || data.pending) {
              statusNote.textContent = '已保存，未生效' + (data.reason ? '：' + data.reason : '') +
                '。配置已写入，控制层接入后才会作用到真实背屏。';
              ui.toast('已保存，未生效', 'warn');
            } else {
              statusNote.textContent = '已保存并已下发到背屏。';
              ui.toast('背屏设置已生效', 'ok');
            }
          } else {
            statusNote.textContent = '已保存，但应用失败：' + ((out && out.err) || '未知原因') +
              '。可稍后重试，或检查背屏宿主是否可用。';
            ui.toast('已保存，未生效', 'warn');
          }
          sync();
        });
      }).catch(function (err) {
        setBusy(false);
        statusNote.textContent = '保存失败：' + err + '。修改仍保留，可重试。';
        ui.toast('保存失败：' + err, 'err');
        sync();
      });
    }

    sync();

    var off = XJ.state.subscribe(function (kind) {
      if (kind === 'device') {
        tokenCache = null;
        redraw();
      } else if (kind === 'commit') {
        tokenCache = null;
        sync();
        redraw();
      } else if (kind === 'busy') {
        sync();
      }
    });

    return {
      unmount: function () {
        alive = false;
        stopLoop();
        document.removeEventListener('visibilitychange', onVisibility);
        if (mq && mq.removeEventListener) mq.removeEventListener('change', onMotionPref);
        else if (mq && mq.removeListener) mq.removeListener(onMotionPref);
        if (bgImage.el) bgImage.el.onload = null;
        if (bgImage.el) bgImage.el.onerror = null;
        bgImage.ready = false;
        bgImage.el = null;
        if (off) off();
        ctx2d = null;
        tokenCache = null;
      }
    };
  }

  /* ================================================================== 注册 */

  XJ.pages = XJ.pages || {};
  XJ.pages.look = {
    id: 'look',
    title: '外观',

    mount: function (host, ctx) {
      var sub = ctx && ctx.route && ctx.route.sub === 'rear' ? 'rear' : 'main';
      return sub === 'rear' ? mountRear(host, ctx) : mountMain(host, ctx);
    }
  };
})(window.XJ = window.XJ || {});