import { ArrowRight, Check, X } from "lucide-react";
import type { NinaStateResponse, TelegramStatusResponse } from "../types";

interface OverviewViewProps {
  state: NinaStateResponse | null;
  telegram: TelegramStatusResponse | null;
  loading: boolean;
  onNavigate: (tab: "console" | "vault" | "pulse" | "diagnostics") => void;
  onResolveProposal: (id: string, decision: "approved" | "rejected") => Promise<void>;
  resolvingId: string | null;
}

export function OverviewView({
  state,
  telegram,
  loading,
  onNavigate,
  onResolveProposal,
  resolvingId,
}: OverviewViewProps) {
  if (loading && !state) {
    return (
      <div className="space-y-6">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((idx) => (
            <div key={idx} className="h-24 rounded-lg border border-slate-200 bg-white p-4" />
          ))}
        </div>
        <div className="h-64 rounded-lg border border-slate-200 bg-white p-5" />
      </div>
    );
  }

  if (!state) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Unable to load Nina state. Run Diagnostics to verify the Python runtime.
      </div>
    );
  }

  const pendingProposals = state.proposals.filter((p) => p.status === "pending");

  const keySummary = [
    { name: "NVIDIA NIM", ready: state.has_nvidia_key, env: "NVIDIA_API_KEY" },
    { name: "Gemini", ready: state.has_gemini_key, env: "GEMINI_API_KEY" },
    { name: "OpenRouter", ready: state.has_openrouter_key, env: "OPENROUTER_API_KEY" },
    {
      name: "Telegram Bot",
      ready: Boolean(telegram?.ok ?? state.has_telegram_token),
      env: "TELEGRAM_BOT_TOKEN",
      detail: telegram?.ok && telegram.username ? `@${telegram.username}` : undefined,
    },
  ];

  return (
    <div className="space-y-8">
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <p className="text-xs font-medium text-slate-500">Active Provider</p>
          <p className="mt-1.5 text-lg font-semibold text-slate-900">{state.provider}</p>
          <p className="mt-1 truncate font-mono text-xs text-slate-500">{state.model}</p>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <p className="text-xs font-medium text-slate-500">Vault Knowledge</p>
          <p className="mt-1.5 font-mono text-lg font-semibold tabular-nums text-slate-900">
            {state.stats.active_facts} facts
          </p>
          <p className="mt-1 font-mono text-xs tabular-nums text-slate-500">
            {state.stats.rules} rules · {state.stats.skills} skills
          </p>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <p className="text-xs font-medium text-slate-500">Recorded Episodes</p>
          <p className="mt-1.5 font-mono text-lg font-semibold tabular-nums text-slate-900">
            {state.stats.episodes}
          </p>
          <p className="mt-1 font-mono text-xs tabular-nums text-slate-500">
            {state.sessions.length} active session(s)
          </p>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <p className="text-xs font-medium text-slate-500">EVI Watchers</p>
          <p className="mt-1.5 font-mono text-lg font-semibold tabular-nums text-slate-900">
            {state.stats.watchers} enabled
          </p>
          <p className="mt-1 font-mono text-xs tabular-nums text-slate-500">
            Threshold {state.evi_threshold.toFixed(2)}
          </p>
        </div>
      </section>

      <section className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
            <h2 className="text-sm font-semibold text-slate-900">Environment & Credentials</h2>
            <button
              type="button"
              onClick={() => onNavigate("diagnostics")}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700 hover:text-slate-950 whitespace-nowrap shrink-0"
            >
              <span>Inspect runtime</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="divide-y divide-slate-200">
            {keySummary.map((item) => (
              <div key={item.name} className="flex items-center justify-between px-5 py-3 text-sm">
                <div>
                  <p className="font-medium text-slate-900">{item.name}</p>
                  <p className="font-mono text-xs text-slate-500">
                    {item.detail ? `${item.env} · ${item.detail}` : item.env}
                  </p>
                </div>
                <span
                  className={`font-mono text-xs font-medium ${
                    item.ready ? "text-emerald-700" : "text-amber-700"
                  }`}
                >
                  {item.ready ? "Configured" : "Not set"}
                </span>
              </div>
            ))}
          </div>
          <div className="border-t border-slate-200 bg-slate-50 px-5 py-3 text-xs text-slate-600">
            Working directory: <span className="font-mono text-slate-800">{state.workdir}</span>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
            <h2 className="text-sm font-semibold text-slate-900">Pending Evolution Proposals</h2>
            <button
              type="button"
              onClick={() => onNavigate("vault")}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700 hover:text-slate-950 whitespace-nowrap shrink-0"
            >
              <span>Open vault</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>

          {pendingProposals.length === 0 ? (
            <div className="px-5 py-10 text-center">
              <p className="text-sm text-slate-600">No pending rule or skill proposals.</p>
              <p className="mt-1 text-xs text-slate-500">
                When Nina proposes a behavioral rule or skill during a turn, it awaits your approval here.
              </p>
              <button
                type="button"
                onClick={() => onNavigate("console")}
                className="mt-4 rounded-md border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 whitespace-nowrap shrink-0"
              >
                Open Agent Console
              </button>
            </div>
          ) : (
            <div className="divide-y divide-slate-200">
              {pendingProposals.map((p) => (
                <div key={p.id} className="px-5 py-3.5">
                  <div className="flex items-start justify-between gap-4">
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-slate-900">{p.title}</p>
                      <p className="mt-0.5 text-xs text-slate-500">
                        {p.target_type} · {p.expected_delta}
                      </p>
                      <p className="mt-1.5 text-xs text-slate-700">{p.proposed_value}</p>
                    </div>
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
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>

      <section className="rounded-lg border border-slate-200 bg-white">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-slate-900">Recent EVI Pulse Logs</h2>
          <button
            type="button"
            onClick={() => onNavigate("pulse")}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700 hover:text-slate-950 whitespace-nowrap shrink-0"
          >
            <span>Manage watchers</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>

        {state.evi_logs.length === 0 ? (
          <div className="px-5 py-8 text-center text-sm text-slate-500">
            No EVI sweep logs recorded yet. Use Run Pulse in the header to evaluate watchers.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-500">
                <tr>
                  <th className="px-5 py-2.5">Watcher</th>
                  <th className="px-4 py-2.5 text-right">EVI Score</th>
                  <th className="px-4 py-2.5">Outcome</th>
                  <th className="px-5 py-2.5">Summary</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {state.evi_logs.slice(0, 6).map((log) => (
                  <tr key={log.id} className="hover:bg-slate-50/70">
                    <td className="px-5 py-2.5 font-medium text-slate-900 whitespace-nowrap">
                      {log.watcher_label}
                    </td>
                    <td className="px-4 py-2.5 text-right font-mono tabular-nums text-slate-700 whitespace-nowrap">
                      {log.evi_score.toFixed(3)}
                    </td>
                    <td className="px-4 py-2.5 whitespace-nowrap">
                      <span
                        className={`font-mono text-xs font-medium ${
                          log.dispatched ? "text-emerald-700" : "text-slate-500"
                        }`}
                      >
                        {log.dispatched ? "Dispatched" : "Suppressed"}
                      </span>
                    </td>
                    <td className="px-5 py-2.5 text-slate-600">{log.summary}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
