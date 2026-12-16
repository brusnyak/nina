import { useState } from "react";
import { Play } from "lucide-react";
import type { NinaStateResponse } from "../types";

interface PulseViewProps {
  state: NinaStateResponse | null;
  onRunPulse: () => Promise<void>;
  pulsing: boolean;
  onRefresh: () => Promise<void>;
}

export function PulseView({ state, onRunPulse, pulsing, onRefresh }: PulseViewProps) {
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function handleToggle(id: string) {
    setTogglingId(id);
    setErrorMsg(null);
    try {
      const res = await fetch(`/api/watchers/${encodeURIComponent(id)}/toggle`, {
        method: "POST",
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "Failed to toggle watcher");
      await onRefresh();
    } catch (err) {
      setErrorMsg((err as Error).message);
    } finally {
      setTogglingId(null);
    }
  }

  if (!state) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        Loading EVI watchers...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {errorMsg && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800">
          {errorMsg}
        </div>
      )}

      <div className="rounded-lg border border-slate-200 bg-white">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">Proactive EVI Watchers</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Expected Value of Information threshold: {state.evi_threshold.toFixed(2)}
            </p>
          </div>
          <button
            type="button"
            disabled={pulsing}
            onClick={onRunPulse}
            className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
          >
            <Play className="h-3.5 w-3.5" />
            <span>{pulsing ? "Running Sweep..." : "Run Pulse Sweep"}</span>
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-500">
              <tr>
                <th className="px-5 py-2.5">Label</th>
                <th className="px-4 py-2.5">Kind</th>
                <th className="px-4 py-2.5">Target</th>
                <th className="px-4 py-2.5">State</th>
                <th className="px-5 py-2.5 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {state.watchers.map((w) => (
                <tr key={w.id} className="hover:bg-slate-50/70">
                  <td className="px-5 py-3 font-medium text-slate-900 whitespace-nowrap">{w.label}</td>
                  <td className="px-4 py-3 font-mono text-xs text-slate-600 whitespace-nowrap">{w.kind}</td>
                  <td className="px-4 py-3 font-mono text-xs text-slate-600">{w.target}</td>
                  <td className="px-4 py-3 font-mono text-xs whitespace-nowrap">
                    <span className={w.enabled ? "text-emerald-700" : "text-slate-500"}>
                      {w.enabled ? "Enabled" : "Paused"}
                    </span>
                  </td>
                  <td className="px-5 py-3 text-right">
                    <button
                      type="button"
                      disabled={togglingId === w.id}
                      onClick={() => handleToggle(w.id)}
                      className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 whitespace-nowrap shrink-0"
                    >
                      {w.enabled ? "Pause" : "Enable"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-lg border border-slate-200 bg-white">
        <div className="border-b border-slate-200 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-slate-900">EVI Scoring History</h2>
        </div>
        {state.evi_logs.length === 0 ? (
          <div className="p-10 text-center text-sm text-slate-500">
            No sweep results recorded yet. Click Run Pulse Sweep above to compute EVI scores.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-500">
                <tr>
                  <th className="px-5 py-2.5">Watcher</th>
                  <th className="px-4 py-2.5 text-right">Novelty</th>
                  <th className="px-4 py-2.5 text-right">Urgency</th>
                  <th className="px-4 py-2.5 text-right">EVI</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-5 py-2.5">Summary</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {state.evi_logs.map((log) => (
                  <tr key={log.id} className="hover:bg-slate-50/70">
                    <td className="px-5 py-3 font-medium text-slate-900 whitespace-nowrap">{log.watcher_label}</td>
                    <td className="px-4 py-3 text-right font-mono text-xs tabular-nums text-slate-600">
                      {log.novelty.toFixed(2)}
                    </td>
                    <td className="px-4 py-3 text-right font-mono text-xs tabular-nums text-slate-600">
                      {log.urgency.toFixed(2)}
                    </td>
                    <td className="px-4 py-3 text-right font-mono text-xs font-semibold tabular-nums text-slate-900">
                      {log.evi_score.toFixed(3)}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs whitespace-nowrap">
                      <span className={log.dispatched ? "text-emerald-700" : "text-slate-500"}>
                        {log.dispatched ? "Dispatched" : "Suppressed"}
                      </span>
                    </td>
                    <td className="px-5 py-3 text-xs text-slate-700">{log.summary}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
