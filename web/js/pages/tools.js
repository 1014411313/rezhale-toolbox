/* pages/tools.js — 工具：诊断、DTBO、日志、更新、关于、能力、卸载。 */
(function (XJ) {
  'use strict';

  var u = XJ.util;
  var ui = XJ.ui;

  var SUBS = [
    { value: 'diagnostic', title: '诊断与反馈', desc: '生成诊断结果、复制日志，随问题一起提交' },
    { value: 'dtbo', title: 'DTBO 高级工具', desc: '修改系统分区，属危险操作', danger: true },
    { value: 'logs', title: '运行日志', desc: '只读查看最近的运行记录' },
    { value: 'update', title: '版本与更新', desc: '检查当前版本与可用更新' },
    { value: 'capabilities', title: '设备与权限', desc: 'Root、节点可读性、背屏宿主' },
    { value: 'about', title: '关于工具箱', desc: '版本、维护与卸载说明' },
    { value: 'uninstall', title: '卸载与恢复', desc: '恢复顺序与风险提示', danger: true }
  ];

  function backLink(ctx, text) {
    var link = u.el('button.backlink', { type: 'button' }, text || '返回工具箱');
    link.addEventListener('click', function () {
      ctx.router.replace('tools', 'main');
    });
    return link;
  }

  XJ.pages = XJ.pages || {};
  XJ.pages.tools = {
    id: 'tools',
    title: '工具',

    mount: function (host, ctx) {
      var root = ui.page('工具箱');
      host.appendChild(root.root);
      var sub = ctx.route.sub || 'main';

      if (sub === 'main') {
        renderIndex();
      } else {
        root.body.appendChild(backLink(ctx));
        renderSub(sub);
      }

      function renderIndex() {
        var card = ui.card({ title: '工具', sub: '危险操作与只读工具分开列出；写操作需真实确认。' });
        SUBS.forEach(function (item) {
          var badge = item.danger ? ui.badge('高风险', 'warn') : null;
          card.appendChild(
            ui.row({
              title: item.title,
              desc: item.desc,
              control: badge,
              onClick: function () { ctx.router.go('tools', item.value); }
            })
          );
        });
        root.body.appendChild(card);

        var note = ui.card({ title: '说明', compact: true });
        note.appendChild(u.el('div.note', {
          text: '工具页只提供查看与受限操作：不提供任意命令执行、不直接读写系统分区、不静默安装。'
        }));
        root.body.appendChild(note);
        XJ.glass.schedule();
      }

      function renderSub(sub) {
        switch (sub) {
          case 'diagnostic': return renderDiagnostic();
          case 'dtbo': return renderDtbo();
          case 'logs': return renderLogs();
          case 'update': return renderUpdate();
          case 'about': return renderAbout();
          case 'capabilities': return renderCaps();
          case 'uninstall': return renderUninstall();
          default: return renderIndex();
        }
      }

      /* ------------------------------------------------------ 诊断与反馈 */
      function renderDiagnostic() {
        var form = ui.card({ title: '问题描述' });
        var symptom = ui.input({ type: 'text', placeholder: '现象，例如：插上充电器功率停在 15W', label: '现象' });
        var steps = u.el('textarea', { placeholder: '复现步骤（可留空）', 'aria-label': '复现步骤' });
        form.appendChild(symptom);
        form.appendChild(u.el('div', { style: { height: '8px' } }));
        form.appendChild(steps);

        var shots = [];
        var shotRow = u.el('div.btn-row');
        shotRow.appendChild(ui.button({
          text: '添加截图',
          kind: 'secondary',
          onClick: function () {
            if (shots.length >= 4) { ui.toast('最多 4 张截图', 'warn'); return; }
            ctx.api.pickImage().then(function (res) {
              if (res.ok) {
                shots.push(res.data.path);
                ui.toast('已添加 ' + shots.length + ' 张（最多 4 张）', 'ok');
              } else if (res.data && res.data.cancelled) {
                ui.toast('已取消选择', 'warn');
              } else {
                ui.toast(res.err || '无法选择图片', 'err');
              }
            });
          }
        }));
        shotRow.appendChild(ui.button({
          text: '清空截图',
          kind: 'secondary',
          onClick: function () { shots = []; ui.toast('已清空截图', 'ok'); }
        }));
        form.appendChild(shotRow);
        form.appendChild(u.el('div.note', { text: '截图与日志只在本机打包，不会自动上传；分享由系统面板完成。' }));
        var runBtn = ui.button({
          text: '生成诊断',
          kind: 'primary',
          wide: true,
          onClick: function () { run(); }
        });
        form.appendChild(runBtn);
        root.body.appendChild(form);

        var resultCard = ui.card({ title: '诊断结果', compact: true });
        resultCard.appendChild(u.el('div.note', { text: '尚未生成。' }));
        root.body.appendChild(resultCard);

        function run() {
          runBtn.disabled = true;
          runBtn.textContent = '正在生成…';
          resultCard.replaceChildren(ui.skeleton(5));
          ctx.api.diagRun().then(function (res) {
            runBtn.disabled = false;
            runBtn.textContent = '重新生成';
            if (!res.ok) {
              resultCard.replaceChildren(u.el('div.warning', { text: res.err || '诊断失败' }));
              return;
            }
            resultCard.replaceChildren();
            (res.data.checks || []).forEach(function (check) {
              resultCard.appendChild(ui.row({
                title: check.name,
                desc: check.detail,
                control: ui.badge(check.ok ? '正常' : '异常', check.ok ? 'good' : 'warn')
              }));
            });
            if (res.data.text) resultCard.appendChild(u.el('div.note', { text: res.data.text }));

            var text = buildText(res);
            var actions = u.el('div.btn-row');
            actions.appendChild(ui.button({
              text: '复制/分享',
              kind: 'primary',
              onClick: function () {
                ctx.api.share(text).then(function (r) {
                  var mock = r.ok && r.data && r.data.mode === 'mock';
                  ui.toast(r.ok ? (mock ? '预览环境：未调用系统分享（示例）' : '已交给系统分享') : (r.err || '分享失败'),
                    r.ok ? (mock ? 'warn' : 'ok') : 'err');
                });
              }
            }));
            actions.appendChild(ui.button({
              text: '查看日志',
              kind: 'secondary',
              onClick: function () { ctx.router.replace('tools', 'logs'); }
            }));
            resultCard.appendChild(actions);
            XJ.glass.schedule();
          });
        }

        function buildText(res) {
          var lines = [];
          var d = ctx.state.device || {};
          lines.push('现象：' + (symptom.value || '未填写'));
          lines.push('步骤：' + (steps.value || '未填写'));
          lines.push('截图：' + (shots.length ? shots.join(' , ') : '无'));
          if (d.device) lines.push('设备：' + d.device.model + ' / ' + d.device.os);
          lines.push('');
          (res.data.checks || []).forEach(function (c) {
            lines.push((c.ok ? '[OK] ' : '[!!] ') + c.name + '：' + c.detail);
          });
          if (res.data.text) lines.push('', res.data.text);
          return lines.join('\n');
        }
      }

      /* ------------------------------------------------------------- DTBO */
      function renderDtbo() {
        root.body.appendChild(u.el('div.warning.danger', {
          text: 'DTBO 会改写系统分区。本期控制层未接入：这里只做查看、备份说明与确认流程演练，不会真正刷写。'
        }));

        var cfg = (ctx.state.config && ctx.state.config.dtbo) || {};
        var status = ui.card({ title: '当前状态' });
        status.appendChild(ui.statline('活动槽', ctx.draft('dtbo.slot') || cfg.slot || '未读取'));
        status.appendChild(ui.statline('待刷镜像', ctx.draft('dtbo.image') || cfg.image || '未选择'));
        status.appendChild(ui.statline('备份目录', ctx.draft('dtbo.backupDir') || cfg.backupDir || '未设置'));
        status.appendChild(ui.statline('系统范围', '需真机校验（非 HyperOS 4 不支持内置解容镜像）'));
        root.body.appendChild(status);

        var actions = ui.card({ title: '操作' });
        actions.appendChild(ui.row({
          title: '备份当前分区',
          desc: '只读采集，先备份再操作',
          control: ui.button({
            text: '备份',
            kind: 'secondary',
            onClick: function () { backup(); }
          })
        }));
        actions.appendChild(ui.row({
          title: '选择镜像',
          desc: '从文件选择器读取，不会自动刷入',
          control: ui.button({
            text: '选择',
            kind: 'secondary',
            onClick: function () {
              ctx.api.pickImage().then(function (res) {
                if (res.ok) {
                  ctx.actions.setDraft('dtbo.image', res.data.path);
                  ui.toast('已选择镜像，尚未刷入', 'ok');
                  ctx.router.replace('tools', 'dtbo');
                } else if (res.data && res.data.cancelled) {
                  ui.toast('已取消', 'warn');
                } else {
                  ui.toast(res.err || '选择失败', 'err');
                }
              });
            }
          })
        }));
        actions.appendChild(ui.row({
          title: '刷入镜像',
          desc: '需要两次确认，并先完成备份',
          control: ui.button({
            text: '开始',
            kind: 'danger',
            onClick: function () { flashFlow(); }
          })
        }));
        root.body.appendChild(actions);

        function backup() {
          ui.confirm({
            title: '备份当前 DTBO 分区',
            body: '将把当前分区内容保存到：' + (cfg.backupDir || '未设置') + '\n备份只代表此刻内容，不能认定为原厂镜像。',
            confirmText: '开始备份'
          }).then(function (ok) {
            if (!ok) return;
            ctx.actions.apply({ target: 'dtbo.backup', value: { dir: cfg.backupDir } }).then(function (res) {
              ui.toast(res.ok ? (res.data.reason || '已提交备份；控制层未接入，未执行') : (res.err || '备份失败'),
                res.ok ? 'warn' : 'err');
            });
          });
        }

        function flashFlow() {
          if (!ctx.draft('dtbo.image')) {
            ui.toast('请先选择镜像文件', 'warn');
            return;
          }
          ui.confirm({
            title: '第一次确认 · 刷入 DTBO',
            body: '目标镜像：' + ctx.draft('dtbo.image') + '\n这一步之后仍会再确认一次；刷写会修改系统分区，异常时可能需要线刷恢复。',
            confirmText: '继续',
            danger: true
          }).then(function (ok) {
            if (!ok) return;
            ui.confirm({
              title: '第二次确认 · 现在刷入？',
              body: '确认已备份，并清楚恢复路径。控制层未接入时本步不会真正写入。',
              confirmText: '确认刷入',
              danger: true
            }).then(function (ok2) {
              if (!ok2) return;
              ctx.actions.apply({ target: 'dtbo.flash', value: { image: ctx.draft('dtbo.image'), slot: ctx.draft('dtbo.slot') } })
                .then(function (res) {
                  if (res.ok) {
                    ui.toast(res.data.reason || '已提交；控制层未接入，分区未改动', 'warn');
                  } else {
                    ui.toast(res.err || '刷入失败：分区未改动，请核对日志', 'err');
                  }
                });
            });
          });
        }
      }

      /* ------------------------------------------------------------- 日志 */
      function renderLogs() {
        var card = ui.card({
          title: '运行日志',
          side: ui.button({ text: '刷新', kind: 'secondary', onClick: function () { load(); } })
        });
        root.body.appendChild(card);
        card.appendChild(ui.skeleton(8));

        function load() {
          ctx.api.logTail(200).then(function (res) {
            var pre = u.el('div.log-view');
            pre.textContent = res.ok && res.data && res.data.lines && res.data.lines.length
              ? res.data.lines.join('\n')
              : '暂无日志';
            var holder = card.querySelector('.skeleton') || card.querySelector('.log-view');
            if (holder) holder.replaceWith(pre);
            if (!res.ok) card.appendChild(u.el('div.warning', { text: res.err || '日志读取失败' }));

            var actions = u.el('div.btn-row');
            actions.appendChild(ui.button({
              text: '复制日志',
              kind: 'secondary',
              onClick: function () {
                ctx.api.share(pre.textContent || '').then(function (r) {
                  ui.toast(r.ok ? '已交给系统分享' : (r.err || '复制失败'), r.ok ? 'ok' : 'err');
                });
              }
            }));
            actions.appendChild(ui.button({
              text: '去诊断',
              kind: 'secondary',
              onClick: function () { ctx.router.replace('tools', 'diagnostic'); }
            }));
            if (!card.querySelector('.btn-row')) card.appendChild(actions);
            XJ.glass.schedule();
          });
        }
      }

      /* ------------------------------------------------------------- 更新 */
      function renderUpdate() {
        var card = ui.card({
          title: '更新',
          side: ui.button({ text: '检查更新', kind: 'secondary', onClick: function () { check(); } })
        });
        var dev = (ctx.state.device && ctx.state.device.device) || {};
        card.appendChild(ui.statline('当前版本', dev.appVersion || '—'));
        card.appendChild(ui.statline('更新检查', '未检查'));
        root.body.appendChild(card);

        root.body.appendChild(u.el('div.warning', {
          text: '下载与安装需要你在系统里确认；应用不会静默安装，也不伪造“已更新”。'
        }));

        function check() {
          var holder = ui.skeleton(3);
          card.appendChild(holder);
          ctx.api.updateCheck().then(function (res) {
            holder.remove();
            if (!res.ok) {
              card.appendChild(u.el('div.warning', { text: res.err || '检查更新失败' }));
              return;
            }
            var d = res.data || {};
            card.appendChild(ui.statline('最新版本', d.latest || '—'));
            card.appendChild(ui.statline('状态', d.hasUpdate ? '有可用更新' : (d.mode === 'mock' ? '预览结果：未联网检查' : '已是最新')));
            if (d.changelog) card.appendChild(u.el('div.note', { text: d.changelog }));
            if (d.hasUpdate) {
              card.appendChild(ui.button({
                text: '打开下载页',
                kind: 'primary',
                wide: true,
                onClick: function () { ui.toast('预览环境不打开外链；正式版由原生安全打开', 'warn'); }
              }));
            }
            XJ.glass.schedule();
          });
        }
      }

      /* ------------------------------------------------------- 能力/关于 */
      function renderCaps() {
        var caps = (ctx.state.device && ctx.state.device.caps) || {};
        var dev = (ctx.state.device && ctx.state.device.device) || {};
        var card = ui.card({ title: '设备与权限' });
        card.appendChild(ui.statline('型号', dev.model || '未读取'));
        card.appendChild(ui.statline('系统', dev.os || '未读取'));
        card.appendChild(ui.statline('Root', caps.root ? (caps.rootKind || '已授权') : '未授权'));
        card.appendChild(ui.statline('电池节点', caps.battery ? '可读' : '不可读'));
        card.appendChild(ui.statline('温区节点', caps.thermal ? '可读' : '不可读'));
        card.appendChild(ui.statline('背屏宿主', caps.rear ? '已安装' : '未检测到'));
        card.appendChild(ui.statline('公版 PPS', caps.freepps ? '能力可用' : '能力未识别'));
        root.body.appendChild(card);
        root.body.appendChild(u.el('div.note', {
          text: '未知能力一律显示为“未读取/未识别”，不会画成已开启。'
        }));
        XJ.glass.schedule();
      }

      function renderAbout() {
        var dev = (ctx.state.device && ctx.state.device.device) || {};
        var card = ui.card({ title: '关于' });
        card.appendChild(ui.statline('应用版本', dev.appVersion || '—'));
        card.appendChild(ui.statline('界面形态', 'WebView 壳 · 界面 4.0'));
        card.appendChild(ui.statline('数据来源', ctx.state.mode === 'live' ? '设备实时读取' : '示例数据（预览）'));
        card.appendChild(ui.statline('执行层', 'K5 核心脚本'));
        root.body.appendChild(card);

        var note = ui.card({ title: '维护与许可', compact: true });
        note.appendChild(ui.row({
          title: '问题反馈',
          desc: '诊断页可生成并复制完整结果',
          control: ui.button({
            text: '去诊断',
            kind: 'secondary',
            onClick: function () { ctx.router.replace('tools', 'diagnostic'); }
          })
        }));
        note.appendChild(ui.row({
          title: '第三方来源',
          desc: '仅记录可核验的上游地址，不分发其源码',
          control: ui.badge('只读', 'plain')
        }));
        root.body.appendChild(note);
        XJ.glass.schedule();
      }

      function renderUninstall() {
        root.body.appendChild(u.el('div.warning.danger', {
          text: '卸载模块前必须先关闭电池解容、云控屏蔽与背屏，否则可能留下已改写状态。'
        }));
        var steps = ui.card({ title: '正确的恢复顺序' });
        ['关闭电池解容与云控屏蔽', '关闭背屏卡片', '恢复被修改的充电/温控设置', '在 Root 管理器里移除模块', '重启后确认节点已恢复']
          .forEach(function (text, index) {
            steps.appendChild(ui.row({ title: (index + 1) + '. ' + text }));
          });
        root.body.appendChild(steps);
        root.body.appendChild(u.el('div.note', {
          text: '本应用不提供“一键删除模块文件”；恢复动作由模块卸载流程完成，避免跳过回滚。'
        }));
        XJ.glass.schedule();
      }
    }
  };
})(window.XJ = window.XJ || {});