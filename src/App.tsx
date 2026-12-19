import { useCallback, useEffect, useState } from "react";
import { PersonaView } from "./components/PersonaView";
import { RunwayView } from "./components/RunwayView";
import { TerminalView } from "./components/TerminalView";
import { VaultView } from "./components/VaultView";
import type { NinaStateResponse, TerminalSkin, ThemeMode, WorkspaceTab } from "./types";

const THEME_STORAGE_KEY = "nina_theme_mode";
const SKIN_STORAGE_KEY = "nina_terminal_skin";
const SESSION_STORAGE_KEY = "nina_active_session";
const TAB_STORAGE_KEY = "nina_active_tab";

function readInitialTheme(): ThemeMode {
  try {
    const val = localStorage.getItem(THEME_STORAGE_KEY);
    if (val === "light" || val === "dark" || val === "system") return val;
  } catch {
    // ignore storage errors
  }
  return "system";
}

function readInitialSkin(): TerminalSkin {
  try {
    const val = localStorage.getItem(SKIN_STORAGE_KEY);
    if (val === "lingonberry" || val === "warm" || val === "mono") return val;
  } catch {
    // ignore storage errors
  }
  return "lingonberry";
}

function readInitialSession(): string {
  try {
    const val = localStorage.getItem(SESSION_STORAGE_KEY);
    if (val && /^[a-zA-Z0-9_.:-]{1,64}$/.test(val)) return val;
  } catch {
    // ignore storage errors
  }
  return "studio_main";
}

function readInitialTab(): WorkspaceTab {
  try {
    const val = localStorage.getItem(TAB_STORAGE_KEY);
    if (val === "terminal" || val === "runway" || val === "vault" || val === "persona") return val;
  } catch {
    // ignore storage errors
  }
  return "terminal";
}

export default function App() {
  const [state, setState] = useState<NinaStateResponse | null>(null);
  const [themeMode, setThemeMode] = useState<ThemeMode>(readInitialTheme);
  const [skin, setSkin] = useState<TerminalSkin>(readInitialSkin);
  const [activeSession, setActiveSession] = useState<string>(readInitialSession);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>(readInitialTab);
  const [pulsing, setPulsing] = useState(false);

  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute("data-skin", skin);
    try {
      localStorage.setItem(SKIN_STORAGE_KEY, skin);
    } catch {
      // ignore
    }
  }, [skin]);

  useEffect(() => {
    const root = document.documentElement;
    const media = window.matchMedia("(prefers-color-scheme: dark)");

    const applyTheme = () => {
      const isDark = themeMode === "dark" || (themeMode === "system" && media.matches);
      root.classList.toggle("dark", isDark);
    };

    applyTheme();
    try {
      localStorage.setItem(THEME_STORAGE_KEY, themeMode);
    } catch {
      // ignore
    }

    media.addEventListener("change", applyTheme);
    return () => media.removeEventListener("change", applyTheme);
  }, [themeMode]);

  useEffect(() => {
    try {
      localStorage.setItem(SESSION_STORAGE_KEY, activeSession);
    } catch {
      // ignore
    }
  }, [activeSession]);

  useEffect(() => {
    try {
      localStorage.setItem(TAB_STORAGE_KEY, activeTab);
    } catch {
      // ignore
    }
  }, [activeTab]);

  const fetchState = useCallback(async () => {
    try {
      const res = await fetch("/api/state");
      if (res.ok) {
        const data = (await res.json()) as NinaStateResponse;
        setState(data);
      }
    } catch {
      // ignore transient state fetch failure
    }
  }, []);

  useEffect(() => {
    void fetchState();
  }, [fetchState]);

  async function handleRunPulse() {
    if (pulsing) return;
    setPulsing(true);
    try {
      await fetch("/api/pulse", { method: "POST" });
      await fetchState();
    } catch {
      // ignore transient failure
    } finally {
      setPulsing(false);
    }
  }

  const navItems: Array<{ id: WorkspaceTab; label: string }> = [
    { id: "terminal", label: "Terminal" },
    { id: "runway", label: "Digest & Runway" },
    { id: "vault", label: "Vault & Failover" },
    { id: "persona", label: "Persona & Env" },
  ];

  return (
    <div
      className="flex h-screen flex-col overflow-hidden"
      style={{ backgroundColor: "var(--term-bg)", color: "var(--term-fg)" }}
    >
      {/* 3-Zone Top Bar */}
      <header
        className="flex items-center justify-between gap-8 px-4 py-2.5 border-b shrink-0 sm:px-6"
        style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)" }}
      >
        <button
          type="button"
          onClick={() => setActiveTab("terminal")}
          className="font-display text-sm font-semibold tracking-tight whitespace-nowrap shrink-0 text-left"
          style={{ color: "var(--term-fg)" }}
        >
          <span style={{ color: "var(--term-accent)" }}>❍</span> Nina
        </button>

        <nav className="flex items-center gap-6 overflow-x-auto font-sans text-xs font-medium" aria-label="Workspace navigation">
          {navItems.map((item) => {
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className="py-1 border-b-2 transition-colors whitespace-nowrap shrink-0"
                style={{
                  borderColor: active ? "var(--term-accent)" : "transparent",
                  color: active ? "var(--term-fg)" : "var(--term-muted)",
                }}
              >
                {item.label}
              </button>
            );
          })}
        </nav>

        <div className="flex items-center shrink-0">
          <button
            type="button"
            disabled={pulsing}
            onClick={() => void handleRunPulse()}
            className="border px-3 py-1.5 font-sans text-xs font-medium whitespace-nowrap shrink-0 transition-colors disabled:opacity-50"
            style={{
              backgroundColor: "var(--term-surface)",
              borderColor: "var(--term-rule)",
              color: "var(--term-fg)",
            }}
          >
            {pulsing ? "Pulsing..." : "Run Pulse"}
          </button>
        </div>
      </header>

      {activeTab === "terminal" && (
        <TerminalView
          state={state}
          activeSession={activeSession}
          themeMode={themeMode}
          skin={skin}
          onThemeChange={setThemeMode}
          onSkinChange={setSkin}
          onSessionChange={setActiveSession}
          onRefreshState={fetchState}
        />
      )}

      {activeTab === "runway" && <RunwayView state={state} onRefreshState={fetchState} />}

      {activeTab === "vault" && <VaultView state={state} onRefreshState={fetchState} />}

      {activeTab === "persona" && <PersonaView state={state} onRefreshState={fetchState} />}
    </div>
  );
}
