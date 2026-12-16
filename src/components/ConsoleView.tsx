import { useEffect, useState } from "react";
import { RotateCcw, Send } from "lucide-react";
import type { NinaStateResponse, SessionMessage, TurnResponse } from "../types";

interface ConsoleViewProps {
  state: NinaStateResponse | null;
  activeSession: string;
  onSessionChange: (sessionId: string) => void;
  onTurnComplete: () => Promise<void>;
}

const PROVIDERS = [
  { id: "", label: "Default (auto)" },
  { id: "nim", label: "NVIDIA NIM" },
  { id: "gemini", label: "Gemini" },
  { id: "openrouter", label: "OpenRouter" },
  { id: "openai_compatible", label: "OpenAI Compatible" },
];

export function ConsoleView({
  state,
  activeSession,
  onSessionChange,
  onTurnComplete,
}: ConsoleViewProps) {
  const [prompt, setPrompt] = useState("");
  const [provider, setProvider] = useState("");
  const [messages, setMessages] = useState<SessionMessage[]>([]);
  const [loadingMsgs, setLoadingMsgs] = useState(false);
  const [running, setRunning] = useState(false);
  const [lastTurn, setLastTurn] = useState<TurnResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function loadMessages(sid: string) {
    setLoadingMsgs(true);
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sid)}/messages`);
      const data = await res.json();
      if (res.ok) {
        setMessages(data.messages || []);
      }
    } catch {
      // ignore transient load failure
    } finally {
      setLoadingMsgs(false);
    }
  }

  useEffect(() => {
    void loadMessages(activeSession);
  }, [activeSession]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = prompt.trim();
    if (!trimmed || running) return;

    setRunning(true);
    setErrorMsg(null);
    try {
      const res = await fetch("/api/turn", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: trimmed,
          provider,
          session: activeSession,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || "Turn failed");
      }
      setLastTurn(data as TurnResponse);
      setPrompt("");
      await loadMessages(activeSession);
      await onTurnComplete();
    } catch (err) {
      setErrorMsg((err as Error).message);
    } finally {
      setRunning(false);
    }
  }

  async function handleClear() {
    setErrorMsg(null);
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(activeSession)}/clear`, {
        method: "POST",
      });
      if (res.ok) {
        setMessages([]);
        setLastTurn(null);
        await onTurnComplete();
      }
    } catch (err) {
      setErrorMsg((err as Error).message);
    }
  }

  const missingActiveKey =
    state &&
    ((provider === "nim" && !state.has_nvidia_key) ||
      (provider === "gemini" && !state.has_gemini_key) ||
      (provider === "openrouter" && !state.has_openrouter_key) ||
      (!provider && !state.has_nvidia_key && !state.has_gemini_key && !state.has_openrouter_key));

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
      <div className="flex flex-col rounded-lg border border-slate-200 bg-white lg:col-span-2">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3">
          <div className="flex items-center gap-3">
            <label htmlFor="session-select" className="text-xs font-medium text-slate-600">
              Session
            </label>
            <input
              id="session-select"
              value={activeSession}
              onChange={(e) => onSessionChange(e.target.value)}
              className="w-40 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900 focus:border-slate-900 focus:outline-none"
              placeholder="studio_main"
            />
            <select
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
              aria-label="Model provider"
              className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-800 focus:border-slate-900 focus:outline-none"
            >
              {PROVIDERS.map((p) => (
                <option key={p.id || "auto"} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={handleClear}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 whitespace-nowrap shrink-0"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>Clear Session</span>
          </button>
        </div>

        {missingActiveKey && (
          <div className="border-b border-amber-200 bg-amber-50 px-5 py-2.5 text-xs text-amber-900">
            No BYOK API key is set in environment variables for this provider. Add{" "}
            <span className="font-mono font-medium">NVIDIA_API_KEY</span>,{" "}
            <span className="font-mono font-medium">GEMINI_API_KEY</span>, or{" "}
            <span className="font-mono font-medium">OPENROUTER_API_KEY</span> in AI Studio Settings / Secrets to run live turns.
          </div>
        )}

        <div className="flex-1 divide-y divide-slate-200 overflow-y-auto px-5 py-2 max-h-[520px] min-h-[320px]">
          {loadingMsgs && messages.length === 0 ? (
            <div className="py-12 text-center text-sm text-slate-500">Loading session transcript...</div>
          ) : messages.length === 0 ? (
            <div className="py-16 text-center">
              <p className="text-sm font-medium text-slate-700">No messages in {activeSession}</p>
              <p className="mt-1 text-xs text-slate-500">
                Send a prompt below to execute Nina's Python kernel (VOC router, parallel reads, verification gate).
              </p>
            </div>
          ) : (
            messages.map((m, idx) => (
              <div key={`${m.timestamp}-${idx}`} className="py-4">
                <div className="flex items-center gap-2 text-xs text-slate-500">
                  <span className="font-semibold text-slate-900">
                    {m.role === "user" ? "You" : m.role === "assistant" ? "Nina" : m.role}
                  </span>
                  <span aria-hidden="true">·</span>
                  <span className="font-mono">{m.surface}</span>
                  <span aria-hidden="true">·</span>
                  <span className="font-mono tabular-nums">
                    {new Date(m.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                  </span>
                </div>
                <pre className="mt-2 whitespace-pre-wrap font-sans text-sm leading-relaxed text-slate-800">
                  {m.content}
                </pre>
              </div>
            ))
          )}
        </div>

        {errorMsg && (
          <div className="border-t border-red-200 bg-red-50 px-5 py-2.5 text-xs text-red-800">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="border-t border-slate-200 p-4">
          <div className="flex gap-3">
            <textarea
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Ask Nina to inspect modules, run checks, query the vault, or patch code..."
              className="flex-1 resize-none rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
            />
            <button
              type="submit"
              disabled={running || !prompt.trim()}
              className="inline-flex items-center gap-2 self-end rounded-md bg-slate-900 px-4 py-2.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
            >
              <Send className="h-3.5 w-3.5" />
              <span>{running ? "Running..." : "Send"}</span>
            </button>
          </div>
        </form>
      </div>

      <div className="space-y-4">
        <div className="rounded-lg border border-slate-200 bg-white p-5">
          <h3 className="text-sm font-semibold text-slate-900">Last Turn Execution</h3>
          {!lastTurn ? (
            <p className="mt-3 text-xs text-slate-500">
              Run a turn to inspect VOC routing, model selection, tool traces, and verification status.
            </p>
          ) : (
            <div className="mt-4 space-y-4 text-xs">
              <div className="grid grid-cols-2 gap-3 border-b border-slate-200 pb-3">
                <div>
                  <p className="text-slate-500">VOC Tier</p>
                  <p className="mt-0.5 font-mono font-medium text-slate-900">{lastTurn.voc.tier}</p>
                </div>
                <div>
                  <p className="text-slate-500">Verification</p>
                  <p
                    className={`mt-0.5 font-mono font-medium ${
                      lastTurn.verified ? "text-emerald-700" : "text-red-700"
                    }`}
                  >
                    {lastTurn.verified ? "Verified" : "Unverified"}
                  </p>
                </div>
                <div>
                  <p className="text-slate-500">Tokens</p>
                  <p className="mt-0.5 font-mono tabular-nums text-slate-900">{lastTurn.tokens_used}</p>
                </div>
                <div>
                  <p className="text-slate-500">Duration</p>
                  <p className="mt-0.5 font-mono tabular-nums text-slate-900">{lastTurn.duration_ms} ms</p>
                </div>
              </div>

              <div>
                <p className="text-slate-500">Model & VOC Rationale</p>
                <p className="mt-1 font-mono text-slate-800">{lastTurn.model}</p>
                <p className="mt-1 text-slate-600">{lastTurn.voc.rationale}</p>
              </div>

              {lastTurn.rolled_back.length > 0 && (
                <div className="rounded-md border border-red-200 bg-red-50 p-2.5 text-red-800">
                  Rolled back: {lastTurn.rolled_back.join(", ")}
                </div>
              )}

              <div>
                <p className="font-medium text-slate-700">Tool Trace ({lastTurn.tools.length})</p>
                {lastTurn.tools.length === 0 ? (
                  <p className="mt-1 text-slate-500">No tools invoked.</p>
                ) : (
                  <div className="mt-2 divide-y divide-slate-200 border border-slate-200 rounded-md">
                    {lastTurn.tools.map((t, idx) => (
                      <div key={`${t.name}-${idx}`} className="flex items-center justify-between px-3 py-2">
                        <span className="font-mono text-slate-800">{t.name}</span>
                        <span className="font-mono tabular-nums text-slate-500">
                          {t.ok ? "ok" : "error"} · {t.duration_ms}ms
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
