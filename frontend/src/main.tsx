import { Activity, ArrowRight, ArrowUpRight, CalendarDays, ChartNoAxesCombined, ChevronRight, CircleHelp, CircleUserRound, Crosshair,
  Dumbbell, Layers3, LogIn, MessageCircle, Minus, Plus, RotateCcw, ScanLine, Sparkles, Utensils } from "lucide-react";
import { Component, type FormEvent, type PointerEvent, type ReactNode, Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, ApiError, type Bootstrap, convertReference, metricNames, metricUnits, offsetDay, type Ref, type Row, runNames, saveValue, showError,
  sideNames, storeValue } from "./api";
import { Account, Chat, type ComposerState, Intake, MetricPanel, type PanelActions, Plans, Review, useQuery } from "./panels";
import { Panel, useWindows } from "./windows";
import "./style.css";

const Human = lazy(() => import("./human"));
const pointerLabels = {height: [19,21,42,12], chest: [19,39,45,34], waist: [19,57,46,46], hips: [19,75,45,57],
  weight: [81,20,58,21], bmi: [81,35,56,31], body_fat: [81,50,55,44], arm: [81,65,62,46], leg: [81,80,56,75]} as const;
const corePanels = [
  {id: "chat", title: "主对话", label: "对话", icon: MessageCircle},
  {id: "metrics", title: "身体指标", label: "身体指标", icon: Activity},
  {id: "intake", title: "饮食记录", label: "饮食", icon: Utensils},
  {id: "plans", title: "当前方案", label: "方案", icon: Dumbbell},
  {id: "reviews", title: "周期复盘", label: "复盘", icon: ChartNoAxesCombined},
  {id: "account", title: "账户与档案", label: "账户", icon: CircleUserRound},
];

function Logo() { return <div className="brand"><span className="brand-mark"><Activity size={22}/></span><span>LifeCut</span></div>; }

function App() {
  const [boot, setBoot] = useState<Bootstrap>();
  const [pending, setPending] = useState(true);
  const [error, setError] = useState("");
  const [epoch, setEpoch] = useState(0);
  const bootRef = useRef<Bootstrap | undefined>(undefined);
  const refreshPending = useRef(0);
  const refresh = useCallback(() => {
    const sequence = ++refreshPending.current;
    return api<Bootstrap>("/bootstrap").then(data => {
      if (sequence !== refreshPending.current) return;
      bootRef.current = data; setBoot(data); setEpoch(e => e + 1); setError("");
    }).catch(e => {
      if (sequence !== refreshPending.current) return;
      if (e instanceof ApiError && e.status === 401) setBoot(undefined);
      else setError(showError(e));
    }).finally(() => { if (sequence === refreshPending.current) setPending(false); });
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const expire = () => {
      const owner = bootRef.current?.account.id;
      if (owner) {
        localStorage.removeItem("lifecut-input-" + owner);
        localStorage.removeItem("lifecut-pending-" + owner);
      }
      bootRef.current = undefined; setBoot(undefined);
    };
    window.addEventListener("lifecut-session-expired", expire);
    return () => window.removeEventListener("lifecut-session-expired", expire);
  }, []);
  const account = boot?.account.id;
  useEffect(() => {
    if (!account) return;
    let source: EventSource | undefined;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let sync: ReturnType<typeof setTimeout> | undefined;
    let last = bootRef.current?.snapshot_cursor ?? 0;
    function open() {
      if (!alive) return;
      source = new EventSource("/api/v1/events?after_event_id=" + last);
      source.onmessage = e => {
        const next = Number(e.lastEventId);
        if (next <= last) return;
        last = next;
        clearTimeout(sync);
        sync = setTimeout(() => {void refresh();}, 100);
      };
      const reconnect = () => {
        source?.close();
        clearTimeout(timer);
        timer = setTimeout(async () => {
          await refresh();
          if (!alive || !bootRef.current) return;
          last = bootRef.current.snapshot_cursor;
          open();
        }, 950);
      };
      source.onerror = reconnect;
      source.addEventListener("stream_error", reconnect);
    }
    function visible() {if (document.visibilityState === "visible") void refresh();}
    document.addEventListener("visibilitychange", visible);
    const clock = setInterval(visible, 45_000);
    open();
    return () => {alive = false;source?.close(); clearInterval(clock);clearTimeout(timer);clearTimeout(sync);
      document.removeEventListener("visibilitychange", visible);};
  }, [account, refresh]);

  async function logout() {
    try {
      await api("/auth/logout", {});
      refreshPending.current++;
      window.dispatchEvent(new Event("lifecut-session-expired"));
    } catch (e) {setError(showError(e));}
  }
  if (pending) return <div className="loading-screen"><Logo/><span>正在打开身体数据桌面…</span></div>;
  if (!boot) return <Login error={error} onLogin={refresh}/>;
  return <Desktop key={boot.account.id} boot={boot} epoch={epoch} refresh={refresh} onLogout={logout} externalError={error}/>;
}

function Login({onLogin, error: systemError}: {onLogin: () => Promise<void>; error: string}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); const form = new FormData(e.currentTarget);
    setPending(true);setError("");
    try {await api("/auth/login", {username: String(form.get("username")), password: String(form.get("password"))});await onLogin();}
    catch (e) {setError(showError(e));}
    finally {setPending(false);}
  }
  return <main className="login-page">
    <div className="login-visual" aria-hidden="true"><div className="login-orbit one"/><div className="login-orbit two"/><Silhouette/></div>
    <section className="login-card"><Logo/><div><p className="eyebrow">个人身体数据桌面</p><h1>进入 LifeCut</h1></div>
      <form className="detail-form" onSubmit={submit}>
        <label>用户名<input autoComplete="username" name="username" required maxLength={120}/></label>
        <label>密码<input autoComplete="current-password" name="password" type="password" required maxLength={512}/></label>
        {(error || systemError) && <p role="alert" className="error-line">{error || systemError}</p>}
        <button className="primary login-submit" disabled={pending}>{pending ? "正在登录…" : "登录"}<LogIn size={17}/></button>
      </form>
    </section>
  </main>;
}

function Desktop({boot, epoch, refresh, onLogout, externalError}: {boot: Bootstrap; epoch: number; refresh: () => void; onLogout: () => void; externalError: string}) {
  const owner = boot.account.id;
  const inputKey = "lifecut-input-" + owner;
  const pendingKey = "lifecut-pending-" + owner;
  const [notice, setNotice] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const notify = useCallback((value: string) => {
    setNotice(value); clearTimeout(timer.current);timer.current = setTimeout(() => setNotice(""), 4600);
  }, []);
  const wm = useWindows(owner, notify);
  const [composer, setComposer] = useState<ComposerState>(() => storeValue(inputKey, {text:""}));
  const [focusKey, setFocus] = useState(0);
  const [sides, setSides] = useState<Record<string,string>>(() => storeValue("lifecut-sides-" + owner, {}));
  const [activeMetric, setActiveMetric] = useState("");
  const [sending, setSending] = useState(false);
  const inFlight = useRef(false);
  const [sendError, setSendError] = useState("");
  const [viewportEnabled, setViewportEnabled] = useState(!wm.mobile);
  const filtered = wm.windows.filter(w => !w.minimized);
  const active = filtered.reduce((chosen, item) => !chosen || item.z > chosen.z ? item : chosen, filtered[0]);
  const runnable = boot.runs.find(r => r.state !== "waiting_input");
  const {data: miniFood} = useQuery<{days: any[]}>(`/meals?local_date=${boot.local_date}`, epoch);
  const {data: drafts} = useQuery<{items: Row[]}>("/drafts", epoch);
  useEffect(() => {saveValue(inputKey, composer);}, [inputKey, composer]);
  useEffect(() => {saveValue("lifecut-sides-" + owner, sides);}, [owner, sides]);
  useEffect(() => () => clearTimeout(timer.current), []);
  const applyComposer = (value: ComposerState) => {setComposer(value);setSendError("");};
  const send = async (text: string, references: Ref[] = [], reply_to_run_id?: string) => {
    if (inFlight.current || !text.trim()) return;
    const payload = {text: text.trim(), references, reply_to_run_id};
    const fingerprint = JSON.stringify(payload);
    const existing = storeValue<{fingerprint: string; id: string} | null>(pendingKey, null);
    const id = existing?.fingerprint === fingerprint ? existing.id : crypto.randomUUID();
    saveValue(pendingKey, {fingerprint, id});
    inFlight.current = true;setSending(true);setSendError("");
    try {
      await api("/messages", {...payload, client_message_id: id}, id);
      localStorage.removeItem(pendingKey);
      setComposer(cur => cur.text.trim() === payload.text || cur.reply === reply_to_run_id && reply_to_run_id ?
        {text: ""} : cur);
      refresh();
    } catch (e) {
      setSendError(navigator.onLine ? showError(e) : "当前离线，消息仍保留在输入框。联网后可再次发送。");
      throw e;
    } finally {inFlight.current = false;setSending(false);}
  };
  const actions: PanelActions = {
    refresh, notice: notify, open: wm.open, send,
    cite(row, text) {
      wm.open("chat", "主对话");
      setComposer(c => ({...c, text: text ?? c.text, ref: row.id ? {
        reference: convertReference(row), label: row.metric ? metricNames[row.metric] : row.food ?? (row.resource_type === "draft" ?
          "方案草稿" : row.resource_type === "review" ? "周期复盘" : "记录")
      } : undefined}));
      setFocus(k => k + 1);
    },
  };
  function openMetric(metric: string) {
    if (wm.open("metric-" + metric, metricNames[metric])) setActiveMetric(metric);
  }
  const latest = Object.values(boot.metrics ?? {}).flatMap(group => Object.values(group)).filter(Boolean)
    .sort((a,b) => (b.updated_at ?? "").localeCompare(a.updated_at ?? ""))[0];
  const food = miniFood?.days[0];
  const showIntro = !Object.values(boot.metrics).some(m => Object.keys(m).length) && !boot.profile.version;
  const dateLabel = new Intl.DateTimeFormat("zh-CN", {month:"long",day:"numeric",weekday:"long",timeZone:"UTC"})
    .format(new Date(boot.local_date + "T12:00:00Z"));
  return <div className="desktop">
    <header className="topbar"><Logo/><div className="top-right">
      <span className="top-date"><CalendarDays size={15}/>{dateLabel}</span>
      <button className="account-button" aria-label="打开账户" onClick={() => wm.open("account","账户与档案")}>
        <CircleUserRound size={18}/><span>{boot.profile.name ?? boot.account.username}</span></button>
    </div></header>
    <main className="workspace">
      <div className="workspace-title"><div>
        <h1>身体数据桌面</h1><p>{showIntro ? "先记录一次测量，或从今天的一餐开始。" : latest?.local_date ? `最近一次测量 · ${latest.local_date}` : "记录与查看你的身体测量。"}</p>
      </div><button className="outline" onClick={() => wm.open("metrics","身体指标")}><Layers3 size={16}/>全部指标</button></div>
      <div className="workspace-grid">
        <Scene boot={boot} sides={sides} activeMetric={activeMetric} openMetric={openMetric} enabled={viewportEnabled}
          mobile={wm.mobile} changeEnabled={setViewportEnabled}/>
        <aside className="sidebar" aria-label="快捷入口和状态">
          <section className="side-card quick"><span className="side-icon"><Sparkles size={19}/></span>
            <h2>从一句话开始</h2><p>记录身体数据、补记饮食，或调整这一周的训练安排。</p>
            <button className="primary" data-chat-launcher onClick={() => wm.open("chat","主对话")}>
              <MessageCircle size={17}/>打开对话<ArrowRight size={16}/>
            </button>
          </section>
          <section className="side-card today"><div className="aside-heading"><span><Utensils size={16}/>今日饮食</span><button className="icon-btn"
            aria-label="打开饮食" onClick={() => wm.open("intake","饮食记录")}><ArrowUpRight size={16}/></button></div>
            <div className="today-value">{food?.totals.kcal != null ? Math.round(food.totals.kcal).toLocaleString("zh-CN") : "—"} <small>kcal</small></div>
            <p>{food?.item_count ? `已记录摄入 · ${food.item_count} 项${food.estimated ? " · 含估算" : ""}${food.missing_count ? ` · ${food.missing_count} 项待补` : ""}` : "今日未记录饮食"}</p>
          </section>
          <section className="side-card routine"><div className="aside-heading"><span><Dumbbell size={17}/>运动方案</span><button className="icon-btn"
            aria-label="打开方案" onClick={() => wm.open("plans","当前方案")}><ArrowUpRight size={16}/></button></div>
            <p>{boot.plans.workout.current ? `正式 v${boot.plans.workout.current.plan.schedule_version}` :
              drafts?.items.some(r => r.kind === "workout") ? "草稿等待采用" : "暂无生效方案"}</p>
            {boot.reminders.length > 0 && <button className="reminder-link" onClick={() => wm.open("reviews","周期复盘")}>
              <CalendarDays size={15}/>上周复盘待处理<ChevronRight size={15}/></button>}
          </section>
        </aside>
      </div>
    </main>
    <footer className="dock-shell">
      {wm.windows.some(w => w.minimized || w.id.startsWith("metric-")) && <div className="window-strip" aria-label="打开的详情窗口">
        {wm.windows.filter(w => w.minimized || w.id.startsWith("metric-")).map(w => <button key={w.id} className="outline compact"
          onClick={() => wm.open(w.id,w.title)}>{w.minimized && <Minus size={12}/>} {w.title}</button>)}
      </div>}
      <nav className="dock" aria-label="工作台入口">{corePanels.map(({id,title,label,icon: Icon}) => {
        const selected = filtered.some(w => w.id === id && (!wm.mobile || w.id === active?.id));
        const count = id === "chat" ? boot.runs.length : id === "plans" ? drafts?.items.length : id === "reviews" ? boot.reminders.length : undefined;
        return <button key={id} aria-label={title} data-chat-launcher={id === "chat" ? "" : undefined}
          aria-pressed={selected} className={selected ? "dock-selected" : undefined} onClick={() => wm.open(id,title)}>
          <span className="dock-icon"><Icon size={20}/>{!!count && <i/>}</span><span>{label}</span></button>;
      })}</nav>
      <div className="dock-status"><span className={runnable ? "indicator active" : "indicator"}/>
        {runnable ? runNames[runnable.state] : "记录已连接"}</div>
    </footer>
    {wm.windows.map(w => <Panel key={w.id} win={w} mobile={wm.mobile} inactive={wm.mobile && active?.id !== w.id}
      patch={delta => wm.patch(w.id,delta)} activate={() => wm.activate(w.id)} close={() => wm.close(w.id)}>
      {w.id === "chat" && <Chat boot={boot} epoch={epoch} actions={actions} composer={composer} setComposer={applyComposer}
        sending={sending} sendError={sendError} focusKey={focusKey}/>}
      {w.id === "metrics" && <div className="details"><div className="section-heading"><h3>身体指标</h3>
        <button className="subtle" onClick={() => wm.open("metric-weight","体重")}><Plus size={16}/>记录体重</button></div>
        {Object.keys(metricNames).map(key => <button className="metric-list-item" key={key} onClick={() => openMetric(key)}>
          <span>{metricNames[key]}{["arm","leg"].includes(key) ? ` · ${sideNames[sides[key] ?? "unspecified"]}` : ""}</span>
          <span>{boot.metrics[key]?.[sides[key] ?? "unspecified"] ?
            `${boot.metrics[key][sides[key] ?? "unspecified"].value} ${metricUnits[key]}` : "未记录"}<ChevronRight size={16}/></span></button>)}
      </div>}
      {w.id.startsWith("metric-") && <MetricPanel metric={w.id.slice(7)} boot={boot} epoch={epoch} actions={actions}
        side={sides[w.id.slice(7)] ?? "unspecified"} setSide={side => setSides(old => ({...old,[w.id.slice(7)]:side}))}/>}
      {w.id === "intake" && <Intake boot={boot} epoch={epoch} actions={actions}/>}
      {w.id === "plans" && <Plans boot={boot} epoch={epoch} actions={actions}/>}
      {w.id === "reviews" && <Review boot={boot} epoch={epoch} actions={actions}/>}
      {w.id === "account" && <Account boot={boot} epoch={epoch} actions={actions} onLogout={onLogout}/>}
    </Panel>)}
    {(notice || externalError) && <div className="toast" role="status">{notice || externalError}</div>}
  </div>;
}

function Silhouette() {
  return <div className="silhouette" aria-hidden="true">
    <div className="sil-head"/><div className="sil-neck"/><div className="sil-torso"/>
    <div className="sil-arm left"/><div className="sil-arm right"/><div className="sil-leg left"/><div className="sil-leg right"/>
  </div>;
}
class SceneBoundary extends Component<{children: ReactNode; onError: () => void}, {failed: boolean}> {
  state = {failed: false};
  static getDerivedStateFromError() {return {failed: true};}
  componentDidCatch() {this.props.onError();}
  render() {return this.state.failed ? <Silhouette/> : this.props.children;}
}
function Scene({boot, sides, activeMetric, openMetric, enabled, mobile, changeEnabled}: {boot: Bootstrap;
  sides: Record<string,string>; activeMetric: string; openMetric: (metric: string) => void; enabled: boolean; mobile: boolean;
  changeEnabled: (value: boolean) => void}) {
  const [angle, setAngle] = useState(-.11), [tilt, setTilt] = useState(0), [zoom, setZoom] = useState(1);
  const [fallback, setFallback] = useState(false);
  const runner = useRef<{x: number;y: number;angle: number;tilt: number} | null>(null);
  const rotate = enabled && !fallback;
  const scale = (amount: number) => setZoom(v => Math.min(1.45,Math.max(.72,v + amount)));
  useEffect(() => {
    if (enabled) {
      try {
        const test = document.createElement("canvas").getContext("webgl2");
        if (!test) setFallback(true);
        else test.getExtension("WEBGL_lose_context")?.loseContext();
      } catch {setFallback(true);}
    }
  }, [enabled]);
  function start(e: PointerEvent<HTMLDivElement>) {
    if (!rotate || e.button !== 0) return;
    runner.current = {x: e.clientX,y:e.clientY,angle,tilt}; e.currentTarget.setPointerCapture(e.pointerId);
  }
  function move(e: PointerEvent<HTMLDivElement>) {
    if (!runner.current) return;
    const r = runner.current;
    setAngle(r.angle + (e.clientX-r.x)*.012);
    setTilt(Math.min(.35,Math.max(-.35,r.tilt + (e.clientY-r.y)*.008)));
  }
  return <section className="scene" aria-label="通用人体示意与身体指标">
    <div className="scene-head"><span><ScanLine size={16}/>人体示意</span>
      <span className="scene-mode"><i/>{rotate ? "三维视图" : "静态视图"}</span></div>
    <div className="scene-center">
      <div className="scene-axis vertical"/><div className="scene-axis horizontal"/><div className="arc outer"/><div className="arc inner"/>
      <div className="pedestal"/>
      <div className={`human-stage ${rotate ? "rotatable" : ""}`} onPointerDown={start} onPointerMove={move}
        onPointerUp={() => {runner.current=null;}} onPointerCancel={() => {runner.current=null;}}
        onDoubleClick={() => {setAngle(0);setTilt(0);setZoom(1);}}>
        {rotate ? <SceneBoundary onError={() => setFallback(true)}><Suspense fallback={<Silhouette/>}>
          <Human angle={angle} tilt={tilt} zoom={zoom} onFallback={() => setFallback(true)}/></Suspense></SceneBoundary> : <Silhouette/>}
      </div>
      <svg className="leader-lines" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        {Object.entries(pointerLabels).map(([key, [x,y,dx,dy]]) =>
          <g key={key} className={activeMetric === key ? "leader-active" : undefined}>
            <polyline points={`${x},${y} ${x < 50 ? x+12 : x-12},${y} ${dx},${dy}`}/>
            <circle cx={dx} cy={dy} r=".38"/></g>)}
      </svg>
      <div className="scene-labels">{Object.entries(pointerLabels).map(([key,[x,y]]) => {
        const side = sides[key] ?? "unspecified", row = boot.metrics[key]?.[side];
        return <button key={key} className={`metric-point ${x > 50 ? "point-right" : "point-left"} ${activeMetric === key ? "point-active" : ""}`}
          style={{"--point-x": x+"%","--point-y":y+"%"} as React.CSSProperties} onClick={() => openMetric(key)}>
          <span>{metricNames[key]}{["arm","leg"].includes(key) && <small> · {sideNames[side]}</small>}</span>
          <strong>{row ? <>{row.value} <small>{metricUnits[key]}</small></> : "未记录"}</strong>
          {row && <em>{row.local_date}{key === "bmi" ? " · 计算值" : key === "body_fat" ? " · " + row.source : ""}</em>}
        </button>;
      })}</div>
    </div>
    <div className="scene-footer"><span><CircleHelp size={14}/>{rotate ? "拖动旋转 · 双击复位" : fallback ? "三维不可用 · 可访问全部指标" : "通用人体示意"}</span>
      {rotate ? <div className="scene-controls">
        <button aria-label="缩小人体" title="缩小" onClick={() => scale(-.13)}><Minus size={15}/></button>
        <button aria-label="放大人体" title="放大" onClick={() => scale(.13)}><Plus size={15}/></button>
        <button aria-label="恢复正面视角" title="恢复正面" onClick={() => {setAngle(0);setTilt(0);setZoom(1);}}><RotateCcw size={15}/></button>
        <button aria-label="旋转人体" title="旋转人体" onClick={() => setAngle(a => a + Math.PI/6)}><Crosshair size={15}/></button>
      </div> : mobile && !fallback ? <button className="subtle compact" onClick={() => changeEnabled(true)}>开启三维</button> : null}
    </div>
  </section>;
}

createRoot(document.getElementById("root")!).render(<App/>);
