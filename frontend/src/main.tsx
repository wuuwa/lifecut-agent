import { Activity, CalendarDays, ChartNoAxesCombined, ChevronRight, CircleUserRound, Clock3,
  Dumbbell, LogIn, MessageCircle, Utensils, X, Zap } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, ApiError, type Bootstrap, convertReference, displayName, metricNames, metricUnits, type Ref, type Row,
  runNames, saveValue, showError, sideNames, storeValue } from "./api";
import { Account, ActiveRuns, ChatHistory, CommandInput, type ComposerState, Intake, MetricPanel, type PanelActions, Plans, Review } from "./panels";
import { Stage, StillBody } from "./stage";
import { Dashboard } from "./dashboard";
import "./style.css";

const dock = [
  {id: "chat", title: "主对话", label: "对话", icon: MessageCircle},
  {id: "metrics", title: "身体指标", label: "指标", icon: Activity},
  {id: "intake", title: "饮食记录", label: "饮食", icon: Utensils},
  {id: "plans", title: "当前方案", label: "方案", icon: Dumbbell},
  {id: "reviews", title: "周期复盘", label: "复盘", icon: ChartNoAxesCombined},
  {id: "account", title: "账户与档案", label: "账户", icon: CircleUserRound},
];

function Logo() {
  return <div className="brand"><span className="brand-mark"><Zap size={19}/></span><span>LifeCut</span></div>;
}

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
    <div className="login-visual" aria-hidden="true"><div className="login-orbit one"/><div className="login-orbit two"/><div className="login-figure"><StillBody/></div></div>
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

function useMedia(query: string) {
  const [matches, setMatches] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const media = matchMedia(query);
    const update = () => setMatches(media.matches);
    media.addEventListener("change", update);
    update();
    return () => media.removeEventListener("change", update);
  }, [query]);
  return matches;
}

function Desktop({boot, epoch, refresh, onLogout, externalError}: {
  boot: Bootstrap; epoch: number; refresh: () => void; onLogout: () => void; externalError: string;
}) {
  const owner = boot.account.id, inputKey = "lifecut-input-" + owner, pendingKey = "lifecut-pending-" + owner;
  const [notice, setNotice] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const notify = useCallback((value: string) => {
    setNotice(value);clearTimeout(timer.current);timer.current = setTimeout(() => setNotice(""), 4400);
  }, []);
  const [surface, setSurface] = useState<string>();
  const [details, setDetails] = useState<Record<string, string>>({});
  const [lastDetail, setLastDetail] = useState<string>();
  const [metricEdits, setMetricEdits] = useState<Record<string, {row: Row}>>({});
  const [composer, setComposer] = useState<ComposerState>(() => storeValue(inputKey, {text:""}));
  const [sides, setSides] = useState<Record<string,string>>(() => storeValue("lifecut-sides-" + owner, {}));
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState("");
  const [historyMounted, setHistoryMounted] = useState(false);
  const [taskMounted, setTaskMounted] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const taskTitle = useRef<HTMLHeadingElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const workspace = useRef<HTMLDivElement>(null);
  const dockBar = useRef<HTMLDivElement>(null);
  const inFlight = useRef(false);
  const mobile = useMedia("(max-width: 1023px)");
  const reducedMotion = useMedia("(prefers-reduced-motion: reduce)");
  const activeDetail = surface && surface in details ? surface : undefined;
  const chatOpen = surface === "chat", tasksOpen = surface === "tasks";
  const runnable = boot.runs.find(r => r.state === "running") ?? boot.runs[0];
  const dateLabel = new Intl.DateTimeFormat("zh-CN", {month:"long",day:"numeric",weekday:"long",timeZone:"UTC"})
    .format(new Date(boot.local_date + "T12:00:00Z"));

  useEffect(() => {saveValue(inputKey, composer);}, [inputKey, composer]);
  useEffect(() => {saveValue("lifecut-sides-" + owner, sides);}, [owner, sides]);
  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => {
    const root = workspace.current, bar = dockBar.current;
    if (!root || !bar) return;
    function viewport() {
      const visible = window.visualViewport;
      root?.style.setProperty("--keyboard-inset", mobile && visible ?
        Math.max(0, window.innerHeight - visible.height - visible.offsetTop) + "px" : "0px");
      root?.style.setProperty("--visible-height", visible ? visible.height + "px" : "100dvh");
    }
    const observer = new ResizeObserver(() => root.style.setProperty("--dock-height", bar.offsetHeight + "px"));
    observer.observe(bar);
    window.visualViewport?.addEventListener("resize", viewport);
    window.visualViewport?.addEventListener("scroll", viewport);
    viewport();
    return () => {
      observer.disconnect();
      window.visualViewport?.removeEventListener("resize", viewport);
      window.visualViewport?.removeEventListener("scroll", viewport);
    };
  }, [mobile]);

  function focusInput() {input.current?.focus({preventScroll: true});}
  function openChat() {
    if (!chatOpen && document.activeElement instanceof HTMLElement &&
        !document.activeElement.closest(".detail-drawer, .chat-drawer, .task-drawer"))
      opener.current = document.activeElement;
    setHistoryMounted(true);
    setSurface("chat");
  }
  function openDetail(id: string, name: string, edit?: Row) {
    const trigger = document.activeElement;
    opener.current = trigger instanceof HTMLElement && trigger.matches("button") &&
      !trigger.closest(".detail-drawer,.chat-drawer,.task-drawer") ? trigger :
      document.querySelector<HTMLElement>(id.startsWith("metric-") ? '[data-anchor="' + id.slice(7) + '"]' : '[data-dock="' + id + '"]');
    setDetails(old => id in old ? old : {...old,[id]:name});
    if (edit) {
      if (edit.side) setSides(old => ({...old,[id.slice(7)]:edit.side}));
      setMetricEdits(old => ({...old,[id]:{row:edit}}));
    }
    setLastDetail(id);
    setSurface(id);
    requestAnimationFrame(() => {
      if (!title.current?.closest("[inert]")) title.current?.focus({preventScroll: true});
    });
    return true;
  }
  function openMetric(key: string) {openDetail("metric-" + key, metricNames[key]);}
  function dismiss() {
    if (!surface) return;
    setSurface(undefined);
    const target = opener.current;
    requestAnimationFrame(() => {
      if (workspace.current?.querySelector(".d2-drawer[data-open='true']")) return;
      if (target?.isConnected && target !== input.current && !target.closest("[hidden],[inert]") && target !== document.body)
        target.focus({preventScroll: true});
      else document.querySelector<HTMLElement>('[data-dock="' + (tasksOpen ? "tasks" : "chat") + '"]')?.focus({preventScroll: true});
    });
  }
  function closeDetail() {if (activeDetail) dismiss();}
  useEffect(() => {
    function escape(e: KeyboardEvent) {
      if (e.key === "Escape" && !e.defaultPrevented && !e.isComposing && surface) {e.preventDefault();dismiss();}
    }
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  });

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
      setComposer(cur => cur.text.trim() === payload.text || (cur.reply === reply_to_run_id && reply_to_run_id) ?
        {text: ""} : cur);
      refresh();
    } catch (e) {
      setSendError(navigator.onLine ? showError(e) : "当前离线，消息仍保留在输入框。联网后可再次发送。");
      throw e;
    } finally {inFlight.current = false;setSending(false);}
  };
  const actions: PanelActions = {
    refresh, notice: notify, open: openDetail, send,
    cite(row, text) {
      openChat();
      const heightBasis = row.unit === metricUnits.bmi ? row.height_source as Row | undefined : undefined;
      setComposer(c => ({...c, text: text ?? c.text, ref: row.id ? {
        reference: convertReference(row),
        related: heightBasis ? [convertReference(heightBasis)] : undefined,
        label: heightBasis ? "BMI（体重和身高）" : displayName(row),
      } : undefined}));
      requestAnimationFrame(focusInput);
    },
  };
  const applyComposer = (value: ComposerState) => {setComposer(value);setSendError("");};
  return <div className={"d2-desktop" + (activeDetail ? " has-detail" : "") + (chatOpen ? " chat-open" : "")} ref={workspace}>
    <header className="topbar"><Logo/>
      <div className="thermal-legend"><span>人体示意</span><i aria-hidden="true"/></div>
      <div className="top-right">
        <span className="top-date"><CalendarDays size={15}/>{dateLabel}</span>
        <button className="account-button" aria-label="打开账户档案" onClick={() => openDetail("account","账户与档案")}>
          <CircleUserRound size={18}/><span>{boot.profile.name ?? boot.account.username}</span></button>
      </div>
    </header>
    <main className="d2-workspace" onClick={e => {if (e.target === e.currentTarget) closeDetail();}}>
      <h1 className="sr-only">身体数据桌面</h1>
      <Stage boot={boot} sides={sides} selected={activeDetail?.startsWith("metric-") ? activeDetail.slice(7) : undefined}
        openMetric={openMetric} closeDetail={closeDetail} mobile={mobile} reducedMotion={reducedMotion} covered={!!surface}/>
      <Dashboard boot={boot} epoch={epoch} open={openDetail} openMetric={openMetric} concealed={Boolean(activeDetail) && !mobile}/>
    </main>
    <div className="drawer-backdrop" data-open={mobile && !!surface} aria-hidden="true" onClick={dismiss}/>
    <aside className="d2-drawer detail-drawer" id="detail-drawer" data-open={!!activeDetail} inert={!activeDetail} aria-labelledby="detail-title">
      <header className="drawer-head"><h2 id="detail-title" ref={title} tabIndex={-1}>{lastDetail && details[lastDetail]}</h2>
        <button type="button" className="icon-btn" aria-label="收起详情" onClick={dismiss}><X size={20}/></button></header>
      <div className="drawer-body">
        {Object.keys(details).map(id => <section key={id} hidden={id !== lastDetail}>
          {id === "metrics" && <div className="details metrics-list">
            {Object.keys(metricNames).map(key => <button className="metric-list-item" key={key} onClick={() => openMetric(key)}>
              <span>{metricNames[key]}{["arm","leg"].includes(key) ? " · " + sideNames[sides[key] ?? "unspecified"] : ""}</span>
              <span>{boot.metrics[key]?.[sides[key] ?? "unspecified"] ?
                boot.metrics[key][sides[key] ?? "unspecified"].value + " " + metricUnits[key] : "未记录"}<ChevronRight size={16}/></span>
            </button>)}
          </div>}
          {id.startsWith("metric-") && <SidedMetric metric={id.slice(7)} boot={boot} epoch={epoch} actions={actions}
            side={sides[id.slice(7)] ?? "unspecified"} setSide={side => setSides(old => ({...old,[id.slice(7)]:side}))}
            editRequest={metricEdits[id]}/>}
          {id === "intake" && <Intake boot={boot} epoch={epoch} actions={actions}/>}
          {id === "plans" && <Plans boot={boot} epoch={epoch} actions={actions}/>}
          {id === "reviews" && <Review boot={boot} epoch={epoch} actions={actions}/>}
          {id === "account" && <Account boot={boot} epoch={epoch} actions={actions} onLogout={onLogout}/>}
        </section>)}
      </div>
    </aside>
    <section className="d2-drawer chat-drawer" id="chat-drawer" data-open={chatOpen} inert={!chatOpen} aria-labelledby="chat-title">
      <header className="drawer-head"><h2 id="chat-title">主对话</h2>
        <button type="button" className="icon-btn" aria-label="收起对话" onClick={dismiss}><X size={20}/></button></header>
      {historyMounted && <ChatHistory boot={boot} epoch={epoch} actions={actions} composer={composer}
        setComposer={applyComposer} sending={sending} open={chatOpen} focusInput={focusInput}/>}
    </section>
    <aside className="d2-drawer task-drawer" id="task-drawer" data-open={tasksOpen} inert={!tasksOpen} aria-labelledby="task-title">
      <header className="drawer-head"><h2 tabIndex={-1} id="task-title" ref={taskTitle}>后台任务</h2>
        <button type="button" className="icon-btn" aria-label="收起后台任务" onClick={dismiss}><X size={20}/></button></header>
      {taskMounted && <ActiveRuns runs={boot.runs} epoch={epoch} actions={actions}/>}
    </aside>
    <footer className="d2-bottom">
      <div className="bottom-inner" ref={dockBar}>
        <CommandInput composer={composer} setComposer={applyComposer} sending={sending} sendError={sendError}
          actions={actions} inputRef={input} onOpen={openChat}/>
        <nav className="d2-dock" aria-label="工作台入口">
          {dock.map(({id, title: name, label, icon: Icon}) => {
            const active = surface === id || id === "metrics" && Boolean(activeDetail?.startsWith("metric-"));
            return <button className="dock-button" data-dock={id} key={id} aria-label={name}
              aria-expanded={active} aria-controls={id === "chat" ? "chat-drawer" : "detail-drawer"} onClick={() => {
                if (surface === id) {dismiss();return;}
                if (id === "chat") {openChat(); focusInput();}
                else openDetail(id,name);
              }}><Icon size={17}/><span>{label}</span>
              {id === "reviews" && !!boot.reminders.length && <i className="dock-dot"/>}</button>;
          })}
          <button className="dock-button task-button" data-dock="tasks" data-running={runnable?.state === "running"}
            aria-label={runnable ? "后台任务：" + runNames[runnable.state] : "后台任务"}
            aria-expanded={tasksOpen} aria-controls="task-drawer" onClick={() => {
              if (tasksOpen) {dismiss();return;}
              opener.current = document.querySelector('[data-dock="tasks"]');
              setTaskMounted(true);setSurface("tasks");
              requestAnimationFrame(() => {
                if (!taskTitle.current?.closest("[inert]")) taskTitle.current?.focus({preventScroll: true});
              });
            }}><Clock3 size={17}/><span>{runnable ? runNames[runnable.state] : "任务"}</span>
            {runnable && <i className="dock-dot" key={runnable.id}/>}</button>
        </nav>
      </div>
    </footer>
    {(notice || externalError) && <div className="toast" role="status">{notice || externalError}</div>}
  </div>;
}

function SidedMetric(props: Parameters<typeof MetricPanel>[0]) {
  const [visited, setVisited] = useState<string[]>([props.side]);
  useEffect(() => {
    setVisited(old => old.includes(props.side) ? old : [...old, props.side]);
  }, [props.side]);
  return (visited.includes(props.side) ? visited : [...visited, props.side]).map(side =>
    <div key={side} hidden={side !== props.side}>
      <MetricPanel {...props} side={side} editRequest={!props.editRequest || (props.editRequest.row.side ?? "unspecified") === side ?
        props.editRequest : undefined}/>
    </div>);
}

createRoot(document.getElementById("root")!).render(<App/>);
