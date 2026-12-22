import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const ui = readFileSync(new URL('../module/assets/ui/index.html', import.meta.url), 'utf8');
const customize = readFileSync(new URL('../module/customize.sh', import.meta.url), 'utf8');
const status = readFileSync(new URL('../module/scripts/battery/battery_status.sh', import.meta.url), 'utf8');

assert.match(ui, /nativePowerUnsupported=kv\.node_ok!=='1'/,
  '功率能力必须依据真实可写节点结果判断');
assert(status.includes('for _candidate in $_nodes; do') && status.includes('echo "node_ok=$_node_ok"'),
  'node_ok 必须检查全部候选节点而不是只检查首个节点');
assert.match(ui, /function nativePowerAvailable\(\)\{return !mtkModeEnabled&&!nativePowerUnsupported;\}/,
  '功率与旁路提交必须共享节点能力守卫');
for (const guard of ['applyPowerDraft', 'applyBypassDraft', 'togglePower', 'toggleBypass']) {
  const start = ui.indexOf('async function ' + guard + '(') >= 0
    ? ui.indexOf('async function ' + guard + '(')
    : ui.indexOf('function ' + guard + '(');
  const body = ui.slice(start, start + 500);
  assert.match(body, /nativePowerAvailable\(\)/, guard + ' 提交前重新检查节点能力');
}
assert.match(ui, /nativePowerUnsupported=true;\s*if\(typeof applyMtkMode==='function'\)applyMtkMode\(mtkModeEnabled,nativePowerUnsupported\);/,
  '状态读取失败时必须保持功率控制禁用');
assert.doesNotMatch(ui, /nativePowerUnsupported=\/\^dev_code=unsupported\$\/m/,
  '功率能力不得使用电池机型白名单判断');
assert.match(ui, /function applyMtkMode\(on,nativeUnsupported\)\{\s*mtkModeEnabled=!!on;/,
  '天玑模式状态必须可供运行时节点刷新复用');

const k5Stop = customize.slice(customize.indexOf('stop_legacy_k5() {'), customize.indexOf('\nfor _cfg in', customize.indexOf('stop_legacy_k5() {')));
assert.match(k5Stop, /\/data\/adb\/modules\/HyperOS_XJ/,
  '旧 K5 清理必须指向固定原版模块目录');
assert.match(k5Stop, /\^id=HyperOS_XJ\$/,
  '旧 K5 清理必须核验模块 ID');
assert.match(k5Stop, /\^version=K5\$/,
  '旧 K5 清理必须核验版本');
assert.match(k5Stop, /battery_charge\.sh/,
  '旧 K5 清理必须停止充电守护');
assert.match(k5Stop, /battery_watchdog\.sh/,
  '旧 K5 清理必须停止看门狗');
assert(k5Stop.includes('k5_proc_matches "$pid" "$script"'),
  '旧 K5 清理必须使用严格的进程参数匹配');
assert(customize.includes('inotifyd|*/inotifyd'), '旧 K5 清理必须识别 FV 的 inotifyd 监听');
assert(customize.includes('[ "$a1" = "$expected" ] && [ -n "$a2" ] && return 0'), '旧 K5 清理必须核验 FV handler 参数位置');
assert(customize.includes('[ "$a1" = "$expected" ] && return 0'), '旧 K5 清理必须拒绝 sh -c 命令文本');
for (const script of ['battery_cycle\\.sh', 'battery_fv\\.sh', 'battery_fv_handler\\.sh', 'battery_freepps\\.sh', 'bin\\/freepps']) {
  assert.match(k5Stop, new RegExp(script), '旧 K5 清理必须停止 ' + script);
}
assert.match(k5Stop, /touch "\$old\/disable"/,
  '旧 K5 清理必须阻止其重启接管节点');
assert.match(customize, /stop_mod_processes\nstop_legacy_k5\n/,
  '旧 K5 清理必须在当前模块启动前执行');

console.log('充电节点能力与 K5 守护冲突回归断言通过');
