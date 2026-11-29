// 原型外壳：渲染循环、旋转/点选、标签投影布局、详情面板、对话抽屉
import * as THREE from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { ANCHORS, buildBody, hitMetric, Orbit, project, type RegionGeo, SELECT, Y0 } from "./body";
import { chatHTML, detailHTML, METRICS, type Metric } from "./data";

export type Ctx = {
  scene: THREE.Scene; camera: THREE.PerspectiveCamera; renderer: THREE.WebGLRenderer;
  stage: THREE.Group; body: THREE.Group; parts: RegionGeo[]; pickables: THREE.Mesh[];
  selected: string | null; w: number; h: number; orbit: Orbit;
};
export type Variant = {
  background: string; low?: boolean; fov?: number; camZ?: number; camY?: number;
  bloom?: [number, number, number]; exposure?: number;
  panelSide: 1 | -1; labelGap: number; labelMinGap?: number; autoRotate?: boolean;
  labelHTML(m: Metric): string;
  build(ctx: Ctx): void;
  update?(ctx: Ctx, t: number, dt: number): void;
  select?(ctx: Ctx, key: string | null): void;
};

/** 共享的选中高亮 uniform：在 shader 中比较 aRegion / y 范围 */
export function selUniforms() {
  return { uSelRegion: { value: -1 }, uSelY: { value: new THREE.Vector2(-99, 99) }, uSelT: { value: 0 } };
}
export function applySel(u: ReturnType<typeof selUniforms>, key: string | null) {
  const s = key ? SELECT[key] : null;
  u.uSelRegion.value = s ? s.region : -1;
  u.uSelY.value.set(s ? s.y[0] - Y0 : -99, s ? s.y[1] - Y0 : 99);
}
export const SEL_GLSL = `
uniform float uSelRegion; uniform vec2 uSelY;
float selMask(float region, float y){
  if (uSelRegion < -1.5) return 1.0;
  if (uSelRegion < -0.5) return 0.0;
  return (abs(region - uSelRegion) < .5 && y > uSelY.x && y < uSelY.y) ? 1.0 : 0.0;
}`;

const $ = <T extends HTMLElement>(s: string) => document.querySelector(s) as T;

export function run(v: Variant) {
  const canvas = $<HTMLCanvasElement>("#c");
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = v.exposure ?? 1;
  const scene = new THREE.Scene(); scene.background = new THREE.Color(v.background);
  const camera = new THREE.PerspectiveCamera(v.fov ?? 30, 1, .1, 200);
  camera.position.set(0, v.camY ?? .1, v.camZ ?? 9.4); camera.lookAt(0, 0, 0);
  const stage = new THREE.Group(), body = new THREE.Group();
  scene.add(stage); stage.add(body);
  const ctx = { scene, camera, renderer, stage, body, parts: buildBody(v.low), pickables: [], selected: null, w: 1, h: 1 } as unknown as Ctx;
  const orbit = new Orbit(canvas, pick); ctx.orbit = orbit;
  v.build(ctx);

  let composer: EffectComposer | undefined;
  if (v.bloom) {
    composer = new EffectComposer(renderer);
    composer.addPass(new RenderPass(scene, camera));
    composer.addPass(new UnrealBloomPass(new THREE.Vector2(256, 256), v.bloom[0], v.bloom[1], v.bloom[2]));
    composer.addPass(new OutputPass());
  }

  // ---- 标签与引线 ----
  const labelsRoot = $("#labels"), svg = document.querySelector("#lines") as SVGSVGElement;
  const NS = "http://www.w3.org/2000/svg";
  const labels = Object.keys(ANCHORS).map(key => {
    const el = document.createElement("button");
    el.className = "tag tag-" + (ANCHORS[key].side < 0 ? "l" : "r"); el.dataset.key = key;
    el.innerHTML = v.labelHTML(METRICS[key]);
    el.addEventListener("click", () => select(ctx.selected === key ? null : key));
    labelsRoot.append(el);
    const path = document.createElementNS(NS, "path"); path.setAttribute("class", "ln");
    const dot = document.createElementNS(NS, "circle"); dot.setAttribute("class", "dot"); dot.setAttribute("r", "3");
    const ring = document.createElementNS(NS, "circle"); ring.setAttribute("class", "dot-ring"); ring.setAttribute("r", "7");
    svg.append(path, ring, dot);
    return { key, side: ANCHORS[key].side, el, path, dot, ring, w: 0, hgt: 0 };
  });
  const measure = () => labels.forEach(l => { l.w = l.el.offsetWidth; l.hgt = l.el.offsetHeight; });

  // ---- 详情 ----
  const detail = $("#detail");
  let days = 30;
  function renderDetail() { if (ctx.selected) detail.innerHTML = detailHTML(ctx.selected, days); }
  detail.addEventListener("click", e => {
    const t = e.target as HTMLElement;
    if (t.closest(".dt-close")) select(null);
    const d = t.closest<HTMLElement>("[data-days]"); if (d) { days = +d.dataset.days!; renderDetail(); }
    if (t.closest(".dt-ask")) openChat(true);
  });
  function select(key: string | null) {
    ctx.selected = key; days = 30;
    v.select?.(ctx, key);
    labels.forEach(l => { l.el.classList.toggle("on", l.key === key); l.path.classList.toggle("on", l.key === key);
      l.dot.classList.toggle("on", l.key === key); l.ring.classList.toggle("on", l.key === key); });
    document.querySelectorAll<HTMLElement>("[data-metric]").forEach(el => el.classList.toggle("on", el.dataset.metric === key));
    document.body.classList.toggle("has-detail", !!key);
    if (key) { renderDetail(); orbit.front(); detail.scrollTop = 0; }
  }
  document.querySelectorAll<HTMLElement>("[data-metric]").forEach(el =>
    el.addEventListener("click", () => select(ctx.selected === el.dataset.metric ? null : el.dataset.metric!)));

  // ---- 对话 ----
  const chat = document.querySelector<HTMLElement>("#chat");
  if (chat) chat.innerHTML = chatHTML();
  function openChat(open: boolean) { document.body.classList.toggle("chat-open", open); }
  chat?.addEventListener("click", e => { if ((e.target as HTMLElement).closest(".ch-close")) openChat(false); });
  chat?.addEventListener("submit", e => e.preventDefault());
  document.querySelectorAll("[data-open-chat]").forEach(el => el.addEventListener("click", () => openChat(true)));
  document.querySelector("#cmd")?.addEventListener("submit", e => { e.preventDefault(); openChat(true); });
  document.querySelector("#cmd input")?.addEventListener("focus", () => openChat(true));
  addEventListener("keydown", e => { if (e.key === "Escape") { if (document.body.classList.contains("chat-open")) openChat(false); else select(null); } });

  // ---- 控制 ----
  let zoom = 1;
  document.querySelectorAll<HTMLElement>("[data-act]").forEach(el => el.addEventListener("click", () => {
    const a = el.dataset.act;
    if (a === "zoom-in") zoom = Math.min(1.5, zoom + .15);
    if (a === "zoom-out") zoom = Math.max(.75, zoom - .15);
    if (a === "reset") { zoom = 1; orbit.front(); }
    if (a === "rotate") { orbit.target += Math.PI / 4; orbit.last = performance.now(); }
  }));

  // ---- 点选人体 ----
  const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  function pick(e: PointerEvent) {
    ndc.set(e.clientX / ctx.w * 2 - 1, -(e.clientY / ctx.h) * 2 + 1);
    ray.setFromCamera(ndc, camera);
    const hit = ray.intersectObjects(ctx.pickables, false)[0];
    if (!hit) { if (ctx.selected) select(null); return; }
    const local = body.worldToLocal(hit.point.clone());
    const key = hitMetric(hit.object.userData.region, local.y);
    if (key) select(key);
  }

  function resize() {
    ctx.w = innerWidth; ctx.h = innerHeight;
    renderer.setSize(ctx.w, ctx.h, false);
    camera.aspect = ctx.w / ctx.h; camera.updateProjectionMatrix();
    composer?.setSize(ctx.w, ctx.h);
    svg.setAttribute("viewBox", `0 0 ${ctx.w} ${ctx.h}`);
    measure();
  }
  addEventListener("resize", resize); resize();
  requestAnimationFrame(measure);
  document.fonts?.ready.then(measure);

  const center = new THREE.Vector3();
  let last = performance.now();
  function frame(now: number) {
    const dt = Math.min(.05, (now - last) / 1000); last = now;
    orbit.update(dt, v.autoRotate !== false && !ctx.selected);
    body.rotation.set(orbit.tilt, orbit.angle, 0);
    const worldPerPx = 2 * camera.position.z * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) / ctx.h / camera.zoom;
    const panelW = ctx.selected && ctx.w > 900 ? detail.offsetWidth + 24 : 0;
    const tx = -v.panelSide * panelW / 2 * worldPerPx;
    stage.position.x += (tx - stage.position.x) * Math.min(1, dt * 5);
    camera.zoom += (zoom - camera.zoom) * Math.min(1, dt * 6); camera.updateProjectionMatrix();
    v.update?.(ctx, now / 1000, dt);
    stage.updateMatrixWorld(true);
    if (composer) composer.render(); else renderer.render(scene, camera);

    // 标签布局：纵向跟随锚点，横向固定在人体两侧
    center.set(stage.position.x, 0, 0).project(camera);
    const cx = (center.x + 1) / 2 * ctx.w, scale = Math.min(1.15, Math.max(.7, ctx.h / 900)) * camera.zoom;
    const gap = v.labelGap * scale, minGap = v.labelMinGap ?? 64;
    const proj = labels.map(l => ({ l, p: project(l.key, body, camera, ctx.w, ctx.h) }));
    for (const side of [-1, 1]) {
      let prev = -1e9;
      proj.filter(x => x.l.side === side).sort((a, b) => a.p.y - b.p.y).forEach(({ l, p }) => {
        const ly = Math.max(p.y, prev + minGap); prev = ly;
        const edge = cx + side * gap;
        l.el.style.transform = `translate(${(side < 0 ? edge - l.w : edge).toFixed(1)}px, ${(ly - l.hgt / 2).toFixed(1)}px)`;
        const k = Math.min(1, Math.max(0, (p.facing + .15) / .5));
        const op = (.35 + .65 * k).toFixed(2);
        l.el.style.opacity = op; l.path.style.opacity = op; l.dot.style.opacity = (.15 + .85 * k).toFixed(2);
        l.path.setAttribute("d", `M ${p.x.toFixed(1)} ${p.y.toFixed(1)} L ${(edge - side * 30).toFixed(1)} ${ly.toFixed(1)} L ${edge.toFixed(1)} ${ly.toFixed(1)}`);
        for (const c of [l.dot, l.ring]) { c.setAttribute("cx", p.x.toFixed(1)); c.setAttribute("cy", p.y.toFixed(1)); }
      });
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
  return ctx;
}

export { THREE, METRICS };
