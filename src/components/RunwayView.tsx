import { useMemo, useState } from "react";
import { Check, Play, Plus, RotateCcw, Search, X } from "lucide-react";
import type {
  BacklogItem,
  DigestParseResponse,
  DigestRunResponse,
  GoalItem,
  NinaStateResponse,
} from "../types";

interface RunwayViewProps {
  state: NinaStateResponse | null;
  onRefreshState: () => Promise<void>;
}

type StatusFilter = "all" | "queued" | "in_progress" | "done" | "blocked";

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

function statusDisplay(status: string): { label: string; color: string } {
  switch (status) {
    case "done":
      return { label: "✓ done", color: "var(--term-ok)" };
    case "in_progress":
      return { label: "▸ in progress", color: "var(--term-accent)" };
    case "blocked":
      return { label: "✗ blocked", color: "var(--term-err)" };
    default:
      return { label: "• queued", color: "var(--term-warn)" };
  }
}

export function RunwayView({ state, onRefreshState }: RunwayViewProps) {
  const [title, setTitle] = useState("Daily Digest");
  const [rawText, setRawText] = useState("");
  const [parsing, setParsing] = useState(false);
  const [parseFeedback, setParseFeedback] = useState<{ ok: boolean; message: string } | null>(null);

  const [runningId, setRunningId] = useState<string | null>(null);
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [runResult, setRunResult] = useState<DigestRunResponse | null>(null);

  const [filter, setFilter] = useState<StatusFilter>("all");
  const [search, setSearch] = useState("");

  const [goalTitle, setGoalTitle] = useState("");
  const [goalAcceptance, setGoalAcceptance] = useState("");
  const [goalPriority, setGoalPriority] = useState("1");
  const [addingGoal, setAddingGoal] = useState(false);
  const [runningIdle, setRunningIdle] = useState(false);
  const [goalNotice, setGoalNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [outboundChecks, setOutboundChecks] = useState<Record<number, boolean>>({});
  const [rejectReasons, setRejectReasons] = useState<Record<number, string>>({});
  const [actingGoalId, setActingGoalId] = useState<number | null>(null);

  const backlog = state?.backlog ?? [];
  const digests = state?.digests ?? [];
  const goals = state?.goals ?? [];
  const goalProposals = state?.goal_proposals ?? [];
  const budget = state?.daily_budget;

  const counts = useMemo(() => {
    const out = { all: backlog.length, queued: 0, in_progress: 0, done: 0, blocked: 0 };
    for (const item of backlog) {
      if (item.status === "queued") out.queued += 1;
      else if (item.status === "in_progress") out.in_progress += 1;
      else if (item.status === "done") out.done += 1;
      else if (item.status === "blocked") out.blocked += 1;
    }
    return out;
  }, [backlog]);

  const filteredTickets = useMemo(() => {
    const q = search.trim().toLowerCase();
    return backlog.filter((t) => {
      if (filter !== "all" && t.status !== filter) return false;
      if (!q) return true;
      return (
        t.title.toLowerCase().includes(q) ||
        (t.pillar || "").toLowerCase().includes(q) ||
        (t.rationale || "").toLowerCase().includes(q) ||
        t.id.toLowerCase().includes(q)
      );
    });
  }, [backlog, filter, search]);

  async function handleParseDigest(e: React.FormEvent) {
    e.preventDefault();
    const clean = rawText.trim();
    if (!clean || parsing) return;
    setParsing(true);
    setParseFeedback(null);
    try {
      const res = await fetch("/api/digest/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim() || "Daily Digest",
          text: clean,
        }),
      });
      const data = (await res.json()) as DigestParseResponse & { error?: string };
      if (!res.ok) {
        throw new Error(data.error || "Failed to parse digest");
      }
      setRawText("");
      setParseFeedback({
        ok: true,
        message: `Parsed ${data.tickets.length} ticket(s) via ${data.mode} and indexed ${data.kb.chunks_added} knowledge chunk(s).`,
      });
      await onRefreshState();
    } catch (err) {
      setParseFeedback({ ok: false, message: (err as Error).message });
    } finally {
      setParsing(false);
    }
  }

  async function handleRunTicket(ticketId?: string) {
    if (runningId) return;
    setRunningId(ticketId || "__next__");
    setRunResult(null);
    try {
      const res = await fetch("/api/digest/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(ticketId ? { id: ticketId } : {}),
      });
      const data = (await res.json()) as DigestRunResponse;
      if (!res.ok && !data.error) {
        throw new Error("Runway ticket execution failed");
      }
      setRunResult(data);
      await onRefreshState();
    } catch (err) {
      setRunResult({ ok: false, error: (err as Error).message });
    } finally {
      setRunningId(null);
    }
  }

  async function handleRunAll() {
    if (runningId) return;
    setRunningId("__all__");
    setRunResult(null);
    try {
      const res = await fetch("/api/digest/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ all: true, max_tickets: 5 }),
      });
      const data = (await res.json()) as DigestRunResponse;
      if (!res.ok && !data.error) {
        throw new Error("Runway batch execution failed");
      }
      setRunResult(data);
      await onRefreshState();
    } catch (err) {
      setRunResult({ ok: false, error: (err as Error).message });
    } finally {
      setRunningId(null);
    }
  }

  async function handleTicketStatus(ticket: BacklogItem, status: "queued" | "done") {
    if (updatingId) return;
    setUpdatingId(ticket.id);
    try {
      const res = await fetch(`/api/backlog/${encodeURIComponent(ticket.id)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      if (!res.ok) {
        const data = (await res.json()) as { error?: string };
        throw new Error(data.error || "Failed to update ticket");
      }
      await onRefreshState();
    } catch (err) {
      setRunResult({ ok: false, error: (err as Error).message });
    } finally {
      setUpdatingId(null);
    }
  }

  async function handleAddGoal(e: React.FormEvent) {
    e.preventDefault();
    const cleanTitle = goalTitle.trim();
    const cleanAcc = goalAcceptance.trim();
    if (!cleanTitle || !cleanAcc || addingGoal) return;
    setAddingGoal(true);
    setGoalNotice(null);
    try {
      const res = await fetch("/api/goals/add", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: cleanTitle,
          acceptance: cleanAcc,
          priority: Number(goalPriority) || 0,
        }),
      });
      const data = (await res.json()) as { ok?: boolean; goal_id?: number; error?: string };
      if (!res.ok || data.ok === false) {
        throw new Error(data.error || "Failed to add durable goal");
      }
      setGoalTitle("");
      setGoalAcceptance("");
      setGoalNotice({ ok: true, text: `Added durable goal #${data.goal_id ?? ""}.` });
      await onRefreshState();
    } catch (err) {
      setGoalNotice({ ok: false, text: (err as Error).message });
    } finally {
      setAddingGoal(false);
    }
  }

  async function handleApproveGoal(g: GoalItem) {
    if (actingGoalId !== null) return;
    setActingGoalId(g.id);
    setGoalNotice(null);
    try {
      const res = await fetch(`/api/goals/${g.id}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ yes_outbound: Boolean(outboundChecks[g.id]) }),
      });
      const data = (await res.json()) as { ok?: boolean; error?: string };
      if (!res.ok || data.ok === false) {
        throw new Error(data.error || "Failed to approve goal proposal");
      }
      setGoalNotice({ ok: true, text: `Approved goal #${g.id} for idle execution.` });
      await onRefreshState();
    } catch (err) {
      setGoalNotice({ ok: false, text: (err as Error).message });
    } finally {
      setActingGoalId(null);
    }
  }

  async function handleRejectGoal(g: GoalItem) {
    if (actingGoalId !== null) return;
    const reason = (rejectReasons[g.id] || "declined by owner").trim();
    setActingGoalId(g.id);
    setGoalNotice(null);
    try {
      const res = await fetch(`/api/goals/${g.id}/reject`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason }),
      });
      const data = (await res.json()) as { ok?: boolean; error?: string };
      if (!res.ok || data.ok === false) {
        throw new Error(data.error || "Failed to reject goal proposal");
      }
      setGoalNotice({ ok: true, text: `Rejected proposal #${g.id}.` });
      await onRefreshState();
    } catch (err) {
      setGoalNotice({ ok: false, text: (err as Error).message });
    } finally {
      setActingGoalId(null);
    }
  }

  async function handleRunIdleCycle() {
    if (runningIdle) return;
    setRunningIdle(true);
    setGoalNotice(null);
    try {
      const res = await fetch("/api/goals/idle-once", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = (await res.json()) as {
        ok?: boolean;
        report?: { ran?: boolean; why?: string; goal_id?: number; new_proposals?: number };
        error?: string;
      };
      if (!res.ok || data.ok === false) {
        throw new Error(data.error || "Idle cycle failed");
      }
      const rep = data.report;
      setGoalNotice({
        ok: true,
        text: `Idle cycle complete: why=${rep?.why || "idle"}${rep?.goal_id ? ` · goal #${rep.goal_id}` : ""} · new proposals=${rep?.new_proposals ?? 0}.`,
      });
      await onRefreshState();
    } catch (err) {
      setGoalNotice({ ok: false, text: (err as Error).message });
    } finally {
      setRunningIdle(false);
    }
  }

  const filterTabs: Array<{ id: StatusFilter; label: string; count: number }> = [
    { id: "all", label: "All", count: counts.all },
    { id: "queued", label: "Queued", count: counts.queued },
    { id: "in_progress", label: "In Progress", count: counts.in_progress },
    { id: "done", label: "Done", count: counts.done },
    { id: "blocked", label: "Blocked", count: counts.blocked },
  ];

  const budgetPct = budget && budget.cap > 0 ? Math.min(100, Math.round((budget.used / budget.cap) * 100)) : 0;

  return (
    <div className="flex-1 overflow-y-auto font-sans">
      <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {/* Page Heading + Metrics Strip */}
        <div className="flex flex-wrap items-end justify-between gap-4 pb-5 border-b" style={{ borderColor: "var(--term-rule)" }}>
          <div>
            <h1 className="font-display text-2xl font-semibold tracking-tight" style={{ textWrap: "balance" }}>
              Goals, Daily Digest &amp; Runway
            </h1>
            <p className="mt-1 text-sm" style={{ color: "var(--term-muted)" }}>
              Review eval-gated durable goals, approve proactive intake proposals, and execute Runway tickets with verification.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-4 font-mono text-xs tabular-nums">
            <div>
              <span style={{ color: "var(--term-muted)" }}>Goals </span>
              <span className="font-semibold">{goals.length}</span>
            </div>
            <div>
              <span style={{ color: "var(--term-muted)" }}>Proposals </span>
              <span className="font-semibold" style={{ color: "var(--term-warn)" }}>{goalProposals.length}</span>
            </div>
            <div>
              <span style={{ color: "var(--term-muted)" }}>Queued </span>
              <span className="font-semibold">{counts.queued}</span>
            </div>
            <div>
              <span style={{ color: "var(--term-muted)" }}>Done </span>
              <span className="font-semibold" style={{ color: "var(--term-ok)" }}>{counts.done}</span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={runningIdle}
                onClick={() => void handleRunIdleCycle()}
                className="inline-flex items-center gap-1.5 border px-3 py-2 font-sans text-xs font-medium whitespace-nowrap shrink-0 transition-opacity disabled:opacity-45"
                style={{
                  backgroundColor: "var(--term-surface)",
                  borderColor: "var(--term-rule)",
                  color: "var(--term-fg)",
                }}
              >
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
                {runningIdle ? "Running Idle..." : "Run Idle Cycle"}
              </button>
              <button
                type="button"
                disabled={Boolean(runningId) || counts.queued + counts.in_progress === 0}
                onClick={() => void handleRunTicket()}
                className="inline-flex items-center gap-2 px-3.5 py-2 font-sans text-xs font-medium whitespace-nowrap shrink-0 transition-opacity disabled:opacity-45"
                style={{
                  backgroundColor: "var(--term-accent)",
                  color: "#ffffff",
                }}
              >
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
                {runningId === "__next__" ? "Working Ticket..." : "Run Next Ticket"}
              </button>
              <button
                type="button"
                disabled={Boolean(runningId) || counts.queued + counts.in_progress === 0}
                onClick={() => void handleRunAll()}
                className="inline-flex items-center gap-1.5 border px-3 py-2 font-sans text-xs font-medium whitespace-nowrap shrink-0 transition-opacity disabled:opacity-45"
                style={{
                  backgroundColor: "var(--term-bg)",
                  borderColor: "var(--term-rule)",
                  color: "var(--term-fg)",
                }}
              >
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
                {runningId === "__all__" ? "Running Queue..." : "Run All Queued"}
              </button>
            </div>
          </div>
        </div>

        {/* Durable Goals & Intake Proposals */}
        <section
          className="mt-6 border p-5 space-y-4"
          style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
        >
          <div className="flex flex-wrap items-center justify-between gap-4 pb-3 border-b" style={{ borderColor: "var(--term-rule)" }}>
            <div>
              <h2 className="font-display text-base font-semibold">Durable Goals &amp; Intake Proposals</h2>
              <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                Supervisor verifies every cmd: acceptance criterion externally against a clean file snapshot.
              </p>
            </div>
            {budget && (
              <div className="min-w-[240px] space-y-1 font-mono text-[11px] tabular-nums">
                <div className="flex items-center justify-between gap-4">
                  <span style={{ color: "var(--term-muted)" }}>Daily Budget ({budget.day})</span>
                  <span>
                    {budget.used.toLocaleString()} / {budget.cap.toLocaleString()} tok ({budget.remaining.toLocaleString()} left)
                  </span>
                </div>
                <div className="h-1.5 w-full border" style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)" }}>
                  <div
                    className="h-full"
                    style={{
                      width: `${budgetPct}%`,
                      backgroundColor: budgetPct > 85 ? "var(--term-warn)" : "var(--term-accent)",
                    }}
                  />
                </div>
              </div>
            )}
          </div>

          {goalNotice && (
            <p className="text-xs" style={{ color: goalNotice.ok ? "var(--term-ok)" : "var(--term-err)" }}>
              {goalNotice.text}
            </p>
          )}

          <form onSubmit={handleAddGoal} className="grid grid-cols-1 gap-3 md:grid-cols-12 items-end">
            <div className="md:col-span-4 space-y-1">
              <label htmlFor="goal-title" className="block text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                Goal Title
              </label>
              <input
                id="goal-title"
                type="text"
                value={goalTitle}
                onChange={(e) => setGoalTitle(e.target.value)}
                placeholder="Fix parser edge case"
                maxLength={200}
                className="w-full border px-3 py-1.5 text-xs focus:outline-none"
                style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)", color: "var(--term-fg)" }}
              />
            </div>
            <div className="md:col-span-5 space-y-1">
              <label htmlFor="goal-acceptance" className="block text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                Acceptance Criterion
              </label>
              <input
                id="goal-acceptance"
                type="text"
                value={goalAcceptance}
                onChange={(e) => setGoalAcceptance(e.target.value)}
                placeholder="cmd: python3 -m unittest discover -s nina_pkg/tests"
                maxLength={500}
                className="w-full border px-3 py-1.5 font-mono text-xs focus:outline-none"
                style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)", color: "var(--term-fg)" }}
              />
            </div>
            <div className="md:col-span-1 space-y-1">
              <label htmlFor="goal-priority" className="block text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                Priority
              </label>
              <input
                id="goal-priority"
                type="number"
                min={-10}
                max={100}
                value={goalPriority}
                onChange={(e) => setGoalPriority(e.target.value)}
                className="w-full border px-2 py-1.5 font-mono text-xs tabular-nums focus:outline-none"
                style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)", color: "var(--term-fg)" }}
              />
            </div>
            <div className="md:col-span-2">
              <button
                type="submit"
                disabled={addingGoal || !goalTitle.trim() || !goalAcceptance.trim()}
                className="w-full inline-flex items-center justify-center gap-1.5 border px-3 py-1.5 text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
                style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-fg)", color: "var(--term-fg)" }}
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                {addingGoal ? "Adding..." : "Add Goal"}
              </button>
            </div>
          </form>

          {goalProposals.length > 0 && (
            <div className="pt-3 border-t space-y-2" style={{ borderColor: "var(--term-rule)" }}>
              <div className="text-xs font-medium" style={{ color: "var(--term-warn)" }}>
                Intake Proposals Awaiting Sign-Off ({goalProposals.length})
              </div>
              <div className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                {goalProposals.map((g) => (
                  <div key={g.id} className="py-2.5 flex flex-wrap items-center justify-between gap-3 text-xs">
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="font-medium">
                        #{g.id} {g.title}
                        <span className="ml-2 font-mono text-[11px]" style={{ color: "var(--term-muted)" }}>
                          {g.provenance} · p{g.priority}
                          {g.needs_owner ? " · outbound action" : ""}
                        </span>
                      </div>
                      <div className="font-mono text-[11px] truncate" style={{ color: "var(--term-muted)" }}>
                        {g.acceptance}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      {g.needs_owner === 1 && (
                        <label className="inline-flex items-center gap-1 text-[11px]" style={{ color: "var(--term-warn)" }}>
                          <input
                            type="checkbox"
                            checked={Boolean(outboundChecks[g.id])}
                            onChange={(e) => setOutboundChecks((prev) => ({ ...prev, [g.id]: e.target.checked }))}
                          />
                          outbound ok
                        </label>
                      )}
                      <input
                        type="text"
                        value={rejectReasons[g.id] ?? ""}
                        onChange={(e) => setRejectReasons((prev) => ({ ...prev, [g.id]: e.target.value }))}
                        placeholder="reject reason"
                        aria-label={`Reject reason for goal ${g.id}`}
                        className="w-32 border px-2 py-1 text-[11px] focus:outline-none"
                        style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)", color: "var(--term-fg)" }}
                      />
                      <button
                        type="button"
                        disabled={actingGoalId !== null || (g.needs_owner === 1 && !outboundChecks[g.id])}
                        onClick={() => void handleApproveGoal(g)}
                        className="inline-flex items-center gap-1 border px-2.5 py-1 text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
                        style={{ borderColor: "var(--term-ok)", color: "var(--term-ok)" }}
                      >
                        <Check className="h-3 w-3" aria-hidden="true" />
                        Approve
                      </button>
                      <button
                        type="button"
                        disabled={actingGoalId !== null}
                        onClick={() => void handleRejectGoal(g)}
                        className="inline-flex items-center gap-1 border px-2.5 py-1 text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
                        style={{ borderColor: "var(--term-err)", color: "var(--term-err)" }}
                      >
                        <X className="h-3 w-3" aria-hidden="true" />
                        Reject
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {goals.length === 0 ? (
            <p className="text-xs pt-1" style={{ color: "var(--term-muted)" }}>
              No durable goals queued yet. Add a goal above or run an idle intake cycle.
            </p>
          ) : (
            <div className="overflow-x-auto border-t pt-2" style={{ borderColor: "var(--term-rule)" }}>
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b font-mono text-[11px]" style={{ borderColor: "var(--term-rule)", color: "var(--term-muted)" }}>
                    <th className="py-2 pr-3 font-medium">ID</th>
                    <th className="py-2 pr-3 font-medium">Status</th>
                    <th className="py-2 pr-3 font-medium">Title &amp; Acceptance</th>
                    <th className="py-2 pr-3 font-medium">Source</th>
                    <th className="py-2 text-right font-medium">Attempts</th>
                  </tr>
                </thead>
                <tbody className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                  {goals.slice(0, 12).map((g) => (
                    <tr key={g.id}>
                      <td className="py-2 pr-3 font-mono tabular-nums">#{g.id}</td>
                      <td
                        className="py-2 pr-3 font-mono whitespace-nowrap"
                        style={{
                          color:
                            g.status === "done"
                              ? "var(--term-ok)"
                              : g.status === "blocked"
                                ? "var(--term-err)"
                                : "var(--term-warn)",
                        }}
                      >
                        {g.status}
                      </td>
                      <td className="py-2 pr-3">
                        <div className="font-medium">{g.title}</div>
                        <div className="font-mono text-[11px] truncate max-w-xl" style={{ color: "var(--term-muted)" }}>
                          {g.acceptance}
                          {g.evidence ? ` · ✓ ${g.evidence.slice(0, 120)}` : ""}
                          {g.blocker ? ` · blocker: ${g.blocker.slice(0, 120)}` : ""}
                        </div>
                      </td>
                      <td className="py-2 pr-3 font-mono text-[11px] whitespace-nowrap" style={{ color: "var(--term-muted)" }}>
                        {g.provenance} · p{g.priority}
                      </td>
                      <td className="py-2 text-right font-mono tabular-nums">{g.attempts}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Two-column Runway workspace */}
        <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-12 items-start">
          {/* Left Column: Daily Digest Composer + Recent Digests */}
          <section className="lg:col-span-5 space-y-6">
            <form
              onSubmit={handleParseDigest}
              className="border p-5 space-y-4"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div>
                <h2 className="font-display text-base font-semibold">Ingest Daily Thoughts</h2>
                <p className="mt-0.5 text-xs" style={{ color: "var(--term-muted)" }}>
                  Chunks notes into full-text + vector storage and extracts deduplicated tickets.
                </p>
              </div>

              <div className="space-y-1.5">
                <label htmlFor="digest-title" className="block text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                  Digest Title
                </label>
                <input
                  id="digest-title"
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  maxLength={140}
                  className="w-full border px-3 py-2 text-sm focus:outline-none"
                  style={{
                    backgroundColor: "var(--term-bg)",
                    borderColor: "var(--term-rule)",
                    color: "var(--term-fg)",
                  }}
                />
              </div>

              <div className="space-y-1.5">
                <label htmlFor="digest-body" className="block text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                  Raw Notes or Stream of Consciousness
                </label>
                <textarea
                  id="digest-body"
                  rows={7}
                  value={rawText}
                  onChange={(e) => setRawText(e.target.value)}
                  placeholder="Paste daily reflections, links to research, routing issues, channel needs, or architectural priorities..."
                  className="w-full resize-y border px-3 py-2 text-sm leading-relaxed focus:outline-none"
                  style={{
                    backgroundColor: "var(--term-bg)",
                    borderColor: "var(--term-rule)",
                    color: "var(--term-fg)",
                  }}
                />
              </div>

              {parseFeedback && (
                <p
                  className="text-xs leading-relaxed"
                  style={{ color: parseFeedback.ok ? "var(--term-ok)" : "var(--term-err)" }}
                >
                  {parseFeedback.message}
                </p>
              )}

              <div className="flex items-center justify-between gap-3">
                <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                  {rawText.trim().length} / 40000 chars
                </span>
                <button
                  type="submit"
                  disabled={parsing || !rawText.trim()}
                  className="inline-flex items-center gap-1.5 border px-4 py-2 text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
                  style={{
                    backgroundColor: "var(--term-bg)",
                    borderColor: "var(--term-fg)",
                    color: "var(--term-fg)",
                  }}
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  {parsing ? "Parsing..." : "Parse Digest"}
                </button>
              </div>
            </form>

            {/* Recent Digests */}
            <div
              className="border p-5"
              style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
            >
              <div className="flex items-center justify-between pb-3 border-b" style={{ borderColor: "var(--term-rule)" }}>
                <h2 className="font-display text-base font-semibold">Recent Digests</h2>
                <span className="font-mono text-xs tabular-nums" style={{ color: "var(--term-muted)" }}>
                  {digests.length} saved
                </span>
              </div>

              {digests.length === 0 ? (
                <p className="pt-4 text-xs" style={{ color: "var(--term-muted)" }}>
                  No digests parsed yet. Paste your raw notes above or run <code className="font-mono">/digest</code> in the terminal.
                </p>
              ) : (
                <div className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                  {digests.map((d) => (
                    <div key={d.id} className="py-3 first:pt-3 last:pb-0 space-y-1">
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-medium truncate">{d.title}</span>
                        <span className="font-mono tabular-nums shrink-0" style={{ color: "var(--term-muted)" }}>
                          {d.items_count} items · {formatShortTime(d.created_at)}
                        </span>
                      </div>
                      <p className="text-xs leading-relaxed" style={{ color: "var(--term-muted)" }}>
                        {d.summary}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>

          {/* Right Column: Structured Runway Backlog */}
          <section
            className="lg:col-span-7 border"
            style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
          >
            {/* Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-3 p-4 border-b" style={{ borderColor: "var(--term-rule)" }}>
              <div className="flex flex-wrap items-center gap-1" role="tablist" aria-label="Filter runway tickets by status">
                {filterTabs.map((tab) => {
                  const active = filter === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      onClick={() => setFilter(tab.id)}
                      className="px-3 py-1.5 text-xs font-medium whitespace-nowrap shrink-0 transition-colors"
                      style={{
                        backgroundColor: active ? "var(--term-bg)" : "transparent",
                        color: active ? "var(--term-fg)" : "var(--term-muted)",
                        border: active ? "1px solid var(--term-rule)" : "1px solid transparent",
                      }}
                    >
                      {tab.label} <span className="font-mono tabular-nums">({tab.count})</span>
                    </button>
                  );
                })}
              </div>

              <div className="relative flex-1 min-w-[180px] max-w-xs">
                <Search
                  className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2"
                  style={{ color: "var(--term-muted)" }}
                  aria-hidden="true"
                />
                <input
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Filter tickets..."
                  aria-label="Filter runway tickets"
                  className="w-full border pl-8 pr-3 py-1.5 text-xs focus:outline-none"
                  style={{
                    backgroundColor: "var(--term-bg)",
                    borderColor: "var(--term-rule)",
                    color: "var(--term-fg)",
                  }}
                />
              </div>
            </div>

            {/* Execution Result Banner */}
            {runResult && (
              <div
                className="p-4 border-b text-xs space-y-1.5"
                style={{
                  backgroundColor: "var(--term-bg)",
                  borderColor: "var(--term-rule)",
                }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span
                    className="font-semibold"
                    style={{ color: runResult.ok ? "var(--term-ok)" : "var(--term-err)" }}
                  >
                    {runResult.completed !== undefined
                      ? runResult.ok
                        ? `✓ Verified ${runResult.completed} queued ticket(s)`
                        : `✗ Queue run stopped (${runResult.completed} done, ${runResult.blocked ?? 0} blocked${runResult.error ? ` — ${runResult.error}` : ""})`
                      : runResult.ok
                        ? `✓ Verified ticket ${runResult.ticket?.id ?? ""}`
                        : `✗ Ticket execution did not pass (${runResult.error || runResult.verification_note || "blocked"})`}
                  </span>
                  {(runResult.model || runResult.total_tokens !== undefined) && (
                    <span className="font-mono tabular-nums" style={{ color: "var(--term-muted)" }}>
                      {runResult.model
                        ? `${runResult.provider_used}/${runResult.model} · ${runResult.tokens_used ?? 0} tok`
                        : `${runResult.total_tokens ?? 0} total tok`}
                    </span>
                  )}
                </div>
                {runResult.content && (
                  <p className="whitespace-pre-wrap leading-relaxed" style={{ color: "var(--term-fg)" }}>
                    {runResult.content.slice(0, 600)}
                  </p>
                )}
              </div>
            )}

            {/* Ticket Rows */}
            {!state ? (
              <div className="p-6 space-y-3">
                {[1, 2, 3].map((row) => (
                  <div
                    key={row}
                    className="h-14 border opacity-50"
                    style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)" }}
                  />
                ))}
              </div>
            ) : filteredTickets.length === 0 ? (
              <div className="p-8 text-center space-y-2">
                <p className="text-sm font-medium">No runway tickets match this view.</p>
                <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                  Switch filters or paste a daily digest on the left to extract new queued items.
                </p>
              </div>
            ) : (
              <div className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                {filteredTickets.map((ticket) => {
                  const st = statusDisplay(ticket.status);
                  const isRunning = runningId === ticket.id;
                  const isUpdating = updatingId === ticket.id;
                  return (
                    <article key={ticket.id} className="p-4 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                          <span className="font-semibold" style={{ color: st.color }}>
                            {st.label}
                          </span>
                          <span aria-hidden="true">·</span>
                          <span>p{ticket.priority ?? 2}</span>
                          <span aria-hidden="true">·</span>
                          <span>{ticket.pillar || ticket.category}</span>
                          <span aria-hidden="true">·</span>
                          <span>{ticket.id}</span>
                          {ticket.branch_name && (
                            <>
                              <span aria-hidden="true">·</span>
                              <span>{ticket.branch_name}</span>
                            </>
                          )}
                        </div>

                        <div className="flex items-center gap-2 shrink-0">
                          {ticket.status !== "done" && (
                            <button
                              type="button"
                              disabled={Boolean(runningId)}
                              onClick={() => void handleRunTicket(ticket.id)}
                              className="inline-flex items-center gap-1 border px-2.5 py-1 text-xs font-medium whitespace-nowrap shrink-0 disabled:opacity-45"
                              style={{
                                backgroundColor: "var(--term-bg)",
                                borderColor: "var(--term-rule)",
                                color: "var(--term-fg)",
                              }}
                            >
                              <Play className="h-3 w-3" aria-hidden="true" />
                              {isRunning ? "Running..." : "Run Ticket"}
                            </button>
                          )}
                          {(ticket.status === "blocked" || ticket.status === "done") && (
                            <button
                              type="button"
                              disabled={isUpdating}
                              onClick={() => void handleTicketStatus(ticket, "queued")}
                              className="inline-flex items-center gap-1 border px-2.5 py-1 text-xs whitespace-nowrap shrink-0 disabled:opacity-45"
                              style={{
                                borderColor: "var(--term-rule)",
                                color: "var(--term-muted)",
                              }}
                            >
                              <RotateCcw className="h-3 w-3" aria-hidden="true" />
                              Re-queue
                            </button>
                          )}
                        </div>
                      </div>

                      <h3 className="text-sm font-medium leading-snug">{ticket.title}</h3>

                      {ticket.rationale && (
                        <p className="text-xs leading-relaxed" style={{ color: "var(--term-muted)" }}>
                          {ticket.rationale}
                        </p>
                      )}

                      {ticket.acceptance_criteria && (
                        <p className="text-xs" style={{ color: "var(--term-muted)" }}>
                          <span className="font-medium" style={{ color: "var(--term-fg)" }}>Verify: </span>
                          {ticket.acceptance_criteria}
                        </p>
                      )}

                      {ticket.verification_evidence && (
                        <p className="font-mono text-[11px] leading-relaxed" style={{ color: "var(--term-ok)" }}>
                          Evidence: {ticket.verification_evidence}
                        </p>
                      )}
                    </article>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
