import { applySel, run, SEL_GLSL, selUniforms, THREE, METRICS } from "./shared/app";
import { delta, spark } from "./shared/data";

const sel = selUniforms();
const wu = { uTime: { value: 0 }, ...sel };
let orbitRing1: THREE.LineLoop, orbitRing2: THREE.LineLoop, laser: THREE.Line;

const ctx = run({
  background: "#060807", low: true, bloom: [.48, .35, .52], panelSide: 1, labelGap: 268, labelMinGap: 82, exposure: 1.0,
  labelHTML: m => {
    const d = delta(m);
    return `<span class="tk mono">${m.code}</span><span class="tn"> ${m.name}</span><span class="tv mono">${m.value.toFixed(m.digits)}<small>${m.unit}</small></span>
      <span class="td mono ${d.good}">${d.text}</span>`;
  },
  build(c) {
    // 哑光黑低多边形实体 + 选中区荧光绿脉冲
    const solid = new THREE.ShaderMaterial({
      uniforms: wu,
      vertexShader: `attribute float aRegion; varying vec3 vN; varying vec3 vV; varying float vS;
        ${SEL_GLSL}
        void main(){
          vec4 mv = modelViewMatrix * vec4(position, 1.);
          vN = normalize(normalMatrix * normal); vV = normalize(-mv.xyz);
          vS = selMask(aRegion, position.y);
          gl_Position = projectionMatrix * mv;
        }`,
      fragmentShader: `uniform float uTime; varying vec3 vN; varying vec3 vV; varying float vS;
        void main(){
          float ndv = max(dot(vN, vV), 0.);
          float rim = pow(1. - ndv, 3.2);
          vec3 base = vec3(.02, .032, .025) + vec3(.05, .08, .035) * ndv + vec3(.78, 1., .18) * rim * .36;
          float pulse = .78 + .22 * sin(uTime * 4.);
          vec3 col = mix(base, vec3(.85, 1.08, .22) * (.45 + .55 * rim) * pulse, vS * .88);
          gl_FragColor = vec4(col, 1.);
        }`,
      polygonOffset: true, polygonOffsetFactor: 2, polygonOffsetUnits: 2,
    });

    const wireMat = new THREE.LineBasicMaterial({ color: "#c8ff2e", transparent: true, opacity: .45 });
    for (const p of c.parts) {
      const g = p.geometry.clone();
      g.setAttribute("aRegion", new THREE.Float32BufferAttribute(new Array(g.attributes.position.count).fill(p.region), 1));
      const m = new THREE.Mesh(g, solid); m.userData.region = p.region; c.body.add(m); c.pickables.push(m);
      const wire = new THREE.LineSegments(new THREE.WireframeGeometry(p.geometry), wireMat);
      c.body.add(wire);
    }

    // 围绕人体的倾斜轨道环
    const mkRing = (r: number, color: string, op: number) => {
      const g = new THREE.BufferGeometry().setFromPoints(new THREE.EllipseCurve(0, 0, r, r).getPoints(96).map(p => new THREE.Vector3(p.x, 0, p.y)));
      return new THREE.LineLoop(g, new THREE.LineBasicMaterial({ color, transparent: true, opacity: op, blending: THREE.AdditiveBlending }));
    };
    orbitRing1 = mkRing(1.08, "#c8ff2e", .55); orbitRing1.rotation.set(.32, 0, .24); orbitRing1.position.y = .35;
    orbitRing2 = mkRing(1.24, "#ff2e88", .35); orbitRing2.rotation.set(-.28, 0, -.3); orbitRing2.position.y = -.15;
    c.stage.add(orbitRing1, orbitRing2);

    // 扫描激光线
    laser = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(-1.3, 0, .6), new THREE.Vector3(1.3, 0, .6)]),
      new THREE.LineBasicMaterial({ color: "#c8ff2e", transparent: true, opacity: .85, blending: THREE.AdditiveBlending }));
    c.stage.add(laser);

    // 地面透视网格
    const grid = new THREE.GridHelper(10, 22, "#c8ff2e", "#1e2e1a");
    grid.position.y = -1.74;
    (grid.material as THREE.Material).transparent = true; (grid.material as THREE.Material).opacity = .45;
    c.stage.add(grid);
  },
  update(_c, t) {
    wu.uTime.value = t;
    orbitRing1.rotation.y = t * .45;
    orbitRing2.rotation.y = -t * .32;
    const ph = (t * .36) % 2;
    laser.position.y = -1.65 + (ph < 1 ? ph : 2 - ph) * 3.3;
  },
  select(_c, key) { applySel(sel, key); },
});

document.getElementById("wspark")?.setAttribute("d", spark(METRICS.weight.series.map(p => p.value), 240, 34, 3).line);
Object.assign(window, { ctx });
