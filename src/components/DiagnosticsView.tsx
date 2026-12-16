import { useState } from "react";
import { Stethoscope, Terminal } from "lucide-react";
import type { DoctorResponse, TelegramStatusResponse, TestResponse } from "../types";

interface DiagnosticsViewProps {
  telegram: TelegramStatusResponse | null;
  doctorData: DoctorResponse | null;
  onRunDoctor: (provider?: string) => Promise<void>;
  runningDoctor: boolean;
}

export function DiagnosticsView({
  telegram,
  doctorData,
  onRunDoctor,
  runningDoctor,
}: DiagnosticsViewProps) {
  const [provider, setProvider] = useState("");
  const [testResult, setTestResult] = useState<TestResponse | null>(null);
  const [runningTest, setRunningTest] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function handleRunTests(live: boolean) {
    setRunningTest(true);
    setErrorMsg(null);
    try {
      const res = await fetch("/api/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, live }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Test command failed");
      setTestResult(data as TestResponse);
    } catch (err) {
      setErrorMsg((err as Error).message);
    } finally {
      setRunningTest(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-5 py-4">
        <div className="flex items-center gap-3">
          <label htmlFor="diag-provider" className="text-xs font-medium text-slate-600">
            Provider Target
          </label>
          <select
            id="diag-provider"
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-slate-900 focus:outline-none"
          >
            <option value="">Default (config)</option>
            <option value="nim">NVIDIA NIM</option>
            <option value="gemini">Gemini</option>
            <option value="openrouter">OpenRouter</option>
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={runningDoctor}
            onClick={() => onRunDoctor(provider)}
            className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
          >
            <Stethoscope className="h-3.5 w-3.5" />
            <span>{runningDoctor ? "Checking..." : "Run Doctor"}</span>
          </button>
          <button
            type="button"
            disabled={runningTest}
            onClick={() => handleRunTests(false)}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50 whitespace-nowrap shrink-0"
          >
            <Terminal className="h-3.5 w-3.5" />
            <span>{runningTest ? "Running..." : "Run Self-Checks"}</span>
          </button>
          <button
            type="button"
            disabled={runningTest}
            onClick={() => handleRunTests(true)}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50 whitespace-nowrap shrink-0"
          >
            <span>Run Live Smoke Test</span>
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800">
          {errorMsg}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white">
          <div className="border-b border-slate-200 px-5 py-3.5">
            <h2 className="text-sm font-semibold text-slate-900">Provider & Telegram Status</h2>
          </div>
          {!doctorData ? (
            <div className="p-8 text-center text-sm text-slate-500">
              Click Run Doctor to inspect BYOK model discovery, live ping, and Python checks.
            </div>
          ) : (
            <div className="divide-y divide-slate-200 text-xs">
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-slate-600">Provider Key</span>
                <span className={`font-mono font-medium ${doctorData.has_key ? "text-emerald-700" : "text-amber-700"}`}>
                  {doctorData.provider} · {doctorData.has_key ? "Present" : "Missing"}
                </span>
              </div>
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-slate-600">Chat Completion Ping</span>
                <span className={`font-mono font-medium ${doctorData.chat_ok ? "text-emerald-700" : "text-slate-600"}`}>
                  {doctorData.chat_ok ? `OK (${doctorData.chat_sample})` : doctorData.provider_error || "Skipped"}
                </span>
              </div>
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-slate-600">Discovered Chat Models</span>
                <span className="font-mono tabular-nums text-slate-900">{doctorData.chat_models_count}</span>
              </div>
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-slate-600">Python Self-Checks</span>
                <span className={`font-mono font-medium ${doctorData.checks.ok ? "text-emerald-700" : "text-red-700"}`}>
                  {doctorData.checks.ok ? `Passed (${doctorData.checks.stage})` : `Failed (${doctorData.checks.stage})`}
                </span>
              </div>
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-slate-600">Telegram Bot Bridge</span>
                <span className={`font-mono font-medium ${telegram?.ok ? "text-emerald-700" : "text-slate-600"}`}>
                  {telegram?.configured
                    ? telegram.ok
                      ? `Connected (@${telegram.username})`
                      : `Error (${telegram.error || "unreachable"})`
                    : "TELEGRAM_BOT_TOKEN not set"}
                </span>
              </div>
              {doctorData.chat_models_sample.length > 0 && (
                <div className="px-5 py-3">
                  <p className="text-slate-500">Top Discovered Models</p>
                  <p className="mt-1.5 font-mono text-slate-800">{doctorData.chat_models_sample.join(", ")}</p>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="rounded-lg border border-slate-200 bg-white">
          <div className="border-b border-slate-200 px-5 py-3.5">
            <h2 className="text-sm font-semibold text-slate-900">Verification Output</h2>
          </div>
          {!testResult && !doctorData ? (
            <div className="p-8 text-center text-sm text-slate-500">
              No verification output yet. Run Self-Checks to execute compileall and tests.
            </div>
          ) : (
            <div className="p-5 space-y-4">
              {testResult && (
                <>
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium text-slate-700">Stage: {testResult.checks.stage}</span>
                    <span
                      className={`font-mono font-medium ${
                        testResult.checks.ok ? "text-emerald-700" : "text-red-700"
                      }`}
                    >
                      {testResult.checks.ok ? "Passed" : "Failed"}
                    </span>
                  </div>
                  <pre className="max-h-64 overflow-auto rounded-md border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800 whitespace-pre-wrap">
                    {(testResult.checks.stderr || testResult.checks.stdout || "No output").trim()}
                  </pre>
                  {testResult.live && (
                    <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs">
                      <p className="font-medium text-slate-900">Live Tool Smoke Test ({testResult.live.model})</p>
                      <p className="mt-1 text-slate-700">{testResult.live.content}</p>
                    </div>
                  )}
                </>
              )}

              {!testResult && doctorData && (
                <pre className="max-h-64 overflow-auto rounded-md border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800 whitespace-pre-wrap">
                  {(doctorData.checks.stderr || doctorData.checks.stdout || "Checks passed").trim()}
                </pre>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
