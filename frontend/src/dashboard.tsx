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
  const {data: weightTrend} = useQuery<{trend: Row[]; change: number | null}>(`/metrics?metric=weight&start=${start}&end=${tomorrow}`,epoch);
  const {data: meals} = useQuery<{days: {item_count: number; missing_count: number; estimated: boolean;
    totals: Record<string, number | null>; target?: {plan: {content: Record<string, number>}}}[]}>(`/meals?local_date=${boot.local_date}`,epoch);
  const {data: workouts} = useQuery<{items: Row[]}>(`/workouts?start=${boot.local_date}&end=${tomorrow}`,epoch);
  const {data: drafts} = useQuery<{items: Row[]}>("/drafts",epoch);
  const weight = boot.metrics.weight?.unspecified;
  const intake = meals?.days[0], target = intake?.target?.plan.content;
  const kcal = intake?.totals.kcal;
  const gauge = target?.kcal && kcal != null ? Math.min(1,kcal / target.kcal) : 0;
  const today = workouts?.items.filter(item => item.local_date === boot.local_date && item.schedule_state !== "replaced") ?? [];
  const draftCount = drafts?.items.length ?? 0;
  return <>
    <aside aria-label="身体概览" className="dashboard-rail rail-left" inert={concealed}>
      <button className="dashboard-card weight-card" onClick={() => openMetric("weight")}>
        <span className="dashboard-heading"><span>体重</span><span>{weight?.local_date ? shortDay(weight.local_date) : <ArrowUpRight size={15}/>}</span></span>
        <strong className={weight ? "dash-number" : "dash-empty"}>{dashValue(weight?.value)}{weight && <small>kg</small>}</strong>
        <span className="dash-caption">近 30 天{weightTrend?.change != null ? ` · ${weightTrend.change > 0 ? "+" : ""}${weightTrend.change} kg` : ""}</span>
        {!!weightTrend?.trend.length && <TrendChart points={weightTrend.trend} compact/>}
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
      <button className="dashboard-card intake-card" onClick={() => open("intake","饮食记录")}>
        <span className="dashboard-heading"><span>今日已记录热量</span><ArrowUpRight size={15}/></span>
        <span className="energy-overview">
          <span className="energy-ring">
            <svg viewBox="0 0 100 100" aria-hidden="true">
              <circle cx="50" cy="50" r="44" className="energy-ring-track"/>
              {gauge > 0 && <circle cx="50" cy="50" r="44" pathLength="1" strokeDasharray={`${gauge} 1`} className="energy-ring-fill"/>}
            </svg>
            <span><strong className={kcal == null ? "dash-empty" : ""}>{dashValue(kcal,0)}</strong><small>{target?.kcal ? `／ ${dashValue(target.kcal,0)}` : "kcal"}</small></span>
          </span>
          <span className="energy-macros">
            {macros.map(([key, label]) => {
              const actual = intake?.totals[key], goal = target?.[key];
              const ratio = actual != null && goal ? Math.min(100,100 * actual / goal) : 0;
              return <span key={key} className="macro-item"><span>{label}</span>
                <b>{dashValue(actual)}{goal != null ? `／${dashValue(goal)} g` : actual != null ? " g" : ""}</b>
                {goal != null && <i aria-hidden="true"><em style={{width: ratio + "%"}}/></i>}</span>;
            })}
          </span>
        </span>
        {target && <span className="dash-caption">已记录／目标</span>}
        {!!intake?.item_count && <span className="dash-caption">{intake.item_count} 项{intake.estimated ? " · 含估算" : ""}
          {intake.missing_count ? ` · ${intake.missing_count} 项待补` : ""}</span>}
      </button>
      <section className="dashboard-card routine-card">
        <button className="summary-link" onClick={() => open("plans","当前方案")}>
          <span className="dashboard-heading"><span>今日训练</span><Dumbbell size={16}/></span>
          {today.length ? today.map(item => <span className="training-line" key={item.id}>
            <strong>{typeof item.description === "string" ? item.description : item.description?.goal ?? "训练"}</strong>
            <span className="dash-caption">{item.log ? workoutStatuses[item.log.status] : "待执行"}
              {item.log?.duration_minutes != null || item.description?.duration_minutes != null ?
                ` · ${item.log?.duration_minutes ?? item.description.duration_minutes} 分钟` : ""}</span></span>) :
            <strong className="dash-empty">未记录</strong>}
        </button>
        {!!draftCount && <button className="notice-link" onClick={() => open("plans","当前方案")}>
          <Sparkles size={15}/>{draftCount} 份草稿待采用<ArrowUpRight size={14}/></button>}
        {!!boot.reminders.length && <button className="notice-link" onClick={() => open("reviews","周期复盘")}>
          <CalendarDays size={15}/>周期复盘待处理<ArrowUpRight size={14}/></button>}
      </section>
    </aside>
  </>;
}
