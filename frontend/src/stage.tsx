import { Pause, Play, RotateCcw, ScanLine } from "lucide-react";
import { Component, type CSSProperties, type PointerEvent, type ReactNode, Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { type Bootstrap, metricNames, metricUnits, sideNames } from "./api";
import { bodyAnchors, type BodyMetric } from "./body-map";

const Human = lazy(() => import("./human"));
const keys = Object.keys(bodyAnchors) as BodyMetric[];
const stillImage = import.meta.env.BASE_URL + "models/makehuman-d2-front.png";
const embers = Array.from({length: 27}, (_, index) => ({
  x: 8 + ((index * 41) % 85),
  y: 12 + ((index * 23) % 78),
  size: 2 + (index % 3),
  duration: 3 + (index % 6) * .28,
  delay: -.19 * (index % 14),
  drift: (index % 7 - 3) * 6,
}));

export type BodyView = {yaw: number; tilt: number; zoom: number; interacting: boolean};
const initialView = (): BodyView => ({yaw: 0, tilt: 0, zoom: 1, interacting: false});
type Point = {x: number; y: number};

export function StillBody() {
  return <img className="d2-fallback" src={stillImage} alt="" draggable={false}/>;
}

class SceneBoundary extends Component<{children: ReactNode; onError: () => void}, {failed: boolean}> {
  state = {failed: false};
  static getDerivedStateFromError() {return {failed: true};}
  componentDidCatch() {this.props.onError();}
  render() {return this.state.failed ? null : this.props.children;}
}

export function Stage({boot, sides, selected, openMetric, closeDetail, mobile, reducedMotion, covered}: {
  boot: Bootstrap; sides: Record<string,string>; selected?: string; openMetric: (metric: string) => void;
  closeDetail: () => void; mobile: boolean; reducedMotion: boolean; covered: boolean;
}) {
  const [mobile3d, setMobile3d] = useState(false);
  const requested = !mobile || mobile3d;
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [paused, setPaused] = useState(false);
  const [hidden, setHidden] = useState(() => document.hidden);
  const [interacting, setInteracting] = useState(false);
  const overlay = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const view = useRef<BodyView>(initialView());
  const requestDraw = useRef<(() => void) | null>(null);
  const pointers = useRef(new Map<number, Point>());
  const drag = useRef<{x: number; y: number; yaw: number; tilt: number} | null>(null);
  const pinch = useRef<{distance: number; zoom: number} | null>(null);
  const live = requested && !failed && loaded;
  const effectsActive = !paused && !hidden && !covered && !reducedMotion;
  const autoRotate = live && effectsActive && !interacting;
  const fallback = useCallback(() => setFailed(true), []);
  const ready = useCallback(() => setLoaded(true), []);

  useEffect(() => {
    const update = () => setHidden(document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  useEffect(() => {
    if (!requested) setLoaded(false);
  }, [requested]);
  useEffect(() => {
    if (live) return;
    pointers.current.clear();
    drag.current = null;
    pinch.current = null;
    view.current.interacting = false;
    setInteracting(false);
  }, [live]);
  useEffect(() => {
    const root = canvas.current;
    if (!live || !root) return;
    function wheel(event: WheelEvent) {
      if (event.deltaY === 0) return;
      event.preventDefault();
      const scale = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 140 : 1;
      const delta = Math.max(-140, Math.min(140, event.deltaY * scale));
      view.current.zoom = Math.max(.77, Math.min(1.33, view.current.zoom * Math.exp(-delta * .0014)));
      requestDraw.current?.();
    }
    root.addEventListener("wheel", wheel, {passive:false});
    return () => root.removeEventListener("wheel", wheel);
  }, [live]);
  useEffect(() => {
    if (!requested || failed) return;
    try {
      const gl = document.createElement("canvas").getContext("webgl2");
      if (!gl) fallback();
      else gl.getExtension("WEBGL_lose_context")?.loseContext();
    } catch {fallback();}
  }, [requested, failed, fallback]);

  useEffect(() => {
    const root = overlay.current;
    if (!root || live) return;
    function draw() {
      if (!root) return;
      const width = root.clientWidth, height = root.clientHeight;
      const scale = height * .81 * 184 / 670;
      for (const key of keys) {
        const label = root.querySelector<HTMLElement>(`[data-anchor="${key}"]`)!;
        const line = root.querySelector<SVGGElement>(`[data-line="${key}"]`)!;
        const [ax, ay] = bodyAnchors[key].point;
        const x = width / 2 + ax * scale, y = height / 2 - ay * scale;
        const sx = label.offsetLeft, sy = label.offsetTop;
        label.style.setProperty("--facing", "1");
        line.style.opacity = "1";
        line.querySelector("path")?.setAttribute("d", `M${sx},${sy} H${(x + sx) / 2} L${x},${y}`);
        line.querySelector("circle")?.setAttribute("cx", String(x));
        line.querySelector("circle")?.setAttribute("cy", String(y));
      }
    }
    const observer = new ResizeObserver(draw);
    observer.observe(root);
    draw();
    return () => observer.disconnect();
  }, [live]);

  function reset() {
    Object.assign(view.current, initialView());
    requestDraw.current?.();
  }
  function beginGesture() {
    const [first, second] = pointers.current.values();
    drag.current = null;
    pinch.current = null;
    if (second) {
      pinch.current = {distance: Math.max(1, Math.hypot(first.x - second.x, first.y - second.y)), zoom: view.current.zoom};
    } else if (first) {
      drag.current = {...first, yaw: view.current.yaw, tilt: view.current.tilt};
    }
    view.current.interacting = !!first;
    setInteracting(!!first);
  }
  function start(e: PointerEvent<HTMLDivElement>) {
    if (!live || e.button !== 0 || pointers.current.size >= 2) return;
    pointers.current.set(e.pointerId, {x:e.clientX, y:e.clientY});
    beginGesture();
  }
  function move(e: PointerEvent<HTMLDivElement>) {
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.set(e.pointerId, {x:e.clientX, y:e.clientY});
    if (pinch.current) {
      const [a, b] = pointers.current.values();
      const distance = Math.hypot(a.x - b.x, a.y - b.y);
      view.current.zoom = Math.max(.77, Math.min(1.33, pinch.current.zoom * distance / pinch.current.distance));
    } else {
      const from = drag.current;
      if (!from || Math.hypot(e.clientX - from.x, e.clientY - from.y) < 4) return;
      view.current.yaw = from.yaw + (e.clientX - from.x) * .014;
      view.current.tilt = Math.max(-.38, Math.min(.38, from.tilt + (e.clientY - from.y) * .009));
    }
    requestDraw.current?.();
  }
  function end(e: PointerEvent<HTMLDivElement>) {
    if (pointers.current.delete(e.pointerId)) beginGesture();
  }
  return <section className="stage-shell" aria-label="人体示意与身体指标">
    <div className="stage-heading"><span>身体地图</span><p>点击指标，查看记录与趋势</p></div>
    <div className="stage-atmosphere" aria-hidden="true"><i/><i/><i/></div>
    <div className="body-stage" data-renderer={live ? "3d" : "static"} data-effects-active={effectsActive}>
      <div className="model-halo" aria-hidden="true">
        <div/><div/><div/><i className="halo-ripple"/><i className="halo-ripple"/><i className="halo-ripple"/>
      </div>
      <div className="stage-scan" aria-hidden="true"/>
      <div className={live ? "body-canvas body-rotatable" : "body-canvas"} ref={canvas}
        onPointerDown={start} onPointerMove={move} onPointerUp={end} onPointerCancel={end} onPointerLeave={end}>
        {!live && <div className="body-still" onClick={closeDetail}><StillBody/></div>}
        {requested && !failed && <SceneBoundary onError={fallback}><Suspense fallback={null}>
          <Human view={view} requestDraw={requestDraw} autoRotate={autoRotate} selected={selected} overlay={overlay}
            onPick={metric => {
              overlay.current?.querySelector<HTMLElement>('[data-anchor="' + metric + '"]')?.focus({preventScroll:true});
              openMetric(metric);
            }} onBlank={closeDetail} onReady={ready} onFallback={fallback} reducedMotion={reducedMotion}/>
        </Suspense></SceneBoundary>}
      </div>
      <div className="stage-embers" aria-hidden="true">
        {embers.map(({x, y, size, duration, delay, drift}, index) => <i key={index} style={{
          left: x + "%", top: y + "%", width: size, height: size,
          "--ember-duration": duration + "s", "--ember-delay": delay + "s", "--ember-drift": drift + "px",
        } as CSSProperties}/>)}
      </div>
      <div className="body-overlay" ref={overlay}>
        <svg className="body-lines" aria-hidden="true">
          {keys.map(key => <g key={key} data-line={key} className={selected === key ? "line-selected" : undefined}>
            <path/><circle r="3"/></g>)}
        </svg>
        {keys.map(key => {
          const anchor = bodyAnchors[key], side = sides[key] ?? "unspecified", row = boot.metrics[key]?.[side];
          return <button className={`body-label lane-${anchor.lane}`} key={key} data-anchor={key}
            style={{top: anchor.top + "%"}} aria-label={metricNames[key] + (row ? " " + row.value + " " + metricUnits[key] : " 未记录")}
            title={row ? (key === "height" ? "基础资料" : "最近记录：" + row.local_date) : "点击添加"}
            aria-pressed={selected === key} onClick={() => openMetric(key)}>
            <span className="body-label-name"><i/>{metricNames[key]}{key === "height" && <small>基础</small>}{["leg","arm"].includes(key) && side !== "unspecified" && <small>{sideNames[side]}</small>}</span>
            <strong>{row ? <>{Number(row.value.toFixed(1))}<small>{metricUnits[key]}</small></> : <em>未记录</em>}</strong>
            {row && <span className="body-label-meta">{key === "height" ? "基础资料" : row.local_date?.slice(5)}
              {key === "bmi" ? " · 计算值" : key === "body_fat" && row.source ? " · " + row.source : ""}</span>}
          </button>;
        })}
      </div>
    </div>
    <p className="stage-disclaimer">人体为示意，不代表实际体型</p>
    <div className="stage-tools" aria-label="人体视图">
      {live && <button className="reset-view" aria-label="重置人体视角" title="重置人体视角" onClick={reset}><RotateCcw size={14}/></button>}
      {live && !reducedMotion ?
        <button className="motion-toggle" aria-label={paused ? "恢复舞台动效" : "暂停舞台动效"}
          title={paused ? "恢复舞台动效" : "暂停舞台动效"} onClick={() => setPaused(value => !value)}
          onKeyDown={e => {
            if (e.key === "Home") {e.preventDefault(); reset();}
          }}>
          {paused ? <Play size={13}/> : <Pause size={13}/>}<span>3D 视图</span>
        </button> :
        <span><ScanLine size={15}/>{live ? "3D 视图" : failed ? "静态示意 · 3D 不可用" : "静态示意"}</span>}
      {live && mobile && <button className="view-toggle" onClick={() => {setMobile3d(false);reset();}}>静态</button>}
      {!live && mobile && !failed && <button className="view-toggle" disabled={requested} onClick={() => setMobile3d(true)}>
        {requested ? "加载 3D…" : "开启 3D"}</button>}
    </div>
  </section>;
}
