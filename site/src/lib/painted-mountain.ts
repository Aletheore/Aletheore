// A painted sea and mountain, drawn live with WebGL 2. Pass 1 walks a ray per pixel over a height map; pass 2 turns the result into
// brush strokes. Loaded only when a scene is about to be seen, so none of this is in the first download of a page.
import { clamp, onFrame } from "@/lib/motion";

export type SceneState = {
  /** How far the mountain has risen out of the sea, 0 to 1. */ up: number;
  /** Night to sunrise, 0 to 1. */ dawn: number;
  /** Pale daylight, used on the CLI band. */ day: number;
  /** Where the summit stands, left to right, in world units. */ peak: number;
  /** How far the face has been quarried into marble steps, from the summit down, 0 to 1. */ cut: number;
  pan: number;
  /** Camera tilt. Higher values push the mountain down the frame. */ pitch: number;
};
export type Scene = {
  state: SceneState;
  canvas: HTMLCanvasElement;
  /** World position to a fraction of the canvas, 0 to 1 from the top left. */ project: (x: number, z: number) => [number, number];
  stop: () => void;
};

const N = 256;
const FOCAL = 1.6;
const EYE = 0.92;
/** Shared by the shader and the route on the CLI band, so the route sits on the painted ground. */
const NOISE = new Float32Array(N * N);
let seed = 20261;
for (let i = 0; i < NOISE.length; i++) {
  seed = (seed * 1664525 + 1013904223) >>> 0;
  NOISE[i] = seed / 4294967296;
}
const mix = (a: number, b: number, t: number) => a + (b - a) * t;
export const smooth = (a: number, b: number, v: number) => { const x = clamp((v - a) / (b - a)); return x * x * (3 - 2 * x); };
const wrap = (v: number) => ((v % N) + N) % N;
const at = (a: number, b: number) => NOISE[wrap(b) * N + wrap(a)];
function noise(x: number, y: number) {
  const i = Math.floor(x), j = Math.floor(y);
  const f = smooth(0, 1, x - i), g = smooth(0, 1, y - j);
  return mix(mix(at(i, j), at(i + 1, j), f), mix(at(i, j + 1), at(i + 1, j + 1), f), g);
}

/** Height of the ground before any stone is cut. Must stay the same formula as gr() in the shader below. */
export function groundHeight(x: number, z: number, up: number, peak: number) {
  let px = (x - peak - 2.2) * 0.2 + 31.7, py = z * 0.2 + 12.3, a = 0.5, s = 0, w = 1;
  for (let i = 0; i < 5; i++) {
    let n = 1 - Math.abs(2 * noise(px, py) - 1);
    n *= n;
    s += a * n * w;
    w = Math.min(1, n * 1.7);
    [px, py] = [(px * 0.8 - py * 0.6) * 2.03, (px * 0.6 + py * 0.8) * 2.03];
    a *= 0.5;
  }
  const r = Math.hypot(x - peak, (z - 14) * 0.8);
  const range = s * (1.7 + 1.9 * Math.exp(-((x - peak) ** 2) / 14 - ((z - 14) ** 2) / 22));
  const summit = 4.1 * Math.exp(-r / 2.5) * (0.72 + 0.42 * s);
  return (range + summit) * smooth(5.5, 12, z + noise(x * 0.6, 3) * 1.6) * up - 0.16;
}

type Point = [number, number];
/** A path of world positions on the visible face, from the shore to just under the summit. */
export function routeToSummit(state: SceneState, aspect: number, steps = 60): Point[] {
  const { peak, pitch } = state;
  const h = (x: number, z: number) => groundHeight(x, z, 1, peak);
  const skyline = (x: number) => {
    let top = -9;
    for (let z = 6; z < 24; z += 0.15) top = Math.max(top, ((h((x * z) / FOCAL, z) - EYE) / z) * FOCAL);
    return top - pitch;
  };
  let summitX = 0, summitY = -9;
  for (let x = -aspect * 0.36; x < aspect * 0.42; x += 0.012) {
    const y = skyline(x);
    if (y > summitY) { summitY = y; summitX = x; }
  }
  const run = Math.min(0.5, (summitX + aspect / 2) * 0.62);
  return Array.from({ length: steps + 1 }, (_, i): Point => {
    const t = i / steps;
    const x = summitX - run * (1 - t) + Math.sin(t * 12.5) * 0.045 * (1 - t);
    const y = Math.min(mix(-pitch - 0.05, summitY - 0.012, t ** 1.15), skyline(x) - 0.014);
    let z = 4;
    while (z < 26 && h((x * z) / FOCAL, z) < EYE + ((y + pitch) * z) / FOCAL) z += 0.03;
    return [(x * z) / FOCAL, z];
  });
}

const NOISE_GLSL = `uniform sampler2D nz;float vn(vec2 p){ivec2 i=ivec2(floor(p));vec2 f=fract(p);f=f*f*(3.-2.*f);
#define T(a,b) texelFetch(nz,(i+ivec2(a,b))&255,0).r
return mix(mix(T(0,0),T(1,0),f.x),mix(T(0,1),T(1,1),f.x),f.y);}`;
const VERTEX = `#version 300 es
void main(){gl_Position=vec4(vec2((gl_VertexID<<1)&2,gl_VertexID&2)*2.-1.,0,1);}`;
const LANDSCAPE = `#version 300 es
precision highp float;precision highp int;out vec4 o;uniform vec2 res;uniform float time,up,dawn,day,peak,pan,pitch,cut;${NOISE_GLSL}
float gr(vec2 q,int oc){vec2 p=(q-vec2(peak+2.2,0.))*.2+vec2(31.7,12.3);float a=.5,s=0.,w=1.;for(int i=0;i<oc;i++){float n=1.-abs(2.*vn(p)-1.);n*=n;s+=a*n*w;w=min(1.,n*1.7);p=mat2(.8,.6,-.6,.8)*p*2.03;a*=.5;}
vec2 e=q-vec2(peak,14.);float R=length(e*vec2(1.,.8));return (s*(1.7+1.9*exp(-e.x*e.x/14.-e.y*e.y/22.))+4.1*exp(-R/2.5)*(.72+.42*s))*smoothstep(5.5,12.,q.y+vn(vec2(q.x*.6,3.))*1.6)*up-.16;}
#define STEP .52
float cutAt(vec2 q,float g){return cut<.001?0.:(1.-smoothstep(3.6,5.2,length((q-vec2(peak-.4,11.6))*vec2(.8,1.))))*smoothstep(0.,.35,g-mix(6.5,.35,cut));}
float hm(vec2 q,int oc){float g=gr(q,oc),k=cutAt(q,g);if(k<.001)return g;float w=.14*vn(q*.6),b=min(gr(q,min(oc,4)),5.5)/STEP+w,f=fract(b);
return mix(g,(floor(b)+smoothstep(.88,.98,f)-w)*STEP-.1,k);}
vec3 sun(){return normalize(vec3(-.8,mix(.27,.62,day),-.42));}
vec3 sky(vec3 d){float y=max(d.y,0.);
vec3 night=mix(vec3(.13,.31,.36),vec3(.015,.075,.105),smoothstep(0.,.55,y));
vec3 dw=mix(vec3(.98,.70,.50),vec3(.80,.47,.42),smoothstep(0.,.13,y));dw=mix(dw,vec3(.23,.38,.44),smoothstep(.08,.36,y));dw=mix(dw,vec3(.04,.16,.21),smoothstep(.32,.7,y));
vec3 dy=mix(vec3(.97,.96,.94),vec3(.86,.89,.88),smoothstep(0.,.6,y));
vec3 c=mix(mix(night,dw,dawn),dy,day);
float cl=vn(vec2(d.x*3.+time*.012,y*13.)*1.6)*.6+vn(vec2(d.x*8.-time*.02,y*30.))*.4;
c=mix(c,mix(vec3(.19,.36,.41),vec3(1.,.66,.47),dawn)*(1.-day)+day*vec3(1.),smoothstep(.52,.8,cl)*.5*smoothstep(.02,.12,y)*(1.-smoothstep(.22,.62,y)));
float st=step(.9965,vn(floor(d.xy*210.)))*(1.-dawn)*(1.-day)*smoothstep(.12,.4,y);return c+st*.6;}
vec3 land(vec3 p,vec3 rd,float t){float e=.012+.0035*t;float h=hm(p.xz,8);vec3 n=normalize(vec3(h-hm(p.xz+vec2(e,0),8),e,h-hm(p.xz+vec2(0,e),8)));
vec3 L=sun();float df=max(dot(n,L),0.);float sh=1.;for(int i=1;i<7;i++){vec3 q=p+L*float(i)*.42;sh=min(sh,smoothstep(-.35,.12,q.y-hm(q.xz,4)));}df*=sh;
float sn=smoothstep(.45,.72,n.y+.24*(vn(p.xz*5.)-.5)+.09*(p.y-1.6))*smoothstep(.35,1.3,p.y+vn(p.xz*2.)*.6);
vec3 rock=mix(vec3(.06,.155,.185),vec3(.17,.25,.27),vn(p.xz*7.+p.y*4.));rock=mix(rock,vec3(.35,.42,.44),day);
vec3 alb=mix(rock,vec3(.80,.89,.90),sn);
float mk=cutAt(p.xz,gr(p.xz,6)+.05);alb=mix(alb,mix(vec3(.80,.82,.80),vec3(.99,.97,.93),vn(p.xz*vec2(2.,5.)+p.y*6.)),mk*.94);
vec3 key=mix(mix(vec3(.38,.60,.64),vec3(1.7,.88,.56),dawn),vec3(.95,.92,.87),day);
vec3 amb=mix(mix(vec3(.15,.27,.32),vec3(.24,.38,.50),dawn),vec3(.52,.57,.60),day);
vec3 lit=alb*(key*df*1.25+amb*(.65+.35*n.y));if(mk<.01)return lit;
// Cut stone: each step is bright at its lip and dark at its foot, with joints between the blocks and a shaded side away from the sun.
float v=(p.y+.1)/STEP+.14*vn(p.xz*.6),u=fract(v),row=floor(v),bx=(p.x+p.z*.35)/.62+.5*mod(row,2.)+.3*vn(vec2(row*3.7,1.));
float joint=smoothstep(.0,.05,abs(fract(bx)-.5))*.45+.55,tone=.86+.22*vn(vec2(floor(bx+.5)*5.3,row*7.1));
float foot=smoothstep(.0,.62,u),lip=smoothstep(.80,.93,u),side=smoothstep(-.35,.55,dot(normalize(n.xz+1e-4),normalize(L.xz)));
vec3 warm=mix(key,vec3(dot(key,vec3(.4,.4,.2))),.62),cool=mix(amb,vec3(.40,.50,.60),dawn*.6);
vec3 stone=mix(cool*.62,warm*.80+cool*.34,(.12+.88*foot)*mix(.42,1.,side))*alb*tone*joint+mix(key,warm,.4)*.26*lip*mix(.5,1.,side);
return mix(lit,stone,mk);}
vec3 haze(vec3 d){return mix(mix(vec3(.11,.27,.32),vec3(.70,.52,.47),dawn*(1.-smoothstep(-.9,.5,d.x))*.85+dawn*.1),vec3(.93,.93,.91),day);}
float march(vec3 ro,vec3 rd,int st,float t){for(int i=0;i<st;i++){vec3 p=ro+rd*t;if(p.y>7.5&&rd.y>0.)return -1.;float d=p.y-hm(p.xz,6);if(d<.0025*t)return t;t+=max(.02,d*.42);if(t>38.)return -1.;}return t;}
vec3 fogged(vec3 c,vec3 p,vec3 rd,float t){vec3 hz=haze(rd);c=mix(c,hz,1.-exp(-pow(t*.036,2.)));
float m=vn(vec2(p.x*.5+time*.055,p.z*.35-time*.02))*.65+vn(vec2(p.x*1.4-time*.05,p.y*3.))*.35;
return mix(c,mix(hz*1.22,vec3(1.),day*.6),clamp(smoothstep(.28,.75,m)*exp(-max(p.y,0.)*1.45)*smoothstep(5.,11.,t),0.,.88));}
void main(){vec2 uv=(gl_FragCoord.xy-.5*res)/res.y;vec3 ro=vec3(pan,.92,0.),rd=normalize(vec3(uv.x,uv.y+pitch,${FOCAL}));
vec3 c;float ts=rd.y<0.?-ro.y/rd.y:1e5,t=march(ro,rd,120,3.);
if(t>0.&&t<ts){vec3 p=ro+rd*t;c=fogged(land(p,rd,t),p,rd,t);}
else if(ts<60.){vec3 p=ro+rd*ts;float k=1./(1.+ts*.16);vec2 w=vec2(vn(p.xz*vec2(1.3,4.)+time*vec2(.12,-.5)),vn(p.xz*vec2(2.7,8.)-time*vec2(.2,.6)))-.5;
vec3 r=normalize(vec3(rd.x+w.x*.16*k,-rd.y+abs(w.y)*.16*k,rd.z));float rt=march(p+vec3(0,.02,0),r,44,.2);vec3 rc=sky(r);if(rt>0.){vec3 q=p+r*rt;rc=fogged(land(q,r,rt+ts),q,r,rt+ts);}
float fr=mix(.16,1.,pow(1.-max(-rd.y,0.),7.));vec3 deep=mix(mix(vec3(.018,.10,.125),vec3(.03,.135,.165),dawn),vec3(.70,.76,.76),day);
c=mix(deep,rc,clamp(fr*.92,0.,1.))+smoothstep(.27,.42,w.x+w.y*.5)*.10*k*mix(vec3(.5,.8,.85),vec3(1.,.7,.5),dawn);
c=mix(c,haze(rd)*1.05,smoothstep(8.,40.,ts)*.55);}
else c=sky(rd);
o=vec4(pow(clamp(c,0.,1.),vec3(.92)),1);}`;
const BRUSH = `#version 300 es
precision highp float;precision highp int;out vec4 o;uniform sampler2D src;uniform vec2 res,sres;${NOISE_GLSL}
void main(){vec2 u=gl_FragCoord.xy/res,g=gl_FragCoord.xy*(1000./res.x);
vec2 wob=vec2(vn(g*.055)-.5,vn(g*.055+40.)-.5);float an=wob.x*3.+.35;vec2 dir=vec2(cos(an),sin(an));
vec2 s=u+wob*7./sres;vec3 best=vec3(0);float bv=1e9;
for(int k=0;k<4;k++){vec2 sg=vec2(k&1,k>>1)*2.-1.;vec3 m=vec3(0),q=vec3(0);for(int i=0;i<4;i++)for(int j=0;j<4;j++){vec2 d=vec2(i,j)*sg;vec2 e=dir*d.x*1.5+vec2(-dir.y,dir.x)*d.y*.75;vec3 c=texture(src,s+e/sres).rgb;m+=c;q+=c*c;}
m/=16.;q=q/16.-m*m;float v=q.r+q.g+q.b;if(v<bv){bv=v;best=m;}}
vec2 b=vec2(dot(g,dir)*.045,dot(g,vec2(-dir.y,dir.x))*.42);float br=vn(b)*.6+vn(b*2.1+9.)*.4;
best*=1.+(br-.5)*.16;best+=(vn(g*.9)-.5)*.022;o=vec4(best,1);}`;

type Program = { program: WebGLProgram; at: (name: string) => WebGLUniformLocation | null };
function compile(gl: WebGL2RenderingContext, fragment: string): Program {
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, fragment]] as const) {
    const shader = gl.createShader(type)!;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) ?? "shader failed");
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) ?? "program failed");
  const cache = new Map<string, WebGLUniformLocation | null>();
  return { program, at: (name) => { if (!cache.has(name)) cache.set(name, gl.getUniformLocation(program, name)); return cache.get(name)!; } };
}

/** Browsers without a graphics chip can still offer WebGL, drawn by the processor at seconds per frame. failIfMajorPerformanceCaveat does not always catch it. */
export const isSoftwareName = (name: string) => /swiftshader|llvmpipe|softpipe|software|basic render/i.test(name);
function isSoftwareRenderer(gl: WebGL2RenderingContext) {
  const info = gl.getExtension("WEBGL_debug_renderer_info");
  return isSoftwareName(String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)));
}

/**
 * Paints into a new canvas inside `host` until stop() is called. Returns null when the browser has no hardware WebGL 2; the host's
 * still picture stays in place then.
 */
export function startScene(host: HTMLElement, initial: Partial<SceneState>, tick: (scene: Scene, seconds: number) => void, painted?: (scene: Scene, seconds: number) => void): Scene | null {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", { antialias: false, alpha: false, powerPreference: "low-power", failIfMajorPerformanceCaveat: true });
  if (!gl) return null;
  if (isSoftwareRenderer(gl)) { gl.getExtension("WEBGL_lose_context")?.loseContext(); return null; }
  let landscape: Program, brush: Program;
  try { landscape = compile(gl, LANDSCAPE); brush = compile(gl, BRUSH); } catch { return null; }

  const filter = (mode: number) => {
    for (const k of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, k, mode);
    for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE);
  };
  gl.activeTexture(gl.TEXTURE1);
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.R32F, N, N, 0, gl.RED, gl.FLOAT, NOISE);
  filter(gl.NEAREST);
  gl.activeTexture(gl.TEXTURE0);
  const colour = gl.createTexture(), frame = gl.createFramebuffer();
  gl.bindTexture(gl.TEXTURE_2D, colour);
  gl.bindVertexArray(gl.createVertexArray());

  let w = 0, h = 0, W = 0, H = 0, budget = 430_000, sized = "";
  const resize = () => {
    const cw = host.clientWidth, ch = host.clientHeight;
    if (!cw || !ch) return false;
    W = Math.min(1500, Math.round(cw * Math.min(devicePixelRatio || 1, 1.5)));
    H = Math.round((W * ch) / cw);
    const key = `${W}x${H}/${budget}`;
    if (key === sized) return true;
    sized = key;
    canvas.width = W; canvas.height = H;
    const k = Math.min(1, Math.sqrt(budget / (W * H)));
    w = Math.round(W * k); h = Math.round(H * k);
    gl.bindTexture(gl.TEXTURE_2D, colour);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    filter(gl.LINEAR);
    gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, colour, 0);
    return true;
  };

  const state: SceneState = { up: 1, dawn: 1, day: 0, peak: 2.4, cut: 0, pan: 0, pitch: 0.17, ...initial };
  const draw = (seconds: number) => {
    gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
    gl.viewport(0, 0, w, h);
    gl.useProgram(landscape.program);
    gl.uniform1i(landscape.at("nz"), 1);
    gl.uniform2f(landscape.at("res"), w, h);
    gl.uniform1f(landscape.at("time"), seconds);
    for (const k of ["up", "dawn", "day", "peak", "pan", "pitch", "cut"] as const) gl.uniform1f(landscape.at(k), state[k]);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, W, H);
    gl.useProgram(brush.program);
    gl.uniform1i(brush.at("nz"), 1);
    gl.uniform1i(brush.at("src"), 0);
    gl.uniform2f(brush.at("res"), W, H);
    gl.uniform2f(brush.at("sres"), w, h);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };

  let seen = false, last = 0, slow = 0, frames = 0, stopped = false;
  const io = new IntersectionObserver((es) => { seen = es[es.length - 1].isIntersecting; last = 0; });
  const scene: Scene = {
    state, canvas,
    project: (x, z) => [(((x - state.pan) / z) * FOCAL) / (W / H) + 0.5, 0.5 - (((groundHeight(x, z, state.up, state.peak) - EYE) / z) * FOCAL - state.pitch)],
    stop: () => {
      if (stopped) return;
      stopped = true;
      host.dataset.still = "true";
      off(); io.disconnect(); canvas.remove();
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
  const off = onFrame(() => {
    const now = performance.now();
    if (stopped || !seen || document.hidden || now - last < 32 || !resize()) return;
    // A machine that cannot keep up gets a coarser painting, and then the still picture, rather than a slow page.
    if (last && now - last > 70) slow++;
    if (++frames % 20 === 0) {
      if (slow > 10) { if (budget < 90_000) return scene.stop(); budget /= 2; }
      slow = 0;
    }
    last = now;
    tick(scene, now / 1000);
    draw(now / 1000);
    painted?.(scene, now / 1000);
    if (!canvas.dataset.painted) canvas.dataset.painted = "true";
  });
  canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); scene.stop(); });
  delete host.dataset.still;
  host.append(canvas);
  io.observe(host);
  return scene;
}
