import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Database,
  LayoutDashboard,
  Menu,
  Play,
  Stethoscope,
  Terminal,
  X,
} from "lucide-react";
import { ConsoleView } from "./components/ConsoleView";
import { DiagnosticsView } from "./components/DiagnosticsView";
import { OverviewView } from "./components/OverviewView";
import { PulseView } from "./components/PulseView";
import { VaultView } from "./components/VaultView";
import type { DoctorResponse, NinaStateResponse, TelegramStatusResponse } from "./types";

type TabId = "overview" | "console" | "vault" | "pulse" | "diagnostics";

const NAV_ITEMS: Array<{ id: TabId; label: string; icon: typeof LayoutDashboard }> = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "console", label: "Agent Console", icon: Terminal },
  { id: "vault", label: "Vault & Skills", icon: Database },
  { id: "pulse", label: "EVI Pulse", icon: Activity },
  { id: "diagnostics", label: "Diagnostics", icon: Stethoscope },
];

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>("overview");
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [state, setState] = useState<NinaStateResponse | null>(null);
  const [telegram, setTelegram] = useState<TelegramStatusResponse | null>(null);
  const [doctorData, setDoctorData] = useState<DoctorResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [pulsing, setPulsing] = useState(false);
  const [runningDoctor, setRunningDoctor] = useState(false);
  const [resolvingId, setResolvingId] = useState<string | null>(null);
  const [activeSession, setActiveSession] = useState("studio_main");
  const [vaultRefreshSignal, setVaultRefreshSignal] = useState(0);
  const [bannerError, setBannerError] = useState<string | null>(null);

  const fetchState = useCallback(async () => {
    try {
      const [stateRes, tgRes] = await Promise.all([
        fetch("/api/state"),
        fetch("/api/telegram/status"),
      ]);
      if (stateRes.ok) {
        const s = (await stateRes.json()) as NinaStateResponse;
        setState(s);
      }
      if (tgRes.ok) {
        const t = (await tgRes.json()) as TelegramStatusResponse;
        setTelegram(t);
      }
      setBannerError(null);
    } catch (err) {
      setBannerError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchState();
  }, [fetchState]);

  async function handleRunPulse() {
    setPulsing(true);
    setBannerError(null);
    try {
      const res = await fetch("/api/pulse", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Pulse sweep failed");
      await fetchState();
      setActiveTab("pulse");
    } catch (err) {
      setBannerError((err as Error).message);
    } finally {
      setPulsing(false);
    }
  }

  async function handleRunDoctor(provider?: string) {
    setRunningDoctor(true);
    setBannerError(null);
    try {
      const res = await fetch("/api/doctor", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: provider || "" }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Doctor failed");
      setDoctorData(data as DoctorResponse);
      await fetchState();
      setActiveTab("diagnostics");
    } catch (err) {
      setBannerError((err as Error).message);
    } finally {
      setRunningDoctor(false);
    }
  }

  async function handleResolveProposal(id: string, decision: "approved" | "rejected") {
    setResolvingId(id);
    setBannerError(null);
    try {
      const res = await fetch(`/api/proposals/${encodeURIComponent(id)}/resolve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Failed to resolve proposal");
      await fetchState();
      setVaultRefreshSignal((v) => v + 1);
    } catch (err) {
      setBannerError((err as Error).message);
    } finally {
      setResolvingId(null);
    }
  }

  const currentNav = NAV_ITEMS.find((n) => n.id === activeTab) || NAV_ITEMS[0];

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex">
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-30 bg-slate-950/30 lg:hidden"
          onClick={() => setMobileMenuOpen(false)}
          aria-hidden="true"
        />
      )}

      <aside
        className={`fixed inset-y-0 left-0 z-40 w-64 border-r border-slate-200 bg-white flex flex-col transition-transform duration-150 lg:static lg:translate-x-0 ${
          mobileMenuOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex h-16 items-center justify-between border-b border-slate-200 px-5">
          <span className="font-display text-lg font-bold tracking-tight text-slate-950 whitespace-nowrap shrink-0">
            Nina
          </span>
          <button
            type="button"
            onClick={() => setMobileMenuOpen(false)}
            className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 lg:hidden"
            aria-label="Close navigation"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <nav className="flex-1 space-y-1 p-3">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setActiveTab(item.id);
                  setMobileMenuOpen(false);
                }}
                className={`flex w-full items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors whitespace-nowrap ${
                  isActive
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        {state && state.sessions.length > 0 && (
          <div className="border-t border-slate-200 p-4">
            <p className="text-xs font-medium text-slate-500">Recent Sessions</p>
            <div className="mt-2 space-y-1">
              {state.sessions.slice(0, 4).map((s) => (
                <button
                  key={s.session_id}
                  type="button"
                  onClick={() => {
                    setActiveSession(s.session_id);
                    setActiveTab("console");
                    setMobileMenuOpen(false);
                  }}
                  className={`flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-xs transition-colors ${
                    activeSession === s.session_id && activeTab === "console"
                      ? "bg-slate-100 font-medium text-slate-900"
                      : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                  }`}
                >
                  <span className="truncate font-mono">{s.session_id}</span>
                  <span className="font-mono tabular-nums text-slate-400">{s.message_count}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-16 items-center justify-between gap-4 border-b border-slate-200 bg-white px-4 sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="rounded-md p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
              aria-label="Open navigation"
            >
              <Menu className="h-4 w-4" />
            </button>
            <div className="flex items-center gap-2 text-sm text-slate-500 truncate">
              <span>Workspace</span>
              <span aria-hidden="true">/</span>
              <span className="font-medium text-slate-900">{currentNav.label}</span>
            </div>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            <button
              type="button"
              disabled={pulsing}
              onClick={handleRunPulse}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50 whitespace-nowrap shrink-0"
            >
              <Play className="h-3.5 w-3.5" />
              <span>{pulsing ? "Sweeping..." : "Run Pulse"}</span>
            </button>
            <button
              type="button"
              disabled={runningDoctor}
              onClick={() => handleRunDoctor()}
              className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
            >
              <Stethoscope className="h-3.5 w-3.5" />
              <span>{runningDoctor ? "Checking..." : "Run Doctor"}</span>
            </button>
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 lg:p-8">
          <div className="mx-auto max-w-6xl space-y-6">
            {bannerError && (
              <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800">
                {bannerError}
              </div>
            )}

            {activeTab === "overview" && (
              <OverviewView
                state={state}
                telegram={telegram}
                loading={loading}
                onNavigate={(tab) => setActiveTab(tab)}
                onResolveProposal={handleResolveProposal}
                resolvingId={resolvingId}
              />
            )}

            {activeTab === "console" && (
              <ConsoleView
                state={state}
                activeSession={activeSession}
                onSessionChange={setActiveSession}
                onTurnComplete={async () => {
                  await fetchState();
                  setVaultRefreshSignal((v) => v + 1);
                }}
              />
            )}

            {activeTab === "vault" && (
              <VaultView
                onResolveProposal={handleResolveProposal}
                resolvingId={resolvingId}
                refreshSignal={vaultRefreshSignal}
              />
            )}

            {activeTab === "pulse" && (
              <PulseView
                state={state}
                onRunPulse={handleRunPulse}
                pulsing={pulsing}
                onRefresh={fetchState}
              />
            )}

            {activeTab === "diagnostics" && (
              <DiagnosticsView
                telegram={telegram}
                doctorData={doctorData}
                onRunDoctor={handleRunDoctor}
                runningDoctor={runningDoctor}
              />
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
