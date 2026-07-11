import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Pie, PieChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { DashboardSnapshot, fetchDashboard, loadDemo, updateAlertStatus } from "./api";

const ROLES = [
  ["leadership", "Business Leadership"],
  ["customer_service", "Customer Service"],
  ["commercial", "Commercial"],
  ["marketing", "Marketing"],
  ["ecommerce", "E-commerce"],
] as const;

const SENTIMENT_COLORS: Record<string, string> = {
  positive: "#10b981", neutral: "#94a3b8", negative: "#f43f5e",
};

const formatTime = (value: string) => new Intl.DateTimeFormat("vi-VN", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Ho_Chi_Minh",
}).format(new Date(value));

const asRecords = (value: unknown): Array<Record<string, any>> => Array.isArray(value) ? value : [];

function Card({ title, children, className = "" }: { title?: string; children: React.ReactNode; className?: string }) {
  return <section className={`card ${className}`}>{title && <h2>{title}</h2>}{children}</section>;
}

function Kpis({ data }: { data: DashboardSnapshot }) {
  const kpis = data.dashboard_data.kpis;
  const cards = [
    ["Tổng feedback", kpis.total_feedback.toLocaleString("vi-VN"), "Trong rolling window"],
    ["Tỷ lệ tiêu cực", `${kpis.negative_pct}%`, "Toàn bộ kênh Guardian"],
    ["Top issue", kpis.top_issue || "—", "Theo số lượt đề cập"],
    ["Alert đang mở", kpis.open_alerts, kpis.open_alerts ? "Cần xử lý" : "Không có spike"],
  ];
  return <div className="kpi-grid">{cards.map(([label, value, hint]) =>
    <Card key={label as string} className="kpi-card">
      <span>{label}</span><strong>{value}</strong><small>{hint}</small>
    </Card>)}</div>;
}

function AlertPanel({ data, refresh }: { data: DashboardSnapshot; refresh: () => void }) {
  const [busy, setBusy] = useState(false);
  const acknowledge = async (fingerprint: string) => {
    setBusy(true);
    try { await updateAlertStatus(fingerprint, "acknowledged"); await refresh(); } finally { setBusy(false); }
  };
  if (!data.dashboard_data.alerts.length) return <div className="no-alert">Không có emerging issue vượt ngưỡng cảnh báo.</div>;
  return <div className="alert-stack">{data.dashboard_data.alerts.map((alert) =>
    <article className={`alert alert-${alert.severity}`} key={alert.fingerprint}>
      <div><span className="severity">{alert.severity}</span><h3>{alert.topic}</h3><p>{alert.message}</p>
        <small>{alert.source_coverage} nguồn · {alert.evidence_ids.length} evidence IDs · {alert.status || "open"}</small></div>
      {alert.status !== "acknowledged" && <button disabled={busy} onClick={() => acknowledge(alert.fingerprint)}>Xác nhận</button>}
    </article>)}</div>;
}

function SentimentChart({ summary }: { summary: Record<string, number> }) {
  const data = Object.entries(summary).map(([name, value]) => ({ name, value }));
  return <div className="chart"><ResponsiveContainer width="100%" height={230}>
    <PieChart><Pie data={data} dataKey="value" nameKey="name" innerRadius={55} outerRadius={85} paddingAngle={3}>
      {data.map((item) => <Cell key={item.name} fill={SENTIMENT_COLORS[item.name] || "#64748b"} />)}
    </Pie><Tooltip /><Legend /></PieChart>
  </ResponsiveContainer></div>;
}

function Leadership({ data, refresh }: { data: DashboardSnapshot; refresh: () => void }) {
  const roots = data.dashboard_data.root_causes;
  return <><Kpis data={data} /><div className="two-col">
    <Card title="Tóm tắt điều hành" className="summary-card"><p>{data.executive_summary}</p></Card>
    <Card title="Sentiment"><SentimentChart summary={data.dashboard_data.sentiment_summary} /></Card>
  </div><Card title="Proactive alerts"><AlertPanel data={data} refresh={refresh} /></Card>
    {roots.length > 0 && <Card title="Root-cause hypothesis"><div className="root-grid">{roots.map((root, i) =>
      <article key={i}><h3>{String(root.topic)}</h3><p>{String(root.root_cause_hypothesis)}</p>
        <small>Confidence: {String(root.confidence)} · {String(root.limitations)}</small></article>)}</div></Card>}</>;
}

function CustomerService({ view }: { view: Record<string, unknown> }) {
  const queue = asRecords(view.action_queue);
  return <Card title={`Action queue · ${queue.length}`}><div className="table-wrap"><table><thead><tr>
    <th>Priority</th><th>Kênh</th><th>Topic</th><th>Feedback</th><th>Trạng thái</th>
  </tr></thead><tbody>{queue.map((item) => <tr key={String(item.feedback_id)}>
    <td><span className={`priority priority-${item.priority}`}>P{item.priority}</span></td><td>{item.source}</td>
    <td>{item.topic}</td><td className="feedback-cell">{item.text}</td>
    <td>{item.escalated ? "Escalated" : item.resolved === false ? "Unresolved" : "Review"}</td>
  </tr>)}</tbody></table></div></Card>;
}

function Commercial({ view }: { view: Record<string, unknown> }) {
  const rows = asRecords(view.benchmark);
  return <Card title="Competitive benchmark"><p className="muted">Điểm 1–5; sample count được hiển thị để tránh kết luận quá mức.</p>
    <div className="table-wrap"><table><thead><tr><th>Nhóm sản phẩm</th><th>Guardian</th><th>Hasaki</th><th>Watsons</th><th>Cỡ mẫu G/H/W</th><th>Guardian yếu hơn ở</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={String(row.category)}><td>{row.category}</td><td className="score">{row.guardian_score ?? "—"}</td>
      <td>{row.hasaki_score ?? "—"}</td><td>{row.watsons_score ?? "—"}</td>
      <td>{row.sample_counts ? Object.values(row.sample_counts as object).join(" / ") : "—"}</td><td>{(row.guardian_weaker_at || []).join(", ") || "—"}</td></tr>)}</tbody></table></div></Card>;
}

function Marketing({ view }: { view: Record<string, unknown> }) {
  const trends = asRecords(view.trends).slice(0, 10);
  return <><Card title="Topic velocity · 3 ngày gần nhất"><div className="chart-wide"><ResponsiveContainer width="100%" height={370}>
    <BarChart data={trends} layout="vertical" margin={{ left: 45, right: 20 }}><CartesianGrid strokeDasharray="3 3" horizontal={false} />
      <XAxis type="number" /><YAxis dataKey="topic" type="category" width={130} tick={{ fontSize: 12 }} /><Tooltip /><Legend />
      <Bar dataKey="previous_count" name="3 ngày trước" fill="#94a3b8" radius={[0, 4, 4, 0]} />
      <Bar dataKey="current_count" name="3 ngày hiện tại" fill="#0ea5e9" radius={[0, 4, 4, 0]} />
    </BarChart></ResponsiveContainer></div></Card></>;
}

function Ecommerce({ view }: { view: Record<string, unknown> }) {
  const issues = asRecords(view.issues);
  const sources = asRecords(view.source_breakdown).filter((row) => row.brand === "Guardian");
  return <div className="two-col"><Card title="E-commerce issues"><div className="issue-list">{issues.map((item) =>
    <article key={String(item.topic)}><div><h3>{item.topic}</h3><small>{item.source_coverage} nguồn · {item.current_negative_pct}% tiêu cực</small></div>
      <strong>{item.current_count}</strong></article>)}</div></Card>
    <Card title="Breakdown theo nguồn"><div className="source-list">{sources.map((row) => <div key={String(row.source)}>
      <span>{row.source}</span><strong>{row.count}</strong></div>)}</div></Card></div>;
}

export default function App() {
  const [snapshot, setSnapshot] = useState<DashboardSnapshot | null>(null);
  const [role, setRole] = useState<(typeof ROLES)[number][0]>("leadership");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const refresh = useCallback(async () => {
    try { setSnapshot(await fetchDashboard()); setError(""); }
    catch (err) { setError(err instanceof Error ? err.message : "Không tải được dashboard"); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { void refresh(); const timer = window.setInterval(refresh, 5000); return () => clearInterval(timer); }, [refresh]);
  const load = async () => { setLoading(true); try { const response = await loadDemo(); setSnapshot(response.result); setError(""); } catch (err) { setError(String(err)); } finally { setLoading(false); } };
  const view = useMemo(() => snapshot?.dashboard_data.role_views[role] || {}, [snapshot, role]);

  return <div className="app-shell"><header className="topbar"><div className="brand-mark">G</div><div>
    <p className="eyebrow">GUARDIAN · VOICE OF CUSTOMER</p><h1>Customer Pulse</h1></div>
    <div className="live"><span /> LIVE INSIGHTS</div></header>
    <nav className="role-nav">{ROLES.map(([key, label]) => <button className={role === key ? "active" : ""} key={key} onClick={() => setRole(key)}>{label}</button>)}</nav>
    <main>{loading && !snapshot ? <div className="state-card">Đang tải insight…</div> : error && !snapshot ? <div className="state-card">
      <h2>Chưa có snapshot</h2><p>{error}</p><button className="primary" onClick={load}>Nạp dữ liệu demo</button></div> : snapshot && <>
      <div className="context-bar"><span>As of <b>{formatTime(snapshot.analysis_as_of)}</b></span><span>{snapshot.feedback_count.toLocaleString("vi-VN")} feedback</span>
        <span>Origin: {Object.entries(snapshot.data_origin_breakdown).map(([k, v]) => `${k} ${v}`).join(" · ")}</span><span>{snapshot.execution_engine}</span></div>
      {error && <div className="inline-error">Mất kết nối tạm thời: {error}</div>}
      {role === "leadership" && <Leadership data={snapshot} refresh={refresh} />}
      {role === "customer_service" && <CustomerService view={view} />}
      {role === "commercial" && <Commercial view={view} />}
      {role === "marketing" && <Marketing view={view} />}
      {role === "ecommerce" && <Ecommerce view={view} />}
    </>}</main><footer>Schema {snapshot?.schema_version || "1.0"} · Insight is evidence-backed and should be validated with operational data.</footer></div>;
}
