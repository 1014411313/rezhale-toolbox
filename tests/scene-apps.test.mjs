import assert from 'node:assert/strict';
import {readFileSync, writeFileSync, mkdtempSync, unlinkSync, rmdirSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {tmpdir} from 'node:os';

const html = readFileSync(new URL('../module/assets/ui/index.html', import.meta.url), 'utf8');
function part(start, end) {
  const a = html.indexOf(start);
  const b = html.indexOf(end, a + start.length);
  assert(a >= 0 && b > a, `找不到实际代码片段：${start}`);
  return html.slice(a, b);
}

// 仅取父页实际游戏卡片及 F10/保存函数。绝不拼接或运行父页的模块脚本、启动和 load。
const gameCard = part('<div class="card">\n    <div class="pref" onclick="toggleExpand(\'game\')">', '<div class="small-title">电池管理</div>');
const source = [
  part("const MODDIR=", 'function logOp'),
  part('let settings=', 'const LEVELS='),
  part('const DEF_SETTINGS=', '\n'),
  part('function exec(', 'function toast('),
  part('function escapeHtml(', 'const pageScrollMem'),
  part('function renderGameApps(', 'function _u16('),
  part('let _saveChain =', '\n'),
  part('function save(patch){', 'async function load(){')
].join('\n');
assert.match(gameCard, /id="gameAppTags"/);
assert.match(gameCard, /id="newApp"/);
assert.match(gameCard, /onclick="openAppPicker\(\)"/);

const page = `<!doctype html><meta charset="utf-8"><body>
${gameCard}<div id="snackbar"></div>
<input id="time_start" value="23"><input id="time_end" value="6"><input id="bypass_current_ma" value="1500">
<input id="power_custom_w" value="53"><input id="game_fps" value="120">
<input type="checkbox" id="enabled" checked><input type="checkbox" id="charge_mode" checked>
<input type="checkbox" id="game_mode" checked><input type="checkbox" id="game_bypass">
<input type="checkbox" id="power_on" checked><input type="checkbox" id="hyperos4">
<script>
window.onerror = (message, source, line, column, error) => { parent.document.body.dataset.result = JSON.stringify({failures:['脚本错误：'+message+' @'+line+':'+column+' '+(error?.stack||'')], assertions:0, execCalls:0, writes:0}); };
const failures = [], execCalls = [], toasts = [], writes = [];
let assertions = 0, disk = {game_apps:'',keep:'磁盘旧值'}, failNextWrite = false;
let listRelease = null, labelRelease = null, emptyList = false;
const labels = {'/data/app/racer/base.apk':'极速赛车', '/data/app/puzzle/base.apk':'方块谜题', '/data/app/system/base.apk':'系统工具'};
function check(ok, label) { assertions++; if (!ok) failures.push(label); }
function equal(actual, expected, label) { check(actual === expected, label + '：' + JSON.stringify(actual) + ' ≠ ' + JSON.stringify(expected)); }
function same(actual, expected, label) { check(JSON.stringify(actual) === JSON.stringify(expected), label + '：' + JSON.stringify(actual)); }
function text(id) { return document.getElementById(id).textContent; }
function tick(ms = 0) { return new Promise(resolve => setTimeout(resolve, ms)); }
async function until(fn, label) {
  for (let i = 0; i < 100; i++) { if (fn()) { check(true, label); return; } await tick(5); }
  check(false, '等待超时：' + label);
}
function picker() { return [...document.body.children].find(el => el.textContent.includes('选择已安装应用') && el.querySelector('input[type=checkbox]')); }
function rows() { const list = pickerInput('text')?.nextElementSibling; return [...(list?.children || [])].filter(el => typeof el.onclick === 'function'); }
function row(pkg) { return rows().find(el => el.textContent.includes(pkg)); }
function pickerInput(type) { return picker()?.querySelector('input[type=' + type + ']'); }
function pickerButton(label) { return [...(picker()?.querySelectorAll('button') || [])].find(el => el.textContent.startsWith(label)); }
function toast(message, state = 'info') { toasts.push({message, state}); }
function lockPageScroll() {} function unlockPageScroll() {} function closeSheet() {}
function logOp() {} function updateSubs() {} function showRunState() {} function notifyCell() {} function syncCellControls() {}
function writeJsonToPath(json) {
  const out = JSON.parse(json); writes.push(out);
  if (failNextWrite) { failNextWrite = false; return Promise.resolve({ok:false, msg:'模拟写入失败'}); }
  disk = {...out, keep:'磁盘旧值'};
  return Promise.resolve({ok:true, size:json.length});
}
// 只替代 APK 标签读取边界；名单解析、补全调度、回显与本地缓存均运行父页代码。
async function readApkLabel(apk) {
  if (apk === '/data/app/racer/base.apk' && labelRelease === true) { labelRelease = null; await new Promise(resolve => { window.releaseFixtureLabel = resolve; }); }
  return labels[apk] || '';
}
const ksu = {exec(command, options, callbackName) {
  execCalls.push(command);
  const parsedOptions = JSON.parse(options);
  equal(parsedOptions.timeout, 20000, 'Root 桥接传递前端命令超时');
  equal(parsedOptions.maxOutput, 0, 'Root 桥接默认输出限制');
  let reply = [0, '', ''];
  if (command.includes('pm list packages')) {
    const sys = /pm list packages -f/.test(command);
    const out = emptyList ? '' : sys
      ? 'com.demo.racer\\t/data/app/racer/base.apk\\ncom.android.system\\t/data/app/system/base.apk\\ncom.demo.puzzle\\t/data/app/puzzle/base.apk'
      : 'com.demo.racer\\t/data/app/racer/base.apk\\ncom.demo.puzzle\\t/data/app/puzzle/base.apk';
    reply = [0, out, ''];
    if (listRelease) { const release = listRelease; listRelease = null; release(() => window[callbackName](...reply)); return; }
  } else if (command.startsWith('mv ')) {
    reply = failNextWrite ? [1, '', '模拟失败'] : [0, '__OK__', ''];
  } else if (command.startsWith('head ')) reply = [0, '{', ''];
  else if (command.startsWith('wc ')) reply = [0, '100', ''];
  setTimeout(() => window[callbackName]?.(...reply), 0);
}};
${source}
async function drain() { await _saveChain; await tick(); }
async function openPicker() { const promise = openAppPicker(); await tick(); return promise; }
async function closePicker() { pickerButton('取消').click(); await tick(); }
async function run() {
  settings = {default_mode:'level_2', charge_level:'level_4', sleep_level:'level_5', game_level:'level_3', power_mode:'custom', time_level:'level_4', bypass_temp_on:44, bypass_temp_off:38, bypass_level:70};
  // 本测试只测已加载配置后的组件，不执行父页 load。
  settingsLoaded = true;
  settingsWriteBase = {schema:2, enabled:true, default_mode:'level_2', charge_mode:true, charge_level:'level_4', sleep_level:'level_5', game_mode:true, game_level:'level_3', game_apps:'', game_fps:120, game_bypass:false, time_start:23, time_end:6, time_level:'level_4', bypass_temp_on:44, bypass_temp_off:38, bypass_level:70, bypass_current:1500000, hyperos4:false, power_on:true, power_mode:'custom', power_custom_w:53, keep:'磁盘旧值'};
  settings = {...settingsWriteBase};
  gameApps = []; renderGameApps();
  check(text('gameAppTags').includes('未添加'), '初始空名单');

  const input = document.getElementById('newApp');
  for (const invalid of ['   ', 'invalid']) {
    input.value = invalid; addApp(); await drain();
  }
  equal(writes.length, 0, '空白与无点包名均拒绝');
  equal(toasts.filter(t => t.message === '请输入有效包名').length, 2, '无效输入有反馈');
  input.value = '  com.demo.manual  '; addApp(); await drain();
  same(gameApps, ['com.demo.manual'], '手动包名去空白后添加');
  equal(input.value, '', '添加后清空输入');
  equal(disk.game_apps, 'com.demo.manual', '成功添加提交模拟磁盘');
  input.value = 'com.demo.manual'; addApp(); await drain();
  equal(writes.length, 1, '重复包名不再写入');
  equal(toasts.at(-1).message, '该应用已在列表中', '重复包名反馈');
  equal(text('gameAppTags').includes('com.demo.manual'), true, '手动名单回显');

  removeApp(0); await drain();
  same(gameApps, [], '按真实索引删除');
  equal(disk.game_apps, '', '删除提交模拟磁盘');
  check(text('gameAppTags').includes('未添加'), '删除后空态');

  // 首次名单挂起：只断言加载态，不提前点击尚未生成的行。
  let releaseFirst; listRelease = resolve => { releaseFirst = resolve; };
  const first = openAppPicker();
  check(picker()?.textContent.includes('正在读取已安装应用'), '名单加载态');
  releaseFirst(); await first;
  await until(() => rows().length === 2, '用户应用名单完成');
  check(!picker().textContent.includes('com.android.system'), '默认不显示系统应用');
  equal(pickerButton('添加所选').disabled, true, '未选时确认禁用');

  await until(() => row('com.demo.racer')?.textContent.includes('极速赛车'), '首次名单自动补全');
  const search = pickerInput('text');
  search.value = 'RACER'; search.dispatchEvent(new Event('input'));
  equal(rows().length, 1, '包名搜索不区分大小写');
  check(rows()[0]?.textContent.includes('com.demo.racer'), '包名搜索命中正确行');
  search.value = '方块'; search.dispatchEvent(new Event('input'));
  equal(rows().length, 1, '按应用名搜索');
  check(rows()[0]?.textContent.includes('com.demo.puzzle'), '名称搜索命中正确行');
  search.value = '不存在的应用'; search.dispatchEvent(new Event('input'));
  check(picker().textContent.includes('无匹配应用'), '无结果状态');
  search.value = ''; search.dispatchEvent(new Event('input'));

  await closePicker();
  // 第二个选择器独立挂起名称读取，检查补全中状态及真实 paint 回显。
  labelRelease = true;
  installedAppsCache = null; localStorage.removeItem('hx_applabel_v1'); APP_LABEL_CACHE = {};
  const second = openPicker();
  await until(() => typeof window.releaseFixtureLabel === 'function' && row('com.demo.racer')?.textContent.includes('未读取到应用名'), '名称补全中的行状态');
  const enriching = openAppPicker(); await enriching;
  equal([...document.body.children].filter(el => el === picker()).length, 1, '重复打开选择器去重');
  window.releaseFixtureLabel(); await second;
  await until(() => row('com.demo.racer')?.textContent.includes('极速赛车'), '名称补全回显');
  await until(() => JSON.parse(localStorage.getItem('hx_applabel_v1') || '{}')['com.demo.racer'] === '极速赛车', '名称写入本地缓存');
  check(!row('com.demo.racer').textContent.includes('未读取到应用名'), '补全后清除占位提示');
  await closePicker();
  installedAppsCache = null; APP_LABEL_CACHE = JSON.parse(localStorage.getItem('hx_applabel_v1'));
  await openPicker();
  check(row('com.demo.racer')?.textContent.includes('极速赛车'), '重开选择器使用本地名称缓存');
  check(!row('com.demo.racer').textContent.includes('未读取到应用名'), '缓存命中不显示名称加载占位');

  row('com.demo.racer').click(); row('com.demo.puzzle').click();
  equal(pickerButton('添加所选').textContent, '添加所选 (2)', '多选计数');
  equal(pickerButton('添加所选').disabled, false, '多选后确认可用');
  row('com.demo.puzzle').click();
  equal(pickerButton('添加所选').textContent, '添加所选 (1)', '再次点击取消单选');
  row('com.demo.puzzle').click();
  pickerButton('添加所选').click(); await drain();
  same(gameApps, ['com.demo.racer', 'com.demo.puzzle'], '多选一次加入');
  equal(disk.game_apps, 'com.demo.racer|com.demo.puzzle', '多选按原分隔符保存');
  equal(disk.keep, '磁盘旧值', '模拟磁盘保留无关字段');
  equal(disk.default_mode, 'level_2', '保存保留普通档位');
  equal(disk.charge_level, 'level_4', '保存保留亮屏档位');
  equal(disk.sleep_level, 'level_5', '保存保留息屏档位');
  equal(disk.time_start, 23, '保存保留开始时段');
  equal(disk.time_end, 6, '保存保留跨夜结束时段');
  equal(disk.time_level, 'level_4', '保存保留时段档位');
  equal(disk.bypass_current, 1500000, '保存保留旁路微安单位');
  equal(disk.power_custom_w, 53, '保存保留自定义功率');
  equal(disk.game_fps, 120, '保存保留刷新率');

  await openPicker();
  const beforeDuplicate = writes.length;
  row('com.demo.racer').click(); await drain();
  equal(writes.length, beforeDuplicate, '选择器内已有项目不重复保存');
  check(row('com.demo.racer').disabled === true && row('com.demo.racer').getAttribute('aria-label').includes('已在列表'), '已有项目反馈：禁用行且可访问名称标明已在列表');
  check(row('com.demo.racer').textContent.includes('已在列表'), '已有项目标识');
  await closePicker();

  const note = document.querySelector('.game-app-note-input');
  note.value = '排位 <常用> & 朋友'; note.dispatchEvent(new Event('input'));
  equal(localStorage.getItem('ht_game_note_com.demo.racer'), '排位 <常用> & 朋友', '备注只写本地缓存');
  equal(writes.length, beforeDuplicate, '备注不触发配置保存');
  renderGameApps();
  equal(document.querySelector('.game-app-note-input').value, '排位 <常用> & 朋友', '名单重开后备注回显');
  equal(document.querySelectorAll('.game-app-note-input script').length, 0, '备注按文本转义而非脚本');
  note.value = ''; note.dispatchEvent(new Event('input'));
  equal(localStorage.getItem('ht_game_note_com.demo.racer'), null, '空备注删除本地键');
  note.value = '本地备注持久'; note.dispatchEvent(new Event('input'));

  // 模拟整页重开所需的数据恢复：名单来自配置，备注来自同一 localStorage。
  gameApps = disk.game_apps.split('|').filter(Boolean); renderGameApps();
  equal(document.querySelector('.game-app-note-input').value, '本地备注持久', '模拟重开后本地备注仍在');

  // 切换系统名单也挂起，验证加载中、旧选择清空及筛选记忆。
  await openPicker();
  const systemToggle = pickerInput('checkbox');
  row('com.demo.puzzle').click();
  let releaseSystem; listRelease = resolve => { releaseSystem = resolve; };
  systemToggle.checked = true; systemToggle.dispatchEvent(new Event('change'));
  check(picker().textContent.includes('正在读取已安装应用'), '切换系统名单加载态');
  releaseSystem();
  await until(() => rows().length === 3, '系统名单完成');
  check(!!row('com.android.system'), '开启后显示系统应用');
  equal(localStorage.getItem('ht_show_sys_apps'), '1', '系统筛选写入本地');
  equal(pickerButton('添加所选').textContent, '添加所选 (0)', '切换筛选清空选择');
  await closePicker();
  await openPicker();
  equal(pickerInput('checkbox').checked, true, '重开恢复系统筛选');
  await until(() => !!row('com.android.system'), '重开读取系统名单');
  await closePicker();

  // 组件失败后仍展示待保存值；只有重试成功才替换模拟磁盘。
  input.value = 'com.demo.retry';
  failNextWrite = true; addApp(); await drain();
  equal(disk.game_apps, 'com.demo.racer|com.demo.puzzle', '失败不替换模拟磁盘');
  check(gameApps.includes('com.demo.retry'), '失败后保留组件编辑值');
  check(toasts.some(t => t.message.includes('保存失败：模拟写入失败') && t.state === 'error'), '失败反馈');
  removeApp(2); await drain();
  equal(disk.game_apps, 'com.demo.racer|com.demo.puzzle', '撤销失败编辑后重试成功');
  equal(toasts.at(-1).state, 'success', '重试成功反馈');

  // 空名单响应不是异常，也不缓存为空。
  installedAppsCache = null; emptyList = true;
  same(await fetchInstalledApps(false), [], '空名单输出得到空数组');
  equal(installedAppsCache, null, '空名单不污染缓存');
  const empty = [{pkg:'',name:''}].filter(parseAppLine);
  same(empty, [], '空行名单解析');
  same(['', 'bad', 'package:=bad', 'not a package'].map(parseAppLine).filter(Boolean), [], '损坏名单行忽略');
  same(parseAppLine('package:com.demo.ok'), {pkg:'com.demo.ok', name:'', apk:''}, '原名单解析支持 package 前缀');
  check(execCalls.every(command => !command.includes('id -u') && !command.includes('su -c')), '未发起 Root 权限或 su 调用');
  equal(document.querySelectorAll('script').length, 1, '仅运行测试抽取片段');
  parent.document.body.dataset.result = JSON.stringify({failures, assertions, execCalls:execCalls.length, writes:writes.length});
}
run().catch(error => { parent.document.body.dataset.result = JSON.stringify({failures:['测试执行异常：' + error.stack + '；提示：' + JSON.stringify(toasts)], assertions, execCalls:execCalls.length, writes:writes.length}); });
</script>`;

const dir = mkdtempSync(tmpdir() + '/k5-scene-apps-');
const file = dir + '/test.html';
const src = page.replaceAll('&', '&amp;').replaceAll('"', '&quot;');
try {
  writeFileSync(file, `<!doctype html><meta charset="utf-8"><iframe srcdoc="${src}"></iframe>`);
  const out = execFileSync('chromium', [
    '--headless=new', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
    '--virtual-time-budget=15000', '--dump-dom', 'file://' + file
  ], {encoding:'utf8', stdio:['ignore', 'pipe', 'ignore'], timeout:30000});
  const encoded = out.match(/data-result="([^"]+)"/)?.[1];
  assert(encoded, '页面未返回测试结果');
  const result = JSON.parse(encoded.replaceAll('&quot;', '"').replaceAll('&amp;', '&'));
  assert.deepEqual(result.failures, [], `组件断言 ${result.assertions} 次，模拟 exec ${result.execCalls} 次，保存 ${result.writes} 次`);
  assert(result.assertions >= 60, '断言数量异常，可能存在未执行分支');
  console.log(`F10 应用组件模拟回归通过：${result.assertions} 次断言，${result.execCalls} 次模拟 exec，${result.writes} 次保存`);
  console.log('边界：仅抽取父页实际组件与保存函数；APK 标签读取为异步替身；磁盘为内存模拟，未运行完整页面、真实配置或 APK 解析');
} finally {
  unlinkSync(file);
  rmdirSync(dir);
}
