import { applySel, run, SEL_GLSL, selUniforms, THREE, METRICS } from "./shared/app";
import { delta, spark } from "./shared/data";

const sel = selUniforms();
const tu = { uTime: { value: 0 }, ...sel };
let embers: THREE.Points, emberPos: Float32Array;
let heatRing: THREE.Mesh;

const ctx = run({
  background: "#08050a", bloom: [.38, .42, .72], panelSide: -1, labelGap: 265, labelMinGap: 82, exposure: 1.0,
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
          // 核心区（胸腹、头颈）温度高，四肢末端温度低
          float core = exp(-pow(vP.x * 2.2, 2.) - pow((vP.y - .56) * 1.25, 2.));
          float head = exp(-pow(vP.x * 3.5, 2.) - pow((vP.y - 1.38) * 2.8, 2.)) * .72;
          float legs = exp(-pow((vP.y + .78) * 1.15, 2.)) * .22;
          float pulse = .03 * sin(uTime * 1.9 - vP.y * 2.4);
          float heat = .12 + core * .74 + head * .48 + legs + pulse;
          // 立体明暗 + 等温线
          float shade = .42 + .58 * pow(ndv, .7);
          float iso = smoothstep(.93, .99, abs(sin(heat * 26.)));
          vec3 col = thermal(heat) * shade + vec3(.95, .72, .35) * iso * .14;
          // 柔和边缘轮廓光
          float rim = pow(1. - ndv, 3.0);
          col += vec3(.9, .32, .16) * rim * .45;
          // 选中区域发亮金热光（触发局部辉光）
          col = mix(col, vec3(1.25, .92, .45) * (.55 + .45 * ndv) + rim * vec3(.5, .25, 0.), vS * .88);
          gl_FragColor = vec4(col, 1.);
        }`,
    });
    for (const p of c.parts) {
      const g = p.geometry.clone();
      g.setAttribute("aRegion", new THREE.Float32BufferAttribute(new Array(g.attributes.position.count).fill(p.region), 1));
      const m = new THREE.Mesh(g, mat); m.userData.region = p.region; c.body.add(m); c.pickables.push(m);
    }

    // 地面暖光底座
    heatRing = new THREE.Mesh(new THREE.CircleGeometry(1.55, 64).rotateX(-Math.PI / 2), new THREE.ShaderMaterial({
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
  },
  select(_c, key) { applySel(sel, key); },
});

document.getElementById("wspark")?.setAttribute("d", spark(METRICS.weight.series.map(p => p.value), 240, 38, 4).line);
Object.assign(window, { ctx });
