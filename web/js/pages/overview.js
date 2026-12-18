/* pages/overview.js — 总览：只放“持续要看的实时状态 + 高频入口”。 */
(function (XJ) {
  'use strict';

  var u = XJ.util;
  var ui = XJ.ui;

  function labelThermal(mode) {
    return {
      stock: '系统默认',
      unlimited: '无限制',
      level_1: '一档',
      level_2: '二档',
      level_3: '三档',
      level_4: '四档',
      level_5: '五档'
    }[mode] || '未知';
  }

  XJ.pages = XJ.pages || {};
  XJ.pages.overview = {
    id: 'overview',
    title: '总览',

    mount: function (host, ctx) {
      var state = ctx.state;
      var root = ui.page('设备总览');
      host.appendChild(root.root);

      function battery() {
        return (state.device && state.device.battery) || null;
      }

      function render() {
        var bat = battery();
        var cfg = state.config || {};
        var caps = (state.device && state.device.caps) || {};
        var device = (state.device && state.device.device) || {};
        var thermal = (state.device && state.device.thermal) || {};
        root.body.replaceChildren();

        if (!bat) {
          root.body.appendChild(ui.card({ title: '设备状态' })).appendChild(
            ui.skeleton(4)
          );
          return;
        }

        /* ---------------- 主状态 ---------------- */
        var main = ui.card({
          className: 'hero-card',
          badge: bat.charging
            ? { text: '充电中', kind: 'good' }
            : { text: bat.status || '—', kind: 'plain' }
        });

        var hero = u.el('div.hero');
        var left = u.el('div');
        left.appendChild(u.el('div.hero-label', { text: '当前电量' }));
        var value = u.el('div.hero-value', {}, bat.soc == null ? '—' : String(bat.soc));
        value.appendChild(u.el('small', { text: '%' }));
        left.appendChild(value);
        var statusLine = u.el('div.hero-label');
        statusLine.textContent = (bat.status || '未知') + (bat.proto && bat.proto !== '—' ? ' · ' + bat.proto : '');
        left.appendChild(statusLine);
        hero.appendChild(left);

        var right = u.el('div', { style: { textAlign: 'right' } });
        right.appendChild(u.el('div.hero-label', { text: '电池侧实测功率' }));
        var power = u.el('div.big-value');
        power.textContent = bat.powerW == null ? '—' : u.fixed(Math.abs(bat.powerW), 1);
        power.appendChild(u.el('small', { text: 'W' }));
        right.appendChild(power);
        hero.appendChild(right);
        main.appendChild(hero);

        var rail = u.el('div.rail', { style: { marginTop: '16px' } });
        rail.appendChild(u.el('i', { style: { width: Math.max(0, Math.min(100, bat.soc || 0)) + '%' } }));
        main.appendChild(rail);

        main.appendChild(u.el('div.divider'));
        main.appendChild(
          ui.metrics([
            { label: '电池温度', value: bat.tempC == null ? '—' : u.fixed(bat.tempC, 1), unit: '℃' },
            { label: '电压', value: bat.voltageV == null ? '—' : u.fixed(bat.voltageV, 2), unit: 'V' },
            { label: '电流', value: bat.currentA == null ? '—' : u.fixed(bat.currentA, 2), unit: 'A' },
            { label: '健康度', value: bat.health == null ? '—' : bat.health },
            { label: 'SOH', value: bat.soh == null ? '—' : bat.soh, unit: '%' },
            { label: '循环', value: bat.cycles == null ? '—' : bat.cycles }
          ])
        );
        root.body.appendChild(main);

        /* ---------------- 正在生效 ---------------- */
        var active = ui.card({
          compact: true,
          title: '正在生效',
          side: ui.button({
            text: '去调整',
            kind: 'secondary',
            onClick: function () { ctx.router.go('scenes'); }
          })
        });
        active.appendChild(ui.statline('温控档位', labelThermal(thermal.mode || (cfg.thermal && cfg.thermal.mode))));
        active.appendChild(ui.statline('功率目标',
          cfg.charge && cfg.charge.power && cfg.charge.power.target === 'full'
            ? '全速'
            : (cfg.charge && cfg.charge.power ? cfg.charge.power.target + ' W' : '—')));
        active.appendChild(ui.statline('旁路供电', thermal.bypassActive ? '已生效' : '未生效'));
        active.appendChild(ui.statline('电池解容', cfg.battery && cfg.battery.unlock ? '已开启' : '已关闭'));
        active.appendChild(ui.statline('云控屏蔽', cfg.battery && cfg.battery.cloudBlock ? '已开启' : '已关闭'));
        active.appendChild(ui.statline('背屏卡片',
          !cfg.rear || cfg.rear.enabled === false
            ? '未开启'
            : (cfg.rear.supported === false ? '本机无背屏' : '已开启')));
        if (state.config && state.config.mode === 'mock') {
          active.appendChild(u.el('div.note', { text: '以上为已保存配置；控制层未接入时，配置不代表硬件已生效。' }));
        }
        root.body.appendChild(active);

        /* ---------------- 快捷入口 ---------------- */
        var quick = u.el('div.quick-grid');
        quick.appendChild(ui.button({
          text: '充电功率',
          kind: 'secondary',
          onClick: function () { ctx.router.go('charge', 'power'); }
        }));
        quick.appendChild(ui.button({
          text: '电池管理',
          kind: 'secondary',
          onClick: function () { ctx.router.go('charge', 'manage'); }
        }));
        quick.appendChild(ui.button({
          text: '背屏卡片',
          kind: 'secondary',
          onClick: function () { ctx.router.go('look', 'rear'); }
        }));
        quick.appendChild(ui.button({
          text: '诊断',
          kind: 'secondary',
          onClick: function () { ctx.router.go('tools', 'diagnostic'); }
        }));
        root.body.appendChild(quick);

        /* ---------------- 展开数据 ---------------- */
        var more = ui.details({ title: '容量与寿命' });
        more.querySelector('.details-body').appendChild(
          ui.metrics([
            { label: '设计容量', value: u.num(bat.designMah, 0), unit: 'mAh' },
            { label: '满充容量', value: u.num(bat.fullMah, 0), unit: 'mAh' },
            { label: '剩余容量', value: u.num(bat.remainMah, 0), unit: 'mAh' },
            { label: '显示循环', value: bat.cyclesShown == null ? '—' : bat.cyclesShown },
            { label: '真实循环', value: bat.cycles == null ? '—' : bat.cycles },
            { label: '充电协议', value: bat.proto || '—' }
          ])
        );
        root.body.appendChild(more);

        var zones = ui.details({ title: '温区温度' });
        var zoneBody = zones.querySelector('.details-body');
        if (!thermal.zones || !thermal.zones.length) {
          zoneBody.appendChild(u.el('div.note', { text: '未读取到温区节点，可能当前设备不可读。' }));
        } else {
          thermal.zones.slice(0, 8).forEach(function (zone) {
            zoneBody.appendChild(ui.statline(zone.label, u.fixed(zone.tempC, 1) + ' ℃'));
          });
        }
        root.body.appendChild(zones);

        var env = ui.details({ title: '设备与环境' });
        var envBody = env.querySelector('.details-body');
        envBody.appendChild(ui.statline('型号', device.model || '未读取'));
        envBody.appendChild(ui.statline('代号', device.code || '未读取'));
        envBody.appendChild(ui.statline('系统', device.os || '未读取'));
        envBody.appendChild(ui.statline('应用版本', device.appVersion || '—'));
        envBody.appendChild(ui.statline('Root', caps.root ? (caps.rootKind || '已授权') : '未授权'));
        envBody.appendChild(ui.statline('电池节点', caps.battery ? '可读' : '不可读'));
        envBody.appendChild(ui.statline('背屏宿主', caps.rear ? '已安装' : '未检测到'));
        root.body.appendChild(env);

        root.body.appendChild(u.el('div.note', {
          text: state.mode === 'live'
            ? '实时读数每 3 秒刷新；切换后台自动暂停。'
            : '当前为预览数据：数值为示例，不代表真实设备。'
        }));

        XJ.glass.schedule();
      }

      render();
      var off = XJ.state.subscribe(function (kind) {
        if (kind === 'device' || kind === 'load' || kind === 'commit') render();
      });

      return {
        unmount: function () {
          off();
          if (ctx._cleanups) {
            ctx._cleanups.forEach(function (fn) { try { fn(); } catch (e) { } });
            ctx._cleanups = null;
          }
        }
      };
    }
  };
})(window.XJ = window.XJ || {});