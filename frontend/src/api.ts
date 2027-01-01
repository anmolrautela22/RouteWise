const API_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export interface Project {
  id: number;
  name: string;
  budget_usd: number;
  budget_period: string;
  spent_usd: number;
  lifetime_spent_usd: number;
  budget_period_start: string | null;
  budget_used_pct: number;
  // null = global default applies; 0 = unlimited for this project.
  rate_limit_per_minute: number | null;
}

export interface ProjectCreated extends Project {
  api_key: string;
}

export interface ModelMix {
  model: string;
  tier: string;
  requests: number;
  estimated_cost_usd: number;
}

export interface TokensByModel {
  model: string;
  tier: string;
  requests: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
}

export interface DashboardSummary {
  total_requests: number;
  successful_requests: number;
  cache_hits: number;
  errors: number;
  estimated_cost_usd: number;
  premium_only_cost_usd: number;
  estimated_cost_saved_usd: number;
  latency_p50_ms: number;
  latency_p95_ms: number;
  mock_mode: boolean;
  model_mix: ModelMix[];
  tokens_by_model: TokensByModel[];
  spend_by_project: Project[];
}

export interface RequestItem {
  id: number;
  project: string;
  model: string | null;
  prompt_preview: string;
  routing_reason: string;
  status: string;
  cache_hit: boolean;
  cache_type: string | null;
  similarity: number | null;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  latency_ms: number;
  created_at: string | null;
}

export interface RequestPage {
  items: RequestItem[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface ChatResponse {
  answer: string;
  model: string;
  provider: string;
  tier: string;
  routing_reason: string;
  cache_hit: boolean;
  cache_type: string | null;
  similarity: number | null;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  latency_ms: number;
  mock: boolean;
}

export interface EvalCategory {
  category: string;
  total: number;
  passed: number;
  quality_score: number;
  estimated_cost_usd: number;
}

export interface EvalRun {
  id: number;
  mode: "routed" | "premium_only";
  status: string;
  quality_score: number | null;
  prompt_count: number;
  passed_count: number;
  estimated_cost_usd: number;
  error: string | null;
  created_at: string | null;
  completed_at: string | null;
  categories: EvalCategory[];
}

export interface ApiKeyInfo {
  id: number;
  project_id: number;
  masked_key: string;
  revoked: boolean;
  created_at: string | null;
}

export interface RotatedKey {
  api_key: string;
  key: ApiKeyInfo;
  revoked_key_id: number;
}

export interface DailyUsage {
  date: string;
  requests: number;
  estimated_cost_usd: number;
  cache_hits: number;
  errors: number;
  cheap_requests: number;
  strong_requests: number;
}

export interface ModelInfo {
  id: number;
  name: string;
  provider: string | null;
  tier: string;
  is_premium_baseline: boolean;
  enabled: boolean;
  input_usd_per_1m: number | null;
  output_usd_per_1m: number | null;
  pricing_updated_at: string | null;
  prices_are_estimates: boolean;
}

export interface RoutingSettings {
  long_prompt_chars: number;
  medium_prompt_chars: number;
  multi_question_count: number;
  strong_score_threshold: number;
  strong_keywords: string[];
  cheap_keywords: string[];
}

export interface EvalHistoryRun {
  id: number;
  mode: "routed" | "premium_only";
  status: string;
  quality_score: number | null;
  prompt_count: number;
  passed_count: number;
  estimated_cost_usd: number;
  created_at: string | null;
  completed_at: string | null;
}

export interface RequestDetail {
  id: number;
  project: string;
  project_id: number;
  model: string | null;
  provider: string | null;
  tier: string | null;
  prompt: string | null;
  answer: string | null;
  redacted: boolean;
  routing_reason: string;
  fallback_chain: string[];
  status: string;
  cache_hit: boolean;
  cache_type: string | null;
  similarity: number | null;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
  premium_cost_usd: number;
  latency_ms: number;
  error: string | null;
  created_at: string | null;
}

export interface WebhookDelivery {
  id: number;
  project_id: number;
  project: string;
  threshold_pct: number;
  budget_period: string;
  period: string | null;
  success: boolean;
  status_code: number | null;
  error: string | null;
  attempted_at: string | null;
}

export interface WebhookDeliveryPage {
  items: WebhookDelivery[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface ConfigImportSummary {
  routing_updated: boolean;
  routing_changes: string[];
  models_updated: { name: string; changes: string[] }[];
  models_unchanged: number;
  projects_ignored: number;
}

export interface EvalList {
  runs: EvalRun[];
  mock_mode: boolean;
}

// The admin token lives only in session storage: this tab, until it
// closes. It is sent on dashboard/project/key/eval calls, never on chat
// calls, which use the project API key instead.
const ADMIN_TOKEN_KEY = "routewise_admin_token";

export function storedAdminToken(): string {
  return sessionStorage.getItem(ADMIN_TOKEN_KEY) ?? "";
}

export function forgetAdminToken(): void {
  sessionStorage.removeItem(ADMIN_TOKEN_KEY);
  window.dispatchEvent(new Event("routewise-admin-token"));
}

function saveAdminToken(token: string): void {
  sessionStorage.setItem(ADMIN_TOKEN_KEY, token);
  window.dispatchEvent(new Event("routewise-admin-token"));
}

function isChatCall(init?: RequestInit): boolean {
  const headers = (init?.headers ?? {}) as Record<string, string>;
  return "Authorization" in headers;
}

async function rawFetch(path: string, init?: RequestInit): Promise<Response> {
  const token = storedAdminToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((init?.headers ?? {}) as Record<string, string>),
  };
  if (token && !isChatCall(init)) headers["X-Admin-Token"] = token;
  return fetch(`${API_URL}${path}`, { ...init, headers });
}

async function fetchWithAdminPrompt(
  path: string,
  init?: RequestInit,
): Promise<Response> {
  let response = await rawFetch(path, init);
  if (response.status === 401 && !isChatCall(init)) {
    // The gateway has an admin token set. Ask once, keep it for this
    // tab only, and retry the call that was refused.
    const entered = window.prompt(
      "This RouteWise gateway needs its admin token.",
    );
    if (entered) {
      saveAdminToken(entered.trim());
      response = await rawFetch(path, init);
    }
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetchWithAdminPrompt(path, init);
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: string } | null;
    throw new Error(body?.detail ?? `Request failed (${response.status})`);
  }
  return (await response.json()) as T;
}

export const api = {
  summary: () => request<DashboardSummary>("/dashboard/summary"),
  daily: (days = 14) =>
    request<{ days: DailyUsage[] }>(`/dashboard/daily?days=${days}`),
  projects: () => request<Project[]>("/projects"),
  createProject: (name: string, budgetUsd: number, rateLimitPerMinute?: number | null) =>
    request<ProjectCreated>("/projects", {
      method: "POST",
      body: JSON.stringify({
        name,
        budget_usd: budgetUsd,
        ...(rateLimitPerMinute === undefined || rateLimitPerMinute === null
          ? {}
          : { rate_limit_per_minute: rateLimitPerMinute }),
      }),
    }),
  requests: (params: { q?: string; status?: string; page: number; pageSize: number }) => {
    const query = new URLSearchParams({
      page: String(params.page),
      page_size: String(params.pageSize),
    });
    if (params.q) query.set("q", params.q);
    if (params.status) query.set("status", params.status);
    return request<RequestPage>(`/requests?${query.toString()}`);
  },
  chat: (apiKey: string, prompt: string, tier: "auto" | "cheap" | "strong" = "auto") =>
    request<ChatResponse>("/v1/chat", {
      method: "POST",
      headers: { Authorization: `Bearer ${apiKey}` },
      body: JSON.stringify({ prompt, max_tokens: 256, tier }),
    }),
  keys: (projectId: number) => request<ApiKeyInfo[]>(`/projects/${projectId}/keys`),
  revokeKey: (projectId: number, keyId: number) =>
    request<ApiKeyInfo>(`/projects/${projectId}/keys/${keyId}/revoke`, { method: "POST" }),
  rotateKey: (projectId: number, keyId: number) =>
    request<RotatedKey>(`/projects/${projectId}/keys/${keyId}/rotate`, { method: "POST" }),
  downloadCsv: async (params: { q?: string; status?: string }) => {
    const query = new URLSearchParams();
    if (params.q) query.set("q", params.q);
    if (params.status) query.set("status", params.status);
    const suffix = query.toString();
    const response = await fetchWithAdminPrompt(
      `/requests/export.csv${suffix ? `?${suffix}` : ""}`,
    );
    if (!response.ok) {
      throw new Error(`CSV export failed (${response.status})`);
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "routewise-requests.csv";
    link.click();
    URL.revokeObjectURL(url);
  },
  models: () => request<{ models: ModelInfo[] }>("/models"),
  patchModel: (
    id: number,
    patch: { input_usd_per_1m?: number; output_usd_per_1m?: number; enabled?: boolean },
  ) =>
    request<ModelInfo>(`/models/${id}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  requestDetail: (id: number) => request<RequestDetail>(`/requests/${id}`),
  evals: () => request<EvalList>("/evals"),
  evalHistory: (limit = 20) =>
    request<{ runs: EvalHistoryRun[]; mock_mode: boolean }>(
      `/evals/history?limit=${limit}`,
    ),
  purgeRequests: (olderThanDays: number) =>
    request<{ deleted: number; older_than_days: number; cutoff: string }>(
      "/admin/purge-requests",
      { method: "POST", body: JSON.stringify({ older_than_days: olderThanDays }) },
    ),
  routingSettings: () => request<RoutingSettings>("/settings/routing"),
  patchRoutingSettings: (patch: Partial<RoutingSettings>) =>
    request<RoutingSettings>("/settings/routing", {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  runEvals: () => request<EvalList>("/evals/run", { method: "POST" }),
  webhookDeliveries: (page = 1, pageSize = 10) =>
    request<WebhookDeliveryPage>(
      `/webhooks/deliveries?page=${page}&page_size=${pageSize}`,
    ),
  exportConfig: () => request<Record<string, unknown>>("/admin/config/export"),
  importConfig: (config: unknown) =>
    request<ConfigImportSummary>("/admin/config/import", {
      method: "POST",
      body: JSON.stringify(config),
    }),
};
