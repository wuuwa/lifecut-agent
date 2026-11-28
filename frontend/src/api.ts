export type Row = {
  id: string;
  version: number;
  resource_type: string;
  local_date: string | null;
  updated_at?: string;
  [key: string]: any;
};
export type Ref = { resource_type: string; resource_id: string; version: number };
export type Run = { id: string; state: string; version: number; error?: { code: string; message: string; retryable?: boolean; details?: { candidates?: string[] } }; [key: string]: any };
export type Result = { action_id: string; operation_id: string; command_type: string; reversible: boolean; result: { items: Row[]; run_id?: string; [key: string]: any } };
export type Card = ({type: "action"} & Result) | {type: "task"; run_id: string; state: string; error?: Run["error"]};
export type Message = { id: string; seq: number; run_id: string; text: string; role: string; local_date: string; received_at: string; cards: Card[] };
export type Bootstrap = {
  account: {id: string; username: string; timezone: string};
  local_date: string;
  csrf_token: string;
  metrics: Record<string, Record<string, Row>>;
  profile: Partial<Row>;
  plans: Record<string, any>;
  reminders: {id: string | null; version: number | null; start: string; end: string}[];
  runs: Run[];
  snapshot_cursor: number;
  model_available: boolean;
};

let csrf = "";
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: any = {}) { super(message); }
}

export async function api<T>(path: string, body?: unknown, key?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    if (csrf) headers["X-CSRF-Token"] = csrf;
    if (!path.startsWith("/auth/")) headers["Idempotency-Key"] = key ?? crypto.randomUUID();
  }
  const response = await fetch("/api/v1" + path, {
    credentials: "same-origin", headers,
    ...(body === undefined ? {} : {method: "POST", body: JSON.stringify(body)}),
  });
  const data = await response.json();
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/auth/")) {
      csrf = "";
      window.dispatchEvent(new Event("lifecut-session-expired"));
    }
    throw new ApiError(response.status, data.error?.code ?? "UNKNOWN", data.error?.message ?? "请求暂时无法完成", data.error?.details);
  }
  if (data.csrf_token) csrf = data.csrf_token;
  if (path === "/auth/logout") csrf = "";
  return data;
}

export function command(kind: string, payload: Record<string, unknown> = {}, target?: Pick<Row, "id" | "version">) {
  return api<Result>("/commands", {
    command_type: kind, payload,
    ...(target ? { target_id: target.id, expected_version: target.version } : {}),
  });
}
export const showError = (error: unknown) => error instanceof Error ? error.message : "操作暂时无法完成";

export const metricNames: Record<string, string> = {
  height: "身高", weight: "体重", bmi: "BMI", body_fat: "体脂率", waist: "腰围",
  chest: "胸围", hips: "臀围", arm: "臂围", leg: "腿围",
};
export const metricUnits: Record<string, string> = {
  height: "cm", weight: "kg", bmi: "kg/m²", body_fat: "%", waist: "cm",
  chest: "cm", hips: "cm", arm: "cm", leg: "cm",
};
export const mealNames: Record<string, string> = {breakfast: "早餐", lunch: "午餐", dinner: "晚餐", snack: "加餐", unclassified: "未分类"};
export const runNames: Record<string, string> = {queued: "排队中", running: "正在处理", waiting_input: "等待补充", cancel_requested: "正在停止", cancelled: "已停止", failed: "处理失败", succeeded: "已完成"};
export const workoutStatuses: Record<string, string> = {completed: "完成", partial: "部分完成", skipped: "跳过"};
export const sideNames: Record<string, string> = {unspecified: "未指定", left: "左侧", right: "右侧"};
export const nutrLabels: Record<string, string> = {kcal: "热量", protein: "蛋白质", carbs: "碳水", fat: "脂肪"};
export const convertReference = (item: Row): Ref => ({resource_type: item.resource_type, resource_id: item.id, version: item.version});
export function offsetDay(day: string, offset: number) {
  const date = new Date(day + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}
export function accountClock(iso: string, timezone: string) {
  return new Intl.DateTimeFormat("en-GB", {timeZone: timezone, hour: "2-digit", minute: "2-digit", hourCycle: "h23"}).format(new Date(iso));
}
export function accountInstant(day: string, clock: string, timezone: string) {
  const target = Date.parse(day + "T" + clock + ":00Z");
  const format = new Intl.DateTimeFormat("en-GB", {timeZone: timezone, year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
  let guess = target;
  for (let i = 0; i < 4; i++) {
    const fields = Object.fromEntries(format.formatToParts(new Date(guess)).map(p => [p.type, Number(p.value)]));
    const formatted = Date.UTC(fields.year, fields.month - 1, fields.day, fields.hour, fields.minute);
    if (formatted === target) return new Date(guess).toISOString();
    guess += target - formatted;
  }
  throw new Error("所选时区在该日期没有这个时间，请改用其他时间。");
}
export function shortDay(day: string) { return day?.slice(5).replace("-", "/"); }

export function storeValue<T>(key: string, fallback: T): T {
  try { const value = localStorage.getItem(key); return value ? JSON.parse(value) : fallback; }
  catch { return fallback; }
}
export function saveValue(key: string, value: unknown) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage can be disabled */ }
}
export function displayName(item: Row): string {
  if (item.resource_type === "measurement") return metricNames[item.metric] + (item.side !== "unspecified" ? " · " + sideNames[item.side] : "");
  if (item.resource_type === "meal_item") return item.food;
  if (item.resource_type === "profile") return "档案";
  if (item.resource_type === "draft") return item.kind === "workout" ? "训练方案草稿" : "营养目标草稿";
  if (item.resource_type === "workout_session") return typeof item.description === "string" ? item.description : item.description?.goal ?? "训练";
  if (item.resource_type === "review") return "周期复盘";
  if (item.resource_type === "memory") return "记忆";
  return item.resource_type === "meal" ? mealNames[item.meal_type] : "记录";
}
