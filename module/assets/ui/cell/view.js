import * as T from 'three';
import { OrbitControls } from './vendor/addons/controls/OrbitControls.js';
import { makeCell, glass } from './cell.js';

const clamp=T.MathUtils.clamp;
const mix=T.MathUtils.lerp;
const front={theta:.16,phi:1.48,zoom:1,cut:0,focus:0};
const poses={front,back:{...front,theta:Math.PI+.16},cutaway:{...front,theta:.76,phi:1.32,cut:1}};
const reduced=matchMedia('(prefers-reduced-motion: reduce)');

export function mountView(stage,state,skin,onLoss,onMotion) {
  const canvas=stage.querySelector('canvas');
  const renderer=new T.WebGLRenderer({canvas,alpha:true,antialias:true,powerPreference:'low-power'});
  renderer.debug.onShaderError=()=>{throw new Error('电芯材质编译失败')};
  const scene=new T.Scene(),camera=new T.OrthographicCamera(-1,1,1,-1,.1,50);
  const pose={...front,theta:reduced.matches?front.theta:.68};
  const sphere=new T.Spherical(10,pose.phi,pose.theta);
  camera.position.setFromSpherical(sphere);
  const controls=new OrbitControls(camera,canvas);
  controls.enablePan=false;
  controls.minZoom=.74; controls.maxZoom=1.42;
  controls.minPolarAngle=.65; controls.maxPolarAngle=2.47;
  controls.rotateSpeed=.7; controls.zoomSpeed=.86;
  const model=makeCell(scene,state,skin);
  const panel=stage.querySelector('#panel'),shadow=stage.querySelector('.shadow');
  const wires=stage.querySelector('#wires');
  const pins=[...stage.querySelectorAll('.pin')];
  const leads=pins.map(()=>{
    const path=document.createElementNS(wires.namespaceURI,'path');
    const dot=document.createElementNS(wires.namespaceURI,'circle');
    dot.setAttribute('r','3.1');path.setAttribute('pathLength','1');
    wires.append(path,dot);return {path,dot};
  });
  let width=0,height=0,base=0,expanded=0,normalHeight=0;
  let saved,transition,auto=false,drag=false,visible=true,lost=false;
  let raf=0,last=0,clock=0,tilt=0,speed=0,fill=reduced.matches?1:0;
  let manualGesture=false,wheel=false,lastZoom=camera.zoom,lastZoomAt=performance.now();
  const lastPosition=camera.position.clone();
  const touchPointers=new Set();
  canvas.addEventListener('wheel',()=>{wheel=true;queueMicrotask(()=>{wheel=false})},{capture:true,passive:true});
  canvas.addEventListener('pointerdown',event=>{if(event.pointerType==='touch')touchPointers.add(event.pointerId)},{capture:true});
  canvas.addEventListener('pointerup',event=>{
    if(!touchPointers.delete(event.pointerId))return;
    if(touchPointers.size===0)cancelGesture();
  },{capture:true});
  canvas.addEventListener('pointercancel',event=>{
    if(!touchPointers.delete(event.pointerId))return;
    if(touchPointers.size===0)cancelGesture();
  },{capture:true});
  function cancelGesture(clearPointers=false){
    if(clearPointers)touchPointers.clear();
    if(!manualGesture)return;
    manualGesture=false;onMotion?.('stop');
  }
  let endTheme=0;
  const scratch=new T.Vector3();
  function drawLeads(size,center) {
    const halfX=Math.abs(Math.cos(pose.theta))*1.33+Math.abs(Math.sin(pose.theta))*(.26+pose.cut*.98);
    const anchor=halfX*size;
    const dy=Math.sin(pose.phi)*size*1.14;
    leads.forEach(({path,dot},i)=>{
      const sign=i%2?1:-1;
      const x=width/2+sign*anchor,y=center+(i<2?-dy:dy);
      const sx=pins[i].offsetLeft+(i%2?0:pins[i].offsetWidth);
      const sy=pins[i].offsetTop;
      path.setAttribute('d',`M${sx} ${sy} H${mix(sx,x,.47)} L${x} ${y}`);
      dot.setAttribute('cx',x);dot.setAttribute('cy',y);
    });
  }
  function resize(){
    width=stage.clientWidth;height=stage.clientHeight;
    if(!width||!height)return;
    // 高密度屏优先按原生像素绘制，限制大画布的多重采样开销。
    const ratio=Math.min(devicePixelRatio,Math.sqrt(2500000/(width*height)));
    renderer.setDrawingBufferSize(width,height,ratio);
    if(!saved)normalHeight=height;
    base=Math.min(width*.552/2.68,(normalHeight-22)/4.58);
    expanded=Math.min((width-22)/2.68,(height-16)/4.58,147);
    const pinOffset=Math.min(1.19*base,height*.31);
    stage.style.setProperty('--pin-top',`${normalHeight/2-pinOffset}px`);
    stage.style.setProperty('--pin-bottom',`${normalHeight/2+pinOffset}px`);
    Object.assign(panel.style,{
      width:`${glass.width*expanded}px`,height:`${glass.height*expanded}px`,
      left:`${(width-glass.width*expanded)/2}px`,top:`${height/2+(.11-glass.height/2)*expanded}px`
    });
    panel.style.setProperty('--glass-radius',`${glass.radius*expanded}px`);
    render(0); schedule();
  }
  function render(dt) {
    if(!width||!height||lost)return;
    const f=pose.focus;
    const size=mix(base*(1-.1*pose.cut),expanded,f);
    const unit=size*pose.zoom;
    const bob=reduced.matches?0:Math.sin(clock*1.45)*(1-f)*.037;
    const center=mix(normalHeight,height,f)/2+(.11-bob)*unit;
    model.body.position.y=(height/2-center)/unit;
    camera.left=-width/(2*size);camera.right=-camera.left;
    camera.top=height/(2*size);camera.bottom=-camera.top;
    camera.zoom=pose.zoom;camera.updateProjectionMatrix();
    camera.position.setFromSpherical(sphere.set(10,pose.phi,pose.theta));
    camera.lookAt(0,0,0);
    model.frame(clock,pose.theta,pose.cut,f,fill,tilt,reduced.matches?1:dt);
    renderer.render(scene,camera);
    if(!f){
      drawLeads(unit,center);
      shadow.style.opacity=String(.82-bob*3);
      stage.style.setProperty('--floor',`${Math.min(height-7,normalHeight/2+unit*2.32)}px`);
      stage.style.setProperty('--cell-width',`${unit*2.68}px`);
    }
    shadow.hidden=f>.05;
  }
  function schedule(){
    if(!raf&&!lost&&visible&&!document.hidden&&width&&height)raf=requestAnimationFrame(tick);
  }
  function tick(now){
    raf=0;
    if(!visible||document.hidden||lost)return;
    const fast=transition||auto||drag||fill<1||clock<endTheme||Math.abs(tilt)>.002;
    if(!fast&&now-last<32){schedule();return}
    const dt=Math.min(.05,(now-last)/1000);last=now;
    if(!reduced.matches)clock+=dt;
    if(!reduced.matches&&fill<1)fill=Math.min(1,fill+dt*1.1);
    else fill=1;
    if(transition){
      const {from,to,start,duration,finish}=transition;
      const t=reduced.matches?1:clamp((now-start)/duration,0,1);
      const s=t*t*(3-2*t);
      for(const key in from)pose[key]=mix(from[key],to[key],s);
      if(t===1){transition=null;controls.enabled=!saved;finish()}
    } else if(auto&&!saved&&!drag)pose.theta+=dt*.26;
    if(reduced.matches||saved)tilt=speed=0;
    else {
      speed+=(-60*tilt-7*speed)*dt;
      tilt=clamp(tilt+speed*dt,-.08,.08);
    }
    render(dt);
    if(transition||auto||(!reduced.matches&&!saved))schedule();
  }
  function move(to,duration=440){
    if(lost)return Promise.resolve();
    cancelGesture(true);
    transition?.finish();
    controls.enabled=false;
    drag=false;
    const from={...pose};
    const d=to.theta-from.theta;
    const target={...to,theta:from.theta+Math.atan2(Math.sin(d),Math.cos(d))};
    if(reduced.matches){
      transition=null;Object.assign(pose,target);controls.enabled=!saved;render(0);
      return Promise.resolve();
    }
    return new Promise(finish=>{
      transition={from,to:target,start:performance.now(),duration,finish};schedule();
    });
  }
  controls.addEventListener('start',()=>{
    drag=true;lastPosition.copy(camera.position);lastZoom=camera.zoom;lastZoomAt=performance.now()-16;
    if(!wheel&&!manualGesture){manualGesture=true;onMotion?.('start')}
    schedule();
  });
  controls.addEventListener('end',()=>{drag=false;if(!wheel)cancelGesture()});
  controls.addEventListener('change',()=>{
    if(!controls.enabled)return;
    const now=performance.now(),zoomDelta=Math.log(camera.zoom/lastZoom);
    if(wheel||touchPointers.size>1){
      const dt=clamp(now-lastZoomAt,8,60)/1000;
      if(Math.abs(zoomDelta)>.00001)onMotion?.('zoom',zoomDelta/(2.2*dt),touchPointers.size>1?Math.abs(zoomDelta):undefined);
    }else if(manualGesture&&touchPointers.size<2){
      const angle=camera.position.angleTo(lastPosition),dt=clamp(now-lastZoomAt,8,60)/1000;
      if(angle>.00001)onMotion?.('rotate',angle/(7*dt));
    }
    lastPosition.copy(camera.position);lastZoom=camera.zoom;lastZoomAt=now;
    const next=sphere.setFromVector3(scratch.copy(camera.position));
    speed=clamp(speed+.65*Math.sin(pose.theta-next.theta),-.64,.64);
    pose.theta=next.theta;pose.phi=next.phi;pose.zoom=camera.zoom;
    schedule();
  });
  document.addEventListener('visibilitychange',()=>{if(document.hidden)cancelGesture(true);schedule()});
  window.addEventListener('blur',()=>cancelGesture(true));
  reduced.addEventListener('change',schedule);
  canvas.addEventListener('webglcontextlost',event=>{
    event.preventDefault();cancelGesture(true);lost=true;transition?.finish();transition=null;onLoss();
  });
  const observer=new ResizeObserver(resize);
  observer.observe(stage);resize();
  move(front,700);
  return {
    show(name){return move({...poses[name],zoom:pose.zoom},540)},
    rotate(value){auto=value;schedule()},
    reset(){auto=false;return move(front)},
    focus(){
      saved={...pose};
      resize();
      return move({theta:0,phi:Math.PI/2,zoom:1,cut:0,focus:1});
    },
    async restore(){
      await move(saved,390);
      saved=null;controls.enabled=true;schedule();
    },
    theme(name){model.theme(name);endTheme=clock+.65;schedule()},
    refresh(){model.refresh();schedule()},
    visible(value){visible=value;if(!value)cancelGesture(true);if(value)resize()},
    isAtView(name){
      const target=poses[name];
      if(!target)return false;
      const angle=Math.atan2(Math.sin(pose.theta-target.theta),Math.cos(pose.theta-target.theta));
      return Math.abs(angle)<.001&&Math.abs(pose.phi-target.phi)<.001&&Math.abs(pose.cut-target.cut)<.001&&Math.abs(pose.focus-target.focus)<.001;
    },
    isAtFront(){
      const angle=Math.atan2(Math.sin(pose.theta-front.theta),Math.cos(pose.theta-front.theta));
      return Math.abs(angle)<.001&&Math.abs(pose.phi-front.phi)<.001&&Math.abs(pose.zoom-front.zoom)<.001&&Math.abs(pose.cut-front.cut)<.001&&Math.abs(pose.focus-front.focus)<.001;
    }
  };
}
