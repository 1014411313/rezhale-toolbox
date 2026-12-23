import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readFile, realpath, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { extname, join, sep } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const WebSocket = createRequire(import.meta.url)('ws');
const baseline = process.argv.includes('--baseline');
const root = await realpath(new URL(baseline ? '../dist/20261218_130409/stage/assets/ui/' : '../module/assets/ui/', import.meta.url));
const types = {'.html':'text/html','.css':'text/css','.js':'text/javascript','.svg':'image/svg+xml','.mp3':'audio/mpeg','.png':'image/png','.woff2':'font/woff2'};

// 只替换渲染器所在的 view 模块，保留包内 OrbitControls 对真实触摸的处理。
const view = `import { OrthographicCamera } from 'three';
import { OrbitControls } from './vendor/addons/controls/OrbitControls.js';
export function mountView(stage) {
  const camera=new OrthographicCamera(-1,1,1,-1,.1,50);
  camera.position.z=10;
  const controls=new OrbitControls(camera,stage.querySelector('canvas'));
  controls.enablePan=false;
  controls.minZoom=.74; controls.maxZoom=1.42;
  stage.dataset.testView='fixture-view-no-webgl';
  window.readPose=()=>({angle:controls.getAzimuthalAngle(),zoom:camera.zoom});
  return {theme(){},rotate(){},refresh(){},visible(){},show(){},reset(){},focus(){},restore(){}};
}`;
function mockBridge() {
  if (self!==top) return;
  if(performance.getEntriesByType('navigation')[0]?.type!=='reload')localStorage.clear();
  window.fakeCalls=0;
  Object.defineProperty(window,'ksu',{value:Object.freeze({exec(command,options,callback){
    window.fakeCalls++;
    let reply='';
    if(command.startsWith('id -u')) reply='0';
    if(command.includes('/module.prop')) reply='id=rezhaletoolbox\nversion=4.0.0 r4\n';
    if(command.includes('ro.product.model')) reply='离线回归机型';
    if(command.includes('ro.build.version.release')) reply='15\nHyperOS 2.0\nOS2.0.31.0\n2\nV816';
    if(command.includes('/config/battery.conf')) reply='dev_code=fixture';
    if(command.includes('/config/settings.json')) reply='{"schema":2,"enabled":true}';
    if(command.includes('/config/status.json')) reply='{"running":true,"temp":31}';
    setTimeout(()=>window[callback]?.(0,reply,''),0);
  }})});
}
const server=createServer(async(req,res)=>{
  try {
    if(req.method!=='GET'||req.headers.host!==`127.0.0.1:${server.address().port}`) return res.writeHead(403).end();
    const path=decodeURIComponent(new URL(req.url,origin).pathname);
    const file=await realpath(join(root,path==='/'?'index.html':path));
    if(!file.startsWith(root+sep)) return res.writeHead(403).end();
    const body=path==='/cell/view.js'?view:await readFile(file);
    res.writeHead(200,{'Content-Type':types[extname(file)]||'application/octet-stream','Cache-Control':'no-store',
      'Content-Security-Policy':"default-src 'self' data: blob:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'"});
    res.end(body);
  } catch { res.writeHead(404).end(); }
});
const profile=await mkdtemp(join(tmpdir(),'page-scroll-'));
server.listen(0,'127.0.0.1');
await once(server,'listening');
const origin=`http://127.0.0.1:${server.address().port}`;
const browser=spawn('chromium',['--headless=new','--no-sandbox','--disable-gpu','--disable-webgl','--disable-dev-shm-usage',
  '--no-first-run','--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
  '--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],{stdio:'ignore'});
let socket, sequence=0;
const pending=new Map(),errors=[];
async function connect() {
  const deadline=Date.now()+15000;
  let target;
  while(!target&&Date.now()<deadline){
    try {
      const port=parseInt(await readFile(join(profile,'DevToolsActivePort'),'utf8'),10);
      const targets=await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      target=targets.find(t=>t.type==='page');
    } catch(error) { if(browser.exitCode!==null) throw error; }
    if(!target)await delay(60);
  }
  assert(target,'本地 Chromium CDP 就绪');
  socket=new WebSocket(target.webSocketDebuggerUrl);
  await once(socket,'open');
  socket.on('message',raw=>{
    const {id,result,error,method,params}=JSON.parse(raw);
    if(method==='Runtime.exceptionThrown') errors.push(params.exceptionDetails.exception?.description||params.exceptionDetails.text);
    if(method==='Network.requestWillBeSent'&&/^https?:/.test(params.request.url)&&!params.request.url.startsWith(origin+'/')) errors.push('外部请求 '+params.request.url);
    const task=pending.get(id);
    if(!task)return;
    pending.delete(id);
    clearTimeout(task.timer);
    if(error)task.reject(Error(error.message));else task.resolve(result);
  });
  for(const name of ['Page','Runtime','Network'])await cdp(name+'.enable');
  await cdp('Page.addScriptToEvaluateOnNewDocument',{source:`(${mockBridge})()`});
  await cdp('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:2});
}
function cdp(method,params={}) {
  return new Promise((resolve,reject)=>{
    const id=++sequence;
    const timer=setTimeout(()=>reject(Error('CDP 超时 '+method)),15000);
    pending.set(id,{resolve,reject,timer});
    socket.send(JSON.stringify({id,method,params}));
  });
}
async function evaluate(expression) {
  const {result,exceptionDetails}=await cdp('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});
  if(exceptionDetails)throw Error(exceptionDetails.exception?.description||exceptionDetails.text);
  return result.value;
}
async function waitFor(condition) {
  const end=Date.now()+10000;
  while(Date.now()<end){
    if(await evaluate(condition))return;
    await delay(45);
  }
  throw Error('等待超时 '+condition+' '+errors.join('\n'));
}
const child=`document.querySelector('#homeCell').contentDocument`;
const settle=()=>evaluate(`(async()=>{
  let previous='',stable=0;
  for(let i=0;i<100;i++){
    await new Promise(requestAnimationFrame);
    const f=document.getElementById('homeCell'),d=f.contentDocument;
    const sample=[scrollY,f.offsetHeight,d.querySelector('#app').offsetHeight,document.scrollingElement.scrollHeight].join('/');
    stable=sample===previous?stable+1:0;previous=sample;
    if(stable>=6)return;
  }
  throw Error('布局高度或滚动位置未收敛 '+previous);
})()`);
async function scroll(y){
  await evaluate(`window.scrollTo({top:${y},behavior:'instant'})`);
  await settle();
}
async function point(selector,inside=false) {
  const p=await evaluate(`(()=>{
    const frame=document.querySelector('#homeCell'),d=${inside?'frame.contentDocument':'document'};
    const e=d.querySelector(${JSON.stringify(selector)}),r=e.getBoundingClientRect(),f=frame.getBoundingClientRect();
    const cx=r.left+r.width/2,cy=r.top+r.height/2,x=cx+(${inside}?f.left:0),y=cy+(${inside}?f.top:0);
    const hit=e.contains(d.elementFromPoint(cx,cy))&&(!${inside}||document.elementFromPoint(x,y)===frame);
    return {x,y,top:y-r.height/2,bottom:y+r.height/2,hit,enabled:!e.disabled&&!e.closest('[inert]'),
      visible:r.width>0&&r.height>0&&x>=r.width/2&&x+r.width/2<=innerWidth&&y>=r.height/2&&y+r.height/2<=innerHeight};
  })()`);
  assert(p.visible&&p.hit&&p.enabled,selector+' 完整可见且中心可命中 '+JSON.stringify(p));
  return p;
}
async function click(selector,inside=false){
  const {x,y}=await point(selector,inside);
  for(const type of ['mousePressed','mouseReleased'])await cdp('Input.dispatchMouseEvent',{type,x,y,button:'left',clickCount:1});
}
async function tab(page) {
  await click('.tab[data-page='+page+']');
  await waitFor(`document.querySelector('#page-${page}.active')&&!document.querySelector('.page-anim-in,.page-anim-out')`);
  await settle();
}
async function gesture(points) {
  for(let step=0;step<=8;step++){
    const touchPoints=points(step/8).map(([x,y],id)=>({x,y,id:id+1}));
    await cdp('Input.dispatchTouchEvent',{type:step?'touchMove':'touchStart',touchPoints});
    await delay(20);
  }
  await delay(120);
  await cdp('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  await settle();
}
async function checkTouch(){
  const blank=await evaluate(`(()=>{
    const f=document.querySelector('#homeCell'),d=f.contentDocument,r=d.querySelector('.bar-top').getBoundingClientRect();
    const x=r.left+r.width/2,y=r.bottom-6;
    const inner=d.elementFromPoint(x,y),outer=document.elementFromPoint(x,y+f.getBoundingClientRect().top);
    return {x,y:y+f.getBoundingClientRect().top,hit:inner.matches('.bar-top')&&outer===f,inner:inner.className,outer:outer.id||outer.className};
  })()`);
  assert(blank.hit,'手势从子页标题空白处开始 '+JSON.stringify(blank));
  await gesture(t=>[[blank.x,blank.y-70*t]]);
  assert(await evaluate('scrollY>10'),'空白区上滑带动外层页面');
  await scroll('document.scrollingElement.scrollHeight');
  const y0=await evaluate('scrollY');
  const tool=await evaluate(`(()=>{const f=document.querySelector('#homeCell'),r=f.contentDocument.querySelector('#tools').getBoundingClientRect(),fr=f.getBoundingClientRect();return {x:fr.left+r.left+r.width/2,y:fr.top+r.top+r.height/2,top:fr.top+r.top,bottom:fr.top+r.bottom,viewport:innerHeight}})()`);
  assert(tool.top>=0&&tool.bottom<=tool.viewport,'工具区可触摸坐标完整位于视口 '+JSON.stringify(tool));
  await gesture(t=>[[tool.x,tool.y+Math.min(64,tool.viewport-tool.bottom)*t]]);
  assert(await evaluate('scrollY')<y0-10,'工具区下滑带动外层页面');
  await scroll(Math.floor(y0/2));
  const pose=()=>evaluate(`document.getElementById('homeCell').contentWindow.readPose()`);
  const {x,y,pageScroll}=await evaluate(`(()=>{
    const f=document.querySelector('#homeCell'),r=f.contentDocument.querySelector('canvas').getBoundingClientRect();
    return {x:innerWidth/2,y:f.getBoundingClientRect().top+r.top+r.height/2,pageScroll:scrollY};
  })()`);
  const before=await pose();
  await gesture(t=>[[x+46*t,y-45*t]]);
  assert(Math.abs((await pose()).angle-before.angle)>.02,'单指拖动实际改变相机角度');
  await gesture(t=>[[x-18-20*t,y],[x+18+20*t,y]]);
  assert((await pose()).zoom>before.zoom,'双指张开实际改变相机缩放');
  assert.equal(await evaluate('scrollY'),pageScroll,'画布手势不带动整页滚动');
  await scroll(0);
}
async function home(){
  return evaluate(`(()=>{
    const f=document.querySelector('#homeCell'),d=f.contentDocument,rect=s=>d.querySelector(s).getBoundingClientRect();
    const title=document.querySelector('#page-console h1').getBoundingClientRect(),theme=rect('#theme'),stage=rect('#stage'),tools=rect('#tools');
    const top=f.getBoundingClientRect().top,nav=document.querySelector('.tabbar').getBoundingClientRect();
    return {y:scrollY,frame:f.clientHeight,app:rect('#app').height,child:d.scrollingElement.scrollHeight,innerY:f.contentWindow.scrollY,
      stage:stage.height,stageTop:stage.top,stageBottom:stage.bottom,bar:rect('.bar').bottom,toolsTop:tools.top,toolsBottom:tools.bottom,
      nav:nav.top,top,title:title.top,theme:top+theme.top,delta:top+theme.top+theme.height/2-title.top-title.height/2,
      overflow:Math.max(d.scrollingElement.scrollWidth,document.scrollingElement.scrollWidth)-innerWidth};
  })()`);
}
function checkFit(m,height){
  const detail=JSON.stringify(m);
  assert(m.frame>=height&&Math.abs(m.app-m.frame)<=1&&m.child<=m.frame+1&&m.innerY===0,'iframe 完整随内容伸展 '+detail);
  assert(m.stage>=299&&m.stageTop>=m.bar-1&&m.stageBottom<=m.toolsTop+1&&m.toolsBottom<=m.frame,'电芯和工具栏无挤压裁切 '+detail);
  assert(m.overflow===0&&Math.abs(m.delta)<=1,'品牌与模型主题垂直居中对齐且无横溢 '+detail);
}
async function checkHome(height) {
  const initial=await home();
  checkFit(initial,height);
  if(height>=844)assert.equal(initial.frame,height,'长屏常态一屏');
  if(height===360){
    assert(initial.frame>height,'横屏主页自然延长');
    await checkTouch();
  }
  await click('#theme',true);
  await waitFor(`!${child}.querySelector('#palette').hidden`);
  await settle();
  const open=await home();
  checkFit(open,height);
  if(height<=640)assert(open.frame>initial.frame,'短屏主题展开增加 iframe 高度 '+JSON.stringify(open));
  await scroll('document.scrollingElement.scrollHeight');
  const bottom=await home();
  checkFit(bottom,height);
  assert.equal(bottom.frame,open.frame,'滚动不改变 iframe 高度');
  assert(Math.abs(open.theme-bottom.theme-bottom.y)<=1&&Math.abs(open.title-bottom.title-bottom.y)<=1,'主题与标题一起随整页移动');
  assert(bottom.top+bottom.toolsTop>=0&&bottom.top+bottom.toolsBottom<=bottom.nav,'主题展开后工具栏完整位于导航上方 '+JSON.stringify(bottom));
  await scroll(0);
  await click('#cancel-skin',true);
  await waitFor(`${child}.querySelector('#palette').hidden`);
  await settle();
  const closed=await home();
  checkFit(closed,height);
  assert(Math.abs(closed.frame-initial.frame)<=1,'主题关闭后高度回落');
  await scroll('document.scrollingElement.scrollHeight');
  const end=await home();
  assert(end.top+end.toolsTop>=0&&end.top+end.toolsBottom<=end.nav,'常态工具栏完整位于导航上方 '+JSON.stringify(end));
  await scroll('document.scrollingElement.scrollHeight');
  const finalTools=await evaluate(`(()=>{const f=document.querySelector('#homeCell'),r=f.contentDocument.querySelector('#tools').getBoundingClientRect(),fr=f.getBoundingClientRect(),nav=document.querySelector('.tabbar').getBoundingClientRect();return {top:fr.top+r.top,bottom:fr.top+r.bottom,nav:nav.top,controls:f.contentDocument.querySelectorAll('#tools button').length}})()`);
  assert(finalTools.top>=0&&finalTools.bottom<=finalTools.nav&&finalTools.controls>=5,'整页滚动后五个工具控件完整位于导航上方 '+JSON.stringify(finalTools));
  return {heights:[initial.frame,open.frame,closed.frame],homeY:end.y};
}
const themeNames=['mint','blue','amber','violet','onyx'];
async function themeSnapshot(){
  await waitFor(`[document.querySelector('.tabbar .tab.active'),${child}.querySelector('#theme')].every(el=>!el.getAnimations().some(a=>a.playState==='running'))`);
  return evaluate(`(()=>{
    const frame=document.querySelector('#homeCell'),d=frame?.contentDocument;
    const parentRoot=getComputedStyle(document.documentElement),parentBody=getComputedStyle(document.body);
    const parentButton=document.querySelector('.tabbar .tab.active')||document.querySelector('.tabbar .tab');
    const childRoot=d&&getComputedStyle(d.documentElement),childBody=d&&getComputedStyle(d.body),childButton=d?.querySelector('#theme');
    const pick=(style,properties)=>style?properties.map(property=>style.getPropertyValue(property)).join('|'):'missing';
    const parentBackground=pick(parentRoot,['background-color','background-image'])+'|'+pick(parentBody,['background-color','background-image']);
    const childBackground=pick(childRoot,['background-color','background-image'])+'|'+pick(childBody,['background-color','background-image']);
    const button=pick(parentButton&&getComputedStyle(parentButton),['color','background-color','background-image'])+'|'+pick(childButton&&getComputedStyle(childButton),['color','background-color','background-image']);
    const accent=[parentRoot.getPropertyValue('--accent'),childRoot?.getPropertyValue('--accent')].join('|');
    return {parentTheme:document.documentElement.dataset.theme,childTheme:d?.documentElement?.dataset.theme,storage:localStorage.getItem('ht_cell_skin'),parentBackground,childBackground,button,accent,signature:[parentBackground,childBackground,button,accent].join('||')};
  })()`);
}
async function checkThemeRegression(){
  await scroll(0);
  const initial=await themeSnapshot();
  assert.equal(initial.parentTheme,'mint','默认主题同步到父页根');
  assert.equal(initial.childTheme,'mint','默认主题同步到 iframe 根');
  assert.equal(initial.storage,null,'主题回归从空持久化开始');
  await click('#theme',true);
  await waitFor(`!${child}.querySelector('#palette').hidden`);
  assert.equal(await evaluate(`${child}.querySelectorAll('#palette [data-skin]').length`),5,'主题面板包含五种颜色');
  let previous=initial;
  for(const name of themeNames){
    await click(`[data-skin=${name}]`,true);
    await waitFor(`document.documentElement.dataset.theme===${JSON.stringify(name)}&&${child}.documentElement.dataset.theme===${JSON.stringify(name)}`);
    const current=await themeSnapshot();
    assert.equal(current.parentTheme,name,`${name} 父页根主题同步`);
    assert.equal(current.childTheme,name,`${name} iframe 根主题同步`);
    assert(current.parentBackground!=='missing|missing'&&current.childBackground!=='missing|missing',`${name} 页面背景有实际计算值`);
    if(name!=='mint'){
      assert.notEqual(current.parentBackground,previous.parentBackground,`${name} 背景渐变改变`);
      assert.notEqual(current.button,previous.button,`${name} 按钮颜色改变`);
      assert.notEqual(current.accent,previous.accent,`${name} 强调色改变`);
    }
    previous=current;
  }
  await click('#cancel-skin',true);
  await waitFor(`${child}.querySelector('#palette').hidden&&document.documentElement.dataset.theme==='mint'&&${child}.documentElement.dataset.theme==='mint'`);
  await settle();
  const cancelled=await themeSnapshot();
  assert.equal(cancelled.storage,null,'取消不写入主题持久化');
  assert.equal(cancelled.signature,initial.signature,'取消恢复原主题样式');
  await click('#theme',true);
  await waitFor(`!${child}.querySelector('#palette').hidden`);
  await click('[data-skin=blue]',true);
  await waitFor(`document.documentElement.dataset.theme==='blue'&&${child}.documentElement.dataset.theme==='blue'`);
  await click('#save-skin',true);
  await waitFor(`${child}.querySelector('#palette').hidden&&document.documentElement.dataset.theme==='blue'&&${child}.documentElement.dataset.theme==='blue'`);
  await settle();
  const applied=await themeSnapshot();
  assert.equal(applied.storage,'blue','应用写入 ht_cell_skin');
  const url=await evaluate('location.href');
  await cdp('Page.reload',{ignoreCache:true});
  await waitFor(`location.href===${JSON.stringify(url)}&&document.readyState==='complete'&&document.querySelector('#wake')?.open&&document.querySelector('#skip')`);
  await evaluate(`document.querySelector('#skip').click()`);
  await waitFor(`!document.querySelector('#wake')&&document.querySelector('#page-console.active')&&window.fakeCalls>0&&${child}?.querySelector('#stage')?.dataset.testView==='fixture-view-no-webgl'`);
  await waitFor(`!document.querySelector('.page-anim-in,.page-anim-out')`);
  await settle();
  const reloaded=await themeSnapshot();
  assert.equal(reloaded.parentTheme,'blue','重新载入后父页恢复已应用主题');
  assert.equal(reloaded.childTheme,'blue','重新载入后 iframe 恢复已应用主题');
  assert.equal(reloaded.storage,'blue','重新载入后 ht_cell_skin 保留');
  assert.equal(reloaded.signature,applied.signature,'重新载入后实际计算样式保留');
  await click('#theme',true);
  await waitFor(`!${child}.querySelector('#palette').hidden`);
  await click('#default-skin',true);
  await waitFor(`document.documentElement.dataset.theme==='mint'&&${child}.documentElement.dataset.theme==='mint'`);
  assert.equal((await themeSnapshot()).storage,'blue','恢复默认预览不提前覆盖已应用值');
  await click('#save-skin',true);
  await waitFor(`${child}.querySelector('#palette').hidden&&document.documentElement.dataset.theme==='mint'&&${child}.documentElement.dataset.theme==='mint'`);
  const restored=await themeSnapshot();
  assert.equal(restored.storage,'mint','应用恢复默认主题');
}
async function sceneMetrics(){
  return evaluate(`(()=>{
    const c=document.querySelector('.scene-content'),title=document.querySelector('#page-scene .topbar').getBoundingClientRect();
    const nav=document.querySelector('.tabbar').getBoundingClientRect();
    return {y:scrollY,title:title.top,titleBottom:title.bottom,inner:c.scrollTop,range:c.scrollHeight-c.clientHeight,
      overflow:getComputedStyle(c).overflowY,nav:nav.top,width:document.scrollingElement.scrollWidth};
  })()`);
}
async function expandScene(){
  await tab('scene');
  assert.equal(await evaluate('scrollY'),0,'首次进入场景位于页首');
  await click('[aria-controls=deviceBody]');
  await waitFor(`document.querySelector('#deviceBody.open')&&!document.querySelector('#deviceBody').getAnimations({subtree:true}).some(a=>a.playState==='running')`);
  await settle();
}
async function checkScene(width,height,homeY){
  await expandScene();
  const start=await sceneMetrics();
  await scroll('document.scrollingElement.scrollHeight');
  const end=await sceneMetrics();
  assert(end.y>0&&Math.abs(start.title-end.title-end.y)<=1,'场景标题随文档滚动 '+JSON.stringify(end));
  if(height<=640)assert(end.titleBottom<=0,'短屏场景标题滚出视口');
  assert(end.inner===0&&end.range<=1&&!['scroll','auto','hidden','clip'].includes(end.overflow),'场景内容不独立滚动或裁切 '+JSON.stringify(end));
  assert.equal(end.width,width,'场景无横溢');
  assert.equal(end.nav,start.nav,'底栏保持原位');
  const last=await point('#sceneToolsEntry');
  assert(last.bottom<=end.nav,'末卡完整位于底栏上方');
  await click('#sceneToolsEntry');
  await waitFor(`document.querySelector('#xjSheetTitle').textContent==='高级工具'&&document.querySelector('#xjSheet').style.display==='flex'`);
  await waitFor(`!document.querySelector('#xjSheet').getAnimations({subtree:true}).some(a=>a.playState==='running'&&Number.isFinite(a.effect.getComputedTiming().endTime))`);
  await click('#xjSheetBox button[aria-label="返回场景"]');
  await waitFor(`document.querySelector('#xjSheet').style.display==='none'&&document.activeElement.id==='sceneToolsEntry'`);
  await settle();
  assert.equal(await evaluate('scrollY'),end.y,'详情返回恢复外层滚动位置');
  await tab('console');
  assert.equal(await evaluate('scrollY'),homeY,'跨页恢复主页滚动位置');
  await tab('scene');
  assert.equal(await evaluate('scrollY'),end.y,'跨页恢复场景滚动位置');
  await point('#sceneToolsEntry');
  return end.y;
}
async function checkBaseline(){
  await click('#theme',true);
  await waitFor(`!${child}.querySelector('#palette').hidden`);
  await settle();
  const old=await home();
  assert(old.stage<299&&old.frame===360,'旧版横屏主题展开挤压电芯');
  await click('#theme',true);
  await expandScene();
  await scroll('document.scrollingElement.scrollHeight');
  const scene=await sceneMetrics();
  assert(scene.y===0&&scene.range>0&&scene.overflow==='auto','旧版场景仅内部可滚动');
  console.log('旧版已复现：横屏主题挤压、场景文档无法滚动',old,scene);
}
async function load(width,height,dark){
  await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:true});
  await cdp('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:dark?'dark':'light'}]});
  await cdp('Emulation.setSafeAreaInsetsOverride',{insets:{top:dark?30:0,bottom:dark?24:0}});
  const url=origin+`/?size=${width}x${height}&dark=${dark}`;
  await cdp('Page.navigate',{url});
  await waitFor(`location.href===${JSON.stringify(url)}&&document.readyState==='complete'&&document.querySelector('#wake')?.open&&document.querySelector('#skip')`);
  await evaluate(`document.querySelector('#skip').click()`);
  await waitFor(`!document.querySelector('#wake')&&document.querySelector('#page-console.active')&&window.fakeCalls>0&&${child}?.querySelector('#stage')?.dataset.testView==='fixture-view-no-webgl'`);
  await waitFor(`!document.querySelector('.page-anim-in,.page-anim-out')`);
  if(dark)await evaluate(`(()=>{
    for(const [doc,css] of [[document,'.scene-entry-title,.info-row{font-size:20px!important}.scene-entry-sub,.scene-meta,.scene-status{font-size:17px!important}'],[${child},'#theme,#palette button,#tools button{font-size:17px!important}']]){
      const style=doc.createElement('style');style.textContent=css;doc.head.append(style);
    }
  })()`);
  await settle();
  assert.deepEqual(await evaluate(`[innerWidth,innerHeight,matchMedia('(prefers-color-scheme:dark)').matches,parseFloat(getComputedStyle(document.querySelector('#page-console .topbar')).top)]`),[width,height,dark,dark?30:0]);
  if(dark)assert(await evaluate(`innerHeight-document.querySelector('.tabbar').getBoundingClientRect().bottom>=24&&parseFloat(getComputedStyle(${child}.querySelector('#theme')).fontSize)===17`),'安全区与大字号实际生效');
}
try {
  await connect();
  if(baseline){
    await load(640,360,false);
    await checkBaseline();
  } else {
    for(const [width,height] of [[640,360],[360,640],[390,844],[430,932]])for(const dark of [false,true]){
      console.log(`${width}×${height} ${dark?'暗色 安全区30/24 大字号':'亮色'}`);
      await load(width,height,dark);
      const result=await checkHome(height);
      const sceneY=await checkScene(width,height,result.homeY);
      if(width===390){
        await tab('console');
        await checkThemeRegression();
        console.log('五款主题预览、取消、应用、重载和恢复默认通过');
      }
      console.log('通过', {...result,sceneY});
    }
    await load(390,844,false);
    await evaluate(`(()=>{
      const s=document.documentElement.style;
      s.setProperty('--native-safe-top','44px');
      s.setProperty('--native-safe-bottom','24px');
      window.dispatchEvent(new Event('nativeinsets'));
      return true;
    })()`);
    await settle();
    const nativeSafe=await evaluate(`(()=>{
      const f=document.getElementById('homeCell'),d=f.contentDocument;
      const title=document.querySelector('#page-console.active > .topbar h1').getBoundingClientRect();
      const theme=d.getElementById('theme').getBoundingClientRect();
      const topbar=document.querySelector('#page-console.active > .topbar').getBoundingClientRect();
      const nav=document.querySelector('.tabbar').getBoundingClientRect();
      return {topbar:topbar.top,title:title.top,buttonDelta:f.getBoundingClientRect().top+theme.top+theme.height/2-title.top-title.height/2,
        navBottom:nav.bottom,viewport:innerHeight,childTop:getComputedStyle(d.documentElement).getPropertyValue('--native-safe-top').trim()};
    })()`);
    assert(nativeSafe.topbar>=44&&nativeSafe.title>=44,'原生 inset 将标题推离状态栏 '+JSON.stringify(nativeSafe));
    assert(Math.abs(nativeSafe.buttonDelta)<=1,'原生 inset 同步后模型主题与标题保持对齐 '+JSON.stringify(nativeSafe));
    assert(nativeSafe.viewport-nativeSafe.navBottom>=24,'原生底部 inset 推离手势栏 '+JSON.stringify(nativeSafe));
    assert.equal(nativeSafe.childTop,'44px','电芯 iframe 收到原生 inset');
    console.log('原生安全区回退通过',nativeSafe);
  }
  assert.deepEqual(errors,[],'无页面异常及外部请求');
} finally {
  socket?.terminate();
  if(browser.exitCode===null&&browser.signalCode===null){
    const exit=once(browser,'exit');
    browser.kill('SIGTERM');
    await exit;
  }
  server.close();
  await rm(profile,{recursive:true,force:true,maxRetries:3});
}
