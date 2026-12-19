import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  NinaStateResponse,
  ProposalItem,
  SessionMessage,
  SlashResponse,
  TerminalSkin,
  ThemeMode,
  ToolTraceItem,
  TraceEvent,
  TurnResponse,
} from "../types";

interface SlashCommandSpec {
  cmd: string;
  usage: string;
  description: string;
  takesArg?: boolean;
}

const DEFAULT_SLASH_COMMANDS: SlashCommandSpec[] = [
  { cmd: "/help", usage: "/help", description: "List universal commands & shortcuts" },
  { cmd: "/status", usage: "/status", description: "Show provider, model, approval mode, cooldowns, and vault" },
  { cmd: "/approve", usage: "/approve [auto|prompt|plan]", description: "Set tool approval mode (auto, prompt, or read-only plan)", takesArg: true },
  { cmd: "/eval", usage: "/eval [limit]", description: "Inspect turn self-eval scores, flags, and syntax health", takesArg: true },
  { cmd: "/doctor", usage: "/doctor", description: "Run provider key, model, and repo checks" },
  { cmd: "/checks", usage: "/checks", description: "Run Python compileall + unit tests" },
  { cmd: "/pulse", usage: "/pulse", description: "Run proactive EVI watcher sweep" },
  { cmd: "/vault", usage: "/vault [query]", description: "Inspect vault facts, rules, skills, or search", takesArg: true },
  { cmd: "/kb", usage: "/kb <query|reindex>", description: "Search Knowledge Base or backfill missing embeddings", takesArg: true },
  { cmd: "/mcp", usage: "/mcp [list|add <name>]", description: "List or install curated MCP/external app presets", takesArg: true },
  { cmd: "/digest", usage: "/digest [run|text]", description: "Parse raw thoughts into tickets or run next item", takesArg: true },
  { cmd: "/runway", usage: "/runway", description: "Show Runway milestones, open backlog, and checkpoints" },
  { cmd: "/backlog", usage: "/backlog", description: "Inspect queued deferred research tickets" },
  { cmd: "/backup", usage: "/backup", description: "Export portable JSON vault snapshot" },
  { cmd: "/restore", usage: "/restore <path>", description: "Restore vault rows from JSON snapshot", takesArg: true },
  { cmd: "/cooldowns", usage: "/cooldowns [clear]", description: "Inspect or reset persisted provider cooldowns", takesArg: true },
  { cmd: "/model", usage: "/model [id|auto]", description: "List or set live chat model", takesArg: true },
  { cmd: "/provider", usage: "/provider [name]", description: "Show or switch active provider", takesArg: true },
  { cmd: "/org", usage: "/org", description: "Show recent Elastic Org runs" },
  { cmd: "/evolve", usage: "/evolve", description: "Review pending evolution proposals" },
  { cmd: "/sessions", usage: "/sessions", description: "List sessions across CLI, Telegram, Viber, WhatsApp, SMS, Web" },
  { cmd: "/new", usage: "/new [session_id]", description: "Start a fresh session", takesArg: true },
  { cmd: "/resume", usage: "/resume <session_id>", description: "Resume an existing session", takesArg: true },
  { cmd: "/restart", usage: "/restart", description: "Clear active session and reload state" },
  { cmd: "/theme", usage: "/theme [night|day|warm]", description: "Switch Night, Day, or Warm theme", takesArg: true },
  { cmd: "/skin", usage: "/skin [lingonberry|warm|mono]", description: "Switch terminal palette skin", takesArg: true },
  { cmd: "/soul", usage: "/soul [show|preset <name>|reset]", description: "Inspect or switch Nina's persona preset", takesArg: true },
  { cmd: "/env", usage: "/env [refresh]", description: "Inspect ADE, OS, shell, git, and runtime environment", takesArg: true },
  { cmd: "/connectors", usage: "/connectors", description: "Show external connector & MCP readiness" },
  { cmd: "/clear", usage: "/clear", description: "Clear terminal transcript and active session" },
];

type TranscriptEntry =
  | {
      id: string;
      kind: "user";
      timestamp: string;
      surface: string;
      text: string;
    }
  | {
      id: string;
      kind: "assistant";
      timestamp: string;
      surface: string;
      text: string;
      turn?: TurnResponse;
    }
  | {
      id: string;
      kind: "system";
      timestamp: string;
      title: string;
      lines: string[];
      tone?: "normal" | "ok" | "warn" | "error";
    };

interface TerminalViewProps {
  state: NinaStateResponse | null;
  activeSession: string;
  themeMode: ThemeMode;
  skin: TerminalSkin;
  onThemeChange: (mode: ThemeMode) => void;
  onSkinChange: (skin: TerminalSkin) => void;
  onSessionChange: (sessionId: string) => void;
  onRefreshState: () => Promise<void>;
}

function formatDuration(durationMs: number): string {
  const ms = Math.max(0, Math.round(durationMs));
  if (ms < 1000) return `${ms}ms`;
  const totalSec = Math.round(ms / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${mins}m${String(secs).padStart(2, "0")}s`;
}

function formatClock(iso?: string): string {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  } catch {
    return "";
  }
}

export function TerminalView({
  state,
  activeSession,
  themeMode,
  skin,
  onThemeChange,
  onSkinChange,
  onSessionChange,
  onRefreshState,
}: TerminalViewProps) {
  const [entries, setEntries] = useState<TranscriptEntry[]>([]);
  const [input, setInput] = useState("");
  const [providerOverride, setProviderOverride] = useState("");
  const [modelOverride, setModelOverride] = useState("auto");
  const [approveOverride, setApproveOverride] = useState<"" | "auto" | "plan" | "prompt">("");
  const [busy, setBusy] = useState(false);
  const [statusLabel, setStatusLabel] = useState("Ready for instructions");
  const [liveTools, setLiveTools] = useState<ToolTraceItem[]>([]);
  const [liveTrace, setLiveTrace] = useState<TraceEvent[]>([]);
  const [liveReasoning, setLiveReasoning] = useState("");
  const [liveText, setLiveText] = useState("");
  const [openTraceIds, setOpenTraceIds] = useState<Record<string, boolean>>({});
  const [history, setHistory] = useState<string[]>([]);
  const [historyIdx, setHistoryIdx] = useState<number>(-1);
  const [paletteIdx, setPaletteIdx] = useState(0);
  const [paletteDismissed, setPaletteDismissed] = useState(false);
  const [fileSuggestions, setFileSuggestions] = useState<string[]>([]);
  const [resolvingProposalId, setResolvingProposalId] = useState<string | null>(null);

  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadSessionMessages = useCallback(async (sid: string) => {
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sid)}/messages`);
      if (!res.ok) return;
      const data = (await res.json()) as { messages?: SessionMessage[] };
      const msgs = data.messages || [];
      const mapped: TranscriptEntry[] = msgs.map((m, i) =>
        m.role === "user"
          ? {
              id: `hist-${i}-${m.timestamp}`,
              kind: "user",
              timestamp: m.timestamp,
              surface: m.surface,
              text: m.content,
            }
          : m.role === "assistant"
            ? {
                id: `hist-${i}-${m.timestamp}`,
                kind: "assistant",
                timestamp: m.timestamp,
                surface: m.surface,
                text: m.content,
              }
            : {
                id: `hist-${i}-${m.timestamp}`,
                kind: "system",
                timestamp: m.timestamp,
                title: m.role,
                lines: m.content.split("\n"),
                tone: "warn",
              }
      );
      setEntries(mapped);
    } catch {
      // ignore transient load failure
    }
  }, []);

  useEffect(() => {
    void loadSessionMessages(activeSession);
  }, [activeSession, loadSessionMessages]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [entries, busy, liveTools.length, liveText]);

  const appendSystem = useCallback(
    (title: string, lines: string[], tone: "normal" | "ok" | "warn" | "error" = "normal") => {
      setEntries((prev) => [
        ...prev,
        {
          id: `sys-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          kind: "system",
          timestamp: new Date().toISOString(),
          title,
          lines,
          tone,
        },
      ]);
    },
    []
  );

  const catalogModels = useMemo(() => {
    const map = state?.models_catalog?.models;
    if (!map) return [];
    return Object.keys(map).sort();
  }, [state?.models_catalog]);

  const activeAtToken = useMemo(() => {
    if (paletteDismissed) return null;
    const m = input.match(/(?:^|\s)@([^\s@]*)$/);
    return m ? m[1] : null;
  }, [input, paletteDismissed]);

  useEffect(() => {
    if (activeAtToken === null) {
      setFileSuggestions([]);
      return;
    }
    const ctrl = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const res = await fetch(
          `/api/workspace/files?prefix=${encodeURIComponent(activeAtToken)}&limit=16`,
          { signal: ctrl.signal }
        );
        if (!res.ok) return;
        const data = (await res.json()) as { files?: string[] };
        setFileSuggestions(Array.isArray(data.files) ? data.files : []);
      } catch {
        // ignore aborted or transient lookup errors
      }
    }, 90);
    return () => {
      window.clearTimeout(timer);
      ctrl.abort();
    };
  }, [activeAtToken]);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 144)}px`;
  }, [input]);

  interface CompletionItem {
    key: string;
    label: string;
    description: string;
    insert: string;
    runNow?: boolean;
    kind: "slash" | "arg" | "file";
  }

  const completions = useMemo<CompletionItem[]>(() => {
    if (paletteDismissed) return [];

    // @file completion
    if (activeAtToken !== null) {
      return fileSuggestions.map((rel) => ({
        key: `file:${rel}`,
        label: `@${rel}`,
        description: "workspace file",
        insert: input.replace(/@([^\s@]*)$/, `@${rel} `),
        kind: "file" as const,
      }));
    }

    // Slash command name completion
    if (input.startsWith("/") && !input.includes("\n") && !input.includes(" ")) {
      const q = input.toLowerCase();
      return DEFAULT_SLASH_COMMANDS.filter((c) => c.cmd.startsWith(q)).map((c) => ({
        key: `cmd:${c.cmd}`,
        label: c.cmd,
        description: c.description,
        insert: c.takesArg ? `${c.cmd} ` : c.cmd,
        runNow: !c.takesArg,
        kind: "slash" as const,
      }));
    }

    // Slash command argument completion
    if (input.startsWith("/") && !input.includes("\n") && input.includes(" ")) {
      const spaceIdx = input.indexOf(" ");
      const cmd = input.slice(0, spaceIdx).toLowerCase();
      const rest = input.slice(spaceIdx + 1);
      const q = rest.toLowerCase();

      const argMap: Record<string, string[]> = {
        "/model": ["auto", ...catalogModels],
        "/provider": ["nim", "gemini", "openrouter", "litellm", "anthropic", "openai_compatible"],
        "/approve": ["auto", "prompt", "plan"],
        "/theme": ["night", "day", "warm", "system"],
        "/skin": ["lingonberry", "warm", "mono"],
        "/soul": ["show", "preset jarvis", "preset friday", "preset mentor", "preset minimal", "reset"],
        "/env": ["refresh"],
        "/resume": (state?.sessions || []).map((s) => s.session_id),
        "/mcp": ["list", "add github", "add fetch", "add brave-search", "add tavily-search", "add sqlite", "add postgres"],
      };
      const choices = argMap[cmd] || [];
      return choices
        .filter((val) => val.toLowerCase().startsWith(q))
        .slice(0, 14)
        .map((val) => ({
          key: `arg:${cmd}:${val}`,
          label: `${cmd} ${val}`,
          description: "argument",
          insert: `${cmd} ${val}`,
          runNow: false,
          kind: "arg" as const,
        }));
    }

    return [];
  }, [activeAtToken, catalogModels, fileSuggestions, input, paletteDismissed, state?.sessions]);

  const showPalette = completions.length > 0;

  useEffect(() => {
    setPaletteIdx(0);
  }, [input, completions.length]);

  const handleResolveProposal = useCallback(
    async (id: string, decision: "approved" | "rejected") => {
      setResolvingProposalId(id);
      try {
        const res = await fetch(`/api/proposals/${encodeURIComponent(id)}/resolve`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ decision }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Failed to resolve proposal");
        appendSystem("evolve", [`Proposal ${id} ${decision}.`], decision === "approved" ? "ok" : "normal");
        await onRefreshState();
      } catch (err) {
        appendSystem("evolve", [(err as Error).message], "error");
      } finally {
        setResolvingProposalId(null);
      }
    },
    [appendSystem, onRefreshState]
  );

  const runSlashCommand = useCallback(
    async (raw: string) => {
      const parts = raw.trim().split(/\s+/);
      const cmd = parts[0].toLowerCase();
      const arg = raw.trim().slice(parts[0].length).trim();

      if (cmd === "/theme") {
        const lowerArg = arg.toLowerCase();
        let targetTheme: ThemeMode = themeMode;
        if (lowerArg === "light" || lowerArg === "day") {
          targetTheme = "light";
          onThemeChange("light");
        } else if (lowerArg === "dark" || lowerArg === "night") {
          targetTheme = "dark";
          onThemeChange("dark");
        } else if (lowerArg === "warm") {
          onSkinChange("warm");
          appendSystem("theme", ["Theme skin set to warm."], "ok");
          return;
        } else if (lowerArg === "system") {
          targetTheme = "system";
          onThemeChange("system");
        } else {
          targetTheme = themeMode === "system" ? "light" : themeMode === "light" ? "dark" : "system";
          onThemeChange(targetTheme);
        }
        try {
          await fetch("/api/slash", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              command: raw.trim(),
              provider: providerOverride,
              session: activeSession,
            }),
          });
        } catch {
          // ignore
        }
        appendSystem("theme", [`Theme set to ${targetTheme}. (Options: light, dark, warm, system)`], "ok");
        return;
      }

      if (cmd === "/skin") {
        if (arg === "lingonberry" || arg === "warm" || arg === "mono") {
          onSkinChange(arg);
          appendSystem("skin", [`Skin set to ${arg}.`], "ok");
        } else {
          appendSystem("skin", [`Current skin: ${skin}. Options: lingonberry, warm, mono`], "normal");
        }
        return;
      }

      if (cmd === "/help") {
        appendSystem(
          "commands",
          [
            ...DEFAULT_SLASH_COMMANDS.map((c) => `${c.usage.padEnd(28, " ")} ${c.description}`),
            "",
            "keys: enter send · shift+enter newline · tab complete · @file attach · ctrl+c cancel/clear · ctrl+l clear",
          ],
          "normal"
        );
        return;
      }

      setBusy(true);
      setStatusLabel(`Running ${cmd}...`);
      try {
        const res = await fetch("/api/slash", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            command: raw.trim(),
            provider: providerOverride,
            session: activeSession,
          }),
        });
        const data = (await res.json()) as SlashResponse & { error?: string };
        if (!res.ok) {
          throw new Error(data.error || `Command ${cmd} failed`);
        }
        if (!data.handled) {
          appendSystem("command", [`Unknown command '${cmd}'. Type /help for commands.`], "warn");
          return;
        }
        if (cmd === "/clear" || cmd === "/restart") {
          setEntries([]);
        }
        if (data.session_id && data.session_id !== activeSession) {
          onSessionChange(data.session_id);
        }
        if (cmd === "/provider" && data.ok && arg) {
          setProviderOverride(arg.toLowerCase());
        }
        if (cmd !== "/clear") {
          appendSystem(data.title || cmd.slice(1), (data.text || "").split("\n"), data.ok ? "ok" : "error");
        }
        await onRefreshState();
      } catch (err) {
        appendSystem(cmd.slice(1), [(err as Error).message], "error");
      } finally {
        setBusy(false);
        setStatusLabel("Ready for instructions");
      }
    },
    [
      activeSession,
      appendSystem,
      onRefreshState,
      onSessionChange,
      onSkinChange,
      onThemeChange,
      providerOverride,
      skin,
      themeMode,
    ]
  );

  const cancelActiveTurn = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
  }, []);

  useEffect(() => {
    const onGlobalKeyDown = (e: KeyboardEvent) => {
      if (busy && e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === "c") {
        const selected = window.getSelection()?.toString() || "";
        if (!selected) {
          e.preventDefault();
          cancelActiveTurn();
        }
      }
    };
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, [busy, cancelActiveTurn]);

  const submitPrompt = useCallback(
    async (rawText?: string) => {
      const text = (rawText ?? input).trim();
      if (!text || busy) return;

      setHistory((prev) => (prev[0] === text ? prev : [text, ...prev].slice(0, 50)));
      setHistoryIdx(-1);
      setInput("");
      setPaletteDismissed(false);

      // Always commit user input to transcript immediately for instantaneous feedback
      setEntries((prev) => [
        ...prev,
        {
          id: `usr-${Date.now()}`,
          kind: "user",
          timestamp: new Date().toISOString(),
          surface: "terminal",
          text,
        },
      ]);

      if (text.startsWith("/")) {
        await runSlashCommand(text);
        return;
      }

      const controller = new AbortController();
      abortRef.current = controller;
      setBusy(true);
      setLiveTools([]);
      setLiveTrace([]);
      setLiveReasoning("");
      setLiveText("");
      setStatusLabel("Thinking");
      try {
        const res = await fetch("/api/turn/stream", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            prompt: text,
            provider: providerOverride,
            model: modelOverride !== "auto" ? modelOverride : "",
            approve: approveOverride,
            session: activeSession,
          }),
          signal: controller.signal,
        });

        const contentType = res.headers.get("content-type") || "";
        if (!res.ok || contentType.includes("application/json")) {
          const data = (await res.json()) as TurnResponse & { error?: string };
          if (!res.ok) {
            throw new Error(data.error || "Agent turn failed");
          }
          setEntries((prev) => [
            ...prev,
            {
              id: `asst-${Date.now()}`,
              kind: "assistant",
              timestamp: new Date().toISOString(),
              surface: "terminal",
              text: data.content,
              turn: data,
            },
          ]);
          await onRefreshState();
          return;
        }

        const reader = res.body?.getReader();
        if (!reader) {
          throw new Error("Streaming response body unavailable.");
        }

        const decoder = new TextDecoder();
        let buffer = "";
        let finalTurn: TurnResponse | null = null;

        const handleFrame = (rawFrame: string) => {
          const lines = rawFrame.split("\n");
          for (const line of lines) {
            if (!line.startsWith("data:")) continue;
            const jsonText = line.slice(5).trim();
            if (!jsonText) continue;
            const ev = JSON.parse(jsonText) as TraceEvent & { data?: TurnResponse };

            if (ev.type === "status" && ev.message) {
              setStatusLabel(ev.message);
            } else if (ev.type === "planner_decision") {
              setLiveTrace((prev) => [...prev, ev]);
              setStatusLabel(`tier=${ev.tier || "mid"} · ${ev.planned ? "planned" : "direct"}`);
            } else if (ev.type === "plan") {
              setLiveTrace((prev) => [...prev, ev]);
              const count = Array.isArray(ev.steps) ? ev.steps.length : 0;
              if (count > 0) setStatusLabel(`Plan ready (${count} steps)`);
            } else if (ev.type === "reasoning" && ev.delta) {
              setLiveReasoning((prev) => (prev + ev.delta).slice(-320));
            } else if (ev.type === "tool" && ev.trace) {
              setLiveText("");
              setLiveTools((prev) => [...prev, ev.trace as ToolTraceItem]);
            } else if (ev.type === "checkpoint") {
              setLiveTrace((prev) => [...prev, ev]);
              setStatusLabel(`Checkpoint ${ev.checkpoint || "saved"}`);
            } else if (ev.type === "auto_check") {
              setLiveTrace((prev) => [...prev, ev]);
              setStatusLabel(ev.ok ? "Auto-check passed" : "Auto-check failed — repairing");
            } else if (ev.type === "repair_round") {
              setLiveTrace((prev) => [...prev, ev]);
              setStatusLabel(`Repair round ${ev.round ?? ""}`);
            } else if (ev.type === "budget_extension") {
              setLiveTrace((prev) => [...prev, ev]);
              setStatusLabel(`Budget extended (${ev.attempt ?? 1})`);
            } else if (ev.type === "verification") {
              setLiveTrace((prev) => [...prev, ev]);
              setStatusLabel(ev.passed ? "Verification passed" : "Verification failed");
            } else if (ev.type === "token" && ev.delta) {
              setLiveText((prev) => prev + ev.delta);
            } else if (ev.type === "result" && ev.data) {
              finalTurn = ev.data;
            } else if (ev.type === "error") {
              throw new Error(ev.error || "Agent turn failed");
            }
          }
        };

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          let sep = buffer.indexOf("\n\n");
          while (sep !== -1) {
            const frame = buffer.slice(0, sep);
            buffer = buffer.slice(sep + 2);
            handleFrame(frame);
            sep = buffer.indexOf("\n\n");
          }
        }
        if (buffer.trim()) {
          handleFrame(buffer);
        }

        if (finalTurn) {
          const completed: TurnResponse = finalTurn;
          setEntries((prev) => [
            ...prev,
            {
              id: `asst-${Date.now()}`,
              kind: "assistant",
              timestamp: new Date().toISOString(),
              surface: "terminal",
              text: completed.content,
              turn: completed,
            },
          ]);
          await onRefreshState();
        } else {
          throw new Error("Stream ended before returning a result.");
        }
      } catch (err) {
        if ((err as Error).name === "AbortError") {
          appendSystem("cancelled", ["Turn cancelled by user."], "warn");
        } else {
          appendSystem("error", [(err as Error).message], "error");
        }
      } finally {
        abortRef.current = null;
        setLiveTools([]);
        setLiveTrace([]);
        setLiveReasoning("");
        setLiveText("");
        setBusy(false);
        setStatusLabel("Ready for instructions");
      }
    },
    [
      activeSession,
      appendSystem,
      approveOverride,
      busy,
      input,
      modelOverride,
      onRefreshState,
      providerOverride,
      runSlashCommand,
    ]
  );

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "l") {
      e.preventDefault();
      void runSlashCommand("/clear");
      return;
    }

    if (e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === "c") {
      const el = e.currentTarget;
      const hasSelection = el.selectionStart !== el.selectionEnd;
      if (busy) {
        e.preventDefault();
        cancelActiveTurn();
        return;
      }
      if (!hasSelection && input.length > 0) {
        e.preventDefault();
        setInput("");
        setPaletteDismissed(true);
        setHistoryIdx(-1);
        return;
      }
    }

    if (showPalette && completions.length > 0) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setPaletteIdx((i) => (i + 1) % completions.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setPaletteIdx((i) => (i - 1 + completions.length) % completions.length);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setPaletteDismissed(true);
        return;
      }
      if (e.key === "Tab") {
        e.preventDefault();
        const picked = completions[paletteIdx];
        if (picked) {
          setInput(picked.insert);
          if (picked.kind === "file") {
            setPaletteDismissed(false);
          }
        }
        return;
      }
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        const picked = completions[paletteIdx];
        if (picked) {
          if (picked.kind === "file" || picked.kind === "arg") {
            setInput(picked.insert);
            setPaletteDismissed(true);
          } else if (picked.runNow) {
            void submitPrompt(picked.label);
          } else if (input.trim() === picked.label) {
            void submitPrompt(picked.label);
          } else {
            setInput(picked.insert);
          }
        } else {
          void submitPrompt();
        }
        return;
      }
    }

    if (e.key === "ArrowUp" && !input.includes("\n")) {
      if (history.length > 0) {
        e.preventDefault();
        const nextIdx = Math.min(history.length - 1, historyIdx + 1);
        setHistoryIdx(nextIdx);
        setInput(history[nextIdx]);
      }
      return;
    }

    if (e.key === "ArrowDown" && !input.includes("\n") && historyIdx >= 0) {
      e.preventDefault();
      const nextIdx = historyIdx - 1;
      setHistoryIdx(nextIdx);
      setInput(nextIdx < 0 ? "" : history[nextIdx]);
      return;
    }

    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitPrompt();
    }
  }

  function cycleTheme() {
    const next: ThemeMode = themeMode === "system" ? "light" : themeMode === "light" ? "dark" : "system";
    onThemeChange(next);
  }

  function cycleSkin() {
    const next: TerminalSkin = skin === "lingonberry" ? "warm" : skin === "warm" ? "mono" : "lingonberry";
    onSkinChange(next);
  }

  const activeProviderLabel = providerOverride || state?.provider || "nim";
  const activeModelLabel =
    modelOverride !== "auto" ? modelOverride : state?.model || "auto";
  const activeApproveLabel = approveOverride || state?.approval_mode || "auto";

  const hasAnyKey = state
    ? state.has_nvidia_key ||
      state.has_gemini_key ||
      state.has_openrouter_key ||
      Boolean(state.has_litellm_key) ||
      Boolean(state.has_anthropic_key)
    : true;

  return (
    <div
      className="flex flex-1 min-h-0 flex-col overflow-hidden font-mono text-[13px] leading-relaxed"
      style={{ backgroundColor: "var(--term-bg)", color: "var(--term-fg)" }}
      onClick={() => inputRef.current?.focus()}
    >
      {/* Pure terminal scrollback */}
      <main ref={scrollRef} className="flex-1 overflow-y-auto px-4 py-4 sm:px-6">
        <div className="mx-auto max-w-5xl space-y-4">
          {/* Authentic CLI startup lines (no fat web navbar) */}
          <div className="space-y-0.5 pb-2">
            <div>
              <span className="font-semibold" style={{ color: "var(--term-accent)" }}>
                ❍ Nina{state?.version ? ` v${state.version}` : ""}
              </span>{" "}
              <span style={{ color: "var(--term-muted)" }}>
                · standalone · session={activeSession}
                {state?.workdir ? ` · ${state.workdir}` : ""}
              </span>
            </div>
            <div className="text-xs" style={{ color: "var(--term-muted)" }}>
              provider={activeProviderLabel} · model={activeModelLabel}
              {state?.stats
                ? ` · facts=${state.stats.active_facts} · rules=${state.stats.rules} · kb=${state.stats.kb_chunks ?? 0}`
                : ""}
              {state?.fallback_chain && state.fallback_chain.length > 1
                ? ` · failover=${state.fallback_chain.join("->")}`
                : ""}
              {" · /help"}
            </div>
            {!hasAnyKey && (
              <div className="text-xs" style={{ color: "var(--term-warn)" }}>
                no BYOK key set (NVIDIA_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY) — slash diagnostics active
              </div>
            )}
            <div className="pt-1 select-none" style={{ color: "var(--term-rule)" }}>
              {"────────────────────────────────────────────────────────────────────────"}
            </div>
          </div>

          {entries.map((entry) => {
            if (entry.kind === "user") {
              return (
                <div key={entry.id} className="pt-1">
                  <div className="flex items-start gap-2">
                    <span className="select-none font-semibold" style={{ color: "var(--term-accent)" }}>
                      ❯
                    </span>
                    <span className="whitespace-pre-wrap break-words font-medium">{entry.text}</span>
                  </div>
                </div>
              );
            }

            if (entry.kind === "system") {
              const titleColor =
                entry.tone === "ok"
                  ? "var(--term-ok)"
                  : entry.tone === "warn"
                    ? "var(--term-warn)"
                    : entry.tone === "error"
                      ? "var(--term-err)"
                      : "var(--term-muted)";
              return (
                <div key={entry.id} className="pl-4">
                  <div className="text-xs font-semibold" style={{ color: titleColor }}>
                    [{entry.title}]
                  </div>
                  <pre className="mt-0.5 whitespace-pre-wrap break-words text-xs leading-relaxed">
                    {entry.lines.join("\n")}
                  </pre>
                </div>
              );
            }

            const turn = entry.turn;
            const verifyLabel =
              turn?.verified === true
                ? "✓ verified"
                : turn?.verified === false
                  ? "✗ unverified"
                  : "no edits";
            const statusLine = turn
              ? turn.status_footer ||
                `◇ ${turn.model} via ${turn.provider_used || turn.voc?.provider || "nim"} in ${formatDuration(turn.duration_ms)} · ${verifyLabel} · ${formatClock(entry.timestamp)}`
              : `◇ ${entry.surface} · ${formatClock(entry.timestamp)}`;
            const hasTrace = Boolean(
              turn &&
                ((turn.trace && turn.trace.length > 0) ||
                  (turn.edited && turn.edited.length > 0) ||
                  turn.tier ||
                  turn.stop)
            );
            const traceOpen = Boolean(openTraceIds[entry.id]);

            return (
              <div key={entry.id} className="space-y-2 pl-1">
                {turn && turn.tools.length > 0 && (
                  <div className="space-y-0.5 text-xs">
                    {turn.tools.map((t, idx) => (
                      <div key={`${t.name}-${idx}`} className="flex items-center gap-2 min-w-0">
                        <span className="shrink-0" style={{ color: t.ok ? "var(--term-ok)" : "var(--term-err)" }}>
                          {t.ok ? "✓" : "✗"}
                        </span>
                        <span className="shrink-0">{t.name}</span>
                        {t.target && (
                          <span className="truncate max-w-md" style={{ color: "var(--term-secondary)" }}>
                            {t.target}
                          </span>
                        )}
                        <span className="tabular-nums shrink-0" style={{ color: "var(--term-muted)" }}>
                          ({formatDuration(t.duration_ms)})
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {turn?.reasoning_excerpt && (
                  <div className="text-xs italic" style={{ color: "var(--term-muted)" }}>
                    Thought: {turn.reasoning_excerpt}
                  </div>
                )}

                {turn && turn.rolled_back.length > 0 && (
                  <div className="text-xs" style={{ color: "var(--term-err)" }}>
                    ✗ rolled back: {turn.rolled_back.join(", ")}
                  </div>
                )}

                <pre className="whitespace-pre-wrap break-words leading-relaxed">{entry.text}</pre>

                {turn && turn.new_proposals.length > 0 && (
                  <div className="space-y-1 text-xs">
                    {turn.new_proposals.map((prop: ProposalItem) => (
                      <div key={prop.id} className="flex flex-wrap items-center gap-3">
                        <span style={{ color: "var(--term-warn)" }}>
                          [proposal] {prop.title} ({prop.target_type})
                        </span>
                        <button
                          type="button"
                          disabled={resolvingProposalId === prop.id}
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleResolveProposal(prop.id, "approved");
                          }}
                          className="font-semibold hover:underline disabled:opacity-50"
                          style={{ color: "var(--term-ok)" }}
                        >
                          [Approve]
                        </button>
                        <button
                          type="button"
                          disabled={resolvingProposalId === prop.id}
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleResolveProposal(prop.id, "rejected");
                          }}
                          className="font-semibold hover:underline disabled:opacity-50"
                          style={{ color: "var(--term-err)" }}
                        >
                          [Reject]
                        </button>
                      </div>
                    ))}
                  </div>
                )}

                {/* Crush-style turn status footer + collapsible core trace */}
                <div
                  className="flex items-center gap-2 text-xs"
                  style={{ color: turn && turn.verified === false ? "var(--term-err)" : "var(--term-muted)" }}
                >
                  <span className="shrink-0 tabular-nums">{statusLine}</span>
                  {hasTrace && (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        setOpenTraceIds((prev) => ({ ...prev, [entry.id]: !prev[entry.id] }));
                      }}
                      className="shrink-0 hover:underline whitespace-nowrap"
                      style={{ color: "var(--term-secondary)" }}
                    >
                      {traceOpen ? "[hide trace]" : "[trace]"}
                    </button>
                  )}
                  <span className="flex-1 overflow-hidden whitespace-nowrap select-none opacity-60">
                    {"────────────────────────────────────────────────────────────────────────"}
                  </span>
                </div>

                {hasTrace && traceOpen && turn && (
                  <div
                    className="border p-3 text-xs space-y-1.5"
                    style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
                  >
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 tabular-nums" style={{ color: "var(--term-muted)" }}>
                      <span>tier={turn.tier || "mid"}</span>
                      <span>stop={turn.stop || "done"}</span>
                      <span>steps={turn.steps ?? turn.tools.length}</span>
                      <span>verified={turn.verified === true ? "pass" : turn.verified === false ? "fail" : "no-edits"}</span>
                      {turn.verification_note && <span>note={turn.verification_note}</span>}
                    </div>
                    {turn.edited && turn.edited.length > 0 && (
                      <div style={{ color: "var(--term-fg)" }}>
                        edited: {turn.edited.join(", ")}
                      </div>
                    )}
                    {turn.trace && turn.trace.length > 0 && (
                      <div className="space-y-0.5 pt-1 border-t" style={{ borderColor: "var(--term-rule)", color: "var(--term-muted)" }}>
                        {turn.trace.map((ev, idx) => (
                          <div key={idx} className="truncate tabular-nums">
                            {ev.type}
                            {ev.tier ? ` · tier=${ev.tier}` : ""}
                            {ev.name ? ` · ${ev.name}` : ""}
                            {ev.checkpoint ? ` · ${ev.checkpoint}` : ""}
                            {ev.round !== undefined ? ` · round=${ev.round}` : ""}
                            {ev.attempt !== undefined ? ` · attempt=${ev.attempt}` : ""}
                            {ev.ok !== undefined ? ` · ok=${String(ev.ok)}` : ""}
                            {ev.passed !== undefined ? ` · passed=${String(ev.passed)}` : ""}
                            {ev.stop ? ` · stop=${ev.stop}` : ""}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}

          {busy && (
            <div className="space-y-1.5 pl-1 text-xs">
              {liveTrace.length > 0 && (
                <div className="space-y-0.5 tabular-nums" style={{ color: "var(--term-muted)" }}>
                  {liveTrace.slice(-4).map((ev, idx) => (
                    <div key={`trace-${idx}`} className="truncate">
                      · {ev.type}
                      {ev.tier ? ` (${ev.tier})` : ""}
                      {ev.checkpoint ? ` ${ev.checkpoint}` : ""}
                      {ev.ok !== undefined ? ` ok=${String(ev.ok)}` : ""}
                      {ev.passed !== undefined ? ` passed=${String(ev.passed)}` : ""}
                    </div>
                  ))}
                </div>
              )}
              {liveTools.length > 0 && (
                <div className="space-y-0.5">
                  {liveTools.map((t, idx) => (
                    <div key={`live-${t.name}-${idx}`} className="flex items-center gap-2 min-w-0">
                      <span className="shrink-0" style={{ color: t.ok ? "var(--term-ok)" : "var(--term-err)" }}>
                        {t.ok ? "✓" : "✗"}
                      </span>
                      <span className="shrink-0">{t.name}</span>
                      {t.target && (
                        <span className="truncate max-w-md" style={{ color: "var(--term-secondary)" }}>
                          {t.target}
                        </span>
                      )}
                      <span className="tabular-nums shrink-0" style={{ color: "var(--term-muted)" }}>
                        ({formatDuration(t.duration_ms)})
                      </span>
                    </div>
                  ))}
                </div>
              )}
              {liveReasoning && (
                <div className="text-xs italic truncate" style={{ color: "var(--term-muted)" }}>
                  Thought: {liveReasoning}
                </div>
              )}
              {liveText && (
                <pre className="whitespace-pre-wrap break-words text-[13px] leading-relaxed" style={{ color: "var(--term-fg)" }}>
                  {liveText}
                </pre>
              )}
              <div className="flex items-center gap-3" style={{ color: "var(--term-secondary)" }}>
                <span className="inline-block animate-spin font-semibold">⠋</span>
                <span>{statusLabel}...</span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    cancelActiveTurn();
                  }}
                  className="hover:underline whitespace-nowrap shrink-0"
                  style={{ color: "var(--term-muted)" }}
                >
                  [cancel]
                </button>
              </div>
            </div>
          )}
        </div>
      </main>

      {/* Pinned pure terminal prompt + Crush/pi-style bottom statusline */}
      <footer className="relative shrink-0 px-4 pt-2 pb-1.5 sm:px-6">
        <div className="relative mx-auto max-w-5xl">
          {showPalette && completions.length > 0 && (
            <div
              className="absolute bottom-full left-0 z-20 mb-2 w-full max-w-xl max-h-64 overflow-y-auto border py-1 text-xs"
              style={{
                backgroundColor: "var(--term-surface)",
                borderColor: "var(--term-accent)",
              }}
            >
              {completions.map((item, idx) => {
                const selected = idx === paletteIdx;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onMouseEnter={() => setPaletteIdx(idx)}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (item.kind === "slash" && item.runNow) {
                        setInput("");
                        void runSlashCommand(item.label);
                      } else {
                        setInput(item.insert);
                        if (item.kind !== "slash") {
                          setPaletteDismissed(true);
                        }
                        inputRef.current?.focus();
                      }
                    }}
                    className="flex w-full items-center justify-between gap-4 px-3 py-1 text-left"
                    style={{
                      backgroundColor: selected ? "var(--term-accent-soft)" : "transparent",
                      color: selected ? "var(--term-fg)" : "var(--term-muted)",
                    }}
                  >
                    <span className="font-semibold truncate" style={{ color: selected ? "var(--term-accent)" : "var(--term-fg)" }}>
                      {item.label}
                    </span>
                    <span className="truncate shrink-0">{item.description}</span>
                  </button>
                );
              })}
            </div>
          )}

          <div className="flex items-start gap-2 border-t pt-2" style={{ borderColor: "var(--term-rule)" }}>
            <span
              className="mt-0.5 select-none font-semibold"
              style={{ color: "var(--term-accent)" }}
              aria-hidden="true"
            >
              ❯
            </span>
            <textarea
              ref={inputRef}
              rows={1}
              value={input}
              disabled={busy}
              onChange={(e) => {
                setInput(e.target.value);
                setPaletteDismissed(false);
              }}
              onKeyDown={handleKeyDown}
              placeholder={busy ? statusLabel : "Ready for instructions"}
              aria-label="Nina terminal prompt"
              className="max-h-36 min-h-[24px] flex-1 resize-none bg-transparent py-0.5 leading-relaxed focus:outline-none disabled:opacity-60"
              style={{ color: "var(--term-fg)" }}
            />
          </div>

          {/* 1-line terminal mode/status bar */}
          <div
            className="mt-1.5 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-[11px]"
            style={{ color: "var(--term-muted)" }}
          >
            <div className="flex flex-wrap items-center gap-2 min-w-0">
              <span
                className="px-1.5 py-0.5 font-semibold shrink-0"
                style={{ backgroundColor: "var(--term-ok)", color: "var(--term-bg)" }}
              >
                {busy ? "BUSY" : "NORMAL"}
              </span>
              <span className="truncate tabular-nums">
                {activeProviderLabel}/{activeModelLabel} · {activeSession} · {entries.length} items
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-3 shrink-0">
              <label className="inline-flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                <span>model:</span>
                <select
                  aria-label="Select model"
                  value={modelOverride}
                  disabled={busy}
                  onChange={(e) => setModelOverride(e.target.value)}
                  className="border px-1.5 py-0.5 text-[11px] focus:outline-none"
                  style={{
                    backgroundColor: "var(--term-surface)",
                    borderColor: "var(--term-rule)",
                    color: "var(--term-fg)",
                  }}
                >
                  <option value="auto">auto ({state?.model || "catalog"})</option>
                  {catalogModels.map((mid) => (
                    <option key={mid} value={mid}>
                      {mid}
                    </option>
                  ))}
                </select>
              </label>

              <label className="inline-flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                <span>mode:</span>
                <select
                  aria-label="Select approval mode"
                  value={activeApproveLabel}
                  disabled={busy}
                  onChange={(e) => setApproveOverride(e.target.value as "auto" | "plan" | "prompt")}
                  className="border px-1.5 py-0.5 text-[11px] focus:outline-none"
                  style={{
                    backgroundColor: "var(--term-surface)",
                    borderColor: "var(--term-rule)",
                    color: "var(--term-fg)",
                  }}
                >
                  <option value="auto">auto</option>
                  <option value="plan">plan</option>
                  <option value="prompt">prompt</option>
                </select>
              </label>

              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  cycleTheme();
                }}
                className="hover:underline whitespace-nowrap shrink-0"
                style={{ color: "var(--term-fg)" }}
              >
                theme:{themeMode}
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  cycleSkin();
                }}
                className="hover:underline whitespace-nowrap shrink-0"
                style={{ color: "var(--term-fg)" }}
              >
                skin:{skin}
              </button>
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
}
