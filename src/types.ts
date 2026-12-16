export interface VaultStats {
  active_facts: number;
  rules: number;
  skills: number;
  episodes: number;
  pending_proposals: number;
  watchers: number;
}

export interface WatcherItem {
  id: string;
  label: string;
  kind: string;
  target: string;
  enabled: number;
  last_checked_at: string | null;
  last_digest: string | null;
  cooldown_until: string | null;
}

export interface EviLogItem {
  id: string;
  watcher_id: string;
  watcher_label: string;
  novelty: number;
  actionability: number;
  urgency: number;
  interruption_cost: number;
  evi_score: number;
  threshold: number;
  dispatched: number;
  summary: string;
  url: string | null;
  timestamp: string;
}

export interface ProposalItem {
  id: string;
  target_type: string;
  title: string;
  rationale: string;
  expected_delta: string;
  proposed_value: string;
  status: string;
  created_at: string;
  resolved_at: string | null;
}

export interface SessionSummary {
  session_id: string;
  message_count: number;
  last_timestamp: string;
}

export interface NinaStateResponse {
  provider: string;
  model: string;
  workdir: string;
  evi_threshold: number;
  has_nvidia_key: boolean;
  has_gemini_key: boolean;
  has_openrouter_key: boolean;
  has_telegram_token: boolean;
  stats: VaultStats;
  watchers: WatcherItem[];
  evi_logs: EviLogItem[];
  proposals: ProposalItem[];
  sessions: SessionSummary[];
}

export interface TelegramStatusResponse {
  configured: boolean;
  ok?: boolean;
  username?: string;
  first_name?: string;
  chat_id_set?: boolean;
  error?: string;
}

export interface SessionMessage {
  role: string;
  content: string;
  surface: string;
  timestamp: string;
}

export interface ToolTraceItem {
  name: string;
  mode: string;
  duration_ms: number;
  ok: boolean;
}

export interface OrgTicketItem {
  id: string;
  role_name: string;
  title: string;
  status: string;
  token_budget: number;
  tokens_used: number;
  output_brief?: string;
  reviewer_verdict?: string | null;
}

export interface TurnResponse {
  content: string;
  model: string;
  verified: boolean;
  verification_note: string;
  rolled_back: string[];
  proposed_ids: string[];
  new_proposals: ProposalItem[];
  org_run: {
    id: string;
    goal: string;
    status: string;
    total_budget: number;
    tokens_used: number;
    tickets: OrgTicketItem[];
  } | null;
  tokens_used: number;
  duration_ms: number;
  tools: ToolTraceItem[];
  voc: {
    tier: string;
    thinking_level: string;
    provider: string;
    model: string;
    voc_score: number;
    ambiguity: number;
    mutation_risk: number;
    skill_match_score: number;
    matched_skill_name: string | null;
    rationale: string;
  };
}

export interface DoctorResponse {
  provider: string;
  has_key: boolean;
  resolved_model: string;
  chat_models_count: number;
  chat_models_sample: string[];
  chat_ok: boolean;
  chat_sample: string;
  provider_error: string;
  checks: {
    ok: boolean;
    stage: string;
    stdout?: string;
    stderr?: string;
    returncode?: number;
  };
  vault_stats: VaultStats;
}

export interface TestResponse {
  provider: string;
  checks: {
    ok: boolean;
    stage: string;
    stdout?: string;
    stderr?: string;
    returncode?: number;
  };
  live?: {
    model: string;
    content: string;
    tools: ToolTraceItem[];
    verified: boolean;
    tokens_used: number;
    duration_ms: number;
  };
}

export interface VaultDetailsResponse {
  facts: Array<{
    id: number;
    subject: string;
    predicate: string;
    object: string;
    confidence: number;
    valid_from: string;
    valid_until: string | null;
    source_surface: string;
    score?: number;
  }>;
  rules: Array<{
    id: string;
    title: string;
    content: string;
    scope: string;
    version: number;
    active: number;
    created_at: string;
  }>;
  skills: Array<{
    id: string;
    name: string;
    description: string;
    usage_count: number;
    verification_assertion: string;
    created_at: string;
  }>;
  episodes: Array<{
    id: string;
    goal: string;
    surface: string;
    voc_tier: string;
    voc_score: number;
    steps_count: number;
    verified: number;
    summary: string;
    tokens_used: number;
    timestamp: string;
  }>;
  org_runs: Array<{
    id: string;
    goal: string;
    surface: string;
    status: string;
    total_budget: number;
    tokens_used: number;
    created_at: string;
    tickets: OrgTicketItem[];
  }>;
  proposals: ProposalItem[];
}
