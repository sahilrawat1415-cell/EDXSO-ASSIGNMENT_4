export type DataMode = "labeled_test_dataset" | "tavily_supplied" | "supplied_only";
export type PostFocus = "discussion" | "job" | "all";
export type RegionCode =
  | "global"
  | "united_states"
  | "india"
  | "india_bengaluru"
  | "india_delhi_ncr"
  | "india_mumbai"
  | "india_hyderabad"
  | "india_pune"
  | "india_chennai"
  | "india_kolkata"
  | "india_ahmedabad"
  | "india_jaipur"
  | "india_kochi"
  | "india_lucknow"
  | "india_chandigarh"
  | "united_kingdom"
  | "canada"
  | "australia"
  | "uae"
  | "singapore";
export type TargetPersona =
  | "all_ecosystem"
  | "school_consultant_advisor"
  | "former_principal_or_leader"
  | "school_director_owner_trustee"
  | "edu_entrepreneur_network_pro"
  | "multi_school_operator"
  | "school_decision_maker_connector"
  | "custom";
export type RankingPriority = "balanced" | "topic_fit" | "authority" | "engagement";
export type PhraseMatchType = "exact" | "related";
export type AiMode = "groq_qwen" | "deterministic_test";

export type EcosystemIndicator =
  | "school_consultant_advisor"
  | "former_principal_or_leader"
  | "school_director_owner_trustee"
  | "edu_entrepreneur_network_pro"
  | "multi_school_operator"
  | "school_decision_maker_connector";

export interface SuppliedCommentInput {
  post_url: string;
  commenter_name: string;
  profile_url: string;
  comment_text: string;
  current_role?: string | null;
  organization?: string | null;
  location?: string | null;
  headline_or_bio?: string | null;
  comment_date?: string | null;
}

export interface SuppliedPostInput {
  post_url: string;
  author: string;
  published_date?: string | null;
  snippet: string;
  comments?: SuppliedCommentInput[];
}

export interface RunRequestPayload {
  phrase: string;
  data_mode: DataMode;
  supplied_posts: SuppliedPostInput[];
  supplied_comments: SuppliedCommentInput[];
  max_posts: number;
  max_age_days?: number;
  post_focus?: PostFocus;
  region?: RegionCode;
  target_persona?: TargetPersona;
  ranking_priority?: RankingPriority;
  custom_preference?: string;
  ai_mode: AiMode;
}

export interface PostRecord {
  id: string;
  post_url: string;
  author: string;
  published_date: string | null;
  snippet: string;
  commenter_count: number;
  raw_comment_count?: number;
  phrase_match?: PhraseMatchType;
  reactions_count?: number | null;
  comments_count?: number | null;
  followers_count?: number | null;
  applicants_count?: number | null;
  company_name?: string | null;
  location?: string | null;
  credibility_score?: number | null;
}

export interface MatchedPostRef {
  post_id: string;
  post_url: string;
  author: string;
  comment_text: string;
  comment_date: string | null;
}

export interface RankedInfluencer {
  rank: number;
  commenter_id: string;
  name: string;
  profile_url: string;
  current_role: string | null;
  organization: string | null;
  location: string | null;
  ecosystem_indicators: EcosystemIndicator[];
  school_ecosystem_fit: number;
  authority_and_reach: number;
  engagement_intent: number;
  multi_post_bonus: number;
  relevance_score: number;
  confidence: "high" | "medium" | "low";
  match_explanation: string;
  commented_posts: MatchedPostRef[];
  data_origin: string;
}

export interface StageSummary {
  stage_number: number;
  name: string;
  status: "completed" | "warning" | "skipped";
  detail: string;
}

export interface RunResponse {
  run_id: string;
  phrase: string;
  data_mode: DataMode;
  data_label: string;
  ai_mode: string;
  model_name: string;
  post_focus: PostFocus;
  region: RegionCode;
  max_age_days: number;
  target_persona: TargetPersona;
  ranking_priority: RankingPriority;
  custom_preference: string;
  search_window_used?: string;
  created_at: string;
  stages: StageSummary[];
  posts: PostRecord[];
  ranked_influencers: RankedInfluencer[];
  compliance_notice: string;
}

export interface RunListItem {
  run_id: string;
  phrase: string;
  data_mode: DataMode;
  data_label: string;
  ai_mode: string;
  post_focus: PostFocus;
  region: RegionCode;
  max_age_days: number;
  target_persona: TargetPersona;
  ranking_priority: RankingPriority;
  custom_preference: string;
  search_window_used?: string;
  created_at: string;
  post_count: number;
  influencer_count: number;
}

export interface HealthStatus {
  status: string;
  groq_configured: boolean;
  tavily_configured: boolean;
  groq_model: string;
  auth_required?: boolean;
}

const TOKEN_STORAGE_KEY = "edxso_operator_token";

export function getStoredOperatorToken(): string {
  if (typeof window === "undefined") return "";
  return window.localStorage.getItem(TOKEN_STORAGE_KEY) || "";
}

export function setStoredOperatorToken(token: string): void {
  if (typeof window === "undefined") return;
  const trimmed = token.trim();
  if (trimmed) window.localStorage.setItem(TOKEN_STORAGE_KEY, trimmed);
  else window.localStorage.removeItem(TOKEN_STORAGE_KEY);
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = getStoredOperatorToken();
  return token ? { ...extra, "X-Operator-Token": token } : extra;
}

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "/backend";

async function handleJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      if (err?.detail) {
        message = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
      }
    } catch {
      // ignore non-json body
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch(`${API_BASE_URL}/health`, { cache: "no-store" });
  return handleJson<HealthStatus>(res);
}

export async function listRuns(): Promise<RunListItem[]> {
  const res = await fetch(`${API_BASE_URL}/api/runs`, { cache: "no-store" });
  return handleJson<RunListItem[]>(res);
}

export async function createRun(payload: RunRequestPayload): Promise<RunResponse> {
  const res = await fetch(`${API_BASE_URL}/api/runs`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  return handleJson<RunResponse>(res);
}

export async function getRun(runId: string): Promise<RunResponse> {
  const res = await fetch(`${API_BASE_URL}/api/runs/${encodeURIComponent(runId)}`, {
    cache: "no-store",
  });
  return handleJson<RunResponse>(res);
}

export async function parseCommentsCsv(csvText: string): Promise<SuppliedCommentInput[]> {
  const res = await fetch(`${API_BASE_URL}/api/parse-comments-csv`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ csv_text: csvText }),
  });
  return handleJson<SuppliedCommentInput[]>(res);
}

export async function deleteRun(runId: string): Promise<{ deleted: boolean; run_id: string }> {
  const res = await fetch(`${API_BASE_URL}/api/runs/${encodeURIComponent(runId)}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  return handleJson<{ deleted: boolean; run_id: string }>(res);
}

export function getExportUrl(runId: string, format: "csv" | "json"): string {
  return `${API_BASE_URL}/api/runs/${encodeURIComponent(runId)}/export?format=${format}`;
}
