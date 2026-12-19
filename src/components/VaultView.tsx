import { useCallback, useEffect, useState } from "react";
import { Download, RefreshCw, RotateCcw, Search, ShieldCheck } from "lucide-react";
import type {
  BackupResponse,
  KbChunkItem,
  ModelTaskStats,
  NinaStateResponse,
} from "../types";

const MODEL_TASK_CLASSES = ["chat", "explain", "edit", "fix", "plan"] as const;

function formatTaskStat(st?: ModelTaskStats): string {
  if (!st || !st.runs) return "—";
  const avgTok = st.tok_n > 0 ? Math.round(st.tok_sum / st.tok_n) : 0;
  return `${st.ok}/${st.runs}${avgTok > 0 ? ` · ~${avgTok}t` : ""}`;
}

interface VaultViewProps {
  state: NinaStateResponse | null;
  onRefreshState: () => Promise<void>;
}

function formatShortTime(iso?: string | null): string {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  } catch {
    return iso.slice(0, 16);
  }
}

export function VaultView({ state, onRefreshState }: VaultViewProps) {
  const [kbQuery, setKbQuery] = useState("");
  const [kbResults, setKbResults] = useState<KbChunkItem[]>([]);
  const [searchingKb, setSearchingKb] = useState(false);
  const [kbError, setKbError] = useState<string | null>(null);

  const [clearingCooldowns, setClearingCooldowns] = useState(false);
  const [backingUp, setBackingUp] = useState(false);
  const [reindexingKb, setReindexingKb] = useState(false);
  const [restoringPath, setRestoringPath] = useState<string | null>(null);
  const [resolvingProposalId, setResolvingProposalId] = useState<string | null>(null);
  const [togglingWatcherId, setTogglingWatcherId] = useState<string | null>(null);
  const [eviFeedbackId, setEviFeedbackId] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const runKbSearch = useCallback(async (query: string) => {
    setSearchingKb(true);
    setKbError(null);
    try {
      const res = await fetch(`/api/kb/search?q=${encodeURIComponent(query)}&limit=8`);
      const data = (await res.json()) as { chunks?: KbChunkItem[]; error?: string };
      if (!res.ok) {
        throw new Error(data.error || "Knowledge search failed");
      }
      setKbResults(data.chunks || []);
    } catch (err) {
      setKbError((err as Error).message);
    } finally {
      setSearchingKb(false);
    }
  }, []);

  useEffect(() => {
    void runKbSearch("");
  }, [runKbSearch]);

  async function handleClearCooldowns() {
    setClearingCooldowns(true);
    setNotice(null);
    try {
      const res = await fetch("/api/providers/cooldowns/clear", { method: "POST" });
      if (!res.ok) throw new Error("Could not clear provider cooldowns");
      setNotice({ ok: true, text: "Cleared all persisted provider cooldowns." });
      await onRefreshState();
    } catch (err) {
      setNotice({ ok: false, text: (err as Error).message });
    } finally {
      setClearingCooldowns(false);
    }
  }

  async function handleBackup() {
    setBackingUp(true);
    setNotice(null);
    try {
      const res = await fetch("/api/backup", { method: "POST" });
      const data = (await res.json()) as BackupResponse & { error?: string };
      if (!res.ok) throw new Error(data.error || "Backup export failed");
      setNotice({ ok: true, text: `Exported portable snapshot to ${data.path}` });
      await onRefreshState();
    } catch (err) {
      setNotice({ ok: false, text: (err as Error).message });
    } finally {
      setBackingUp(false);
    }
  }

  async function handleReindexKb() {
    if (reindexingKb) return;
    setReindexingKb(true);
    setNotice(null);
    try {
      const res = await fetch("/api/kb/reindex", { method: "POST" });
      const data = (await res.json()) as { ok?: boolean; checked?: number; updated?: number; reason?: string; error?: string };
      if (!res.ok) throw new Error(data.error || "KB reindex failed");
      setNotice({
        ok: Boolean(data.ok),
        text: data.reason
          ? `KB reindex skipped: ${data.reason}`
          : `Reindexed KB embeddings: updated ${data.updated ?? 0} of ${data.checked ?? 0} missing chunk(s).`,
      });
      await runKbSearch(kbQuery);
      await onRefreshState();
    } catch (err) {
      setNotice({ ok: false, text: (err as Error).message });
    } finally {
      setReindexingKb(false);
    }
  }

  async function handleRestore(snapshotPath: string) {
    if (restoringPath) return;
    setRestoringPath(snapshotPath);
    setNotice(null);
    try {
      const res = await fetch("/api/restore", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ snapshot: snapshotPath }),
      });
      const data = (await res.json()) as { ok?: boolean; restored?: Record<string, number>; error?: string };
      if (!res.ok) throw new Error(data.error || "Restore failed");
      const summary = Object.entries(data.restored || {})
        .map(([k, v]) => `${k}=${v}`)
        .join(", ");
      setNotice({ ok: true, text: `Restored snapshot rows (${summary || "up to date"}).` });
      await onRefreshState();
    } catch (err) {
      setNotice({ ok: false, text: (err as Error).message });
    } finally {
      setRestoringPath(null);
    }
  }

  async function handleResolveProposal(id: string, decision: "approved" | "rejected") {
    setResolvingProposalId(id);
    setNotice(null);
    try {
      const res = await fetch(`/api/proposals/${encodeURIComponent(id)}/resolve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      const data = (await res.json()) as { error?: string };
      if (!res.ok) throw new Error(data.error || "Failed to resolve proposal");
      setNotice({ ok: true, text: `Proposal ${id} marked ${decision}.` });
      await onRefreshState();
    } catch (err) {
      setNotice({ ok: false, text: (err as Error).message });
    } finally {
      setResolvingProposalId(null);
    }
  }

  async function handleToggleWatcher(id: string) {
    setTogglingWatcherId(id);
    try {
      const res = await fetch(`/api/watchers/${encodeURIComponent(id)}/toggle`, { method: "POST" });
      if (!res.ok) throw new Error("Failed to toggle watcher");
      await onRefreshState();
    } catch (err) {
      setNotice({ ok: false, text: (err as Error).message });
    } finally {
      setTogglingWatcherId(null);
    }
  }

  async function handleEviFeedback(id: string, decision: "act" | "dismiss") {
    if (eviFeedbackId) return;
    setEviFeedbackId(id);
    setNotice(null);
    try {
      const res = await fetch(`/api/evi/${encodeURIComponent(id)}/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      const data = (await res.json()) as { feedback?: { bias?: number }; error?: string };
      if (!res.ok) throw new Error(data.error || "Failed to record EVI feedback");
      setNotice({
        ok: true,
        text: `Recorded EVI feedback (${decision}). Watcher bias calibrated to ${data.feedback?.bias ?? 0}.`,
      });
      await onRefreshState();
    } catch (err) {
      setNotice({ ok: false, text: (err as Error).message });
    } finally {
      setEviFeedbackId(null);
    }
  }

  const cooldownEntries = Object.entries(state?.provider_cooldowns ?? {});
  const pendingProposals = (state?.proposals ?? []).filter((p) => p.status === "pending");
  const checkpoints = state?.checkpoints ?? [];
  const watchers = state?.watchers ?? [];
  const eviLogs = state?.evi_logs ?? [];
  const eviFeedback = state?.evi_feedback ?? {};
  const catalog = state?.models_catalog;
  const catalogRows = Object.values(catalog?.models ?? {}).sort((a, b) => {
    const aRuns = Object.values(a.stats || {}).reduce((acc, s) => acc + (s?.runs || 0), 0);
    const bRuns = Object.values(b.stats || {}).reduce((acc, s) => acc + (s?.runs || 0), 0);
    if (bRuns !== aRuns) return bRuns - aRuns;
    return a.id.localeCompare(b.id);
  });

  const providerKeys = [
    { name: "NVIDIA NIM", active: Boolean(state?.has_nvidia_key) },
    { name: "Gemini", active: Boolean(state?.has_gemini_key) },
    { name: "OpenRouter", active: Boolean(state?.has_openrouter_key) },
    { name: "LiteLLM", active: Boolean(state?.has_litellm_key) },
    { name: "Anthropic", active: Boolean(state?.has_anthropic_key) },
    { name: "Telegram", active: Boolean(state?.has_telegram_token) },
  ];

  return (
    <div className="flex-1 overflow-y-auto font-sans">
      <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 space-y-6">
        {/* Header & Vault Counts */}
        <div className="flex flex-wrap items-end justify-between gap-4 pb-5 border-b" style={{ borderColor: "var(--term-rule)" }}>
          <div>
            <h1 className="font-display text-2xl font-semibold tracking-tight" style={{ textWrap: "balance" }}>
              Knowledge Vault &amp; Provider Failover
            </h1>
            <p className="mt-1 text-sm" style={{ color: "var(--term-muted)" }}>
              Search hybrid FTS5 + vector memory, inspect persisted provider cooldowns, and restore portable snapshots.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-5 font-mono text-xs tabular-nums">
            <span>Facts {state?.stats?.active_facts ?? 0}</span>
            <span>Rules {state?.stats?.rules ?? 0}</span>
            <span>Skills {state?.stats?.skills ?? 0}</span>
            <span>Episodes {state?.stats?.episodes ?? 0}</span>
            <button
              type="button"
              disabled={backingUp}
              onClick={() => void handleBackup()}
              className="inline-flex items-center gap-1.5 border px-3.5 py-2 font-sans text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
              style={{
                backgroundColor: "var(--term-surface)",
                borderColor: "var(--term-rule)",
                color: "var(--term-fg)",
              }}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              {backingUp ? "Exporting..." : "Export Backup"}
            </button>
          </div>
        </div>

        {notice && (
          <div
            className="border px-4 py-3 text-xs"
            style={{
              backgroundColor: "var(--term-surface)",
              borderColor: notice.ok ? "var(--term-ok)" : "var(--term-err)",
              color: notice.ok ? "var(--term-ok)" : "var(--term-err)",
            }}
          >
            {notice.text}
          </div>
        )}

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 items-start">
          {/* Left Column: Hybrid KB Search + Proposals */}
          <div className="lg:col-span-7 space-y-6">
            <section
              className="border p-5 space-y-4"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="font-display text-base font-semibold">Hybrid Knowledge Base</h2>
                  <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                    Backend: {state?.kb_backends?.active ?? "sqlite_fts5_hybrid"} · vector RRF + Postgres/LanceDB scale seam.
                  </p>
                </div>
                <div className="flex items-center gap-3">
                  <span className="font-mono text-xs tabular-nums" style={{ color: "var(--term-muted)" }}>
                    {state?.stats?.kb_chunks ?? 0} chunks
                  </span>
                  <button
                    type="button"
                    disabled={reindexingKb}
                    onClick={() => void handleReindexKb()}
                    className="inline-flex items-center gap-1 border px-2.5 py-1 text-xs whitespace-nowrap shrink-0 disabled:opacity-45"
                    style={{
                      backgroundColor: "var(--term-bg)",
                      borderColor: "var(--term-rule)",
                      color: "var(--term-fg)",
                    }}
                  >
                    <RefreshCw className="h-3 w-3" aria-hidden="true" />
                    {reindexingKb ? "Indexing..." : "Reindex Vectors"}
                  </button>
                </div>
              </div>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void runKbSearch(kbQuery);
                }}
                className="flex items-center gap-2"
              >
                <div className="relative flex-1">
                  <Search
                    className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2"
                    style={{ color: "var(--term-muted)" }}
                    aria-hidden="true"
                  />
                  <input
                    type="search"
                    value={kbQuery}
                    onChange={(e) => setKbQuery(e.target.value)}
                    placeholder="Query ingested digests, architecture docs, or facts..."
                    aria-label="Search Knowledge Base"
                    className="w-full border pl-9 pr-3 py-2 text-xs focus:outline-none"
                    style={{
                      backgroundColor: "var(--term-bg)",
                      borderColor: "var(--term-rule)",
                      color: "var(--term-fg)",
                    }}
                  />
                </div>
                <button
                  type="submit"
                  disabled={searchingKb}
                  className="border px-4 py-2 text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
                  style={{
                    backgroundColor: "var(--term-bg)",
                    borderColor: "var(--term-fg)",
                    color: "var(--term-fg)",
                  }}
                >
                  {searchingKb ? "Searching..." : "Search KB"}
                </button>
              </form>

              {kbError ? (
                <p className="text-xs" style={{ color: "var(--term-err)" }}>
                  {kbError}
                </p>
              ) : kbResults.length === 0 ? (
                <p className="py-4 text-xs" style={{ color: "var(--term-muted)" }}>
                  No indexed chunks match yet. Parse a daily digest in Digest &amp; Runway to populate semantic chunks.
                </p>
              ) : (
                <div className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                  {kbResults.map((chunk) => (
                    <div key={chunk.id} className="py-3 first:pt-1 last:pb-0 space-y-1">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <span className="font-medium">{chunk.title}</span>
                        <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                          {chunk.match_mode} · {chunk.score} · {chunk.source}
                        </span>
                      </div>
                      <p className="text-xs leading-relaxed whitespace-pre-wrap" style={{ color: "var(--term-muted)" }}>
                        {chunk.content}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Evolution Proposals */}
            <section
              className="border p-5 space-y-3"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div className="flex items-center justify-between pb-2 border-b" style={{ borderColor: "var(--term-rule)" }}>
                <h2 className="font-display text-base font-semibold">Pending Evolution Proposals</h2>
                <span className="font-mono text-xs tabular-nums" style={{ color: "var(--term-muted)" }}>
                  {pendingProposals.length} pending
                </span>
              </div>
              {pendingProposals.length === 0 ? (
                <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                  No pending self-evolution proposals awaiting human sign-off.
                </p>
              ) : (
                <div className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                  {pendingProposals.map((p) => (
                    <div key={p.id} className="py-3 first:pt-1 last:pb-0 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="text-xs">
                          <span className="font-medium">{p.title}</span>
                          <span className="ml-2 font-mono" style={{ color: "var(--term-muted)" }}>
                            {p.target_type} · {p.expected_delta}
                          </span>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <button
                            type="button"
                            disabled={resolvingProposalId === p.id}
                            onClick={() => void handleResolveProposal(p.id, "approved")}
                            className="border px-2.5 py-1 text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
                            style={{ borderColor: "var(--term-ok)", color: "var(--term-ok)" }}
                          >
                            Approve
                          </button>
                          <button
                            type="button"
                            disabled={resolvingProposalId === p.id}
                            onClick={() => void handleResolveProposal(p.id, "rejected")}
                            className="border px-2.5 py-1 text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
                            style={{ borderColor: "var(--term-err)", color: "var(--term-err)" }}
                          >
                            Reject
                          </button>
                        </div>
                      </div>
                      <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                        {p.rationale}
                      </p>
                      <p className="font-mono text-[11px]" style={{ color: "var(--term-fg)" }}>
                        + {p.proposed_value}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Measured Model Matrix */}
            <section
              className="border p-5 space-y-3"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b" style={{ borderColor: "var(--term-rule)" }}>
                <div>
                  <h2 className="font-display text-base font-semibold">Measured Model Routing Matrix</h2>
                  <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                    Per-task pass rate and token efficiency persisted in models.json (default: {catalog?.default || state?.model || "auto"}).
                  </p>
                </div>
                <span className="font-mono text-xs tabular-nums" style={{ color: "var(--term-muted)" }}>
                  {catalogRows.length} models
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="border-b font-mono text-[11px]" style={{ borderColor: "var(--term-rule)", color: "var(--term-muted)" }}>
                      <th className="py-2 pr-3 font-medium">Model</th>
                      <th className="py-2 pr-2 font-medium">Tools</th>
                      {MODEL_TASK_CLASSES.map((cls) => (
                        <th key={cls} className="py-2 px-2 text-right font-medium uppercase">
                          {cls}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y font-mono text-[11px] tabular-nums" style={{ borderColor: "var(--term-rule)" }}>
                    {catalogRows.map((m) => {
                      const isDef = catalog?.default === m.id;
                      return (
                        <tr key={m.id}>
                          <td className="py-2 pr-3 font-medium">
                            <span style={{ color: isDef ? "var(--term-accent)" : "var(--term-fg)" }}>
                              {m.id}
                            </span>
                            {isDef && (
                              <span className="ml-2" style={{ color: "var(--term-muted)" }}>
                                (default)
                              </span>
                            )}
                          </td>
                          <td
                            className="py-2 pr-2"
                            style={{
                              color:
                                m.tools === true
                                  ? "var(--term-ok)"
                                  : m.tools === false
                                    ? "var(--term-err)"
                                    : "var(--term-muted)",
                            }}
                          >
                            {m.tools === true ? "yes" : m.tools === false ? "no" : "?"}
                          </td>
                          {MODEL_TASK_CLASSES.map((cls) => (
                            <td key={cls} className="py-2 px-2 text-right whitespace-nowrap" style={{ color: m.stats?.[cls]?.runs ? "var(--term-fg)" : "var(--term-muted)" }}>
                              {formatTaskStat(m.stats?.[cls])}
                            </td>
                          ))}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          </div>

          {/* Right Column: Provider Failover, Checkpoints, Watchers */}
          <div className="lg:col-span-5 space-y-6">
            <section
              className="border p-5 space-y-4"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4" style={{ color: "var(--term-accent)" }} aria-hidden="true" />
                  <h2 className="font-display text-base font-semibold">Provider Failover &amp; Cooldowns</h2>
                </div>
                <button
                  type="button"
                  disabled={clearingCooldowns || cooldownEntries.length === 0}
                  onClick={() => void handleClearCooldowns()}
                  className="inline-flex items-center gap-1 border px-2.5 py-1 text-xs whitespace-nowrap shrink-0 disabled:opacity-45"
                  style={{
                    backgroundColor: "var(--term-bg)",
                    borderColor: "var(--term-rule)",
                    color: "var(--term-fg)",
                  }}
                >
                  <RefreshCw className="h-3 w-3" aria-hidden="true" />
                  Reset Cooldowns
                </button>
              </div>

              <div className="space-y-1.5 text-xs">
                <div>
                  <span style={{ color: "var(--term-muted)" }}>Primary: </span>
                  <span className="font-mono font-medium">
                    {state?.provider || "nim"} / {state?.model || "auto"}
                  </span>
                </div>
                <div>
                  <span style={{ color: "var(--term-muted)" }}>Chain: </span>
                  <span className="font-mono">
                    {state?.fallback_chain?.length ? state.fallback_chain.join(" → ") : state?.provider || "nim"}
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 pt-2 border-t text-xs" style={{ borderColor: "var(--term-rule)" }}>
                {providerKeys.map((pk) => (
                  <div key={pk.name} className="flex items-center justify-between">
                    <span>{pk.name}</span>
                    <span
                      className="font-mono text-[11px]"
                      style={{ color: pk.active ? "var(--term-ok)" : "var(--term-muted)" }}
                    >
                      {pk.active ? "✓ ready" : "unset"}
                    </span>
                  </div>
                ))}
              </div>

              <div className="pt-2 border-t space-y-1.5" style={{ borderColor: "var(--term-rule)" }}>
                <div className="text-xs font-medium">Active SQLite Cooldowns</div>
                {cooldownEntries.length === 0 ? (
                  <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                    All configured providers are healthy with zero active cooldowns.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {cooldownEntries.map(([prov, info]) => (
                      <div key={prov} className="flex items-center justify-between gap-2 font-mono text-xs tabular-nums">
                        <span style={{ color: "var(--term-warn)" }}>
                          {prov} · {info.remaining_s}s left
                        </span>
                        <span className="truncate text-[11px]" style={{ color: "var(--term-muted)" }}>
                          {info.reason}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            {/* Checkpoints */}
            <section
              className="border p-5 space-y-3"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div className="flex items-center justify-between pb-2 border-b" style={{ borderColor: "var(--term-rule)" }}>
                <h2 className="font-display text-base font-semibold">Run Checkpoints</h2>
                <span className="font-mono text-xs tabular-nums" style={{ color: "var(--term-muted)" }}>
                  {checkpoints.length} saved
                </span>
              </div>
              {checkpoints.length === 0 ? (
                <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                  Automatic JSON snapshots are recorded before file-mutating turns and digest ticket runs.
                </p>
              ) : (
                <div className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                  {checkpoints.map((chk) => (
                    <div key={chk.id} className="py-2.5 first:pt-1 last:pb-0 flex items-center justify-between gap-3">
                      <div className="min-w-0">
                        <div className="text-xs font-medium truncate">{chk.label}</div>
                        <div className="font-mono text-[11px] tabular-nums truncate" style={{ color: "var(--term-muted)" }}>
                          {formatShortTime(chk.created_at)}
                          {chk.git_branch ? ` · ${chk.git_branch}` : ""}
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={Boolean(restoringPath)}
                        onClick={() => void handleRestore(chk.snapshot_path)}
                        className="inline-flex items-center gap-1 border px-2.5 py-1 text-xs whitespace-nowrap shrink-0 disabled:opacity-45"
                        style={{
                          backgroundColor: "var(--term-bg)",
                          borderColor: "var(--term-rule)",
                          color: "var(--term-fg)",
                        }}
                      >
                        <RotateCcw className="h-3 w-3" aria-hidden="true" />
                        {restoringPath === chk.snapshot_path ? "Restoring..." : "Restore"}
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Watchers */}
            <section
              className="border p-5 space-y-3"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div className="flex items-center justify-between pb-2 border-b" style={{ borderColor: "var(--term-rule)" }}>
                <h2 className="font-display text-base font-semibold">Proactive Watchers</h2>
                <span className="font-mono text-xs tabular-nums" style={{ color: "var(--term-muted)" }}>
                  EVI ≥ {state?.evi_threshold ?? 0.68}
                </span>
              </div>
              <div className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                {watchers.map((w) => (
                  <div key={w.id} className="py-2.5 first:pt-1 last:pb-0 flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="text-xs font-medium truncate">{w.label}</div>
                      <div className="font-mono text-[11px] truncate" style={{ color: "var(--term-muted)" }}>
                        {w.kind} · {w.target}
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={togglingWatcherId === w.id}
                      onClick={() => void handleToggleWatcher(w.id)}
                      className="border px-2.5 py-1 font-mono text-[11px] whitespace-nowrap shrink-0 disabled:opacity-45"
                      style={{
                        backgroundColor: "var(--term-bg)",
                        borderColor: "var(--term-rule)",
                        color: w.enabled ? "var(--term-ok)" : "var(--term-muted)",
                      }}
                    >
                      {w.enabled ? "enabled" : "paused"}
                    </button>
                  </div>
                ))}
              </div>
              {eviLogs.length > 0 && (
                <div className="pt-3 border-t space-y-2" style={{ borderColor: "var(--term-rule)" }}>
                  <div className="text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                    Recent EVI Decisions
                  </div>
                  {eviLogs.slice(0, 5).map((log) => {
                    const fb = eviFeedback[log.id];
                    return (
                      <div key={log.id} className="flex items-start justify-between gap-2 text-[11px] font-mono tabular-nums">
                        <span className="truncate" style={{ color: log.dispatched ? "var(--term-warn)" : "var(--term-muted)" }}>
                          [{log.evi_score.toFixed(2)}] {log.watcher_label}: {log.summary}
                        </span>
                        <div className="flex items-center gap-1.5 shrink-0">
                          {fb ? (
                            <span style={{ color: fb === "act" ? "var(--term-ok)" : "var(--term-muted)" }}>
                              {fb}
                            </span>
                          ) : (
                            <>
                              <button
                                type="button"
                                disabled={eviFeedbackId === log.id}
                                onClick={() => void handleEviFeedback(log.id, "act")}
                                className="border px-1.5 py-0.5 text-[10px] hover:opacity-80 disabled:opacity-45"
                                style={{ borderColor: "var(--term-rule)", color: "var(--term-ok)" }}
                              >
                                act
                              </button>
                              <button
                                type="button"
                                disabled={eviFeedbackId === log.id}
                                onClick={() => void handleEviFeedback(log.id, "dismiss")}
                                className="border px-1.5 py-0.5 text-[10px] hover:opacity-80 disabled:opacity-45"
                                style={{ borderColor: "var(--term-rule)", color: "var(--term-muted)" }}
                              >
                                mute
                              </button>
                            </>
                          )}
                          <span style={{ color: "var(--term-muted)" }}>
                            {formatShortTime(log.timestamp)}
                          </span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            {/* Channel & Daemon Readiness */}
            <section
              className="border p-5 space-y-3"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div className="flex items-center justify-between pb-2 border-b" style={{ borderColor: "var(--term-rule)" }}>
                <h2 className="font-display text-base font-semibold">Channels &amp; Daemon Service</h2>
                <span className="font-mono text-[11px]" style={{ color: "var(--term-muted)" }}>
                  {state?.service?.active ? "daemon active" : state?.service?.installed ? "daemon installed" : "on-demand"}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
                {Object.entries(state?.channels ?? {}).map(([ch, info]) => (
                  <div key={ch} className="flex items-center justify-between">
                    <span className="capitalize">{ch}</span>
                    <span
                      className="font-mono text-[11px]"
                      style={{
                        color: info.outbound_ready
                          ? "var(--term-ok)"
                          : info.inbound_verified
                            ? "var(--term-warn)"
                            : "var(--term-muted)",
                      }}
                    >
                      {info.outbound_ready ? "✓ 2-way" : info.inbound_verified ? "verified in" : "webhook only"}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}
