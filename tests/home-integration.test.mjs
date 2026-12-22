import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile, realpath, mkdtemp, rm } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join, resolve, sep } from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { WebSocket } = require('undici');
const uiRoot = await realpath(new URL('../module/assets/ui/', import.meta.url));
const uiHtml = await readFile(new URL('../module/assets/ui/index.html', import.meta.url), 'utf8');
const PROFILE_RISK_TEXT = uiHtml.match(/const PROFILE_RISK_TEXT\s*=\s*'([^']+)'/)?.[1];
assert(PROFILE_RISK_TEXT, '从正式父页读取非空档案风险确认原文');
const fixtureViewRequests = [];
const moduleId = 'rezhaletoolbox', packageName = 'com.rezhale.toolbox', version = '4.0.0 r3';
const moddir = '/data/adb/modules/' + moduleId;
const diagArchive = moduleId + '_diag_fixture.tar.gz';
const diagPathPrefix = '/sdcard/Download/' + moduleId + '_diag_';
const moduleProp = `id=${moduleId}\nname=热炸了工具箱\nversion=${version}\nversionCode=523\n`;
assert(uiHtml.includes(`const MODDIR='${moddir}'`), '正式父页使用独立模块目录');
assert(uiHtml.includes(packageName), '正式父页 Root 授权提示指向新 Android 包名');
const initialSettings = {
  schema: 2, enabled: true, default_mode: 'level_3', charge_mode: true,
  charge_level: 'level_4', sleep_level: 'level_5', game_mode: true,
  game_level: 'unlimited', game_apps: '', game_fps: 0, game_bypass: false,
  time_start: 0, time_end: 0, time_level: 'level_1', bypass_temp_on: 0,
  bypass_temp_off: 0, bypass_level: 0, bypass_current: 500000,
  hyperos4: false, power_on: true, power_mode: 'p90', power_custom_w: 77,
  bypass_temp_on: 39, bypass_temp_off: 35, bypass_level: 72,
  bypass_current: 1234567, game_bypass: true,
  future_nested: {vendor: {flag: '保留我', values: [1, {deep: true}]}, nullable: null},
  future_scalar: '页外未知字段'
};

const mime = new Map([
  ['.html', 'text/html; charset=utf-8'], ['.js', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'], ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'], ['.png', 'image/png'], ['.jpg', 'image/jpeg'],
  ['.mp3', 'audio/mpeg'], ['.woff2', 'font/woff2'], ['.LICENSE', 'text/plain; charset=utf-8']
]);
const server = createServer(async (req, res) => {
  try {
    const host = req.headers.host || '';
    if (!/^(?:127\.0\.0\.1|\[::1\])(?::\d+)?$/.test(host)) {
      res.writeHead(403).end('loopback only');
      return;
    }
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405).end();
      return;
    }
    const pathname = decodeURIComponent(new URL(req.url, 'http://127.0.0.1').pathname);
    const relative = pathname === '/' ? 'index.html' : pathname.replace(/^\/+/, '');
    const filename = resolve(uiRoot, relative);
    if (filename !== uiRoot && !filename.startsWith(uiRoot + sep)) {
      res.writeHead(403).end('outside UI root');
      return;
    }
    const canonical = await realpath(filename);
    if (canonical !== uiRoot && !canonical.startsWith(uiRoot + sep)) {
      res.writeHead(403).end('outside UI root');
      return;
    }
    const fixtureView = relative === 'cell/view.js';
    if (fixtureView) fixtureViewRequests.push(pathname);
    const body = fixtureView ? Buffer.from(testView) : await readFile(canonical);
    const ext = canonical.match(/\.[^./]+$/)?.[0] || '';
    res.writeHead(200, {
      'Content-Type': mime.get(ext) || 'application/octet-stream',
      'Content-Length': body.length,
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff'
    });
    res.end(req.method === 'HEAD' ? undefined : body);
  } catch (error) {
    res.writeHead(error?.code === 'ENOENT' ? 404 : 400).end('not found');
  }
});
await new Promise((resolveListen, reject) => {
  server.once('error', reject);
  server.listen(0, '127.0.0.1', resolveListen);
});
const origin = `http://127.0.0.1:${server.address().port}`;
const profile = await mkdtemp(join(tmpdir(), 'k5-home-integration-'));
let browser;
let socket;
const pending = new Map();
const browserErrors = [];
const blockedExternalRequests = [];
let sequence = 0;

let command = (method, params = {}) => {
  return new Promise((resolveCommand, reject) => {
    const id = ++sequence;
    pending.set(id, { resolve: resolveCommand, reject });
    socket.send(JSON.stringify({ id, method, params }));
  });
};
async function evaluate(expression) {
  const result = await command('Runtime.evaluate', {
    expression, awaitPromise: true, returnByValue: true, userGesture: true
  });
  if (result.exceptionDetails) {
    throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  }
  return result.result.value;
}
async function waitFor(expression, label, timeout = 15000) {
  const deadline=Date.now()+timeout;
  let error=null;
  while(Date.now()<deadline){
    const remaining=Math.max(200,deadline-Date.now());
    const source = `(async()=>{const end=Date.now()+${remaining};while(Date.now()<end){try{if(${expression})return true}catch{}await new Promise(r=>setTimeout(r,40))}throw new Error(${JSON.stringify('等待超时：' + label)})})()`;
    try {
      assert.equal(await evaluate(source), true, label);
      return;
    } catch (caught) {
      error=caught;
      const message=String(caught?.message||'')+' '+String(caught?.code||'');
      if(/Inspected target navigated or closed|Execution context was destroyed|Cannot find context|Target closed|Session closed/i.test(message)){
        await new Promise(resolve=>setTimeout(resolve,100));
        continue;
      }
      break;
    }
  }
  let diagnostics = {};
  try {
      diagnostics = await evaluate(`(()=>{const f=document.getElementById('homeCell');const d=f?.contentDocument;return {ready:document.readyState,url:location.href,model:document.getElementById('devModel')?.textContent,os:document.getElementById('devOS')?.textContent,temp:document.getElementById('sTemp')?.textContent,frameUrl:f?.contentWindow?.location.href,engine:d?.getElementById('stage')?.dataset.engine,loaded:window.settingsLoaded,active:document.getElementById('page-console')?.className,scene:document.getElementById('page-scene')?.className,about:document.getElementById('page-about')?.className,sheet:document.getElementById('xjSheet')?.style.display,sheetTitle:document.getElementById('xjSheetTitle')?.textContent,nested:!!document.getElementById('xjNestedSheet'),sheetCtx:!!window._sheetCtx,locks:typeof modalLockCount==='number'?modalLockCount:null,layerDepth:typeof uiLayerStack!=='undefined'?uiLayerStack.length:null,thermal:window.getCellSnapshot?.().thermal,defaultMode:window.settings?.default_mode,h4Checked:document.getElementById('hyperos4')?.checked,h4Disabled:document.getElementById('hyperos4')?.disabled,h4Avail:typeof hyperOS4Availability!=='undefined'?hyperOS4Availability:null,powerEntryDisabled:document.getElementById('scenePowerEntry')?.disabled,chargeEntryDisabled:document.getElementById('sceneChargeEntry')?.disabled,childPowerDisabled:document.getElementById('homeCell')?.contentDocument?.querySelector('[data-key="power"]')?.disabled,childChargeDisabled:document.getElementById('homeCell')?.contentDocument?.querySelector('[data-key="charge"]')?.disabled,childThermalDisabled:document.getElementById('homeCell')?.contentDocument?.querySelector('[data-key="thermal"]')?.disabled,snapshotMtk:window.getCellSnapshot?.().mtk,snapshotPowerUnsupported:window.getCellSnapshot?.().powerUnsupported,fixtureMtk:window.__fixture?.mtkFix,fixtureNative:window.__fixture?.nativeUnsupported,battery:window.__fixture?.batteryState,btFvChecked:document.getElementById('bt_fv')?.checked,btFvDisabled:document.getElementById('bt_fv')?.disabled,panelHidden:document.getElementById('homeCell')?.contentDocument?.getElementById('panel')?.hidden,panelText:document.getElementById('homeCell')?.contentDocument?.getElementById('panel')?.textContent,toast:document.getElementById('toast')?.textContent,apply:window.__fixture?.applyCalls,load:d?.getElementById('load')?.textContent,fallback:d?.getElementById('fallback-reason')?.textContent,calls:window.__fixture?.calls,errors:[]}})()`);
  } catch {}
  if(!error) error=new Error('等待超时：'+label);
  error.message += '\n诊断：' + JSON.stringify({ ...diagnostics, browserErrors });
  throw error;
}

async function splashButton(selector, label) {
  await waitFor(`document.readyState==='complete'&&document.querySelector(${JSON.stringify(selector)})`, label+' 欢迎层入口初始化');
  const point = await evaluate(`(()=>{
    const e=document.querySelector(${JSON.stringify(selector)}),r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
    return {x,y,enabled:!e.disabled,visible:r.width>0&&r.height>0&&r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight,hit:e.contains(document.elementFromPoint(x,y)),name:e.getAttribute('aria-label')||e.textContent.trim()};
  })()`);
  assert.equal(point.enabled,true,label+' 按钮已启用');
  assert.equal(point.visible,true,label+' 按钮完整位于视口');
  assert.equal(point.hit,true,label+' 按钮中心未被遮挡');
  return point;
}
async function clickSplash(selector, label, times=1) {
  const point=await splashButton(selector,label);
  await evaluate(`__fixture.armWakeCloseWatch()`);
  for(let i=0;i<times;i++){  
    await command('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});
    await command('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});
  }
}
async function clickVisibleText(selector, text, label) {
  const matches = await evaluate(`(()=>[...document.querySelectorAll(${JSON.stringify(selector)})].filter(e=>e.textContent.trim()===${JSON.stringify(text)}||e.querySelector(':scope>span')?.textContent.trim()===${JSON.stringify(text)}).map(e=>{const r=e.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2,visible:r.width>0&&r.height>0&&r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight,enabled:!e.disabled,hit:!!document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)&&e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))}}))()`);
  const point=matches.find(item=>item.visible);
  assert(point,label+' 可见按钮存在：'+text);
  assert.equal(point.enabled,true,label+' 按钮已启用：'+text);
  assert.equal(point.hit,true,label+' 按钮中心未被遮挡：'+text);
  await command('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});
  await command('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});
}
async function clickVisibleControl(text,label) {
  const point=await evaluate(`(()=>{const candidates=[...document.querySelectorAll('button,[role="button"],[onclick],.pref')].filter(e=>e.textContent.includes(${JSON.stringify(text)})).map(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return {e,area:r.width*r.height,exact:e.querySelector('.pref-title')?.textContent.trim()===${JSON.stringify(text)}||e.textContent.trim()===${JSON.stringify(text)},layout:s.display!=='none'&&s.visibility!=='hidden'&&Number(s.opacity)!==0&&r.width>0&&r.height>0,enabled:!e.disabled&&!e.closest('[inert]')}}).filter(item=>item.layout&&item.enabled).sort((a,b)=>Number(b.exact)-Number(a.exact)||a.area-b.area);
    for(const {e} of candidates){e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,hit=document.elementFromPoint(x,y);if(r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight&&hit&&e.contains(hit))return {x,y};}
    return null})()`);
  assert(point,label+' 真实可见入口存在并可点击：'+text);
  await command('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});
  await command('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});
}
async function assertHitArea(selector,label,width,height) {
  const result=await evaluate(`(()=>{
    const e=document.querySelector(${JSON.stringify(selector)});
    if(!e)return null;
    e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
    const r=e.getBoundingClientRect(),points=[[r.width/2,r.height/2],[r.width/2,2],[r.width/2,r.height-2],[2,r.height/2],[r.width-2,r.height/2]];
    return {width:r.width,height:r.height,visible:r.width>0&&r.height>0&&r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight,
      enabled:!e.disabled&&!e.closest('[inert]'),points:points.map(([x,y])=>{const hit=document.elementFromPoint(r.left+x,r.top+y);return !!hit&&e.contains(hit)})};
  })()`);
  assert(result,label+' 控件在视口内');
  assert(result.visible,label+' 控件完整可见');
  assert(result.enabled,label+' 控件可操作');
  assert(result.width>=width&&result.height>=height,label+' CSS hitbox 至少 '+width+'×'+height+'：'+JSON.stringify(result));
  assert.equal(result.points.length,5,label+' 中心与四边中点均有命中采样');
  assert(result.points.every(Boolean),label+' 中心与四边中点命中实际按钮且未被遮挡');
}
async function splashReady(label) {
  await waitFor(`document.querySelector('#wake')?.localName==='dialog'&&document.querySelector('#wake').open&&document.querySelector('#vessel')?.getAttribute('aria-valuenow')==='100'&&document.querySelector('#start')?.disabled===false`, label+' 欢迎层就绪');
  const progress=await evaluate(`__fixture.startupProgress`);
  assert(progress.length>1,label+' 启动进度有实际更新');
  assert.equal(progress.at(-1),100,label+' 启动进度到达100%');
  assert(progress.every((value,index)=>Number.isFinite(value)&&value>=0&&value<=100&&(index===0||value>=progress[index-1])),label+' 启动进度单调递增');
  assert.equal(await evaluate(`document.querySelector('#wake-brand').textContent.trim()`),'热炸了工具箱',label+' 品牌文案');
  assert.equal(await evaluate(`document.querySelector('#wake-version').textContent.trim()`),version,label+' 当前定版文案');
  const wakeNote=await evaluate(`document.querySelector('#wake-note')?.textContent||''`);
  assert(wakeNote.includes('拖动电芯听水声，')&&wakeNote.includes('双指缩放听音调变化'),label+' 欢迎层按R0说明电芯拖动水声与双指缩放音调');
  assert.equal(await evaluate(`document.querySelector('#phase').textContent.trim()`),'加载完成',label+' 就绪状态文案');
  assert.equal(await evaluate(`document.querySelector('#percent').textContent.trim()`),'100',label+' 进度数字');
  assert.match(await evaluate(`document.querySelector('.wake-reading').textContent.replace(/\\s/g,'')`),/100%/,label+' 进度文字含百分号');
  assert.equal(await evaluate(`document.querySelector('.sound-toggle[aria-pressed]')!==null`),true,label+' 静音按钮有可访问按压状态');
  assert.equal(await evaluate(`document.querySelector('#start').textContent.trim()`),'点击开始',label+' 可见开始文案');
  assert.equal(await evaluate(`document.querySelector('#skip').textContent.trim()`),'跳过',label+' 可见跳过文案');
}
async function startSplash(label) {
  await splashReady(label);
  const before=await evaluate(`({
    closes:__fixture.wakeClosingEvents.length,
    progress:__fixture.startupProgress.length,
    events:__fixture.startupEvents.length,
    percent:document.querySelector('#percent').textContent.trim(),
    phase:document.querySelector('#phase').textContent.trim(),
    plays:__fixture.mediaEvents.filter(e=>e.kind==='play').length
  })`);
  assert.equal(before.percent,'100',label+' 点击开始前进度仍为100%');
  assert.equal(before.phase,'加载完成',label+' 点击开始前阶段为加载完成');
  await evaluate(`__fixture.armHomeEntryWatch()`);
  await clickSplash('#start',label+' 快速连点开始',2);
  await waitFor(`(()=>{const e=document.querySelector('#wake');return (!e||(!e.open&&getComputedStyle(e).visibility==='hidden'))&&document.getElementById('page-console')?.classList.contains('active')})()`,label+' 开始后关闭欢迎层并进入主页');
  await waitFor(`__fixture.wakeClosingEvents.length>${before.closes}`,label+' 启动入口完成状态切换');
  assert.equal(await evaluate(`__fixture.wakeClosingEvents.length-${before.closes}`),1,label+' 开始连点只完成一次转场');
  const entered=await evaluate(`({events:__fixture.startupEvents.slice(${before.events}),progress:__fixture.startupProgress.slice(${before.progress}),home:__fixture.homeEntryCalls,plays:__fixture.mediaEvents.filter(e=>e.kind==='play').length})`);
  const removed=entered.events.findIndex(event=>event.kind==='wake-removed');
  assert.equal(entered.events.some(event=>(event.kind==='progress'&&event.value===60)||(event.kind==='percent'&&event.value==='60')||(event.kind==='phase'&&event.value==='模拟电量')),false,label+' 开始不再写入模拟电量60阶段');
  assert(removed>=0,label+' MutationObserver 记录欢迎层移除');
  assert.equal(await evaluate(`getWelcomePreviewState().percent`),null,label+' 开始不设置模拟电量预览');
  assert.deepEqual(entered.home,['console'],label+' 欢迎层只调用一次进入主页');
  assert.equal(entered.plays-before.plays,1,label+' 点击开始只新增一次声音播放');
  await evaluate(`__fixture.disarmHomeEntryWatch()`);
}
async function skipSplash(label) {
  await waitFor(`document.querySelector('#wake')?.open===true&&document.querySelector('#skip')`,label+' 欢迎层可跳过');
  await waitFor(`document.querySelector('#wake')?.open===true&&document.querySelector('#vessel')?.getAttribute('aria-valuenow')==='100'&&document.getElementById('start')?.disabled===false`,label+' 欢迎层加载完成可跳过');
  const before=await evaluate(`({
    closes:__fixture.wakeClosingEvents.length,
    events:__fixture.startupEvents.length,
    plays:__fixture.mediaEvents.filter(e=>e.kind==='play').length,
    settings:__fixture.settings,storage:{...localStorage}
  })`);
  await waitFor(`typeof window.switchPage==='function'`,label+' 主页导航处理已初始化');
  await evaluate(`__fixture.armHomeEntryWatch()`);
  await clickSplash('#skip',label+' 跳过',1);
  await waitFor(`(()=>{const e=document.querySelector('#wake');return (!e||(!e.open&&getComputedStyle(e).visibility==='hidden'))&&document.getElementById('page-console')?.classList.contains('active')})()`,label+' 跳过后关闭欢迎层并进入主页');
  assert.equal(await evaluate(`__fixture.wakeClosingEvents.length-${before.closes}`),1,label+' 跳过连点只关闭欢迎层一次');
  assert.equal(await evaluate(`__fixture.mediaEvents.filter(e=>e.kind==='play').length`),before.plays,label+' 跳过静音，不播放启动音');
  const skipped=await evaluate(`({events:__fixture.startupEvents.slice(${before.events}),home:__fixture.homeEntryCalls,preview:getWelcomePreviewState(),snapshot:getCellSnapshot()})`);
  assert.equal(skipped.events.some(event=>(event.kind==='progress'&&event.value===60)||(event.kind==='percent'&&event.value==='60')||(event.kind==='phase'&&event.value==='模拟电量')),false,label+' 跳过不经过60%模拟电量阶段');
  assert.equal(skipped.preview.percent,null,label+' 跳过不设置主页欢迎电量预览');
  assert.notEqual(skipped.snapshot.percentSource,'welcome-preview',label+' 跳过后主页snapshot不标记欢迎模拟来源');
  assert.equal(skipped.snapshot.percentSimulated,false,label+' 跳过不设置模拟电量标志');
  assert.deepEqual(await evaluate(`({settings:__fixture.settings,storage:{...localStorage}})`),{settings:before.settings,storage:before.storage},label+' 跳过不写配置或本地存储');
  await waitFor(`document.getElementById('homeCell')?.contentDocument?.getElementById('stage')?.dataset.testView==='fixture-view-no-webgl'`,label+' 跳过后真实app与明确视角夹具就绪');
  assert.equal(await evaluate(`document.getElementById('homeCell').contentDocument.getElementById('battery-canvas').getAttribute('aria-label').includes('模拟电量')`),false,label+' 跳过后子页不显示欢迎模拟电量');
  assert.deepEqual(skipped.home,['console'],label+' 跳过只调用一次进入主页');
  await evaluate(`__fixture.disarmHomeEntryWatch()`);
}

const testView = `export function mountView(stage,state,skin,onLoss,onMotion) {
  if(!stage||!state||typeof state!=='object'||typeof skin!=='string'||typeof onLoss!=='function'||typeof onMotion!=='function')throw Error('fixture-view-no-webgl: mountView契约错误');
  stage.dataset.testView = 'fixture-view-no-webgl';
  stage.dataset.testViewContract = 'stage,state,skin,onLoss,onMotion';
  let current='front',focused=false,saved='front';
  function layout(){
    const width=stage.clientWidth,height=stage.clientHeight;if(!width||!height)return;
    const base=Math.min(width*.552/2.68,(height-22)/4.58),pinOffset=Math.min(1.19*base,height*.31);
    stage.style.setProperty('--pin-top',(height/2-pinOffset)+'px');
    stage.style.setProperty('--pin-bottom',(height/2+pinOffset)+'px');
    stage.style.setProperty('--floor',Math.min(height-7,height/2+base*2.32)+'px');
    stage.style.setProperty('--cell-width',(base*2.68)+'px');
  }
  new ResizeObserver(layout).observe(stage);layout();
  return {
    async show(name){current=name},rotate(){},async reset(){current='front';focused=false},
    async focus(){saved=current;focused=true},async restore(){current=saved;focused=false},
    theme(){},refresh(){},visible(){},
    isAtView(name){return !focused&&current===name},isAtFront(){return !focused&&current==='front'}
  };
}`;

const injection = `(() => {
  const mediaEvents = [];
  let mediaRejectNext=false;
  const externalOpens = [];
  const hyperosStorageWrites=[];
  const nativeStorageSetItem=Storage.prototype.setItem;
  let blockedStoragePrefix='';
  Storage.prototype.setItem=function(key,value){
    if(String(key)==='ht_hyperos4_sim')hyperosStorageWrites.push(String(value));
    if(blockedStoragePrefix&&String(key).startsWith(blockedStoragePrefix)){
      blockedStoragePrefix='';
      throw new DOMException('模拟本地存储失败','QuotaExceededError');
    }
    return nativeStorageSetItem.call(this,key,value);
  };
  window.open = url => { externalOpens.push(String(url)); return {closed:true}; };
  const fixtureIntervals = new Map();
  const nativeSetInterval = window.setInterval.bind(window);
  const nativeClearInterval = window.clearInterval.bind(window);
  let intervalSequence = 0;
  window.setInterval = (callback, delay, ...args) => {
    if (delay !== 1000 && delay !== 3000) return nativeSetInterval(callback, delay, ...args);
    const id = --intervalSequence;
    fixtureIntervals.set(id, {callback, args, delay});
    return id;
  };
  window.clearInterval = id => {
    if (fixtureIntervals.delete(id)) return;
    nativeClearInterval(id);
  };
  const startupProgress = [];
  const startupEvents = [];
  const wakeClosingEvents = [];
  const homeEntryCalls = [];
  let homeEntryOriginal = null;
  let wakeWasOpen = false;
  const wakeObserver=new MutationObserver(records => records.forEach(record => {
    if (record.type === 'attributes' && record.target.id === 'vessel' && record.attributeName === 'aria-valuenow') {
      const value=Number(record.target.getAttribute('aria-valuenow'));
      startupProgress.push(value);
      startupEvents.push({kind:'progress',value});
    }
    if (record.type === 'childList' && record.target.id === 'percent') startupEvents.push({kind:'percent',value:record.target.textContent.trim()});
    if (record.type === 'childList' && record.target.id === 'phase') startupEvents.push({kind:'phase',value:record.target.textContent.trim()});
    if(record.type==='attributes'&&record.target.id==='wake'&&record.attributeName==='open'&&record.oldValue!==null&&!record.target.hasAttribute('open')){
      wakeClosingEvents.push('closed');wakeWasOpen=false;
    }
    if(record.type==='childList')for(const node of record.removedNodes)if(node.id==='wake'){
      startupEvents.push({kind:'wake-removed'});
      if(wakeWasOpen){wakeClosingEvents.push('removed');wakeWasOpen=false;}
    }
  }));
  wakeObserver.observe(document, {subtree:true, childList:true, attributes:true, attributeOldValue:true, attributeFilter:['aria-valuenow','open']});
  HTMLMediaElement.prototype.play = function() {
    mediaEvents.push({kind:'play',src:this.currentSrc||this.src});
    if(mediaRejectNext){mediaRejectNext=false;return Promise.reject(new Error('模拟启动音解码失败'));}
    return Promise.resolve();
  };
  HTMLMediaElement.prototype.pause = function() { mediaEvents.push({kind:'pause',src:this.currentSrc||this.src}); };
  const initial = ${JSON.stringify(initialSettings)};
  const calls = [];
  const files = new Map(JSON.parse(localStorage.getItem('__home_integration_files')||'[]'));
  const taskEvents = [];
  let batteryDiagnosisOutcome='success';
  let moduleDiagnosisOutcome='success';
  let moduleUninstallOutcome='success';
  const initialRuntime = {market_name:'联测模型 XJ-31',model:'fixture-model',os_version:'2.0.31.0'};
  let status = {temp:369,mode:'level_3',status:'Charging',voltage:4000000,current:-3000000,capacity:73,bypass:'0',guard:'0'}, invalidStatus = null;
  const storageGet = key => { try { return localStorage.getItem(key); } catch { return null; } };
  const storageSet = (key,value) => { try { localStorage.setItem(key,value); } catch {} };
  let runtime = JSON.parse(storageGet('__home_runtime')||'null')||initialRuntime;
  let loadGate = null;
  let statusGate = null;
  let settings = JSON.parse(storageGet('__home_integration_settings') || 'null') || initial;
  let failNextWrite = false, writeGate = null;
  let failNextBypassWrite = false;
  let bypassManual = '0';
  let nativeUnsupported = false;
  let mtkFix = false;
  let hyperosDetected = true;
  let hyperosScriptsAvailable = true;
  let hyperosCapabilityFails = false;
  const hyperosCapabilityChecks = [];
  const hyperosScriptCalls = [];
  let hyperosProps={support:'false',speed:'false'};
  let failHyperOSRun=false;
  const batteryFixture={dev_code:'fixture',dev_name:'联测电池',unlock:1,cloud:1,freepps:0,fv:1,pss:0,cycle_fake:'',cycle:'42'};
  let failNextBatteryCommand=false;
  let profileMarkerFail=false, profileWriteFail=false;
  let diagStarted=false, diagOut='', diagCode='';
  let uninstallOut='',uninstallResult='';
  const externalLaunches=[];
  const profileDefault='poll_interval=3\\nfg_scan_interval=10\\nrestart_cooldown=6\\nenable_guard=1\\ntemp_guard=600\\nlock_conf=1\\ncharge_node=\\n';
  files.set('/data/adb/modules/rezhaletoolbox/assets/profiles/default.conf',profileDefault);
  const persistFiles=()=>storageSet('__home_integration_files',JSON.stringify([...files]));
  const applyCalls = [];
  const matchPath = (command, token) => command.match(new RegExp(token + " '([^']+)'"))?.[1];
  function respond(command) {
    if(command.startsWith("if [ -f '")&&command.includes("/assets/hyperos/HyperOS-yes' ] && [ -f '")&&command.includes("/assets/hyperos/HyperOS-off' ]; then printf 'available'; else printf 'missing'; fi")){
      hyperosCapabilityChecks.push(command);
      if(hyperosCapabilityFails)return {errno:1,stdout:'',stderr:'模拟能力检查失败'};
      return hyperosScriptsAvailable?'available':'missing';
    }
    if(command.includes('/scripts/battery/battery_status.sh')){
      const b=batteryFixture,dev=nativeUnsupported?'unsupported':b.dev_code;
      const fields=['power_w=8.4','direct_control=1','node_ok='+(nativeUnsupported?'0':'1'),'dev_code='+dev,'dev_name='+b.dev_name,'unlock='+b.unlock,'cloud_guard='+b.cloud,'fv_guard='+b.fv,'pss_disable='+b.pss,'freepps='+b.freepps,'cycle='+b.cycle,'cycle_fake='+b.cycle_fake,'health=Good','charge_full_mah=5000','charge_design_mah=5200','freepps_runtime=unavailable'];
      if(b.cycle_real!=null&&command.includes('cycle_real='))fields.push('cycle_real='+b.cycle_real);
      return fields.join('\\n')+'\\n';
    }
    if(command.includes('/scripts/battery/battery_unlock.sh')){
      if(failNextBatteryCommand){failNextBatteryCommand=false;return {errno:1,stdout:'',stderr:'电池命令失败'};}
      const arg=(command.split("battery_unlock.sh' ")[1]||'').split(' 2>/dev/null')[0].trim();
      if(arg==='on')batteryFixture.unlock=1;
      else if(arg==='off')batteryFixture.unlock=0;
      else if(arg==='fv on')batteryFixture.fv=1;
      else if(arg==='fv off')batteryFixture.fv=0;
      else if(arg==='pssguard on')batteryFixture.pss=1;
      else if(arg==='pssguard off')batteryFixture.pss=0;
      else if(arg.startsWith('cycle clear'))batteryFixture.cycle_fake='';
      else if(arg.startsWith('cycle '))batteryFixture.cycle_fake=arg.slice(6).trim();
      return {errno:0,stdout:'OK',stderr:''};
    }
    if(command.includes('/scripts/battery/battery_cloud.sh')){
      if(failNextBatteryCommand){failNextBatteryCommand=false;return {errno:1,stdout:'',stderr:'电池命令失败'};}
      const arg=(command.split("battery_cloud.sh' ")[1]||'').split(' 2>/dev/null')[0].trim();
      if(arg==='on')batteryFixture.cloud=1;
      else if(arg==='off')batteryFixture.cloud=0;
      return {errno:0,stdout:arg==='status'?'云控状态: 已读取':arg==='check'?'云控巡检: 完成':'OK',stderr:''};
    }
    if(command.includes('/scripts/battery/battery_freepps.sh')){
      const arg=(command.split("battery_freepps.sh' ")[1]||'').split(' 2>/dev/null')[0].trim();
      if(arg==='on')batteryFixture.freepps=1;
      else if(arg==='off'||arg==='restore')batteryFixture.freepps=0;
      else if(!['status','boot','ensure'].includes(arg))return {errno:9,stdout:'',stderr:'用法: freepps.sh status|on|off|boot|ensure|restore'};
      const enabled=batteryFixture.freepps===1;
      return {errno:0,stdout:arg==='status'?'总开关 : '+(enabled?'开启':'关闭')+' (settings freepps='+batteryFixture.freepps+'); 运行时 : '+(enabled?'锁定PPS支持':'已暂停')+' (free='+batteryFixture.freepps+')':'OK',stderr:''};
    }
    if(command.includes('/scripts/battery/battery_info.sh')){
      if(failNextBatteryCommand){failNextBatteryCommand=false;return {errno:1,stdout:'',stderr:'电池信息失败'};}
      return {errno:0,stdout:'[电池信息]\\n电池温度: 33.2℃\\n电量: 76%',stderr:''};
    }
    if(command.includes('/scripts/battery/battery_dtbo.sh')){
      if(failNextBatteryCommand){failNextBatteryCommand=false;return {errno:1,stdout:'',stderr:'DTBO 读取失败'};}
      return {errno:0,stdout:'DTBO 状态: 已读取',stderr:''};
    }
    if(command.includes('/assets/hyperos/HyperOS-yes')){
      hyperosScriptCalls.push(command);
      if(failHyperOSRun){failHyperOSRun=false;return {errno:0,stdout:'RC=1\\nP_SUP=false\\nP_SPD=false',stderr:''};}
      hyperosProps={support:'true',speed:'true'};
      return {errno:0,stdout:'RC=0\\nP_SUP=true\\nP_SPD=true',stderr:''};
    }
    if(command.includes('/assets/hyperos/HyperOS-off')){
      hyperosScriptCalls.push(command);
      hyperosProps={support:'false',speed:'false'};
      return {errno:0,stdout:'RC=0\\nP_SUP=false\\nP_SPD=false',stderr:''};
    }
    if(command.includes('diagnose_start.sh')){
      taskEvents.push({kind:'diagnose-start',command});
      diagStarted=true;
      if(moduleDiagnosisOutcome==='nonzero'){diagOut='=== 启动诊断 ===\\n失败输出\\n';diagCode='1';}
      else{diagOut='=== 启动诊断 ===\\n模拟采集日志\\n - 已保存: /sdcard/Download/rezhaletoolbox_diag_20261217_200000.tar.gz\\n';diagCode='0';}
      return '';
    }
    if(command.includes('rezhaletoolbox_diag.out')&&command.includes('tail -n 240'))return diagOut;
    if(command.includes('rezhaletoolbox_diag.code')&&command.startsWith('cat '))return diagCode;
    if(command.includes('rezhaletoolbox_diag.out')&&command.includes('__RUN__'))return diagStarted?'__RUN__':'';
    if(command.includes('diagnose.sh')&&!command.includes('diagnose_start.sh')){taskEvents.push({kind:'diagnose-direct',command});return '';}
    if(command.includes("nohup sh '")&&command.includes('/action.sh')){
      taskEvents.push({kind:'uninstall-start',command});
      uninstallOut=moduleUninstallOutcome==='failure'?'卸载开始\\n卸载清理失败\\n':'卸载开始\\n===== 卸载完成，Root 管理器移除标记已写入 =====\\n';
      uninstallResult=moduleUninstallOutcome==='failure'?'failure':'success';
      return '';
    }
    if(command.includes('rezhaletoolbox_uninstall.result')&&command.startsWith('cat '))return uninstallResult;
    if(command.includes('rezhaletoolbox_uninstall.out')&&command.startsWith('cat '))return uninstallOut;
    if(command.includes('am start -a android.intent.action.VIEW')){
      externalLaunches.push(command);
      taskEvents.push({kind:'external-launch',command});
      return '__OK__';
    }
    if(command.includes('/assets/ui/.1')){
      if(profileMarkerFail){profileMarkerFail=false;return {errno:1,stdout:'',stderr:'风险标记失败'};}
      const path=(command.match(/: > '([^']+)'/)||[])[1];
      if(path){files.set(path,'1');persistFiles();}
      return '__OK__';
    }
    if(command.includes('/assets/profiles/')&&command.includes('base64 -d')){
      if(profileWriteFail){profileWriteFail=false;return {errno:1,stdout:'',stderr:'档案写入失败'};}
      const tmp=(command.match(/> '([^']+)\\.new'/)||[])[1];
      const dst=(command.match(/mv -f '([^']+)' '([^']+)'/)||[])[2];
      const b64=(command.match(/printf '%s' '([^']*)' \\| base64 -d/)||[])[1]||'';
      if(dst){try{files.set(dst,new TextDecoder().decode(Uint8Array.from(atob(b64),c=>c.charCodeAt(0))));persistFiles();}catch{return {errno:1,stdout:'',stderr:'编码失败'};}}
      return {errno:0,stdout:'__OK__',stderr:''};
    }
    if(command.startsWith('cat ')&&command.includes('/assets/profiles/')){const p=(command.match(/cat '([^']+)'/)||[])[1];return files.get(p)||'';}
    if(command.includes('/assets/profiles/')&&command.includes('&& echo yes')){const p=(command.match(/\\[ -s '([^']+)' \\]/)||[])[1];return files.get(p)?'yes':'';}
    if (command.includes(${JSON.stringify(moddir + '/config/status.json')})) {
      const statusPayload=status&&status.ts!=null?status:{ts:Math.floor(Date.now()/1000),...status};
      const value=invalidStatus??JSON.stringify(statusPayload),gate=statusGate;
      const fields=['capacity','temp','current','voltage','status'].map(key=>key+'='+(statusPayload[key]??''));
      const payload=[value,'__HT_BATTERY__',...fields].join('\\n');
      if(!gate)return payload;
      gate.pending++;
      return gate.wait.then(()=>{gate.pending--;return payload;});
    }
    if (command.startsWith('cat '+${JSON.stringify(moddir)}+'/config/settings.json ')) {
      const gate = loadGate;
      if (!gate) return JSON.stringify(settings);
      gate.pending++;
      return gate.wait.then(() => { gate.pending--; return JSON.stringify(settings); });
    }
    if (command.includes(${JSON.stringify(moddir + '/module.prop')})) return ${JSON.stringify(moduleProp)};
    if (command.includes('pm list packages') && command.includes('.rezhaletoolbox_applist.txt')) {
      const tab=String.fromCharCode(9),newline=String.fromCharCode(10);
      const userApps=['com.fixture.picker.game'+tab+'Fixture Game','com.fixture.picker.other'+tab+'Fixture Other'].join(newline)+newline;
      return command.includes('pm list packages -3') ? userApps : userApps+'com.fixture.picker.system'+tab+'Fixture System'+newline;
    }
    if (command.includes('/config/runtime.json')) return JSON.stringify(runtime);
    if (command.includes('ro.build.version.release')) return hyperosDetected?'15\\nHyperOS 2.0\\nOS2.0.31.0.UNLCNXM\\n2\\nV816':'15\\n\\n\\n\\n';
    if (command.includes('/config/bypass_manual') && command.startsWith('cat ')) return bypassManual;
    if (command.includes('/config/bypass_manual') && command.startsWith("printf '%s' '")) {
      if (failNextBypassWrite) { failNextBypassWrite = false; return 'RC=1'; }
      bypassManual = command.includes("printf '%s' '1'") ? '1' : '0';
      return 'RC=0';
    }
    if (command.includes('/config/battery.conf')) return nativeUnsupported ? 'dev_code=unsupported' : 'dev_code=fixture';
    if (command.includes('/config/mtk_fix')) return mtkFix ? '1' : '';
    if (command.includes('@@') && command.includes('/data/adb/')) return '@@FixtureRoot|1\\n';
    if (command.startsWith('id -u')) return '0';
    if (command.startsWith('wc -c < ')) {
      const path = matchPath(command, 'wc -c <');
      if (files.has(path)) return String(new TextEncoder().encode(files.get(path)).length);
      if (path?.endsWith('/config/settings.json')) return String(new TextEncoder().encode(JSON.stringify(settings)).length);
      return '1';
    }
    if (command.includes('thermal_core.sh') && command.includes(' apply')) { applyCalls.push(command); return ''; }
    if (command.startsWith("printf '%s' '")) {
      if (failNextWrite) { failNextWrite = false; return {errno:1, stdout:'', stderr:'fixture write denied'}; }
      const match = command.match(/^printf '%s' '([^']*)' (>>?) '([^']+)'/);
      if (match) {
        const old = match[2] === '>>' ? (files.get(match[3]) || '') : '';
        files.set(match[3], old + match[1]);
        storageSet('__home_integration_files',JSON.stringify([...files]));
      }
      return '';
    }
    if (command.startsWith('base64 -d < ')) {
      const path = matchPath(command, 'base64 -d <');
      const decodedPath = command.match(/> '([^']+)'/)?.[1];
      try { files.set(decodedPath, new TextDecoder().decode(Uint8Array.from(atob(files.get(path) || ''), c => c.charCodeAt(0)))); } catch { return ''; }
      return '__OK__';
    }
    if (command.startsWith('head -c 1 ')) return '{';
    if (command.startsWith('mv -f ')) {
      const paths = [...command.matchAll(/'([^']+)'/g)].map(match => match[1]);
      if (paths.length >= 2 && files.has(paths[0])) {
        const content = files.get(paths[0]);
        files.set(paths[1], content);
        files.delete(paths[0]);
        storageSet('__home_integration_files',JSON.stringify([...files]));
        if (paths[1].endsWith('/config/settings.json')) {
          settings = JSON.parse(content);
          storageSet('__home_integration_settings', JSON.stringify(settings));
        }
      }
      return '__OK__';
    }
    return '';
  }
  Object.defineProperty(window, 'ksu', {configurable:false,writable:false,value:Object.freeze({
    exec(command, options, callbackName) {
      calls.push(command);
      const send = result => window[callbackName]?.(result.errno ?? 0, result.stdout ?? result, result.stderr ?? '');
      const reply = () => Promise.resolve(respond(command)).then(send);
      if (writeGate && command.startsWith("printf '%s' '") && command.includes('/config/settings.json.new.')) {
        const gate=writeGate;gate.pending++;gate.wait.then(reply).finally(()=>gate.pending--);
      } else setTimeout(reply, 0);
    }
  })});
  Object.defineProperty(window, '__fixture', {value:{
    setStatus(value) { status = value; invalidStatus = null; },
    setInvalidStatus(raw) { invalidStatus = raw; },
    get calls() { return calls.slice(); },
    get stableCalls() { return calls.filter(c=>!c.includes('/config/status.json')&&!c.includes('/scripts/battery/battery_status.sh')); },
    get settings() { return JSON.parse(JSON.stringify(settings)); },
    get applyCalls() { return applyCalls.slice(); },
    get mediaEvents() { return mediaEvents.slice(); },
    rejectNextMediaPlay() { mediaRejectNext=true; },
    get externalOpens() { return externalOpens.slice(); },
    get startupProgress() { return startupProgress.slice(); },
    get startupEvents() { return startupEvents.map(event=>({...event})); },
    get homeEntryCalls() { return homeEntryCalls.slice(); },
    get wakeClosingEvents() { return wakeClosingEvents.slice(); },
    armWakeCloseWatch() { wakeWasOpen=!!document.getElementById('wake')?.open; },
    armHomeEntryWatch() {
      if(homeEntryOriginal||typeof window.switchPage!=='function')return;
      homeEntryCalls.length=0;
      homeEntryOriginal=window.switchPage;
      window.switchPage=function(id,...args){if(id==='console')homeEntryCalls.push(id);return homeEntryOriginal.apply(this,[id,...args]);};
    },
    disarmHomeEntryWatch() {
      if(!homeEntryOriginal)return;
      window.switchPage=homeEntryOriginal;
      homeEntryOriginal=null;
    },
    profileKey(model) { return 'ht_profile_'+model; },
    riskKey(model) { return 'ht_profile_risk_'+model; },
    get hyperosCapabilityChecks() { return hyperosCapabilityChecks.slice(); },
    get batteryState() { return {...batteryFixture}; },
    setHyperOSDetected(value) { hyperosDetected=!!value; },
    setHyperOSScriptsAvailable(value) { hyperosScriptsAvailable=!!value; },
    failHyperOSCapabilityCheck(value) { hyperosCapabilityFails=!!value; },
    get taskEvents() { return taskEvents.map(value=>({...value})); },
    get batteryDiagnosisOutcome() { return batteryDiagnosisOutcome; },
    set batteryDiagnosisOutcome(value) { batteryDiagnosisOutcome=String(value); },
    get moduleDiagnosisOutcome() { return moduleDiagnosisOutcome; },
    set moduleDiagnosisOutcome(value) { moduleDiagnosisOutcome=String(value); },
    get moduleUninstallOutcome() { return moduleUninstallOutcome; },
    set moduleUninstallOutcome(value) { moduleUninstallOutcome=String(value); },
    get runtime() { return {...runtime}; },
    setRuntime(value) { runtime = {...runtime,...value}; storageSet('__home_runtime',JSON.stringify(runtime)); },
    advanceRiskCountdown() {
      for (let tick=0;tick<10;tick++) for (const timer of [...fixtureIntervals.values()]) if(timer.delay===1000)timer.callback(...timer.args);
    },
    get statusLoading() { return !!statusGate?.pending; },
    gateStatus() {
      let release;
      statusGate={pending:0,wait:new Promise(r=>{release=r;})};
      return ()=>{statusGate=null;release();};
    },
    get loading() { return !!loadGate?.pending; },
    failWrite() { failNextWrite = true; },
    gateWrite() {
      let release;
      writeGate={pending:0,wait:new Promise(r=>{release=r;})};
      return ()=>{writeGate=null;release();};
    },
    get writePending() { return !!writeGate?.pending; },
    get externalLaunches() { return externalLaunches.slice(); },
    get hyperosProps() { return {...hyperosProps}; },
    get hyperosScriptCalls() { return hyperosScriptCalls.slice(); },
    failHyperOSRun() { failHyperOSRun=true; },
    failBatteryNext() { failNextBatteryCommand=true; },
    setBatterySupported(value) { batteryFixture.dev_code=value?'fixture':'unsupported'; },
    seedBattery(value) { Object.assign(batteryFixture,value); },
    get profileFiles() { return Object.fromEntries([...files].filter(([k])=>k.includes('/assets/profiles/'))); },
    get riskMarker() { return files.get('/data/adb/modules/rezhaletoolbox/assets/ui/.1') || null; },
    setProfileFile(model,text) { const p='/data/adb/modules/rezhaletoolbox/assets/profiles/'+(model==='default'?'default.conf':model+'.conf'); files.set(p,text); persistFiles(); },
    failProfileMarker() { profileMarkerFail=true; },
    failProfileWrite() { profileWriteFail=true; },
    setModuleDiagnosisOutcome(value) { moduleDiagnosisOutcome=String(value); },
    setModuleUninstallOutcome(value) { moduleUninstallOutcome=String(value); },
    failBypassWrite() { failNextBypassWrite = true; },
    setNativeUnsupported(value) { nativeUnsupported = !!value; },
    setMtk(value) { mtkFix = !!value; },
    gateLoad() {
      let release;
      loadGate = {pending:0, wait:new Promise(r => { release = r; })};
      return () => { const gate = loadGate; loadGate = null; gate.wait = Promise.resolve(''); release(''); };
    }
  }});
})();`;

try {
  browser = spawn('chromium', [
    '--headless=new', '--no-sandbox', '--disable-dev-shm-usage', '--no-first-run',
    '--no-default-browser-check', '--no-proxy-server', '--disable-background-networking',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', '--remote-debugging-address=127.0.0.1',
    '--remote-debugging-port=0', '--user-data-dir=' + profile,
    '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
    '--window-size=412,915', 'about:blank'
  ], { stdio: ['ignore', 'ignore', 'pipe'] });
  let stderr = '';
  const wsUrl = await new Promise((resolveBrowser, reject) => {
    const timer = setTimeout(() => reject(new Error('Chromium 未提供 CDP 地址')), 15000);
    browser.stderr.on('data', data => {
      stderr += data;
      const match = stderr.match(/DevTools listening on (ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser\/\S+)/);
      if (match) { clearTimeout(timer); resolveBrowser(match[1]); }
    });
    browser.once('error', error => { clearTimeout(timer); reject(error); });
    browser.once('exit', code => { clearTimeout(timer); reject(new Error(`Chromium 提前退出：${code}`)); });
  });
  socket = new WebSocket(wsUrl);
  await new Promise((resolveSocket, reject) => {
    socket.addEventListener('open', resolveSocket, { once: true });
    socket.addEventListener('error', reject, { once: true });
  });
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.id) {
      const item = pending.get(message.id);
      if (!item) return;
      pending.delete(message.id);
      if (message.error) item.reject(new Error(JSON.stringify(message.error)));
      else item.resolve(message.result);
    } else if (message.method === 'Runtime.exceptionThrown') {
      browserErrors.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
    } else if (message.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(message.params.type)) {
      browserErrors.push(message.params.args.map(arg => arg.value || arg.description).join(' '));
    }
  });
  const { targetId } = await command('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await command('Target.attachToTarget', { targetId, flatten: true });
  // 复用同一 CDP 会话；后续带 sessionId 的命令直接发送，避免依赖外部客户端。
  command = (method, params = {}) => new Promise((resolveCommand, reject) => {
    const id = ++sequence;
    pending.set(id, { resolve: resolveCommand, reject });
    socket.send(JSON.stringify({ id, method, params, sessionId }));
  });
  await command('Runtime.enable');
  await command('Network.enable');
  await command('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.method !== 'Fetch.requestPaused') return;
    const url = message.params.request.url;
    const allowed = url.startsWith(origin + '/') || url.startsWith('data:') || url.startsWith('blob:') || url === 'about:blank';
    if (!allowed) blockedExternalRequests.push(url);
    const requestId = message.params.requestId;
    const action = command('Fetch.' + (allowed ? 'continueRequest' : 'failRequest'), allowed
      ? { requestId }
      : { requestId, errorReason: 'BlockedByClient' });
    action.catch(error => browserErrors.push(String(error)));
  });
  await command('Emulation.setDeviceMetricsOverride', { width: 412, height: 915, deviceScaleFactor: 1, mobile: true });
  await command('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', { source: injection });

  const traversal = await fetch(origin + '/..%2f..%2fmodule.prop');
  assert([400, 403, 404].includes(traversal.status), '服务器不得提供 UI 根目录外资源');
  const navigation = await command('Page.navigate', { url: origin + '/index.html' });
  assert(!navigation.errorText, `本地页面导航失败：${navigation.errorText}`);
  await waitFor(`document.querySelector('#wake')?.localName==='dialog'&&document.querySelector('#wake').open`, 'F01 首次启动欢迎层可见');
  assert.equal(await evaluate(`localStorage.getItem('ht_feedback_rules_agreed')`),null,'F24 空存储启动无需强制反馈确认');
  assert.equal(await evaluate(`document.getElementById('noticeMask')?.classList.contains('show')||false`),false,'F24 首次启动无公告确认层');
  await clickSplash('.sound-toggle','F01 开启静音');
  assert.equal(await evaluate(`document.querySelector('.sound-toggle').getAttribute('aria-pressed')`),'true','F01 静音状态可访问');
  assert.equal(await evaluate(`localStorage.getItem('ht_splash_mute')`),'1','F01 静音沿用本地记录键');
  await clickSplash('.sound-toggle','F01 关闭静音');
  assert.equal(await evaluate(`document.querySelector('.sound-toggle').getAttribute('aria-pressed')`),'false','F01 解除静音状态可访问');
  assert.equal(await evaluate(`localStorage.getItem('ht_splash_mute')`),'0','F01 解除静音写回同一本地键');
  assert.equal(await evaluate(`__fixture.mediaEvents.filter(e=>e.kind==='play').length`),0,'F01 静音切换不提前播放');
  await waitFor(`getCellSnapshot().temperature===36.9&&cellReadings.percent===73&&settingsLoaded===true`,'F01 开始前已收到真实status与settings');
  const welcomePersistentBefore=await evaluate(`({settings:__fixture.settings,files:localStorage.getItem('__home_integration_files'),storage:{...localStorage}})`);
  await evaluate(`window.__releaseOldStatus=__fixture.gateStatus();window.__oldStatus=refreshStatus();void 0`);
  await waitFor(`__fixture.statusLoading`,'F01 开始前启动的status请求真实挂起');
  await evaluate(`__fixture.rejectNextMediaPlay()`);
  await startSplash('首次导航');
  const startupPlays=await evaluate(`__fixture.mediaEvents.filter(e=>e.kind==='play')`);
  assert.equal(startupPlays.length,1,'F01 点击开始只播放一次启动音');
  assert.match(startupPlays[0].src,/audio\/wake-e\.mp3(?:$|\?)/,'F01 播放来源为已选 E 音频资源');
  await waitFor(`document.getElementById('devModel')?.textContent==='联测模型 XJ-31' && document.getElementById('devOS')?.textContent.includes('HyperOS 2.0')`, 'runtime/getprop 设备回显');
  await waitFor(`document.getElementById('homeCell')?.contentDocument?.getElementById('stage')?.dataset.testView==='fixture-view-no-webgl'`, '实际 app.js 与明确无WebGL的测试视角');
  assert(fixtureViewRequests.includes('/cell/view.js'),'iframe实际通过本地服务器请求无WebGL视角夹具');
  assert.equal(await evaluate(`document.getElementById('homeCell').contentDocument.getElementById('stage').dataset.testViewContract`),'stage,state,skin,onLoss,onMotion','N02 mountView完整五参数契约');
  assert.equal(await evaluate(`document.getElementById('homeCell').contentWindow.performance.getEntriesByType('resource').some(e=>new URL(e.name).pathname.endsWith('/vendor/three.module.js'))`),false,'无WebGL夹具不加载真实Three渲染器');
  assert.equal(await evaluate(`document.querySelector('#page-console .panel')`),null,'主页按草图仅保留交互电芯');
  assert.equal(await evaluate(`document.getElementById('panelBody')`),null,'主页不再渲染额外电芯读数');
  await waitFor(`getCellSnapshot().temperature===36.9 && document.getElementById('homeCell').contentDocument.getElementById('battery-canvas').getAttribute('aria-label').includes('36.9')`, '初始父到子状态');
  await waitFor(`document.getElementById('homeCell').contentDocument.querySelector('[data-key="thermal"] b').textContent==='三档'`, '初始档位子页回显');
  assert.equal(await evaluate(`__fixture.homeEntryCalls.length`),1,'F01 连击开始后只导航一次');
  assert.equal(await evaluate(`getCellSnapshot().percent`),73,'F01 开始后主页直接显示真实status电量73%');
  assert.equal(await evaluate(`getCellSnapshot().percentSource`),'status','F01 主页电量来源为真实status');
  assert.equal(await evaluate(`getCellSnapshot().percentSimulated`),false,'F01 主页不标记模拟电量');
  assert.deepEqual(await evaluate(`getWelcomePreviewState()`),{percent:null,source:null},'F01 不设置欢迎模拟电量预览');
  await waitFor(`(()=>{const d=document.getElementById('homeCell').contentDocument,label=d.getElementById('battery-canvas').getAttribute('aria-label'),visible=d.body.innerText;return label.includes('电量 73%')&&!label.includes('模拟')&&!visible.includes('模拟')})()`,'F01 子页直接显示真实73%且不出现模拟标识');
  assert.equal(await evaluate(`cellReadings.percent`),73,'F01 真实status电量保持');
  await evaluate(`__releaseOldStatus();__oldStatus`);
  assert.equal(await evaluate(`getCellSnapshot().percent`),73,'F01 旧请求迟到仍显示当前真实电量73%');
  assert.equal(await evaluate(`getCellSnapshot().percentSimulated`),false,'F01 旧请求迟到不引入模拟状态');
  await evaluate(`__fixture.setStatus({temp:388,mode:'level_2',status:'Charging',voltage:4000000,current:-1000000,capacity:52,bypass:'0',guard:'0'});refreshStatus()`);
  await waitFor(`getCellSnapshot().percent===52&&getCellSnapshot().percentSource==='status'&&getCellSnapshot().percentSimulated===false&&getWelcomePreviewState().percent===null`,'F01 后发真实状态覆盖为52');
  const realPercentLabel=await evaluate(`document.getElementById('homeCell').contentDocument.getElementById('battery-canvas').getAttribute('aria-label')`);
  assert.match(realPercentLabel,/电量 52%/,'F01 实时status读数到达后主页显示真实52%');
  assert.equal(realPercentLabel.includes('模拟电量'),false,'F01 后发真实status覆盖后子页移除模拟电量标识');
  await evaluate(`__fixture.setStatus({temp:390,mode:'level_2',status:'Charging',voltage:4000000,current:-1000000,bypass:'0',guard:'0'});refreshStatus()`);
  await waitFor(`getCellSnapshot().percent===null&&getCellSnapshot().percentSource===null&&getCellSnapshot().percentSimulated===false`,'F01 真实status容量缺失后归还—而非保留60%');
  assert.equal(await evaluate(`__fixture.calls.filter(c=>c.includes('welcomePreviewPercent')).length`),0,'F01 preview只用内存，不发设备或文件命令');

  await evaluate(`__fixture.setStatus({temp:412,mode:'level_2',status:'Full',voltage:4100000,current:-2000000,capacity:81,bypass:'1',guard:'1'});refreshStatus()`);
  await waitFor(`document.getElementById('homeCell').contentDocument.getElementById('battery-canvas').getAttribute('aria-label').includes('41.2')`, '实时通知子页');
  assert.match(await evaluate(`document.getElementById('homeCell').contentDocument.getElementById('battery-canvas').getAttribute('aria-label')`), /电量 81%.*8.2 W.*旁路已开启/);

  await evaluate(`document.getElementById('homeCell').contentDocument.querySelector('[data-key="thermal"]').click()`);
  await waitFor(`settingsLoaded===true`, '3.1 首次编辑前初始 load 完成');
  await waitFor(`!document.getElementById('homeCell').contentDocument.getElementById('panel').hidden`, '打开真实温控面板');
  assert.equal(await evaluate(`document.querySelector('.tabbar').inert`),true,'电芯面板打开时隔离父导航');
  await evaluate(`switchPage('scene')`);
  assert.equal(await evaluate(`document.getElementById('page-console').classList.contains('active')`),true,'电芯面板打开期间不能切出主页');
  await evaluate(`[...document.getElementById('homeCell').contentDocument.querySelectorAll('.cell-choice')].find(b=>b.textContent==='二档').click()`);
  await evaluate(`[...document.getElementById('homeCell').contentDocument.querySelectorAll('.cell-button')].find(b=>b.textContent==='应用档位').click()`);
  await waitFor(`document.getElementById('homeCell').contentDocument.getElementById('panel').hidden && document.getElementById('defaultSub').textContent==='二档'`, '子到父保存和回显');
  assert.equal(await evaluate(`__fixture.settings.default_mode`), 'level_2');
  assert.equal(await evaluate(`document.getElementById('homeCell').contentDocument.querySelector('[data-key="thermal"] b').textContent`), '二档');

  await waitFor(`__fixture.applyCalls.length===1`, '首次电芯保存成功后仅触发一次 apply');
  await waitFor(`!document.querySelector('.tabbar').inert&&!document.body.classList.contains('cell-focused')`,'电芯面板关闭恢复父导航');
  await evaluate(`localStorage.setItem('ht_panel_collapsed','1');toggleDeviceInfo();toggleDeviceInfo()`);
  await waitFor(`localStorage.getItem('ht_devinfo_collapsed')==='1'`, '写入设备折叠状态');
  await evaluate(`localStorage.setItem('ht_splash_mute','1')`);
  await command('Page.reload', { ignoreCache: true });
  await waitFor(`document.getElementById('devModel')?.textContent==='联测模型 XJ-31' && document.getElementById('defaultSub')?.textContent==='二档' && document.getElementById('homeCell')?.contentDocument?.getElementById('stage')?.dataset.testView==='fixture-view-no-webgl'`, '整页重载及保存恢复');
  await waitFor(`document.querySelector('.sound-toggle')?.getAttribute('aria-pressed')==='true'`,'F01 重开后恢复静音记录');
  await skipSplash('3.1 整页重载');
  await waitFor(`document.getElementById('homeCell').contentDocument.querySelector('[data-key="thermal"] b').textContent==='二档'`, '重载后子页回显');
  const collapsed = await evaluate(`({
    device:!document.getElementById('deviceBody').classList.contains('open'),
    deviceAria:document.querySelector('[aria-controls="deviceBody"]').getAttribute('aria-expanded'),
    extraPanel:!!document.getElementById('panelBody')
  })`);
  assert.deepEqual(collapsed, { device: true, deviceAria: 'false', extraPanel:false });

  const expectedSettings = patch => ({...initialSettings,...patch});
  const assertSettings = async (patch, label) => {
    assert.deepEqual(await evaluate('__fixture.settings'), expectedSettings(patch), label + '：全 settings 深比较');
    await evaluate(`load()`);
    assert.equal(await evaluate('settingsLoaded && settings.game_fps===__fixture.settings.game_fps'),true,label+'：load 完成');
  };
  const applyCount = () => evaluate('__fixture.applyCalls.length');
  const waitApply = async count => {
    await waitFor(`__fixture.applyCalls.length===${count}`, '仅成功保存后触发 apply：'+count);
    await evaluate('_saveChain');
  };

  const configWriteCount=()=>evaluate(`__fixture.calls.filter(c=>c.startsWith('printf ')&&c.includes('/config/settings.json.new.')).length`);
  const assertR2DraftUnwritten=async(settingsBefore,applyBefore,writesBefore,label)=>{
    assert.deepEqual(await evaluate('__fixture.settings'),settingsBefore,label+' 配置快照未落盘');
    assert.equal(await applyCount(),applyBefore,label+' 未触发 apply');
    assert.equal(await configWriteCount(),writesBefore,label+' fake bridge 无配置文件写入');
  };
  const assertR2SaveFailed=async(settingsBefore,applyBefore,writesBefore,label)=>{
    assert.deepEqual(await evaluate('__fixture.settings'),settingsBefore,label+' 失败后配置快照保留');
    assert.equal(await applyCount(),applyBefore,label+' 失败不得触发 apply');
    assert((await configWriteCount())>writesBefore,label+' fake bridge 确实尝试过配置写入');
  };
  const openR2Detail=async(id,title,label)=>{
    await revealR1('#'+id);
    await clickR1('#'+id);
    await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent===${JSON.stringify(title)}`,label+' 从真实可见入口打开详情');
  };
  const closeR2Detail=async(label)=>{
    await clickR1('#xjSheetBox button[aria-label="返回场景"]');
    await waitFor(`document.getElementById('xjSheet').style.display==='none'`,label+' 关闭详情');
    await settleR1(label+' 返回场景动画完成');
  };
  const settleR1 = label => waitFor(`!document.querySelector('.page-anim-in,.page-anim-out') && ![...document.querySelectorAll('#page-scene,#xjSheet,.tabbar')].some(e=>e.getAnimations({subtree:true}).some(a=>(a.pending||a.playState==='running')&&Number.isFinite(a.effect?.getComputedTiming().endTime)))`, label);
  const clickR1 = async selector => {
    await settleR1('R1 点击前切换动画完成');
    await waitFor(`document.querySelector(${JSON.stringify(selector)})`, 'R1 可见按钮存在：' + selector);
    const point = await evaluate(`(()=>{
      const e=document.querySelector(${JSON.stringify(selector)}),r=e.getBoundingClientRect();
      const x=r.left+r.width/2,y=r.top+r.height/2,hit=document.elementFromPoint(x,y);
      const content=document.querySelector('.scene-content')?.getBoundingClientRect(),nav=document.querySelector('.tabbar').getBoundingClientRect();
      return {x,y,enabled:e.matches('button:not(:disabled)')&&!e.closest('[inert]'),
        visible:r.width>0&&r.height>0&&r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight,
        hit:!!hit&&e.contains(hit),aboveNav:!e.matches('.scene-entry')||(r.top>=content.top&&r.bottom<=Math.min(content.bottom,nav.top))};
    })()`);
    assert.equal(point.enabled,true,'R1 点击真实可用按钮：'+selector);
    assert.equal(point.visible,true,'R1 按钮完整位于视口：'+selector);
    assert.equal(point.aboveNav,true,'R1 卡片滚动后完整位于底栏上方：'+selector);
    assert.equal(point.hit,true,'R1 按钮中心未被遮挡：'+selector);
    await command('Input.dispatchMouseEvent', {type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});
    await command('Input.dispatchMouseEvent', {type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});
  };
  const revealR1 = async selector => {
    await evaluate(`(()=>{
      const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();
      const bottom=document.querySelector('.tabbar').getBoundingClientRect().top;
      window.scrollTo({top:window.scrollY+r.top-Math.max(0,(bottom-r.height)/2),behavior:'instant'});
    })()`);
    await settleR1('R1 场景整页滚动与布局完成');
  };
  const revealR2Control = async (selector,label) => {
    await waitFor(`(document.getElementById('xjNestedSheetBody')||document.getElementById('xjSheetBody'))?.contains(document.querySelector(${JSON.stringify(selector)}))`,label+' 当前顶层详情控件存在');
    const point=await evaluate(`(()=>{
      const body=document.getElementById('xjNestedSheetBody')||document.getElementById('xjSheetBody'),e=document.querySelector(${JSON.stringify(selector)});
      e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
      const r=e.getBoundingClientRect(),clip=body.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,hit=document.elementFromPoint(x,y);
      return {x,y,visible:r.width>0&&r.height>0&&r.left>=0&&r.top>=clip.top&&r.right<=innerWidth&&r.bottom<=clip.bottom,
        enabled:!e.disabled&&!e.closest('[inert]')&&e.getAttribute('aria-disabled')!=='true',hit:!!hit&&e.contains(hit)};
    })()`);
    assert.equal(point.visible,true,label+' 完整位于详情可见滚动区：'+selector);
    assert.equal(point.enabled,true,label+' 详情控件已启用：'+selector);
    assert.equal(point.hit,true,label+' 控件中心未被遮挡：'+selector);
    return point;
  };
  const clickR2Control = async (selector,label) => {
    const point=await revealR2Control(selector,label);
    await command('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});
    await command('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});
  };
  const clickR2Choice = async (group,label,labelFor) => {
    const index=await evaluate(`(()=>[...document.querySelectorAll(${JSON.stringify(group+' .chip')})].findIndex(e=>e.querySelector('span')?.textContent.trim()===${JSON.stringify(label)}))()`);
    assert(index>=0,labelFor+' 详情选项存在：'+label);
    await clickR2Control(`${group} .chip:nth-child(${index+1})`,labelFor+' 选择'+label);
  };
  const clickR2Button = async (text,label) => {
    const selector='#xjSheetBody button';
    await evaluate(`(()=>{const e=[...document.querySelectorAll(${JSON.stringify(selector)})].find(b=>b.textContent.trim()===${JSON.stringify(text)});if(e)e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});return !!e})()`)
      .then(found=>assert.equal(found,true,label+' 按钮存在：'+text));
    await clickVisibleText(selector,text,label);
  };
  const sceneControlState=()=>evaluate(`(()=>{
    const element=id=>document.getElementById(id);
    const chipsDisabled=id=>element(id).getAttribute('aria-disabled')==='true'&&element(id).classList.contains('controls-disabled');
    const appControls=[...document.querySelectorAll('#gameAppTags .game-app-item button,#gameAppTags .game-app-item input')];
    return {
      charge:{toggleEnabled:!element('charge_mode').disabled,levelsDisabled:chipsDisabled('chargeLevelChips'),sleepLevelsDisabled:chipsDisabled('sleepLevelChips'),startDisabled:element('time_start').disabled,endDisabled:element('time_end').disabled,timeLevelDisabled:element('time_level').disabled},
      game:{toggleEnabled:!element('game_mode').disabled,levelsDisabled:chipsDisabled('gameLevelChips'),fpsDisabled:element('game_fps').disabled,appsDisabled:chipsDisabled('gameAppTags'),appControlsDisabled:appControls.length>0&&appControls.every(control=>control.disabled),newAppDisabled:element('newApp').disabled,addDisabled:element('addGameAppButton').disabled,pickerDisabled:element('gameAppPickerButton').disabled}
    };
  })()`);
  const sceneValues=()=>evaluate(`(()=>({
    chargeLevel:document.querySelector('#chargeLevelChips .chip.active span')?.textContent.trim(),
    sleepLevel:document.querySelector('#sleepLevelChips .chip.active span')?.textContent.trim(),
    timeStart:document.getElementById('time_start').value,
    timeEnd:document.getElementById('time_end').value,
    timeLevel:document.getElementById('time_level').value,
    gameLevel:document.querySelector('#gameLevelChips .chip.active span')?.textContent.trim(),
    gameFps:document.getElementById('game_fps').value,
    gameApps:[...document.querySelectorAll('#gameAppTags .game-app-item')].map(item=>({pkg:item.querySelector('.game-app-pkg').textContent,note:item.querySelector('.game-app-note-input').value})),
    newApp:document.getElementById('newApp').value
  }))()`);
  const chooseChargeLevel = async (key,name,label) => {
    const entry={on:'chargeOnLevelButton',off:'chargeOffLevelButton',level:'chargeTimeLevelButton'}[key];
    const title={on:'亮屏档位',off:'息屏档位',level:'时段档位'}[key];
    await clickR2Control('#'+entry,label+' 独立选档入口');
    await waitFor(`document.getElementById('xjNestedSheet')?.getAttribute('role')==='dialog'&&document.getElementById('xjNestedSheetTitle')?.textContent===${JSON.stringify(title)}`,label+' 独立选择层');
    assert.equal(await evaluate(`document.querySelectorAll('#chargePickerChips button').length`),7,label+' 七档真实可见选项');
    await clickVisibleText('#chargePickerChips button',name,label);
    await waitFor(`!document.getElementById('xjNestedSheet')&&document.getElementById('xjSheetTitle')?.textContent==='充电场景'`,label+' 选择即回父详情');
    assert.equal(await evaluate(`document.getElementById(${JSON.stringify(entry)}).textContent.trim()`),name+' ›',label+' 父详情按钮回显选档');
  };
  const setR2Input = async (selector,value,event,label) => {
    const point=await revealR2Control(selector,label);
    const isSelect=await evaluate(`document.querySelector(${JSON.stringify(selector)}).tagName==='SELECT'`);
    if(!isSelect){
      await command('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});
      await command('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});
    }
    await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});e.value=${JSON.stringify(String(value))};e.dispatchEvent(new Event(${JSON.stringify(event)},{bubbles:true}));return e.value})()`);
  };
  const openR1 = async (id,title) => {
    await revealR1('#'+id);
    const scroll = await evaluate(`window.scrollY`);
    await clickR1('#'+id);
    await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent===${JSON.stringify(title)}`,'R1 从 '+id+' 打开全屏详情');
    await settleR1('R1 '+title+' 详情展开动画完成');
    assert.equal(await evaluate(`document.getElementById('xjSheetBox').getBoundingClientRect().height===innerHeight`),true,'R1 '+title+' 详情高度等于 innerHeight');
    assert.equal(await evaluate(`[...document.querySelectorAll('[role="dialog"]')].filter(e=>e.getBoundingClientRect().width>0&&e.getBoundingClientRect().height>0).length`),1,'R1 每次只显示一个详情');
    await clickR1('#xjSheetBox button[aria-label="返回场景"]');
    await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R1 关闭 '+title+' 详情');
    await settleR1('R1 返回场景动画完成');
    assert.equal(await evaluate(`document.activeElement?.id`),id,'R1 返回后焦点回到原卡');
    assert.equal(await evaluate(`window.scrollY`),scroll,'R1 返回保留场景整页滚动位置');
    return scroll;
  };
  const cardsR1 = [
    ['sceneThermalEntry','温控设置'],['sceneChargeEntry','充电场景'],
    ['scenePowerEntry','充电功率'],['sceneGameEntry','游戏场景'],
    ['sceneBypassEntry','旁路充电'],['sceneBatteryEntry','电池管理'],
    ['sceneProfileEntry','机型档案'],['sceneToolsEntry','高级工具']
  ];
  for (const [width,height] of [[412,915],[360,640]]) {
    await command('Emulation.setDeviceMetricsOverride', {width,height,deviceScaleFactor:1,mobile:true});
    await waitFor(`innerWidth===${width}&&innerHeight===${height}`,'R1 实际视口 '+width+'×'+height);
    await waitFor(`(()=>{
      const f=document.getElementById('homeCell'),d=f.contentDocument;
      return f.clientHeight>=innerHeight&&f.clientWidth===innerWidth&&d.documentElement.scrollHeight<=f.clientHeight+1&&Math.abs(f.clientHeight-d.getElementById('app').getBoundingClientRect().height)<=1;
    })()`,'主页视口布局重排完成');
    const homeLayout=await evaluate(`(()=>{
      const page=document.getElementById('page-console'),frame=document.getElementById('homeCell'),d=frame.contentDocument;
      const rect=e=>{const r=e.getBoundingClientRect();return {top:r.top,bottom:r.bottom,height:r.height}};
      const style=(e,pseudo)=>getComputedStyle(e,pseudo),pageStyle=style(page),before=style(page,'::before'),frameStyle=style(frame),childStyle=style(d.documentElement);
      return {extra:!!page.querySelector('.panel'),frame:rect(frame),childHeight:d.documentElement.scrollHeight,app:rect(d.getElementById('app')),header:rect(page.querySelector('.topbar')),theme:rect(d.getElementById('theme')),tools:rect(d.getElementById('tools')),nav:rect(document.querySelector('.tabbar')),width:document.documentElement.scrollWidth,childWidth:d.documentElement.scrollWidth,innerWidth,pagePosition:pageStyle.position,pageIsolation:pageStyle.isolation,pseudoZ:before.zIndex,frameZ:frameStyle.zIndex,framePosition:frameStyle.position,childRootBackground:childStyle.backgroundColor,parentBackground:style(document.body).backgroundImage};
    })()`);
    assert.equal(homeLayout.extra,false,'主页不显示额外读数卡');
    assert(homeLayout.frame.height>=height,'交互电芯容器至少覆盖一屏');
    assert(homeLayout.childHeight<=homeLayout.frame.height+1&&homeLayout.tools.bottom<=homeLayout.app.bottom&&homeLayout.app.bottom<=homeLayout.frame.height+1,'电芯容器完整容纳子页及工具栏');
    if(height===915)assert.equal(homeLayout.frame.height,height,'长屏主页仍在一屏内');
    assert(homeLayout.frame.top+homeLayout.theme.top>=homeLayout.header.top&&homeLayout.frame.top+homeLayout.theme.bottom<=homeLayout.header.bottom,'模型主题与品牌同排');
    const toolsVisible=await evaluate(`(()=>{
      const f=document.getElementById('homeCell');
      window.scrollTo({top:document.scrollingElement.scrollHeight,behavior:'instant'});
      const top=f.getBoundingClientRect().top,r=f.contentDocument.getElementById('tools').getBoundingClientRect();
      const visible=top+r.top>=0&&top+r.bottom<=document.querySelector('.tabbar').getBoundingClientRect().top;
      window.scrollTo({top:0,behavior:'instant'});
      return visible;
    })()`);
    assert(toolsVisible,'整页滚动到底时电芯工具栏完整位于底栏上方');
    assert.equal(homeLayout.width,width,'主页无横向溢出');
    assert.equal(homeLayout.childWidth,width,'模型页无横向溢出');
    assert.equal(homeLayout.pagePosition,'relative','主页建立独立层叠上下文');
    assert.equal(homeLayout.pageIsolation,'isolate','主页子画面局部叠层不越界');
    assert.equal(homeLayout.pseudoZ,'0','正式页背景网格伪元素处于0层');
    assert.equal(homeLayout.framePosition,'relative','主页iframe参与受控叠层');
    assert.equal(homeLayout.frameZ,'1','主页电芯iframe处于背景网格上方1层');
    assert.equal(homeLayout.childRootBackground,'rgba(0, 0, 0, 0)','子页根背景透明');
    assert.match(homeLayout.parentBackground,/radial-gradient/i,'子页透出正式父页的渐变背景');
    await clickR1('.tab[data-page=scene]');
    await waitFor(`document.getElementById('page-scene').classList.contains('active')`,'R1 进入场景页');
    await settleR1('R1 进入场景页切换动画完成');
    await waitFor(`document.querySelector('.scene-content')`,'R1 场景内容区');
    await evaluate(`window.scrollTo({top:0,behavior:'instant'})`);
    const scene = await evaluate(`(()=>{
      const grid=document.querySelector('.scene-entry-grid');
      const cards=[...grid.querySelectorAll('.scene-entry')];
      const rects=cards.map(c=>{const r=c.getBoundingClientRect();return {id:c.id,title:c.querySelector('.scene-entry-title').textContent,left:Math.round(r.left),top:Math.round(r.top)}});
      return {count:cards.length,titles:rects.map(r=>r.title),rows:[...new Set(rects.map(r=>r.top))].length,cols:[...new Set(rects.map(r=>r.left))].length,rects,
        icons:cards.filter(c=>c.querySelector('.scene-icon svg')).length,arrows:cards.filter(c=>c.querySelector('.scene-arrow')).length};
    })()`);
    assert.equal(scene.count,8,'R1 场景八卡');
    assert.deepEqual(scene.titles,['温控设置','充电场景','充电功率','游戏场景','旁路充电','电池管理','机型档案','高级工具'],'R1 八卡顺序');
    assert.equal(scene.rows,4,'R1 两列四行');
    assert.equal(scene.cols,2,'R1 两列');
    assert.equal(scene.icons,8,'R1 八卡图标');
    assert.equal(scene.arrows,8,'R1 八卡箭头');
    assert.equal(scene.rects[0].left<scene.rects[1].left&&scene.rects.every((r,i)=>r.left===scene.rects[i%2].left&&r.top===scene.rects[i-i%2].top&&(i<2||r.top>scene.rects[i-2].top)),true,'R1 八卡实际坐标逐行从左到右');
    const device = await evaluate(`(()=>({
      open:document.getElementById('deviceBody').classList.contains('open'),
      aria:document.querySelector('[aria-controls="deviceBody"]').getAttribute('aria-expanded'),
      summary:document.getElementById('deviceSummary').textContent,
      labels:[...document.querySelectorAll('#deviceBody .info-lbl')].map(e=>e.textContent)
    }))()`);
    assert.equal(device.open,false,'R1 设备卡无记录默认收起');
    assert.equal(device.aria,'false','R1 设备卡收起 aria');
    assert.equal(device.summary.includes('联测模型 XJ-31'),true,'R1 设备摘要含型号');
    assert.deepEqual(device.labels,['设备型号','系统版本','模块版本','构建日期','当前日期'],'R1 设备卡五项顺序');
    await revealR1('[aria-controls="deviceBody"]');
    await clickR1('[aria-controls="deviceBody"]');
    await waitFor(`document.getElementById('deviceBody').classList.contains('open')&&document.querySelector('[aria-controls="deviceBody"]').getAttribute('aria-expanded')==='true'`,'R1 设备卡展开');
    await settleR1('R1 设备卡展开动画完成');
    assert.equal(await evaluate(`document.getElementById('deviceBody').getBoundingClientRect().height>0`),true,'R1 设备卡展开内容可见');
    const expandedScroll = await openR1('sceneToolsEntry','高级工具');
    if (height===640) assert(expandedScroll>0,'R1 短屏设备展开后实际滚动至最后一张卡');
    await revealR1('[aria-controls="deviceBody"]');
    await clickR1('[aria-controls="deviceBody"]');
    await waitFor(`!document.getElementById('deviceBody').classList.contains('open')`,'R1 设备卡再次收起');
    await settleR1('R1 设备卡收起动画完成');
    assert.equal(await evaluate(`document.querySelector('[aria-controls="deviceBody"]').getAttribute('aria-expanded')`),'false','R1 再次收起 aria');
    assert.equal(await evaluate(`document.getElementById('deviceBody').getBoundingClientRect().height`),0,'R1 设备卡收起内容隐藏');
    for (const [id,title] of cardsR1) {
      const scroll = await openR1(id,title);
      if (height===640&&id==='sceneToolsEntry') assert(scroll>0,'R1 短屏设备收起后实际滚动至最后一张卡');
    }
    for (const i of [0,6,7]) await openR1(...cardsR1[i]);
    await revealR1('#sceneGameEntry');
    await clickR1('#sceneGameEntry');
    await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle').textContent==='游戏场景'`,'打开游戏详情');
    await evaluate(`document.querySelector('#xjSheetBody button[onclick="openAppPicker()"]').scrollIntoView({block:'center'})`);
    await clickR1('#xjSheetBody button[onclick="openAppPicker()"]');
    await waitFor(`document.getElementById('appPickerDialog')`,'已安装应用选择层已显示');
    assert.equal(await evaluate(`modalLockCount`),2,'应用选择与详情分别持锁');
    assert.equal(await evaluate(`document.getElementById('xjSheet').inert`),true,'选择应用时隔离详情');
    await clickR1('#appPickerDialog .btn.secondary');
    await waitFor(`!document.getElementById('appPickerDialog')`,'正常关闭应用选择');
    assert.equal(await evaluate(`modalLockCount`),1,'关闭选择后保留详情锁');
    assert.equal(await evaluate(`document.activeElement?.getAttribute('onclick')`),'openAppPicker()','焦点回到应用选择入口');
    await evaluate(`localStorage.removeItem('ht_show_sys_apps');installedAppsCache=null`);
    const pickerBeforeSettings=await evaluate('__fixture.settings');
    const pickerBeforeBridge=await evaluate('__fixture.stableCalls.length');
    await clickVisibleControl('从已安装应用选择','R2 通过可见入口重开应用选择层');
    await waitFor(`document.getElementById('appPickerDialog')&&document.getElementById('appPickerDialog').innerText.includes('com.fixture.picker.game')`,'R2 本地fake应用列表加载');
    const pickerRows=()=>evaluate(`(()=>[...document.querySelectorAll('#appPickerDialog button[aria-pressed]')].map(button=>({label:button.getAttribute('aria-label'),pressed:button.getAttribute('aria-pressed'),disabled:button.disabled,minHeight:button.getBoundingClientRect().height})))()`);
    let appRows=await pickerRows();
    assert.equal(appRows.some(item=>item.label.includes('com.fixture.picker.game')&&item.minHeight>=44),true,'R2 用户应用由本地fake夹具返回且命中区至少44px');
    assert.equal(appRows.some(item=>item.label.includes('com.fixture.picker.other')),true,'R2 fake列表包含另一个用户应用');
    assert.equal(appRows.some(item=>item.label.includes('com.fixture.picker.system')),false,'R2 默认应用选择排除系统应用');
    await evaluate(`(()=>{const e=document.querySelector('#appPickerDialog input[aria-label="搜索应用名或包名"]');e.value='com.fixture.picker.other';e.dispatchEvent(new Event('input',{bubbles:true}))})()`);
    appRows=await pickerRows();
    assert.equal(appRows.length,1,'R2 应用搜索结果数量');
    assert(appRows[0].label.includes('com.fixture.picker.other'),'R2 应用搜索准确筛选包名');
    await clickR1('#appPickerDialog button[aria-label*="com.fixture.picker.other"]');
    assert.equal(await evaluate(`document.querySelector('#appPickerDialog button[aria-pressed][aria-label*="com.fixture.picker.other"]')?.getAttribute('aria-pressed')`),'true','R2 点击可见应用行设置选择状态');
    assert.equal(await evaluate(`document.querySelector('#appPickerDialog .btn:not(.secondary)')?.textContent`),'添加所选 (1)','R2 选择应用后可见提交按钮启用');
    await evaluate(`document.querySelector('#appPickerDialog input[aria-label="搜索应用名或包名"]').value='';document.querySelector('#appPickerDialog input[aria-label="搜索应用名或包名"]').dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#appPickerDialog input[aria-label="显示系统应用"]').click()`);
    assert.equal(await evaluate(`document.querySelector('#appPickerDialog input[aria-label="显示系统应用"]').checked`),true,'R2 切换系统应用范围');
    await waitFor(`document.querySelector('#appPickerDialog button[aria-pressed][aria-label*="com.fixture.picker.system"]')`,'R2 系统应用列表来自本地fixture');
    assert.equal(await evaluate(`document.querySelector('#appPickerDialog button[aria-pressed][aria-label*="com.fixture.picker.other"]')?.getAttribute('aria-pressed')`),'false','R2 切换系统应用范围清除先前选择');
    await clickR1('#appPickerDialog button[aria-label*="com.fixture.picker.other"]');
    await clickR1('#appPickerDialog button[aria-label*="com.fixture.picker.system"]');
    assert.equal(await evaluate(`document.querySelector('#appPickerDialog .btn:not(.secondary)')?.textContent`),'添加所选 (2)','R2 系统与普通应用可多选');
    await clickVisibleText('#appPickerDialog button','添加所选 (2)','R2 保存所选应用至游戏草稿');
    await waitFor(`!document.getElementById('appPickerDialog')`,'R2 选择结果回游戏父详情');
    assert.equal(await evaluate(`activeGameApps().includes('com.fixture.picker.other')&&activeGameApps().includes('com.fixture.picker.system')`),true,'R2 应用选择提交到游戏列表草稿');
    assert.deepEqual(await evaluate('__fixture.settings'),pickerBeforeSettings,'R2 选应用仍须由游戏父层保存，不提前写设置');
    assert.equal(await evaluate(`__fixture.stableCalls.length> ${pickerBeforeBridge}`),true,'R2 应用选择只增加本地列表fixture桥调用');
    await clickR2Button('取消','R2 取消已选择应用的游戏草稿');
    await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R2 取消游戏草稿并丢弃已选择应用');
    assert.deepEqual(await evaluate('__fixture.settings'),pickerBeforeSettings,'R2 取消选应用后的游戏层保持配置不变');
    await waitFor(`document.getElementById('page-scene').classList.contains('active')&&!document.getElementById('xjSheet').style.display.includes('flex')`,'R2 取消游戏父层后留在场景页');
    await clickR1('.tab[data-page=console]');
    await waitFor(`document.getElementById('page-console').classList.contains('active')`,'R1 返回主页');
    await settleR1('R1 返回主页切换动画完成');
  }
  await command('Emulation.setDeviceMetricsOverride', {width:412,height:915,deviceScaleFactor:1,mobile:true});
  await waitFor(`innerWidth===412&&innerHeight===915`,'R1 恢复后续测试视口');
  await clickR1('.tab[data-page=scene]');
  await waitFor(`document.getElementById('page-scene').classList.contains('active')`,'R2 可见详情验收前进入场景');
  const visibleDetailCases=[
    ['sceneThermalEntry','温控设置',['模块总开关','普通场景温控','取消','应用档位']],
    ['sceneChargeEntry','充电场景',['亮屏档位','息屏档位','定时切换','时段档位','取消','保存策略']],
    ['scenePowerEntry','充电功率',['功率预设','自定义','5–120 W','设定功率','实时功率','取消','应用功率']],
    ['sceneGameEntry','游戏场景',['游戏温控档位','锁定刷新率','游戏应用列表','手动添加包名','从已安装应用选择','保存游戏设置']],
    ['sceneBypassEntry','旁路充电',['手动旁路','游戏时旁路供电','开启温度','旁路电流','取消','保存旁路规则']],
    ['sceneBatteryEntry','电池管理',['电池状态','电池设置','循环次数伪装','设置']]
  ];
  for(const [id,title,required] of visibleDetailCases){
    await revealR1('#'+id);
    await clickR1('#'+id);
    await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent===${JSON.stringify(title)}`,'R2 从可见卡片打开'+title);
    const text=await evaluate(`document.getElementById('xjSheetBody').innerText`);
    for(const label of required)assert(text.includes(label),'R2 '+title+'详情可见入口/字段：'+label+'；xjSheetBody.innerText='+JSON.stringify(text)+'；card='+id);
    const cancelAvailable=await evaluate(`(()=>[...document.querySelectorAll('#xjSheet button')].some(e=>e.textContent.trim()==='取消'&&e.getBoundingClientRect().width>0))()`);
    if(required.includes('取消'))assert.equal(cancelAvailable,true,'R2 '+title+'详情具有可见取消路径');
    if(title==='电池管理'){
      await waitFor(`document.getElementById('batteryCycleReading')?.textContent==='—'&&document.getElementById('batteryHealthReading')?.textContent==='96.2%'`,'R2 电池详情已读取健康度，缺少 cycle_real 时不采用 cycle=42');
      const batteryStatus=await evaluate(`(()=>[...[...document.querySelectorAll('#xjSheetBody .battery-detail .detail-card')][0].querySelectorAll('.pref')].map(row=>({field:row.querySelector('.pref-title')?.textContent.trim(),description:row.querySelector('.pref-desc')?.textContent.trim()||'',value:row.querySelector('.reading-value')?.textContent.trim()})))()`);
      assert.deepEqual(batteryStatus,[{field:'循环次数',description:'读取电量计独立计数，无法读取时显示 —',value:'—'},{field:'电池健康度',description:'',value:'96.2%'},{field:'充满容量',description:'',value:'5000 mAh'}],'R2 电池详情保留未知循环、健康度和满充容量三项读数');
    }
    await clickR1('#xjSheetBox button[aria-label="返回场景"]');
    await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R2 关闭'+title+'返回可见场景入口');
  }
  const thermalBeforeVisibleSwitch=await evaluate('__fixture.settings');
  const thermalSwitchApplyBefore=await applyCount(),thermalSwitchWritesBefore=await configWriteCount();
  await openR2Detail('sceneThermalEntry','温控设置','F06/F07 可见父页温控详情开关');
  await clickR2Control('#masterControl','F06 点击可见模块总开关');
  assert.equal(await evaluate(`document.getElementById('enabled').checked`),false,'F06 温控总开关状态进入详情草稿');
  assert.equal(await evaluate(`document.getElementById('defaultModeChips').getAttribute('aria-disabled')`),'true','F06 模块关闭时默认档位明确禁用');
  assert.deepEqual(await evaluate('__fixture.settings'),thermalBeforeVisibleSwitch,'F06 总开关未点应用前只更新草稿');
  await clickR2Button('取消','F06 取消模块总开关草稿');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F06 取消关闭详情');
  await assertR2DraftUnwritten(thermalBeforeVisibleSwitch,thermalSwitchApplyBefore,thermalSwitchWritesBefore,'F06 关闭开关后取消');
  await openR2Detail('sceneThermalEntry','温控设置','F06 重开后确认取消回滚');
  assert.equal(await evaluate(`document.getElementById('enabled').checked`),thermalBeforeVisibleSwitch.enabled,'F06 取消后重开恢复已保存总开关');
  assert.equal(await evaluate(`document.querySelector('#defaultModeChips .chip.active span')?.textContent.trim()`),({default:'系统默认',unlimited:'无限制',level_1:'一档',level_2:'二档',level_3:'三档',level_4:'四档',level_5:'五档'})[thermalBeforeVisibleSwitch.default_mode],'F06 取消后重开恢复默认档位');
  await clickR2Choice('#defaultModeChips','系统默认','F07 修改可见普通场景默认档位');
  assert.equal(await evaluate(`document.getElementById('enabled').checked`),true,'F07 启用态可编辑普通场景默认档位');
  assert.deepEqual(await evaluate('__fixture.settings'),thermalBeforeVisibleSwitch,'F07 档位选择仅更新父详情draft');
  await clickR2Button('应用档位','F07 应用系统默认档位');
  await waitFor(`__fixture.settings.enabled===true&&__fixture.settings.default_mode==='default'`,'F07 成功保存系统默认档位');
  await waitApply(thermalSwitchApplyBefore+1);
  assert.deepEqual(await evaluate('__fixture.settings'),{...thermalBeforeVisibleSwitch,enabled:true,default_mode:'default'},'F07 按父详情应用完整合并settings');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F07 保存成功后关闭详情');
  await openR2Detail('sceneThermalEntry','温控设置','F07 保存后重新打开详情修改总开关');
  await clickR2Control('#masterControl','F07 关闭可见温控总开关草稿');
  assert.equal(await evaluate(`document.getElementById('defaultModeChips').getAttribute('aria-disabled')`),'true','F07 温控关闭时不再允许修改默认档位');
  assert.deepEqual(await evaluate('__fixture.settings'),{...thermalBeforeVisibleSwitch,enabled:true,default_mode:'default'},'F07 关闭总开关时只更新草稿');
  await clickR2Button('应用档位','F07 保存关闭总开关');
  await waitFor(`__fixture.settings.enabled===false&&__fixture.settings.default_mode==='default'`,'F07 保存关闭开关并保留档位');
  await waitApply(thermalSwitchApplyBefore+2);
  await openR2Detail('sceneThermalEntry','温控设置','F07 保存关闭后重开');
  assert.equal(await evaluate(`document.getElementById('enabled').checked`),false,'F07 总开关关闭结果重开回显');
  assert.equal(await evaluate(`document.querySelector('#defaultModeChips .chip.active span')?.textContent.trim()`),'系统默认','F07 系统默认档位重开回显');
  await clickR2Control('#masterControl','F07 恢复可见温控总开关');
  await clickR2Button('应用档位','F07 保存重新启用总开关');
  await waitFor(`__fixture.settings.enabled===true&&__fixture.settings.default_mode==='default'`,'F07 总开关恢复成功');
  await waitApply(thermalSwitchApplyBefore+3);
  assert.deepEqual(await evaluate('__fixture.settings'),{...thermalBeforeVisibleSwitch,enabled:true,default_mode:'default'},'F07 保存恢复开关不覆盖其它settings');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F07 恢复开关保存成功后关闭详情');
  await openR2Detail('sceneThermalEntry','温控设置','R2 从可见卡片开启温控失败/重试流程');
  const beforeThermalDraft=await evaluate(`__fixture.settings.default_mode`);
  await clickVisibleControl('五档','R2 温控详情选择草稿');
  assert.equal(await evaluate(`__fixture.settings.default_mode`),beforeThermalDraft,'R2 温控选档仅修改草稿');
  await clickVisibleText('#xjSheet button','取消','R2 温控取消草稿');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R2 温控取消关闭详情');
  assert.equal(await evaluate(`__fixture.settings.default_mode`),beforeThermalDraft,'R2 温控取消后配置不变');
  await clickR1('#sceneThermalEntry');
  await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent==='温控设置'`,'R2 温控取消后重开详情');
  assert.equal(await evaluate(`document.querySelector('#xjSheetBody .chip.active span')?.textContent`),({default:'系统默认',unlimited:'无限制',level_1:'一档',level_2:'二档',level_3:'三档',level_4:'四档',level_5:'五档'})[beforeThermalDraft],'R2 温控重开恢复原选档');
  const thermalApplyBefore=await applyCount();
  await clickVisibleControl('五档','R2 温控重开后选择五档');
  await evaluate(`__fixture.failWrite()`);
  await clickVisibleText('#xjSheet button','应用档位','R2 温控写入失败');
  await waitFor(`document.getElementById('snackbar').textContent.includes('失败')&&[...document.querySelectorAll('#xjSheet button')].some(e=>e.textContent.trim()==='重试')`,'R2 温控失败保留详情并显示重试');
  assert.equal(await evaluate(`__fixture.settings.default_mode`),beforeThermalDraft,'R2 温控失败保留已保存配置');
  assert.equal(await applyCount(),thermalApplyBefore,'R2 温控失败不得触发 apply');
  await clickVisibleText('#xjSheet button','重试','R2 温控失败后重试');
  await waitFor(`__fixture.settings.default_mode==='level_5'`,'R2 温控重试保存成功');
  await waitApply(thermalApplyBefore+1);
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R2 温控重试成功后关闭详情');
  await openR2Detail('sceneThermalEntry','温控设置','R2 温控成功后重新打开详情');
  assert.equal(await evaluate(`document.querySelector('#xjSheetBody .chip.active span')?.textContent`),'五档','R2 温控重开回显成功值');
  await clickR1('#xjSheetBox button[aria-label="返回场景"]');
  const chargeModeName={default:'系统默认',unlimited:'无限制',level_1:'一档',level_2:'二档',level_3:'三档',level_4:'四档',level_5:'五档'};
  await openR2Detail('sceneChargeEntry','充电场景','R2 充电策略草稿');
  const chargeBefore=await evaluate('__fixture.settings');
  let chargeApplyBefore=await applyCount(),chargeWritesBefore=await configWriteCount();
  const chargeDraftControlsBefore=await sceneControlState();
  const controlsChargeOff={...chargeDraftControlsBefore,charge:{...chargeDraftControlsBefore.charge,levelsDisabled:true,sleepLevelsDisabled:true,startDisabled:true,endDisabled:true,timeLevelDisabled:true}};
  await clickR2Control('#xjSheetBody .expand-inner > .pref:first-child','F08 详情内暂关充电策略');
  assert.equal(await evaluate(`document.getElementById('charge_mode').checked`),false,'F08 关闭策略只改变父详情草稿');
  assert.deepEqual(await sceneControlState(),controlsChargeOff,'F08 关闭草稿禁用亮息档位/时段控件并保留开关');
  await assertR2DraftUnwritten(chargeBefore,chargeApplyBefore,chargeWritesBefore,'F08 关闭充电场景仅保存在父详情草稿');
  await clickR2Control('#xjSheetBody .expand-inner > .pref:first-child','F08 恢复充电策略草稿');
  assert.deepEqual(await sceneControlState(),chargeDraftControlsBefore,'F08 重新开启保留原档位和时段操作状态');
  await assertR2DraftUnwritten(chargeBefore,chargeApplyBefore,chargeWritesBefore,'F08 重新开启未提前写入');
  await chooseChargeLevel('on','二档','R2 充电取消前亮屏档位');
  await chooseChargeLevel('off','三档','R2 充电取消前息屏档位');
  await setR2Input('#time_start',22,'change','R2 充电取消前开始时段');
  await setR2Input('#time_end',6,'change','R2 充电取消前结束时段');
  await chooseChargeLevel('level','四档','R2 充电取消前时段档位');
  await assertR2DraftUnwritten(chargeBefore,chargeApplyBefore,chargeWritesBefore,'R2 充电档位/时段草稿');
  await clickR2Button('取消','R2 充电取消草稿');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R2 充电取消关闭详情');
  await assertR2DraftUnwritten(chargeBefore,chargeApplyBefore,chargeWritesBefore,'R2 充电取消');
  await openR2Detail('sceneChargeEntry','充电场景','R2 充电取消后重开');
  assert.deepEqual(await evaluate(`({on:document.querySelector('#chargeLevelChips .chip.active span')?.textContent.trim(),off:document.querySelector('#sleepLevelChips .chip.active span')?.textContent.trim(),start:document.getElementById('time_start').value,end:document.getElementById('time_end').value,level:document.getElementById('time_level').value})`),
    {on:chargeModeName[chargeBefore.charge_level],off:chargeModeName[chargeBefore.sleep_level],start:String(chargeBefore.time_start),end:String(chargeBefore.time_end),level:chargeBefore.time_level},'R2 充电取消后重开恢复原档位与时段');
  await chooseChargeLevel('on','系统默认','R2 充电失败前亮屏系统默认');
  await chooseChargeLevel('off','二档','R2 充电失败前息屏档位');
  await setR2Input('#time_start',23,'change','F08 开始时刻最大边界23');
  await setR2Input('#time_end',0,'change','F08 结束时刻最小边界0');
  await chooseChargeLevel('level','四档','F08 跨午夜时段档位');
  assert.equal(await evaluate(`document.getElementById('chargeScheduleNote').textContent.includes('次日')`),true,'F08 真实可见开始23至结束0明确跨午夜');
  const chargeDraftAtBoundary=await evaluate(`({start:document.getElementById('time_start').value,end:document.getElementById('time_end').value,level:document.getElementById('chargeTimeLevelButton').textContent.trim()})`);
  assert.deepEqual(chargeDraftAtBoundary,{start:'23',end:'0',level:'四档 ›'},'F08 visible档位选择立即回父层且保留时段草稿');
  await setR2Input('#time_start',8,'change','F08 相同起止时间开始');
  await setR2Input('#time_end',8,'change','F08 相同起止时间结束');
  assert.equal(await evaluate(`document.getElementById('chargeScheduleNote').textContent`),'起止时间相同，定时切换已关闭。','F08 相同起止时段在详情内说明关闭；不是绕过边界');
  await assertR2DraftUnwritten(chargeBefore,chargeApplyBefore,chargeWritesBefore,'F08 跨午夜/同起止边界保持草稿');
  await chooseChargeLevel('on','五档','R2 充电失败前亮屏档位');
  await chooseChargeLevel('off','二档','R2 充电失败前息屏档位');
  await setR2Input('#time_start',21,'change','R2 充电失败前开始时段');
  await setR2Input('#time_end',7,'change','R2 充电失败前结束时段');
  await chooseChargeLevel('level','三档','R2 充电失败前时段档位');
  await evaluate('__fixture.failWrite()');
  await clickR2Button('保存策略','R2 充电策略写入失败');
  await waitFor(`document.getElementById('xjSheet').style.display!=='none'&&document.getElementById('applyChargeDraftButton')?.textContent.trim()==='重试'`,'R2 充电保存失败保留详情与重试按钮');
  await assertR2SaveFailed(chargeBefore,chargeApplyBefore,chargeWritesBefore,'R2 充电保存失败');
  assert.deepEqual(await evaluate(`({on:document.querySelector('#chargeLevelChips .chip.active span')?.textContent.trim(),off:document.querySelector('#sleepLevelChips .chip.active span')?.textContent.trim(),start:document.getElementById('time_start').value,end:document.getElementById('time_end').value,level:document.getElementById('time_level').value})`),
    {on:'五档',off:'二档',start:'21',end:'7',level:'level_3'},'R2 充电失败保留全套待保存草稿');
  await clickR2Button('重试','R2 充电失败后重试');
  const chargeSaved={...chargeBefore,charge_level:'level_5',sleep_level:'level_2',time_start:21,time_end:7,time_level:'level_3'};
  await waitFor(`__fixture.settings.charge_level==='level_5'&&__fixture.settings.sleep_level==='level_2'&&__fixture.settings.time_start===21&&__fixture.settings.time_end===7&&__fixture.settings.time_level==='level_3'`,'R2 充电重试保存成功');
  await waitApply(chargeApplyBefore+1);
  assert.deepEqual(await evaluate('__fixture.settings'),chargeSaved,'R2 充电重试按原 settings 映射保存并保留其他字段');
  await openR2Detail('sceneChargeEntry','充电场景','R2 充电成功后重开');
  assert.deepEqual(await evaluate(`({on:document.querySelector('#chargeLevelChips .chip.active span')?.textContent.trim(),off:document.querySelector('#sleepLevelChips .chip.active span')?.textContent.trim(),start:document.getElementById('time_start').value,end:document.getElementById('time_end').value,level:document.getElementById('time_level').value})`),
    {on:'五档',off:'二档',start:'21',end:'7',level:'level_3'},'R2 充电成功后回显全部保存值');
  const rapidChargeBefore=await evaluate('__fixture.settings');
  const rapidChargeApplyBefore=await applyCount(),rapidChargeWritesBefore=await configWriteCount();
  await chooseChargeLevel('on','系统默认','F08 快速修改亮屏系统默认档位');
  await chooseChargeLevel('on','三档','F08 连续调整亮屏档位中间值');
  await chooseChargeLevel('on','五档','F08 连续调整亮屏档位最终值');
  await chooseChargeLevel('off','四档','F08 连续调整息屏档位中间值');
  await chooseChargeLevel('off','二档','F08 连续调整息屏档位最终值');
  await setR2Input('#time_start',22,'change','F08 快速修改开始时间首值');
  await setR2Input('#time_start',23,'change','F08 快速修改开始时间中间值');
  await setR2Input('#time_start',22,'change','F08 快速修改开始时间最终值');
  await setR2Input('#time_end',5,'change','F08 快速修改结束时间首值');
  await setR2Input('#time_end',4,'change','F08 快速修改结束时间最终值');
  await chooseChargeLevel('level','二档','F08 连续调整时段档位中间值');
  await chooseChargeLevel('level','三档','F08 连续调整时段档位最终值');
  await assertR2DraftUnwritten(rapidChargeBefore,rapidChargeApplyBefore,rapidChargeWritesBefore,'F08 亮息/时段连续修改仍仅为父详情草稿');
  await clickR2Button('保存策略','F08 保存最后一次连续修改的亮息与定时状态');
  const rapidChargeSaved={...rapidChargeBefore,charge_level:'level_5',sleep_level:'level_2',time_start:22,time_end:4,time_level:'level_3'};
  await waitFor(`__fixture.settings.charge_level==='level_5'&&__fixture.settings.sleep_level==='level_2'&&__fixture.settings.time_start===22&&__fixture.settings.time_end===4&&__fixture.settings.time_level==='level_3'`,'F08 连续草稿保存原子回写最新值');
  await waitApply(rapidChargeApplyBefore+1);
  assert.deepEqual(await evaluate('__fixture.settings'),rapidChargeSaved,'F08 连续编辑一次提交全部最终值并保留未知键');
  await openR2Detail('sceneChargeEntry','充电场景','F08 连续保存后重开确认所有值');
  assert.deepEqual(await evaluate(`({on:document.querySelector('#chargeLevelChips .chip.active span')?.textContent.trim(),off:document.querySelector('#sleepLevelChips .chip.active span')?.textContent.trim(),start:document.getElementById('time_start').value,end:document.getElementById('time_end').value,level:document.getElementById('time_level').value})`),{on:'五档',off:'二档',start:'22',end:'4',level:'level_3'},'F08 同层开关、档位及时间重开回显本次实际保存值');
  await closeR2Detail('F08 连续保存回显');

  await evaluate(`__fixture.setStatus({temp:369,mode:'level_3',status:'Charging',voltage:4200000,current:-2000000,capacity:73,bypass:'0',guard:'0'});refreshStatus()`);
  await waitFor(`document.getElementById('powerRealtimeW')?.textContent==='8.4 W'`,'R2 固定 fake status 实时功率为 8.4 W');
  await openR2Detail('scenePowerEntry','充电功率','R2 功率草稿');
  const powerBefore=await evaluate('__fixture.settings');
  const powerReal='8.4 W';
  const readPowerDraft=()=>evaluate(`({
    mode:document.querySelector('#powerModeChips .chip.active span')?.textContent.trim(),
    watts:document.getElementById('power_custom_w').value,slider:document.getElementById('powerRange').value,
    draft:document.getElementById('powerDraftWatts').textContent.trim(),real:document.getElementById('powerRealtimeW').textContent.trim()
  })`);
  const savedPreset={mode:'90W',watts:String(powerBefore.power_custom_w),slider:'90',draft:'90 W',real:powerReal};
  const custom45={mode:'自定义',watts:'45',slider:'45',draft:'45 W',real:powerReal};
  assert.deepEqual([powerBefore.power_mode,powerBefore.power_custom_w],['p90',77],'R2 已保存预设与自定义瓦数不同');
  assert.deepEqual(await readPowerDraft(),savedPreset,'R2 打开功率时滑块和设定行跟随已保存的 90W 预设');
  assert.deepEqual(await evaluate(`(()=>{const e=document.getElementById('powerRange');return {type:e.type,min:e.min,max:e.max,step:e.step,name:e.getAttribute('aria-label')}})()`),{type:'range',min:'5',max:'120',step:'1',name:'自定义充电功率'},'R2 功率使用真实5–120W步长1滑块');
  const powerApplyBefore=await applyCount(),powerWritesBefore=await configWriteCount();
  assert.deepEqual(await evaluate(`[...document.querySelectorAll('#xjSheetBody .info-row .info-lbl')].map(e=>e.textContent.trim())`),['设定功率','实时功率'],'R2 设定功率与实时功率为两条独立可见行');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/config/status.json'))`),true,'R2 实时行由 fake status bridge 响应提供数据');
  assert.equal(await evaluate(`cellReadings.watts`),8.4,'R2 status 响应映射到独立 cellReadings.watts');
  assert.equal(await evaluate(`document.getElementById('powerRealtimeW')?.textContent.trim()`),powerReal,'R2 实时功率行来自 fake status 读数');
  assert.notEqual(Number(powerBefore.power_custom_w),8.4,'R2 fake 实时功率与设置功率不是同一来源/数值');
  await clickR2Choice('#powerModeChips','自定义','R2 功率取消前选择自定义');
  await setR2Input('#powerRange',5,'input','R2 功率自定义滑块最小边界');
  assert.equal(await evaluate(`document.getElementById('powerDraftWatts').textContent.trim()`),'5 W','R2 5W滑块边界同步设定功率');
  await setR2Input('#powerRange',120,'input','R2 功率自定义滑块最大边界');
  assert.equal(await evaluate(`document.getElementById('powerDraftWatts').textContent.trim()`),'120 W','R2 120W滑块边界同步设定功率');
  await setR2Input('#powerRange',45,'input','R2 功率取消前自定义滑块');
  assert.equal(await evaluate(`document.getElementById('powerDraftWatts').textContent.trim()`),'45 W','R2 自定义滑块同步可见设定功率');
  await clickR2Choice('#powerModeChips','67W','R2 功率取消前切换预设');
  assert.deepEqual(await readPowerDraft(),{mode:'67W',watts:'67',slider:'67',draft:'67 W',real:powerReal},'R2 功率预设同步67W设定及滑块，实时8.4W保持独立');
  await assertR2DraftUnwritten(powerBefore,powerApplyBefore,powerWritesBefore,'R2 功率取消前草稿');
  await clickR2Button('取消','R2 功率取消草稿');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R2 功率取消关闭详情');
  await assertR2DraftUnwritten(powerBefore,powerApplyBefore,powerWritesBefore,'R2 功率取消');
  assert.deepEqual(await readPowerDraft(),savedPreset,'R2 取消后模式、滑块和设定行恢复 90W，保留自定义值且不改实时测量值');
  await openR2Detail('scenePowerEntry','充电功率','R2 功率取消后重开');
  assert.deepEqual(await readPowerDraft(),savedPreset,'R2 重开后滑块仍跟随已保存预设，实时行仍独立');
  await clickR2Choice('#powerModeChips','自定义','R2 功率失败前选择自定义');
  assert.deepEqual(await readPowerDraft(),{mode:'自定义',watts:'77',slider:'77',draft:'77 W',real:powerReal},'R2 切回自定义时滑块和设定行恢复已保存的 77W');
  await setR2Input('#powerRange',45,'input','R2 功率失败前自定义滑块');
  assert.equal(await evaluate(`document.getElementById('powerDraftWatts').textContent.trim()`),'45 W','R2 拖回45W自动切自定义且显示设定值');
  await assertR2DraftUnwritten(powerBefore,powerApplyBefore,powerWritesBefore,'R2 功率失败前草稿');
  await evaluate('__fixture.failWrite()');
  await clickR2Button('应用功率','R2 功率写入失败');
  await waitFor(`document.getElementById('xjSheet').style.display!=='none'&&document.getElementById('applyPowerDraftButton')?.textContent.trim()==='重试'`,'R2 功率失败保留详情并提供重试');
  await assertR2SaveFailed(powerBefore,powerApplyBefore,powerWritesBefore,'R2 功率保存失败');
  assert.deepEqual(await readPowerDraft(),custom45,'R2 功率失败保留自定义草稿、滑块位置且实时值不变');
  await clickR2Button('重试','R2 功率失败后重试');
  const powerSaved={...powerBefore,power_mode:'custom',power_custom_w:45};
  await waitFor(`__fixture.settings.power_mode==='custom'&&__fixture.settings.power_custom_w===45`,'R2 功率重试保存成功');
  await waitApply(powerApplyBefore+1);
  assert.deepEqual(await evaluate('__fixture.settings'),powerSaved,'R2 功率成功按原 power_mode/custom_w 映射保存');
  assert.equal(await evaluate(`document.getElementById('powerRealtimeW')?.textContent.trim()`),powerReal,'R2 成功设置功率不重算/覆盖实时读数');
  await openR2Detail('scenePowerEntry','充电功率','R2 功率成功后重开');
  assert.deepEqual(await readPowerDraft(),custom45,'R2 保存后重开回显自定义模式、45W 和滑块位置，实时行仍取 status 值');
  await closeR2Detail('R2 功率成功回显');

  await openR2Detail('sceneGameEntry','游戏场景','R2 游戏草稿');
  const gameBefore=await evaluate('__fixture.settings');
  const gameApplyBefore=await applyCount(),gameWritesBefore=await configWriteCount();
  const gamePackage='com.r2.fixture.game',gameNote='R2 本地备注草稿';
  const gameExpectedApps=[...(gameBefore.game_apps?gameBefore.game_apps.split('|').filter(Boolean):[]),gamePackage];
  const gameLevels=await evaluate(`[...document.querySelectorAll('#gameLevelChips .chip')].map(e=>e.querySelector('span')?.textContent.trim())`);
  assert.deepEqual(gameLevels,['系统默认','无限制','一档','二档','三档','四档','五档'],'F09 真实可见游戏草稿保留baseline七模式顺序');
  const gameNoteKey='ht_game_note_'+gamePackage;
  const gameNoteSelector='#gameAppTags .game-app-item[data-app-pkg="'+gamePackage+'"] .game-app-note-input';
  await evaluate(`localStorage.removeItem(${JSON.stringify(gameNoteKey)})`);
  const makeGameDraft=async(label,fps)=>{
    await clickR2Choice('#gameLevelChips','四档',label+' 游戏温控档位');
    await setR2Input('#game_fps',fps,'change',label+' 刷新率');
    await clickR2Control('#gameManualAddButton',label+' 打开手动包名独立层');
    await waitFor(`document.getElementById('xjNestedSheetTitle')?.textContent==='手动添加包名'`,label+' 手动包名层打开');
    await setR2Input('#newApp','  '+gamePackage+'  ','input',label+' 输入带首尾空格的应用包名');
    await clickR2Control('#addGameAppButton',label+' 添加应用到列表草稿');
    await waitFor(`!document.getElementById('xjNestedSheet')&&document.getElementById('xjSheetTitle')?.textContent==='游戏场景'`,label+' 添加成功只回游戏父详情');
    assert.equal(await evaluate(`document.querySelector('#gameAppTags .game-app-item[data-app-pkg=${JSON.stringify(gamePackage)}]')!==null`),true,label+' 应用列表仅增加草稿项');
    await setR2Input(gameNoteSelector,gameNote,'input',label+' 编辑应用备注草稿');
    assert.equal(await evaluate(`document.querySelector(${JSON.stringify(gameNoteSelector)})?.value`),gameNote,label+' 备注草稿在可见应用项中回显');
    assert.equal(await evaluate(`document.querySelector(${JSON.stringify(gameNoteSelector)})?.getBoundingClientRect().height>0`),true,label+' 已添加应用项后显示可见备注控件');
  };
  const gamePreDraftWrites=await configWriteCount();
  const gamePreDraftApply=await applyCount();
  await clickR2Choice('#gameLevelChips','五档','F09 游戏草稿选择五档');
  await setR2Input('#game_fps',0,'change','F09 FPS=0合法下界');
  assert.equal(await evaluate(`document.getElementById('game_fps').value`),'0','F09 实际可见游戏草稿保留FPS=0');
  assert.deepEqual(await evaluate('__fixture.settings'),gameBefore,'F09 编辑FPS=0尚未保存');
  await assertR2DraftUnwritten(gameBefore,gamePreDraftApply,gamePreDraftWrites,'F09 FPS下界尚未保存');
  await clickR2Button('取消','F09 FPS=0游戏草稿取消');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F09 FPS下界取消关闭详情');
  await assertR2DraftUnwritten(gameBefore,gamePreDraftApply,gamePreDraftWrites,'F09 FPS=0取消');
  await openR2Detail('sceneGameEntry','游戏场景','F09 FPS下界取消后重开');
  assert.equal(await evaluate(`document.getElementById('game_fps').value`),String(gameBefore.game_fps),'F09 FPS下界取消后重开恢复原始保存值');
  await clickR2Choice('#gameLevelChips','五档','F09 游戏取消后重开设置模式草稿');
  const modeSettingsBeforeDraft=await evaluate('__fixture.settings');
  const modeValuesBeforeDraft=await sceneValues();
  const modeControlsBeforeDraft=await sceneControlState();
  const modeApplyBeforeDraft=await applyCount(),modeWritesBeforeDraft=await configWriteCount();
  const clickModeToggle=async(label)=>clickR2Control('#xjSheetBody .expand-inner > .pref:first-child','F09 '+label+' 点击可见游戏策略开关');
  await clickModeToggle('关闭');
  assert.equal(await evaluate(`document.getElementById('game_mode').checked`),false,'F09 关闭游戏策略进入draft');
  const gameModeOffControls=await sceneControlState();
  assert.equal(gameModeOffControls.game.levelsDisabled,true,'F09 游戏关态禁用温控档位');
  assert.equal(gameModeOffControls.game.fpsDisabled,true,'F09 游戏关态禁用FPS输入');
  assert.equal(gameModeOffControls.game.appsDisabled,true,'F09 游戏关态禁用应用列表');
  assert.equal(gameModeOffControls.game.newAppDisabled&&gameModeOffControls.game.addDisabled&&gameModeOffControls.game.pickerDisabled,true,'F09 游戏关态禁用手工和已安装应用入口');
  assert.equal(gameModeOffControls.game.toggleEnabled,true,'F09 游戏总开关在策略关闭时仍可操作');
  assert.deepEqual(await sceneValues(),modeValuesBeforeDraft,'F09 关闭策略保留档位/FPS/应用值');
  await assertR2DraftUnwritten(modeSettingsBeforeDraft,modeApplyBeforeDraft,modeWritesBeforeDraft,'F09 关闭游戏策略草稿');
  await clickModeToggle('重新开启');
  assert.equal(await evaluate(`document.getElementById('game_mode').checked`),true,'F09 游戏总开关可恢复');
  assert.deepEqual(await sceneControlState(),modeControlsBeforeDraft,'F09 恢复开关后控件按原状态启用');
  assert.deepEqual(await sceneValues(),modeValuesBeforeDraft,'F09 切换关开完整保留应用设置草稿');
  await assertR2DraftUnwritten(modeSettingsBeforeDraft,modeApplyBeforeDraft,modeWritesBeforeDraft,'F09 游戏开关关开只留draft');
  await makeGameDraft('R2 游戏取消前',144);
  await assertHitArea('#gameAppTags .game-app-item[data-app-pkg="'+gamePackage+'"] .game-app-del','R2 游戏删除按钮命中区',44,44);
  const deleteIcon=await evaluate(`(()=>{const r=document.querySelector(${JSON.stringify('#gameAppTags .game-app-item[data-app-pkg="'+gamePackage+'"] .game-app-del-mark')})?.getBoundingClientRect();return r?{width:r.width,height:r.height}:null})()`);
  assert.deepEqual(deleteIcon,{width:24,height:24},'R2 游戏删除图标保持24×24视觉大小');
  await assertR2DraftUnwritten(gameBefore,gameApplyBefore,gameWritesBefore,'R2 游戏档位/FPS/应用/备注草稿');
  assert.equal(await evaluate(`localStorage.getItem(${JSON.stringify(gameNoteKey)})`),null,'R2 游戏备注取消前只留内存 draft，不落本地备注缓存');
  await clickR2Button('取消','R2 游戏取消草稿');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R2 游戏取消关闭详情');
  await assertR2DraftUnwritten(gameBefore,gameApplyBefore,gameWritesBefore,'R2 游戏取消');
  assert.equal(await evaluate(`localStorage.getItem(${JSON.stringify(gameNoteKey)})`),null,'R2 游戏取消丢弃未保存备注草稿');
  await openR2Detail('sceneGameEntry','游戏场景','R2 游戏取消后重开');
  assert.deepEqual(await evaluate(`({level:document.querySelector('#gameLevelChips .chip.active span')?.textContent.trim(),fps:document.getElementById('game_fps').value,apps:[...document.querySelectorAll('#gameAppTags .game-app-item')].map(e=>e.dataset.appPkg)})`),
    {level:chargeModeName[gameBefore.game_level],fps:String(gameBefore.game_fps),apps:gameBefore.game_apps?gameBefore.game_apps.split('|').filter(Boolean):[]},'R2 游戏取消后重开恢复原档位/FPS/应用列表');
  await makeGameDraft('R2 游戏失败前',90);
  await evaluate('__fixture.failWrite()');
  await clickR2Button('保存游戏设置','R2 游戏配置写入失败');
  await waitFor(`document.getElementById('xjSheet').style.display!=='none'&&document.getElementById('applyGameDraftButton')?.textContent.trim()==='重试'`,'R2 游戏失败保留详情与重试按钮');
  await assertR2SaveFailed(gameBefore,gameApplyBefore,gameWritesBefore,'R2 游戏保存失败');
  assert.deepEqual(await evaluate(`({level:document.querySelector('#gameLevelChips .chip.active span')?.textContent.trim(),fps:document.getElementById('game_fps').value,apps:[...document.querySelectorAll('#gameAppTags .game-app-item')].map(e=>e.dataset.appPkg),note:document.querySelector(${JSON.stringify(gameNoteSelector)})?.value})`),
    {level:'四档',fps:'90',apps:gameExpectedApps,note:gameNote},'R2 游戏失败保留档位、刷新率、原有+新增应用与备注草稿');
  assert.equal(await evaluate(`localStorage.getItem(${JSON.stringify(gameNoteKey)})`),null,'R2 游戏保存失败不提前提交备注缓存');
  await clickR2Button('重试','R2 游戏失败后重试');
  const gameSaved={...gameBefore,game_level:'level_4',game_fps:90,game_apps:gameExpectedApps.join('|')};
  await waitFor(`__fixture.settings.game_level==='level_4'&&__fixture.settings.game_fps===90&&__fixture.settings.game_apps===${JSON.stringify(gameSaved.game_apps)}`,'R2 游戏重试保存成功');
  await waitApply(gameApplyBefore+1);
  assert.deepEqual(await evaluate('__fixture.settings'),gameSaved,'R2 游戏成功按原 level/FPS/apps 映射保存');
  assert.equal(await evaluate(`localStorage.getItem(${JSON.stringify(gameNoteKey)})`),gameNote,'R2 游戏成功后备注才写入本地缓存');
  await openR2Detail('sceneGameEntry','游戏场景','R2 游戏成功后重开');
  assert.deepEqual(await evaluate(`({level:document.querySelector('#gameLevelChips .chip.active span')?.textContent.trim(),fps:document.getElementById('game_fps').value,apps:[...document.querySelectorAll('#gameAppTags .game-app-item')].map(e=>e.dataset.appPkg),note:document.querySelector(${JSON.stringify(gameNoteSelector)})?.value})`),
    {level:'四档',fps:'90',apps:gameExpectedApps,note:gameNote},'R2 游戏成功后完整回显原有+新增应用与已保存备注');
  const writesBeforeGameLoad=await configWriteCount(),applyBeforeGameLoad=await applyCount();
  await evaluate(`window.__releaseGameLoad=__fixture.gateLoad();window.__gameLoading=load();void 0`);
  await waitFor(`__fixture.loading`,'F09 设置加载真实挂起');
  await setR2Input('#game_fps',60,'change','F09 配置加载时编辑可见FPS草稿');
  await clickR2Button('保存游戏设置','F09 配置加载时应用游戏草稿');
  await waitFor(`document.getElementById('snackbar').textContent.includes('配置加载中')`,'F09 配置加载中拒绝保存');
  assert.deepEqual(await evaluate('__fixture.settings'),gameSaved,'F09 loading期间拒写完整settings');
  assert.equal(await configWriteCount(),writesBeforeGameLoad,'F09 loading期间没有设置临时文件写入');
  assert.equal(await applyCount(),applyBeforeGameLoad,'F09 loading期间不触发apply');
  await evaluate(`__releaseGameLoad();__gameLoading`);
  await waitFor(`settingsLoaded===true`,'F09 真实可见游戏层加载完成');
  assert.equal(await evaluate(`gameDraft.fps`),60,'F09 配置加载完成后保留用户更改的草稿FPS');
  await clickR2Button('重试','F09 加载结束后重试可见游戏设置');
  const gameAfterLoad={...gameSaved,game_fps:60};
  await waitFor(`__fixture.settings.game_fps===60`,'F09 完成加载后最新FPS保存成功');
  await waitApply(applyBeforeGameLoad+1);
  assert.deepEqual(await evaluate('__fixture.settings'),gameAfterLoad,'F09 加载后重试只保存用户最后编辑的游戏字段');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F09 加载后保存成功关闭详情');
  await openR2Detail('sceneGameEntry','游戏场景','F09 加载后保存成功重新打开详情');
  const fpsCeilingBefore=await evaluate('__fixture.settings');
  const fpsCeilingApplyBefore=await applyCount(),fpsCeilingWritesBefore=await configWriteCount();
  await setR2Input('#game_fps',120,'change','F09 游戏刷新率实际最大边界120');
  assert.equal(await evaluate(`document.getElementById('game_fps').value`),'120','F09 游戏FPS输入实际接受120');
  await assertR2DraftUnwritten(fpsCeilingBefore,fpsCeilingApplyBefore,fpsCeilingWritesBefore,'F09 FPS=120应用前仅为draft');
  await clickR2Button('保存游戏设置','F09 保存FPS=120可见游戏设置');
  await waitFor(`__fixture.settings.game_fps===120`,'F09 FPS上界保存成功');
  await waitApply(fpsCeilingApplyBefore+1);
  assert.deepEqual(await evaluate('__fixture.settings'),{...fpsCeilingBefore,game_fps:120},'F09 FPS=120只提交游戏刷新率且保留其它设置');
  await openR2Detail('sceneGameEntry','游戏场景','F09 FPS=120保存后重开');
  assert.equal(await evaluate(`document.getElementById('game_fps').value`),'120','F09 FPS上界持久回显');
  await closeR2Detail('F09 FPS上界回显');

  await openR2Detail('sceneBypassEntry','旁路充电','R2 旁路规则草稿');
  const bypassBefore=await evaluate('__fixture.settings');
  const bypassApplyBefore=await applyCount(),bypassWritesBefore=await configWriteCount();
  assert.equal(await evaluate(`document.getElementById('bypass_manual').checked`),false,'R2 手动旁路即时测试从关闭态开始');
  await revealR2Control('#bypass_manual','R2 手动旁路即时动作');
  await clickVisibleControl('手动旁路','R2 独立手动旁路即时操作');
  await waitFor(`[...document.querySelectorAll('.task-modal button')].some(b=>b.textContent.trim()==='确定开启')`,'R2 手动旁路仍要求独立确认');
  await clickVisibleText('.task-modal button','确定开启','R2 确认手动旁路即时写入');
  await waitFor(`document.getElementById('bypass_manual').checked&&__fixture.calls.some(c=>c.includes('/config/bypass_manual')&&c.startsWith("printf '%s' '1'"))`,'R2 手动旁路确认后立即独立回写状态文件');
  await assertR2DraftUnwritten(bypassBefore,bypassApplyBefore,bypassWritesBefore,'R2 手动旁路即时操作与规则 settings 分离');
  await clickVisibleControl('游戏时旁路供电','R2 旁路取消前关闭游戏旁路草稿');
  assert.equal(await evaluate(`document.getElementById('game_bypass').checked`),false,'R2 游戏旁路开关更新规则草稿');
  await setR2Input('#bypass_temp_on',42,'change','R2 旁路取消前开启温度');
  await setR2Input('#bypass_temp_off',37,'change','R2 旁路取消前关闭温度');
  await setR2Input('#bypass_level',70,'change','R2 旁路取消前电量阈值');
  await setR2Input('#bypass_current_ma',1700,'change','R2 旁路取消前电流');
  await assertR2DraftUnwritten(bypassBefore,bypassApplyBefore,bypassWritesBefore,'R2 旁路所有规则草稿');
  await clickR2Button('取消','R2 旁路规则取消草稿');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'R2 旁路规则取消关闭详情');
  await assertR2DraftUnwritten(bypassBefore,bypassApplyBefore,bypassWritesBefore,'R2 旁路规则取消');
  assert.equal(await evaluate(`document.getElementById('bypass_manual').checked`),true,'R2 规则取消不覆盖已单独即时确认的手动旁路状态');
  await openR2Detail('sceneBypassEntry','旁路充电','R2 旁路取消后重开');
  assert.deepEqual(await evaluate(`({game:document.getElementById('game_bypass').checked,on:document.getElementById('bypass_temp_on').value,off:document.getElementById('bypass_temp_off').value,percent:document.getElementById('bypass_level').value,current:document.getElementById('bypass_current_ma').value})`),
    {game:bypassBefore.game_bypass,on:String(bypassBefore.bypass_temp_on),off:String(bypassBefore.bypass_temp_off),percent:String(bypassBefore.bypass_level),current:String(Math.round(bypassBefore.bypass_current/1000))},'R2 旁路取消后恢复规则草稿原值');
  await clickVisibleControl('游戏时旁路供电','R2 旁路失败前关闭游戏旁路');
  await setR2Input('#bypass_temp_on',45,'change','R2 旁路失败前开启温度');
  await setR2Input('#bypass_temp_off',38,'change','R2 旁路失败前关闭温度');
  await setR2Input('#bypass_level',65,'change','R2 旁路失败前电量阈值');
  await setR2Input('#bypass_current_ma',1600,'change','R2 旁路失败前电流');
  await evaluate('__fixture.failWrite()');
  await clickR2Button('保存旁路规则','R2 旁路规则写入失败');
  await waitFor(`document.getElementById('xjSheet').style.display!=='none'&&document.getElementById('applyBypassDraftButton')?.textContent.trim()==='重试'`,'R2 旁路失败保留详情与重试按钮');
  await assertR2SaveFailed(bypassBefore,bypassApplyBefore,bypassWritesBefore,'R2 旁路规则保存失败');
  assert.deepEqual(await evaluate(`({game:document.getElementById('game_bypass').checked,on:document.getElementById('bypass_temp_on').value,off:document.getElementById('bypass_temp_off').value,percent:document.getElementById('bypass_level').value,current:document.getElementById('bypass_current_ma').value,manual:document.getElementById('bypass_manual').checked})`),
    {game:false,on:'45',off:'38',percent:'65',current:'1600',manual:true},'R2 旁路失败保留游戏开关、条件、电流草稿且手动状态独立');
  await clickR2Button('重试','R2 旁路规则失败后重试');
  const bypassSaved={...bypassBefore,game_bypass:false,bypass_temp_on:45,bypass_temp_off:38,bypass_level:65,bypass_current:1600000};
  await waitFor(`__fixture.settings.game_bypass===false&&__fixture.settings.bypass_temp_on===45&&__fixture.settings.bypass_temp_off===38&&__fixture.settings.bypass_level===65&&__fixture.settings.bypass_current===1600000`,'R2 旁路重试按微安映射保存成功');
  await waitApply(bypassApplyBefore+1);
  assert.deepEqual(await evaluate('__fixture.settings'),bypassSaved,'R2 旁路成功按原阈值及 µA 配置映射保存');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/config/bypass_manual')&&c.startsWith("printf '%s' '1'"))`),true,'R2 保存规则仍保留手动旁路独立即时状态文件');
  await openR2Detail('sceneBypassEntry','旁路充电','R2 旁路成功后重开');
  assert.deepEqual(await evaluate(`({game:document.getElementById('game_bypass').checked,on:document.getElementById('bypass_temp_on').value,off:document.getElementById('bypass_temp_off').value,percent:document.getElementById('bypass_level').value,current:document.getElementById('bypass_current_ma').value,manual:document.getElementById('bypass_manual').checked})`),
    {game:false,on:'45',off:'38',percent:'65',current:'1600',manual:true},'R2 旁路成功后规则与独立手动状态回显');
  await revealR2Control('#bypass_manual','R2 关闭即时手动旁路');
  await clickVisibleControl('手动旁路','R2 关闭手动旁路以恢复后续测试基线');
  await waitFor(`!document.getElementById('bypass_manual').checked&&__fixture.calls.some(c=>c.includes('/config/bypass_manual')&&c.startsWith("printf '%s' '0'"))`,'R2 手动旁路关闭也即时独立写入');
  await closeR2Detail('R2 旁路成功回显');
  await clickR1('.tab[data-page=console]');
  await waitFor(`document.getElementById('page-console').classList.contains('active')`,'R2 可见详情盘点后回主页');
  await clickR1('.tab[data-page=scene]');
  await waitFor(`document.getElementById('page-scene').classList.contains('active')`,'F20 档案确认前进入场景');
  await revealR1('#sceneProfileEntry');
  await clickR1('#sceneProfileEntry');
  const profileModel='fixture-model';
  const profilePath='/data/adb/modules/rezhaletoolbox/assets/profiles/fixture-model.conf';
  const initialProfileText='poll_interval=3\nfg_scan_interval=10\nrestart_cooldown=6\nenable_guard=1\ntemp_guard=600\nlock_conf=1\ncharge_node=\nfuture_profile_key=keep-me\n';
  const profileOverviewRows=()=>evaluate(`(()=>Object.fromEntries(['profileOverviewPoll','profileOverviewForeground','profileOverviewCooldown','profileOverviewGuard','profileOverviewGuardTemp','profileOverviewLock','profileOverviewChargeNode'].map(id=>[id,document.getElementById(id)?.innerText?.trim()||''])))()`);
  const profileFiles=()=>evaluate(`__fixture.profileFiles`);
  const profileText=()=>evaluate(`__fixture.profileFiles[${JSON.stringify(profilePath)}]||''`);
  await evaluate(`initProfileSub()`);
  const defaultOverview=await profileOverviewRows();
  assert.equal(defaultOverview.profileOverviewPoll,'3 秒','F20 未保存档案使用内置默认轮询间隔和秒单位');
  assert.equal(defaultOverview.profileOverviewForeground,'10 秒','F20 未保存档案使用内置默认前台扫描间隔和秒单位');
  assert.equal(defaultOverview.profileOverviewCooldown,'6 秒','F20 未保存档案使用内置默认重启冷却和秒单位');
  assert.equal(defaultOverview.profileOverviewGuard,'已开启','F20 未保存档案使用内置默认温度守护');
  assert.equal(defaultOverview.profileOverviewGuardTemp,'60.0 ℃','F20 未保存档案使用内置默认守护温度和摄氏单位');
  assert.equal(defaultOverview.profileOverviewLock,'已开启','F20 未保存档案使用内置默认配置锁定');
  assert.equal(defaultOverview.profileOverviewChargeNode,'自动探测','F20 未保存档案默认充电节点明确显示自动探测');
  const defaultSource=await evaluate(`document.getElementById('profileOverviewSource')?.innerText||''`);
  assert(defaultSource.includes('内置默认档案')&&defaultSource.includes('尚未保存'),'F20 明确区分内置默认档案与已保存档案');
  await evaluate(`__fixture.setProfileFile('fixture-model',${JSON.stringify(initialProfileText)});initProfileSub()`);
  const populatedOverview=await profileOverviewRows();
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/assets/profiles/fixture-model.conf')&&c.startsWith('cat '))`),true,'F20 概览通过 Root 桥读取真实机型档案');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/assets/profiles/fixture-model.conf')&&c.includes('[ -s '))`),true,'F20 先检查机型档案文件存在');
  assert.equal(populatedOverview.profileOverviewGuardTemp,'60.0 ℃','F20 概览守护温度来自真实档案并以人类单位显示');
  const profileOverviewText=()=>evaluate(`document.getElementById('profileDetailContent')?.innerText||''`);
  const savedOverviewText=await profileOverviewText();
  assert(savedOverviewText.includes('当前机型档案 · fixture-model'),'F20 概览显示当前机型档案来源');
  assert.equal(savedOverviewText.includes('模拟'),false,'F20 概览不再显示模拟数据标记');
  assert.equal(await profileText(),initialProfileText,'F20 概览只读不改写真实档案文件');
  await evaluate(`__fixture.setProfileFile('fixture-model',${JSON.stringify('enable_guard=0\nlock_conf=0\ncharge_node=\n')});initProfileSub()`);
  const incompleteOverview=await profileOverviewRows();
  for(const id of ['profileOverviewPoll','profileOverviewForeground','profileOverviewCooldown','profileOverviewGuardTemp'])assert.equal(incompleteOverview[id],'—','F20 未知档案字段明确显示破折号：'+id);
  assert.equal(incompleteOverview.profileOverviewGuard,'已关闭','F20 概览关闭状态读自实际档案');
  assert.equal(incompleteOverview.profileOverviewLock,'已关闭','F20 概览配置锁定关闭状态读自实际档案');
  assert.equal(incompleteOverview.profileOverviewChargeNode,'自动探测','F20 不指定充电节点时概览明确显示自动探测');
  await evaluate(`__fixture.setProfileFile('fixture-model',${JSON.stringify('poll_interval=\nfg_scan_interval=bad\nrestart_cooldown=bad\nenable_guard=unknown\ntemp_guard=\nlock_conf=bad\ncharge_node=   \n')});initProfileSub()`);
  const unknownOverview=await profileOverviewRows();
  for(const id of ['profileOverviewPoll','profileOverviewForeground','profileOverviewCooldown','profileOverviewGuard','profileOverviewGuardTemp','profileOverviewLock'])assert.equal(unknownOverview[id],'—','F20 未知字段值显示明确占位：'+id);
  assert.equal(unknownOverview.profileOverviewChargeNode,'自动探测','F20 空白充电节点值显示自动探测');
  await evaluate(`__fixture.setProfileFile('fixture-model',${JSON.stringify(initialProfileText)});initProfileSub()`);
  const profileBridgeBefore=await evaluate(`__fixture.stableCalls.length`);
  const profileFilesBeforeRisk=await profileFiles();
  const profileEditorIsOpen=`(()=>[...document.querySelectorAll('body>div,[role="dialog"],dialog,.xj-sheet')].some(e=>e.textContent.includes('机型档案配置')&&e.querySelectorAll('input[type="number"]').length===4))()`;
  const riskConfirmIsOpen=`(()=>[...document.querySelectorAll('body>div,[role="dialog"],dialog,.xj-sheet')].some(e=>e.textContent.includes(${JSON.stringify(PROFILE_RISK_TEXT)})&&e.querySelector('textarea')) )()`;
  const riskInputExpression=`[...document.querySelectorAll('body>div,[role="dialog"],dialog,.xj-sheet')].find(e=>e.textContent.includes(${JSON.stringify(PROFILE_RISK_TEXT)}))?.querySelector('textarea')`;
  await clickVisibleControl('编辑档案','F20 可见编辑入口');
  await waitFor(`${riskConfirmIsOpen}`,'F20 编辑入口要求高危确认');
  await clickVisibleText('button','取消','F20 取消风险确认');
  await waitFor(`!(${riskConfirmIsOpen})&&!(${profileEditorIsOpen})`,'F20 取消风险确认回详情');
  assert.deepEqual(await profileFiles(),profileFilesBeforeRisk,'F20 取消风险确认不写 profile/risk 文件');
  const enterRiskText=async text=>evaluate(`(()=>{const input=${riskInputExpression};input.value=${JSON.stringify(text)};input.dispatchEvent(new Event('input',{bubbles:true}));[...input.parentElement.querySelectorAll('button')].find(b=>b.textContent==='确认并继续').click()})()`);
  const readyRiskConfirm=async label=>{
    await clickVisibleControl('编辑档案','F20 可见编辑入口');
    await waitFor(`${riskConfirmIsOpen}`,label+' 风险确认打开');
    await evaluate(`__fixture.advanceRiskCountdown()`);
    await waitFor(`(${riskInputExpression})?.disabled===false`,label+' 倒计时后启用输入');
  };
  await readyRiskConfirm('F20 风险标记写入失败');
  await evaluate(`__fixture.failProfileMarker()`);
  await enterRiskText('错误确认文字');
  assert.equal(await evaluate(`${riskConfirmIsOpen}`),true,'F20 错误文字留在风险确认层');
  await enterRiskText(PROFILE_RISK_TEXT);
  await waitFor(`!(${riskConfirmIsOpen})&&!(${profileEditorIsOpen})`,'F20 风险标记写入失败回详情');
  assert.equal(await evaluate(`__fixture.riskMarker`),null,'F20 风险标记写入失败不留确认文件');
  assert.match(await evaluate(`document.getElementById('snackbar').textContent`),/风险确认标记创建失败/,'F20 风险标记失败有反馈');
  await readyRiskConfirm('F20 重试风险确认');
  await enterRiskText(PROFILE_RISK_TEXT);
  await waitFor(`${profileEditorIsOpen}&&!(${riskConfirmIsOpen})`,'F20 再次确认后进入档案编辑');
  assert.equal(await evaluate(`__fixture.riskMarker`),'1','F20 风险确认写入新模块 .1 标记');
  for(const key of ['enable_guard','lock_conf']){
    const selector=`.profile-pill[data-profile-key="${key}"]`;
    await assertHitArea(selector,'F20 '+key+' 开关命中区',48,44);
    const track=await evaluate(`(()=>{const r=document.querySelector(${JSON.stringify(selector+' .profile-pill-track')})?.getBoundingClientRect();return r?{width:r.width,height:r.height}:null})()`);
    assert.deepEqual(track,{width:48,height:28},'F20 '+key+' 保留48×28视觉轨道');
  }
  const profileInputs=()=>evaluate(`(()=>{const modal=[...document.querySelectorAll('body>div,[role="dialog"],dialog,.xj-sheet')].find(e=>e.textContent.includes('机型档案配置')&&e.querySelectorAll('input[type="number"]').length===4);return {numbers:[...modal.querySelectorAll('input[type="number"]')].map(e=>e.value),node:[...modal.querySelectorAll('input[type="text"]')].find(e=>e.parentElement.textContent.includes('充电节点'))?.value}})()`);
  const applyBeforeProfile=await evaluate(`__fixture.applyCalls.length`);
  const initialProfileFiles=await profileFiles();
  const nodeValue=value=>evaluate(`(()=>{const modal=[...document.querySelectorAll('body>div,[role="dialog"],dialog,.xj-sheet')].find(e=>e.textContent.includes('机型档案配置')&&e.querySelectorAll('input[type="number"]').length===4);const e=[...modal.querySelectorAll('input[type="text"]')].find(i=>i.parentElement.textContent.includes('充电节点'));e.value=${JSON.stringify(value)};return e.value})()`);
  assert.deepEqual(await profileInputs(),{numbers:['3','10','6','60'],node:''},'F20 编辑读取真实机型档案');
  for(const invalid of ['/etc/passwd','/sys/class/power_supply/battery/../current_max','/sys/class/power_supply/battery/../../data/adb/modules/x','/sys/class/power_supply/battery/current_max'+String.fromCharCode(10)+'; echo unsafe','/sys/class/power_supply/battery/current_max'+String.fromCharCode(0)]){
    const actual=await nodeValue(invalid);
    if(actual!==invalid){
      assert(!/[\r\n\0]/.test(actual),'F20 浏览器规范化节点输入，未保留控制字符：'+invalid);
      assert.deepEqual(await profileFiles(),initialProfileFiles,'F20 浏览器规范化节点输入期间不写入档案：'+invalid);
      continue;
    }
    await clickVisibleText('button','保存','F20 非法充电节点');
    assert.deepEqual(await profileFiles(),initialProfileFiles,'F20 非法节点不写档案：'+invalid);
    assert.equal(await evaluate(`__fixture.applyCalls.length`),applyBeforeProfile,'F20 非法节点不触发 apply：'+invalid);
    assert.equal((await profileInputs()).node,invalid,'F20 非法节点保留草稿：'+invalid);
    assert.equal(await evaluate(`!![...document.querySelectorAll('body>div input[type="number"]')].length`),true,'F20 非法节点后编辑层保持打开');
  }
  await nodeValue('/sys/class/power_supply/battery/constant_charge_current_max');
  await clickVisibleText('button','预设·均衡','F20 套用均衡预设');
  assert.deepEqual(await profileInputs(),{numbers:['4','4','6','45'],node:'/sys/class/power_supply/battery/constant_charge_current_max'},'F20 预设只改受管字段并保留节点');
  await clickVisibleText('button','恢复默认','F20 恢复默认草稿');
  await waitFor(`(()=>{const m=[...document.querySelectorAll('body>div')].find(e=>e.textContent.includes('机型档案配置')&&e.querySelectorAll('input[type="number"]').length===4);return m&&[...m.querySelectorAll('input[type="number"]')].map(e=>e.value).join(',')==='3,10,6,60'})()`,'F20 从真实 default.conf 恢复默认草稿');
  assert.deepEqual(await profileInputs(),{numbers:['3','10','6','60'],node:''},'F20 恢复默认只修改草稿');
  await clickVisibleText('button','关闭','F20 取消默认草稿');
  await waitFor(`!(${profileEditorIsOpen})`,'F20 取消关闭编辑器');
  await readyRiskConfirm('F20 取消后重开编辑器需确认风险');
  await enterRiskText(PROFILE_RISK_TEXT);
  await waitFor(`${profileEditorIsOpen}&&!(${riskConfirmIsOpen})&&document.body.classList.contains('modal-open')`,'F20 重开编辑器后读取真实值');
  assert.deepEqual(await profileInputs(),{numbers:['3','10','6','60'],node:''},'F20 取消后重开恢复真实档案值');
  await nodeValue('/sys/class/power_supply/battery/constant_charge_current_max');
  await clickVisibleText('button','预设·均衡','F20 重试路径套用均衡预设');
  await evaluate(`__fixture.failProfileWrite()`);
  await clickVisibleText('button','保存','F20 档案写入失败');
  await waitFor(`${profileEditorIsOpen}&&document.getElementById('snackbar').textContent.includes('保存失败')`,'F20 失败保留编辑器与草稿');
  assert.deepEqual(await profileFiles(),initialProfileFiles,'F20 失败不污染真实档案文件');
  assert.deepEqual(await profileInputs(),{numbers:['4','4','6','45'],node:'/sys/class/power_supply/battery/constant_charge_current_max'},'F20 失败后完整保留待保存草稿');
  await clickVisibleText('button','保存','F20 重试成功保存');
  await waitFor(`!(${profileEditorIsOpen})`,'F20 保存成功关闭编辑器');
  const savedProfileText=await profileText();
  for(const expected of ['poll_interval=4','fg_scan_interval=4','restart_cooldown=6','temp_guard=450','charge_node=/sys/class/power_supply/battery/constant_charge_current_max','lock_conf=1','future_profile_key=keep-me'])assert(savedProfileText.includes(expected),'F20 保存真实档案字段：'+expected);
  assert.equal(await evaluate(`__fixture.riskMarker`),'1','F20 风险确认文件保留');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/assets/profiles/fixture-model.conf')&&c.includes('base64 -d'))`),true,'F20 通过 exec/base64 写入真实档案文件');
  assert.equal(await evaluate(`__fixture.applyCalls.length`),applyBeforeProfile,'F20 仅保存档案不误触发 apply');
  await readyRiskConfirm('F20 保存后再次打开档案需确认风险');
  await enterRiskText(PROFILE_RISK_TEXT);
  await waitFor(`${profileEditorIsOpen}&&!(${riskConfirmIsOpen})&&document.body.classList.contains('modal-open')`,'F20 保存后再次打开档案');
  assert.deepEqual(await profileInputs(),{numbers:['4','4','6','45'],node:'/sys/class/power_supply/battery/constant_charge_current_max'},'F20 重开回显已保存真实档案');
  await nodeValue('/sys/class/xm_power/charger/charger_thermal/wired_chg_curr');
  await clickVisibleText('button','保存','F20 保存有效xm_power节点');
  await waitFor(`!(${profileEditorIsOpen})`,'F20 xm_power路径保存成功');
  assert((await profileText()).includes('charge_node=/sys/class/xm_power/charger/charger_thermal/wired_chg_curr'),'F20 接受允许的xm_power节点前缀并落盘');
  const closeProfile=()=>clickVisibleText('button','关闭','F20 关闭档案编辑器');
  await waitFor(`!(${profileEditorIsOpen})&&document.getElementById('xjSheet')?.style.display!=='none'`,'F20 xm_power保存成功后回详情');
  await readyRiskConfirm('F20 stable model 内每次重新编辑仍要求风险确认');
  assert.equal(await evaluate(`${riskConfirmIsOpen}`),true,'F20 同 model 再次编辑也逐次要求风险确认');
  await enterRiskText(PROFILE_RISK_TEXT);
  await waitFor(`${profileEditorIsOpen}&&!(${riskConfirmIsOpen})`,'F20 第二次确认后进入档案编辑器');
  await closeProfile();
  await clickR1('#xjSheetBox button[aria-label="返回场景"]');
  await clickR1('.tab[data-page=console]');
  await waitFor(`document.getElementById('page-console').classList.contains('active')`,'档案验证后回主页');
  const verifyInvalidProfileModel=async(model,label)=>{
    const before=await profileFiles();
    await evaluate(`__fixture.setRuntime({model:${JSON.stringify(model)},market_name:'联测设备不可作为路径键'})`);
    await command('Page.reload',{ignoreCache:true});
    await waitFor(`document.getElementById('devModel')?.textContent==='联测设备不可作为路径键'`,'F20 '+label+' runtime model');
    await skipSplash('F20 '+label+' 重开');
    const bridgeBefore=await evaluate(`__fixture.stableCalls.length`);
    const applyBeforeInvalid=await evaluate(`__fixture.applyCalls.length`);
    assert.equal(await evaluate(`document.getElementById('profileOverviewSource')?.textContent.includes('机型标识不可用')`),true,'F20 '+label+' 概览明确拒绝无效机型标识');
    await clickVisibleText('.tab','场景','F20 '+label+' 场景导航');
    await waitFor(`document.getElementById('page-scene').classList.contains('active')`,'F20 '+label+' 场景页');
    await revealR1('#sceneProfileEntry');
    await clickR1('#sceneProfileEntry');
    await clickVisibleControl('编辑档案','F20 '+label+' 编辑入口');
    await waitFor(`document.getElementById('snackbar').textContent.includes('机型标识不可用，无法保存档案')`,'F20 '+label+' 显示安全拒绝');
    assert.equal(await evaluate(`!!(${profileEditorIsOpen})`),false,'F20 '+label+' 不允许进入编辑器');
    assert.deepEqual(await profileFiles(),before,'F20 '+label+' 不改任何档案文件');
    assert.equal(await evaluate(`__fixture.stableCalls.length`),bridgeBefore,'F20 '+label+' 非法 model 不调用文件桥');
    assert.equal(await evaluate(`__fixture.calls.slice(${bridgeBefore}).some(c=>c.includes('/assets/profiles/')||c.includes('/assets/ui/.1'))`),false,'F20 '+label+' 不请求真实档案路径');
    assert.equal(await evaluate(`__fixture.applyCalls.length`),applyBeforeInvalid,'F20 '+label+' 不触发 apply');
    await clickR1('#xjSheetBox button[aria-label="返回场景"]');
    await clickR1('.tab[data-page=console]');
    await waitFor(`document.getElementById('page-console').classList.contains('active')`,'F20 '+label+' 回主页');
  };
  await verifyInvalidProfileModel('../escape','非法路径 key');
  await verifyInvalidProfileModel('','缺失 model key');

  await clickR1('.tab[data-page=scene]');
  await waitFor(`document.getElementById('page-scene').classList.contains('active')`,'F21 进入场景');
  await revealR1('#sceneToolsEntry');
  await clickR1('#sceneToolsEntry');
  await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent==='高级工具'`,'F21 从场景第四行可见入口打开高级工具');
  const assertUnavailableControlIsInert=async(label)=>{
    const bridgeBefore=await evaluate(`__fixture.stableCalls.length`);
    const settingsBefore=await evaluate(`__fixture.settings`);
    await evaluate(`(()=>{const e=document.getElementById('hyperos4');e.disabled=false;e.checked=true;e.dispatchEvent(new Event('change',{bubbles:true}))})()`);
    await waitFor(`document.getElementById('hyperos4').checked===false` ,label+' 不可用状态拒绝开关变化');
    assert.equal(await evaluate(`__fixture.stableCalls.length`),bridgeBefore,label+' 不调用 exec/root bridge');
    assert.deepEqual(await evaluate(`__fixture.settings`),settingsBefore,label+' 不修改 settings.json');
  };
  const capabilityCountBeforeUnsupported=await evaluate(`__fixture.hyperosCapabilityChecks.length`);
  await evaluate(`__fixture.setHyperOSDetected(false);load()`);
  await waitFor(`document.getElementById('devOS')?.textContent.includes('移植/第三方')&&document.getElementById('hyperos4').disabled&&document.getElementById('hyperos4Status')?.textContent.includes('当前系统未识别为 HyperOS')`,'F21 非 HyperOS 明示不支持并禁用开关');
  assert.equal(await evaluate(`__fixture.hyperosCapabilityChecks.length`),capabilityCountBeforeUnsupported,'F21 非 HyperOS 不执行脚本存在性检查');
  await assertUnavailableControlIsInert('F21 非 HyperOS');
  await evaluate(`__fixture.setHyperOSDetected(true);__fixture.setHyperOSScriptsAvailable(false);load()`);
  await waitFor(`document.getElementById('hyperos4').disabled&&document.getElementById('hyperos4Status')?.textContent.includes('未找到三倍速启停脚本')`,'F21 脚本缺失明确说明原因并禁用开关');
  const missingCapabilityChecks=await evaluate(`__fixture.hyperosCapabilityChecks`);
  assert.equal(missingCapabilityChecks.length,capabilityCountBeforeUnsupported+1,'F21 HyperOS 设备执行一次脚本存在性只读检查');
  assert(missingCapabilityChecks.at(-1).includes('/assets/hyperos/HyperOS-yes')&&missingCapabilityChecks.at(-1).includes('/assets/hyperos/HyperOS-off'),'F21 只检查启停脚本路径，不执行脚本');
  await assertUnavailableControlIsInert('F21 脚本缺失');
  await evaluate(`__fixture.setHyperOSScriptsAvailable(true);__fixture.failHyperOSCapabilityCheck(true);load()`);
  await waitFor(`document.getElementById('hyperos4').disabled&&document.getElementById('hyperos4Status')?.textContent.includes('未能确认系统或组件状态')`,'F21 脚本检查失败说明无法确认并禁用开关');
  await assertUnavailableControlIsInert('F21 检查结果未知');
  await evaluate(`__fixture.failHyperOSCapabilityCheck(false);load()`);
  await waitFor(`!document.getElementById('hyperos4').disabled&&document.getElementById('hyperos4Status')?.textContent.includes('组件检查通过')&&document.getElementById('hyperos4Sub')?.textContent.includes('立即生效')`,'F21 HyperOS且启停脚本可用时才启用真实开关');
  assert.equal(await evaluate(`__fixture.settings.hyperos4`),false,'F21 初始后台 settings hyperos4 关闭');
  const f21ApplyBefore=await evaluate(`__fixture.applyCalls.length`);
  await clickVisibleControl('HyperOS 游戏三倍速','F21 开启真实三倍速');
  await waitFor(`__fixture.settings.hyperos4===true&&__fixture.hyperosProps.support==='true'&&__fixture.hyperosProps.speed==='true'&&__fixture.hyperosScriptCalls.some(c=>c.includes('HyperOS-yes'))`,'F21 三倍速开关写配置并执行 HyperOS-yes');
  await waitApply(f21ApplyBefore+1);
  assert.equal(await evaluate(`document.getElementById('hyperos4').checked`),true,'F21 开启后开关回显');
  assert.match(await evaluate(`document.getElementById('snackbar').textContent`),/已开启.*立即生效/,'F21 开启成功反馈');
  assert.equal(await evaluate(`__fixture.hyperosScriptCalls.some(c=>c.includes('setprop '))`),false,'F21 脚本可用时不使用回退 setprop');
  await clickVisibleControl('HyperOS 游戏三倍速','F21 关闭真实三倍速');
  await waitFor(`__fixture.settings.hyperos4===false&&__fixture.hyperosProps.support==='false'&&__fixture.hyperosScriptCalls.some(c=>c.includes('HyperOS-off'))`,'F21 关闭执行 HyperOS-off 并写配置');
  await waitApply(f21ApplyBefore+2);
  assert.equal(await evaluate(`document.getElementById('hyperos4').checked`),false,'F21 关闭后开关回显');
  await evaluate(`__fixture.failHyperOSRun()`);
  await clickVisibleControl('HyperOS 游戏三倍速','F21 再次开启但芯片写入失败');
  await waitFor(`__fixture.settings.hyperos4===true&&__fixture.hyperosScriptCalls.filter(c=>c.includes('HyperOS-yes')).length>=2`,'F21 属性写入失败仍记录开关并提示');
  assert.equal(await evaluate(`document.getElementById('hyperos4').checked`),true,'F21 属性写入失败保留已保存开关');
  assert.match(await evaluate(`document.getElementById('snackbar').textContent`),/属性未能写入/,'F21 属性写入失败反馈明确');
  await waitApply(f21ApplyBefore+3);
  await evaluate(`closeSheet()`);
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F21 关闭详情');
  await command('Page.reload',{ignoreCache:true});
  await waitFor(`document.getElementById('devModel')?.textContent&&settingsLoaded===true`, 'F21 整页重开');
  await skipSplash('F21 整页重开');
  await waitFor(`__fixture.settings.hyperos4===true&&document.getElementById('hyperos4')?.checked===true&&document.getElementById('hyperos4Status')?.textContent.includes('组件检查通过')`,'F21 真实开关状态经整页重开回显');
  await clickR1('.tab[data-page=scene]');
  await waitFor(`document.getElementById('page-scene').classList.contains('active')`,'F21 重开后进入场景');
  await revealR1('#sceneToolsEntry');
  await clickR1('#sceneToolsEntry');
  await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent==='高级工具'`,'F21 重开后再次进入高级工具');
  assert.equal(await evaluate(`document.getElementById('hyperos4').checked`),true,'F21 再开详情回显真实开关状态');
  await evaluate(`closeSheet()`);
  await clickR1('.tab[data-page=console]');
  await waitFor(`document.getElementById('page-console').classList.contains('active')`,'F21 回主页');

  const externalBeforeAbout=await evaluate(`__fixture.externalOpens.length`);
  const bridgeBeforeAbout=await evaluate(`__fixture.stableCalls.length`);
  await clickR1('.tab[data-page=about]');
  await waitFor(`document.getElementById('page-about').classList.contains('active')`,'F26–F29 从可见底栏进入关于');
  await waitFor(`document.querySelector('#page-about').textContent.includes('运行环境')&&document.querySelector('#page-about').textContent.includes('支持与维护')`,'F26 关于两张分组卡');
  assert.deepEqual(await evaluate(`[...document.querySelectorAll('#page-about .card')].filter(e=>!e.closest('[hidden]')&&e.getBoundingClientRect().width>0&&e.getBoundingClientRect().height>0).map(e=>e.id)`),['aboutEnvironmentCard','aboutSupportCard'],'F26 关于页恰有实际运行环境与支持维护两张分组卡');
  const aboutHeader=await evaluate(`(()=>{const page=document.getElementById('page-about'),bar=page.querySelector('.topbar'),heading=[...page.querySelectorAll('.small-title')].find(e=>e.textContent.trim()==='关于');return {title:bar?.querySelector('h1')?.textContent.trim(),meta:bar?.querySelector('.scene-meta')?.innerText||'',status:bar?.querySelector('.scene-status')?.innerText.trim(),section:page.querySelector('.small-title')?.textContent.trim(),headingAfterTopbar:!!heading&&!!(bar.compareDocumentPosition(heading)&Node.DOCUMENT_POSITION_FOLLOWING)}})()`);
  assert.equal(aboutHeader.title,'热炸了工具箱','F26 关于页复用主标题');
  assert(aboutHeader.meta.includes(version)&&!aboutHeader.meta.includes('模拟'),'F26 关于页复用当前版本且不再显示模拟标记');
  assert.equal(aboutHeader.status,'运行中','F26 关于页复用运行状态');
  assert.equal(aboutHeader.section,'关于','F26 通用顶栏之后保留“关于”页标题');
  assert.equal(aboutHeader.headingAfterTopbar,true,'F26 “关于”页标题位于通用顶栏之后');
  const aboutText=await evaluate(`document.getElementById('page-about').innerText`);
  for(const removed of ['小玖','捐赠','捐赠名单','Telegram','TG频道'])assert.equal(aboutText.includes(removed),false,'F26–F29 不显示已移除入口/内容：'+removed);
  assert.equal(aboutText.includes('QQ'),false,'F26 关于页移除 QQ 社区');  const environmentFields=await evaluate(`[...document.querySelectorAll('#aboutEnvironmentCard .pref')].map(row=>{
    const value=row.querySelector('.about-right');
    return [row.querySelector('.pref-title')?.innerText.trim(),value?.id,value?.innerText.trim()];
  })`);
  assert.deepEqual(environmentFields,[
    ['模块版本','aboutVer',version],['设备型号','aboutDevice',await evaluate('__fixture.runtime.market_name')],
    ['系统版本','aboutOS','HyperOS 2.0 · Android 15'],['Root环境','aboutRoot','FixtureRoot v1']
  ],'F26 运行环境四个字段各一行，回显版本、当前机型、系统与 Root 探测值');
  for(const [label,,value] of environmentFields)assert(aboutText.includes(label)&&aboutText.includes(value),'F26 关于页直接显示 '+label+' 及其值');
  const aboutActions=await evaluate(`(()=>{
    const actions=[...document.querySelectorAll('button,[role="button"],[onclick],a[href]')];
    return {
      environment:actions.filter(e=>e.closest('#aboutEnvironmentCard')||e.textContent.includes('查看环境')||e.getAttribute('onclick')?.includes('showEnvironmentInfo')).map(e=>e.id),
      packages:actions.filter(e=>e.textContent.includes('诊断与日志打包')||e.getAttribute('onclick')?.includes('runDiagnoseScript')).map(e=>[e.id,e.closest('#page-about #aboutSheetsSource[hidden] > #aboutDiagnosticsContent')?.id]),
      support:[...document.querySelectorAll('#aboutSupportCard .pref-title')].map(e=>e.innerText.trim())
    };
  })()`);
  assert.deepEqual(aboutActions.environment,[],'F26 环境字段只读，主页与关于页无重复查看环境入口');
  assert.deepEqual(aboutActions.support,['作者主页','诊断','模块维护'],'F26 支持与维护入口各一处');
  assert.deepEqual(aboutActions.packages,[['aboutModuleDiagnoseEntry','aboutDiagnosticsContent']],'F22 全页仅关于 → 诊断提供日志打包，收起时位于隐藏源容器');
  await clickVisibleControl('作者主页','F26 真实作者主页入口');
  await waitFor(`__fixture.externalLaunches.length===1`,'F26 外部入口通过 am start 启动');
  const launches=await evaluate(`__fixture.externalLaunches`);
  assert(launches.some(c=>c.includes('coolapk.com/u/517965')),'F26 作者主页指向实际作者地址');
  assert.equal(await evaluate(`__fixture.externalOpens.length`),externalBeforeAbout,'F26 外部入口不调用 window.open');
  assert.equal(await evaluate(`location.origin===${JSON.stringify(origin)}`),true,'F26 外部打开不改变本地页面 location');
  assert.equal(await evaluate(`__fixture.stableCalls.length`),bridgeBeforeAbout+1,'F26 作者入口调用一次设备/系统桥');
  assert.deepEqual(blockedExternalRequests,[],'F26–F29 不发起页面网络请求');
  const taskText=()=>evaluate(`document.body.innerText`);
  const visibleLayerSelector='dialog[open],[role="dialog"],.task-modal,.xj-sheet';
  const visibleLayerExpression=text=>`(()=>[...document.querySelectorAll(${JSON.stringify(visibleLayerSelector)})].some(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'&&Number(s.opacity)!==0&&e.innerText.includes(${JSON.stringify(text)})}))()`;
  const waitForVisibleLayer=(text,label)=>waitFor(visibleLayerExpression(text),label);
  const clickVisibleRowAction=async(rootSelector,rowText,actionText,label)=>{
    const point=await evaluate(`(()=>{const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'&&Number(s.opacity)!==0};const controls=[...document.querySelectorAll(${JSON.stringify(rootSelector)})].filter(visible).flatMap(root=>[...root.querySelectorAll('.scene-row,.pref')].filter(row=>row.innerText.includes(${JSON.stringify(rowText)})).flatMap(row=>[...row.querySelectorAll('button,[role="button"],[onclick]')].filter(e=>e.textContent.trim()===${JSON.stringify(actionText)}).map(e=>{const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,hit=document.elementFromPoint(x,y);return{x,y,area:r.width*r.height,visible:visible(e),enabled:!e.disabled&&!e.closest('[inert]'),hit:!!hit&&e.contains(hit)}}))).filter(item=>item.visible&&item.enabled&&item.hit).sort((a,b)=>a.area-b.area);return controls[0]||null})()`);
    assert(point,label+' 可见层级中的行操作存在：'+rowText+' → '+actionText);
    assert.equal(point.enabled,true,label+' 行操作已启用');
    assert.equal(point.hit,true,label+' 行操作中心未被遮挡');
    await command('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});
    await command('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});
  };
  const waitForAbout=label=>waitFor(`document.getElementById('page-about').classList.contains('active')&&modalLockCount===0&&!([...document.querySelectorAll(${JSON.stringify(visibleLayerSelector)})].some(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'&&Number(s.opacity)!==0}))`,label);
  const aboutSheetActions=()=>evaluate(`[...document.querySelectorAll('#xjSheetBody :is(button,[role="button"],[onclick],a[href])')].map(e=>(e.querySelector('.pref-title')||e).innerText.trim())`);
  const openDiagnostics=async(label)=>{
    await clickVisibleControl('诊断',label+' 打开关于页诊断入口');
    await waitForVisibleLayer('诊断',label+' 诊断选择层可见');
    assert.deepEqual(await aboutSheetActions(),['电池诊断','诊断与日志打包','关闭'],label+' 诊断层仅有两项诊断和关闭');
  };
  const openMaintenance=async(label)=>{
    await clickVisibleControl('模块维护',label+' 打开关于页模块维护入口');
    await waitForVisibleLayer('模块维护',label+' 模块维护层可见');
    assert.deepEqual(await aboutSheetActions(),['卸载模块','关闭'],label+' 维护层仅有卸载与关闭，无重复诊断入口');
  };
  const batterySteps=['电池信息','云控状态','云控巡检','DTBO 状态'];
  await openDiagnostics('F22');
  await clickVisibleText('button','关闭','F22 取消诊断选择');
  await waitForAbout('F22 取消诊断选择后回关于页');
  assert.equal(await evaluate(`__fixture.taskEvents.filter(e=>e.kind==='diagnose-start'||e.kind==='uninstall-start').length`),0,'F22 打开与取消诊断选择不执行脚本');
  await openDiagnostics('F22 电池诊断取消');
  await clickVisibleControl('电池诊断','F22 从诊断层进入电池诊断确认');
  await waitForVisibleLayer('开始诊断','F22 电池诊断确认弹层');
  await clickVisibleText('button','取消','F22 取消电池诊断');
  await waitForAbout('F22 取消电池诊断后回关于页');
  assert.equal(await evaluate(`__fixture.taskEvents.some(e=>e.kind==='uninstall-start')`),false,'F22 电池取消不执行卸载/诊断脚本');
  await openDiagnostics('F22 电池诊断失败');
  await clickVisibleControl('电池诊断','F22 从诊断层重开电池诊断');
  await waitForVisibleLayer('开始诊断','F22 重新打开确认');
  await evaluate(`__fixture.failBatteryNext()`);
  await clickVisibleText('button','开始诊断','F22 确认执行电池诊断');
  await waitFor(`document.body.innerText.includes('部分项目失败')&&document.body.innerText.includes('电池信息失败')`,'F22 电池诊断真实脚本失败反馈');
  const batteryFailureText=await taskText();
  for(const step of batterySteps)assert(batteryFailureText.includes(step),'F22 电池诊断继续展示步骤：'+step);
  assert.equal(batteryFailureText.includes('模拟'),false,'F22 电池诊断不再显示模拟任务文案');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/scripts/battery/battery_info.sh'))`),true,'F22 电池诊断调用真实 battery_info.sh');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/scripts/battery/battery_cloud.sh')&&c.includes('check'))`),true,'F22 电池诊断调用真实云控巡检');
  await clickVisibleText('button','关闭','F22 关闭电池诊断失败结果');
  await waitForAbout('F22 关闭电池诊断结果回关于页');
  await openDiagnostics('F22 电池诊断成功');
  await clickVisibleControl('电池诊断','F22 成功诊断可见入口');
  await waitForVisibleLayer('开始诊断','F22 成功诊断确认');
  await clickVisibleText('button','开始诊断','F22 启动成功电池诊断');
  await waitFor(`document.body.innerText.includes('电池诊断完成')&&document.body.innerText.includes('电池温度: 33.2℃')`,'F22 电池诊断真实完成并回显脚本输出');
  const batterySuccessText=await taskText();
  assert.equal(batterySuccessText.includes('模拟'),false,'F22 电池诊断完成不显示模拟');
  const afterSuccessCalls=await evaluate(`__fixture.stableCalls.length`);
  await clickVisibleText('button','关闭','F22 关闭电池诊断成功结果');
  await waitForAbout('F22 关闭成功电池诊断结果回关于页');
  assert.equal(await evaluate(`__fixture.stableCalls.length`),afterSuccessCalls,'F22 关闭诊断结果不再次调用桥');
  await openDiagnostics('F22 模块诊断取消');
  await clickVisibleControl('诊断与日志打包','F22 模块九步诊断确认入口');
  await waitForVisibleLayer('开始打包','F22 九步诊断确认层');
  await clickVisibleText('button','取消','F22 取消九步诊断');
  await waitForAbout('F22 取消九步诊断后回关于页');
  assert.equal(await evaluate(`__fixture.taskEvents.some(e=>e.kind==='diagnose-start')`),false,'F22 取消九步诊断不启动脚本');
  await openDiagnostics('F22 九步失败');
  await clickVisibleControl('诊断与日志打包','F22 九步失败确认入口');
  await waitForVisibleLayer('开始打包','F22 九步失败确认');
  await evaluate(`__fixture.setModuleDiagnosisOutcome('nonzero')`);
  await clickVisibleText('button','开始打包','F22 启动九步失败诊断');
  await waitFor(`document.body.innerText.includes('未生成诊断包')&&document.body.innerText.includes('失败输出')`,'F22 九步诊断失败不宣称成功');
  const moduleFailureText=await taskText();
  assert.equal(moduleFailureText.includes('模拟'),false,'F22 九步诊断失败不显示模拟');
  assert.equal(moduleFailureText.includes('/sdcard/Download/rezhaletoolbox_diag_'),false,'F22 失败时不展示诊断包保存路径');
  assert.equal(await evaluate(`__fixture.taskEvents.some(e=>e.kind==='diagnose-start'&&e.command.includes('diagnose_start.sh'))`),true,'F22 九步失败调用真实 diagnose_start.sh');
  await clickVisibleText('button','关闭','F22 关闭九步失败结果');
  await waitForAbout('F22 关闭九步失败结果回关于页');
  await openDiagnostics('F22 九步成功');
  await clickVisibleControl('诊断与日志打包','F22 九步成功确认入口');
  await waitForVisibleLayer('开始打包','F22 九步成功确认');
  await evaluate(`__fixture.setModuleDiagnosisOutcome('success')`);
  await clickVisibleText('button','开始打包','F22 启动九步成功诊断');
  await waitFor(`document.body.innerText.includes('已生成诊断包')&&document.body.innerText.includes('rezhaletoolbox_diag_20261217_200000.tar.gz')`,'F22 九步诊断成功并展示真实保存路径');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('tail -n 240 /data/local/tmp/rezhaletoolbox_diag.out'))`),true,'F22 九步诊断轮询真实输出文件');
  await clickVisibleText('button','完成','F22 关闭九步成功结果');
  await waitForAbout('F22 关闭九步成功结果回关于页');
  await openMaintenance('F22 维护层入口');
  await clickVisibleText('button','关闭','F22 取消模块维护选择');
  await waitForAbout('F22 取消模块维护选择后回关于页');
  assert.equal(await evaluate(`__fixture.taskEvents.filter(e=>e.kind==='diagnose-start'||e.kind==='uninstall-start').length`),2,'F22 进出维护层不再启动诊断或卸载');
  await openDiagnostics('F22 关闭维护层后重开诊断');
  await clickVisibleControl('诊断与日志打包','F22 仅从关于页诊断层再次进入九步诊断');
  await waitForVisibleLayer('开始打包','F22 重开九步诊断确认');
  await clickVisibleText('button','取消','F22 取消重开的九步诊断');
  await waitForAbout('F22 再次取消九步诊断后回关于页');
  assert.equal(await evaluate(`__fixture.taskEvents.filter(e=>e.kind==='diagnose-start').length`),2,'F22 仅两次确认启动诊断脚本');
  await openMaintenance('F23');
  await clickVisibleControl('卸载模块','F23 从维护层打开卸载确认');
  await waitForVisibleLayer('确定卸载','F23 二次确认层');
  await clickVisibleText('button','取消','F23 取消二次确认');
  await waitForAbout('F23 取消二次确认后回关于页');
  assert.equal(await evaluate(`__fixture.taskEvents.some(e=>e.kind==='uninstall-start')`),false,'F23 取消确认不执行卸载脚本');
  await openMaintenance('F23 执行卸载');
  await clickVisibleControl('卸载模块','F23 重开卸载确认');
  await waitForVisibleLayer('确定卸载','F23 重开二次确认');
  await clickVisibleText('button','确定卸载','F23 确认执行真实卸载脚本');
  await waitFor(`document.body.innerText.includes('卸载完成')&&document.body.innerText.includes('Root 管理器移除标记已写入')`,'F23 收到 action.sh 明确成功状态并反馈页面');
  const uninstallResult=await taskText();
  assert(uninstallResult.includes('停止核心 → 还原原厂温控 → 卸载 APK 与清理模块残留'),'F23 卸载进度明确真实脚本阶段');
  assert.equal(uninstallResult.includes('流程预览'),false,'F23 不再显示模拟预览描述');
  assert.equal(await evaluate(`__fixture.taskEvents.some(e=>e.kind==='uninstall-start'&&e.command.includes('/action.sh'))`),true,'F23 调用真实 uninstall.sh');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes("cat '/data/local/tmp/rezhaletoolbox_uninstall.out'"))`),true,'F23 轮询新命名卸载输出文件');
  await clickVisibleText('button','关闭','F23 关闭卸载结果');
  await waitForAbout('F23 关闭结果后返回关于页');
  assert.equal(await evaluate(`__fixture.taskEvents.filter(e=>e.kind==='uninstall-start').length`),1,'F23 仅完成一次真实卸载流程');
  await clickR1('.tab[data-page=console]');
  await waitFor(`document.getElementById('page-console').classList.contains('active')`,'维护入口测试后返回主页');
  const beforePowerRegressionApply=await applyCount();
  await clickR1('.tab[data-page=scene]');
  await waitFor(`document.getElementById('page-scene').classList.contains('active')`,'F11 再次进入场景页');
  await openR2Detail('scenePowerEntry','充电功率','F11 从场景入口打开功率详情回归');
  const powerToggle='#xjSheetBody .expand-inner > .pref:first-child';
  await clickR2Control(powerToggle,'F11 关闭可见功率控制草稿');
  assert.equal(await evaluate(`document.getElementById('powerControls').getAttribute('aria-disabled')`), 'true', 'F11 关闭功率后禁用预设和滑块');
  await clickR2Button('应用功率','F11 应用关闭功率控制');
  await waitFor(`__fixture.settings.power_on===false`,'F11 关闭功率控制保存成功');
  await waitApply(beforePowerRegressionApply + 1);
  assert.equal(await evaluate(`document.getElementById('scenePowerEntry').disabled`), false, 'F11 支持设备入口可用');
  await openR2Detail('scenePowerEntry','充电功率','F11 关闭后重开详情');
  assert.equal(await evaluate(`document.getElementById('powerModeChips').isConnected`), true, 'F11 复用原功率预设 DOM');
  await clickR2Control(powerToggle,'F11 重新开启可见功率控制草稿');
  await clickR2Choice('#powerModeChips','自定义','F11 选择自定义功率');
  await setR2Input('#powerRange',45,'input','F11 设置自定义45W');
  assert.equal(await evaluate(`document.getElementById('powerDraftWatts').textContent.trim()`),'45 W','F11 45W草稿可见回显');
  await clickR2Button('应用功率','F11 应用自定义45W');
  await waitFor(`__fixture.settings.power_on===true&&__fixture.settings.power_custom_w===45&&__fixture.settings.power_mode==='custom'`,'F11 自定义功率保存成功');
  await waitApply(beforePowerRegressionApply + 2);
  assert.equal(await evaluate(`__fixture.settings.power_custom_w`), 45, 'F11 自定义功率保存');
  assert.equal(await evaluate(`__fixture.settings.power_mode`), 'custom', 'F11 自定义模式保存');
  await evaluate(`load()`);
  await waitFor(`document.getElementById('power_custom_w').value==='45'`, 'F11 自定义值重载');

  await openR2Detail('sceneBypassEntry','旁路充电','F12/F13 从场景入口打开详情进行独立操作回归');
  if(await evaluate(`document.getElementById('bypass_manual').checked`)){
    await clickVisibleControl('手动旁路','F12 关闭已开启手动旁路准备回归');
    await waitFor(`!document.getElementById('bypass_manual').checked`,'F12 手动旁路可独立关闭');
  }
  await clickVisibleControl('手动旁路','F12 开启手动旁路需独立确认');
  await waitFor(`[...document.querySelectorAll('.task-modal button')].some(b=>b.textContent.trim()==='确定开启')`, 'F12 开启需确认');
  await clickVisibleText('.task-modal button','取消','F12 取消开启确认');
  await waitFor(`document.querySelectorAll('.task-modal').length===0`, 'F12 取消确认关闭');
  assert.equal(await evaluate(`document.getElementById('bypass_manual').checked`), false, 'F12 取消恢复原状态');
  await clickVisibleControl('手动旁路','F12 再次开启手动旁路');
  await waitFor(`[...document.querySelectorAll('.task-modal button')].some(b=>b.textContent.trim()==='确定开启')`, 'F12 再次请求确认');
  await clickVisibleText('.task-modal button','确定开启','F12 确认开启手动旁路');
  await waitFor(`document.getElementById('bypass_manual').checked&&document.getElementById('snackbar').textContent.includes('手动旁路已开启')&&__fixture.calls.some(c=>c.includes('/config/bypass_manual')&&c.startsWith("printf '%s' '1'"))`, 'F12 写入后完整回读状态');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/config/bypass_manual')&&c.startsWith("printf '%s' '1'"))`), true, 'F12 使用原 bypass_manual 文件');
  await evaluate(`__fixture.failBypassWrite()`);
  await clickVisibleControl('手动旁路','F12 写入失败尝试关闭手动旁路');
  await waitFor(`document.getElementById('bypass_manual').checked&&document.getElementById('snackbar').textContent.includes('旁路设置写入失败')`, 'F12 失败后恢复开关并提示');
  assert.match(await evaluate(`document.getElementById('snackbar').textContent`), /旁路设置写入失败/, 'F12 写入失败反馈');
  await clickVisibleControl('游戏时旁路供电','F13 开启游戏旁路需确认');
  await waitFor(`[...document.querySelectorAll('.task-modal button')].some(b=>b.textContent.trim()==='确定开启')`, 'F13 开启需确认');
  await clickVisibleText('.task-modal button','取消','F13 取消开启');
  assert.equal(await evaluate(`document.getElementById('game_bypass').checked`), false, 'F13 取消恢复游戏旁路草稿');
  await clickVisibleControl('游戏时旁路供电','F13 再次请求开启');
  await waitFor(`[...document.querySelectorAll('.task-modal button')].some(b=>b.textContent.trim()==='确定开启')`, 'F13 再次确认');
  await clickVisibleText('.task-modal button','确定开启','F13 确认游戏旁路草稿');
  await waitFor(`document.getElementById('game_bypass').checked&&!__fixture.settings.game_bypass`,'F13 确认后游戏旁路进入草稿');
  assert.equal(await evaluate(`document.getElementById('game_bypass').checked&&!__fixture.settings.game_bypass`), true, 'F13 游戏旁路确认后仅改父详情草稿');
  await clickR2Button('取消','F13 取消旁路规则草稿保持已保存值');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F13 关闭旁路详情');
  await evaluate(`(async()=>{__fixture.setNativeUnsupported(true);await load();await refreshBattery()})()`);
  await waitFor(`document.getElementById('scenePowerEntry').disabled&&document.getElementById('sceneBypassEntry').disabled`, '不支持原生节点时禁用功率与旁路');
  assert.equal(await evaluate(`document.getElementById('nativeSupportNote').style.display`), 'block', '不支持状态有说明');
  await evaluate(`(async()=>{__fixture.setNativeUnsupported(false);__fixture.setMtk(true);await load();await refreshBattery()})()`);
  await waitFor(`document.getElementById('scenePowerEntry').disabled&&document.getElementById('sceneBypassEntry').disabled`, 'F11–F13 天玑模式禁用');
  assert.equal(await evaluate(`document.getElementById('sceneBatteryEntry').disabled`),false,'F14–F19 电池管理入口独立可用');
  await evaluate(`(async()=>{__fixture.setMtk(false);await load();await refreshBattery()})()`);
  await waitFor(`!document.getElementById('scenePowerEntry').disabled&&!document.getElementById('sceneChargeEntry').disabled&&!document.getElementById('sceneBypassEntry').disabled`,'F11 独立功率能力场景入口恢复');
  const supportedPowerSettings=await evaluate('__fixture.settings');
  const supportedPowerBridgeBefore=await evaluate('__fixture.stableCalls.length');
  const supportedPowerApplyBefore=await applyCount();
  await evaluate(`(async()=>{__fixture.setNativeUnsupported(true);await load();await refreshBattery()})()`);
  await waitFor(`document.getElementById('scenePowerEntry').disabled&&document.getElementById('sceneBypassEntry').disabled&&!document.getElementById('sceneChargeEntry').disabled`,'F11 原生功率能力缺失门控父场景入口');
  const unsupportedPowerBridgeBefore=await evaluate('__fixture.stableCalls.length');
  await clickR1('.tab[data-page=console]');
  await waitFor(`document.getElementById('page-console').classList.contains('active')&&document.getElementById('homeCell')?.contentDocument?.querySelector('[data-key="power"]')?.disabled&&!document.getElementById('homeCell').contentDocument.querySelector('[data-key="charge"]')?.disabled&&!document.getElementById('homeCell').contentDocument.querySelector('[data-key="thermal"]')?.disabled`,'F11 原生功率能力缺失同时门控子页功率入口且保留充电与温控');
  await settleR1('F11 返回主页后再验证子页可见入口');
  const unsupportedPowerChild=await evaluate(`(()=>{const d=document.getElementById('homeCell').contentDocument,p=d.querySelector('[data-key="power"]');return {charge:d.querySelector('[data-key="charge"]')?.disabled,thermal:d.querySelector('[data-key="thermal"]')?.disabled,power:p?.disabled,title:p?.title,help:d.getElementById('status-note')?.textContent}})()`);
  assert.equal(unsupportedPowerChild.charge,false,'F11 父snapshot中的powerUnsupported不禁用子页充电策略');
  assert.equal(unsupportedPowerChild.thermal,false,'F11 父snapshot中的powerUnsupported不禁用子页温控');
  assert.equal(unsupportedPowerChild.power,true,'F11 父snapshot中的powerUnsupported禁用子页功率入口');
  assert.match(unsupportedPowerChild.title,/不支持充电功率/,'F11 子页功率禁用说明具体原因');
  assert.match(unsupportedPowerChild.help,/不支持充电功率/,'F11 可访问状态提示解释功率能力限制');
  assert.equal(await evaluate(`(async()=>await applyCellChange('power',{enabled:true,mode:'67 W',watts:67}))()`),false,'F11 父页apply守卫拒绝不支持的功率修改');
  assert.deepEqual(await evaluate('__fixture.settings'),supportedPowerSettings,'F11 被拒绝的功率修改不污染配置');
  assert.equal(await applyCount(),supportedPowerApplyBefore,'F11 被拒绝的功率修改不执行apply');
  assert.equal(await evaluate(`__fixture.stableCalls.length`),unsupportedPowerBridgeBefore,'F11 被拒绝的功率修改不调用配置桥');
  assert.equal(await evaluate(`document.getElementById('sceneChargeEntry').disabled`),false,'F11 同一父snapshot下充电详情入口仍可用');
  const clickVisibleCellControl=async(selector,label)=>{
    const point=await evaluate(`(()=>{const frame=document.getElementById('homeCell'),d=frame?.contentDocument,e=d?.querySelector(${JSON.stringify(selector)});if(!e)return null;const f=frame.getBoundingClientRect(),r=e.getBoundingClientRect(),x=f.left+r.left+r.width/2,y=f.top+r.top+r.height/2,hit=document.elementFromPoint(x,y);const innerHit=d.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return {x,y,visible:r.width>0&&r.height>0&&f.left+r.left>=0&&f.top+r.top>=0&&f.left+r.right<=innerWidth&&f.top+r.bottom<=innerHeight,enabled:!e.disabled,hit:!!hit&&frame.contains(hit)&&e.contains(innerHit),frameContains:!!hit&&frame.contains(hit),eContainsInner:!!innerHit&&e.contains(innerHit),outerHit:hit?.id||hit?.className||hit?.tagName,innerHit:innerHit?.id||innerHit?.className||innerHit?.tagName,innerHtml:innerHit?.outerHTML?.slice(0,120),innerSameDoc:innerHit?.ownerDocument===d,eHtml:e?.outerHTML?.slice(0,140),pins:[...d.querySelectorAll('[data-key]')].map(pin=>({key:pin.dataset.key,rect:(()=>{const q=pin.getBoundingClientRect();return [q.x,q.y,q.width,q.height]})()})),eRect:{x:r.x,y:r.y,w:r.width,h:r.height},fRect:{x:f.x,y:f.y,w:f.width,h:f.height}}})()`);
    assert(point,label+' 子页控件在实际视口内可操作');
    assert.equal(point.visible,true,label+' 子页控件完整可见');
    assert.equal(point.enabled,true,label+' 子页控件已启用');
    assert.equal(point.hit,true,label+' 子页控件中心未被遮挡 '+JSON.stringify(point));
    await command('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});
    await command('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});
  };
  const childApplyBeforeUnsupportedPower=await applyCount();
  await clickVisibleCellControl('[data-key="charge"]','F11 子页可见充电策略入口');
  await waitFor(`!document.getElementById('homeCell').contentDocument.getElementById('panel').hidden&&document.getElementById('homeCell').contentDocument.querySelector('.cell-panel--charge')`,'F11 不支持功率时仍可打开子页充电策略');
  await clickVisibleCellControl('.cell-panel--charge .cell-choice:nth-child(3)','F11 子页可见选择一档充电策略');
  await clickVisibleCellControl('.cell-panel--charge .cell-button--primary','F11 应用受支持的子页充电策略');
  await waitFor(`__fixture.settings.charge_level==='level_1'&&document.getElementById('homeCell').contentDocument.getElementById('panel').hidden`,'F11 子页允许支持的充电保存并退出');
  await waitApply(childApplyBeforeUnsupportedPower+1);
  assert.equal(await evaluate(`__fixture.settings.power_on`),supportedPowerSettings.power_on,'F11 充电保存不改变功率开关');
  assert.equal(await evaluate(`__fixture.settings.power_mode`),supportedPowerSettings.power_mode,'F11 充电保存不改变功率模式');
  assert.equal(await evaluate(`__fixture.settings.power_custom_w`),supportedPowerSettings.power_custom_w,'F11 充电保存不改变功率设定值');
  await clickR1('.tab[data-page=scene]');
  await waitFor(`document.getElementById('page-scene').classList.contains('active')`,'F14 切换到可见电池管理场景卡');
  await evaluate(`__fixture.setNativeUnsupported(false);load()`);
  await waitFor(`!document.getElementById('sceneBatteryEntry').disabled`,'F14–F19 电池管理能力恢复');
  await clickVisibleControl('电池管理','F14–F19 打开电池管理可见卡片');
  await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent==='电池管理'`,'F14–F19 真实详情入口打开');
  await waitFor(`document.getElementById('batterySupportNote')?.textContent.includes('设备状态已读取')&&document.getElementById('bt_unlock')?.checked===true&&document.getElementById('bt_cloud')?.checked===true&&document.getElementById('bt_fv')?.checked===true&&document.getElementById('bt_freepps')?.checked===false&&document.getElementById('bt_pss')?.checked===false`,'F14–F19 电池状态读取真实脚本结果');
  const readCycles=()=>evaluate(`(()=>{const {cycles,fake}=getCellSnapshot();return {reading:document.getElementById('batteryCycleReading').textContent,cycles,fake}})()`);
  assert.equal(await evaluate(`__fixture.batteryState.cycle`),'42','F14 夹具保留非独立的 cycle=42');
  assert.deepEqual(await readCycles(),{reading:'—',cycles:null,fake:false},'F14 没有 cycle_real 时详情和电芯快照均不把 cycle 当成独立计数');
  assert.equal(await evaluate(`document.getElementById('batteryHealthReading').textContent`),'96.2%','F14 电池健康度由满充/设计容量计算');
  assert.equal(await evaluate(`document.getElementById('batteryFullReading').textContent`),'5000 mAh','F14 满充容量来自真实脚本字段');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/scripts/battery/battery_status.sh'))`),true,'F14 电池状态通过真实脚本桥读取');
  await clickR2Control('#cycleSettingsButton','F19 从可见电池详情进入循环伪装设置子层');
  await waitFor(`document.getElementById('xjNestedSheetTitle')?.textContent==='循环次数伪装'&&document.getElementById('xjNestedSheet').getAttribute('role')==='dialog'`,'F19 循环设置确实在独立子层展示');
  assert.equal(await evaluate(`document.querySelectorAll('#cyclePresetChips .chip[role="button"]').length`),5,'F19 子层展示四个预设及自定义');
  await clickVisibleText('#cyclePresetChips .chip','50','F19 可见子层中选择循环预设');
  await waitFor(`!document.getElementById('xjNestedSheet')&&__fixture.batteryState.cycle_fake==='50'&&getCellSnapshot().fake===50`,'F19 预设写入、关闭子层并刷新父层');
  assert.equal(await evaluate(`document.getElementById('cycleSub').textContent`),'伪装值 50 次','F19 预设后父层回显实际保存值');
  assert.deepEqual(await readCycles(),{reading:'—',cycles:null,fake:50},'F19 未提供独立读数时，伪装值也不能填入循环次数');
  await evaluate(`__fixture.seedBattery({cycle_real:128});refreshBattery()`);
  assert.deepEqual(await readCycles(),{reading:'128 次',cycles:128,fake:50},'F19 独立 cycle_real 与 cycle=42、伪装值 50 分开回显');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/scripts/battery/battery_unlock.sh')&&c.includes('cycle 50'))`),true,'F19 预设调用真实 battery_unlock.sh cycle 50');
  await clickR2Control('#cycleSettingsButton','F19 重开循环设置子层清除伪装');
  await clickVisibleText('#xjNestedSheet button','清除伪装','F19 可见子层清除操作');
  await waitFor(`!document.getElementById('xjNestedSheet')&&__fixture.batteryState.cycle_fake===''&&getCellSnapshot().fake===false`,'F19 清除伪装并刷新父层');
  assert.equal(await evaluate(`document.getElementById('cycleSub').textContent`),'不干预','F19 清除后父层回显不干预');
  assert.deepEqual(await readCycles(),{reading:'128 次',cycles:128,fake:false},'F19 清除伪装不改变独立计数');
  await evaluate(`__fixture.seedBattery({cycle_real:0});refreshBattery()`);
  assert.deepEqual(await readCycles(),{reading:'0 次',cycles:0,fake:false},'F19 独立计数为零时明确显示 0 次');
  await evaluate(`__fixture.seedBattery({cycle_real:null});refreshBattery()`);
  assert.deepEqual(await readCycles(),{reading:'—',cycles:null,fake:false},'F19 独立字段再次缺失时清除旧值，不回退到 cycle=42');
  await clickR1('#xjSheetBox button[aria-label="返回场景"]');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F14–F19 关闭详情');
  await clickVisibleControl('电池管理','F14–F19 重开电池管理');
  await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent==='电池管理'`,'F14–F19 重开回显详情');
  const batteryBefore=await evaluate(`__fixture.batteryState`);
  await clickVisibleControl('电池解容','F14 关闭电池解容申请确认');
  await waitFor(`document.body.innerText.includes('关闭电池解容')`,'F14 确认提示可见');
  await clickVisibleText('button','取消','F14 取消解容确认');
  await waitFor(`!document.body.innerText.includes('关闭电池解容')`,'F14 取消确认关闭提示');
  assert.equal((await evaluate(`__fixture.batteryState`)).unlock,batteryBefore.unlock,'F14 取消后真实状态不变');
  assert.equal(await evaluate(`document.getElementById('bt_unlock').checked`),true,'F14 取消后开关恢复开启');
  await clickVisibleControl('电池解容','F14 再次请求关闭解容确认');
  await waitFor(`document.body.innerText.includes('关闭电池解容')`,'F14 重开确认');
  await clickVisibleText('button','关闭','F14 确认关闭解容');
  await waitFor(`(__fixture.batteryState).unlock===0`,'F14 通过真实脚本关闭解容状态');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/scripts/battery/battery_unlock.sh')&&c.includes('off'))`),true,'F14 调用真实 battery_unlock.sh off');
  await clickVisibleControl('公版 PPS 解锁','F16 开启PPS需要确认');
  await waitFor(`document.body.innerText.includes('开启公版 PPS 解锁')`,'F16 影响提示可见');
  await clickVisibleText('button','开启','F16 确认开启PPS');
  await waitFor(`document.getElementById('snackbar').textContent.includes('公版 PPS 解锁已开启')&&(__fixture.batteryState).freepps===1&&document.getElementById('bt_freepps').checked`,'F16 K5 wrapper 确认开启 PPS 成功');
  assert.equal((await evaluate(`__fixture.batteryState`)).freepps,1,'F16 成功开启后 fixture freepps=1');
  assert.equal(await evaluate(`document.getElementById('bt_freepps').checked`),true,'F16 成功后 PPS 开关回显开启');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/scripts/battery/battery_freepps.sh')&&c.includes(' on '))`),true,'F16 调用 K5 battery_freepps.sh on');
  await clickVisibleControl('公版 PPS 解锁','F16 关闭已开启PPS');
  await waitFor(`document.getElementById('snackbar').textContent.includes('公版 PPS 解锁已关闭')&&(__fixture.batteryState).freepps===0&&!document.getElementById('bt_freepps').checked`,'F16 K5 wrapper 确认关闭 PPS 成功');
  assert.equal((await evaluate(`__fixture.batteryState`)).freepps,0,'F16 成功关闭后 fixture freepps=0');
  assert.equal(await evaluate(`document.getElementById('bt_freepps').checked`),false,'F16 成功关闭后 PPS 开关回显关闭');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/scripts/battery/battery_freepps.sh')&&c.includes(' off '))`),true,'F16 调用 K5 battery_freepps.sh off');
  await clickVisibleControl('低电量锁容处理','F18 开启低电处理需要确认');
  await waitFor(`document.body.innerText.includes('开启低电量锁容处理')`,'F18 健康度影响提示可见');
  await clickVisibleText('button','开启','F18 确认开启锁容处理');
  await waitFor(`(__fixture.batteryState).pss===1`,'F18 调用真实脚本开启低电锁容处理');
  await evaluate(`__fixture.failBatteryNext()`);
  await clickVisibleControl('云控屏蔽','F15 真实脚本保存失败');
  await waitFor(`document.getElementById('snackbar').textContent.includes('云控屏蔽操作失败')`,'F15 真实脚本失败反馈');
  assert.equal((await evaluate(`__fixture.batteryState`)).cloud,batteryBefore.cloud,'F15 失败保持真实云控状态');
  assert.equal(await evaluate(`document.getElementById('bt_cloud').checked`),true,'F15 失败后开关恢复开启');
  await clickVisibleControl('云控屏蔽','F15 失败后重试关闭云控屏蔽');
  await waitFor(`(__fixture.batteryState).cloud===0`,'F15 重试调用真实脚本关闭云控屏蔽');
  assert.equal(await evaluate(`document.getElementById('bt_cloud').checked`),false,'F15 关闭后开关回显关闭');
  await clickVisibleControl('低电量锁容处理','F18 关闭已开启锁容处理');
  await waitFor(`(__fixture.batteryState).pss===0`,'F18 关闭操作调用真实脚本生效');
  assert.equal(await evaluate(`document.getElementById('bt_pss').checked`),false,'F18 关闭后开关回显关闭');
  await clickVisibleControl('smart_fv 守护','F17 关闭守护');
  await waitFor(`(__fixture.batteryState).fv===0`,'F17 真实脚本关闭 smart_fv');
  await clickVisibleControl('smart_fv 守护','F17 重开守护');
  await waitFor(`(__fixture.batteryState).fv===1`,'F17 真实脚本开启 smart_fv');
  assert.equal(await evaluate(`__fixture.calls.some(c=>c.includes('/scripts/battery/battery_unlock.sh')&&c.includes('fv off'))&&__fixture.calls.some(c=>c.includes('/scripts/battery/battery_unlock.sh')&&c.includes('fv on'))`),true,'F17 守护开关调用真实 battery_unlock.sh fv on/off');
  await evaluate(`__fixture.setBatterySupported(false);refreshBattery()`);
  await waitFor(`['unlock','cloud','freepps','fv','pss'].every(k=>document.getElementById('bt_'+k).disabled)`,'F14–F18 不支持设备禁用所有五项设置');
  assert.match(await evaluate(`document.getElementById('batterySupportNote').textContent`),/当前机型不支持电池管理/,'F14–F18 不支持状态有可见原因');
  await evaluate(`__fixture.setBatterySupported(true);refreshBattery()`);
  await waitFor(`!document.getElementById('bt_unlock').disabled`,'F14–F18 支持设备恢复电池操作');
  const openCycleVisible=async(label)=>{
    await clickR2Control('#cycleSettingsButton',label+' 打开可见循环设置子层');
    await waitFor(`document.getElementById('xjNestedSheetTitle')?.textContent==='循环次数伪装'&&document.getElementById('xjNestedSheet').getAttribute('role')==='dialog'`,label+' 子层可见');
  };
  const applyCycleVisible=async(value,label)=>{
    await openCycleVisible(label);
    await setR2Input('#bt_cycle_custom',value,'input',label+' 输入可见循环次数');
    await clickVisibleText('#xjNestedSheet button','应用自定义值',label+' 应用可见自定义循环数');
  };
  await clickR2Control('#cycleSettingsButton','F19 重开可见循环设置子层应用自定义预设');
  await clickVisibleText('#cyclePresetChips .chip','20','F19 设置可见循环次数预设');
  await waitFor(`(__fixture.batteryState).cycle_fake==='20'&&!document.getElementById('xjNestedSheet')`,'F19 20次预设实际调用脚本并关闭子层');
  await applyCycleVisible(9999,'F19 应用自定义上界');
  await waitFor(`(__fixture.batteryState).cycle_fake==='9999'&&!document.getElementById('xjNestedSheet')`,'F19 自定义上界成功');
  assert.equal(await evaluate(`document.getElementById('cycleSettingsButton').textContent.trim()`),'设置','F19 保存自定义值后仍由父详情提供设置入口');
  await applyCycleVisible(1,'F19 应用自定义下界');
  await waitFor(`(__fixture.batteryState).cycle_fake==='1'&&!document.getElementById('xjNestedSheet')`,'F19 接受1次下界');
  await applyCycleVisible(9999,'F19 恢复自定义上界9999');
  await waitFor(`(__fixture.batteryState).cycle_fake==='9999'&&!document.getElementById('xjNestedSheet')`,'F19 再次保存上界');
  await openCycleVisible('F19 无效输入验证');
  for(const [invalid,label] of [['','F19 拒绝空输入并保留原值'],['0','F19 拒绝0'],['1.5','F19 拒绝小数'],['10000','F19 拒绝越界值']]){
    await setR2Input('#bt_cycle_custom',invalid,'input',label+' 修改自定义字段');
    await clickVisibleText('#xjNestedSheet button','应用自定义值',label+' 提交无效输入');
    assert.equal((await evaluate(`__fixture.batteryState`)).cycle_fake,'9999',label+' 拒绝并保留此前已保存值');
    assert.equal(await evaluate(`document.getElementById('xjNestedSheetTitle')?.textContent`),'循环次数伪装',label+' 无效输入仍留在子层可修正');
  }
  await waitFor(`document.getElementById('xjNestedSheetTitle')?.textContent==='循环次数伪装'`,'F19 无效输入后保留同一可见子层');
  await setR2Input('#bt_cycle_custom',9998,'input','F19 设置失败前的新循环值');
  await evaluate(`__fixture.failBatteryNext()`);
  await clickVisibleText('#xjNestedSheet button','应用自定义值','F19 子层写入失败');
  await waitFor(`document.getElementById('snackbar').textContent.includes('设置失败')`,'F19 真实脚本失败反馈');
  assert.equal((await evaluate(`__fixture.batteryState`)).cycle_fake,'9999','F19 失败保留已保存循环值');
  assert.equal(await evaluate(`document.getElementById('xjNestedSheetTitle')?.textContent`),'循环次数伪装','F19 失败后保留编辑层供重试');
  await setR2Input('#bt_cycle_custom',9998,'input','F19 重试设置循环值');
  await clickVisibleText('#xjNestedSheet button','应用自定义值','F19 子层失败后重试设置');
  await waitFor(`(__fixture.batteryState).cycle_fake==='9998'&&!document.getElementById('xjNestedSheet')`,'F19 重试成功更新真实状态');
  await openCycleVisible('F19 清除循环模拟值');
  await clickVisibleText('#xjNestedSheet button','清除伪装','F19 可见子层清除循环模拟值');
  await waitFor(`(__fixture.batteryState).cycle_fake===''&&!document.getElementById('xjNestedSheet')`,'F19 清除成功');
  await clickR1('#xjSheetBox button[aria-label="返回场景"]');
  await waitFor(`document.getElementById('xjSheet').style.display==='none'`,'F19 关闭结果详情');
  await clickR1('#sceneBatteryEntry');
  await waitFor(`document.getElementById('xjSheet').style.display==='flex'&&document.getElementById('xjSheetTitle')?.textContent==='电池管理'`,'F19 清除后重开详情');
  assert.equal((await evaluate(`__fixture.batteryState`)).cycle_fake,'','F19 清除结果重开保持');
  assert((await evaluate(`__fixture.calls.filter(c=>c.includes('scripts/battery/')).length`))>10,'F14–F19 全流程通过真实电池脚本桥执行');
  assert.equal(await evaluate(`__fixture.taskEvents.filter(e=>e.kind==='dangerous-command').length`),0,'F21–F23 / F14–F19 全流程不得触发被 fake ksu 拒绝的真实命令');
  assert.deepEqual(browserErrors, [], '浏览器不得有未捕获异常');
  assert.deepEqual(blockedExternalRequests, [], '真实模式 UI 不发起页面网络请求');
  assert.deepEqual(await evaluate(`__fixture.externalOpens`), [], '真实模式 UI 不调用 window.open');
  assert.equal(await evaluate(`location.origin===${JSON.stringify(origin)}`), true, '真实模式 UI 留在本地页面，不改 location');
  const calls = await evaluate('__fixture.calls');
  assert(calls.some(value => value.includes('runtime.json')), '实际请求 runtime.json 夹具');
  assert(calls.some(value => value.includes('status.json')), '实际请求 status.json 夹具');
  assert(calls.some(value => value.includes('getprop')), '实际请求 getprop 夹具');
  console.log('通过：正式同源父页及实际 cell/app.js/panel.js（视角替身）；F01/F24启动、R2 F06–F19、F20档案、F21三倍速、F22/F23真实诊断与卸载桥、F26真实外链；本地 mock exec ' + calls.length + ' 次');
  console.log('视角说明：本地服务器明确提供 fixture-view-no-webgl，校验N02五参数接口；未创建真实WebGL上下文，未验收WebGL渲染或视觉效果');
} finally {
  try { socket?.close(); } catch {}
  if (browser && browser.exitCode === null) {
    browser.kill('SIGTERM');
    await new Promise(resolveExit => {
      const timer = setTimeout(resolveExit, 3000);
      browser.once('exit', () => { clearTimeout(timer); resolveExit(); });
    });
  }
  await new Promise(resolveClose => server.close(resolveClose));
  try { await rm(profile, { recursive: true, force: true, maxRetries: 8, retryDelay: 150 }); }
  catch (cleanupError) { console.error('临时 Chromium 配置清理未完成：' + cleanupError.message); }
}
