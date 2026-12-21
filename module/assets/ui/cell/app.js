import { mountPanel } from './panel.js';

const $=selector=>document.querySelector(selector);
const all=selector=>[...document.querySelectorAll(selector)];
const app=$('#app'),stage=$('#stage'),panel=$('#panel'),points=$('#points'),tools=$('#tools');
const theme=$('#theme'),palette=$('#palette'),header=$('.bar'),canvas=$('#battery-canvas');
const keys=all('.pin'),views=all('[data-view]'),colors=all('[data-skin]');
const state={};
const zoomMuteKey='ht_splash_mute';
const zoomVolumes={in:.10,out:.40};
const zoomBuffers=new Map(),zoomSources=new Map(),pinchSources=new Set();
let zoomContext,zoomDirection=0,zoomMode='',zoomName='',zoomWheelSource,zoomWheelStarted=0;
let zoomGestureActive=false,zoomSuppressed=false,zoomSuppressUntil=0,zoomRelease=0,pinchTimer=0,pinchNext=0,pinchInterval=.060,zoomGeneration=0;
let zoomMuted=false;
try{zoomMuted=localStorage.getItem(zoomMuteKey)==='1'}catch{}
function stopZoomSource(source){
  const gain=zoomSources.get(source);
  if(!gain)return;
  zoomSources.delete(source);pinchSources.delete(source);source.onended=null;
  try{source.stop()}catch{}
  try{source.disconnect()}catch{}
  try{gain.disconnect()}catch{}
}
function stopPinch(){
  clearTimeout(pinchTimer);pinchTimer=0;zoomName='';pinchNext=0;
  for(const source of [...pinchSources])stopZoomSource(source);
  pinchSources.clear();
}
function stopWheel(){if(zoomWheelSource)stopZoomSource(zoomWheelSource);zoomWheelSource=null;zoomWheelStarted=0}
function stopZoomAudio(){
  zoomGeneration++;clearTimeout(zoomRelease);zoomRelease=0;stopPinch();stopWheel();zoomMode='';zoomDirection=0;
}
function resumeZoomContext(){
  const generation=zoomGeneration;
  try{zoomContext.resume()?.catch(()=>{if(generation===zoomGeneration)stopZoomAudio()})}
  catch{if(generation===zoomGeneration)stopZoomAudio()}
}
function playZoomBuffer(name,when,offset,duration,level,pinch=false){
  const buffer=zoomBuffers.get(name);
  if(!zoomContext||!buffer||duration<=0)return null;
  let source,gain;
  try{
    source=zoomContext.createBufferSource();gain=zoomContext.createGain();source.buffer=buffer;
    gain.gain.value=level;source.connect(gain).connect(zoomContext.destination);zoomSources.set(source,gain);
    if(pinch)pinchSources.add(source);
    source.onended=()=>{zoomSources.delete(source);pinchSources.delete(source);source.disconnect();gain.disconnect();if(source===zoomWheelSource)zoomWheelSource=null};
    source.start(when,offset,duration);return source;
  }catch{
    if(source)stopZoomSource(source);
    else if(gain)try{gain.disconnect()}catch{}
    return null;
  }
}
function schedulePinch(){
  if(!zoomName||!zoomContext)return;
  const buffer=zoomBuffers.get(zoomName),offset=zoomName==='in'?.035:0;
  if(!buffer)return;
  const duration=Math.min(.16,buffer.duration-offset),now=zoomContext.currentTime;
  if(duration<=0)return stopPinch();
  pinchNext=Math.max(pinchNext,now);
  try{
    while(pinchNext<now+.06){
      const level=zoomVolumes[zoomName]*.75*Math.sqrt(pinchInterval/duration);
      const source=playZoomBuffer(zoomName,pinchNext,offset,duration,level,true);
      if(!source)return stopPinch();
      pinchNext+=pinchInterval;
    }
    pinchTimer=setTimeout(schedulePinch,20);
  }catch{stopPinch()}
}
function startPinch(name,speed){
  stopPinch();stopWheel();zoomName=name;pinchInterval=.060-.010*Math.min(1,Math.abs(speed));pinchNext=zoomContext.currentTime;
  schedulePinch();
}
function startWheel(name,speed){
  const buffer=zoomBuffers.get(name),offset=name==='in'?.035:0;
  if(!buffer||buffer.duration<=offset)return;
  const now=zoomContext.currentTime,interval=.20-.07*Math.min(1,Math.abs(speed));
  if(zoomWheelSource&&now-zoomWheelStarted<interval)return;
  const repeated=zoomWheelStarted>0;
  if(zoomWheelSource)stopZoomSource(zoomWheelSource);
  zoomWheelSource=playZoomBuffer(name,now,offset,buffer.duration-offset,repeated?zoomVolumes[name]*.75:zoomVolumes[name]);
  if(zoomWheelSource)zoomWheelStarted=now;
}
function armZoomRelease(){
  clearTimeout(zoomRelease);
  zoomRelease=setTimeout(()=>{zoomRelease=0;stopZoomAudio();zoomGestureActive=false;zoomSuppressed=false;zoomSuppressUntil=0},112);
}
function handleCellZoom(speed,pinchDelta,phase){
  if(phase==='start'){
    stopZoomAudio();zoomGestureActive=true;zoomSuppressUntil=0;
    zoomSuppressed=zoomMuted||document.hidden||state.active!==true;
    return;
  }
  if(phase==='end'||phase==='cancel'){
    stopZoomAudio();zoomGestureActive=false;zoomSuppressed=false;zoomSuppressUntil=0;return;
  }
  if(!Number.isFinite(speed)||!speed){stopZoomAudio();return}
  if(zoomMuted||document.hidden||state.active!==true){
    zoomSuppressed=true;zoomSuppressUntil=performance.now()+112;stopZoomAudio();return;
  }
  if(zoomSuppressed){
    if(zoomGestureActive)return;
    if(performance.now()<zoomSuppressUntil){zoomSuppressUntil=performance.now()+112;return}
    zoomSuppressed=false;zoomSuppressUntil=0;
  }
  if(!zoomContext||zoomContext.state==='closed')return;
  const direction=Math.sign(speed),name=direction>0?'in':'out',mode=pinchDelta===undefined?'wheel':'pinch';
  if(zoomDirection!==direction||zoomMode!==mode){stopZoomAudio();zoomDirection=direction;zoomMode=mode}
  resumeZoomContext();
  if(mode==='pinch'){
    pinchInterval=.060-.010*Math.min(1,Math.abs(speed));
    if(zoomName!==name)startPinch(name,speed);
  }else startWheel(name,speed);
  armZoomRelease();
}
function silenceZoom(){
  if(zoomGestureActive||zoomDirection||zoomMode)zoomSuppressed=true;
  zoomSuppressUntil=performance.now()+112;stopZoomAudio();
}
function prepareZoomAudio(){
  const AudioContextType=window.AudioContext||window.webkitAudioContext;
  if(!AudioContextType)return;
  try{zoomContext=new AudioContextType()}catch{return}
  const assets=[['in','../audio/cell-zoom-in-c.mp3'],['out','../audio/cell-zoom-out-d.mp3']];
  Promise.all(assets.map(async([name,path])=>{
    const response=await fetch(new URL(path,import.meta.url));
    if(!response.ok)throw new Error('缩放音效资源不可用');
    return[name,await zoomContext.decodeAudioData(await response.arrayBuffer())];
  })).then(entries=>{for(const[name,buffer]of entries)zoomBuffers.set(name,buffer)}).catch(()=>zoomBuffers.clear());
}
prepareZoomAudio();
window.addEventListener('pagehide',silenceAll);
window.addEventListener('blur',silenceAll);
document.addEventListener('mouseleave',silenceAll);
document.addEventListener('visibilitychange',()=>{if(document.hidden)silenceAll()});
window.addEventListener('storage',event=>{
  if(event.key!==zoomMuteKey&&event.key!==null)return;
  zoomMuted=event.key===null?(()=>{try{return localStorage.getItem(zoomMuteKey)==='1'}catch{return true}})():event.newValue==='1';
  if(zoomMuted)silenceAll();
});
function loadCellAudio(file,loop=false){
  if(typeof window.Audio!=='function')return null;
  try{
    const audio=new window.Audio(new URL(`../audio/${file}`,import.meta.url));
    audio.preload='auto';audio.loop=loop;return audio;
  }catch{return null}
}
const rotateAudio=loadCellAudio('cell-rotate-h.mp3',true);
const transitionAudio=loadCellAudio('cell-transition-g.wav');
let rotatePlaying=false,rotateLevel=0,rotateGeneration=0,transitionGeneration=0;
function cellPageActive(){
  try{const page=parent.document.getElementById('page-console');return !page||page.classList.contains('active')&&!page.inert}
  catch{return true}
}
function stopRotateSound(){
  rotateGeneration++;rotatePlaying=false;rotateLevel=0;
  if(!rotateAudio)return;
  try{rotateAudio.pause();rotateAudio.currentTime=0}catch{}
}
function stopTransitionSound(){
  transitionGeneration++;
  if(!transitionAudio)return;
  try{transitionAudio.pause();transitionAudio.currentTime=0}catch{}
}
function playRotateSound(speed){
  if(!Number.isFinite(speed)||!speed||!rotateAudio)return stopRotateSound();
  if(zoomMuted||document.hidden||zoomSuppressed||!cellPageActive())return stopRotateSound();
  if(!rotatePlaying){
    const token=++rotateGeneration;rotatePlaying=true;
    try{
      rotateAudio.currentTime=0;rotateAudio.loop=true;rotateAudio.volume=0;
      const playback=rotateAudio.play();
      playback?.catch(()=>{if(token===rotateGeneration)stopRotateSound()});
    }catch{stopRotateSound();return}
  }
  const target=.45+.55*Math.min(1,Math.abs(speed)/.12);
  rotateLevel+=(target-rotateLevel)*.35;
  try{rotateAudio.volume=Math.max(0,Math.min(1,rotateLevel))}catch{}
}
function playTransitionSound(){
  stopZoomAudio();stopRotateSound();stopTransitionSound();
  if(!transitionAudio||zoomMuted||document.hidden||!cellPageActive())return;
  const token=transitionGeneration;
  try{
    transitionAudio.loop=false;transitionAudio.currentTime=0;transitionAudio.volume=.85;
    const playback=transitionAudio.play();
    playback?.catch(()=>{if(token===transitionGeneration)stopTransitionSound()});
  }catch{if(token===transitionGeneration)stopTransitionSound()}
}
function silenceAll(){silenceZoom();stopRotateSound();stopTransitionSound()}
function handleCellMotion(kind,speed,pinchDelta){
  if(kind==='start'){handleCellZoom(0,undefined,'start');return}
  if(kind==='stop'){handleCellZoom(0,undefined,'end');stopRotateSound();return}
  if(kind==='zoom'){stopRotateSound();handleCellZoom(speed,pinchDelta);return}
  if(kind==='rotate'){
    stopZoomAudio();
    if(zoomMuted||document.hidden||zoomSuppressed||!cellPageActive())return stopRotateSound();
    playRotateSound(speed);
  }
}
const soundPageObserver=(()=>{
  try{
    const page=parent.document.getElementById('page-console');
    if(!page)return null;
    const observer=new MutationObserver(()=>{if(!page.classList.contains('active')||page.inert)silenceAll()});
    observer.observe(page,{attributes:true,attributeFilter:['class','inert']});return observer;
  }catch{return null}
})();
const statusNote=document.createElement('p');
statusNote.id='status-note';
statusNote.className='status-note';
statusNote.setAttribute('role','status');
statusNote.setAttribute('aria-live','polite');
stage.append(statusNote);
let view,active,auto=true,turning=false,skin='mint',pendingSkin='mint',appliedSkin='mint',snapshotAvailable=false;
try{
  const stored=localStorage.getItem('ht_cell_skin');
  if(colors.some(b=>b.dataset.skin===stored))skin=stored;
}catch{}
pendingSkin=skin;appliedSkin=skin;

const validSkins=new Set(colors.map(button=>button.dataset.skin));
let skinToastTimer=0;
function themeRoots(){
  const roots=[document.documentElement];
  try{
    const owner=window.parent;
    if(owner!==window&&owner.document?.documentElement&&owner.document!==document)roots.push(owner.document.documentElement);
  }catch{}
  return [...new Set(roots.filter(Boolean))];
}
function captureThemeRoots(){
  return themeRoots().map(root=>({root,present:root.hasAttribute('data-theme'),value:root.dataset.theme}));
}
function restoreThemeRoots(snapshot){
  for(const item of snapshot){
    try{if(item.present)item.root.dataset.theme=item.value;else item.root.removeAttribute('data-theme')}catch{}
  }
}
function showThemeFailure(){
  const toast=$('#toast');
  toast.textContent='主题预览失败，已恢复上一主题';toast.classList.add('show');
  clearTimeout(skinToastTimer);skinToastTimer=setTimeout(()=>toast.classList.remove('show'),1500);
}
function applyTheme(name){
  if(!validSkins.has(name))return false;
  const previous=appliedSkin,snapshot=captureThemeRoots();
  try{
    for(const root of themeRoots())root.dataset.theme=name;
    if(view&&previous!==name)view.theme(name);
    appliedSkin=name;return true;
  }catch{
    restoreThemeRoots(snapshot);
    if(view&&validSkins.has(previous)&&previous!==name)try{view.theme(previous)}catch{}
    appliedSkin=previous;showThemeFailure();return false;
  }
}
function updateSkinSelection(name){
  pendingSkin=name;
  for(const button of colors){
    const checked=button.dataset.skin===name;button.setAttribute('aria-pressed',String(checked));
    if(checked)$('#skin-name').textContent=button.getAttribute('aria-label');
  }
}
applyTheme(skin);

function unsupportedConfig(key){return state.mtk&&(key==='charge'||key==='power')||key==='power'&&state.powerUnsupported===true}
function finiteNonNegative(value){return typeof value==='number'&&Number.isFinite(value)&&value>=0}
function finiteTemperature(value){return typeof value==='number'&&Number.isFinite(value)}
function displayNumber(value){return (typeof value==='number'&&Number.isFinite(value))||(typeof value==='string'&&value.trim()!==''&&Number.isFinite(Number(value)))}
function displayText(value){return typeof value==='string'&&value.trim()!==''&&value!=='—'}
function explainMissing(){
  const messages=[];
  if(!snapshotAvailable)messages.push('父页状态接口暂不可用，缺失读数显示为「—」，配置入口暂不可用。');
  else if(state.active){
    const missingFront=!displayText(state.statusLabel)||!finiteNonNegative(state.percent)||state.percent>100||!finiteTemperature(state.temperature)||!finiteNonNegative(state.watts)||typeof state.bypass!=='boolean';
    const missingBack=stage.dataset.view==='back'&&(!finiteNonNegative(state.health)||state.health>100||!finiteNonNegative(state.remaining)||!finiteNonNegative(state.full)||!finiteNonNegative(state.cycles)||!(state.fake===false||finiteNonNegative(state.fake))||!displayNumber(state.voltage)||!displayNumber(state.current));
    if(missingFront||missingBack)messages.push('部分状态数据暂不可用，缺失项显示为「—」，不代表 0；状态动画也不代表实时充放电结果。');
    if(!state.charge||!displayText(state.thermal)||!state.power)messages.push('部分配置尚未读取，对应操作入口暂不可用。');
  }
  if(state.active&&unsupportedConfig('power'))messages.push('当前设备不支持充电功率调节，功率入口暂不可用。');
  if(state.percentSimulated)messages.push('当前显示为模拟电量，不代表设备实测值。');
  statusNote.textContent=messages.join(' ');
  statusNote.hidden=messages.length===0;
}
function describe(){
  const s=state;
  const front=`${s.statusLabel??'—'}，电量 ${s.percent??'—'}%${s.percentSimulated?'（模拟电量）':''}，温度 ${s.temperature??'—'} °C，实时功率 ${s.watts??'—'} W，旁路${s.bypass==null?'—':s.bypass?'已开启':'未开启'}`;
  const back=`电池健康度 ${s.health??'—'}，实时容量 ${s.remaining??'—'}，满充容量 ${s.full??'—'} mAh，伪装${s.fake===false?'未开启':s.fake??'—'}，循环 ${s.cycles??'—'}，${s.voltage??'—'} V，${s.current??'—'} A`;
  const text={front,back,cutaway:'电芯内部结构示意'}[stage.dataset.view];
  canvas.setAttribute('aria-label',`${text}。可拖动旋转、双指或滚轮缩放`);
  explainMissing();
  $('#fallback-data').textContent=front;
}
let homeLayoutFrame=0;
function fitHomeLayout(){
  homeLayoutFrame=0;
  try{
    const frame=window.frameElement;
    if(!frame?.getBoundingClientRect().width)return;
    const root=document.documentElement;
    root.style.setProperty('--home-viewport-height',parent.innerHeight+'px');
    const title=parent.document.querySelector('#page-console.active > .topbar h1');
    if(title){
      root.style.setProperty('--home-top',(title.getBoundingClientRect().top-frame.getBoundingClientRect().top)+'px');
      const bar=title.parentElement,style=parent.getComputedStyle(bar);
      root.style.setProperty('--home-brand-height',(bar.getBoundingClientRect().height-parseFloat(style.paddingTop)-parseFloat(style.paddingBottom))+'px');
    }
    const height=Math.ceil(app.getBoundingClientRect().height)+'px';
    if(frame.style.height!==height)frame.style.height=height;
  }catch{}
}
function scheduleHomeLayout(){
  if(!homeLayoutFrame)homeLayoutFrame=requestAnimationFrame(fitHomeLayout);
}
function sync(){
  scheduleHomeLayout();
  let snapshot;
  try{snapshot=parent.getCellSnapshot?.()}catch{}
  const available=!!snapshot&&typeof snapshot==='object'&&!Array.isArray(snapshot);
  snapshotAvailable=available;
  for(const key of Object.keys(state))delete state[key];
  if(available){
    Object.assign(state,snapshot);
    for(const key of ['percent','watts','health','remaining','full','cycles']){
      if(state[key]!=null&&!finiteNonNegative(state[key]))state[key]=null;
    }
    if(state.temperature!=null&&!finiteTemperature(state.temperature))state.temperature=null;
    if(state.percent>100)state.percent=null;
    state.percentSimulated=snapshot.percentSimulated===true||snapshot.percentSource==='welcome-preview';
    if(state.health>100)state.health=null;
    if(typeof state.statusLabel!=='string'||!state.statusLabel.trim()||state.statusLabel==='Unknown')state.statusLabel='—';
    if(typeof state.charging!=='boolean')state.charging=null;
    if(typeof state.bypass!=='boolean')state.bypass=null;
    if(!(state.fake===false||finiteNonNegative(state.fake)))state.fake=null;
    state.active=snapshot.active===true;
    if(!state.guard||typeof state.guard!=='object'||Array.isArray(state.guard))state.guard={};
    for(const key of ['enabled','triggered'])if(typeof state.guard[key]!=='boolean')state.guard[key]=null;
    if(state.guard.limit!=null&&!finiteNonNegative(state.guard.limit))state.guard.limit=null;
    if(typeof state.guard.profile!=='string')state.guard.profile=null;
    if(!state.charge||typeof state.charge!=='object'||typeof state.charge.enabled!=='boolean'||!displayText(state.charge.on)||!displayText(state.charge.off))state.charge=null;
    if(!displayText(state.thermal))state.thermal=null;
    if(!state.power||typeof state.power!=='object'||typeof state.power.enabled!=='boolean'||!displayText(state.power.mode)||!Number.isInteger(state.power.watts)||state.power.watts<5||state.power.watts>120)state.power=null;
  }else state.active=false;
  const {charge,thermal,power,guard}=state;
  const values={charge:charge?.enabled?charge.on:charge?'已关闭':null,thermal,
    power:!power?null:!power.enabled?'已关闭':power.mode==='自定义'?`${power.watts} W`:power.mode,
    guard:guard?.enabled==null?'—':guard.enabled?'已开启':'已关闭'};
  for(const button of keys){
    const key=button.dataset.key;
    const blocked=unsupportedConfig(key);
    button.disabled=!state.active||blocked||(key!=='guard'&&!values[key]);
    button.title=key==='power'&&blocked?'当前设备不支持充电功率调节':'';
    button.querySelector('b').textContent=blocked?'不支持':values[key]??'—';
  }
  if(active&&!active.closing&&!active.saving&&(!state.active||active.key.disabled))leave();
  if(!state.active&&!palette.hidden)closePalette(false);
  active?.panel?.refresh();
  if(!state.active)silenceZoom();
  view?.visible(state.active);
  if(state.active)view?.refresh();
  describe();
}
const nativeSafeKeys=['--native-safe-top','--native-safe-right','--native-safe-bottom','--native-safe-left'];
function syncNativeInsets(){
  try{
    const source=parent.document.documentElement.style;
    const target=document.documentElement.style;
    for(const key of nativeSafeKeys){
      const value=source.getPropertyValue(key);
      if(value) target.setProperty(key,value);
    }
  }catch{}
  scheduleHomeLayout();
}
window.addEventListener('cellupdate',sync);
window.addEventListener('resize',sync);
const homeLayoutObserver=new ResizeObserver(scheduleHomeLayout);
homeLayoutObserver.observe(app,{box:'border-box'});
try{
  if(window.frameElement){
    parent.addEventListener('resize',scheduleHomeLayout);
    parent.addEventListener('nativeinsets',syncNativeInsets);
    const brand=parent.document.querySelector('#page-console > .topbar');
    if(brand)homeLayoutObserver.observe(brand);
  }
}catch{}
syncNativeInsets();
stage.dataset.view='front';
sync();

function markLayer(layer){history.pushState({layer},'')}
function popLayer(layer){if(history.state?.layer===layer)history.back()}
function pickSkin(name){
  if(!validSkins.has(name))return;
  updateSkinSelection(name);
  if(!applyTheme(name))updateSkinSelection(appliedSkin);
}
function closePalette(save){
  const next=save?pendingSkin:skin;
  if(save){
    const previous=skin;
    if(!applyTheme(next)){updateSkinSelection(previous);return}
    skin=next;
    try{localStorage.setItem('ht_cell_skin',skin)}catch{
      $('#toast').textContent='仅本页保留主题';$('#toast').classList.add('show');
      clearTimeout(skinToastTimer);skinToastTimer=setTimeout(()=>$('#toast').classList.remove('show'),1500);
    }
  }else{
    if(!applyTheme(skin)){updateSkinSelection(skin);}
    pendingSkin=skin;updateSkinSelection(skin);
  }
  palette.hidden=true;app.classList.remove('theming');points.inert=!view;
  theme.setAttribute('aria-expanded','false');theme.focus({preventScroll:true});popLayer('theme');
}
theme.onclick=()=>{
  if(!palette.hidden)return closePalette(false);
  if(active)return;
  silenceZoom();
  markLayer('theme');app.classList.add('theming');palette.hidden=false;points.inert=true;
  theme.setAttribute('aria-expanded','true');updateSkinSelection(skin);applyTheme(skin);
};
for(const button of colors)button.onclick=()=>pickSkin(button.dataset.skin);
$('#default-skin').onclick=()=>pickSkin('mint');
$('#cancel-skin').onclick=()=>closePalette(false);
$('#save-skin').onclick=()=>closePalette(true);
function rollbackPaletteOnExit(){
  if(palette.hidden)return;
  applyTheme(skin);pendingSkin=skin;updateSkinSelection(skin);
  palette.hidden=true;app.classList.remove('theming');points.inert=!view;
  theme.setAttribute('aria-expanded','false');
}
window.addEventListener('pagehide',rollbackPaletteOnExit);
function rotate(flag){
  auto=flag;view?.rotate(flag);$('#auto-rotate').setAttribute('aria-pressed',String(flag));
}
async function setView(name,reset=false){
  if(!view||active||turning||!['front','back','cutaway'].includes(name))return;
  const changes=reset?(typeof view.isAtFront!=='function'||!view.isAtFront()):(typeof view.isAtView!=='function'||!view.isAtView(name));
  turning=true;stage.dataset.view=name;describe();
  for(const b of views)b.setAttribute('aria-pressed',String(b.dataset.view===name));
  $('.view-switch').style.setProperty('--index',views.findIndex(b=>b.dataset.view===name));
  if(reset)rotate(false);
  if(changes)playTransitionSound();
  try{await (reset?view.reset():view.show(name))}finally{turning=false}
}
for(const b of views)b.onclick=()=>setView(b.dataset.view);
$('#auto-rotate').onclick=()=>rotate(!auto);
$('#reset-view').onclick=()=>setView('front',true);

let focusScrollY=null;
function lock(locked){
  if(locked){
    try{focusScrollY=parent.scrollY||parent.pageYOffset||0}catch{focusScrollY=null}
  }
  app.classList.toggle('focused',locked);
  const navigation=parent.document.querySelector('.tabbar');
  if(navigation)navigation.inert=locked;
  parent.document.body.classList.toggle('cell-focused',locked);
  header.inert=canvas.inert=locked;
  points.inert=tools.inert=locked||!view;
  if(!locked&&focusScrollY!=null){
    const y=focusScrollY;focusScrollY=null;scheduleHomeLayout();
    requestAnimationFrame(()=>requestAnimationFrame(()=>{try{parent.scrollTo(0,y)}catch{}}));
  }
}
async function leave(){
  const session=active;
  if(!session||session.closing||session.saving)return;
  session.closing=true;session.panel?.destroy();panel.hidden=true;panel.replaceChildren();
  popLayer('panel');
  if(view){playTransitionSound();await view.restore()}
  active=null;lock(false);
  if(state.active)session.key.focus({preventScroll:true});
}
async function openPanel(button){
  sync();
  if(active||!palette.hidden||turning||!view||!state.active||button.disabled||unsupportedConfig(button.dataset.key))return;
  const key=button.dataset.key,session={key:button};
  silenceAll();active=session;markLayer('panel');lock(true);playTransitionSound();await view.focus();
  if(active!==session||session.closing)return;
  panel.setAttribute('aria-label',button.querySelector('span').textContent);
  session.panel=mountPanel(panel,key,state,{onCancel:leave,async onApply(value,report){
    session.saving=true;
    try{
      sync();
      if(key==='guard'||unsupportedConfig(key)||!await parent.applyCellChange(key,value))throw new Error('保存失败');
      report(100);sync();
    }finally{session.saving=false}
    leave();
  }});
  panel.hidden=false;panel.focus({preventScroll:true});
}
for(const button of keys)button.onclick=()=>openPanel(button);
window.__rezhaleBack=function(){
  if(active){
    if(active.closing||active.saving)return true;
    leave();
    return true;
  }
  if(!palette.hidden){closePalette(false);return true;}
  return false;
};
function dismiss(){
  if(active)leave();
  else if(!palette.hidden)closePalette(false);
}
window.addEventListener('popstate',dismiss);
window.addEventListener('keydown',e=>{if(e.key==='Escape'&&!e.defaultPrevented)dismiss()});
function fallback(reason='三维电芯暂不可用；主页仍显示可读取的状态，配置可在场景页调整。'){
  silenceAll();zoomGestureActive=false;zoomSuppressed=false;
  view=null;stage.dataset.engine='unavailable';
  if(active)leave();if(!palette.hidden)closePalette(false);
  theme.disabled=false;points.inert=tools.inert=true;
  $('#load').hidden=canvas.hidden=$('.shadow').hidden=true;
  $('#fallback-reason').textContent=reason;
  $('#fallback').hidden=false;
}
$('#retry').onclick=()=>location.reload();
try{
  const {mountView}=await import('./view.js');
  view=mountView(stage,state,skin,()=>fallback('三维电芯运行中断；主页仍显示可读取的状态，重新加载可再次尝试。'),handleCellMotion);
  applyTheme(skin);rotate(auto);sync();
  stage.dataset.engine='three-webgl';$('#load').hidden=true;
  theme.disabled=tools.inert=points.inert=false;
}catch(error){console.error('三维电芯加载失败',error);fallback('三维电芯未能初始化；主页仍显示可读取的状态，配置可在场景页调整。')}
