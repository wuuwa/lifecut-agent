// 原型专用：程序化人体、表面采样点、指标锚点与旋转控制
import * as THREE from "three";
import { MeshSurfaceSampler } from "three/examples/jsm/math/MeshSurfaceSampler.js";

export const Y0 = 1.72; // 将人体中心移到原点
export const REGION = { head: 0, neck: 1, torso: 2, armL: 3, armR: 4, legL: 5, legR: 6, hand: 7, foot: 8 } as const;
export type RegionGeo = { region: number; geometry: THREE.BufferGeometry };

const V = (a: number[]) => new THREE.Vector3(a[0], a[1], a[2] ?? 0);

function capsule(a: number[], b: number[], r: number, seg: number) {
  const A = V(a), B = V(b);
  const g = new THREE.CapsuleGeometry(r, A.distanceTo(B), Math.max(3, seg >> 2), seg);
  const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), B.clone().sub(A).normalize());
  g.applyMatrix4(new THREE.Matrix4().compose(A.clone().add(B).multiplyScalar(.5), q, new THREE.Vector3(1, 1, 1)));
  return g;
}
function ellipsoid(p: number[], s: number[], seg: number) {
  const g = new THREE.SphereGeometry(1, seg, Math.max(4, Math.round(seg * .75)));
  g.scale(s[0], s[1], s[2]); g.translate(p[0], p[1], p[2]);
  return g;
}
function torso(seg: number) {
  const prof = [[.001, 1.48], [.27, 1.5], [.335, 1.6], [.345, 1.72], [.315, 1.88], [.265, 2.04], [.275, 2.18], [.335, 2.38],
    [.375, 2.55], [.37, 2.68], [.25, 2.76], [.1, 2.8], [.001, 2.81]];
  const curve = new THREE.CatmullRomCurve3(prof.map(([x, y]) => new THREE.Vector3(x, y, 0)));
  const pts = curve.getPoints(seg > 10 ? 80 : 14).map(p => new THREE.Vector2(Math.max(.001, p.x), p.y));
  const g = new THREE.LatheGeometry(pts, seg > 10 ? 56 : seg);
  g.scale(1, 1, .62);
  return g;
}

/** low=true 生成低多边形版本（用于线框风格） */
export function buildBody(low = false): RegionGeo[] {
  const s = low ? 7 : 22, e = (n: number) => (low ? 7 : n);
  const out: RegionGeo[] = [];
  const add = (region: number, g: THREE.BufferGeometry) => { g.translate(0, -Y0, 0); out.push({ region, geometry: g }); };
  add(REGION.head, ellipsoid([0, 3.12, .01], [.2, .25, .22], e(32)));
  add(REGION.neck, capsule([0, 2.76, 0], [0, 2.95, 0], .078, s));
  add(REGION.torso, torso(s));
  for (const d of [1, -1]) {
    const arm = d > 0 ? REGION.armL : REGION.armR, leg = d > 0 ? REGION.legL : REGION.legR;
    add(arm, ellipsoid([d * .41, 2.62, 0], [.13, .12, .12], e(24)));
    add(arm, capsule([d * .44, 2.58, 0], [d * .54, 2.02, 0], .086, s));
    add(arm, capsule([d * .54, 2.0, 0], [d * .62, 1.46, .03], .068, s));
    add(REGION.hand, ellipsoid([d * .645, 1.32, .04], [.055, .1, .04], e(16)));
    add(leg, capsule([d * .17, 1.58, 0], [d * .19, .9, 0], .135, s));
    add(leg, capsule([d * .19, .88, 0], [d * .2, .14, -.01], .09, s));
    add(REGION.foot, ellipsoid([d * .2, .05, .06], [.075, .05, .15], e(16)));
  }
  return out;
}

function area(g: THREE.BufferGeometry) {
  const pos = g.attributes.position, idx = g.index!;
  const A = new THREE.Vector3(), B = new THREE.Vector3(), C = new THREE.Vector3();
  let a = 0;
  for (let i = 0; i < idx.count; i += 3) {
    A.fromBufferAttribute(pos, idx.getX(i)); B.fromBufferAttribute(pos, idx.getX(i + 1)); C.fromBufferAttribute(pos, idx.getX(i + 2));
    a += B.sub(A).cross(C.sub(A)).length() / 2;
  }
  return a;
}

/** 在人体表面均匀采样点云，附带 aRegion / aRand / normal 属性 */
export function samplePoints(parts: RegionGeo[], total: number) {
  const areas = parts.map(p => area(p.geometry)), sum = areas.reduce((a, b) => a + b, 0);
  const pos: number[] = [], nor: number[] = [], reg: number[] = [], rnd: number[] = [];
  const v = new THREE.Vector3(), n = new THREE.Vector3();
  parts.forEach((p, i) => {
    const sampler = new MeshSurfaceSampler(new THREE.Mesh(p.geometry)).build();
    const count = Math.round(total * areas[i] / sum);
    for (let k = 0; k < count; k++) {
      sampler.sample(v, n);
      pos.push(v.x, v.y, v.z); nor.push(n.x, n.y, n.z); reg.push(p.region); rnd.push(Math.random());
    }
  });
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("normal", new THREE.Float32BufferAttribute(nor, 3));
  g.setAttribute("aRegion", new THREE.Float32BufferAttribute(reg, 1));
  g.setAttribute("aRand", new THREE.Float32BufferAttribute(rnd, 1));
  return g;
}

/** 指标锚点（未平移坐标）与法线；side 为标签放在左/右 */
export const ANCHORS: Record<string, { p: number[]; n: number[]; side: -1 | 1 }> = {
  height: { p: [0, 3.37, 0], n: [0, .4, 1], side: -1 },
  arm: { p: [-.585, 2.3, 0], n: [-1, 0, .35], side: -1 },
  leg: { p: [-.19, 1.22, .13], n: [-.3, 0, 1], side: -1 },
  chest: { p: [.12, 2.45, .235], n: [0, 0, 1], side: 1 },
  waist: { p: [.1, 2.05, .18], n: [0, 0, 1], side: 1 },
  hips: { p: [.14, 1.68, .21], n: [0, 0, 1], side: 1 },
};

/** 选中指标时需要高亮的人体范围（未平移 y），region=-2 表示全身 */
export const SELECT: Record<string, { region: number; y: [number, number] }> = {
  height: { region: REGION.head, y: [-9, 9] },
  chest: { region: REGION.torso, y: [2.3, 2.62] },
  waist: { region: REGION.torso, y: [1.94, 2.16] },
  hips: { region: REGION.torso, y: [1.48, 1.8] },
  arm: { region: REGION.armR, y: [1.9, 2.75] },
  leg: { region: REGION.legR, y: [.85, 1.6] },
  weight: { region: -2, y: [-9, 9] }, bmi: { region: -2, y: [-9, 9] }, body_fat: { region: -2, y: [-9, 9] },
};

export function hitMetric(region: number, localY: number): string | null {
  const y = localY + Y0;
  if (region === REGION.head || region === REGION.neck) return "height";
  if (region === REGION.armL || region === REGION.armR || region === REGION.hand) return "arm";
  if (region === REGION.legL || region === REGION.legR || region === REGION.foot) return "leg";
  if (region === REGION.torso) return y > 2.22 ? "chest" : y > 1.86 ? "waist" : "hips";
  return null;
}

const tmp = new THREE.Vector3(), tmpN = new THREE.Vector3(), toCam = new THREE.Vector3();
export function project(key: string, body: THREE.Object3D, camera: THREE.Camera, w: number, h: number) {
  const a = ANCHORS[key];
  tmp.set(a.p[0], a.p[1] - Y0, a.p[2]); body.localToWorld(tmp);
  tmpN.set(a.n[0], a.n[1], a.n[2]).normalize().transformDirection(body.matrixWorld);
  const facing = tmpN.dot(toCam.copy(camera.position).sub(tmp).normalize());
  tmp.project(camera);
  return { x: (tmp.x + 1) / 2 * w, y: (1 - tmp.y) / 2 * h, facing };
}

export class Orbit {
  angle = -.3; target = -.3; tilt = 0; tiltTarget = 0; last = 0; dragging = false; moved = 0;
  constructor(el: HTMLElement, onClick: (e: PointerEvent) => void) {
    let sx = 0, sy = 0, sa = 0, st = 0;
    el.addEventListener("pointerdown", e => {
      if (e.button !== 0) return;
      this.dragging = true; this.moved = 0; sx = e.clientX; sy = e.clientY; sa = this.target; st = this.tiltTarget;
      el.setPointerCapture(e.pointerId); this.last = performance.now();
    });
    el.addEventListener("pointermove", e => {
      if (!this.dragging) return;
      const dx = e.clientX - sx, dy = e.clientY - sy;
      this.moved = Math.max(this.moved, Math.hypot(dx, dy));
      this.target = sa + dx * .01; this.tiltTarget = Math.max(-.3, Math.min(.3, st + dy * .004));
      this.last = performance.now();
    });
    const up = (e: PointerEvent) => {
      if (!this.dragging) return;
      this.dragging = false; this.last = performance.now();
      if (this.moved < 5) onClick(e);
    };
    el.addEventListener("pointerup", up);
    el.addEventListener("pointercancel", () => { this.dragging = false; });
  }
  front() { this.target = Math.round(this.angle / (Math.PI * 2)) * Math.PI * 2 - .12; this.tiltTarget = 0; this.last = performance.now(); }
  update(dt: number, auto: boolean) {
    if (auto && !this.dragging && performance.now() - this.last > 4500) this.target += dt * .16;
    const k = Math.min(1, dt * 6);
    this.angle += (this.target - this.angle) * k; this.tilt += (this.tiltTarget - this.tilt) * k;
  }
}
