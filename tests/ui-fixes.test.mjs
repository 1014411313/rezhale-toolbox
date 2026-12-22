import assert from 'node:assert/strict';
import {readFileSync, writeFileSync, mkdtempSync, unlinkSync, rmdirSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {tmpdir} from 'node:os';

const html = readFileSync(new URL('../module/assets/ui/index.html', import.meta.url), 'utf8');
const css = ['cell/panel.css', 'shell.css'].map(file => readFileSync(new URL('../module/assets/ui/' + file, import.meta.url), 'utf8')).join('\n');
for (const selector of ['::-moz-range-track', '::-moz-range-progress', '::-moz-range-thumb']) {
  const escaped = ('#powerRange' + selector).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  assert.match(css, new RegExp(escaped + '\\s*\\{[^{}]*height:\\s*\\d+px;[^{}]*\\}'), 'Firefox 滑块规则独立闭合 ' + selector);
}
function part(start, end) {
  const a = html.indexOf(start), b = html.indexOf(end, a + start.length);
  assert(a >= 0 && b > a, `找不到实际代码片段：${start}`);
  return html.slice(a, b);
}
assert.match(html, /const duration = 3600;/, '欢迎页 0 到 100 进度动画保持足够时长');
assert.match(html, /class="bubble-field"><div class="bubbles"/, '欢迎页气泡有裁剪扩展层');
assert.match(css, /\.bubble-field\s*\{[^}]*overflow:\s*hidden/s, '气泡场裁剪在液体内');
assert.match(css, /\.bubbles\s*\{[^}]*top:\s*-50%;[^}]*bottom:\s*-50%/s, '气泡层上下延展消除断层');
assert.match(css, /@keyframes rise\s*\{\s*to\s*\{\s*transform:\s*translateY\(-24%\)/s, '气泡上移为完整周期');
assert.match(css, /\.wake-reading\s*\{[^}]*color:\s*#062d3a;/s, '欢迎页进度数字保持原深色无光效样式');
assert(!css.includes('wake-flow') && !css.includes('.wake-reading::before'), '欢迎页数字不保留额外发光与流光');
const cellUi = readFileSync(new URL('../module/assets/ui/cell/app.js', import.meta.url), 'utf8');
const cellDescription = cellUi.slice(cellUi.indexOf('function unsupportedConfig('), cellUi.indexOf('function sync()'));
assert(cellDescription.includes('function describe()'), '缺少实际电芯描述函数');
const source = [
  part('let settings={}, gameApps=[]', 'const LEVELS='),
  part('const CYCLE_PRESETS=', 'function btFirstLine('),
  part('function renderCycleChips(', 'async function toggleBattery('),
  part('async function applyCycle(', 'async function toggleCycle('),
  part('let cellReadings=', 'function showRunState()'),
  part('const LEVELS=', 'const GAME_LEVELS='),
  part('function setChipGroupDisabled(', 'function updateSceneModeControls('),
  part('function updatePowerControls(', 'function updateSubs('),
  part('function renderChips(', 'function captureSettingsPatch(')
].join('\n');
const markup = part('<div class="page active"', '<nav class="tabbar"').replace(/\bsrc="[^"]*"/g, 'src="about:blank"');
const page = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-src about:">
${part('<style>', '</style>')}</style><style>${css}</style><body>${markup}<script>window.onerror=(message,source,line,column,error)=>{document.body.dataset.error=String(message)+' @'+line+':'+column};</script><script>
const failures = [], calls = [];
function check(ok, label) { if (!ok) failures.push(label); }
function equal(actual, expected, label) { check(actual === expected, label + ' [' + actual + ' ≠ ' + expected + ']'); }
function setTxt(id, value) { const el = document.getElementById(id); if (el) el.textContent = value; }
let reply = '', replyErrno = 0, closeCount = 0, savedPower = null;
const BTSCRIPTS='/fixture/scripts/battery';
async function exec(command, timeout, inlineError) { calls.push(command); check(inlineError===true,'电池状态失败仅在页面内反馈'); if(reply===null)throw Error('模拟读取异常'); return {errno: replyErrno, stdout: reply, stderr: (replyErrno===-1||replyErrno===127)?'timeout after 15s (root dialog unanswered?)':''}; }
function updateSubs() {}
async function save(patch) { savedPower=patch;Object.assign(settings,patch);return true; }
function closeSheet() { closeCount++; }
${source}
Object.assign(settings,{power_on:true,power_mode:'p90',power_custom_w:77});
nativePowerUnsupported=false;mtkModeEnabled=false;
let state = {}, snapshotAvailable = true;
const stage = {dataset: {view: 'back'}}, canvas = document.createElement('canvas'), statusNote = document.createElement('p');
const fallback = document.createElement('p'), $ = () => fallback;
${cellDescription}
const titles = (root, text) => [...root.querySelectorAll('.pref-title')].filter(el => el.textContent.trim() === text);
const action = title => title.closest('button, [role="button"], [onclick]');
function reading(label) {
  const title = titles(document, label)[0];
  const value = title?.closest('.pref')?.querySelector('.reading-value');
  check(!!value, '电池读数存在 ' + label);
  return value?.textContent.trim();
}
async function battery(raw, expected, label, snapshot = {health: null, remaining: null, full: null, cycles: null}) {
  reply = raw==null ? raw : raw + (raw.includes('node_ok=') ? '' : '\\nnode_ok=1');
  await refreshBattery();
  for (const [i, name] of ['循环次数', '电池健康度', '充满容量'].entries()) equal(reading(name), expected[i], label + ' ' + name);
  const live = getCellSnapshot();
  for (const [name, value] of Object.entries(snapshot)) equal(live[name], value, label + ' 快照字段 ' + name);
  state = live;
  describe();
  const description = canvas.getAttribute('aria-label');
  for (const [name, key] of [['电池健康度', 'health'], ['实时容量', 'remaining'], ['满充容量', 'full'], ['循环', 'cycles']]) {
    check(description.includes(name + ' ' + (snapshot[key] ?? '—')), label + ' 电芯描述正确显示 ' + name);
  }
}
async function run() {
  for (const root of document.querySelectorAll('#page-console, #page-about')) {
    equal(titles(root, '查看环境').filter(action).length, 0, root.id + ' 删除重复查看环境动作');
    equal(root.querySelectorAll('[onclick*="showEnvironmentInfo"]').length, 0, root.id + ' 不保留换名环境动作');
  }
  const about = document.getElementById('page-about');
  for (const label of ['模块版本', '设备型号', '系统版本', 'Root环境']) equal(titles(about, label).length, 1, '保留环境字段 ' + label);
  const packages = titles(about, '诊断与日志打包').map(action).filter(Boolean);
  equal(packages.length, 1, '关于页仅有一处诊断与日志打包动作');
  check(packages.length === 1 && packages[0].closest('#aboutDiagnosticsContent'), '唯一日志打包位于诊断详情');
  equal(titles(document.getElementById('aboutMaintenanceContent'), '诊断与日志打包').length, 0, '模块维护移除重复日志打包');
  check(document.getElementById('aboutSheetsSource').contains(document.getElementById('aboutDiagnosticsContent')), '诊断详情留在隐藏源容器内');
  check(document.getElementById('aboutSheetsSource').contains(document.getElementById('aboutMaintenanceContent')), '维护内容留在隐藏源容器内');
  equal(document.getElementById('aboutMaintenanceContent').parentElement.id, 'aboutSheetsSource', '维护内容没有因多余闭合标签逃出源容器');
  equal(titles(document.getElementById('aboutMaintenanceContent'), '卸载模块').filter(action).length, 1, '模块维护保留卸载入口');
  equal(titles(document.getElementById('aboutDiagnosticsContent'), '电池诊断').filter(action).length, 1, '诊断详情保留电池诊断');

  const rules = [...document.styleSheets].flatMap(sheet => [...sheet.cssRules]);
  const rule = selector => rules.findLast(item => item.selectorText === selector)?.style;
  const range = rule('#powerRange');
  check(!!range, 'powerRange 独立 CSS 规则存在');
  equal(range?.getPropertyValue('appearance'), 'none', '滑块禁用默认外观');
  equal(range?.getPropertyValue('box-sizing'), 'border-box', '滑块边界包含内距');
  equal(range?.getPropertyValue('height'), '44px', '滑块保留触摸高度');
  const track=rule('#powerRange::-webkit-slider-runnable-track');
  check(track.overflow!=='hidden'&&track.background.includes('--power-fill'), '轨道按比例填色且不裁剪手柄');
  equal(range?.getPropertyValue('touch-action'), 'pan-y', '滑块允许页面纵向手势');
  for (const selector of ['#powerRange::-webkit-slider-runnable-track', '#powerRange::-webkit-slider-thumb']) {
    check(!!rule(selector)?.getPropertyValue('height'), '滑块轨道与手柄规则独立闭合 ' + selector);
  }
  const rows = [...document.querySelectorAll('.input-row')].filter(row => [...row.children].some(el => el.matches('.btn.secondary') && el.textContent.trim() === '取消'));
  equal(rows.length, 5, '五处保存或应用与取消操作行');
  for (const row of rows) {
    const style = getComputedStyle(row);
    check(parseFloat(style.marginTop) >= 12, '操作行保留顶部间距 ' + row.textContent.trim());
    check(parseFloat(style.columnGap) >= 8, '操作按钮保留横向间距 ' + row.textContent.trim());
    equal(style.display, 'flex', '操作行使用 flex 排列');
  }
  const cycleActions = rule('#cycleSettingsContent > .input-row');
  check(parseFloat(cycleActions?.marginTop) >= 12, '循环次数操作按钮与自定义输入框保留顶部间距');
  const control = document.querySelector('input[type="range"]#powerRange');
  check(control?.min === '5' && control.max === '120' && control.step === '1', '滑块 5–120 W 整数范围');
  openPowerDraft();
  equal(control.value, '90', '打开 90 W 预设草稿时滑块同步到预设位置');
  equal(parseFloat(control.style.getPropertyValue('--power-fill')),100*85/115,'填充随预设变化');
  await selectPowerMode('p67');
  equal(control.value, '67', '切换 67 W 预设时滑块同步');
  equal(document.getElementById('powerDraftWatts').textContent, '67 W', '切换预设时读数同步');
  control.value = '43';stagePowerRange(control);
  equal(powerDraft.mode, 'custom', '拖动后切换为自定义');
  equal(document.getElementById('powerDraftWatts').textContent, '43 W', '自定义拖动时读数同步');
  cancelPowerDraft();
  equal(closeCount, 1, '取消关闭当前草稿');
  openPowerDraft();
  equal(control.value, '90', '取消后重开恢复已保存预设位置');
  await selectPowerMode('custom');
  equal(control.value, '77', '切换到自定义时恢复自定义值');
  await applyPowerDraft();
  equal(savedPower.power_mode, 'custom', '应用保存自定义模式');
  equal(savedPower.power_custom_w, 77, '应用保存自定义瓦数');
  openPowerDraft();
  equal(control.value, '77', '应用后重新打开恢复自定义滑块');
  document.getElementById('power_on').checked = false;await togglePower();
  check(control.disabled, '禁用功率时滑块禁用');
  document.getElementById('power_on').checked = true;await togglePower();
  check(!control.disabled, '启用功率后滑块恢复可用');
  cancelPowerDraft();

  await battery('dev_code=fixture\\ncycle=42\\ncycle_fake=20\\ncharge_full_mah=4810\\ncharge_design_mah=5000\\n', ['—', '96.2%', '4810 mAh'], '可得健康容量与未核实循环', {health: 96.2, remaining: null, full: 4810, cycles: null});
  await battery('dev_code=fixture\\ncycle=0\\ncycle_fake=80\\ncharge_full_mah=4500\\ncharge_design_mah=5000\\n', ['—', '90.0%', '4500 mAh'], '节点零循环不替代独立真实循环', {health: 90, remaining: null, full: 4500, cycles: null});
  await battery('dev_code=fixture\\ncycle_fake=20\\n', ['—', '—', '—'], '缺失字段清除旧读数');
  await battery('dev_code=fixture\\ncycle=\\ncharge_full_mah=\\ncharge_design_mah=\\n', ['—', '—', '—'], '空字段');
  await battery('dev_code=fixture\\ncycle=7\\ncharge_full_mah=4700\\ncharge_design_mah=0\\n', ['—', '—', '4700 mAh'], '零设计容量不伪造健康度', {health: null, remaining: null, full: 4700, cycles: null});
  await battery('dev_code=fixture\\ncharge_full_mah=invalid\\ncharge_design_mah=5000\\n', ['—', '—', '—'], '非法容量');
  const valid='dev_code=fixture\\ncharge_counter_uah=2310000\\ncycle_real=0\\ncycle_fake=80\\ncharge_full_mah=4500\\ncharge_design_mah=5000';
  for(const [label,raw,errno] of [['原生超时',valid,-1],['候选命令超时',valid,127],['网页超时','',-2],['非零退出',valid,1],['读取异常',null,0],['空响应','',0],['不支持',valid.replace('fixture','unsupported'),0]]){
    await battery(valid,['0 次','90.0%','4500 mAh'],'四项读数',{health:90,remaining:2310,full:4500,cycles:0});
    check(!document.getElementById('cycleSettingsButton').disabled,'成功读取后恢复可用');
    check(!document.getElementById('batterySupportNote').textContent.includes('超时'),'成功后清除超时提示');
    replyErrno=errno;
    await battery(raw,['—','—','—'],label);
    equal(document.getElementById('batteryEntrySub').textContent,(errno<0||errno===127)?'读取超时':label==='不支持'?'机型不支持':'状态未读取',label+' 入口状态');
    if(errno<0||errno===127)check(document.getElementById('batterySupportNote').textContent.includes('检查 Root 授权'),label+' 详情提示');
    equal(getCellSnapshot().fake,null,label+' 清空伪装快照');
    check(!batteryPreview.supported&&!batteryPreview.cycle&&!document.querySelector('#cyclePresetChips .active'),label+' 清空旧预置');
    check(document.getElementById('bt_unlock').disabled&&document.getElementById('cycleSettingsButton').disabled&&document.querySelector('#cycleSettingsContent button').disabled,label+' 禁用操作');
    equal(await applyCycle('80'),false,label+' 阻断旧值提交');
    replyErrno=0;
  }
  await battery('dev_code=fixture\\ncharge_counter_uah=-1\\ncycle_real=0.5\\ncharge_full_mah=0',['—','—','—'],'非法计数');
  const nested=document.createElement('div'), content=document.getElementById('cycleSettingsContent');
  nested.id='xjNestedSheet';document.body.append(nested);nested.append(content);
  const draftInput=document.getElementById('bt_cycle_custom'); draftInput.value='123';
  await battery('cycle_fake=80',['—','—','—'],'缺设备标识');
  equal(draftInput.value,'123','状态失效保留打开中的草稿');
  check(draftInput.disabled,'失效草稿不可提交');
  await battery(valid,['0 次','90.0%','4500 mAh'],'状态恢复',{health:90,remaining:2310,full:4500,cycles:0});
  check(!draftInput.disabled&&draftInput.value==='123','恢复后可继续编辑原草稿');
  check(calls.length===23&&calls.every(cmd=>cmd.includes('/battery_status.sh')&&cmd.includes('&& printf')&&cmd.includes('/battery/charge_counter')&&cmd.includes('/fg_master/qmax_cyclecount')),'单次模拟状态查询包含两项独立只读节点');
  document.body.dataset.result = failures.length ? '失败 ' + failures.join(' | ') : '通过 界面入口、电池读数、操作行间距与滑块 CSS';
}
run().catch(error => document.body.dataset.result = '失败 ' + error.stack);
</script>`;
for (const [, script] of page.matchAll(/<script>([\s\S]*?)<\/script>/g)) new Function(script);
const dir = mkdtempSync(tmpdir() + '/k5-ui-fixes-'), file = dir + '/test.html';
try {
  writeFileSync(file, page);
  const out = execFileSync('chromium', ['--headless=new', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage', '--window-size=390,844', '--virtual-time-budget=3000', '--dump-dom', 'file://' + file], {encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 30000});
  const result = out.match(/data-result="([^"]+)"/)?.[1];
  const error = out.match(/data-error="([^"]+)"/)?.[1];
  assert(!error&&result?.startsWith('通过 '), error || result || '夹具未产生结果');
  console.log(result);
} finally {
  unlinkSync(file);
  rmdirSync(dir);
}
