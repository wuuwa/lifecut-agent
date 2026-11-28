import { Maximize, Minus, RotateCcw, Square, X } from "lucide-react";
import { type CSSProperties, type PointerEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { saveValue, storeValue } from "./api";

export type Geometry = { x: number; y: number; width: number; height: number };
export type WindowState = { id: string; title: string; geometry: Geometry; minimized: boolean; maximized: boolean; z: number };
export const mobileQuery = "(max-width: 1023px)";

function constrain(geometry: Geometry, id: string): Geometry {
  const minW = id === "chat" ? 360 : 320, minH = id === "chat" ? 420 : 280;
  const width = Math.max(Math.min(window.innerWidth - 32, minW), Math.min(geometry.width, window.innerWidth - 32));
  const height = Math.max(Math.min(window.innerHeight - 170, minH), Math.min(geometry.height, window.innerHeight - 170));
  return {width, height, x: Math.max(16, Math.min(geometry.x, window.innerWidth - width - 16)),
    y: Math.max(72, Math.min(geometry.y, window.innerHeight - height - 94))};
}
function initialGeometry(id: string, count: number) {
  return constrain(id === "chat" ? {x: window.innerWidth - 450, y: 82, width: 420, height: 600}
    : {x: 26 + count * 36, y: 106 + count * 33, width: 480, height: 470}, id);
}
export function useWindows(owner: string, notice: (text: string) => void) {
  const storageKey = "lifecut-window-" + owner;
  const [windows, setWindows] = useState<WindowState[]>(() => storeValue(storageKey, []).map((w: WindowState) =>
    ({...w, geometry: constrain(w.geometry, w.id)})));
  const [mobile, setMobile] = useState(matchMedia(mobileQuery).matches);
  const triggers = useRef(new Map<string, HTMLElement>());
  const z = useRef(Math.max(100, ...windows.map(w => w.z)));

  useEffect(() => { saveValue(storageKey, windows); }, [storageKey, windows]);
  useEffect(() => {
    const resize = () => {
      setMobile(matchMedia(mobileQuery).matches);
      setWindows(items => items.map(w => ({...w, geometry: constrain(w.geometry, w.id)})));
    };
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, []);
  function open(id: string, title: string) {
    if (document.activeElement instanceof HTMLElement && !windows.some(w => w.id === id))
      triggers.current.set(id, document.activeElement);
    if (id !== "chat" && !windows.some(w => w.id === id) && windows.filter(w => w.id !== "chat").length >= 3) {
      notice("已打开三个详情窗口。关闭一个窗口或从底部切换。");
      return false;
    }
    const nextZ = ++z.current;
    setWindows(items => {
      const exists = items.find(w => w.id === id);
      return exists ? items.map(w => w.id === id ? {...w, minimized: false, z: nextZ} : w) :
        [...items, {id, title, z: nextZ, geometry: initialGeometry(id, items.length), maximized: false, minimized: false}];
    });
    return true;
  }
  function patch(id: string, delta: Partial<WindowState>) {
    setWindows(items => items.map(w => w.id === id ? {...w, ...delta,
      ...(delta.geometry ? {geometry: constrain(delta.geometry, id)} : {})} : w));
  }
  function activate(id: string) {
    if (windows.find(w => w.id === id)?.z !== Math.max(...windows.map(w => w.z))) patch(id, {z: ++z.current});
  }
  function close(id: string) {
    setWindows(items => items.filter(w => w.id !== id));
    requestAnimationFrame(() => {
      const trigger = triggers.current.get(id);
      (trigger?.isConnected ? trigger : document.querySelector<HTMLElement>("[data-chat-launcher]"))?.focus();
    });
  }
  return {windows, mobile, open, patch, activate, close};
}

export function Panel({win, mobile, inactive, children, patch, activate, close}: {
  win: WindowState; mobile: boolean; inactive: boolean; children: ReactNode;
  patch: (delta: Partial<WindowState>) => void; activate: () => void; close: () => void;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  const motion = useRef<{ start: Geometry; x: number; y: number; resize: boolean } | null>(null);
  const hidden = inactive || win.minimized;
  useEffect(() => {
    if (!hidden) title.current?.focus({preventScroll: true});
  }, [hidden]);
  function pointerStart(e: PointerEvent<HTMLElement>, resize = false) {
    if (mobile || win.maximized || e.button !== 0 || (e.target as HTMLElement).closest("button")) return;
    motion.current = {start: win.geometry, x: e.clientX, y: e.clientY, resize};
    e.currentTarget.setPointerCapture(e.pointerId);
    e.preventDefault();
  }
  function pointerMove(e: PointerEvent<HTMLElement>) {
    if (!motion.current) return;
    const {start, x, y, resize} = motion.current;
    const dx = e.clientX - x, dy = e.clientY - y;
    patch({geometry: resize ? {...start, width: start.width + dx, height: start.height + dy} :
      {...start, x: start.x + dx, y: start.y + dy}});
  }
  const clear = () => { motion.current = null; };
  const style: CSSProperties = mobile ? {} : win.maximized ? {zIndex: win.z} :
    {left: win.geometry.x, top: win.geometry.y, width: win.geometry.width, height: win.geometry.height, zIndex: win.z};
  return <section className={`window ${win.id === "chat" ? "window-chat" : ""} ${win.maximized ? "window-max" : ""}`}
    hidden={hidden} style={style} onPointerDown={activate} role="region" aria-labelledby={`win-${win.id}`}
    onKeyDown={event => { if (event.key === "Escape") close(); }}>
    <header className="window-head" onPointerDown={pointerStart} onPointerMove={pointerMove} onPointerUp={clear} onPointerCancel={clear}>
      <h2 id={`win-${win.id}`} tabIndex={-1} ref={title}><i />{win.title}</h2>
      <div className="window-controls">
        {!mobile && <>
          <button title="重置窗口位置" aria-label="重置窗口位置" onClick={() => patch({geometry: initialGeometry(win.id, 0), maximized: false})}><RotateCcw size={15}/></button>
          <button title="最小化" aria-label="最小化" onClick={() => {patch({minimized: true}); document.querySelector<HTMLElement>("[data-chat-launcher]")?.focus();}}><Minus size={17}/></button>
          <button title={win.maximized ? "还原" : "最大化"} aria-label={win.maximized ? "还原" : "最大化"} onClick={() => patch({maximized: !win.maximized})}>{win.maximized ? <Square size={15}/> : <Maximize size={15}/>}</button>
        </>}
        <button title="关闭窗口" aria-label={`关闭${win.title}`} onClick={close}><X size={19}/></button>
      </div>
    </header>
    <div className="window-body">{children}</div>
    {!mobile && !win.maximized && <div className="resize-handle" onPointerDown={e => pointerStart(e, true)} onPointerMove={pointerMove} onPointerUp={clear} onPointerCancel={clear}/>}
  </section>;
}
