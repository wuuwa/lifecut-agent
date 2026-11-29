import { OBJLoader } from "three/examples/jsm/loaders/OBJLoader.js";
import { mergeVertices } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { ANCHORS, REGION, Y0 } from "./shared/body";
import { applySel, run, SEL_GLSL, selUniforms, THREE, METRICS } from "./shared/app";
import { delta, spark } from "./shared/data";

// 适配 MakeHuman 一体成型网格的精确解剖锚点（未平移坐标 = 归一化坐标 + Y0）
ANCHORS.height = { p: [0, 1.69 + Y0, -.05], n: [0, .5, 1], side: -1 };
ANCHORS.arm = { p: [-.46, .86 + Y0, -.04], n: [-.8, 0, .6], side: -1 };
ANCHORS.leg = { p: [-.22, -.45 + Y0, .01], n: [-.25, 0, 1], side: -1 };
ANCHORS.chest = { p: [.14, .75 + Y0, .1], n: [0, 0, 1], side: 1 };
ANCHORS.waist = { p: [.11, .36 + Y0, .07], n: [0, 0, 1], side: 1 };
ANCHORS.hips = { p: [.16, .02 + Y0, .05], n: [0, 0, 1], side: 1 };

const sel = selUniforms();
const tu = { uTime: { value: 0 }, ...sel };
let embers: THREE.Points, emberPos: Float32Array;
let ready = false;

/** 根据一体成型网格上的 (x, y) 判定解剖分区 */
function classifyVertex(x: number, y: number): number {
  if (y > 1.15) return REGION.head;
  if (y > 1.0) return Math.abs(x) > .34 ? (x > 0 ? REGION.armL : REGION.armR) : REGION.neck;
  if (y > .15 && Math.abs(x) > .37) return x > 0 ? REGION.armL : REGION.armR;
  if (y < -.08) return x > 0 ? REGION.legL : REGION.legR;
  return REGION.torso;
}

const ctx = run({
  background: "#08050a", bloom: [.38, .42, .72], panelSide: -1, labelGap: 268, labelMinGap: 82, exposure: 1.0,
  labelHTML: m => {
    const d = delta(m);
    return `<span class="tn"><i></i>${m.name}</span><span class="tv mono">${m.value.toFixed(m.digits)}<small>${m.unit}</small></span>
      <span class="td mono ${d.good}">${d.text}</span>`;
  },
  build(c) {
    const mat = new THREE.ShaderMaterial({
      uniforms: tu,
      vertexShader: `attribute float aRegion; varying vec3 vN; varying vec3 vV; varying vec3 vP; varying float vS;
        ${SEL_GLSL}
        void main(){
          vec4 mv = modelViewMatrix * vec4(position, 1.);
          vN = normalize(normalMatrix * normal); vV = normalize(-mv.xyz); vP = position;
          vS = selMask(aRegion, position.y);
          gl_Position = projectionMatrix * mv;
        }`,
      fragmentShader: `uniform float uTime; varying vec3 vN; varying vec3 vV; varying vec3 vP; varying float vS;
        vec3 thermal(float t){
          t = clamp(t, 0., 1.);
          vec3 c0 = vec3(.06, .03, .22);
          vec3 c1 = vec3(.36, .05, .38);
          vec3 c2 = vec3(.78, .12, .18);
          vec3 c3 = vec3(.94, .44, .08);
          vec3 c4 = vec3(.98, .82, .36);
          if (t < .25) return mix(c0, c1, t/.25);
          if (t < .52) return mix(c1, c2, (t-.25)/.27);
          if (t < .78) return mix(c2, c3, (t-.52)/.26);
          return mix(c3, c4, (t-.78)/.22);
        }
        void main(){
          float ndv = max(dot(vN, vV), 0.);
          // 核心区（胸腹、头颈）代谢温度最高，四肢末端渐冷
          float core = exp(-pow(vP.x * 2.2, 2.) - pow((vP.y - .56) * 1.25, 2.));
          float head = exp(-pow(vP.x * 3.8, 2.) - pow((vP.y - 1.38) * 2.8, 2.)) * .72;
          float thighs = exp(-pow(vP.x * 2.4, 2.) - pow((vP.y + .5) * 1.4, 2.)) * .28;
          float pulse = .028 * sin(uTime * 1.9 - vP.y * 2.4);
          float heat = .10 + core * .76 + head * .46 + thighs + pulse;
          // 柔和解剖立体光影（凸显锁骨、胸肌、腹肌、膝盖曲面）+ 等温线
          vec3 keyL = normalize(vec3(.35, .6, .75));
          float diff = .38 + .62 * max(dot(vN, keyL), 0.);
          float iso = smoothstep(.935, .99, abs(sin(heat * 28.)));
          vec3 col = thermal(heat) * diff + vec3(.95, .74, .38) * iso * .14;
          // 温暖轮廓边缘光
          float rim = pow(1. - ndv, 2.8);
          col += vec3(.95, .36, .18) * rim * .48;
          // 选中部位亮起白金热光
          col = mix(col, vec3(1.25, .94, .48) * (.55 + .45 * diff) + rim * vec3(.5, .25, 0.), vS * .88);
          gl_FragColor = vec4(col, 1.);
        }`,
    });

    new OBJLoader().load("./shared/human-body.obj", obj => {
      obj.traverse(child => {
        if (!(child instanceof THREE.Mesh)) return;
        const g = mergeVertices(child.geometry as THREE.BufferGeometry, 1e-4);
        g.computeVertexNormals();
        const pos = g.attributes.position;
        const reg = new Float32Array(pos.count);
        for (let i = 0; i < pos.count; i++) reg[i] = classifyVertex(pos.getX(i), pos.getY(i));
        g.setAttribute("aRegion", new THREE.BufferAttribute(reg, 1));
        const mesh = new THREE.Mesh(g, mat);
        mesh.userData.region = REGION.torso; // 点击时由局部坐标动态判定
        c.body.add(mesh);
        c.pickables.push(mesh);
      });
      ready = true;
      (window as any).__bodyReady = true;
    });

    // 地面暖光底座
    const heatRing = new THREE.Mesh(new THREE.CircleGeometry(1.55, 64).rotateX(-Math.PI / 2), new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      uniforms: { uTime: tu.uTime },
      vertexShader: `varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
      fragmentShader: `uniform float uTime; varying vec2 vUv;
        void main(){
          float r = length(vUv - .5) * 2.;
          float glow = pow(max(0., 1. - r), 2.4) * .45;
          float ring1 = smoothstep(.018, 0., abs(r - .62)) * .6;
          float ring2 = smoothstep(.012, 0., abs(r - .86)) * .3;
          float wave = smoothstep(.04, 0., abs(r - fract(uTime * .22))) * (1. - r) * .45;
          vec3 col = mix(vec3(.9, .22, .28), vec3(1., .72, .32), 1. - r);
          gl_FragColor = vec4(col, glow + ring1 + ring2 + wave);
        }`,
    }));
    heatRing.position.y = -1.73;
    c.stage.add(heatRing);

    // 上升热浪微粒
    const count = 220;
    emberPos = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) {
      const a = Math.random() * Math.PI * 2, rad = .35 + Math.random() * 1.25;
      emberPos[i * 3] = Math.cos(a) * rad; emberPos[i * 3 + 1] = -1.7 + Math.random() * 3.6; emberPos[i * 3 + 2] = Math.sin(a) * rad;
    }
    const eg = new THREE.BufferGeometry(); eg.setAttribute("position", new THREE.BufferAttribute(emberPos, 3));
    embers = new THREE.Points(eg, new THREE.PointsMaterial({ color: "#ff9b42", size: .028, transparent: true, opacity: .65, blending: THREE.AdditiveBlending, depthWrite: false }));
    c.stage.add(embers);
  },
  update(_c, t, dt) {
    tu.uTime.value = t;
    for (let i = 0; i < emberPos.length; i += 3) {
      emberPos[i + 1] += dt * (.16 + (i % 7) * .025);
      if (emberPos[i + 1] > 1.9) emberPos[i + 1] = -1.7;
    }
    embers.geometry.attributes.position.needsUpdate = true;
    void ready;
  },
  select(_c, key) { applySel(sel, key); },
});

document.getElementById("wspark")?.setAttribute("d", spark(METRICS.weight.series.map(p => p.value), 240, 38, 4).line);
Object.assign(window, { ctx });
