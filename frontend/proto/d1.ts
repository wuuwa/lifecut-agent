import { applySel, run, SEL_GLSL, selUniforms, THREE, METRICS } from "./shared/app";
import { samplePoints } from "./shared/body";
import { delta, spark } from "./shared/data";

const sel = selUniforms();
const pu = { uTime: { value: 0 }, uScan: { value: 0 }, uPix: { value: Math.min(devicePixelRatio, 2) },
  uColor: { value: new THREE.Color("#1aa8ff") }, uHot: { value: new THREE.Color("#c8ffff") }, uSelC: { value: new THREE.Color("#ffc94d") }, ...sel };
let scanRing: THREE.LineLoop, scanDisc: THREE.Mesh, floor: THREE.Group;

const ctx = run({
  background: "#020812", bloom: [.85, .5, .08], panelSide: 1, labelGap: 270, labelMinGap: 82, exposure: 1.05,
  labelHTML: m => {
    const d = delta(m);
    return `<span class="tk mono">${m.code}</span><span class="tn"> ${m.name}</span><span class="tv mono">${m.value.toFixed(m.digits)}<small>${m.unit}</small></span>
      <span class="td mono ${d.good}">${d.text}</span>`;
  },
  build(c) {
    // 内部遮挡体：深色 + 菲涅尔边缘光
    const shell = new THREE.ShaderMaterial({
      uniforms: { uRim: { value: new THREE.Color("#2bd4ff") }, ...sel },
      vertexShader: `attribute float aRegion; varying vec3 vN; varying vec3 vV; varying float vS; uniform float uSelRegion; uniform vec2 uSelY;
        ${SEL_GLSL.replace("uniform float uSelRegion; uniform vec2 uSelY;", "")}
        void main(){ vec4 mv = modelViewMatrix*vec4(position,1.); vN = normalize(normalMatrix*normal); vV = normalize(-mv.xyz);
          vS = selMask(aRegion, position.y); gl_Position = projectionMatrix*mv; }`,
      fragmentShader: `uniform vec3 uRim; varying vec3 vN; varying vec3 vV; varying float vS;
        void main(){ float f = pow(1.-max(dot(vN,vV),0.), 2.6); vec3 rim = mix(uRim, vec3(1.,.79,.3), vS);
          gl_FragColor = vec4(vec3(.004,.02,.04) + rim*f*.55 + vS*vec3(.12,.07,0.), 1.); }`,
      polygonOffset: true, polygonOffsetFactor: 3, polygonOffsetUnits: 3,
    });
    for (const p of c.parts) {
      const g = p.geometry.clone();
      g.setAttribute("aRegion", new THREE.Float32BufferAttribute(new Array(g.attributes.position.count).fill(p.region), 1));
      const m = new THREE.Mesh(g, shell); m.userData.region = p.region; c.body.add(m); c.pickables.push(m);
    }
    // 点云
    const pm = new THREE.ShaderMaterial({
      uniforms: pu, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      vertexShader: `attribute float aRegion; attribute float aRand; uniform float uTime; uniform float uScan; uniform float uPix;
        varying float vGlow; varying float vRand; varying float vS;
        ${SEL_GLSL}
        void main(){ vec4 mv = modelViewMatrix*vec4(position,1.); float d = abs(position.y - uScan);
          vGlow = smoothstep(.22, 0., d); vRand = aRand; vS = selMask(aRegion, position.y);
          gl_Position = projectionMatrix*mv; gl_PointSize = (1.3 + vGlow*2.6 + aRand*.9 + vS*.8) * uPix * (9.4 / -mv.z); }`,
      fragmentShader: `uniform vec3 uColor; uniform vec3 uHot; uniform vec3 uSelC; uniform float uTime; varying float vGlow; varying float vRand; varying float vS;
        void main(){ float r = length(gl_PointCoord-.5); if (r > .5) discard; float a = smoothstep(.5, .05, r);
          float flick = .6 + .4*sin(uTime*2.3 + vRand*50.);
          vec3 base = mix(uColor, uSelC, vS); vec3 col = mix(base, uHot, vGlow*.85);
          gl_FragColor = vec4(col, a*(.32*flick + vGlow*.9 + vS*.35)); }`,
    });
    c.body.add(new THREE.Points(samplePoints(c.parts, 30000), pm));

    // 扫描环与扫描面
    const ringGeo = new THREE.BufferGeometry().setFromPoints(new THREE.EllipseCurve(0, 0, .95, .95).getPoints(96).map(p => new THREE.Vector3(p.x, 0, p.y)));
    scanRing = new THREE.LineLoop(ringGeo, new THREE.LineBasicMaterial({ color: "#7af3ff", transparent: true, opacity: .9, blending: THREE.AdditiveBlending }));
    scanDisc = new THREE.Mesh(new THREE.CircleGeometry(.95, 64).rotateX(-Math.PI / 2), new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
      vertexShader: `varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
      fragmentShader: `varying vec2 vUv; void main(){ float r = length(vUv-.5)*2.; gl_FragColor = vec4(.2,.85,1., smoothstep(1.,.2,r)*.09 + smoothstep(.9,1.,r)*.25); }`,
    }));
    c.stage.add(scanRing, scanDisc);

    // 地面同心环 + 刻度
    floor = new THREE.Group(); floor.position.y = -1.74;
    const add = (r: number, op: number, dash = false) => {
      const g = new THREE.BufferGeometry().setFromPoints(new THREE.EllipseCurve(0, 0, r, r).getPoints(160).map(p => new THREE.Vector3(p.x, 0, p.y)));
      const mat = dash ? new THREE.LineDashedMaterial({ color: "#3ae6ff", dashSize: .06, gapSize: .05, transparent: true, opacity: op })
        : new THREE.LineBasicMaterial({ color: "#3ae6ff", transparent: true, opacity: op });
      const l = new THREE.LineLoop(g, mat); if (dash) l.computeLineDistances(); floor.add(l); return l;
    };
    add(.7, .7); add(1.05, .45, true); add(1.6, .25); add(2.3, .12, true);
    const ticks: THREE.Vector3[] = [];
    for (let i = 0; i < 120; i++) { const a = i / 120 * Math.PI * 2, r0 = i % 10 === 0 ? 1.18 : 1.26; ticks.push(new THREE.Vector3(Math.cos(a) * r0, 0, Math.sin(a) * r0), new THREE.Vector3(Math.cos(a) * 1.32, 0, Math.sin(a) * 1.32)); }
    floor.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(ticks), new THREE.LineBasicMaterial({ color: "#3ae6ff", transparent: true, opacity: .5 })));
    const glow = new THREE.Mesh(new THREE.CircleGeometry(1.1, 64).rotateX(-Math.PI / 2), new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      vertexShader: `varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
      fragmentShader: `varying vec2 vUv; void main(){ float r = length(vUv-.5)*2.; gl_FragColor = vec4(.15,.7,1., pow(1.-r, 2.)*.35); }` }));
    floor.add(glow);
    c.stage.add(floor);
    // 背景星尘
    const dust = new Float32Array(900 * 3); for (let i = 0; i < dust.length; i++) dust[i] = (Math.random() - .5) * (i % 3 === 2 ? 8 : 14);
    const dg = new THREE.BufferGeometry(); dg.setAttribute("position", new THREE.BufferAttribute(dust, 3));
    c.scene.add(new THREE.Points(dg, new THREE.PointsMaterial({ color: "#1d6f8f", size: .018, transparent: true, opacity: .6 })));
  },
  update(c, t) {
    const ph = (t * .32) % 2, y = -1.72 + (ph < 1 ? ph : 2 - ph) * 3.44;
    pu.uTime.value = t; pu.uScan.value = y;
    scanRing.position.y = scanDisc.position.y = y;
    const s = .55 + .45 * Math.sin(Math.PI * (y + 1.72) / 3.44); scanRing.scale.setScalar(s); scanDisc.scale.setScalar(s);
    floor.children[0].rotation.y = t * .3; floor.children[1].rotation.y = -t * .2; floor.children[4].rotation.y = t * .08;
    const pct = document.getElementById("scanpct"), coord = document.getElementById("coord");
    if (pct) pct.textContent = Math.round(((t * 7) % 100)).toString().padStart(2, "0") + "%";
    if (coord) coord.textContent = `Y ${y >= 0 ? "+" : "−"}${Math.abs(y).toFixed(2)} · θ ${String(Math.round(((c.orbit.angle * 180 / Math.PI) % 360 + 360) % 360)).padStart(3, "0")}°`;
  },
  select(_c, key) { applySel(sel, key); },
});

const w = spark(METRICS.weight.series.map(p => p.value), 240, 34, 3);
document.getElementById("wspark")?.setAttribute("d", w.line);
Object.assign(window, { ctx });
