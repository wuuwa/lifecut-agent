import { Activity, ArrowUpRight, Check, ChevronDown, CircleAlert, Clock3, History, MessageCircle, MoreHorizontal, Plus, RotateCcw, Send, Sparkles, X } from "lucide-react";
import { type FormEvent, type ReactNode, type RefObject, useEffect, useId, useMemo, useRef, useState } from "react";
import { accountClock, accountInstant, api, type Bootstrap, type Card, command, displayName, mealNames, type Message, metricNames,
  metricUnits, nutrLabels, offsetDay, type Ref, type Result, type Row, type Run, runNames, showError,
  sideNames, workoutStatuses } from "./api";

export type PanelActions = {
  refresh: () => void;
  notice: (value: string) => void;
  cite: (row: Row, text?: string) => void;
  open: (id: string, title: string, edit?: Row) => boolean;
  send: (text: string, refs?: Ref[], reply?: string) => Promise<void>;
};

export function useQuery<T>(path: string, epoch: number) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    setError("");
    api<T>(path).then(result => { if (current) setData(result); }).catch(e => { if (current) setError(showError(e)); });
    return () => { current = false; };
  }, [path, epoch]);
  return {data, error};
}
function Empty({title, detail}: {title: string; detail?: string}) {
  return <div className="empty"><div className="empty-icon"><Activity size={18}/></div><strong>{title}</strong>{detail && <p>{detail}</p>}</div>;
}
function ErrorLine({error}: {error: string}) {
  return error ? <div className="error-line" role="alert"><CircleAlert size={16}/>{error}</div> : null;
}
function Form({children, label, onSubmit, onSuccess}: {
  children: ReactNode; label: string; onSubmit: (form: FormData) => Promise<unknown>; onSuccess?: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setError("");
    try { await onSubmit(new FormData(event.currentTarget)); onSuccess?.(); }
    catch (e) { setError(showError(e)); }
    finally { setBusy(false); }
  }
  return <form className="detail-form" onSubmit={submit}>
    {children}<ErrorLine error={error}/><button className="primary" disabled={busy}>{busy ? "正在提交…" : label}</button>
  </form>;
}
async function act(actions: PanelActions, fn: () => Promise<unknown>, success: string, onSuccess?: () => void) {
  try { await fn(); actions.refresh(); actions.notice(success); onSuccess?.(); }
  catch (error) { actions.notice(showError(error)); }
}
function Undo({result, actions}: {result: Result; actions: PanelActions}) {
  const [done, setDone] = useState(false);
  if (!result.reversible || !result.result.items.length) return null;
  return <button className="subtle compact" disabled={done} onClick={() =>
    void act(actions, () => command("operation.undo", {operation_id: result.operation_id}), "已撤销该操作", () => setDone(true))}>
    <RotateCcw size={14}/>{done ? "已撤销" : "撤销操作"}</button>;
}
function Val({value, unit}: {value?: number | null; unit?: string}) {
  return <span>{value == null ? "—" : Number(value.toFixed(1))}{value != null && unit && <small> {unit}</small>}</span>;
}
function RecordValue({row}: {row: Row}) {
  if (row.resource_type === "measurement") return <Val value={row.value} unit={row.unit}/>;
  if (row.resource_type === "meal_item") return <span>{row.local_date} · {mealNames[row.meal_type]} · {row.quantity ?? "份量未明"}{row.unit ?? ""}</span>;
  return <span>{row.local_date}</span>;
}

export function MetricPanel({metric, boot, epoch, actions, side, setSide, editRequest, open}: {
  metric: string; boot: Bootstrap; epoch: number; actions: PanelActions; side: string; setSide: (side: string) => void;
  editRequest?: {row: Row}; open: boolean;
}) {
  const height = metric === "height";
  const [heightHistory, setHeightHistory] = useState(false);
  const [range, setRange] = useState(height ? 0 : 30);
  useEffect(() => {if (!open) setHeightHistory(false);}, [open]);
  const [edit, setEdit] = useState<Row | "new" | null>(null);
  useEffect(() => {if (editRequest) setEdit(editRequest.row);}, [editRequest]);
  const [selected, setSelected] = useState<string>();
  const [result, setResult] = useState<Result>();
  const showingHistory = !height || heightHistory;
  const start = !showingHistory ? boot.local_date : range ? offsetDay(boot.local_date, 1 - range) : "";
  const path = `/metrics?metric=${metric}&side=${side}${start ? "&start=" + start : ""}`;
  const {data, error} = useQuery<{current: Row | null; trend: Row[]; records: Row[]; change: number | null; note?: string}>(path, epoch);
  const current = height ? boot.metrics.height?.[side] ?? null : data?.current;
  const historyId = useId();
  const point = data?.records.find(row => row.id === selected) ?? current;
  const unit = metricUnits[metric];
  const [confirmId, setConfirmId] = useState<string>();
  function save(form: FormData) {
    const date = String(form.get("date"));
    const time = String(form.get("time") || "");
    const input = {value: Number(form.get("value")), unit: String(form.get("unit"))};
    const when = time ? {precision: "time", measured_at: accountInstant(date, time, boot.account.timezone)} :
      {precision: "date", local_date: date};
    const request = edit && edit !== "new" ? command("measurement.update", {...input, ...when}, edit)
      : command("measurement.create", {...when, items: [{...input, metric, side}]});
    return request.then(setResult);
  }
  return <div className="details">
    <div className="detail-hero"><div><p className="muted">当前{metricNames[metric]}</p><div className="large-value"><Val value={current?.value} unit={unit}/></div>
      <p className="muted">{current ? (height ? "测量日期 " + current.local_date :
        current.local_date + " · " + (metric === "bmi" ? "计算值" : current.source)) : "未记录"}</p>
      {metric === "bmi" && current?.height_source && <p className="muted">身高 {current.height_source.local_date} · 体重 {current.local_date}</p>}
    </div>{metric !== "bmi" && <button className="primary" onClick={() => setEdit("new")}><Plus size={16}/>{height && current ? "重新测量" : "记录"}</button>}</div>
    {height && current && <div className="actions height-actions">
      <button className="subtle" onClick={() => setEdit(current)}>修正记录</button>
      <button className="subtle" onClick={() => actions.cite(current)}><MessageCircle size={16}/>就此提问</button>
      <button className="subtle" aria-controls={historyId} aria-expanded={heightHistory}
        onClick={() => setHeightHistory(value => !value)}><History size={16}/>{heightHistory ? "收起身高历史" : "身高历史"}</button>
    </div>}
    {(metric === "arm" || metric === "leg") && <div className="segmented" aria-label="侧别">{Object.entries(sideNames).map(([key, text]) =>
      <button key={key} aria-pressed={side === key} onClick={() => {setSide(key);}}>{text}</button>)}</div>}
    {edit && <Form key={edit === "new" ? "new" : edit.id} onSubmit={save} label={edit === "new" ? "保存测量" : "保存修改"}
      onSuccess={() => {setEdit(null); actions.refresh(); actions.notice("测量已保存");}}>
      <div className="form-grid">
        <label>测量值<input required type="number" name="value" min="0.01" step="any" defaultValue={edit === "new" ? "" : edit.original_value}/></label>
        <label>单位<select name="unit" defaultValue={edit === "new" ? unit : edit.original_unit}>
          {(metric === "weight" ? ["kg","斤","公斤","千克"] : metric === "body_fat" ? ["%","％"] : ["cm","m","厘米","米"]).map(u => <option key={u}>{u}</option>)}</select></label>
        <label>日期<input required name="date" type="date" max={boot.local_date} defaultValue={edit === "new" ? boot.local_date : edit.local_date ?? boot.local_date}/></label>
        <label>账户时区时间（可选）<input name="time" type="time" defaultValue={edit !== "new" && edit.measured_at ? accountClock(edit.measured_at, boot.account.timezone) : ""}/></label>
      </div><button className="subtle" type="button" onClick={() => setEdit(null)}>取消</button>
    </Form>}
    {result && <Undo result={result} actions={actions}/>}
    <ErrorLine error={error}/>
    {showingHistory && <div className="measurement-history" id={historyId}>
      <div className="section-heading"><h3>测量趋势</h3><div className="segmented">{[7,30,90,0].map(n =>
        <button key={n} aria-pressed={range === n} onClick={() => setRange(n)}>{n ? n + "天" : "全部"}</button>)}</div></div>
      {data?.trend.length ? <TrendChart points={data.trend} onSelect={setSelected} selected={point?.id}/> :
        <Empty title="暂无趋势数据" detail="记录后会在这里显示实际测量。"/>}
      {!!data?.trend.length && <TrendStats points={data.trend} unit={unit}/>}
      {!!data?.trend.length && <p className="muted">{data.change != null ? `窗口内变化 ${data.change > 0 ? "+" : ""}${data.change} ${unit} · ${data.records.length} 次测量` :
        "至少需要两个有效测量日期"}{data.note ? " · " + data.note : ""}</p>}
      {point && <div className="inset"><div className="section-heading"><div><strong><RecordValue row={point}/></strong>
        <p className="muted">{point.measured_at ? new Date(point.measured_at).toLocaleString("zh-CN", {timeZone: boot.account.timezone}) : point.local_date} · v{point.version} · {point.source}</p></div>
        <button className="subtle" onClick={() => actions.cite(point)}><MessageCircle size={16}/>就此提问</button></div></div>}
      {data?.records.map(row => <div className="record-row" key={row.id}>
        <button className="record-select" onClick={() => setSelected(row.id)}>{row.local_date} <strong><RecordValue row={row}/></strong></button>
        {metric !== "bmi" && <><button className="subtle compact" onClick={() => setEdit(row)}>修改</button>
        <button className="subtle compact" onClick={() => confirmId === row.id ?
          void act(actions, async () => setResult(await command("record.delete", {resource_type: "measurement"}, row)), "测量已删除", () => setConfirmId(undefined)) :
          setConfirmId(row.id)}>{confirmId === row.id ? "确认删除" : "删除"}</button></>}
      </div>)}
    </div>}
  </div>;
}

function TrendStats({points, unit}: {points: Row[]; unit: string}) {
  const values = points.map(p => Number(p.value));
  const stats = [["最低", Math.min(...values)], ["最高", Math.max(...values)],
    ["平均", values.reduce((a,b) => a + b, 0) / values.length]] as const;
  return <dl className="trend-stats">{stats.map(([label, value]) =>
    <div key={label}><dt>{label}</dt><dd><Val value={value} unit={unit}/></dd></div>)}</dl>;
}

export function TrendChart({points, onSelect, selected, compact = false}: {
  points: Row[]; selected?: string; onSelect?: (id: string) => void; compact?: boolean;
}) {
  const gradient = useId();
  if (!points.length) return null;
  const low = Math.min(...points.map(p => p.value)), high = Math.max(...points.map(p => p.value));
  const utc = (p: Row) => Date.parse(p.local_date + "T00:00Z");
  const first = utc(points[0]), span = utc(points.at(-1)!) - first;
  const h = compact ? 48 : 160, plotBottom = compact ? 39 : 119;
  const dots = points.map(p => ({p,
    x: span ? 30 + 300 * (utc(p) - first) / span : 180,
    y: high !== low ? plotBottom - (plotBottom - 10) * (p.value - low) / (high - low) : plotBottom / 2,
  }));
  const path = dots.map(({x,y}, i) => (i ? "L" : "M") + x + "," + y).join(" ");
  const middle = dots[Math.floor(dots.length / 2)];
  const axis = dots.length <= 2 ? dots : [dots[0], middle, dots.at(-1)!].filter((t, i, all) =>
    i !== 1 || (t.x - all[0].x > 58 && all[2].x - t.x > 58));
  return <svg viewBox={"0 0 360 " + h} className={compact ? "mini-trend" : "chart"} role="group" aria-label="实际测量日期趋势">
    <defs><linearGradient id={gradient} x2="0" y2="1" gradientUnits="objectBoundingBox">
      <stop stopColor="#ff7a2f" stopOpacity=".26"/><stop offset="1" stopColor="#ff7a2f" stopOpacity="0"/>
    </linearGradient></defs>
    {!compact && [16,48,82,119].map(y => <line key={y} x1="14" x2="346" y1={y} y2={y} className="chart-grid"/>)}
    {dots.length > 1 && <path d={path + " L" + dots.at(-1)!.x + "," + plotBottom + " L" + dots[0].x + "," + plotBottom + " Z"} fill={"url(#" + gradient + ")"}/>}
    <path fill="none" d={path} className="chart-line"/>
    {dots.map(({p,x,y}) => onSelect ? <g role="button" tabIndex={0} onClick={() => onSelect(p.id)}
      onKeyDown={e => {if (e.key === "Enter" || e.key === " ") {e.preventDefault(); onSelect(p.id);}}}
      aria-label={p.local_date + " " + p.value + " " + p.unit} key={p.id}>
      <circle cx={x} cy={y} r="26" fill="transparent"/>
      <circle cx={x} cy={y} r={p.id === selected ? 5.5 : 3.5} className="chart-dot"/>
    </g> : <circle key={p.id} cx={x} cy={y} r="3" className="chart-dot"/>)}
    {!compact && axis.map(({p,x}) => <text key={p.id} x={x} y={147} textAnchor="middle" className="chart-date">{p.local_date?.slice(5)}</text>)}
  </svg>;
}

function FoodForm({row, day, today, actions, onDone}: {
  row?: Row; day: string; today: string; actions: PanelActions; onDone: (result?: Result) => void;
}) {
  const [manual, setManual] = useState(row?.nutrition_source === "user_provided");
  return <Form label={row ? "保存修改" : "保存食物"} onSubmit={async form => {
    const optional = (name: string) => String(form.get(name) ?? "").trim() || null;
    const numeric = (name: string) => optional(name) == null ? null : Number(form.get(name));
    const changes: Record<string, unknown> = {
      food: optional("food"), quantity: numeric("quantity"), unit: optional("unit"),
      grams: numeric("grams"), meal_type: optional("meal"), local_date: optional("date"), note: optional("note"),
    };
    if (manual) {
      const nutrition = Object.fromEntries(Object.keys(nutrLabels).map(k => [k, numeric(k)]));
      if (row?.nutrition_source !== "user_provided" ||
          Object.keys(nutrition).some(key => nutrition[key] !== (row.nutrition?.[key] ?? null))) {
        changes.nutrition = nutrition;
      }
    } else if (row?.nutrition_source === "user_provided") changes.nutrition = null;
    const result = await (row ? command("meal_item.update", {changes}, row) : command("meal_item.create", changes));
    const savedDate = result.result.items[0]?.local_date;
    actions.refresh();
    actions.notice(row && savedDate && savedDate !== row.local_date ? "食物已移至 " + savedDate : "食物已保存");
    onDone(result);
  }}>
    <div className="form-grid">
      <label>食物<input required maxLength={100} name="food" defaultValue={row?.food ?? ""} placeholder="例如 鸡蛋"/></label>
      <label>餐次<select name="meal" defaultValue={row?.meal_type ?? "unclassified"}>{Object.entries(mealNames).map(([k,v]) => <option value={k} key={k}>{v}</option>)}</select></label>
      <label>日期<input required type="date" name="date" max={today} defaultValue={row?.local_date ?? day}/></label>
      <label>数量<input type="number" min="0.01" step="any" name="quantity" defaultValue={row?.quantity ?? ""}/></label>
      <label>份量单位<input name="unit" placeholder="份、碗、个" defaultValue={row?.unit ?? ""}/></label>
      <label>克重（可选）<input type="number" min="0.01" step="any" name="grams" defaultValue={row?.grams ?? ""}/></label>
    </div>
    <label>备注<input name="note" defaultValue={row?.note ?? ""}/></label>
    <label className="check-label"><input checked={manual} onChange={e => setManual(e.target.checked)} type="checkbox"/>填写营养数值</label>
    {manual && <div className="form-grid">{Object.entries(nutrLabels).map(([k, label]) => <label key={k}>{label}（{k === "kcal" ? "kcal" : "g"}）
      <input type="number" min="0" step="any" name={k} defaultValue={row?.nutrition?.[k] ?? ""}/></label>)}</div>}
    <button type="button" className="subtle" onClick={() => onDone()}>取消</button>
  </Form>;
}

export function Intake({boot, epoch, actions}: {boot: Bootstrap; epoch: number; actions: PanelActions}) {
  const [day, setDay] = useState(boot.local_date);
  const [edit, setEdit] = useState<Row | "new" | null>(null);
  const [result, setResult] = useState<Result>();
  const [deleteId, setDeleteId] = useState("");
  const [mealDelete, setMealDelete] = useState("");
  const [mealMove, setMealMove] = useState("");
  const {data, error} = useQuery<{days: any[]}>(`/meals?local_date=${day}`, epoch);
  const item = data?.days[0];
  return <div className="details">
    <div className="section-heading"><label>日期<input type="date" value={day} max={boot.local_date} onChange={e => {if (e.target.value) setDay(e.target.value);}}/></label>
      <button className="primary" onClick={() => setEdit("new")}><Plus size={16}/>记录食物</button></div>
    <ErrorLine error={error}/>
    {edit && <FoodForm key={edit === "new" ? edit : edit.id} day={day} today={boot.local_date} row={edit === "new" ? undefined : edit} actions={actions}
      onDone={r => {setEdit(null); if (r) setResult(r);}}/>}
    {result && <Undo result={result} actions={actions}/>}
    {item?.local_date === day && <>
      <div className="inset"><h3>已记录摄入</h3><Nutrition values={item.totals}/>
        <p className="muted">{item.item_count ? `${item.item_count} 项 · ${item.meals.filter((g: any) => g.items.length).length} 个餐次` : "未记录"}
          {item.estimated ? " · 含估算" : ""}{item.missing_count ? ` · ${item.missing_count} 项营养待补` : ""}</p>
        {item.target && <><h4>当日目标 · v{item.target.plan.schedule_version}</h4><Nutrition values={item.target.plan.content}/></>}
        {item.recorded_delta && <><h4>已记录量与目标之差</h4><Nutrition values={item.recorded_delta}/></>}
      </div>
      {item.meals.map((meal: any) => <div className="list-section" key={meal.meal_type}>
        <div className="section-heading"><h3>{mealNames[meal.meal_type]}</h3>
        {meal.status === "skipped" && <button className="subtle" onClick={() => void act(actions, async () => {
          const r = await api<Result>("/commands", {command_type: "meal.status.set", expected_version: meal.version,
            payload: {local_date: day, meal_type: meal.meal_type, status: "unmarked"}}); setResult(r);
        }, "已解除未吃标记")}>解除未吃标记</button>}
        {meal.id && meal.items.length > 0 && <div className="actions">
          <button className="subtle compact" onClick={() => {setMealMove(meal.id); setMealDelete("");}}>移动整餐</button>
          <button className="subtle compact" onClick={() => {
            if (mealDelete !== meal.id) {setMealDelete(meal.id);setMealMove("");return;}
            void act(actions, async () => setResult(await command("meal.delete", {
              items: (meal.items as Row[]).map(r => ({id:r.id,version:r.version})),
            }, {id:meal.id,version:meal.version})), "所选餐次项目已删除", () => setMealDelete(""));
          }}>{mealDelete === meal.id ? `确认删除 ${meal.items.length} 项` : "删除整餐"}</button></div>}</div>
        {mealMove === meal.id && <Form label="确认移动整餐" onSubmit={async form => {
          const destination = String(form.get("destination"));
          if (destination === day) throw new Error("请选择不同的目标日期");
          const moved = await command("meal.move", {
            local_date: destination, items: (meal.items as Row[]).map(r => ({id: r.id, version: r.version})),
          }, meal);
          setResult(moved);
          actions.refresh();
          actions.notice("整餐已移至 " + destination);
        }} onSuccess={() => setMealMove("")}>
          <p>将 {day} 的{mealNames[meal.meal_type]}（{meal.items.length} 项食物）移到新日期。</p>
          <label>目标日期<input type="date" required name="destination" max={boot.local_date}/></label>
          <button type="button" className="subtle" onClick={() => setMealMove("")}>取消</button>
        </Form>}
        {mealDelete === meal.id && <p className="muted">{day} · {mealNames[meal.meal_type]} · {(meal.items as Row[]).map(r => r.food).join("、")}</p>}
        {meal.status === "skipped" && <p className="muted">已标记为未吃</p>}
        {(meal.items as Row[]).map(row => <div className="inset" key={row.id}>
          <div className="section-heading"><strong>{row.food} <small className="muted">{row.quantity ?? "份量未明"}{row.unit ?? ""}</small></strong>
            <span className="tag">v{row.version}</span></div>
          <Nutrition values={row.nutrition}/>
          <p className="muted">{row.nutrition_source === "model_estimate" ? "模型估算" : row.nutrition_source === "user_provided" ?
            "用户填写" : row.nutrition_source === "confirmed_match" ? "同品项换算" : row.nutrition_state === "failed" ? "估算失败" : "营养待估算"}{row.assumptions ? ` · ${row.assumptions}` : ""}</p>
          <div className="actions">
            <button className="subtle compact" onClick={() => setEdit(row)}>修改</button>
            <button className="subtle compact" onClick={() => actions.cite(row)}>就此提问</button>
            {row.nutrition_state !== "ready" && row.nutrition_source !== "user_provided" &&
              <button className="subtle compact" onClick={() => void act(actions, () => command("meal_item.retry_estimate", {}, row), "补算任务已加入队列")}>补算营养</button>}
            <button className="subtle compact" onClick={() => deleteId === row.id ? void act(actions,
              async () => setResult(await command("record.delete", {resource_type: "meal_item"}, row)), "食物已删除", () => setDeleteId("")) :
              setDeleteId(row.id)}>{deleteId === row.id ? "确认删除" : "删除"}</button>
          </div>
        </div>)}
      </div>)}
      <details><summary>标记一餐未吃</summary>
        <Form label="标记未吃" onSubmit={async form => {
          const mealType = String(form.get("meal_type"));
          const previous = item.meals.find((m: any) => m.meal_type === mealType);
          setResult(await api<Result>("/commands", {command_type: "meal.status.set", expected_version: previous?.version,
            payload: {local_date: day, meal_type: mealType, status: "skipped"}}));
          actions.refresh(); actions.notice("餐次状态已保存");
        }}>
          <label>餐次<select name="meal_type">{Object.entries(mealNames).slice(0,4).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        </Form></details>
    </>}
  </div>;
}

function Nutrition({values}: {values?: Record<string, number | null>}) {
  return <div className="nutrition-grid">{Object.entries(nutrLabels).map(([key, label]) =>
    <div key={key}><span>{label}</span><strong><Val value={values?.[key] == null ? null : Number(values[key]!.toFixed(key === "kcal" ? 0 : 1))}
      unit={key === "kcal" ? "kcal" : "g"}/></strong></div>)}</div>;
}

function PlanView({content}: {content: any}) {
  if (content.kcal) return <><Nutrition values={content}/><p>{content.rationale}</p></>;
  return <div className="plan-days">{content.days?.map((day: any) => <details key={day.date} open>
    <summary>{day.date} · {day.goal} · {day.duration_minutes} 分钟</summary>
    <p className="muted">热身：{day.warmup}</p>
    <ol>{day.exercises.map((x: any, i: number) => <li key={i}>{x.name} · {x.minutes ? `${x.minutes} 分钟` :
      `${x.sets} 组 × ${x.reps} 次`}{x.rest_seconds ? ` · 休息 ${x.rest_seconds} 秒` : ""}{x.equipment?.length ? ` · ${x.equipment.join("、")}` : ""}</li>)}</ol>
    {day.notes && <p>{day.notes}</p>}</details>)}</div>;
}
function DraftCard({draft, current, actions}: {draft: Row; current?: Row; actions: PanelActions}) {
  const [armed, setArmed] = useState(false);
  const [result, setResult] = useState<Result>();
  const altered = !current || current.version !== draft.version;
  return <article className="inset draft-card">
    <div className="section-heading"><strong>{displayName(draft)}</strong><span className="tag">v{draft.version}{altered ? " · 历史快照" : current.stale ? " · 待刷新" : " · 待采用"}</span></div>
    <p className="muted">{draft.effective_from} 生效 · 排程 v{draft.base_schedule_version}</p>
    <PlanView content={draft.content}/>
    {draft.content.assumptions?.length > 0 && <p className="muted">假设：{draft.content.assumptions.join("、")}</p>}
    {draft.content.restrictions?.length > 0 && <p className="muted">限制：{draft.content.restrictions.join("、")}</p>}
    <details><summary>查看变化与受影响安排</summary>
      {draft.diff?.summary && <p>{draft.diff.summary}</p>}
      {draft.diff?.days?.map((d: any) => <p key={d.date}>{d.date} · {d.before?.goal ?? "新增"} → {d.after?.goal ?? "移除"}</p>)}
      {Object.entries(draft.diff ?? {}).filter(([k]) => !["days","summary"].includes(k)).map(([k, v]: [string, any]) =>
        <p key={k}>{nutrLabels[k] ?? k} · {String(v.before ?? "—")} → {String(v.after ?? "—")}</p>)}
      {draft.affected_schedule?.map((e: any) => <p key={e.id}>已确认安排 {e.start} 至 {e.end ? offsetDay(e.end, -1) : "持续"}</p>)}
    </details>
    {result?.result.plan && <p className="tag">正式 v{result.result.schedule_version} · {result.result.effective_from} 生效 · 替换 {result.result.replaced?.length ?? 0} 项</p>}
    {!altered && <>
      {current.timing && <p className="muted">{current.timing === "expired" ? "原生效日期已过期" : "原生效日期已到，请刷新并确认今天生效"}</p>}
      <div className="actions">
        {current.stale ? <button className="primary" onClick={() => void act(actions, () => command("draft.refresh", {}, draft),
          "草稿已刷新，请重新核对日期和版本")}>刷新草稿</button> :
          <button className="primary" onClick={() => armed ? void act(actions,
            async () => setResult(await command("draft.adopt", {base_schedule_version: draft.base_schedule_version}, draft)), "正式方案已采用")
            : setArmed(true)}>{armed ? `确认采用 v${draft.version}` : "采用这一版"}</button>}
        <button className="subtle" onClick={() => actions.cite(draft, "我想调整这一版：")}>继续调整</button>
        <button className="subtle" onClick={() => void act(actions, () => command("draft.discard", {}, draft), "草稿已放弃")}>放弃草稿</button>
      </div>
    </>}
  </article>;
}

export function Plans({boot, epoch, actions}: {boot: Bootstrap; epoch: number; actions: PanelActions}) {
  const [tab, setTab] = useState("workout");
  const [adding, setAdding] = useState(false);
  const [logging, setLogging] = useState<Row>();
  const [result, setResult] = useState<Result>();
  const {data: plans, error} = useQuery<any>(`/plans/current?kind=${tab}`, epoch);
  const {data: drafts} = useQuery<{items: Row[]}>("/drafts", epoch);
  const {data: workouts} = useQuery<{items: Row[]}>("/workouts", epoch);
  const defaultText = tab === "workout" ? "请帮我生成一周的运动方案" : "请根据我的资料建议每日营养目标";
  return <div className="details">
    <div className="section-heading"><div className="segmented">{[["workout","运动方案"],["nutrition","营养目标"]].map(([key,label]) =>
      <button key={key} aria-pressed={key === tab} onClick={() => setTab(key)}>{label}</button>)}</div>
      <button className="primary" onClick={() => actions.cite({id: "", version: 0, resource_type: "", local_date: null}, defaultText)}><Sparkles size={15}/>生成草稿</button></div>
    <ErrorLine error={error}/>
    {plans?.kind === tab && <>
      {!plans.current && <Empty title={tab === "workout" ? "当日无正式运动方案" : "当日无正式营养目标"}/>}
      {plans.current && <div className="inset"><div className="section-heading"><h3>当前正式版本</h3><span className="tag">v{plans.current.plan.schedule_version}</span></div>
        <p className="muted">{plans.current.start} 起生效</p><PlanView content={plans.current.plan.content}/></div>}
      {plans.future.map((entry: any) => <details className="inset" key={entry.id}><summary>{entry.start} 生效 · 正式 v{entry.plan.schedule_version}</summary>
        <PlanView content={entry.plan.content}/></details>)}
      {plans.history.length > 0 && <details><summary>版本历史</summary>{[...plans.history].reverse().map((e: any) => <div className="record-row" key={e.id}>
        <span>v{e.plan.schedule_version} · {e.start}{e.cancelled ? " · 已替换" : ""}</span>
        <button className="subtle" onClick={() => void act(actions, () => command("draft.restore", {
          effective_from: offsetDay(boot.local_date, 1), base_schedule_version: plans.schedule_version}, e.plan),
          "已创建回退草稿，请核对后采用")}>复制为新草稿</button>
      </div>)}</details>}
    </>}
    {drafts?.items.filter(d => d.kind === tab).map(d => <DraftCard key={d.id + ":" + d.version} draft={d} current={d} actions={actions}/>)}
    {tab === "workout" && <>
      <div className="section-heading"><h3>训练执行</h3><button className="subtle" onClick={() => {setAdding(!adding);setLogging(undefined);}}><Plus size={16}/>记录计划外训练</button></div>
      {(adding || logging) && <Form label="保存训练日志" key={logging?.id ?? "new"} onSubmit={async f => {
        const values = {status: String(f.get("status")), duration_minutes: f.get("minutes") ? Number(f.get("minutes")) : null,
          feeling: String(f.get("feeling") ?? "").trim() || null};
        setResult(await (logging ? command("workout_log.upsert", values, logging) : command("workout_session.create",
          {...values, description: String(f.get("description")), local_date: String(f.get("day"))})));
      }} onSuccess={() => {setAdding(false);setLogging(undefined);actions.refresh();actions.notice("训练日志已保存");}}>
        {!logging && <div className="form-grid"><label>活动<input name="description" required/></label>
          <label>日期<input name="day" type="date" required defaultValue={boot.local_date} max={boot.local_date}/></label></div>}
        <div className="form-grid">
          <label>完成状态<select name="status" defaultValue={logging?.log?.status}>{Object.entries(workoutStatuses).map(([k,v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label>实际分钟<input name="minutes" type="number" min="0" max="600" defaultValue={logging?.log?.duration_minutes}/></label>
        </div><label>感受<textarea name="feeling" rows={2} defaultValue={logging?.log?.feeling}/></label>
      </Form>}
      {result && <Undo result={result} actions={actions}/>}
      {workouts?.items.filter(w => w.schedule_state !== "replaced").map(row => <div className="record-row" key={row.id}>
        <div><strong>{displayName(row)}</strong><p className="muted">{row.local_date} · {row.plan_id ? "计划内" : "计划外"} · {row.log ?
          workoutStatuses[row.log.status] : "待执行"}{row.log?.duration_minutes != null ? ` · ${row.log.duration_minutes} 分钟` : ""}</p></div>
        {row.local_date && row.local_date <= boot.local_date && <button className="subtle" onClick={() => {setLogging(row);setAdding(false);}}>记录执行</button>}</div>)}
    </>}
  </div>;
}

export function Review({boot, epoch, actions}: {boot: Bootstrap; epoch: number; actions: PanelActions}) {
  const {data, error} = useQuery<{reports: Row[]; reminders: Bootstrap["reminders"]}>("/reviews", epoch);
  function requestReview(start: string, end: string) {
    void act(actions, () => command("review.request", {start, end}), "复盘任务已加入队列");
  }
  return <div className="details">
    <ErrorLine error={error}/>
    {data?.reminders.map(r => <div className="inset" key={r.start}>
      <div className="section-heading"><h3>上周复盘待处理</h3><span className="tag">{r.start} 至 {offsetDay(r.end, -1)}</span></div>
      <div className="actions"><button className="primary" onClick={() => requestReview(r.start, r.end)}>生成复盘</button>
        <button className="subtle" onClick={() => void act(actions, () => command("reminder.dismiss", {},
          r.id && r.version ? {id: r.id, version: r.version} : undefined), "本次提示已关闭")}>关闭提示</button></div>
    </div>)}
    <Form label="复盘选定日期" onSubmit={async form => {
      await command("review.request", {start: String(form.get("start")), end: offsetDay(String(form.get("end")), 1)});
      actions.refresh(); actions.notice("复盘任务已加入队列");
    }}><div className="form-grid"><label>开始日期<input required type="date" name="start" defaultValue={offsetDay(boot.local_date, -7)} max={boot.local_date}/></label>
      <label>结束日期<input required type="date" name="end" defaultValue={offsetDay(boot.local_date, -1)} max={boot.local_date}/></label></div></Form>
    {data?.reports.length === 0 && <Empty title="还没有周期复盘" detail="选择范围生成，结果会保留在复盘历史中。"/>}
    {data?.reports.map(r => <article className="inset" key={r.id}>
      <div className="section-heading"><h3>{r.start} 至 {offsetDay(r.end, -1)}</h3>{r.stale && <span className="tag warn">依据数据已更新</span>}</div>
      <p className="muted">生成于 {new Date(r.created_at).toLocaleString("zh-CN")}</p>
      <h4>身体测量</h4>
      {Object.keys(r.snapshot.body).length ? Object.entries(r.snapshot.body).map(([k,v]: [string, any]) =>
        <p key={k}>{metricNames[k] ?? metricNames[k.split("_")[0]] + " · " + sideNames[k.split("_")[1]]} · {v.count} 次 · {v.change == null ? "测量日期不足" :
          `变化 ${v.change} ${v.last.unit}`}</p>) : <p className="muted">周期内未记录身体测量</p>}
      <h4>已记录摄入日均</h4>
      <p className="muted">有记录 {r.snapshot.intake.recorded_days} 天 · 营养字段齐全 {r.snapshot.intake.complete_days} 天 · 营养待补 {r.snapshot.intake.missing_count} 项</p>
      <Nutrition values={r.snapshot.intake.daily_average}/>
      {r.snapshot.intake.missing_count > 0 && <><h4>已知部分合计</h4><Nutrition values={r.snapshot.intake.totals}/></>}
      <h4>训练执行</h4><p className="muted">{r.snapshot.training.planned ? `计划内完成率 ${Math.round(r.snapshot.training.completion_rate * 100)}% · ${r.snapshot.training.planned} 次计划` :
        "周期内无有效计划训练"} · 计划外 {r.snapshot.training.unplanned} 次</p>
      {r.snapshot.training.planned > 0 && <p className="muted">完成 {r.snapshot.training.statuses.completed ?? 0} · 部分完成 {r.snapshot.training.statuses.partial ?? 0} ·
        跳过 {r.snapshot.training.statuses.skipped ?? 0} · 未记录 {r.snapshot.training.statuses.unlogged ?? 0}</p>}
      {r.snapshot.training.feelings?.length > 0 && <p>感受：{r.snapshot.training.feelings.join("、")}</p>}
      {r.report ? <p className="message-text">{r.report}</p> : <p className="muted">本次复盘包含统计数据。</p>}
      <div className="actions"><button className="subtle" onClick={() => requestReview(r.start, r.end)}>重新生成</button>
        <button className="subtle" onClick={() => actions.cite(r)}>就此提问</button>
        <button className="subtle" onClick={() => actions.cite(r, "根据这份复盘，帮我生成训练调整草稿。")}>生成调整草稿</button></div>
    </article>)}
  </div>;
}

const profileFields = [
  ["name", "称呼"], ["age", "年龄"], ["birth_year", "出生年份"], ["sex", "用于建议的性别信息"], ["goal", "目标"],
  ["activity_level", "活动水平"], ["experience", "训练经验"], ["days_per_week", "每周可练天数"],
  ["training_days", "训练星期（周一=0）"], ["duration_minutes", "每次可用分钟"], ["equipment", "场地或器械"],
  ["preferences", "饮食偏好"], ["allergies", "过敏信息"], ["restrictions", "身体限制"], ["life_stage", "适用情况"], ["timezone", "时区"],
] as const;
const lists = new Set(["equipment", "preferences", "allergies", "restrictions", "training_days"]);
const numbers = new Set(["age", "birth_year", "days_per_week", "duration_minutes"]);

export function Account({boot, epoch, actions, onLogout}: {boot: Bootstrap; epoch: number; actions: PanelActions; onLogout: () => void}) {
  const {data, error} = useQuery<{items: Row[]}>("/memory", epoch);
  const [edit, setEdit] = useState(false);
  const [memoryEdit, setMemoryEdit] = useState<Row>();
  const [undo, setUndo] = useState<Result>();
  const [selected, setSelected] = useState("goal");
  const [temporary, setTemporary] = useState(false);
  const allowedTemporary = new Set(["training_days", "days_per_week", "duration_minutes", "equipment", "restrictions"]);
  const validFields = temporary ? profileFields.filter(([k]) => allowedTemporary.has(k)) : profileFields;
  const fieldValue = boot.profile[selected] ?? (selected === "timezone" ? boot.account.timezone : "");
  return <div className="details">
    <div className="section-heading"><div><h3>{boot.account.username}</h3><p className="muted">{boot.account.timezone}</p></div>
      <button className="subtle" onClick={onLogout}>退出登录</button></div>
    <div className="section-heading"><h3>个人档案</h3><button className="primary" onClick={() => setEdit(!edit)}>编辑档案</button></div>
    {edit && <Form label="保存档案" onSubmit={async f => {
      const raw = String(f.get("value") ?? "").trim();
      let value: unknown = raw || null;
      if (numbers.has(selected) && raw) value = Number(raw);
      if (lists.has(selected)) {
        const items = raw.split(/[，,、]/).map(x => x.trim()).filter(Boolean);
        value = selected === "training_days" ? items.map(Number) : items;
      }
      const validity = temporary ? {start: String(f.get("start")), end: offsetDay(String(f.get("end")), 1)} : undefined;
      const result = await api<Result>("/commands", {command_type: "profile.patch",
        expected_version: boot.profile.version, payload: {changes: {[selected]: value}, validity}});
      setUndo(result);
    }} onSuccess={() => {actions.refresh(); setEdit(false); actions.notice("档案已保存");}}>
      <label className="check-label"><input type="checkbox" checked={temporary} onChange={e => {
        setTemporary(e.target.checked); setSelected(e.target.checked ? "days_per_week" : "goal");
      }}/>设置临时训练限制</label>
      <label>字段<select value={selected} onChange={e => setSelected(e.target.value)}>{validFields.map(([k, v]) =>
        <option value={k} key={k}>{v}</option>)}</select></label>
      <label>新值{selected === "life_stage" ? <select key={selected} name="value" defaultValue={String(fieldValue)}>
        {[["","未提供"],["adult","成人"],["minor","未成年"],["pregnant","孕期"],["breastfeeding","哺乳期"]].map(([v,l]) =>
          <option key={v} value={v}>{l}</option>)}</select> :
        <input key={selected} name="value" defaultValue={Array.isArray(fieldValue) ? fieldValue.join("、") : fieldValue}
          placeholder={lists.has(selected) ? "多项以逗号分隔，留空可清空" : undefined}/>}</label>
      {temporary && <div className="form-grid"><label>开始日期<input name="start" required type="date" defaultValue={boot.local_date}/></label>
        <label>包含结束日<input name="end" required type="date" defaultValue={offsetDay(boot.local_date, 6)}/></label></div>}
    </Form>}
    <dl className="profile-list">{profileFields.filter(([k]) => k !== "timezone" && boot.profile[k] != null).map(([k,label]) =>
      <div key={k}><dt>{label}</dt><dd>{Array.isArray(boot.profile[k]) ? boot.profile[k].join("、") || "已清空" : String(boot.profile[k])}</dd></div>)}</dl>
    {undo && <Undo result={undo} actions={actions}/>}
    <div className="section-heading"><h3>系统记住的信息</h3></div><ErrorLine error={error}/>
    {data?.items.length === 0 && <Empty title="暂无记忆"/>}
    {data?.items.map(row => <div key={row.id} className="inset">
      <div className="section-heading"><strong>{row.field ? (profileFields.find(([k]) => k === row.field)?.[1] ?? row.field) +
        " · " + (Array.isArray(row.value) ? row.value.join("、") : String(row.value)) : row.content}</strong>
        <span className="tag">{row.deleted ? "已删除" : row.state === "proposed" ? "待确认" : row.active ? "有效" : "已失效"}</span></div>
      <p className="muted">{row.created_at?.slice(0,10)} · {row.source?.type === "message" ? "对话" : "用户操作"}
        {row.valid_to ? ` · 有效至 ${offsetDay(row.valid_to, -1)}` : ""}</p>
      {!row.deleted && <div className="actions">
        {row.state === "proposed" && <button className="subtle" onClick={() => void act(actions,
          async () => setUndo(await command("memory.confirm", {}, row)), "记忆已确认")}>确认</button>}
        {!row.field && <button className="subtle" onClick={() => setMemoryEdit(row)}>修改</button>}
        <button className="subtle" onClick={() => void act(actions,
          async () => setUndo(await command("memory.delete", {}, row)), "记忆已删除")}>删除</button></div>}
      {memoryEdit?.id === row.id && <Form label="保存记忆" onSubmit={async f => setUndo(await command("memory.patch", {
        content: String(f.get("text")), valid_from: row.valid_from, valid_to: row.valid_to}, row))}
        onSuccess={() => {setMemoryEdit(undefined); actions.refresh();}}>
        <label>内容<input name="text" required defaultValue={row.content}/></label>
      </Form>}
    </div>)}
    <div className="inset"><strong>对话模型</strong><p className="muted">{boot.model_available ? "已配置" : "尚未配置 · 可用表单与明确的记录语句"}</p></div>
  </div>;
}

export type ComposerState = {text: string; ref?: {reference: Ref; related?: Ref[]; label: string}; reply?: string};
export function ChatHistory({boot, epoch, actions, composer, setComposer, sending, open, focusInput}: {
  boot: Bootstrap; epoch: number; actions: PanelActions; composer: ComposerState; setComposer: (data: ComposerState) => void;
  sending: boolean; open: boolean; focusInput: () => void;
}) {
  const {data, error} = useQuery<{items: Message[]; next_cursor: string | null}>("/conversation/messages", epoch);
  const {data: drafts} = useQuery<{items: Row[]}>("/drafts", epoch);
  const [history, setHistory] = useState<Message[]>([]);
  const [olderCursor, setOlderCursor] = useState<string | null | undefined>();
  const [process, setProcess] = useState<string>();
  const [edit, setEdit] = useState<Row>();
  const [manualFeedback, setManualFeedback] = useState<Result>();
  const transcript = useRef<HTMLDivElement>(null);
  const messages = useMemo(() => Array.from(new Map([...history, ...(data?.items ?? [])].map(m => [m.id,m])).values())
    .sort((a,b) => a.seq - b.seq), [history,data]);
  const lastId = messages.at(-1)?.id;
  useEffect(() => {
    if (open && !process && transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight;
  }, [lastId, open, sending, edit]);
  const cursor = olderCursor === undefined ? data?.next_cursor : olderCursor;
  return <div className="chat-history" ref={transcript}>
    <ErrorLine error={error}/>
    {cursor && <div className="center"><button className="subtle" onClick={() => void api<{items: Message[]; next_cursor: string | null}>(
      "/conversation/messages?cursor=" + cursor).then(r => {setOlderCursor(r.next_cursor);setHistory(items => [...r.items,...items]);})
      .catch(e => actions.notice(showError(e)))}><History size={14}/>加载更早的消息</button></div>}
    {data?.items.length === 0 && <div className="chat-intro">
      <span className="intro-mark"><Sparkles size={20}/></span><h3>现在想记录什么？</h3>
      <p>可以先告诉我身高、体重和目标，也可以直接记录一餐。</p>
      <div className="suggestions">{["记录今天的体重","早餐吃了一个鸡蛋","帮我生成一周运动方案"].map(value => <button key={value}
        onClick={() => {setComposer({...composer,text:value}); focusInput();}}>{value}<ArrowUpRight size={14}/></button>)}</div>
    </div>}
    {messages.map((message, i) => {
      const showingTrace = process === message.id;
      const triggerId = "trace-trigger-" + message.id;
      const traceId = "trace-" + message.id;
      return <div key={message.id}>
        {(i === 0 || message.local_date !== messages[i-1].local_date) && <p className="chat-date">{message.local_date}</p>}
        <div className={message.role === "assistant" ? "message assistant" : "message user"}>
          {message.role === "assistant" && <span className="assistant-mark"><Sparkles size={15}/></span>}
          <div className="message-content"><p className="message-text">{message.text}</p>
            {message.cards.map((card, index) => <ChatCard key={index} card={card} actions={actions} drafts={drafts?.items ?? []}
              onReply={run => {setComposer({...composer, reply: run}); focusInput();}} onEdit={setEdit}/>)}
            {message.role === "assistant" && <button id={triggerId} className="text-button process-button"
              aria-expanded={showingTrace} aria-controls={traceId} onClick={() => setProcess(showingTrace ? undefined : message.id)}>
              {showingTrace ? "收起执行过程" : "查看执行过程"} <ChevronDown size={13}/>
            </button>}
            {showingTrace && <RunTrace id={traceId} runId={message.run_id} epoch={epoch} actions={actions} close={() => {
              setProcess(undefined);
              document.getElementById(triggerId)?.focus({preventScroll: true});
            }}/>}
          </div>
        </div>
      </div>;
    })}
    {edit && <FoodForm row={edit} day={boot.local_date} today={boot.local_date} actions={actions} onDone={r => {setEdit(undefined);setManualFeedback(r);}}/>}
    {manualFeedback && <Undo result={manualFeedback} actions={actions}/>}
  </div>;
}

export function CommandInput({composer, setComposer, sending, sendError, actions, inputRef, onOpen}: {
  composer: ComposerState; setComposer: (data: ComposerState) => void; sending: boolean; sendError: string;
  actions: PanelActions; inputRef: RefObject<HTMLTextAreaElement | null>; onOpen: () => void;
}) {
  const composing = useRef(false);
  function send() {
    if (!composer.text.trim() || sending || composing.current) return;
    const references = composer.ref ? [composer.ref.reference, ...(composer.ref.related ?? [])] : [];
    onOpen();
    void actions.send(composer.text, references, composer.reply).catch(() => {});
  }
  return <div className="composer">
    {(composer.reply || composer.ref) && <div className="composer-chips">
      {composer.reply && <div className="composer-chip">补充原任务<button aria-label="移除任务关联" onClick={() => setComposer({...composer,reply:undefined})}><X size={14}/></button></div>}
      {composer.ref && <div className="composer-chip">{composer.ref.label} · v{composer.ref.reference.version}
        <button aria-label="移除引用" onClick={() => setComposer({...composer,ref:undefined})}><X size={14}/></button></div>}
    </div>}
    <ErrorLine error={sendError}/>
    <form className="compose-box" onSubmit={e => {e.preventDefault();send();}}>
      <Sparkles size={18} className="compose-spark" aria-hidden="true"/>
      <textarea ref={inputRef} rows={1} maxLength={8000} value={composer.text} placeholder="记录一餐，或说说想调整什么…"
        aria-label="指令" aria-controls="chat-drawer" onFocus={onOpen} onClick={onOpen}
        onChange={e => {onOpen();setComposer({...composer,text:e.target.value});}}
        onCompositionStart={() => {onOpen();composing.current = true;}} onCompositionEnd={() => {composing.current = false;}}
        onKeyDown={e => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229 && !composing.current) {
            e.preventDefault();send();
          }
        }}/>
      <button type="submit" className="send-button" aria-label="发送消息" disabled={!composer.text.trim() || sending}><Send size={17}/></button>
    </form>
    {sending && <span className="sr-only" role="status">正在发送</span>}
  </div>;
}

export function ActiveRuns({runs, epoch, actions}: {runs: Run[]; epoch: number; actions: PanelActions}) {
  const [stopping, setStopping] = useState<string>();
  const [receipt, setReceipt] = useState<Run>();
  const [process, setProcess] = useState<string>();
  const settledId = receipt?.state === "cancel_requested" && !runs.some(r => r.id === receipt.id) ? receipt.id : undefined;
  useEffect(() => {
    if (!settledId) return;
    let current = true;
    api<Run>("/runs/" + settledId).then(run => { if (current) setReceipt(run); }).catch(() => {});
    return () => { current = false; };
  }, [settledId, epoch]);
  const items = receipt && !runs.some(r => r.id === receipt.id) ? [...runs, receipt] : runs;
  return <div className="active-runs">
    {!items.length && <p className="muted">当前没有运行任务</p>}
    {items.map(r => <div key={r.id} className="active-run">
      <span><Clock3 size={16}/>{runNames[r.state] ?? r.state}</span>
      <button id={"active-trigger-" + r.id} className="subtle compact" aria-expanded={process === r.id}
        aria-controls="active-trace" onClick={() => setProcess(process === r.id ? undefined : r.id)}>查看过程</button>
      {["queued", "running", "waiting_input", "cancel_requested"].includes(r.state) &&
        <button className="subtle compact" disabled={r.state === "cancel_requested" || stopping === r.id} onClick={async () => {
          setStopping(r.id);
          try {
            const result = await api<Run>("/runs/" + r.id + "/cancel", {});
            setReceipt(result); actions.refresh();
          } catch (error) { actions.notice(showError(error)); }
          finally { setStopping(undefined); }
        }}>停止</button>}
    </div>)}
    {process && <RunTrace key={process} id="active-trace" runId={process} epoch={epoch} actions={actions} close={() => {
      setProcess(undefined);
      (document.getElementById("active-trigger-" + process) ?? document.getElementById("task-title"))?.focus({preventScroll: true});
    }}/>}
  </div>;
}

function CardMenu({name, children}: {name: string; children: (close: () => void) => ReactNode}) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const id = useId();
  function close() {setOpen(false); button.current?.focus();}
  return <div className="card-options" onKeyDown={e => {
    if (open && e.key === "Escape") {e.preventDefault();e.stopPropagation();close();}
  }}>
    <button type="button" className="icon-btn" ref={button} aria-label={name + "的操作"} aria-expanded={open} aria-controls={id}
      onClick={() => setOpen(value => !value)}><MoreHorizontal size={18}/></button>
    {open && <div className="card-option-list" id={id}>{children(close)}</div>}
  </div>;
}

function ChatCard({card, actions, drafts, onReply, onEdit}: {card: Card; actions: PanelActions; drafts: Row[];
  onReply: (id: string) => void; onEdit: (r: Row) => void}) {
  const [confirm, setConfirm] = useState<string>();
  const [deletion, setDeletion] = useState<Result>();
  if (card.type === "task") return <article className="inset chat-card">
    <strong>{runNames[card.state] ?? "任务状态"}</strong>{card.error?.message && <p className="muted">{card.error.message}</p>}
    {card.error?.details?.candidates?.map((item, i) => <button key={i} className="subtle compact" onClick={() => {
      onReply(card.run_id); void actions.send(item, [], card.run_id).catch(() => {});
    }}>{item}</button>)}
    {card.state === "waiting_input" && <div className="actions">
      <button className="subtle" onClick={() => onReply(card.run_id)}>继续补充</button>
    </div>}
  </article>;
  const {items} = card.result;
  const visible = items.filter(row => !["schedule","reminder","workout_version","nutrition_version"].includes(row.resource_type));
  if (!visible.length && !card.result.plan) return null;
  const inPlace = (row: Row) => {
    if (row.resource_type === "meal_item" && row.current_version !== row.version) actions.open("intake","饮食记录");
    else if (row.resource_type === "meal_item") onEdit(row);
    else if (row.resource_type === "measurement") actions.open("metric-" + row.metric, metricNames[row.metric],
      row.current_version === row.version ? row : undefined);
  };
  return <div className="chat-cards">
    {card.result.plan && <article className="inset chat-card"><strong>已采用 · 正式 v{card.result.schedule_version}</strong>
      <p className="muted">{card.result.effective_from} 生效 · 替换 {card.result.replaced?.length ?? 0} 项训练</p>
      <button className="subtle" onClick={() => actions.open("plans","当前方案")}>查看方案与历史</button></article>}
    {visible.map(row => row.resource_type === "draft" ? (row.state === "draft" ? <DraftCard key={row.id} draft={row}
      current={drafts.find(d => d.id === row.id)} actions={actions}/> : null) :
      <article className="chat-card" key={row.id}>
        <div className="chat-record-line">
          <div><strong>{displayName(row)}</strong>
            {["measurement", "meal_item"].includes(row.resource_type) && <p className="muted"><RecordValue row={row}/></p>}
            {row.resource_type === "review" && <p className="muted">{row.start} 至 {offsetDay(row.end,-1)}</p>}
            {row.resource_type === "memory" && <p className="muted">{row.content}</p>}
          </div>
          <span className="tag"><Check size={12}/>{row.deleted ? "已删除" : row.current_deleted ? "记录已删除" :
            row.current_version !== row.version ? "历史快照" : row.resource_type === "meal_item" ? (
              row.nutrition_state === "ready" ? (row.nutrition_source === "model_estimate" ? "模型估算" : "已记录") :
              row.nutrition_state === "failed" ? "估算失败" : "营养待估算") : "已提交"}</span>
          {!row.deleted && !row.current_deleted && ["measurement","meal_item","review","memory"].includes(row.resource_type) &&
            <CardMenu name={displayName(row)}>{close => <>
              {["measurement","meal_item"].includes(row.resource_type) && <>
                <button onClick={() => {close(); inPlace(row);}}>{row.current_version === row.version ? "修改" : "查看当前记录"}</button>
                {row.current_version === row.version && <><button onClick={() => {close(); actions.cite(row);}}>就此提问</button>
                <button onClick={() => confirm === row.id ? void act(actions, async () => setDeletion(await command(
                  "record.delete", {resource_type: row.resource_type}, row)), "记录已删除", () => {setConfirm(undefined); close();}) :
                  setConfirm(row.id)}>{confirm === row.id ? "确认删除" : "删除"}</button></>}
              </>}
              {row.resource_type === "review" && <>
                <button onClick={() => {close(); actions.open("reviews","周期复盘");}}>查看复盘</button>
                {row.current_version === row.version && <button onClick={() => {close(); actions.cite(row);}}>就此提问</button>}
              </>}
              {row.resource_type === "memory" && <button onClick={() => {close(); actions.open("account","账户与档案");}}>查看记忆</button>}
            </>}</CardMenu>}
        </div>
        {row.resource_type === "meal_item" && (row.nutrition || row.assumptions) && <details className="record-nutrition">
          <summary>营养详情</summary>{row.nutrition && <Nutrition values={row.nutrition}/>}
          {row.assumptions && <p className="muted">{row.assumptions}</p>}
        </details>}
        {row.resource_type === "meal_item" && row.current_local_date && row.current_local_date !== row.local_date &&
          <p className="muted">已移至 {row.current_local_date}</p>}
      </article>)}
    <Undo result={card} actions={actions}/>{deletion && <Undo result={deletion} actions={actions}/>}
  </div>;
}
function RunTrace({id, runId, epoch, actions, close}: {
  id: string; runId: string; epoch: number; actions: PanelActions; close: () => void;
}) {
  const {data, error} = useQuery<Run>("/runs/" + runId, epoch);
  const heading = useRef<HTMLDivElement>(null);
  useEffect(() => {heading.current?.scrollIntoView({block: "nearest"});}, []);
  return <section className="inset trace" id={id} aria-labelledby={id + "-heading"}>
    <div className="section-heading trace-heading" ref={heading}>
      <h3 id={id + "-heading"}>执行过程</h3>
      <button className="icon-btn" aria-label="关闭执行过程" onClick={close}><X size={16}/></button>
    </div>
    <div className="trace-log" role="region" aria-label="执行日志" tabIndex={0} aria-busy={!data && !error}>
      <ErrorLine error={error}/>
      {!data && !error && <p className="muted" role="status">正在加载执行过程…</p>}
      {data && <><p className="muted">{runNames[data.state]} · 第 {data.attempt} 次执行 · {data.budget.active_seconds} 秒</p>
        {data.error?.message && <p>{data.error.message}</p>}
        <p className="muted">已提交 {data.completed.length} 项 · 模型 {data.budget.model_calls}/{data.budget.max_model_calls} · 工具 {data.budget.tool_calls}/{data.budget.max_tool_calls}</p>
        {data.trace.map((t: any) => <div className="trace-row" key={t.id}>
          <span>{t.name}</span><span>{t.status} · {t.elapsed_ms == null ? "进行中" : t.elapsed_ms + " ms"}
           {t.usage?.total_tokens != null ? ` · ${t.usage.total_tokens} tokens` : t.kind === "model" ? " · 用量未知" : ""}
           {t.estimated_cost != null ? ` · 费用估算 ${t.estimated_cost.toFixed(6)}` : ""}</span></div>)}
        {data.state === "failed" && data.error?.retryable && <button className="primary" onClick={() => void act(actions,
          () => api("/runs/" + runId + "/retry", {expected_run_version: data.version}), "未完成部分已加入队列")}>重试未完成部分</button>}
      </>}
    </div>
  </section>;
}
