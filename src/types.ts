export type ThemeMode = "system" | "light" | "dark";
export type TerminalSkin = "lingonberry" | "warm" | "mono";
export type WorkspaceTab = "terminal" | "runway" | "vault" | "persona";

export interface VaultStats {
  active_facts: number;
  rules: number;
  skills: number;
  episodes: number;
  pending_proposals: number;
  watchers: number;
  kb_chunks?: number;
  open_backlog?: number;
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

export interface BacklogItem {
  id: string;
  title: string;
  category: string;
  rationale: string;
  status: string;
  priority?: number;
  pillar?: string;
  acceptance_criteria?: string;
  source_digest_id?: string | null;
  branch_name?: string | null;
  verification_evidence?: string | null;
  created_at: string;
  updated_at?: string | null;
}

export interface DigestItem {
  id: string;
  title: string;
  summary: string;
  items_count: number;
  created_at: string;
}

export interface CheckpointItem {
  id: string;
  label: string;
  snapshot_path: string;
  git_branch?: string;
  git_head?: string;
  created_at: string;
}

export interface KbChunkItem {
  id: string;
  doc_id: string;
  source: string;
  title: string;
  content: string;
  created_at: string;
  score: number;
  match_mode: string;
}

export interface DigestParseResponse {
  ok: boolean;
  mode: string;
  digest: DigestItem;
  kb: { doc_id: string; chunks_added: number };
  tickets: BacklogItem[];
}

export interface DigestRunResponse {
  ok: boolean;
  error?: string;
  ticket_id?: string;
  ticket?: BacklogItem;
  content?: string;
  verified?: boolean;
  verification_note?: string;
  rolled_back?: string[];
  model?: string;
  provider_used?: string;
  tokens_used?: number;
  duration_ms?: number;
  completed?: number;
  blocked?: number;
  total_tokens?: number;
}

export interface ProviderCooldownInfo {
  remaining_s: number;
  reason: string;
  model?: string;
  consecutive_failures?: number;
}

export interface SlashCommandMeta {
  cmd: string;
  usage: string;
  description: string;
}

export interface EvalSummary {
  total: number;
  verified_count: number;
  pass_rate: number;
  avg_eval_score: number;
  recent_flags: Record<string, number>;
  consecutive_failures: number;
}

export interface GoalItem {
  id: number;
  title: string;
  acceptance: string;
  status: string;
  priority: number;
  provenance: string;
  next_action: string | null;
  attempts: number;
  blocker: string | null;
  due_ts: number | null;
  lease_until: number | null;
  evidence: string | null;
  dedupe_key: string | null;
  needs_owner: number;
}

export interface DailyBudget {
  day: string;
  cap: number;
  remaining: number;
  used: number;
}

export interface ModelTaskStats {
  runs: number;
  ok: number;
  tok_sum: number;
  tok_n: number;
  sec_sum: number;
  sec_n: number;
}

export interface ModelCatalogEntry {
  id: string;
  tools: boolean | null;
  stats: Record<string, ModelTaskStats>;
}

export interface ModelsCatalog {
  version: number;
  default: string;
  models: Record<string, ModelCatalogEntry>;
}

export interface TraceEvent {
  type: string;
  tier?: string;
  planned?: boolean;
  steps?: string[] | number;
  name?: string;
  id?: string;
  ok?: boolean;
  args?: Record<string, unknown>;
  result?: Record<string, unknown>;
  checkpoint?: string;
  attempt?: number;
  round?: number;
  passed?: boolean;
  max_tokens?: number;
  stop?: string;
  edited?: string[];
  error?: string;
  note?: string;
  reason?: string;
  message?: string;
  delta?: string;
  trace?: ToolTraceItem;
}

export interface NinaStateResponse {
  version?: string;
  provider: string;
  model: string;
  approval_mode?: string;
  theme?: string;
  available_themes?: string[];
  workdir: string;
  evi_threshold: number;
  has_nvidia_key: boolean;
  has_gemini_key: boolean;
  has_openrouter_key: boolean;
  has_litellm_key?: boolean;
  has_anthropic_key?: boolean;
  has_telegram_token: boolean;
  fallback_chain?: string[];
  provider_cooldowns?: Record<string, ProviderCooldownInfo>;
  channels?: Record<string, { inbound_verified: boolean; outbound_ready: boolean }>;
  kb_backends?: {
    active: string;
    sqlite_fts5: boolean;
    sqlite_vec: boolean;
    lancedb: boolean;
    psycopg: boolean;
    postgres_configured: boolean;
  };
  service?: {
    platform: string;
    manifest_path: string;
    installed: boolean;
    active: boolean;
    detail: string;
  };
  slash_commands?: SlashCommandMeta[];
  stats: VaultStats;
  eval_summary?: EvalSummary;
  watchers: WatcherItem[];
  evi_logs: EviLogItem[];
  evi_feedback?: Record<string, "act" | "dismiss">;
  proposals: ProposalItem[];
  sessions: SessionSummary[];
  backlog?: BacklogItem[];
  digests?: DigestItem[];
  checkpoints?: CheckpointItem[];
  models_catalog?: ModelsCatalog;
  goals?: GoalItem[];
  goal_proposals?: GoalItem[];
  daily_budget?: DailyBudget;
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
  target?: string;
  mode?: string;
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
  reasoning_content?: string;
  model: string;
  provider_used?: string;
  fallback_from?: string;
  tier?: string;
  stop?: string;
  verified: boolean | null;
  verification_note: string;
  edited?: string[];
  steps?: number;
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
  duration_human?: string;
  clock?: string;
  status_footer?: string;
  reasoning_excerpt?: string;
  tool_lines?: string[];
  tools: ToolTraceItem[];
  trace?: TraceEvent[];
  eval_score?: number;
  eval_flags?: string[];
  approval_mode?: string;
  voc?: {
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

export interface SlashResponse {
  handled: boolean;
  ok: boolean;
  title: string;
  text: string;
  session_id: string;
  cleared?: boolean;
  data?: Record<string, unknown>;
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

export interface BackupResponse {
  ok: boolean;
  path: string;
  exported_at: string;
  counts: Record<string, number>;
}

export interface ModelsResponse {
  ok: boolean;
  provider: string;
  models: string[];
  error?: string;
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
  backlog?: BacklogItem[];
}

export type SoulSurface = "cli" | "web" | "telegram" | "sms";

export interface SoulConfig {
  name: string;
  preset: string;
  tagline: string;
  voice_tone: string;
  candor_level: string;
  proactivity_stance: string;
  custom_instructions: string;
  core_principles: string[];
  hard_boundaries: string[];
  surface_overrides: Record<string, string>;
  version: number;
  updated_at: string;
}

export interface SoulPresetInfo {
  id: string;
  label: string;
  summary: string;
}

export interface EnvironmentSnapshot {
  os: string;
  arch: string;
  python: string;
  shell: string;
  terminal: string;
  tty: boolean;
  ade_host: string;
  sandbox_mode: string;
  workdir: string;
  workspace_name: string;
  git: {
    is_repo: boolean;
    branch: string;
    dirty: boolean;
    changed_files: number;
  };
  runtimes: string[];
  active_connectors: string[];
  captured_at: string;
}

export interface ConnectorStatus {
  name: string;
  section: string;
  description: string;
  installed: boolean;
  env_hint: string;
  command: string;
  transport: "http" | "mcp_stdio";
  command_available: boolean;
  env_ready: boolean;
  ready: boolean;
}

export interface PersonaResponse {
  ok: boolean;
  soul: SoulConfig;
  presets: SoulPresetInfo[];
  surfaces: SoulSurface[];
  markdown: string;
  compiled_preview: string;
  token_estimate: number;
  environment?: EnvironmentSnapshot;
}

export interface PersonaPreviewResponse {
  ok: boolean;
  surface: SoulSurface;
  compiled_preview: string;
  token_estimate: number;
}
