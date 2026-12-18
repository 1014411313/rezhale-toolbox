import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';

const html = readFileSync(new URL('../module/assets/ui/index.html', import.meta.url), 'utf8');
const wakeAudio = readFileSync(new URL('../module/assets/ui/audio/wake-e.mp3', import.meta.url));
assert(wakeAudio.byteLength>0,'F01 E 启动音资源非空');
assert.equal(createHash('sha256').update(wakeAudio).digest('hex'),'6a24ce4a9a14c35c2293121ac7ddc829b0cd3821e64f20642b63e80adc6697ac','F01 E 启动音资源应与已选素材字节一致');

function section(start, end) {
  const from = html.indexOf(start);
  const to = html.indexOf(end, from + start.length);
  assert(from >= 0 && to > from, `找不到安全检查片段：${start}`);
  return html.slice(from, to);
}
function optionalFunction(start) {
  const from=html.indexOf(start);
  if(from<0) return '';
  const tail=html.slice(from+start.length);
  const next=tail.search(/\n(?:async\s+)?function\s+[A-Za-z_$][\w$]*\s*\(/);
  return html.slice(from,next<0?html.length:from+start.length+next);
}

const batteryRun = optionalFunction('function btRun(script,args){');
const ensureRoot = optionalFunction('async function ensureRoot(){');
const refreshBattery = optionalFunction('async function refreshBattery(){');
const toggleBattery = optionalFunction('async function toggleBattery(kind){');
const applyCycle = optionalFunction('async function applyCycle(v){');
const batteryDiagnosis = optionalFunction('async function runBatteryDiagnose(){');
const batteryDiagnosisRun = optionalFunction('async function doBatteryDiagnose(){');
const profileKeys = optionalFunction('function getProfileStorageKeys(){');
const profileAccess = optionalFunction('async function ensureProfileAccess(keys){');
const profileOpen = optionalFunction('async function openProfileConf(){');
const profileSub = optionalFunction('async function initProfileSub(){');
const hyperOsAvailability = optionalFunction('async function loadHyperOS4Availability(osLabel){');
const hyperOsToggle = optionalFunction('async function toggleHyperOS4(){');
const hyperOsRun = optionalFunction('async function runHyperOS4Script(){');
const hyperOsOff = optionalFunction('async function runHyperOS4OffScript(){');
const moduleDiagnosisEntry = optionalFunction('async function runDiagnoseScript(){');
const moduleDiagnosis = optionalFunction('async function doDiagnose(){');
const uninstall = optionalFunction('function confirmUninstallModule(){');
const uninstallRun = optionalFunction('async function runUninstallScript(){');
const aboutPage = section('<div class="page" id="page-about">', '<nav class="tabbar"');

for (const [name, source] of [
  ['batteryRun', batteryRun], ['ensureRoot', ensureRoot], ['refreshBattery', refreshBattery], ['toggleBattery', toggleBattery], ['applyCycle', applyCycle],
  ['batteryDiagnosis', batteryDiagnosis], ['batteryDiagnosisRun', batteryDiagnosisRun], ['profileAccess', profileAccess], ['profileOpen', profileOpen], ['profileSub', profileSub],
  ['hyperOsAvailability', hyperOsAvailability], ['hyperOsToggle', hyperOsToggle], ['hyperOsRun', hyperOsRun], ['hyperOsOff', hyperOsOff],
  ['moduleDiagnosisEntry', moduleDiagnosisEntry], ['moduleDiagnosis', moduleDiagnosis], ['uninstall', uninstall], ['uninstallRun', uninstallRun]
]) assert(source.length > 0, `${name} 真实模式入口必须存在`);

assert.equal(html.includes('模拟'), false, '正式页面不得保留模拟数据/模拟电量/模拟任务文案');
assert.equal(html.includes('本地模拟'), false, '正式页面不得保留本地模拟文案');
assert.doesNotMatch(html, /HYPEROS4_SIM_KEY|ht_hyperos4_sim|ht_profile_/, '正式页面不得使用本地模拟档案/三倍速存储键');
assert.doesNotMatch(html, /\/data\/adb\/HyperOS_XJ|\/data\/adb\/HyperOS_XJ_backup|\/data\/adb\/suuu|\/data\/00|\/data\/adb\/modules\/freepps|\.hx_applist\.txt/, '正式页面不得读写旧共享路径');

assert.match(batteryRun, /exec\s*\(/,'电池脚本通过真实 exec 桥调用');
assert.match(batteryRun, /BTSCRIPTS/,'电池脚本路径指向新模块 scripts/battery');
assert.match(refreshBattery, /btRun\('battery_status\.sh'/,'电池刷新读取真实 battery_status.sh');
assert.match(toggleBattery, /ensureRoot\s*\(/,'电池开关操作前检查 Root');
assert.match(toggleBattery, /btRun\(job\[0\],job\[1\]\)/,'电池开关执行真实 battery 脚本');
assert.match(applyCycle, /ensureRoot\s*\(/,'循环次数设置前检查 Root');
assert.match(applyCycle, /btRun\('battery_unlock\.sh',args\)/,'循环次数通过真实 battery_unlock.sh 设置');
assert.match(batteryDiagnosis, /ensureRoot\s*\(/,'电池诊断前检查 Root');
assert.match(batteryDiagnosisRun, /battery_info\.sh/,'电池诊断调用真实 battery_info.sh');
assert.match(batteryDiagnosisRun, /battery_cloud\.sh/,'电池诊断调用真实 battery_cloud.sh');
assert.match(batteryDiagnosisRun, /battery_dtbo\.sh/,'电池诊断调用真实 battery_dtbo.sh');

assert.match(profileKeys, /path:MODDIR\+'\/assets\/profiles\/'\+model\+'\.conf'/,'机型档案路径为新模块 profiles 目录');
assert.match(profileKeys, /defaultPath:MODDIR\+'\/assets\/profiles\/default\.conf'/,'机型档案默认底稿为真实 default.conf');
assert.match(profileKeys, /riskPath:\s*MODDIR\+'\/assets\/ui\/\.1'/,'机型档案风险标记路径为新模块 assets/ui/.1');
assert.match(profileAccess, /storageKeys\.riskPath/,'机型档案风险确认写入新模块 .1 标记');
assert.match(profileAccess, /exec\s*\(/,'机型档案通过真实文件桥操作');
assert.match(profileOpen, /storageKeys\.path/,'机型档案读写模块真实 profiles 文件');
assert.match(profileOpen, /storageKeys\.defaultPath/,'新机型档案使用真实 default.conf 底稿');
assert.match(profileOpen, /base64 -d/,'机型档案保存通过真实 base64 解码写文件');
assert.match(profileOpen, /mv -f/,'机型档案保存通过 mv 原子替换');
assert.doesNotMatch(profileOpen, /localStorage/,'机型档案不得写入 localStorage 模拟记录');
assert.match(profileSub, /keys\.path/,'档案概览读取真实 profile 文件');
assert.match(profileSub, /exec\s*\(/,'档案概览通过真实 Root 桥读取');

assert.equal((hyperOsAvailability.match(/\bexec\s*\(/g) || []).length, 1, 'F21 能力探测仅有一个固定只读 exec 调用');
assert.match(hyperOsAvailability, /assets\/hyperos\/HyperOS-yes/,'F21 能力探测检查真实 yes 脚本');
assert.match(hyperOsAvailability, /assets\/hyperos\/HyperOS-off/,'F21 能力探测检查真实 off 脚本');
assert.doesNotMatch(hyperOsAvailability, /\b(?:sh|bash|source)\b|\bsetprop\b|>>?|\b(?:chmod|cp|mv|rm)\b/, 'F21 能力探测不得执行脚本或写属性/文件');
assert.match(hyperOsToggle, /ensureRoot\s*\(/,'F21 切换三倍速前检查 Root');
assert.match(hyperOsToggle, /save\s*\(\s*\{\s*hyperos4\s*:\s*true\s*\}/,'F21 开启三倍速写入真实 settings.hyperos4');
assert.match(hyperOsToggle, /save\s*\(\s*\{\s*hyperos4\s*:\s*false\s*\}/,'F21 关闭三倍速写入真实 settings.hyperos4');
assert.match(hyperOsRun, /assets\/hyperos\/HyperOS-yes/,'F21 开启执行真实 HyperOS-yes 脚本');
assert.match(hyperOsRun, /HyperOS-yes' 2>&1/,'F21 开启脚本通过 sh 执行');
assert.match(hyperOsOff, /assets\/hyperos\/HyperOS-off/,'F21 关闭执行真实 HyperOS-off 脚本');
assert.doesNotMatch(html, /setTimeout\s*\([^)]*autoApplyHyperOS4\s*\(/, 'F21 页面启动不自动应用三倍速');

assert.match(moduleDiagnosisEntry, /ensureRoot\s*\(/,'F22 模块诊断前检查 Root');
assert.match(moduleDiagnosisEntry, /scripts\/diagnose\.sh/,'F22 确认文案说明真实 diagnose.sh');
assert.match(moduleDiagnosis, /ensureRoot\s*\(/,'F22 九步诊断前检查 Root');
assert.match(moduleDiagnosis, /diagnose_start\.sh/,'F22 九步诊断启动真实 diagnose_start.sh');
assert.match(moduleDiagnosis, /rezhale_toolbox_diag\.out/,'F22 读取新命名诊断输出文件');
assert.match(moduleDiagnosis, /rezhale_toolbox_diag\.code/,'F22 读取新命名退出码文件');
assert.doesNotMatch(moduleDiagnosis, /HX_diag|HyperOS_XJ/,'F22 不得读写旧诊断日志/包名');
assert.doesNotMatch(html, /\b(?:tar\s+[^\n]*\/sdcard\/Download|(?:exec|ksu\.exec)\s*\([^\n]*\/sdcard\/Download)/, 'F22 页面本身不生成下载诊断包');

assert.match(uninstall, /uninstall\.sh/,'F23 确认提示说明真实 uninstall.sh');
assert.match(uninstallRun, /ensureRoot\s*\(/,'F23 卸载脚本前检查 Root');
assert.match(uninstallRun, /nohup sh '\$\{MODDIR\}\/uninstall\.sh'/,'F23 卸载实际启动新模块 uninstall.sh');
assert.match(uninstallRun, /rezhale_toolbox_uninstall\.out/,'F23 轮询新命名卸载输出');
assert.doesNotMatch(uninstall, /流程预览|模拟/,'F23 卸载确认不再宣称模拟');
assert.doesNotMatch(html, /HX_uninstall|HyperOS_XJ_uninstall\.log|\/data\/local\/tmp\/HX_diag/,'F22/F23 不得使用旧任务日志路径');

assert.match(aboutPage, /运行环境/,'F26 关于页保留运行环境分组');
assert.match(aboutPage, /支持与维护/,'F26 关于页保留支持与维护分组');
assert.match(aboutPage, /作者主页/,'F26 关于页提供作者主页入口');
assert.match(aboutPage, /openAuthorHome\(\)/,'F26 作者入口调用真实外部打开处理器');
assert.doesNotMatch(aboutPage, /QQ 社区|openQQCommunity\(\)/,'F26 关于页移除 QQ 入口');
assert.match(html, /https:\/\/www\.coolapk\.com\/u\/517965/,'F26 作者主页指向真实地址');
assert.doesNotMatch(html, /qun\.qq\.com\/universal-share\/share\?|openQQCommunity\(/,'F26 不保留 QQ 社区链接或处理器');
assert.match(html, /am start -a android\.intent\.action\.VIEW/,'F26 外链通过 Android VIEW intent 打开');
assert.doesNotMatch(aboutPage, /onclick="[^"]*(?:openDonate|openDonorList|saveDonateImages)|id="(?:donateViewer|donateImg[01]|donateSaveBtn|avatarXj1)"|author-avatar|小玖|Telegram|\bTG\b|捐赠/, 'F26–F29 关于页不得恢复个人署名、捐赠、Telegram 等已移除内容');

assert.doesNotMatch(html, /wkSplash|wk-splash__|const\s+AUDIO_SRC\s*=\s*["']data:audio\/wav;base64|const\s+TOTAL_MS\s*=\s*5000|const\s+FILL_MS\s*=\s*3800|欢迎使用HyperOS动态温控|点击任意位置开始/, 'F01 不得保留旧 WK 欢迎层、内嵌启动音或定时回调');
assert.match(html, /audio\/wake-e\.mp3/, 'F01 正式欢迎层接入已选 E 启动音');
assert.doesNotMatch(html, /safeInit\(['"]initFeedbackGate['"]\s*,/, 'F24 首次启动不得初始化强制反馈确认');
const firstNoticeDeclarations = html.match(/\bfunction\s+initFirstNotice\s*\(\s*\)/g) || [];
assert.equal(firstNoticeDeclarations.length, 1, 'F24 遗留提示门只能保留一个函数定义');
assert.doesNotMatch(html.replace(/\bfunction\s+initFirstNotice\s*\(\s*\)/, ''), /\binitFirstNotice\s*\(/, 'F24 遗留提示门不得存在调用站点');
console.log('真实模式接线与旧路径隔离静态检查通过：电池/档案/三倍速/诊断/卸载/关于外链均接入真实桥');
