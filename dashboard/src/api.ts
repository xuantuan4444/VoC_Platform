export type Alert = {
  fingerprint: string;
  topic: string;
  severity: "high" | "medium" | "low";
  status?: "open" | "acknowledged" | "resolved";
  message: string;
  evidence_ids: string[];
  source_coverage: number;
};

export type Trend = {
  brand: string;
  topic: string;
  current_count: number;
  previous_count: number;
  change_pct: number;
  trend: string;
  current_negative_pct: number;
  source_coverage: number;
};

export type DashboardSnapshot = {
  schema_version: string;
  run_id: string;
  analysis_as_of: string;
  window_start: string;
  feedback_count: number;
  data_origin_breakdown: Record<string, number>;
  execution_engine: string;
  node_errors: { node: string; error: string }[];
  executive_summary: string;
  dashboard_data: {
    kpis: { total_feedback: number; negative_pct: number; top_issue: string | null; open_alerts: number };
    alerts: Alert[];
    sentiment_summary: Record<string, number>;
    topic_summary: Array<Record<string, unknown>>;
    trend_analysis: Trend[];
    root_causes: Array<Record<string, unknown>>;
    benchmark: Array<Record<string, unknown>>;
    role_views: Record<string, Record<string, unknown>>;
  };
};

async function parse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `API error ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export const fetchDashboard = () => fetch("/api/v1/dashboard/latest").then(parse<DashboardSnapshot>);

export const loadDemo = () =>
  fetch("/api/v1/demo/load", { method: "POST" }).then(parse<{ result: DashboardSnapshot }>);

export const updateAlertStatus = (fingerprint: string, status: string) =>
  fetch(`/api/v1/alerts/${encodeURIComponent(fingerprint)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  }).then(parse<Record<string, string>>);
