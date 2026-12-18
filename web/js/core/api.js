/* core/api.js — 接口层。原生桥存在时走原生，否则走 mock（预览）。
 * 统一返回 Promise<{ok, data, err}>，data.mode = 'live' | 'mock'。
 * apply(intent) 在前端只表达“用户意图”，落地由原生层映射到 K5：
 *   charge.power  -> charge_power.sh apply        （power_on / power_mode / power_custom_w）
 *   thermal.mode  -> thermal_core.sh apply        （default_mode）
 *   battery.*     -> battery_unlock.sh / battery_freepps.sh / battery_cloud.sh
 *   dtbo.*        -> battery_dtbo.sh preflight/flash
 * 本文件不拼 shell 命令、不触碰 sysfs。 */
(function (XJ) {
  'use strict';

  var native = window.XjNative || null;
  var seq = 0;
  var pending = Object.create(null);

  window.__xjDone = function (id, payload) {
    var entry = pending[id];
    if (!entry) return;
    delete pending[id];
    var res;
    try {
      res = typeof payload === 'string' ? JSON.parse(payload) : payload;
    } catch (e) {
      res = { ok: false, err: '原生返回数据无法解析' };
    }
    entry.resolve(res);
  };

  function callNative(op, args) {
    return new Promise(function (resolve) {
      if (!native) {
        resolve(null);
        return;
      }
      var id = 'c' + ++seq + '_' + Date.now().toString(36);
      pending[id] = { resolve: resolve };
      try {
        native.call(id, op, args ? JSON.stringify(args) : '{}');
      } catch (e) {
        delete pending[id];
        resolve({ ok: false, err: '原生调用失败：' + e });
      }
      setTimeout(function () {
        if (!pending[id]) return;
        delete pending[id];
        resolve({ ok: false, err: '原生调用超时（' + op + '）' });
      }, 12000);
    });
  }

  /* ------------------------------------------------------------------ mock */
  var mock = {
    t: Date.now(),
    soc: 82,
    charging: true,
    base: {
      config: {
        charge: { power: { enabled: true, target: 40 } },
        thermal: { enabled: true, mode: 'stock' },
        scene: {
          charge: { enabled: true, screenOn: 'unlimited', screenOff: 'level_1' },
          schedule: { enabled: false, from: 0, to: 0, level: 'level_1' },
          game: { enabled: true, level: 'unlimited', apps: [], fps: 0, bypass: false }
        },
        boost: { triple: false },
        bypass: { mode: 'auto', tempOn: 42, tempOff: 39, socThreshold: 80, currentA: 0.5 },
        battery: {
          unlock: true,
          pss: 'guard',
          freepps: false,
          cloudBlock: true,
          cycleMask: { enabled: false, value: 0 },
          fvGuard: true
        },
        rear: {
          enabled: true,
          fields: ['temp', 'soc', 'volt', 'current'],
          accent: '#376784',
          fontScale: 1,
          bg: 'default'
        },
        look: { theme: 'aurora', accent: '#376784', glass: 1, scale: 1, background: 'default' },
        dtbo: { slot: '_a', image: '', backupDir: '/sdcard/Download/dtbo_backup' }
      },
      rear: { supported: true },
      devices: [
        { model: '示例设备 · Xiaomi 15 Pro', code: 'haotian', os: 'Android 16（SDK 36）' }
      ],
      apps: [
        { pkg: 'com.miHoYo.Yuanshen', label: '原神' },
        { pkg: 'com.tencent.tmgp.sgame', label: '王者荣耀' },
        { pkg: 'com.miHoYo.hkrpg', label: '崩坏：星穹铁道' },
        { pkg: 'com.tencent.tmgp.pubgmhd', label: '和平精英' },
        { pkg: 'com.netease.party', label: '蛋仔派对' }
      ]
    }
  };

  function jitter(value, span) {
    return value + (Math.random() - 0.5) * span;
  }

  function mockStatus() {
    var now = Date.now();
    var phase = (now % 60000) / 60000;
    var temp = 33.4 + Math.sin(phase * Math.PI * 2) * 1.2;
    var currentA = 6.8 + Math.sin(phase * Math.PI * 2 + 1) * 0.9;
    var voltageV = 4.18;
    return {
      mode: 'mock',
      device: {
        model: mock.base.devices[0].model,
        code: mock.base.devices[0].code,
        os: mock.base.devices[0].os,
        appVersion: '4.0.0（预览）',
        root: true,
        rootKind: 'Magisk/APatch'
      },
      battery: {
        soc: mock.soc,
        status: mock.charging ? '充电中' : '放电中',
        charging: mock.charging,
        plug: '有线',
        currentA: currentA,
        voltageV: voltageV,
        powerW: Math.abs(currentA * voltageV),
        tempC: temp,
        fullMah: 4900,
        designMah: 5000,
        remainMah: Math.round(4900 * mock.soc / 100),
        cycles: 146,
        cyclesShown: 146,
        health: '良好',
        soh: 98,
        proto: 'PPS'
      },
      thermal: {
        mode: 'stock',
        bypassActive: false,
        zones: [
          { id: 'battery', label: '电池', tempC: temp },
          { id: 'conn_therm', label: '接口', tempC: temp + 0.7 },
          { id: 'charger_therm0', label: '充电芯片', tempC: temp + 1.8 },
          { id: 'cpu0-0', label: 'CPU', tempC: 41.2 },
          { id: 'gpu', label: 'GPU', tempC: 39.6 },
          { id: 'modem', label: '基带', tempC: 38.1 }
        ]
      },
      caps: {
        root: true,
        rootKind: 'Magisk/APatch',
        battery: true,
        thermal: true,
        rear: true,
        freepps: false,
        dtbo: true
      }
    };
  }

  var mockLog = [
    '12-12 14:02:11 [thermal] apply default_mode=stock rc=0',
    '12-12 14:02:12 [power] target=40W state=pending',
    '12-12 14:03:02 [battery] baa mount ok (auto)',
    '12-12 14:04:44 [cloud] guard on, payload remount skipped (unchanged)',
    '12-12 14:05:10 [rear] panel config synced fields=temp,soc,volt,current',
    '12-12 14:06:33 [thermal] zone heal check ok'
  ];

  var handlers = {
    'status': function () {
      return { ok: true, data: mockStatus() };
    },
    'config.get': function () {
      return { ok: true, data: JSON.parse(JSON.stringify(mock.base.config)) };
    },
    'config.set': function (args) {
      var patch = args || {};
      var keys = Object.keys(patch);
      return {
        ok: true,
        data: { applied: keys, rejected: [], mode: 'mock' }
      };
    },
    'apply': function (args) {
      var target = (args && args.target) || '';
      return {
        ok: true,
        data: {
          accepted: true,
          pending: true,
          target: target,
          reason: '已保存配置；控制层（K5 直连）尚未接入，未对硬件生效',
          mode: 'mock'
        }
      };
    },
    'rear.get': function () {
      return { ok: true, data: { supported: mock.base.rear.supported, mode: 'mock' } };
    },
    'rear.set': function (args) {
      return { ok: true, data: { applied: Object.keys(args || {}), rejected: [], mode: 'mock' } };
    },
    'log.tail': function (args) {
      var n = (args && args.n) || 40;
      return { ok: true, data: { lines: mockLog.slice(-n), mode: 'mock' } };
    },
    'diag.run': function () {
      return {
        ok: true,
        data: {
          mode: 'mock',
          checks: [
            { name: 'Root 授权', ok: true, detail: 'Magisk 检测到 su' },
            { name: '电池节点', ok: true, detail: '/sys/class/power_supply/battery 可读' },
            { name: '温区节点', ok: true, detail: '10 个温区可读' },
            { name: '背屏宿主', ok: true, detail: 'com.xiaomi.subscreencenter 已安装' },
            { name: 'K5 控制层', ok: false, detail: '未接入（本期只读）' }
          ],
          text: '预览环境：以上为示例诊断结果，不代表真机状态。'
        }
      };
    },
    'apps.list': function () {
      return { ok: true, data: { apps: mock.base.apps, mode: 'mock' } };
    },
    'pick.image': function () {
      return { ok: false, data: { cancelled: true, mode: 'mock' }, err: '预览环境不能访问文件选择器' };
    },
    'update.check': function () {
      return {
        ok: true,
        data: { version: '4.0.0', latest: '4.0.0', hasUpdate: false, changelog: '界面重构预览版', mode: 'mock' }
      };
    },
    'share': function () {
      return { ok: true, data: { mode: 'mock' } };
    }
  };

  function request(op, args) {
    return callNative(op, args).then(function (res) {
      if (res && typeof res.ok === 'boolean') {
        if (res.data && res.data.mode == null) res.data.mode = 'live';
        return res;
      }
      var handler = handlers[op];
      if (!handler) return { ok: false, err: '未实现的接口：' + op };
      var out;
      try {
        out = handler(args || {});
      } catch (e) {
        return { ok: false, err: '接口异常：' + e };
      }
      if (out.ok && out.data && out.data.mode == null) out.data.mode = 'mock';
      return out;
    });
  }

  function setPreview(patch) {
    if (patch && typeof patch.soc === 'number') mock.soc = patch.soc;
    if (patch && typeof patch.charging === 'boolean') mock.charging = patch.charging;
  }

  XJ.api = {
    isNative: !!native,
    request: request,
    status: function () { return request('status'); },
    configGet: function () { return request('config.get'); },
    configSet: function (patch) { return request('config.set', patch); },
    apply: function (intent) { return request('apply', intent); },
    rearGet: function () { return request('rear.get'); },
    rearSet: function (patch) { return request('rear.set', patch); },
    logTail: function (n) { return request('log.tail', { n: n }); },
    diagRun: function () { return request('diag.run'); },
    appsList: function () { return request('apps.list'); },
    pickImage: function () { return request('pick.image'); },
    updateCheck: function () { return request('update.check'); },
    share: function (text) { return request('share', { text: text }); },
    setPreview: setPreview
  };
})(window.XJ = window.XJ || {});