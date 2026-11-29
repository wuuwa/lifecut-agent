// 原型示例数据（非真实用户数据）与详情 / 对话 HTML 生成
export type Metric = {
  key: string; name: string; code: string; unit: string; value: number; digits: number; source: string;
  side?: string; better: "down" | "up" | "none"; series: { date: string; value: number }[];
};

function rng(seed: number) {
  return () => { seed |= 0; seed = seed + 0x6d2b79f5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
}
const END = new Date("2026-11-29T12:00:00Z");
function series(end: number, drift: number, noise: number, seed: number, digits = 1) {
  const r = rng(seed), n = 31, out: { date: string; value: number }[] = [];
  for (let i = 0; i < n; i++) {
    const d = new Date(END.getTime() - (n - 1 - i) * 3 * 864e5);
    const base = end + drift * Math.pow(1 - i / (n - 1), 1.15);
    const v = i === n - 1 ? end : base + noise * (r() - .5) * 2;
    out.push({ date: d.toISOString().slice(0, 10), value: +v.toFixed(digits) });
  }
  return out;
}
const weight = series(72.0, 3.4, .35, 7);
export const METRICS: Record<string, Metric> = {
  weight: { key: "weight", name: "体重", code: "WEIGHT", unit: "kg", value: 72.0, digits: 1, source: "用户记录", better: "down", series: weight },
  bmi: { key: "bmi", name: "BMI", code: "BMI", unit: "kg/m²", value: 24.9, digits: 1, source: "计算值", better: "down",
    series: weight.map(p => ({ date: p.date, value: +(p.value / 1.7 / 1.7).toFixed(1) })) },
  body_fat: { key: "body_fat", name: "体脂率", code: "BODY FAT", unit: "%", value: 21.3, digits: 1, source: "体脂秤估算", better: "down", series: series(21.3, 2.2, .3, 11) },
  height: { key: "height", name: "身高", code: "HEIGHT", unit: "cm", value: 170.0, digits: 1, source: "用户记录", better: "none", series: series(170, 0, .05, 3) },
  chest: { key: "chest", name: "胸围", code: "CHEST", unit: "cm", value: 96.5, digits: 1, source: "用户记录", better: "none", series: series(96.5, .9, .3, 5) },
  waist: { key: "waist", name: "腰围", code: "WAIST", unit: "cm", value: 82.0, digits: 1, source: "用户记录", better: "down", series: series(82.0, 4.2, .4, 9) },
  hips: { key: "hips", name: "臀围", code: "HIPS", unit: "cm", value: 98.0, digits: 1, source: "用户记录", better: "down", series: series(98.0, 1.7, .3, 13) },
  arm: { key: "arm", name: "臂围", code: "ARM · R", unit: "cm", value: 31.5, digits: 1, source: "用户记录", side: "右侧", better: "up", series: series(31.5, -.6, .2, 17) },
  leg: { key: "leg", name: "腿围", code: "THIGH · R", unit: "cm", value: 55.0, digits: 1, source: "用户记录", side: "右侧", better: "none", series: series(55.0, .9, .3, 19) },
};
export const NUTRITION = { kcal: 1200, target: 1850, protein: [68, 120], carbs: [142, 210], fat: [38, 60] };
export const TRAINING = { title: "上肢推 · 胸肩三头", minutes: 45, week: "第 2 / 4 周", next: "卧推 4×8 · 推举 3×10 · 臂屈伸 3×12" };

export function delta(m: Metric, days = 30) {
  const s = m.series, last = s[s.length - 1], cut = new Date(END.getTime() - days * 864e5).toISOString().slice(0, 10);
  const from = s.find(p => p.date >= cut) ?? s[0];
  const d = +(last.value - from.value).toFixed(m.digits);
  const good = m.better === "none" || d === 0 ? "flat" : (d < 0) === (m.better === "down") ? "good" : "bad";
  return { d, good, text: `${d > 0 ? "▲" : d < 0 ? "▼" : "■"} ${Math.abs(d).toFixed(m.digits)} ${m.unit}` };
}

export function spark(values: number[], w: number, h: number, pad = 6) {
  const min = Math.min(...values), max = Math.max(...values), span = max - min || 1;
  const pts = values.map((v, i) => [pad + i * (w - pad * 2) / Math.max(1, values.length - 1), pad + (1 - (v - min) / span) * (h - pad * 2)]);
  const line = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
  return { line, area: `${line} L ${pts[pts.length - 1][0].toFixed(1)} ${h} L ${pts[0][0].toFixed(1)} ${h} Z`, pts, min, max };
}

const RANGES: [string, number][] = [["7天", 7], ["30天", 30], ["90天", 90], ["全部", 999]];
export function detailHTML(key: string, days = 30) {
  const m = METRICS[key];
  const cut = new Date(END.getTime() - days * 864e5).toISOString().slice(0, 10);
  const s = m.series.filter(p => p.date >= cut);
  const data = s.length > 1 ? s : m.series.slice(-2);
  const sp = spark(data.map(p => p.value), 360, 150, 10);
  const dl = delta(m, days);
  const avg = data.reduce((a, p) => a + p.value, 0) / data.length;
  const last = sp.pts[sp.pts.length - 1];
  const grid = [0, 1, 2, 3].map(i => `<line x1="0" x2="360" y1="${10 + i * 43.3}" y2="${10 + i * 43.3}"/>`).join("");
  const rows = [...m.series].reverse().slice(0, 5).map((p, i) => `<li><span>${p.date.slice(5)}</span><b>${p.value.toFixed(m.digits)} <small>${m.unit}</small></b>
    <em>${i === 0 ? m.source : "用户记录"}</em><button>修改</button></li>`).join("");
  return `<div class="dt-head"><span class="dt-kicker">${m.code}<i></i>METRIC DETAIL</span><button class="dt-close" aria-label="关闭">✕</button></div>
  <h2 class="dt-title">${m.name}${m.side ? `<small>${m.side}</small>` : ""}</h2>
  <div class="dt-value"><span>${m.value.toFixed(m.digits)}</span><small>${m.unit}</small></div>
  <div class="dt-meta"><span class="dt-delta ${dl.good}">${dl.text} · ${days > 900 ? "全部" : days + "天"}</span><span>最近测量 11-29 · ${m.source}</span></div>
  <div class="dt-range">${RANGES.map(([l, d]) => `<button data-days="${d}" class="${d === days ? "on" : ""}">${l}</button>`).join("")}</div>
  <svg class="dt-chart" viewBox="0 0 360 170" preserveAspectRatio="none">
    <defs><linearGradient id="dtg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" class="g0"/><stop offset="1" class="g1"/></linearGradient></defs>
    <g class="grid">${grid}</g><path class="area" d="${sp.area}" fill="url(#dtg)"/><path class="line" d="${sp.line}"/>
    ${sp.pts.map(p => `<circle class="pt" cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="1.8"/>`).join("")}
    <circle class="pt-last-ring" cx="${last[0]}" cy="${last[1]}" r="7"/><circle class="pt-last" cx="${last[0]}" cy="${last[1]}" r="3.5"/>
    <text x="2" y="166" class="ax">${data[0].date.slice(5)}</text><text x="358" y="166" class="ax" text-anchor="end">${data[data.length - 1].date.slice(5)}</text>
  </svg>
  <div class="dt-stats"><div><span>最低</span><b>${sp.min.toFixed(m.digits)}</b></div><div><span>最高</span><b>${sp.max.toFixed(m.digits)}</b></div>
    <div><span>均值</span><b>${avg.toFixed(m.digits)}</b></div><div><span>测量</span><b>${data.length}<small>次</small></b></div></div>
  <h3 class="dt-sub">最近记录</h3><ul class="dt-list">${rows}</ul>
  <div class="dt-actions"><button class="dt-primary">＋ 记录新数据</button><button class="dt-ask">就此提问</button></div>`;
}

export function chatHTML() {
  return `<div class="ch-head"><span>主对话</span><button class="ch-close" aria-label="收起">✕</button></div>
  <div class="ch-body">
    <div class="ch-msg user">早餐吃了两个鸡蛋，一杯牛奶</div>
    <div class="ch-msg bot"><p>已记录早餐 2 项。</p>
      <div class="ch-card"><b>鸡蛋 × 2</b><span>早餐 · 140 kcal · 蛋白质 12 g</span><em>已提交</em></div>
      <div class="ch-card"><b>牛奶 250 ml</b><span>早餐 · 160 kcal · 蛋白质 8 g</span><em>已提交</em></div>
      <div class="ch-ops"><button>撤销</button><button>查看过程</button></div></div>
    <div class="ch-msg user">今天腰围 82</div>
    <div class="ch-msg bot"><p>腰围 82.0 cm 已保存，比 30 天前下降 2.1 cm。</p></div>
  </div>
  <form class="ch-compose"><input placeholder="继续说点什么…"/><button>发送</button></form>`;
}
