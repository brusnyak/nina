import { useEffect, useState } from "react";
import { Check, Search, X } from "lucide-react";
import type { VaultDetailsResponse } from "../types";

interface VaultViewProps {
  onResolveProposal: (id: string, decision: "approved" | "rejected") => Promise<void>;
  resolvingId: string | null;
  refreshSignal: number;
}

type VaultSection = "facts" | "rules" | "skills" | "episodes" | "org" | "proposals";

export function VaultView({ onResolveProposal, resolvingId, refreshSignal }: VaultViewProps) {
  const [data, setData] = useState<VaultDetailsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [section, setSection] = useState<VaultSection>("facts");
  const [query, setQuery] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function loadVault() {
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await fetch("/api/vault");
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "Failed to load vault");
      setData(json as VaultDetailsResponse);
    } catch (err) {
      setErrorMsg((err as Error).message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadVault();
  }, [refreshSignal]);

  const q = query.trim().toLowerCase();

  const tabs: Array<{ id: VaultSection; label: string; count: number }> = [
    { id: "facts", label: "Facts", count: data?.facts.length ?? 0 },
    { id: "rules", label: "Rules", count: data?.rules.length ?? 0 },
    { id: "skills", label: "Skills", count: data?.skills.length ?? 0 },
    { id: "episodes", label: "Episodes", count: data?.episodes.length ?? 0 },
    { id: "org", label: "Org Runs", count: data?.org_runs.length ?? 0 },
    { id: "proposals", label: "Proposals", count: data?.proposals.length ?? 0 },
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1 rounded-lg bg-slate-200/70 p-1 overflow-x-auto">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setSection(tab.id)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors whitespace-nowrap shrink-0 ${
                section === tab.id
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              {tab.label} ({tab.count})
            </button>
          ))}
        </div>

        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter vault entries..."
            className="w-full rounded-md border border-slate-300 bg-white py-1.5 pl-8 pr-3 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
          />
        </div>
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800">
          {errorMsg}
        </div>
      )}

      <div className="rounded-lg border border-slate-200 bg-white">
        {loading && !data ? (
          <div className="p-8 text-center text-sm text-slate-500">Loading SQLite FTS5 vault...</div>
        ) : !data ? (
          <div className="p-8 text-center text-sm text-slate-500">No vault data available.</div>
        ) : section === "facts" ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-500">
                <tr>
                  <th className="px-5 py-2.5">Subject</th>
                  <th className="px-4 py-2.5">Predicate</th>
                  <th className="px-4 py-2.5">Object</th>
                  <th className="px-5 py-2.5 text-right">Confidence</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {data.facts
                  .filter(
                    (f) =>
                      !q ||
                      f.subject.toLowerCase().includes(q) ||
                      f.predicate.toLowerCase().includes(q) ||
                      f.object.toLowerCase().includes(q)
                  )
                  .map((f) => (
                    <tr key={f.id} className="hover:bg-slate-50/70">
                      <td className="px-5 py-3 font-mono text-xs text-slate-900 whitespace-nowrap">{f.subject}</td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-600 whitespace-nowrap">{f.predicate}</td>
                      <td className="px-4 py-3 text-slate-700">{f.object}</td>
                      <td className="px-5 py-3 text-right font-mono text-xs tabular-nums text-slate-600">
                        {f.confidence.toFixed(2)}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : section === "rules" ? (
          <div className="divide-y divide-slate-200">
            {data.rules
              .filter((r) => !q || r.title.toLowerCase().includes(q) || r.content.toLowerCase().includes(q))
              .map((r) => (
                <div key={r.id} className="px-5 py-3.5">
                  <div className="flex items-center justify-between gap-4">
                    <p className="text-sm font-medium text-slate-900">{r.title}</p>
                    <p className="font-mono text-xs text-slate-500 whitespace-nowrap">
                      scope={r.scope} · v{r.version}
                    </p>
                  </div>
                  <p className="mt-1 text-xs text-slate-600">{r.content}</p>
                </div>
              ))}
          </div>
        ) : section === "skills" ? (
          <div className="divide-y divide-slate-200">
            {data.skills
              .filter((s) => !q || s.name.toLowerCase().includes(q) || s.description.toLowerCase().includes(q))
              .map((s) => (
                <div key={s.id} className="px-5 py-3.5">
                  <div className="flex items-center justify-between gap-4">
                    <p className="font-mono text-xs font-semibold text-slate-900">{s.name}</p>
                    <p className="font-mono text-xs tabular-nums text-slate-500">{s.usage_count} uses</p>
                  </div>
                  <p className="mt-1 text-xs text-slate-700">{s.description}</p>
                  <p className="mt-1 font-mono text-xs text-slate-500">Assert: {s.verification_assertion}</p>
                </div>
              ))}
          </div>
        ) : section === "episodes" ? (
          data.episodes.length === 0 ? (
            <div className="p-10 text-center text-sm text-slate-500">No episodes logged yet.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-500">
                  <tr>
                    <th className="px-5 py-2.5">Goal</th>
                    <th className="px-4 py-2.5">Tier</th>
                    <th className="px-4 py-2.5">Verified</th>
                    <th className="px-5 py-2.5 text-right">Tokens</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {data.episodes
                    .filter((ep) => !q || ep.goal.toLowerCase().includes(q) || ep.summary.toLowerCase().includes(q))
                    .map((ep) => (
                      <tr key={ep.id} className="hover:bg-slate-50/70">
                        <td className="px-5 py-3 text-slate-900">{ep.goal}</td>
                        <td className="px-4 py-3 font-mono text-xs text-slate-600 whitespace-nowrap">{ep.voc_tier}</td>
                        <td className="px-4 py-3 font-mono text-xs whitespace-nowrap">
                          <span className={ep.verified ? "text-emerald-700" : "text-red-700"}>
                            {ep.verified ? "Verified" : "Unverified"}
                          </span>
                        </td>
                        <td className="px-5 py-3 text-right font-mono text-xs tabular-nums text-slate-600">
                          {ep.tokens_used}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )
        ) : section === "org" ? (
          data.org_runs.length === 0 ? (
            <div className="p-10 text-center text-sm text-slate-500">
              No Elastic Budgeted Org runs recorded yet.
            </div>
          ) : (
            <div className="divide-y divide-slate-200">
              {data.org_runs.map((run) => (
                <div key={run.id} className="px-5 py-4">
                  <div className="flex items-center justify-between gap-4">
                    <p className="text-sm font-medium text-slate-900">{run.goal}</p>
                    <p className="font-mono text-xs tabular-nums text-slate-500 whitespace-nowrap">
                      {run.status} · {run.tokens_used}/{run.total_budget} tok
                    </p>
                  </div>
                  <div className="mt-2 space-y-1.5">
                    {run.tickets.map((t) => (
                      <div key={t.id} className="flex items-center justify-between text-xs text-slate-600">
                        <span>
                          <span className="font-mono font-medium text-slate-800">[{t.role_name}]</span> {t.title}
                        </span>
                        <span className="font-mono tabular-nums text-slate-500">
                          {t.status} · {t.tokens_used}/{t.token_budget}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )
        ) : data.proposals.length === 0 ? (
          <div className="p-10 text-center text-sm text-slate-500">No evolution proposals recorded.</div>
        ) : (
          <div className="divide-y divide-slate-200">
            {data.proposals.map((p) => (
              <div key={p.id} className="flex items-start justify-between gap-4 px-5 py-4">
                <div>
                  <p className="text-sm font-medium text-slate-900">{p.title}</p>
                  <p className="mt-0.5 font-mono text-xs text-slate-500">
                    {p.target_type} · {p.status} · {p.expected_delta}
                  </p>
                  <p className="mt-1.5 text-xs text-slate-700">{p.proposed_value}</p>
                </div>
                {p.status === "pending" && (
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      disabled={resolvingId === p.id}
                      onClick={() => onResolveProposal(p.id, "approved")}
                      className="inline-flex items-center gap-1 rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
                    >
                      <Check className="h-3.5 w-3.5" />
                      <span>Approve</span>
                    </button>
                    <button
                      type="button"
                      disabled={resolvingId === p.id}
                      onClick={() => onResolveProposal(p.id, "rejected")}
                      className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 whitespace-nowrap shrink-0"
                    >
                      <X className="h-3.5 w-3.5" />
                      <span>Reject</span>
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
