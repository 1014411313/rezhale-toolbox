import * as T from 'three';

export const skins = {
  mint: ['#98ffde', '#22cfbd', '#006574'],
  blue: ['#aeeaff', '#4bafff', '#1c448c'],
  amber: ['#ffdf95', '#ffa452', '#913d22'],
  violet: ['#e0b8ff', '#8e72ee', '#352a86'],
  onyx: ['#b0fff1', '#28bdb5', '#123c50']
};
const metals={mint:'#d3e5ef',blue:'#a3bacd',amber:'#555861',violet:'#c9c2e1',onyx:'#343e4a'};
export const glass = { width:2.38, height:4.02, radius:.238 };

// 直接用截面法线，避免拉丝反射在圆角逐面跳变。
function roundedSurface(w,h,radius,profile,closed=true) {
  const steps=radius>.15?24:8, count=4*(steps+1);
  const pos=[],normals=[],indices=[];
  const x=w/2-radius,y=h/2-radius;
  for(const [inset,z,radial,nz] of profile) {
    const r=radius-inset,start=pos.length/3;
    for(let corner=0;corner<4;corner++) {
      const cx=corner===0||corner===3?x:-x,cy=corner<2?y:-y;
      for(let j=0;j<=steps;j++) {
        const a=(corner+j/steps)*Math.PI/2,dx=Math.cos(a),dy=Math.sin(a);
        pos.push(cx+r*dx,cy+r*dy,z);
        normals.push(dx*radial,dy*radial,nz);
      }
    }
    if(start)for(let i=0;i<count;i++) {
      const a=start+i,b=start+(i+1)%count;
      indices.push(a-count,b-count,a,b-count,b,a);
    }
  }
  const end=pos.length/3-count;
  for(let i=1;i<count-1;i++) {
    if(closed)indices.push(0,i+1,i);
    indices.push(end,end+i,end+i+1);
  }
  const geometry=new T.BufferGeometry();
  geometry.setAttribute('position',new T.Float32BufferAttribute(pos,3));
  geometry.setAttribute('normal',new T.Float32BufferAttribute(normals,3));
  geometry.setIndex(indices);
  return geometry;
}

function bevel(w,h,radius,depth,edge) {
  const profile=[],steps=edge>.025?8:4;
  for(const side of [-1,1])for(let i=0;i<=steps;i++) {
    const a=(side<0?i/steps-1:i/steps)*Math.PI/2;
    profile.push([edge*(1-Math.cos(a)),side*(depth/2-edge)+edge*Math.sin(a),Math.cos(a),Math.sin(a)]);
  }
  return roundedSurface(w,h,radius,profile);
}

function lens() {
  const profile=[];
  for(let i=0;i<=16;i++) {
    const a=i*Math.PI/32,s=Math.sin(a),c=Math.cos(a);
    const n=Math.hypot(.135*c,.226*s);
    profile.push([.226*(1-c),.135*s,.135*c/n,.226*s/n]);
  }
  return roundedSurface(glass.width,glass.height,glass.radius,profile,false);
}

// 视角相关的细拉丝反射，不依赖环境贴图。
function alloy(color) {
  return new T.ShaderMaterial({
    transparent:true,
    uniforms:{ tint:{value:new T.Color(color)}, alpha:{value:1} },
    vertexShader:`varying vec3 n, p;
      void main(){ n=normalMatrix*normal; p=position; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
    fragmentShader:`varying vec3 n,p;
      uniform vec3 tint;
      uniform float alpha;
      void main(){
        vec3 N=normalize(n);
        vec3 R=reflect(vec3(0.,0.,-1.),N);
        float band=R.y*.82+R.x*.58+p.x*.19+p.y*.08;
        float blur=fwidth(band);
        float a=.5+.5*sin(6.*band+1.)*(1.-smoothstep(.08,.46,blur));
        float line=pow(max(0.,cos(8.*band)),8.)*(1.-smoothstep(.04,.28,blur));
        float rim=pow(1.-min(abs(N.z),1.),3.);
        float grain=(p.y+p.z*.13)*390.;
        float brushed=.021*sin(grain)*(1.-smoothstep(1.4,3.2,fwidth(grain)));
        vec3 col=tint*(.29+.66*a+.21*N.y+brushed)+(.68*line+.26*rim)*sqrt(tint);
        gl_FragColor=vec4(max(col,vec3(0.)),alpha);
        #include <colorspace_fragment>
      }`
  });
}

// 纹理固定在极片的局部坐标上，侧转时按像素覆盖率淡出细纹。
function coating(tint,halfWidth,halfHeight,pattern) {
  return new T.ShaderMaterial({
    transparent:true,
    uniforms:{tint:{value:tint},bounds:{value:[halfWidth,halfHeight]},pattern:{value:pattern}},
    vertexShader:`varying vec3 n,p;
      void main(){ n=normalMatrix*normal; p=position; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
    fragmentShader:`varying vec3 n,p;
      uniform vec3 tint;
      uniform vec2 bounds;
      uniform int pattern;
      void main(){
        vec3 N=normalize(n);
        vec2 q=abs(p.xy)-bounds+.16;
        float edge=.16-length(max(q,0.))-min(max(q.x,q.y),0.);
        float aa=max(.002,.6*fwidth(edge));
        float inset=smoothstep(.065-aa,.065+aa,edge);
        float seam=1.-smoothstep(.006,.006+aa,abs(edge-.049));
        float sweep=p.x-.37*p.y+N.x*.95;
        float sheen=exp(-3.*sweep*sweep);
        vec3 col=tint*(.56+.17*N.z+.10*p.y+.38*sheen);
        col+=sqrt(tint)*(.12*sheen+.26*max(N.y,0.));
        if(pattern==1){
          float row=p.y/.154;
          float groove=fract(row+.5)-.5;
          float fade=1.-smoothstep(.12,.46,fwidth(row));
          float bevel=smoothstep(-.16,-.04,groove)-smoothstep(-.04,.1,groove);
          col+=inset*fade*(.18*sqrt(tint)*bevel-.55*col*exp(-84.*pow(abs(groove-.09),2.)));
        }else if(pattern==2){
          vec2 grid=p.xy/vec2(.082,.071);
          float fade=1.-smoothstep(.22,.55,length(fwidth(grid)));
          grid.x+=.5*mod(floor(grid.y),2.);
          vec2 dotUV=fract(grid)-.5;
          float pore=1.-smoothstep(.12,.25,length(dotUV));
          float lip=1.-smoothstep(.12,.28,length(dotUV+vec2(0.,.10)));
          col+=inset*fade*(.22*lip*sqrt(tint)-.62*pore*col);
        }else if(pattern==3){
          float rib=52.*p.x;
          float fade=1.-smoothstep(.85,2.8,fwidth(rib));
          col+=inset*fade*(.16*sin(rib)+.11*cos(2.*rib))*col;
        }
        col*=.74+.26*inset;
        col+=sqrt(tint)*(.42*seam+.25*exp(-240.*abs(edge-.071)));
        gl_FragColor=vec4(max(col,vec3(0.)),1.);
        #include <colorspace_fragment>
      }`
  });
}

function liquid(state) {
  return new T.ShaderMaterial({
    transparent:true, depthWrite:false,
    uniforms:{ time:{value:0}, level:{value:0}, angle:{value:0}, slant:{value:0}, charging:{value:0}, alpha:{value:1},
      topTint:{value:new T.Color()}, middle:{value:new T.Color()}, deep:{value:new T.Color()} },
    vertexShader:`varying vec2 v;
      void main(){ v=uv; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
    fragmentShader:`varying vec2 v;
      uniform vec3 topTint, middle, deep;
      uniform float time,level,angle,slant,charging,alpha;
      float bump(float x){return exp(-x*x);}
      void main(){
        vec2 p=(v-.5)*vec2(2.38,4.02);
        vec2 q=abs(p)-vec2(.952,1.772);
        float edge=.238-length(max(q,0.))-min(max(q.x,q.y),0.);
        float coverage=smoothstep(-.5,.5,edge/max(fwidth(edge),.0001));
        float x=v.x, y=v.y, t=time;
        float base=level+.010*sin(x*6.28+1.7*t)+.005*cos(11.*x-1.1*t)+.016*pow(abs(2.*x-1.),6.)+slant*(x-.5);
        float front=base-.009+.006*cos(5.*x-1.5*t);
        float rear=level+.019+.009*cos(x*6.28-1.4*t)+slant*(x-.5)*.72;
        float z=clamp(y/max(front,.01),0.,1.);
        vec3 air=mix(vec3(.76,.89,.93),vec3(.98,1.,1.),smoothstep(.32,1.,y));
        air+=.025*cos(p.x*3.);
        vec3 fluid=mix(deep,middle,smoothstep(.02,.88,z));
        fluid=mix(fluid,topTint,smoothstep(.72,1.,z));
        float ribbon=sin(4.5*x+5.*y+.8*t)+.35*sin(10.*x-7.*y-.7*t);
        fluid+=topTint*(.035+.046*ribbon+.095*bump((z-.8)*14.+ribbon));
        fluid+=topTint*.22*bump((y-.02)*40.);
        vec3 col=mix(air,mix(topTint,middle,.17),1.-smoothstep(rear-.003,rear+.003,y));
        col=mix(col,fluid,1.-smoothstep(front-.002,front+.002,y));
        col+=vec3(.49)*bump((y-front)*370.)+vec3(.27)*bump((y-rear)*530.);
        if(y<front){
          vec2 uv=vec2(x*13.,y*22.-t*mix(.28,1.75,charging));
          vec2 id=floor(uv);
          float seed=fract(sin(dot(id,vec2(27.1,71.7)))*473.7);
          vec2 dotUV=fract(uv)-.5+vec2(.26*sin(t+id.y*3.),seed*.4-.2);
          float d=length(dotUV);
          col+=topTint*mix(.20,.58,charging)*smoothstep(.48,1.,seed)*bump((d-.09*seed)*29.)*smoothstep(.01,.1,front-y);
          float flow=pow(max(0.,sin(y*39.-t*5.+x*8.)),18.);
          col+=topTint*flow*.16*charging;
        }
        col*=.48+.52*smoothstep(0.,.19,edge);
        col+=vec3(.50)*bump((edge-.031)*90.)+topTint*.14*bump((edge-.104)*36.);
        float streak=x-.45*y+.36*angle;
        col+=vec3(.095)*bump((streak+.24)*17.);
        gl_FragColor=vec4(max(col,vec3(0.)),alpha*coverage);
        #include <colorspace_fragment>
      }`
  });
}

function sheen() {
  return new T.ShaderMaterial({
    transparent:true,depthWrite:false,
    uniforms:{alpha:{value:1}},
    vertexShader:`varying vec3 n,p;
      void main(){n=normalMatrix*normal;p=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
    fragmentShader:`varying vec3 n,p;
      uniform float alpha;
      float bump(float x){return exp(-x*x);}
      void main(){
        vec3 N=normalize(n),R=reflect(vec3(0.,0.,-1.),N);
        float rim=pow(1.-clamp(N.z,0.,1.),2.2);
        float bevel=1.-smoothstep(.045,.135,p.z);
        float sweep=R.x+.19*R.y+.24*p.x-.095*p.y;
        float soft=bump((sweep+.50)*6.5)+.36*bump((sweep-.68)*10.);
        float sharp=bump((sweep+.67)*27.)+.7*bump((R.y-.85+.1*p.x)*17.);
        float glint=clamp(soft*.31+sharp*.62+rim*.82,0.,1.);
        vec3 col=mix(vec3(.055,.26,.34),vec3(.96,1.,1.),smoothstep(0.,.44,glint));
        gl_FragColor=vec4(col,alpha*min(.94,.26*bevel+glint));
        #include <colorspace_fragment>
      }`
  });
}

// 背面磨砂玻璃：微颗粒、拉丝、内部云纹、彩色薄边与视角扫光。
function frostedBack(skin) {
  return new T.ShaderMaterial({
    transparent:true,
    uniforms:{ tint:{value:new T.Color(skins[skin][0])}, accent:{value:new T.Color(skins[skin][1])},
      time:{value:0}, angle:{value:0}, alpha:{value:1} },
    vertexShader:`varying vec3 n,p;
      void main(){ n=normalMatrix*normal; p=position; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
    fragmentShader:`varying vec3 n,p;
      uniform vec3 tint, accent;
      uniform float time, angle, alpha;
      float grain(vec2 q){ return fract(sin(dot(q,vec2(127.1,311.7)))*43758.5453); }
      void main(){
        vec3 N=normalize(n);
        vec2 uv=abs(p.xy)/vec2(1.205,2.025);
        float edge=max(uv.x,uv.y);
        float rim=smoothstep(.78,1.,edge);
        float cushion=1.-smoothstep(.82,.995,edge);
        vec2 g=p.xy*vec2(148.,124.);
        float aa=1.-smoothstep(.25,1.15,length(fwidth(g)));
        float frost=(grain(floor(g))-.5)*.075*aa;
        float brushed=.032*sin(p.y*224.+p.x*38.+time*.12)*(1.-smoothstep(.38,1.3,fwidth(p.y*224.)));
        float cloud=.5+.5*sin(p.x*3.7+sin(p.y*2.3+.35*sin(time*.16))*.8)*cos(p.y*2.6-p.x*.55);
        vec3 base=mix(tint,vec3(.98,1.,.995),.58);
        vec3 col=base*(.76+.12*cloud+.08*N.y+.07*N.x);
        col+=frost+brushed;
        float sweep=sin((p.x*.58+p.y*.24-N.x*.45)*3.8+angle*1.2+time*.05);
        float glint=smoothstep(.72,1.,sweep);
        col+=glint*(.10+.08*max(N.z,0.))*vec3(.88,1.,.97)+accent*glint*.08;
        col+=rim*(accent*.18+vec3(.12));
        col*=.90+.10*cushion;
        float innerEdge=smoothstep(.88,.998,edge);
        col+=innerEdge*(.11+.08*sin((p.x+p.y)*5.+angle*2.));
        gl_FragColor=vec4(max(col,vec3(0.)),alpha);
        #include <colorspace_fragment>
      }`
  });
}

function lettering(group, z) {
  const sheet=document.createElement('canvas');
  sheet.width=1071; sheet.height=1809;
  const g=sheet.getContext('2d');
  g.scale(1.5,1.5);
  const texture=new T.CanvasTexture(sheet);
  texture.colorSpace=T.SRGBColorSpace;
  texture.anisotropy=4;
  texture.minFilter=T.LinearMipmapNearestFilter;
  const face=new T.Mesh(new T.PlaneGeometry(glass.width,glass.height),new T.MeshBasicMaterial({map:texture,transparent:true,depthWrite:false}));
  face.position.z=z;
  face.renderOrder=3;
  group.add(face);
  function text(value,x,y,size,color,weight=550,align='center') {
    g.fillStyle=color; g.textAlign=align; g.textBaseline='middle';
    g.font=`${weight} ${size}px MiSans,Arial,system-ui,sans-serif`;
    g.fillText(value,x,y);
  }
  return {g,text,texture,face};
}

const measure=(value,unit)=>value==null?'—':`${value}${unit}`;
function drawFront({g,text,texture},s) {
  g.clearRect(0,0,714,1206);
  const ink='#073841';
  for(let i=0;i<=36;i++) {
    const len=i%6===0?33:i%3===0?22:12;
    g.fillStyle=i<14?'#294a60b8':'#f5ffffcf';
    for(const side of [0,1]) g.fillRect(side?665-len:49,100+i*27.9,len,i%6===0?5:3);
  }
  g.fillStyle=s.charging?'#007f72':'#496878';
  g.fill(new Path2D('M275 86 L239 139 L265 139 L258 173 L297 119 L270 119 Z'));
  text(s.statusLabel??'—',388,132,50,s.charging?'#004c45':'#284252',700);
  const number=String(s.percent??'—');
  text(number,number.length>2?324:316,310,number.length>2?194:245,'#082b3e',750);
  text('%',number.length>2?550:515,351,80,ink,700);
  text('电池温度',357,630,50,'#032535',650);
  text(measure(s.temperature,' °C'),357,730,94,'#032535',700);
  g.fillStyle='#fff9'; g.fillRect(237,823,240,3);
  g.save();
  g.shadowColor='#062f48a8';g.shadowBlur=4;g.shadowOffsetY=2;
  text('实时功率',357,899,50,'white',650);
  text(measure(s.watts,' W'),357,995,88,'white',700);
  text(s.bypass==null?'旁路 —':s.bypass?'旁路已开启':'旁路未开启',357,1120,47,'white',650);
  g.restore();
  texture.needsUpdate=true;
}

function drawBack({g,text,texture},s,color) {
  g.clearRect(0,0,714,1206);
  const ink='#123244';
  text('电池健康度',357,112,50,ink,650);
  text(measure(s.health,'%'),357,235,136,color,700);
  const rows=[['实时容量',measure(s.remaining,' mAh')],['充满容量',measure(s.full,' mAh')],
    ['伪装次数',s.fake===false?'未开启':measure(s.fake,' 次')],['循环次数',measure(s.cycles,' 次')],
    ['电压',measure(s.voltage,' V')],['电流',measure(s.current,' A')]];
  rows.forEach(([label,value],i)=>{
    const y=416+i*119;
    g.fillStyle='#3a708e36';g.fillRect(55,y-60,604,3);
    text(label,60,y,47,'#233e50',600,'left');text(value,654,y,49,ink,700,'right');
  });
  for(let i=0;i<63;i++) {
    g.fillStyle='#264855ac';g.fillRect(106+8*i,1110,2+(i*13%5),35);
  }
  texture.needsUpdate=true;
}

export function makeCell(scene,state,initialSkin) {
  const body=new T.Group(),lid=new T.Group(),back=new T.Group(),core=new T.Group();
  scene.add(body); body.add(lid,back,core);back.rotation.y=Math.PI;
  const silver=alloy('#d3e5ef'),dark=alloy('#557181'),copper=alloy('#ffaf66');
  const white=new T.MeshBasicMaterial({color:'#f6fdff',transparent:true}), graphite=new T.MeshBasicMaterial({color:'#264655',transparent:true});
  const accent=new T.MeshBasicMaterial({transparent:true});
  const shell=alloy(metals[initialSkin]);
  const trim=alloy(skins[initialSkin]?.[1]||'#22cfbd');
  const backGlass=frostedBack(skins[initialSkin]?initialSkin:'mint');
  function part(parent,geometry,material,x,y,z) {
    const mesh=new T.Mesh(geometry,material);mesh.position.set(x,y,z);parent.add(mesh);return mesh;
  }
  function plate(parent,w,h,r,d,material,z,edge=.012) {
    return part(parent,bevel(w,h,r,d,edge),material,0,0,z);
  }
  const bar=(parent,w,h,d,material,x,y,z)=>part(parent,new T.BoxGeometry(w,h,d),material,x,y,z);
  plate(body,2.66,4.32,.364,.44,shell,-.035,.085);
  plate(body,2.67,4.33,.364,.053,dark,-.078,.012);
  plate(body,2.68,4.34,.37,.019,accent,-.07,.005);
  const lining=coating(graphite.color,1.205,2.025,0);
  let lidFace;
  for(const face of [lid,back]) {
    plate(face,2.63,4.29,.35,.094,shell,.226,.04);
    plate(face,2.54,4.18,.302,.040,white,.261,.012);
    plate(face,2.51,4.15,.286,.032,dark,.279);
    plate(face,2.45,4.09,.26,.023,silver,.297,.009);
    if(face===back)plate(face,2.435,4.075,.253,.020,trim,.303,.008);
    const panel=plate(face,2.41,4.05,.251,.016,face===back?backGlass:graphite,.309,.005);
    if(face===lid)lidFace=panel;
  }
  for(const side of [-1,1]) {
    const x=side*.686;
    const contact=side===1?copper:silver;
    for(const [radius,h,y,material] of [[.288,.067,2.175,graphite],[.253,.05,2.228,contact],[.204,.119,2.307,contact],[.215,.037,2.375,contact]]) {
      const terminal=part(body,new T.CylinderGeometry(radius*.96,radius,h,56),material,x,y,0);
      terminal.scale.z=.77;
    }
    bar(body,.135,.019,.008,graphite,x,2.300,.16);
    if(side>0) bar(body,.019,.091,.009,graphite,x,2.300,.16);
    for(const y of [-1.64,1.64]) {
      part(body,new T.CylinderGeometry(.075,.075,.042,24),dark,side*1.329,y,0).rotation.z=Math.PI/2;
      bar(body,.012,.019,.089,white,side*1.352,y,0);
    }
    for(let i=-4;i<=4;i++) bar(body,.017,.021,.205,dark,side*1.334,i*.080,.033);
  }
  const fluid=liquid(state);
  const reservoir=part(lid,new T.PlaneGeometry(glass.width,glass.height),fluid,0,0,.320);
  const glassSheen=sheen(), backSheen=sheen();
  const lensGeo=lens();
  const reflection=part(lid,lensGeo,glassSheen,0,0,.319);
  reflection.renderOrder=2;
  const backReflection=part(back,lensGeo,backSheen,0,0,.326);
  backReflection.renderOrder=2;
  const focusBase=part(lid,roundedSurface(glass.width,glass.height,glass.radius,[[0,0,0,1]],false),new T.MeshBasicMaterial({color:'#e5f1f2',transparent:true,opacity:0,depthWrite:false}),0,0,.321);
  const frontPrint=lettering(lid,.325), backPrint=lettering(back,.323);
  drawFront(frontPrint,state);

  const layers=[new T.Group(),new T.Group(),new T.Group(),new T.Group()];
  const [foil,separator,electrode,pack]=layers;
  core.add(...layers);
  plate(foil,2.28,3.88,.21,.066,copper,0,.022);
  plate(foil,2.12,3.70,.164,.014,coating(graphite.color,1.06,1.85,1),.035,.005);
  plate(separator,2.30,3.94,.22,.058,alloy('#f6fdff'),0,.018);
  plate(separator,2.22,3.86,.19,.024,coating(accent.color,1.11,1.93,2),.025,.01);
  plate(electrode,2.20,3.84,.20,.076,silver,0,.03);
  plate(electrode,2.10,3.74,.17,.022,coating(new T.Color('#56788c'),1.05,1.87,3),.038,.009);
  plate(pack,2.06,3.66,.22,.28,alloy('#264655'),0,.074);
  plate(pack,1.94,3.54,.17,.086,copper,.131,.036);
  plate(pack,1.82,3.42,.145,.052,dark,.166,.021);
  const winding=bevel(1.67,.117,.057,.094,.032);
  for(let i=0;i<18;i++) {
    const y=(i-8.5)*.155;
    part(pack,winding,i%2?copper:silver,0,y,.222);
  }
  const strap=alloy('#264655'),inlay=alloy(accent.color);
  for(const sign of [-1,1]) {
    const metal=sign>0?copper:silver;
    const tab=plate(sign>0?foil:electrode,.36,.32,.044,.05,metal,0,.012);
    tab.position.set(sign*.67,2.025,0);
    plate(pack,.155,3.04,.065,.06,strap,.285,.022).position.x=sign*.61;
    plate(pack,.066,3.00,.032,.026,inlay,.318,.01).position.x=sign*.61;
    plate(pack,1.71,.218,.078,.11,metal,.212,.036).position.y=sign*1.545;
    for(const x of [-.61,.61]) {
      part(pack,new T.CylinderGeometry(.058,.058,.024,32),graphite,x,sign*1.545,.27).rotation.x=Math.PI/2;
      bar(pack,.068,.013,.01,silver,x,sign*1.545,.283);
    }
  }
  let target=skins[initialSkin]?initialSkin:'mint';
  let slant=0,velocity=0;
  const targetColors=skins[target].map(c=>new T.Color(c));
  const targetMetal=new T.Color(metals[target]);
  function theme(name) {
    if(!skins[name])return;
    target=name;targetMetal.set(metals[name]);
    skins[name].forEach((c,i)=>targetColors[i].set(c));
  }
  theme(target);
  fluid.uniforms.topTint.value.copy(targetColors[0]);
  fluid.uniforms.middle.value.copy(targetColors[1]);
  fluid.uniforms.deep.value.copy(targetColors[2]);
  drawBack(backPrint,state,skins[target][2]);
  let backColor=skins[target][2];
  function frame(time,angle,cut,focus,fill=1,tilt=0,dt=1/60) {
    const blend=dt===1?1:1-Math.exp(-Math.max(0,dt)*8.5);
    fluid.uniforms.topTint.value.lerp(targetColors[0],blend);
    fluid.uniforms.middle.value.lerp(targetColors[1],blend);
    fluid.uniforms.deep.value.lerp(targetColors[2],blend);
    accent.color.copy(fluid.uniforms.middle.value);
    inlay.uniforms.tint.value.copy(accent.color);
    shell.uniforms.tint.value.lerp(targetMetal,blend);
    trim.uniforms.tint.value.lerp(targetColors[1],blend);
    backGlass.uniforms.tint.value.lerp(targetColors[0],blend);
    backGlass.uniforms.accent.value.lerp(targetColors[1],blend);
    backGlass.uniforms.time.value=time;
    backGlass.uniforms.angle.value=Math.sin(angle);
    const nextBack=skins[target][2];
    if(nextBack!==backColor){backColor=nextBack;drawBack(backPrint,state,backColor);}
    fluid.uniforms.time.value=time;
    fluid.uniforms.angle.value=Math.sin(angle);
    fluid.uniforms.level.value=T.MathUtils.clamp(fill,0,1)*T.MathUtils.clamp((state.percent??0)/100,0,1);
    fluid.uniforms.charging.value=T.MathUtils.damp(fluid.uniforms.charging.value,state.charging?1:0,7,dt===1?1000:dt);
    const desired=T.MathUtils.clamp(tilt,-.08,.08)*2.4;
    if(dt===1){slant=desired;velocity=0;}else{
      velocity+=(desired-slant)*Math.min(dt,.05)*72;
      velocity*=Math.exp(-Math.min(dt,.05)*8.5);
      slant+=velocity*Math.min(dt,.05);
    }
    fluid.uniforms.slant.value=slant;
    const faceAlpha=1-T.MathUtils.smoothstep(cut,0,.24);
    fluid.uniforms.alpha.value=faceAlpha;
    glassSheen.uniforms.alpha.value=faceAlpha;
    const backGloss=(1-T.MathUtils.smoothstep(focus,0,1))*.86;
    backSheen.uniforms.alpha.value=backGloss;
    backReflection.visible=backGloss>.002;
    focusBase.material.opacity=T.MathUtils.smoothstep(focus,0,1)*.94*faceAlpha;
    frontPrint.face.material.opacity=(1-T.MathUtils.smoothstep(focus,0,1))*faceAlpha;
    backPrint.face.material.opacity=1;
    reservoir.visible=focusBase.visible=reflection.visible=faceAlpha>.002;
    frontPrint.face.visible=frontPrint.face.material.opacity>.002;
    core.visible=cut>.01;
    lidFace.material=core.visible?lining:graphite;
    if(core.visible)layers.forEach((layer,i)=>{
      const t=T.MathUtils.smoothstep(cut,.04+(3-i)*.07,1-i*.055);
      layer.position.z=-.08+(.70+i*.46)*t;
    });
    body.position.z=-cut*.99;
  }
  function refresh(){drawFront(frontPrint,state);drawBack(backPrint,state,backColor);}
  frame(0,0,0,0,0,0,1);
  return {body,frame,theme,refresh};
}
