import {readFileSync, writeFileSync, mkdtempSync, unlinkSync, rmdirSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {tmpdir} from 'node:os';
import assert from 'node:assert/strict';
const html = readFileSync(new URL('../module/assets/ui/index.html',import.meta.url),'utf8');
for(const [,script] of html.matchAll(/<script>([\s\S]*?)<\/script>/g)) new Function(script);
function part(start,end){
  const a=html.indexOf(start), b=html.indexOf(end,a);
  assert(a>=0 && b>a,start);
  return html.slice(a,b);
}
const css=['cell/panel.css','shell.css'].map(file=>readFileSync(new URL('../module/assets/ui/'+file,import.meta.url),'utf8')).join('\n');
const cellHomeCss=readFileSync(new URL('../module/assets/ui/cell/home.css',import.meta.url),'utf8');
assert.match(css,/#page-console\.active\s*\{[^}]*position:\s*relative;[^}]*isolation:\s*isolate/s,'主页页面建立独立的局部层叠上下文');
assert.match(css,/#page-console::before\s*\{\s*z-index:\s*0\s*\}/,'主页网格背景伪元素位于0层');
assert.match(css,/#homeCell\s*\{[^}]*position:\s*relative;[^}]*z-index:\s*1/s,'主页电芯容器显式叠于网格之上');
assert.match(cellHomeCss,/:root\s*\{[^}]*background:\s*transparent;[^}]*\}/s,'电芯子页浅色根背景透明');
assert.match(cellHomeCss,/html,body\s*\{\s*margin:0;\s*background:transparent\s*\}/,'电芯子页html/body均透明以显示父页渐变');
const darkRoot=cellHomeCss.indexOf(':root { background:transparent }');
assert(darkRoot>0,'暗色模式下电芯子页根背景也覆盖为透明');
for(const event of ['touchstart','touchmove','touchend','touchcancel']){
  assert.equal(html.split(`document.addEventListener('${event}', onSwipe`).length,2,event);
}
assert(!html.includes("safeInit('initFirstNotice'"));
const source=part("const MODDIR=", "safeInit('initVersion', initVersion);").replace("exec('id -u',20000)","exec('模拟权限',20)");
const page=`<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
${part('<style>','</style>')}\n${css}</style><body>
${part('<div class="page active"','</nav>')}</nav>${part('<div class="snackbar"','<div class="notice-mask"')}<script>
const fixtureErrors=[];
window.addEventListener('error',e=>fixtureErrors.push(e.message));
window.addEventListener('unhandledrejection',e=>fixtureErrors.push(String(e.reason)));
${readFileSync(new URL('./bridge.mock.js',import.meta.url),'utf8')}
const mock=installMockBridge(window);
${source}
${part("document.addEventListener('touchstart', onSwipeStart",'</script>')}
const find=s=>document.querySelector(s), wait=()=>new Promise(resolve=>setTimeout(resolve,520));
function check(ok,label){if(!ok) throw Error(label)}
async function until(test,label){
  const end=performance.now()+2000;
  while(!test()){
    check(performance.now()<end,'等待超时：'+label);
    await new Promise(resolve=>setTimeout(resolve,20));
  }
}
function swipe(node,end='touchend'){
  for(const type of ['touchstart','touchmove',end]){
    const e=new Event(type,{bubbles:true,cancelable:true});
    e.touches=[{clientX:type==='touchstart'?240:30,clientY:50}];
    node.dispatchEvent(e);
  }
}
function visibleClick(node,label){
  check(!!node,label+'入口存在');
  node.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
  const r=node.getBoundingClientRect(),hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
  check(r.width>0&&r.height>0&&r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight,label+'入口完整可见');
  check(!node.disabled&&!node.closest('[inert]')&&!!hit&&node.contains(hit),label+'入口可点击且未被遮挡');
  node.focus({preventScroll:true});node.click();
}
function escape(){document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}))}
async function settledHistory(depth){await until(()=>uiLayerStack.length===depth&&(history.state?.xjLayer||0)===depth,'层级history归位 '+depth)}
async function run(){
  settingsLoaded=false;
  const blockedBeforeConfig=mock.calls.length;
  check(!(await ensureRoot())&&mock.calls.length===blockedBeforeConfig,'配置缺失时拦截Root控制');
  settingsLoaded=true;
  for(const name of ['noRoot','normal','timeout','late']){
    mock.next(name,40);
    const before=mock.calls.length;
    check(!(await Promise.all([ensureRoot(),ensureRoot()])).some(Boolean) && mock.calls.length===before+1,'权限去重');
    const dialog=find('.task-modal');
    check(dialog.textContent.includes(['timeout','late'].includes(name)?'超时':'不可用'),'授权提示');
    dialog.querySelector('button').click();
  }
  mock.next('rootUid'); check(await ensureRoot(),'授权恢复');
  await wait(); check(mock.calls[3].status==='expired' && !find('.task-modal'),'迟到回调');
  const confirm=btConfirm('模拟','确认'); find('.task-modal button').click(); check(!await confirm,'取消');
  const progress=_mkProgress('模拟任务'); progress.setStep('保存',35);
  let count=0;
  const action=_modalBtn(progress,'模拟保存',true,async()=>{
    count++; const result=await exec('模拟保存',100);
    progress.addLog(result.stderr || '成功'); progress.finish(!result.errno);
    toast(result.stderr || '成功',progress.dataset.state);
  });
  mock.next('writeFailure'); action.click(); action.click(); check(action.disabled,'忙时禁用');
  await wait(); check(count===1 && !action.disabled && progress.getPct()===35 && progress.__out.textContent==='写入失败' && find('#snackbar').dataset.state==='error','失败恢复');
  mock.next('normal'); action.click(); await wait();
  check(count===2 && progress.getPct()===100 && find('#snackbar').dataset.state==='success','重试'); progress.remove();
  settings={...DEF_SETTINGS,power_on:true,default_mode:'level_3',charge_level:'level_4',sleep_level:'level_5',game_apps:'com.fixture.game'};
  settingsLoaded=true;gameApps=['com.fixture.game'];cellConfig={...settings};
  for(const id of ['enabled','charge_mode','game_mode','power_on'])document.getElementById(id).checked=settings[id];
  resetDefaultModeDraft();updateSceneModeControls();updatePowerControls();refreshBattery();
  const tabs=document.querySelectorAll('.tab');
  check(tabs.length===3&&[...tabs].map(e=>e.dataset.page).join('|')==='console|scene|about','三页顺序');
  const active=i=>find('.tab[aria-current=page]')===tabs[i] && getActivePageIdx()===i;
  tabs[1].click(); tabs[0].click(); await wait(); check(active(0),'快速切换');
  swipe(find('.page.active'),'touchcancel'); await wait(); check(active(0),'取消');
  swipe(find('.page.active')); await wait(); check(active(1),'滑动切页');
  const input=document.createElement('input'); find('.page.active').append(input);
  swipe(input); await wait(); check(active(1),'表单隔离');input.remove();
  document.body.style.minHeight='200vh';scrollTo(0,100);
  tabs[2].click(); await wait(); check(active(2) && scrollY===0,'关于');
  tabs[1].click(); await wait(); check(active(1) && scrollY===100,'滚动恢复 '+scrollY);
  const cases=[
    ['sceneThermalEntry','温控设置','#thermalDetailContent'],
    ['sceneChargeEntry','充电场景','#expand-charge .expand-inner'],
    ['scenePowerEntry','充电功率','#expand-power .expand-inner'],
    ['sceneGameEntry','游戏场景','#expand-game .expand-inner'],
    ['sceneBypassEntry','旁路充电','#expand-bypass .expand-inner'],
    ['sceneBatteryEntry','电池管理','#expand-battery .expand-inner'],
    ['sceneProfileEntry','机型档案','#profileDetailContent'],
    ['sceneToolsEntry','高级工具','#toolsDetailContent']
  ];
  const entries=[...document.querySelectorAll('.scene-entry')];
  check(entries.length===8&&entries.every((e,i)=>e.id===cases[i][0]),'八张真实可见场景卡及顺序');
  const bridgeBefore=mock.calls.length;
  for(const [id,title,selector] of cases){
    const entry=find('#'+id),content=find(selector),host=content.parentElement;
    const field=document.createElement('input');content.append(field);field.value='模拟输入';
    for(let i=0;i<3;i++){
      visibleClick(entry,title);entry.click();tabs[0].click();
      check(modalLockCount===1&&find('.tabbar').inert&&find('#xjSheetBody').contains(content)&&find('#xjSheetTitle').textContent===title,'详情隔离 '+title);
      const box=find('#xjSheetBox').getBoundingClientRect();
      check(box.width>0&&box.left>=0&&box.right<=innerWidth&&box.top===0&&box.height===innerHeight&&box.bottom<=innerHeight,'全屏详情边界 '+title);
      check(history.state?.xjLayer===1,'详情history层级 '+title);
      if(i===0)visibleClick(find('#xjSheetBox header button'),'详情返回');
      if(i===1)find('#xjSheet').click();
      if(i===2)escape();
      await settledHistory(0);
      check(field.value==='模拟输入'&&host.contains(field)&&!modalLockCount&&host.contains(content)&&!find('.tabbar').inert,'关闭还原 '+title);
      check(document.activeElement===entry,'详情关闭焦点归原卡 '+title);
    }
    field.remove();
  }
  visibleClick(find('#sceneChargeEntry'),'嵌套充电入口');
  const parentContent=find('#xjSheetBody').firstElementChild;
  const parentScroll=find('#xjSheetBody').scrollTop;
  for(const exit of ['button','escape','history']){
    visibleClick(find('#chargeOnLevelButton'),'亮屏独立选择层');
    check(find('#xjNestedSheet')?.getAttribute('role')==='dialog'&&find('#xjNestedSheetTitle').textContent==='亮屏档位','嵌套真实dialog及标题');
    check(modalLockCount===2&&find('#xjSheet').inert&&history.state?.xjLayer===2,'嵌套持锁、父层隔离及history');
    swipe(find('#xjNestedSheet'));check(active(1),'嵌套手势不切页');
    closeSheet();check(find('#xjNestedSheet')&&find('#xjSheetBody').contains(parentContent),'父层不能越过嵌套关闭');
    if(exit==='button')visibleClick(find('#xjNestedSheet button[aria-label="关闭弹层"]'),'关闭弹层');
    if(exit==='escape')escape();
    if(exit==='history')history.back();
    await until(()=>!find('#xjNestedSheet'),'只关闭顶层 '+exit);await settledHistory(1);
    check(modalLockCount===1&&!find('#xjSheet').inert&&find('.tabbar').inert&&find('#xjSheetBody').contains(parentContent),'嵌套关闭保留父详情 '+exit);
    check(find('#xjSheetBody').scrollTop===parentScroll&&document.activeElement===find('#chargeOnLevelButton'),'嵌套返回保留父滚动和焦点 '+exit);
  }
  const ctx=_sheetCtx;ctx.busy=true;setUiLayerBusy(ctx.layer,true);
  const savingBack=find('#xjSheetBox header button');
  check(savingBack.getBoundingClientRect().width>0&&savingBack.disabled,'保存中返回按钮保持可见且禁用');
  savingBack.click();escape();history.back();
  await new Promise(resolve=>setTimeout(resolve,40));
  check(_sheetCtx===ctx&&find('#xjSheet').style.display!=='none'&&modalLockCount===1&&history.state?.xjLayer===1,'保存中按钮ESC及系统返回都不得离开');
  ctx.busy=false;setUiLayerBusy(ctx.layer,false);escape();await settledHistory(0);
  check(!modalLockCount&&!find('.tabbar').inert,'保存结束后可正常返回');
  check(mock.calls.slice(bridgeBefore).every(c=>String(c.command).includes('/scripts/battery/battery_status.sh')),'八卡及嵌套导航仅电池详情刷新 battery_status.sh，不额外调用其它设备桥');
  scrollTo(0,100);tabs[2].click();await wait();
  check(getComputedStyle(find('#page-about')).animationName==='none','切页结束后关于页不再重放通用淡入动画');
  for(const [entryId,title,contentId] of [['aboutDiagnoseEntry','诊断','aboutDiagnosticsContent'],['aboutMaintenanceEntry','模块维护','aboutMaintenanceContent']]){
    const entry=find('#'+entryId);visibleClick(entry,'关于 '+title);
    check(find('#xjSheetTitle').textContent===title&&find('#xjSheetBody').contains(find('#'+contentId)),'关于真实详情入口 '+title);
    check(find('#xjSheetBox header button').getAttribute('aria-label')==='返回关于','关于返回语义 '+title);
    check(window.__rezhaleBack()===true,'原生返回键关闭详情 '+title);
    await settledHistory(0);
    check(active(2)&&!modalLockCount&&document.activeElement===entry,'关于系统返回恢复 '+title);
    check(find('#'+contentId).parentElement===find('#aboutSheetsSource')&&find('#aboutSheetsSource').hidden&&!find('#'+contentId).getClientRects().length,'详情归位并隐藏 '+title);
  }
  tabs[1].click();await wait();check(active(1)&&scrollY===100,'背景误触');
  tabs[0].click();await wait();check(active(0),'切到主页');
  check(window.__rezhaleBack()===true,'原生返回键处理切页');
  await wait();check(active(1)&&scrollY===100,'原生返回键回到上一页场景');
  for(const tab of tabs){const b=tab.getBoundingClientRect();check(b.width>0&&b.left>=0&&b.right<=innerWidth&&b.bottom<=innerHeight,'导航边界')}
  check(fixtureErrors.length===0,'未捕获异常：'+fixtureErrors.join('|'));
  parent.document.body.dataset.result='通过 '+innerWidth+'×'+innerHeight+' 八卡详情24次、嵌套返回3种、关于2层、权限与任务反馈通过';
}
run().catch(e=>parent.document.body.dataset.result='失败 '+e.message);
</script>`;
const dir=mkdtempSync(tmpdir()+'/k5-nav-'), file=dir+'/test.html';
const src=page.replaceAll('&','&amp;').replaceAll('"','&quot;');
try{
  for(const size of ['360,640','430,932']){
    const [width,height]=size.split(',');
    writeFileSync(file,`<!doctype html><meta charset="utf-8"><iframe width="${width}" height="${height}" srcdoc="${src}"></iframe>`);
    const out=execFileSync('chromium',['--headless=new','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--window-size='+size,'--virtual-time-budget=20000','--dump-dom','file://'+file],{encoding:'utf8',stdio:['ignore','pipe','ignore'],timeout:30000});
    const result=out.match(/data-result="([^"]+)"/)?.[1];
    console.log(result); assert(result?.startsWith(`通过 ${width}×${height}`));
  }
} finally {unlinkSync(file);rmdirSync(dir)}
