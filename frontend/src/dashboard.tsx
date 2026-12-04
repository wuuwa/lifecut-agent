import { ArrowUpRight, CalendarDays, Dumbbell, Sparkles } from "lucide-react";
import { type Bootstrap, metricNames, offsetDay, type Row, shortDay, workoutStatuses } from "./api";
import { TrendChart, useQuery } from "./panels";

const dashValue = (v?: number | null, digits = 1) => v == null ? "未记录" : v.toLocaleString("zh-CN", {maximumFractionDigits: digits});
const macros = [["protein","蛋白质"],["carbs","碳水"],["fat","脂肪"]] as const;

export function Dashboard({boot, epoch, open, openMetric, concealed}: {
  boot: Bootstrap; epoch: number; open: (id: string, title: string) => boolean;
  openMetric: (id: string) => void; concealed: boolean;
}) {
  const start = offsetDay(boot.local_date, -29), tomorrow = offsetDay(boot.local_date, 1);
  const {data: weightTrend, error: weightError} = useQuery<{trend: Row[]; change: number | null}>(`/metrics?metric=weight&start=${start}&end=${tomorrow}`,epoch);
  const {data: meals, error: mealsError} = useQuery<{days: {item_count: number; missing_count: number; estimated: boolean;
    totals: Record<string, number | null>; target?: {plan: {content: Record<string, number>}}}[]}>(`/meals?local_date=${boot.local_date}`,epoch);
  const {data: workouts, error: workoutsError} = useQuery<{items: Row[]}>(`/workouts?start=${boot.local_date}&end=${tomorrow}`,epoch);
  const {data: drafts, error: draftsError} = useQuery<{items: Row[]}>("/drafts",epoch);
  const weight = boot.metrics.weight?.unspecified;
  const intake = meals?.days[0], target = intake?.target?.plan.content;
  const kcal = intake?.totals.kcal;
  const gauge = target?.kcal && kcal != null ? Math.min(1,kcal / target.kcal) : 0;
  const today = workouts?.items.filter(item => item.local_date === boot.local_date && item.schedule_state !== "replaced") ?? [];
  const draftCount = drafts?.items.length ?? 0;
  return <>
    <aside aria-label="身体概览" className="dashboard-rail rail-left" inert={concealed}>
      <div className="rail-heading"><h2>身体概览</h2><span>最近记录</span></div>
      <button className="dashboard-card weight-card" onClick={() => openMetric("weight")}>
        <span className="dashboard-heading"><span>当前体重</span><span className="dashboard-meta">
          {weight?.local_date && shortDay(weight.local_date)}<ArrowUpRight size={15} aria-hidden="true"/></span></span>
        <strong className={weight ? "dash-number" : "dash-empty"}>{dashValue(weight?.value)}{weight && <small>kg</small>}</strong>
        {!weight && <span className="dashboard-action">记录第一次体重<ArrowUpRight size={13} aria-hidden="true"/></span>}
        {weightTrend && <span className="dash-caption weight-change">{weightTrend.change != null ? <>
          近 30 天变化 <b>{weightTrend.change > 0 ? "+" : ""}{dashValue(weightTrend.change)} kg</b>
        </> : weightTrend.trend.length ? "近 30 天 · 记录积累中" : "近 30 天暂无测量"}</span>}
        {!weightTrend && !weightError && <span className="dashboard-status" role="status">正在读取体重趋势…</span>}
        {!!weightTrend?.trend.length && <TrendChart points={weightTrend.trend} compact/>}
        {weightError && <span className="dashboard-status is-error" role="status">
          {weightTrend ? "趋势更新失败，保留上次数据" : "趋势暂时无法读取，点此查看记录"}</span>}
      </button>
      <div className="dashboard-pair">
        {["bmi","body_fat"].map(key => {
          const row = boot.metrics[key]?.unspecified;
          return <button className="dashboard-card quick-metric" key={key} onClick={() => openMetric(key)}>
            <span className="dashboard-heading"><span>{metricNames[key]}</span></span>
            <strong className={row ? "dash-small-number" : "dash-empty"}>{dashValue(row?.value)}
              {row && key === "body_fat" && <small>%</small>}</strong>
            {row && <span className="dash-caption">{key === "bmi" ? "计算值" : row.source}</span>}
          </button>;
        })}
      </div>
    </aside>
    <aside aria-label="今日概览" className="dashboard-rail rail-right" inert={concealed}>
      <div className="rail-heading"><h2>今日概览</h2><span>{shortDay(boot.local_date)}</span></div>
      <button className="dashboard-card intake-card" onClick={() => open("intake","饮食记录")}
        aria-busy={!meals && !mealsError}>
        <span className="dashboard-heading"><span>今日饮食</span><ArrowUpRight size={15} aria-hidden="true"/></span>
        {!meals ? <span className="dashboard-empty">
          <strong>{mealsError ? "饮食记录暂时无法读取" : "正在读取今日饮食…"}</strong>
          {mealsError && <span className="dashboard-action">打开饮食记录<ArrowUpRight size={13} aria-hidden="true"/></span>}
        </span> : !intake?.item_count ? <span className="dashboard-empty">
          <strong>今天吃了什么？</strong>
          <span className="dash-caption">记下第一餐，开始了解今天的摄入。</span>
          <span className="dashboard-action">记录今天的饮食<ArrowUpRight size={13} aria-hidden="true"/></span>
        </span> : <>
        <span className="dash-caption">已记录热量</span>
        <span className="energy-overview">
          <span className="energy-ring">
            <svg viewBox="0 0 100 100" aria-hidden="true">
              <circle cx="50" cy="50" r="44" className="energy-ring-track"/>
              {gauge > 0 && <circle cx="50" cy="50" r="44" pathLength="1" strokeDasharray={`${gauge} 1`} className="energy-ring-fill"/>}
            </svg>
            <span><strong className={kcal == null ? "dash-empty" : ""}>{kcal == null ? "待补充" : dashValue(kcal,0)}</strong><small>kcal</small></span>
          </span>
          <span className="energy-macros">
            {macros.map(([key, label]) => {
              const actual = intake?.totals[key], goal = target?.[key];
              const ratio = actual != null && goal ? Math.min(100,100 * actual / goal) : 0;
              return <span key={key} className="macro-item"><span>{label}</span>
                <b>{actual == null ? "待补" : dashValue(actual)}{goal != null ? `／${dashValue(goal)} g` : actual != null ? " g" : ""}</b>
                {goal != null && <i aria-hidden="true"><em style={{width: ratio + "%"}}/></i>}</span>;
            })}
          </span>
        </span>
        {target?.kcal != null && <span className="dash-caption">每日目标 {dashValue(target.kcal,0)} kcal</span>}
        {!!intake?.item_count && <span className="dash-caption">{intake.item_count} 项{intake.estimated ? " · 含估算" : ""}
          {intake.missing_count ? ` · ${intake.missing_count} 项待补` : ""}</span>}
        </>}
        {mealsError && meals && <span className="dashboard-status is-error" role="status">更新失败，保留上次饮食数据</span>}
      </button>
      <section className="dashboard-card routine-card">
        <button className="summary-link" onClick={() => open("plans","当前方案")} aria-busy={!workouts && !workoutsError}>
          <span className="dashboard-heading"><span>今日训练</span><Dumbbell size={16} aria-hidden="true"/></span>
          {!workouts ? <span className="dashboard-empty"><strong>
            {workoutsError ? "训练安排暂时无法读取" : "正在读取训练安排…"}</strong>
            {workoutsError && <span className="dashboard-action">查看当前方案<ArrowUpRight size={13} aria-hidden="true"/></span>}
          </span> : today.length ? today.map(item => <span className="training-line" key={item.id}>
            <strong>{typeof item.description === "string" ? item.description : item.description?.goal ?? "训练"}</strong>
            <span className="dash-caption">{item.log ? workoutStatuses[item.log.status] : "待执行"}
              {item.log?.duration_minutes != null || item.description?.duration_minutes != null ?
                ` · ${item.log?.duration_minutes ?? item.description.duration_minutes} 分钟` : ""}</span></span>) :
            <span className="dashboard-empty"><strong>今天暂无训练安排</strong>
              <span className="dashboard-action">查看或制定方案<ArrowUpRight size={13} aria-hidden="true"/></span></span>}
          {workoutsError && workouts && <span className="dashboard-status is-error" role="status">更新失败，保留上次训练数据</span>}
        </button>
        {!!draftCount && <button className="notice-link" onClick={() => open("plans","当前方案")}>
          <Sparkles size={15}/>{draftCount} 份草稿待采用<ArrowUpRight size={14}/></button>}
        {!!boot.reminders.length && <button className="notice-link" onClick={() => open("reviews","周期复盘")}>
          <CalendarDays size={15}/>周期复盘待处理<ArrowUpRight size={14}/></button>}
        {draftsError && <p className="dashboard-status is-error" role="status">
          {drafts ? "草稿状态更新失败" : "草稿状态暂时无法读取"}</p>}
      </section>
    </aside>
  </>;
}
