// Sterling's node-network orb. Memory nodes in the core, tools on the middle shell,
// devices on the outer shell. setMode / lightRoute / alert drive what lights up.
// Tools and devices come from Sterling's state (state.nodes): only what is really connected is drawn.
// When that set changes, the orb is rebuilt.
import * as THREE from "three";
import {EffectComposer} from "three/addons/postprocessing/EffectComposer.js";
import {RenderPass} from "three/addons/postprocessing/RenderPass.js";
import {UnrealBloomPass} from "three/addons/postprocessing/UnrealBloomPass.js";

export function mountOrb(canvas, box, opts = {}) {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const labels = new Map();
  let cur = null, key = "", mode = "idle";
  const onFrame = (list) => {
    if (!opts.labelsEl) return;
    const w = box.clientWidth, pad = opts.labelPad || 0;
    list.forEach((n) => {
      let d = labels.get(n.label);
      if (!d) { d = document.createElement("div"); d.className = "lbl"; d.textContent = n.label; opts.labelsEl.appendChild(d); labels.set(n.label, d); }
      const show = n.front && (n.act > 0.15 || n.red);
      d.style.opacity = show ? Math.min(1, (opts.labelBase || 0.4) + n.act) : 0;
      d.style.left = (pad ? Math.max(pad, Math.min(w - pad, n.x)) : n.x) + "px";
      d.style.top = n.y + "px";
      d.classList.toggle("r", !!n.red);
    });
  };
  function build(nodes) {
    if (cur) {
      cur.dispose();
      const fresh = document.createElement("canvas");  // a new WebGL context for the new graph
      fresh.id = canvas.id; canvas.replaceWith(fresh); canvas = fresh;
    }
    labels.forEach((d) => d.remove()); labels.clear();
    cur = createOrb({THREE, canvas, width: box.clientWidth || 300, height: box.clientHeight || 300,
      EffectComposer, RenderPass, UnrealBloomPass, reduce, ...opts, onFrame, tools: nodes.tools, devices: nodes.devices});
    cur.setMode(mode);
  }
  build({tools: ["Claude"], devices: []});
  new ResizeObserver(() => { if (box.clientWidth && box.clientHeight) cur.resize(box.clientWidth, box.clientHeight); }).observe(box);
  return {
    setNodes(nodes) { const k = JSON.stringify(nodes); if (nodes && k !== key) { key = k; build(nodes); } },
    setMode(m) { mode = m; cur.setMode(m); },
    get mode() { return mode; },
    lightRoute: (labelsList, cb) => cur.lightRoute(labelsList, cb),
    alert: (label) => cur.alert(label),
  };
}

export function createOrb(o){
const {canvas}=o;
let width=o.width,height=o.height;
const TOOLS=[...new Set(["Claude",...(o.tools||[])])];
const DEVS=(o.devices||[]).filter(d=>!TOOLS.includes(d.name)).map(d=>[d.kind,d.name]);
let seed=11;const rnd=()=>(seed=(seed*16807)%2147483647)/2147483647;
const nodes=[];const MEM=96;
const fib=(i,n)=>{const y=1-(i+.5)/n*2,r=Math.sqrt(1-y*y),t=i*2.399963;return new THREE.Vector3(Math.cos(t)*r,y,Math.sin(t)*r)};
for(let i=0;i<MEM;i++)nodes.push({p:fib(i,MEM).multiplyScalar(.42+Math.pow(rnd(),.6)*.6),kind:'mem',act:0});
TOOLS.forEach((l,i)=>nodes.push({p:fib(i,TOOLS.length).applyAxisAngle(new THREE.Vector3(1,0,0),.5).multiplyScalar(1.32),kind:'tool',label:l,act:0}));
DEVS.forEach(([role,l],i)=>{if(nodes.some(n=>n.label===l))return;nodes.push({p:fib(i,DEVS.length).applyAxisAngle(new THREE.Vector3(0,0,1),.9).multiplyScalar(1.62),kind:'dev',role,label:l,act:0})});
const N=nodes.length,idx=l=>nodes.findIndex(n=>n.label===l);
const adj=nodes.map(()=>new Set()),edges=[];
const link=(a,b)=>{if(a===b||adj[a].has(b))return;adj[a].add(b);adj[b].add(a);edges.push([a,b])};
const nearest=(i,k,f)=>nodes.map((n,j)=>[j,n.p.distanceTo(nodes[i].p)]).filter(([j])=>j!==i&&f(nodes[j])).sort((a,b)=>a[1]-b[1]).slice(0,k).map(x=>x[0]);
for(let i=0;i<MEM;i++)nearest(i,3,n=>n.kind==='mem').forEach(j=>link(i,j));
nodes.forEach((n,i)=>{if(n.kind==='tool')nearest(i,4,m=>m.kind==='mem').forEach(j=>link(i,j))});
const hub=idx('Home Assistant')>=0?'Home Assistant':'Claude';
nodes.forEach((n,i)=>{if(n.kind==='dev')link(i,idx(n.role==='client'?'Claude':hub))});
[["Claude Code","Claude"],["Calendar","Reminders"],["Home Assistant","Claude"]].forEach(([a,b])=>{if(idx(a)>=0&&idx(b)>=0)link(idx(a),idx(b))});
function route(from,to){const prev=new Array(N).fill(-1),seen=new Set([from]),q=[from];
  while(q.length){const c=q.shift();if(c===to)break;for(const n of adj[c])if(!seen.has(n)){seen.add(n);prev[n]=c;q.push(n)}}
  const out=[];for(let c=to;c!==-1;c=prev[c])out.unshift(c);return out[0]===from?out:[from,to]}

const renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true});
renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,o.maxPixelRatio||1.5));renderer.setClearColor(0x000000,1);
const scene=new THREE.Scene(),cam=new THREE.PerspectiveCamera(40,width/height,.1,50);
const group=new THREE.Group();group.rotation.x=.25;scene.add(group);

const PUL=70,T=N+PUL;
const pos=new Float32Array(T*3),col=new Float32Array(T*3),siz=new Float32Array(T);
nodes.forEach((n,i)=>{pos.set([n.p.x,n.p.y,n.p.z],i*3);siz[i]=n.kind==='mem'?7:n.kind==='tool'?13:11});
const pg=new THREE.BufferGeometry();
pg.setAttribute('position',new THREE.BufferAttribute(pos,3));pg.setAttribute('aColor',new THREE.BufferAttribute(col,3));pg.setAttribute('aSize',new THREE.BufferAttribute(siz,1));
const pm=new THREE.ShaderMaterial({transparent:true,depthWrite:false,blending:THREE.AdditiveBlending,uniforms:{uPR:{value:renderer.getPixelRatio()}},
 vertexShader:'attribute vec3 aColor;attribute float aSize;uniform float uPR;varying vec3 vC;void main(){vC=aColor;vec4 mv=modelViewMatrix*vec4(position,1.);gl_PointSize=aSize*uPR*(4.5/-mv.z);gl_Position=projectionMatrix*mv;}',
 fragmentShader:'varying vec3 vC;void main(){float d=length(gl_PointCoord-.5);if(d>.5)discard;float a=smoothstep(.5,.0,d);gl_FragColor=vec4(vC*a*a*1.6,1.);}'});
group.add(new THREE.Points(pg,pm));
const lp=new Float32Array(edges.length*6),lc=new Float32Array(edges.length*6);
edges.forEach(([a,b],e)=>lp.set([nodes[a].p.x,nodes[a].p.y,nodes[a].p.z,nodes[b].p.x,nodes[b].p.y,nodes[b].p.z],e*6));
const lg=new THREE.BufferGeometry();lg.setAttribute('position',new THREE.BufferAttribute(lp,3));lg.setAttribute('color',new THREE.BufferAttribute(lc,3));
group.add(new THREE.LineSegments(lg,new THREE.LineBasicMaterial({vertexColors:true,transparent:true,blending:THREE.AdditiveBlending,depthWrite:false})));

let composer=null,bloom=null;
if(EffectComposer&&!o.noBloom){composer=new EffectComposer(renderer);composer.addPass(new RenderPass(scene,cam));
  bloom=new UnrealBloomPass(new THREE.Vector2(width,height),.85,.55,.05);composer.addPass(bloom)}

function resize(w,h){width=w;height=h;renderer.setSize(w,h,false);cam.aspect=w/h;cam.position.set(0,0,1.95/(Math.tan(cam.fov*Math.PI/360)*Math.min(1,w/h))*(o.zoom||1));cam.lookAt(0,0,0);cam.updateProjectionMatrix();if(composer){composer.setSize(w,h)}}
resize(width,height);

let mode='idle',alertT=-1,alertD=null,alertNode=-1,tw=0,spin=0;const pulses=[];
const pulse=(a,b,red,sp)=>{if(pulses.length<PUL)pulses.push({a,b,t:0,sp:sp||2.2,red})};
const firePath=(p,red)=>p.forEach((n,k)=>{if(k<p.length-1)setTimeout(()=>pulse(n,p[k+1],red),k*170)});
function lightRoute(labels,cb){const c=idx('Claude');const entry=nearest(c,8,n=>n.kind==='mem')[Math.floor(rnd()*8)];nodes[entry].act=1;
  let d=0;labels.filter(l=>idx(l)>=0).forEach(l=>{const p=route(entry,idx(l));setTimeout(()=>firePath(p),d);d+=p.length*170+120});if(cb)setTimeout(cb,d+250)}
function alert(label){alertNode=idx(label);if(alertNode<0)return;alertD=new Array(N).fill(99);alertD[alertNode]=0;const q=[alertNode];
  while(q.length){const c=q.shift();for(const n of adj[c])if(alertD[n]===99){alertD[n]=alertD[c]+1;q.push(n)}}alertT=0;
  for(const n of adj[alertNode])pulse(alertNode,n,true,1.4)}
const base={mem:.13,tool:.3,dev:.26};
const wp=new THREE.Vector3();let last=performance.now(),el=0,running=true;
function frame(now){if(!running)return;
  const dt=Math.min((now-last)/1000,.05);last=now;el+=dt;
  spin+=dt*(mode==='thinking'?.5:mode==='idle'?.07:.14);if(!o.reduce)group.rotation.y=spin;
  tw+=dt;if(tw>(mode==='thinking'?.04:.6)){tw=0;
    if(mode==='thinking'){const e=edges[Math.floor(rnd()*edges.length)];pulse(e[0],e[1],false,2.8)}
    else{const k=Math.floor(rnd()*MEM);nodes[k].act=Math.max(nodes[k].act,.28)}}
  if(alertT>=0){alertT+=dt;if(alertT>8){alertT=-1;o.onAlertEnd&&o.onAlertEnd()}}
  group.updateMatrixWorld();
  for(let i=0;i<N;i++){const n=nodes[i];n.act=Math.max(0,n.act-dt*.85);let b=base[n.kind]+n.act;
    if(mode==='listening'){wp.copy(n.p).applyMatrix4(group.matrixWorld);if(wp.z>0)b+=(.3+.3*Math.sin(el*9+wp.y*5))*wp.z/1.6}
    if(mode==='speaking')b+=.22*(.5+.5*Math.sin(el*10+i*.7))*(n.kind==='mem'?1:.4);
    let r=0;if(alertT>=0)r=Math.max(0,Math.min(1,alertT*2-alertD[i]))*Math.min(1,(8-alertT)/1.5);
    b=Math.min(b,1.3);col[i*3]=b*(1-r)+r;col[i*3+1]=b*(1-r)+r*.23;col[i*3+2]=b*(1-r)+r*.19}
  for(let e=0;e<edges.length;e++){const[a,b]=edges[e];for(let k=0;k<2;k++){const n=k?b:a;lc[e*6+k*3]=col[n*3]*.3;lc[e*6+k*3+1]=col[n*3+1]*.3;lc[e*6+k*3+2]=col[n*3+2]*.3}}
  for(let k=0;k<PUL;k++){const i=N+k,p=pulses[k];
    if(p){p.t+=dt*p.sp;const A=nodes[p.a].p,B=nodes[p.b].p,t=Math.min(p.t,1);pos[i*3]=A.x+(B.x-A.x)*t;pos[i*3+1]=A.y+(B.y-A.y)*t;pos[i*3+2]=A.z+(B.z-A.z)*t;
      col[i*3]=1;col[i*3+1]=p.red?.25:1;col[i*3+2]=p.red?.2:1;siz[i]=10}else{col[i*3]=col[i*3+1]=col[i*3+2]=0;siz[i]=0}}
  for(let k=pulses.length-1;k>=0;k--)if(pulses[k].t>=1){nodes[pulses[k].b].act=pulses[k].red?.6:1;pulses.splice(k,1)}
  pg.attributes.position.needsUpdate=pg.attributes.aColor.needsUpdate=pg.attributes.aSize.needsUpdate=true;lg.attributes.color.needsUpdate=true;
  if(composer)composer.render();else renderer.render(scene,cam);
  if(o.onFrame){const out=[];nodes.forEach((n,i)=>{if(!n.label)return;wp.copy(n.p).applyMatrix4(group.matrixWorld);const z=wp.z;wp.project(cam);
    out.push({label:n.label,x:(wp.x+1)/2*width,y:(1-wp.y)/2*height,front:z>-.2,act:n.act,red:alertT>=0&&alertD[i]<1})});o.onFrame(out)}
  requestAnimationFrame(frame)}
requestAnimationFrame(frame);
function dispose(){running=false;pg.dispose();lg.dispose();pm.dispose();if(composer&&composer.dispose)composer.dispose();renderer.dispose();renderer.forceContextLoss()}
return{dispose,setMode:m=>{mode=m},get mode(){return mode},lightRoute,alert,resize,firePathTo:l=>{if(idx(l)>=0)firePath(route(idx('Claude'),idx(l)))},stop:()=>{running=false}}
}
