import assert from 'node:assert/strict';
import {readFileSync, writeFileSync, mkdtempSync, unlinkSync, rmdirSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {tmpdir} from 'node:os';

const html = readFileSync(new URL('../module/assets/ui/index.html', import.meta.url), 'utf8');
const moduleProp = readFileSync(new URL('../module/module.prop', import.meta.url), 'utf8');
const expectedVersion = moduleProp.match(/^version=(.+)$/m)?.[1].trim();
assert(expectedVersion, 'module.prop 缺少 version');

function part(start, end) {
  const a = html.indexOf(start);
  const b = html.indexOf(end, a + start.length);
  assert(a >= 0 && b > a, `找不到实际代码片段：${start}`);
  return html.slice(a, b);
}

// 仅加载实际页面的相关 DOM/函数；不执行启动、load、权限探测或附件脚本。
const consolePage = part('<div class="page active" id="page-console">', '<div class="page" id="page-scene">');
const scenePage = part('<div class="page" id="page-scene">', '<div class="page" id="page-about">');
assert.match(consolePage, /<iframe\b[^>]*\bid="homeCell"[^>]*\bsrc="cell\/index\.html"/, '主页保留实际电芯 iframe 入口');
const source = [
  part("const MODDIR=", 'function logOp'),
  part('let settings=', 'const BTSCRIPTS='),
  part('let cellBattery=', 'function btRun('),
  part('const CHARGE_LEVELS=', '\n'),
  part('function exec(', 'function toast('),
  part('function setTxt(', 'function openLink('),
  part('function setElExpanded(', 'let _noticeVer'),
  part('function renderChips(', 'async function selectPowerMode('),
  part('function updateChargeScheduleNote()', '\nfunction selectChargeTimeLevel('),
  part('function setChipGroupDisabled(', '\nasync function toggleSceneMode('),
  part('function defaultModeBaseline()', '\nfunction selectDefaultMode('),
  part("let hyperOS4Availability='checking';", '\nasync function toggleHyperOS4()'),
  part('function applyMtkMode(', 'async function load('),
  part('let runtimeModelId=', 'async function ensureProfileAccess('),
  part('async function initProfileSub(', '\nfunction updateDevDate()'),
  part('function updateDevDate(){', 'async function initVersion(){'),
  part('async function initVersion(){', '\nlet cellReadings='),
  part('let cellReadings=', 'function safeInit('),
  part('function safeInit(', "\nsafeInit('initVersion'")
].join('\n');
const intervalSource = html.match(/^setInterval\(\(\) => safeInit\('refreshStatus', refreshStatus\), 1000\);$/m)?.[0];
assert(intervalSource, '未找到 1000ms 状态刷新注册');

const page = `<!doctype html><meta charset="utf-8"><body>
${consolePage.replace('src="cell/index.html"','src="about:blank"')}${scenePage}<script>
const failures = [];
const timers = [];
const nowSec = () => Math.floor(Date.now() / 1000);
const execCalls = [];
let statusReply = {errno: 0, stdout: '', stderr: ''};
let hardwareReply = null, holdStatus = false;
const pendingStatus = [];
let moduleReply = {errno: 0, stdout: ${JSON.stringify(moduleProp)}, stderr: ''};
function check(ok, label) { if (!ok) failures.push(label); }
function equal(actual, expected, label) { check(actual === expected, label + '：' + JSON.stringify(actual) + ' ≠ ' + JSON.stringify(expected)); }
function text(id) { return document.getElementById(id).textContent; }
const RealDate = Date;
let currentDate = new RealDate(2026, 10, 16, 23, 59).getTime();
window.Date = class extends RealDate {
  constructor(...args) { super(...(args.length ? args : [currentDate])); }
  static now() { return currentDate; }
};
const rafQueue = [];
window.requestAnimationFrame = fn => { rafQueue.push(fn); return rafQueue.length; };
function flushFrames() { while (rafQueue.length) rafQueue.shift()(); }
window.setInterval = (fn, delay) => { timers.push({fn, delay}); return timers.length; };
let failWrite=true, written;
let profileReply='poll_interval=4\\nfg_scan_interval=5\\nrestart_cooldown=6\\nenable_guard=1\\ntemp_guard=450\\nlock_conf=1\\ncharge_node=\\nunknown_key=preserved\\n';
function toast(){}
function logOp(){}
function writeJsonToPath(json){ written=JSON.parse(json);return {ok:!failWrite}; }
const ksu = {
  exec(command, options, callbackName) {
    execCalls.push(command);
    check(options === '{}', 'exec 参数保持原格式');
    if(command.includes('status.json')){
      const combined=command.includes('__HT_BATTERY__');
      const stdout=combined?[(statusReply.errno===0?statusReply.stdout:''),'__HT_BATTERY__',hardwareReply?.stdout||''].join('\\n').trim():statusReply.stdout;
      const errno=combined?0:statusReply.errno;
      const send=()=>window[callbackName](errno,stdout,'');
      if(holdStatus)pendingStatus.push(send);else setTimeout(send,0);
      return;
    }
    const reply = command.includes('/sys/class/power_supply/battery/') ? (hardwareReply||{errno:-1,stdout:'',stderr:'not found'}) : command.includes('module.prop') ? moduleReply : (command.includes('/assets/profiles/fixture-model.conf')&&command.includes('echo yes')) ? {errno:0,stdout:'yes',stderr:''} : (command.startsWith("cat '/data/adb/modules/rezhaletoolbox/assets/profiles/fixture-model.conf'")) ? {errno:0,stdout:profileReply,stderr:''} : command.includes('/assets/profiles/default.conf') ? {errno:0,stdout:'poll_interval=3\\nfg_scan_interval=10\\nrestart_cooldown=6\\nenable_guard=1\\ntemp_guard=600\\nlock_conf=1\\ncharge_node=\\n',stderr:''} : {errno:0,stdout:command.startsWith('head ')?'{':command.startsWith('mv ')?'__OK__':'100',stderr:''};
    setTimeout(() => window[callbackName](reply.errno, reply.stdout, reply.stderr), 0);
  }
};
${source}
${intervalSource}
function readState(expected) {
  const snapshot = getCellSnapshot();
  equal(snapshot.temperature, expected.temperature, expected.label + ' 实时温度');
  equal(snapshot.thermal, expected.thermal, expected.label + ' 配置档位');
  equal(snapshot.statusLabel, expected.statusLabel, expected.label + ' 充电状态');
  equal(snapshot.charging, expected.charging, expected.label + ' 正在充电');
  equal(text('sRunState'), expected.runState||expected.run, expected.label + ' 运行状态');
  equal(document.getElementById('sRunState').classList.contains('running'),(expected.runState||expected.run)==='运行中',expected.label+' 运行状态颜色');
}
async function status(raw, expected, enabled = true) {
  settingsLoaded = true;
  settings.enabled = enabled;
  statusReply = {errno: 0, stdout: raw, stderr: ''};
  const invalidStatus = !raw.trim() || raw.trim()==='null' || raw.trim()==='{broken';
  if(invalidStatus)expected.runState='模块状态未读取';
  await refreshStatus();
  readState(expected);
}
async function run() {
  localStorage.clear();
  for (const id of ['homeCell', 'sRunState', 'devVer', 'devDate', 'devModel', 'devOS', 'deviceBody', 'arrow-devinfo']) {
    check(document.getElementById(id), '保留 ID ' + id);
  }
  for (const id of ['panelBody', 'arrow-panel', 'sTemp', 'sMode', 'sStatus', 'gaugeRing']) {
    equal(document.getElementById(id), null, '移除旧读数节点 ' + id);
  }
  equal(typeof togglePanel, 'undefined', '移除旧读数折叠函数');
  const scene = document.getElementById('page-scene');
  const console = document.getElementById('page-console');
  const frame = document.getElementById('homeCell');
  equal(frame.tagName, 'IFRAME', '电芯仍用 iframe');
  check(console.contains(frame), '主页保留电芯模型');
  equal(console.querySelector('.panel'), null, '主页不再渲染额外读数卡');
  equal(console.querySelector('[onclick*="togglePanel"]'), null, '主页不再保留旧读数入口');
  const deviceBody = document.getElementById('deviceBody');
  const deviceArrow = document.getElementById('arrow-devinfo');
  const device = deviceBody.closest('.panel');
  const deviceButton = device.querySelector('[aria-controls="deviceBody"]');
  function readDeviceState(collapsed, label) {
    equal(deviceBody.classList.contains('open'), !collapsed, label + ' 内容');
    equal(deviceArrow.classList.contains('open'), !collapsed, label + ' 箭头');
    equal(deviceButton.getAttribute('aria-expanded'), String(!collapsed), label + ' 无障碍状态');
  }
  check(device && scene.contains(device), '设备卡移至场景页');
  check(device && !console.contains(device), '设备卡不再位于主页');
  const heading = scene.querySelector('.scene-content > h2');
  equal(heading.textContent, '场景', '场景滚动区标题');
  equal(heading.nextElementSibling, device, '设备卡位于场景顶部');
  equal(JSON.stringify([...device.querySelectorAll('.info-row .info-lbl')].map(row => row.textContent.trim())), JSON.stringify(['设备型号', '系统版本', '模块版本', '构建日期', '当前日期']), '设备卡五行顺序');

  await initVersion();
  equal(text('devVer'), ${JSON.stringify(expectedVersion)}, 'devVer 读取 module.prop');
  equal(text('devDate'), '2026-11-16', '设备卡当前本地日期');
  check([...device.querySelectorAll('.info-row')].some(row => row.textContent.trim() === '构建日期2026-11-15'), '保留 K5-2 构建日期');
  const dateTimer = timers.find(timer => timer.delay === 60000);
  check(dateTimer, '保留每分钟日期刷新');
  currentDate = new RealDate(2026, 10, 17, 0, 0).getTime();
  if (dateTimer) dateTimer.fn();
  equal(text('devDate'), '2026-11-17', '跨本地午夜更新日期');
  await initVersion();
  equal(timers.filter(timer => timer.delay === 60000).length, 1, '重复初始化不叠加日期定时器');
  equal(text('devDate'), '2026-11-17', '重复初始化保留当前日期');
  check(execCalls.every(command => command.startsWith('cat ') && command.includes('2>/dev/null')), '只模拟只读 exec');

  cellConfig = {default_mode: 'level_3'};
  settingsLoaded = false;
  showRunState();
  equal(text('sRunState'), '模块配置未读取', '配置未加载时不显示运行中');
  settingsLoaded = true;
  await status(JSON.stringify({temp: 368, mode: 'level_3', status: 'Charging', ts: nowSec()}), {label: '正常', temperature: 36.8, thermal: '三档', statusLabel: '充电中', charging: true, run: '运行中'});
  await status(JSON.stringify({temp: 451, mode: 'bypass', status: 'Full', ts: nowSec()}), {label: '高温及旁路状态不覆盖配置档位', temperature: 45.1, thermal: '三档', statusLabel: '已充满', charging: false, run: '运行中'});
  await status(JSON.stringify({temp: 400, mode: 'custom_future', status: 'Discharging', ts: nowSec()}), {label: '未知实时模式不覆盖配置档位', temperature: 40, thermal: '三档', statusLabel: '放电中', charging: false, run: '运行中'});
  cellConfig = {default_mode: 'default'};
  await status(JSON.stringify({temp: 250, mode: 'default', status: 'NotCharging', ts: nowSec()}), {label: '其他充电状态', temperature: 25, thermal: '系统默认', statusLabel: '未充电', charging: false, run: '已关闭'}, false);

  for (const [label, raw] of [['空输出', ''], ['空对象', JSON.stringify({mode:'default', ts: nowSec()})], ['空白', JSON.stringify({temp:'  ',mode:'default', ts: nowSec()})], ['非对象','null'], ['布尔值', JSON.stringify({temp:false,mode:'default', ts: nowSec()})], ['空字段', JSON.stringify({temp: '', mode: 'default', status: '', ts: nowSec()})], ['null 字段', JSON.stringify({temp: null, mode: 'default', status: null, ts: nowSec()})], ['损坏 JSON', '{broken']]) {
    await status(raw, {label, temperature: null, thermal: '系统默认', statusLabel: '—', charging: false, run: '已关闭'}, false);
  }
  // 过期状态视为不可用，回退到只读节点
  cellConfig = {default_mode: 'level_3'};
  hardwareReply = {errno:0,stdout:'capacity=55\\ntemp=401\\ncurrent=500000\\nvoltage=3800000\\nstatus=Charging\\n',stderr:''};
  await status(JSON.stringify({temp: 368, mode: 'level_3', status: 'Charging', ts: nowSec() - 121}), {label: '过期状态回退', temperature: 40.1, thermal: '三档', statusLabel: '充电中', charging: true, run: '模块状态未读取'}, false);
  equal(getCellSnapshot().percent, 55, '过期状态后回退读取节点电量');
  hardwareReply = null;
  cellConfig = {default_mode: 'custom_future'};
  equal(getCellSnapshot().thermal, undefined, '未知配置档位不伪造标签');
  cellConfig = null;
  equal(getCellSnapshot().thermal, undefined, '缺少配置档位不伪造标签');

  statusReply = {errno:-1, stdout:'', stderr:'module status missing'};
  hardwareReply = {errno:0,stdout:'capacity=64\\ntemp=428\\ncurrent=643000\\nvoltage=3928000\\nstatus=Discharging\\n',stderr:''};
  await refreshStatus();
  equal(text('sRunState'), '模块状态未读取', '缺少模块状态时不显示运行中');
  equal(document.getElementById('sRunState').classList.contains('running'),false,'缺少模块状态时不显示运行态颜色');
  equal(text('sRunState'),'模块状态未读取','只读电池数据不能伪报模块状态');
  equal(getCellSnapshot().percent,64,'缺少模块时仍以只读方式读取电量');
  equal(getCellSnapshot().temperature,42.8,'缺少模块时仍以只读方式读取温度');
  equal(getCellSnapshot().voltage,'3.928','缺少模块时仍以只读方式读取电压');
  equal(getCellSnapshot().current,'0.64','缺少模块时仍以只读方式读取电流大小');
  for(const [status,current,expected,label] of [
    ['Charging',-2730000,'2.73','充电负原值显示电流大小'],
    ['Charging',2730000,'2.73','充电正原值显示电流大小'],
    ['Full',-123000,'0.12','满电负原值显示电流大小'],
    ['Discharging',-643000,'0.64','放电负原值显示电流大小'],
    ['Discharging',643000,'0.64','放电正原值显示电流大小'],
    ['Not charging',-500000,'0.50','未充电负原值显示电流大小'],
    ['Unknown',-2000000,'2.00','未知状态显示电流大小'],
    ['Discharging',-1000,'0.00','极小电流不显示负零'],
  ]){
    hardwareReply={errno:0,stdout:'capacity=64\\ntemp=428\\ncurrent='+current+'\\nvoltage=3928000\\nstatus='+status+'\\n',stderr:''};
    await refreshStatus();
    equal(getCellSnapshot().current,expected,label);
  }
  hardwareReply=null;

  const refreshTimer = timers.find(timer => timer.delay === 1000);
  check(refreshTimer, '返回刷新使用 1000ms 定时器');
  check(!timers.some(timer => timer.delay !== 1000 && timer.delay !== 60000), '未注册其他相关定时器');
  statusReply={errno:0,stdout:JSON.stringify({ts:nowSec(),mode:'default',current:3000000,voltage:4000000,guard:'1',bypass:'0',capacity:73})};
  const beforeLive=execCalls.length;
  for(const [current,watts] of [[-1200000,4.8],[-725000,2.9],[-625000,2.5],[0,0]]){
    hardwareReply={stdout:'capacity=71\\ntemp=311\\ncurrent='+current+'\\nvoltage=4000000\\nstatus=Discharging'};
    await refreshTimer.fn();
    const snapshot=getCellSnapshot();
    equal(snapshot.watts,watts,'后台快照不变时逐拍显示节点功率');
    check(snapshot.percent===71&&snapshot.temperature===31.1&&snapshot.guard.triggered,'实时值与后台保护状态分开');
  }
  equal(execCalls.length,beforeLive+4,'四次采样各调用一次桥');
  hardwareReply={stdout:'current=500000\\nvoltage=\\ncapacity=0\\ntemp=0'};
  await refreshStatus();
  equal(getCellSnapshot().watts,12,'缺电压时整对回退，不混用不同来源');
  equal(getCellSnapshot().percent,0,'节点零电量不回退');
  holdStatus=true;
  const beforeSlow=execCalls.length,slow=refreshTimer.fn();
  for(let n=0;n<5;n++)refreshTimer.fn();
  equal(execCalls.length,beforeSlow+1,'慢回调期间没有并发请求');
  hardwareReply={stdout:'capacity=69'};
  pendingStatus.shift()();await slow;
  equal(pendingStatus.length,1,'错过五拍只补一次');
  pendingStatus.shift()();await new Promise(resolve=>setTimeout(resolve,0));
  equal(getCellSnapshot().percent,69,'慢回调后恢复最新采样');
  hardwareReply={stdout:'capacity=5'};
  statusReply.stdout='{broken';
  const old=refreshTimer.fn();
  Object.defineProperty(document, 'hidden', {configurable: true, value: true});
  const hiddenCalls = execCalls.length;
  document.dispatchEvent(new Event('visibilitychange'));
  await refreshStatus();
  equal(execCalls.length, hiddenCalls, '页面隐藏跳过 exec');
  if (refreshTimer) {
    await refreshTimer.fn();
    equal(execCalls.length, hiddenCalls, '定时回调在隐藏时跳过');
  }
  pendingStatus.shift()();await old;
  equal(getCellSnapshot().percent,69,'隐藏前迟到的结果不能覆盖读数');
  check(moduleStatusLoaded,'隐藏前迟到的结果不能覆盖运行状态');
  equal(execCalls.length,hiddenCalls,'隐藏时不补读');
  holdStatus=false;hardwareReply=null;
  Object.defineProperty(document, 'hidden', {configurable: true, value: false});
  settings.enabled = true;
  cellConfig = {default_mode: 'level_2'};
  statusReply = {errno: 0, stdout: JSON.stringify({temp: 320, mode: 'level_2', status: 'Charging', ts: nowSec()}), stderr: ''};
  document.dispatchEvent(new Event('visibilitychange'));
  equal(execCalls.length, hiddenCalls+1, '恢复可见立即发起一次读取，无需等下一拍');
  await new Promise(resolve => setTimeout(resolve, 0));
  readState({label: '恢复可见', temperature: 32, thermal: '二档', statusLabel: '充电中', charging: true, run: '运行中'});

  runtimeModelId='fixture-model';
  const profileReadsBefore=execCalls.length;
  await initProfileSub();
  equal(execCalls.length,profileReadsBefore+2,'F20 机型档案摘要通过两条只读命令读取真实档案');
  check(execCalls.slice(profileReadsBefore).every(c=>c.startsWith('[ -s ')||c.startsWith('cat ')),'F20 档案摘要仅执行只读文件命令');
  equal(cellGuard.limit,45,'F20 真实档案温度按0.1℃转换');
  equal(cellGuard.profile,'fixture-model','F20 真实档案使用stable model标识');
  check(/fixture-model\.conf/.test(text('profileSub')),'F20 摘要显示真实档案文件名');
  check(/轮询 4s/.test(text('profileSub')),'F20 档案摘要展示轮询间隔');
  check(/前台 5s/.test(text('profileSub')),'F20 档案摘要展示前台扫描间隔');
  check(/守护 45\.0℃/.test(text('profileSub')),'F20 档案摘要展示温度单位');
  runtimeModelId='../escape';
  const invalidProfileReads=execCalls.length;
  await initProfileSub();
  equal(execCalls.length,invalidProfileReads,'F20 非法model key不fallback真实/profile文件桥');
  equal(text('profileSub'),'机型标识不可用','F20 非法model key界面明确拒绝');
  runtimeModelId='fixture-model';
  await initProfileSub();
  statusReply.stdout=JSON.stringify({ts:nowSec(),mode:'default',temp:0,current:-3360000,voltage:3750000,capacity:60,guard:'0',bypass:'1'});
  await refreshStatus();
  const live=getCellSnapshot();
  equal(live.watts,12.6,'实时功率');equal(live.temperature,0,'真实零度');equal(live.percent,60,'电量');
  check(live.bypass && live.guard.enabled && !live.guard.triggered && live.guard.limit===45,'配置与触发分离');
  statusReply.stdout='{broken';await refreshStatus();
  equal(getCellSnapshot().watts,null,'清除损坏读数');
  settings={...DEF_SETTINGS,power_mode:'p67',power_on:true};cellConfig={...settings};settingsLoaded=true;settingsWriteBase={...settings};
  document.getElementById('power_on').checked=true;
  const power={enabled:true,mode:'自定义',watts:53};
  equal(await applyCellChange('power',power),false,'模拟写失败');
  equal(getCellSnapshot().power.mode,'67 W','失败保留原设置');
  failWrite=false;
  check(await applyCellChange('power',power),'重试');
  equal(written.power_custom_w,53,'自定义功率');equal(text('powerSub'),'自定义 53W','功率回显');
  check(await applyCellChange('thermal','二档'),'普通档位应用');equal(written.default_mode,'level_2','普通档位映射');
  check(await applyCellChange('charge',{enabled:true,on:'四档',off:'五档'}),'充电场景应用');
  equal(written.charge_level,'level_4','亮屏映射');equal(written.sleep_level,'level_5','息屏映射');
  const before=execCalls.length;
  equal(await applyCellChange('guard',{enabled:false}),false,'保护只读');
  equal(await applyCellChange('power',{...power,watts:121}),false,'越界拒绝');
  applyMtkMode(true);
  equal(await applyCellChange('power',power),false,'天玑禁用');
  equal(execCalls.length,before,'只读或禁用不触发保存');
  for (const legacyValue of [null, '0', '1']) {
    localStorage.clear();
    if (legacyValue !== null) localStorage.setItem('ht_panel_collapsed', legacyValue);
    initPanelState();
    flushFrames();
    readDeviceState(true, '旧读数记录 ' + legacyValue + ' 不影响设备默认收起');
    equal(localStorage.getItem('ht_devinfo_collapsed'), null, '初始化不写设备折叠键');
    for (const deviceCollapsed of [false, true]) {
      localStorage.setItem('ht_devinfo_collapsed', deviceCollapsed ? '1' : '0');
      initPanelState();
      flushFrames();
      readDeviceState(deviceCollapsed, '设备独立恢复 ' + legacyValue + '/' + deviceCollapsed);
      equal(localStorage.getItem('ht_panel_collapsed'), legacyValue, '恢复设备不改旧读数键');
      toggleDeviceInfo();
      flushFrames();
      readDeviceState(!deviceCollapsed, '设备独立切换 ' + legacyValue + '/' + deviceCollapsed);
      equal(localStorage.getItem('ht_devinfo_collapsed'), deviceCollapsed ? '0' : '1', '设备切换写入自身记忆');
      equal(localStorage.getItem('ht_panel_collapsed'), legacyValue, '设备切换不改旧读数键');
      initPanelState();
      flushFrames();
      readDeviceState(!deviceCollapsed, '重复初始化恢复设备记忆');
    }
  }
  localStorage.clear();
  initPanelState();
  flushFrames();
  readDeviceState(true, '设备卡无记录默认收起');
  equal(localStorage.getItem('ht_devinfo_collapsed'), null, '默认状态不写设备折叠键');
  toggleDeviceInfo();
  flushFrames();
  readDeviceState(false, '设备默认收起后展开');
  equal(localStorage.getItem('ht_devinfo_collapsed'), '0', '设备默认收起后展开写键');
  initPanelState();
  flushFrames();
  readDeviceState(false, '设备展开记忆恢复');
  toggleDeviceInfo();
  flushFrames();
  readDeviceState(true, '设备再次收起');
  equal(localStorage.getItem('ht_devinfo_collapsed'), '1', '设备再次收起写键');
  initPanelState();
  flushFrames();
  readDeviceState(true, '设备收起记忆恢复');
  equal(localStorage.getItem('ht_panel_collapsed'), null, '设备操作不创建旧读数键');

  parent.document.body.dataset.result = JSON.stringify({failures, execCalls: execCalls.length});
}
run().catch(error => { parent.document.body.dataset.result = JSON.stringify({failures: ['测试执行异常：' + error.stack], execCalls: execCalls.length}); });
</script>`;

const dir = mkdtempSync(tmpdir() + '/k5-home-');
const file = dir + '/test.html';
const src = page.replaceAll('&', '&amp;').replaceAll('"', '&quot;');
try {
  writeFileSync(file, `<!doctype html><meta charset="utf-8"><iframe srcdoc="${src}"></iframe>`);
  const out = execFileSync('chromium', [
    '--headless=new', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
    '--virtual-time-budget=3000', '--dump-dom', 'file://' + file
  ], {encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout: 30000});
  const encoded = out.match(/data-result="([^"]+)"/)?.[1];
  assert(encoded, '页面未返回测试结果');
  const result = JSON.parse(encoded.replaceAll('&quot;', '"').replaceAll('&amp;', '&'));
  assert.deepEqual(result.failures, [], `模拟 exec ${result.execCalls} 次`);
  console.log(`主页/设备回归通过，${result.execCalls} 次本地 mock exec，无真实设备调用`);
} finally {
  unlinkSync(file);
  rmdirSync(dir);
}
