import { useCallback, useEffect, useMemo, useState } from "react";
import type {
  ConnectorStatus,
  EnvironmentSnapshot,
  NinaStateResponse,
  PersonaPreviewResponse,
  PersonaResponse,
  SoulConfig,
  SoulPresetInfo,
  SoulSurface,
} from "../types";

interface PersonaViewProps {
  state: NinaStateResponse | null;
  onRefreshState: () => Promise<void>;
}

type EditorTab = "identity" | "boundaries" | "surfaces" | "preview";

const SURFACE_LABELS: Record<SoulSurface, string> = {
  cli: "CLI",
  web: "Web",
  telegram: "Telegram",
  sms: "SMS",
};

const TONE_OPTIONS = [
  { value: "terse_engineer", label: "Terse Engineer" },
  { value: "crisp_operator", label: "Crisp Operator" },
  { value: "mentor", label: "Mentor" },
  { value: "custom", label: "Custom" },
];

const CANDOR_OPTIONS = [
  { value: "direct", label: "Direct" },
  { value: "balanced", label: "Balanced" },
  { value: "gentle", label: "Gentle" },
];

const PROACTIVITY_OPTIONS = [
  { value: "proactive", label: "Proactive" },
  { value: "balanced", label: "Balanced" },
  { value: "reactive", label: "Reactive" },
];

function cloneSoul(soul: SoulConfig): SoulConfig {
  return {
    ...soul,
    core_principles: [...soul.core_principles],
    hard_boundaries: [...soul.hard_boundaries],
    surface_overrides: { ...soul.surface_overrides },
  };
}

function soulsEqual(a: SoulConfig | null, b: SoulConfig | null): boolean {
  if (!a || !b) return true;
  return JSON.stringify(a) === JSON.stringify(b);
}

export function PersonaView({ state, onRefreshState }: PersonaViewProps) {
  const [savedSoul, setSavedSoul] = useState<SoulConfig | null>(null);
  const [draft, setDraft] = useState<SoulConfig | null>(null);
  const [presets, setPresets] = useState<SoulPresetInfo[]>([]);
  const [surfaces, setSurfaces] = useState<SoulSurface[]>(["cli", "web", "telegram", "sms"]);
  const [markdown, setMarkdown] = useState("");
  const [envSnap, setEnvSnap] = useState<EnvironmentSnapshot | null>(null);
  const [connectors, setConnectors] = useState<ConnectorStatus[]>([]);
  const [editorTab, setEditorTab] = useState<EditorTab>("identity");
  const [previewSurface, setPreviewSurface] = useState<SoulSurface>("cli");
  const [compiledPreview, setCompiledPreview] = useState("");
  const [tokenEstimate, setTokenEstimate] = useState(0);

  const [newPrinciple, setNewPrinciple] = useState("");
  const [newBoundary, setNewBoundary] = useState("");

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [resetting, setResetting] = useState<string | null>(null);
  const [refreshingEnv, setRefreshingEnv] = useState(false);
  const [refreshingPreview, setRefreshingPreview] = useState(false);
  const [statusNote, setStatusNote] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setStatusNote(null);
    try {
      const [personaRes, connRes] = await Promise.all([
        fetch("/api/persona"),
        fetch("/api/connectors"),
      ]);
      if (!personaRes.ok) {
        const err = await personaRes.json().catch(() => ({}));
        throw new Error(err.error || "Failed to load persona configuration.");
      }
      const pData = (await personaRes.json()) as PersonaResponse;
      setSavedSoul(pData.soul);
      setDraft(cloneSoul(pData.soul));
      setPresets(pData.presets || []);
      if (Array.isArray(pData.surfaces) && pData.surfaces.length > 0) {
        setSurfaces(pData.surfaces);
      }
      setMarkdown(pData.markdown || "");
      setCompiledPreview(pData.compiled_preview || "");
      setTokenEstimate(pData.token_estimate || 0);
      if (pData.environment) {
        setEnvSnap(pData.environment);
      }
      if (connRes.ok) {
        const cData = (await connRes.json()) as { connectors?: ConnectorStatus[] };
        setConnectors(cData.connectors || []);
      }
    } catch (err) {
      setStatusNote({ kind: "error", text: (err as Error).message });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const isDirty = useMemo(() => !soulsEqual(savedSoul, draft), [savedSoul, draft]);

  const refreshPreview = useCallback(async (surface: SoulSurface) => {
    setRefreshingPreview(true);
    try {
      const res = await fetch("/api/persona/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ surface }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.error || "Failed to refresh preview.");
      }
      const data = (await res.json()) as PersonaPreviewResponse;
      setCompiledPreview(data.compiled_preview || "");
      setTokenEstimate(data.token_estimate || 0);
    } catch (err) {
      setStatusNote({ kind: "error", text: (err as Error).message });
    } finally {
      setRefreshingPreview(false);
    }
  }, []);

  async function handleRefreshEnv() {
    setRefreshingEnv(true);
    setStatusNote(null);
    try {
      const [envRes, connRes] = await Promise.all([
        fetch("/api/environment?force=1"),
        fetch("/api/connectors"),
      ]);
      if (!envRes.ok) {
        const err = await envRes.json().catch(() => ({}));
        throw new Error(err.error || "Failed to refresh environment probe.");
      }
      const envData = (await envRes.json()) as { environment?: EnvironmentSnapshot };
      if (envData.environment) setEnvSnap(envData.environment);
      if (connRes.ok) {
        const cData = (await connRes.json()) as { connectors?: ConnectorStatus[] };
        setConnectors(cData.connectors || []);
      }
      setStatusNote({ kind: "ok", text: "Environment snapshot refreshed." });
    } catch (err) {
      setStatusNote({ kind: "error", text: (err as Error).message });
    } finally {
      setRefreshingEnv(false);
    }
  }

  async function handleSave() {
    if (!draft || saving) return;
    setSaving(true);
    setStatusNote(null);
    try {
      const res = await fetch("/api/persona", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      });
      const data = (await res.json()) as PersonaResponse & { error?: string };
      if (!res.ok || !data.ok) {
        throw new Error(data.error || "Failed to save persona.");
      }
      setSavedSoul(data.soul);
      setDraft(cloneSoul(data.soul));
      setMarkdown(data.markdown || "");
      setCompiledPreview(data.compiled_preview || "");
      setTokenEstimate(data.token_estimate || 0);
      setStatusNote({ kind: "ok", text: `Saved ${data.soul.name} persona v${data.soul.version} and synced SOUL.md.` });
      await onRefreshState();
    } catch (err) {
      setStatusNote({ kind: "error", text: (err as Error).message });
    } finally {
      setSaving(false);
    }
  }

  async function handleResetPreset(presetId: string) {
    setResetting(presetId);
    setStatusNote(null);
    try {
      const res = await fetch("/api/persona/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ preset: presetId }),
      });
      const data = (await res.json()) as PersonaResponse & { error?: string };
      if (!res.ok || !data.ok) {
        throw new Error(data.error || `Failed to apply ${presetId} preset.`);
      }
      setSavedSoul(data.soul);
      setDraft(cloneSoul(data.soul));
      setMarkdown(data.markdown || "");
      setCompiledPreview(data.compiled_preview || "");
      setTokenEstimate(data.token_estimate || 0);
      setStatusNote({ kind: "ok", text: `Applied ${presetId} preset (v${data.soul.version}).` });
      await onRefreshState();
    } catch (err) {
      setStatusNote({ kind: "error", text: (err as Error).message });
    } finally {
      setResetting(null);
    }
  }

  function handleDiscard() {
    if (!savedSoul) return;
    setDraft(cloneSoul(savedSoul));
    setStatusNote(null);
  }

  function addPrinciple() {
    const val = newPrinciple.trim();
    if (!val || !draft) return;
    if (draft.core_principles.length >= 16) return;
    setDraft({ ...draft, core_principles: [...draft.core_principles, val.slice(0, 240)] });
    setNewPrinciple("");
  }

  function removePrinciple(idx: number) {
    if (!draft) return;
    setDraft({ ...draft, core_principles: draft.core_principles.filter((_, i) => i !== idx) });
  }

  function addBoundary() {
    const val = newBoundary.trim();
    if (!val || !draft) return;
    if (draft.hard_boundaries.length >= 16) return;
    setDraft({ ...draft, hard_boundaries: [...draft.hard_boundaries, val.slice(0, 240)] });
    setNewBoundary("");
  }

  function removeBoundary(idx: number) {
    if (!draft) return;
    setDraft({ ...draft, hard_boundaries: draft.hard_boundaries.filter((_, i) => i !== idx) });
  }

  const readyConnectorsCount = connectors.filter((c) => c.ready).length;
  const installedConnectorsCount = connectors.filter((c) => c.installed).length;

  const editorTabs: Array<{ id: EditorTab; label: string }> = [
    { id: "identity", label: "Identity & Voice" },
    { id: "boundaries", label: "Operating Boundaries" },
    { id: "surfaces", label: "Surface Overrides" },
    { id: "preview", label: "Live Prompt Preview" },
  ];

  const gitLabel = envSnap?.git?.is_repo
    ? `${envSnap.git.branch || "detached"} · ${envSnap.git.dirty ? `${envSnap.git.changed_files} changed` : "clean"}`
    : "no repository";

  return (
    <main
      className="flex-1 overflow-y-auto px-4 py-6 sm:px-6"
      style={{ backgroundColor: "var(--term-bg)", color: "var(--term-fg)" }}
    >
      <div className="mx-auto max-w-6xl space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b pb-4" style={{ borderColor: "var(--term-rule)" }}>
          <div className="space-y-1">
            <h1 className="font-display text-xl font-semibold tracking-tight">Persona & Environment</h1>
            <p className="font-sans text-xs" style={{ color: "var(--term-muted)" }}>
              Configure Nina&apos;s versioned soul, per-surface tone, operating boundaries, and live runtime awareness.
            </p>
          </div>
          <div className="flex items-center gap-4 font-mono text-xs tabular-nums" style={{ color: "var(--term-muted)" }}>
            <span>
              Prompt footprint:{" "}
              <strong style={{ color: "var(--term-fg)" }}>{tokenEstimate}</strong> tok
            </span>
            {savedSoul && (
              <span>
                v{savedSoul.version} · {savedSoul.preset}
              </span>
            )}
          </div>
        </div>

        {statusNote && (
          <div
            className="border px-3 py-2 font-sans text-xs"
            style={{
              backgroundColor: "var(--term-surface)",
              borderColor: statusNote.kind === "error" ? "var(--term-err)" : "var(--term-ok)",
              color: statusNote.kind === "error" ? "var(--term-err)" : "var(--term-ok)",
            }}
          >
            {statusNote.text}
          </div>
        )}

        {loading && !draft ? (
          <div className="py-12 font-mono text-xs" style={{ color: "var(--term-muted)" }}>
            Loading persona and runtime environment...
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[320px_minmax(0,1fr)]">
            {/* Left Rail */}
            <aside className="space-y-6">
              {/* Runtime Environment */}
              <section
                className="border"
                style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
              >
                <div
                  className="flex items-center justify-between border-b px-4 py-3"
                  style={{ borderColor: "var(--term-rule)" }}
                >
                  <h2 className="font-display text-sm font-semibold">Runtime Environment</h2>
                  <button
                    type="button"
                    disabled={refreshingEnv}
                    onClick={() => void handleRefreshEnv()}
                    className="font-sans text-xs hover:underline disabled:opacity-50"
                    style={{ color: "var(--term-accent)" }}
                  >
                    {refreshingEnv ? "Refreshing..." : "Refresh"}
                  </button>
                </div>
                <dl className="divide-y px-4 text-xs" style={{ borderColor: "var(--term-rule)" }}>
                  {[
                    ["Host ADE", envSnap?.ade_host || "—"],
                    ["OS / Arch", envSnap ? `${envSnap.os} (${envSnap.arch})` : "—"],
                    ["Shell", envSnap?.shell || "—"],
                    ["Sandbox", envSnap?.sandbox_mode || "—"],
                    ["Python", envSnap?.python || "—"],
                    ["Git", gitLabel],
                    ["Workspace", envSnap?.workspace_name || state?.workdir || "—"],
                    ["Runtimes", envSnap?.runtimes?.length ? envSnap.runtimes.join(", ") : "none detected"],
                    ["Connectors", `${installedConnectorsCount} installed · ${readyConnectorsCount} ready`],
                  ].map(([label, value]) => (
                    <div
                      key={label}
                      className="flex items-baseline justify-between gap-3 py-2"
                      style={{ borderColor: "var(--term-rule)" }}
                    >
                      <dt className="font-sans shrink-0" style={{ color: "var(--term-muted)" }}>
                        {label}
                      </dt>
                      <dd className="font-mono text-right break-words tabular-nums min-w-0">
                        {value}
                      </dd>
                    </div>
                  ))}
                </dl>
              </section>

              {/* Soul Presets */}
              <section
                className="border"
                style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
              >
                <div className="border-b px-4 py-3" style={{ borderColor: "var(--term-rule)" }}>
                  <h2 className="font-display text-sm font-semibold">Soul Presets</h2>
                </div>
                <div className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                  {presets.map((preset) => {
                    const active = savedSoul?.preset === preset.id;
                    const busy = resetting === preset.id;
                    return (
                      <div
                        key={preset.id}
                        className="flex items-start justify-between gap-3 px-4 py-3"
                        style={{
                          backgroundColor: active ? "var(--term-accent-soft)" : "transparent",
                          borderColor: "var(--term-rule)",
                        }}
                      >
                        <div className="space-y-0.5 min-w-0">
                          <div className="font-sans text-xs font-semibold">
                            {preset.label}
                          </div>
                          <p className="font-sans text-[11px] leading-snug" style={{ color: "var(--term-muted)" }}>
                            {preset.summary}
                          </p>
                        </div>
                        <button
                          type="button"
                          disabled={busy || saving}
                          onClick={() => void handleResetPreset(preset.id)}
                          className="shrink-0 font-sans text-xs hover:underline disabled:opacity-50"
                          style={{ color: active ? "var(--term-fg)" : "var(--term-accent)" }}
                        >
                          {busy ? "Applying..." : active ? "Reapply" : "Apply"}
                        </button>
                      </div>
                    );
                  })}
                </div>
              </section>

              {/* Connector Readiness */}
              <section
                className="border"
                style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
              >
                <div
                  className="flex items-baseline justify-between border-b px-4 py-3"
                  style={{ borderColor: "var(--term-rule)" }}
                >
                  <h2 className="font-display text-sm font-semibold">Connectors</h2>
                  <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                    {readyConnectorsCount}/{connectors.length}
                  </span>
                </div>
                {connectors.length === 0 ? (
                  <p className="px-4 py-3 font-sans text-xs" style={{ color: "var(--term-muted)" }}>
                    No connector presets discovered.
                  </p>
                ) : (
                  <ul className="divide-y" style={{ borderColor: "var(--term-rule)" }}>
                    {connectors.map((conn) => {
                      const envText = !conn.env_hint
                        ? "no key needed"
                        : conn.env_ready
                          ? "env ready"
                          : "env missing";
                      const binText = conn.command_available
                        ? conn.transport === "http"
                          ? "http"
                          : "binary ready"
                        : "binary missing";
                      return (
                        <li
                          key={conn.name}
                          className="px-4 py-2.5 space-y-0.5"
                          style={{ borderColor: "var(--term-rule)" }}
                        >
                          <div className="flex items-baseline justify-between gap-2">
                            <span className="font-mono text-xs font-medium">{conn.name}</span>
                            <span
                              className="font-sans text-[11px]"
                              style={{
                                color: conn.ready
                                  ? "var(--term-ok)"
                                  : conn.installed
                                    ? "var(--term-warn)"
                                    : "var(--term-muted)",
                              }}
                            >
                              {conn.ready ? "ready" : conn.installed ? "installed" : "available"}
                            </span>
                          </div>
                          <div className="font-sans text-[11px]" style={{ color: "var(--term-muted)" }}>
                            {conn.transport === "http" ? "HTTP" : "MCP stdio"} · {envText} · {binText}
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </section>
            </aside>

            {/* Right Editor */}
            {draft && (
              <section
                className="flex flex-col border"
                style={{ backgroundColor: "var(--term-surface)", borderColor: "var(--term-rule)" }}
              >
                {/* Segmented Tabs + Actions */}
                <div
                  className="flex flex-wrap items-center justify-between gap-4 border-b px-4 pt-3"
                  style={{ borderColor: "var(--term-rule)" }}
                >
                  <nav className="flex items-center gap-5 overflow-x-auto" aria-label="Persona editor sections">
                    {editorTabs.map((tab) => {
                      const active = editorTab === tab.id;
                      return (
                        <button
                          key={tab.id}
                          type="button"
                          onClick={() => {
                            setEditorTab(tab.id);
                            if (tab.id === "preview") {
                              void refreshPreview(previewSurface);
                            }
                          }}
                          className="border-b-2 pb-3 font-sans text-xs font-medium whitespace-nowrap shrink-0 transition-colors"
                          style={{
                            borderColor: active ? "var(--term-accent)" : "transparent",
                            color: active ? "var(--term-fg)" : "var(--term-muted)",
                          }}
                        >
                          {tab.label}
                        </button>
                      );
                    })}
                  </nav>

                  <div className="flex items-center gap-2 pb-2.5 shrink-0">
                    {isDirty && (
                      <button
                        type="button"
                        onClick={handleDiscard}
                        className="border px-2.5 py-1 font-sans text-xs whitespace-nowrap"
                        style={{
                          borderColor: "var(--term-rule)",
                          color: "var(--term-muted)",
                        }}
                      >
                        Discard
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={saving || !isDirty}
                      onClick={() => void handleSave()}
                      className="border px-3 py-1 font-sans text-xs font-medium whitespace-nowrap disabled:opacity-45"
                      style={{
                        backgroundColor: "var(--term-accent)",
                        borderColor: "var(--term-accent)",
                        color: "var(--term-bg)",
                      }}
                    >
                      {saving ? "Saving..." : "Save Persona"}
                    </button>
                  </div>
                </div>

                <div className="flex-1 p-5 space-y-5">
                  {editorTab === "identity" && (
                    <div className="space-y-5">
                      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                        <label className="block space-y-1.5">
                          <span className="font-sans text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                            Name
                          </span>
                          <input
                            type="text"
                            maxLength={40}
                            value={draft.name}
                            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                            className="w-full border px-3 py-2 font-sans text-sm focus:outline-none"
                            style={{
                              backgroundColor: "var(--term-bg)",
                              borderColor: "var(--term-rule)",
                              color: "var(--term-fg)",
                            }}
                          />
                        </label>

                        <label className="block space-y-1.5">
                          <span className="font-sans text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                            Voice Tone
                          </span>
                          <select
                            value={draft.voice_tone}
                            onChange={(e) => setDraft({ ...draft, voice_tone: e.target.value })}
                            className="w-full border px-3 py-2 font-sans text-sm focus:outline-none"
                            style={{
                              backgroundColor: "var(--term-bg)",
                              borderColor: "var(--term-rule)",
                              color: "var(--term-fg)",
                            }}
                          >
                            {TONE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </label>
                      </div>

                      <label className="block space-y-1.5">
                        <span className="font-sans text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                          Tagline
                        </span>
                        <input
                          type="text"
                          maxLength={160}
                          value={draft.tagline}
                          onChange={(e) => setDraft({ ...draft, tagline: e.target.value })}
                          className="w-full border px-3 py-2 font-sans text-sm focus:outline-none"
                          style={{
                            backgroundColor: "var(--term-bg)",
                            borderColor: "var(--term-rule)",
                            color: "var(--term-fg)",
                          }}
                        />
                      </label>

                      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                        <label className="block space-y-1.5">
                          <span className="font-sans text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                            Candor Level
                          </span>
                          <select
                            value={draft.candor_level}
                            onChange={(e) => setDraft({ ...draft, candor_level: e.target.value })}
                            className="w-full border px-3 py-2 font-sans text-sm focus:outline-none"
                            style={{
                              backgroundColor: "var(--term-bg)",
                              borderColor: "var(--term-rule)",
                              color: "var(--term-fg)",
                            }}
                          >
                            {CANDOR_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </label>

                        <label className="block space-y-1.5">
                          <span className="font-sans text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                            Proactivity Stance
                          </span>
                          <select
                            value={draft.proactivity_stance}
                            onChange={(e) => setDraft({ ...draft, proactivity_stance: e.target.value })}
                            className="w-full border px-3 py-2 font-sans text-sm focus:outline-none"
                            style={{
                              backgroundColor: "var(--term-bg)",
                              borderColor: "var(--term-rule)",
                              color: "var(--term-fg)",
                            }}
                          >
                            {PROACTIVITY_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </label>
                      </div>

                      <label className="block space-y-1.5">
                        <div className="flex items-baseline justify-between">
                          <span className="font-sans text-xs font-medium" style={{ color: "var(--term-muted)" }}>
                            Custom Owner Instructions
                          </span>
                          <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                            {draft.custom_instructions.length}/1200
                          </span>
                        </div>
                        <textarea
                          rows={5}
                          maxLength={1200}
                          value={draft.custom_instructions}
                          onChange={(e) => setDraft({ ...draft, custom_instructions: e.target.value })}
                          placeholder="Add persistent style preferences, team conventions, or domain guidance..."
                          className="w-full border px-3 py-2 font-sans text-sm leading-relaxed focus:outline-none"
                          style={{
                            backgroundColor: "var(--term-bg)",
                            borderColor: "var(--term-rule)",
                            color: "var(--term-fg)",
                          }}
                        />
                      </label>
                    </div>
                  )}

                  {editorTab === "boundaries" && (
                    <div className="space-y-6">
                      {/* Core Principles */}
                      <div className="space-y-3">
                        <div className="flex items-baseline justify-between">
                          <h3 className="font-display text-sm font-semibold">Core Principles</h3>
                          <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                            {draft.core_principles.length}/16
                          </span>
                        </div>
                        <ul className="divide-y border" style={{ borderColor: "var(--term-rule)" }}>
                          {draft.core_principles.map((item, idx) => (
                            <li
                              key={`${idx}-${item.slice(0, 12)}`}
                              className="flex items-start justify-between gap-3 px-3 py-2 text-xs"
                              style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)" }}
                            >
                              <span className="font-sans leading-relaxed">{item}</span>
                              <button
                                type="button"
                                onClick={() => removePrinciple(idx)}
                                className="shrink-0 font-sans text-xs hover:underline"
                                style={{ color: "var(--term-muted)" }}
                              >
                                Remove
                              </button>
                            </li>
                          ))}
                          {draft.core_principles.length === 0 && (
                            <li className="px-3 py-2 font-sans text-xs" style={{ color: "var(--term-muted)" }}>
                              No principles configured.
                            </li>
                          )}
                        </ul>
                        <div className="flex gap-2">
                          <input
                            type="text"
                            maxLength={240}
                            value={newPrinciple}
                            onChange={(e) => setNewPrinciple(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") {
                                e.preventDefault();
                                addPrinciple();
                              }
                            }}
                            placeholder="Add a core engineering principle..."
                            className="flex-1 border px-3 py-1.5 font-sans text-xs focus:outline-none"
                            style={{
                              backgroundColor: "var(--term-bg)",
                              borderColor: "var(--term-rule)",
                              color: "var(--term-fg)",
                            }}
                          />
                          <button
                            type="button"
                            onClick={addPrinciple}
                            className="border px-3 py-1.5 font-sans text-xs font-medium whitespace-nowrap"
                            style={{
                              borderColor: "var(--term-rule)",
                              color: "var(--term-fg)",
                            }}
                          >
                            Add
                          </button>
                        </div>
                      </div>

                      {/* Hard Boundaries */}
                      <div className="space-y-3">
                        <div className="flex items-baseline justify-between">
                          <h3 className="font-display text-sm font-semibold">Hard Boundaries</h3>
                          <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                            {draft.hard_boundaries.length}/16
                          </span>
                        </div>
                        <ul className="divide-y border" style={{ borderColor: "var(--term-rule)" }}>
                          {draft.hard_boundaries.map((item, idx) => (
                            <li
                              key={`${idx}-${item.slice(0, 12)}`}
                              className="flex items-start justify-between gap-3 px-3 py-2 text-xs"
                              style={{ backgroundColor: "var(--term-bg)", borderColor: "var(--term-rule)" }}
                            >
                              <span className="font-sans leading-relaxed">{item}</span>
                              <button
                                type="button"
                                onClick={() => removeBoundary(idx)}
                                className="shrink-0 font-sans text-xs hover:underline"
                                style={{ color: "var(--term-muted)" }}
                              >
                                Remove
                              </button>
                            </li>
                          ))}
                          {draft.hard_boundaries.length === 0 && (
                            <li className="px-3 py-2 font-sans text-xs" style={{ color: "var(--term-muted)" }}>
                              No hard boundaries configured.
                            </li>
                          )}
                        </ul>
                        <div className="flex gap-2">
                          <input
                            type="text"
                            maxLength={240}
                            value={newBoundary}
                            onChange={(e) => setNewBoundary(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") {
                                e.preventDefault();
                                addBoundary();
                              }
                            }}
                            placeholder="Add a hard safety or scope boundary..."
                            className="flex-1 border px-3 py-1.5 font-sans text-xs focus:outline-none"
                            style={{
                              backgroundColor: "var(--term-bg)",
                              borderColor: "var(--term-rule)",
                              color: "var(--term-fg)",
                            }}
                          />
                          <button
                            type="button"
                            onClick={addBoundary}
                            className="border px-3 py-1.5 font-sans text-xs font-medium whitespace-nowrap"
                            style={{
                              borderColor: "var(--term-rule)",
                              color: "var(--term-fg)",
                            }}
                          >
                            Add
                          </button>
                        </div>
                      </div>
                    </div>
                  )}

                  {editorTab === "surfaces" && (
                    <div className="space-y-4">
                      <p className="font-sans text-xs" style={{ color: "var(--term-muted)" }}>
                        Tailor formatting and brevity per conversation channel. These instructions are compiled into the active turn prompt automatically.
                      </p>
                      {surfaces.map((surf) => {
                        const value = draft.surface_overrides[surf] || "";
                        return (
                          <label key={surf} className="block space-y-1.5">
                            <div className="flex items-baseline justify-between">
                              <span className="font-sans text-xs font-semibold">{SURFACE_LABELS[surf]}</span>
                              <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                                {value.length}/280
                              </span>
                            </div>
                            <textarea
                              rows={2}
                              maxLength={280}
                              value={value}
                              onChange={(e) =>
                                setDraft({
                                  ...draft,
                                  surface_overrides: {
                                    ...draft.surface_overrides,
                                    [surf]: e.target.value,
                                  },
                                })
                              }
                              className="w-full border px-3 py-2 font-sans text-xs leading-relaxed focus:outline-none"
                              style={{
                                backgroundColor: "var(--term-bg)",
                                borderColor: "var(--term-rule)",
                                color: "var(--term-fg)",
                              }}
                            />
                          </label>
                        );
                      })}
                    </div>
                  )}

                  {editorTab === "preview" && (
                    <div className="space-y-5">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex items-center gap-4">
                          {surfaces.map((surf) => {
                            const active = previewSurface === surf;
                            return (
                              <button
                                key={surf}
                                type="button"
                                onClick={() => {
                                  setPreviewSurface(surf);
                                  void refreshPreview(surf);
                                }}
                                className="border-b-2 pb-1 font-sans text-xs font-medium transition-colors"
                                style={{
                                  borderColor: active ? "var(--term-accent)" : "transparent",
                                  color: active ? "var(--term-fg)" : "var(--term-muted)",
                                }}
                              >
                                {SURFACE_LABELS[surf]}
                              </button>
                            );
                          })}
                        </div>
                        <button
                          type="button"
                          disabled={refreshingPreview}
                          onClick={() => void refreshPreview(previewSurface)}
                          className="font-sans text-xs hover:underline disabled:opacity-50"
                          style={{ color: "var(--term-accent)" }}
                        >
                          {refreshingPreview ? "Refreshing..." : "Refresh Preview"}
                        </button>
                      </div>

                      {isDirty && (
                        <p className="font-sans text-[11px]" style={{ color: "var(--term-warn)" }}>
                          Preview shows the last saved persona. Save changes to update the compiled prompt.
                        </p>
                      )}

                      <div className="space-y-2">
                        <div className="flex items-baseline justify-between">
                          <h3 className="font-sans text-xs font-semibold">Compiled System Block ({SURFACE_LABELS[previewSurface]})</h3>
                          <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                            ~{tokenEstimate} tokens
                          </span>
                        </div>
                        <pre
                          className="overflow-x-auto whitespace-pre-wrap break-words border p-3 font-mono text-xs leading-relaxed"
                          style={{
                            backgroundColor: "var(--term-bg)",
                            borderColor: "var(--term-rule)",
                            color: "var(--term-fg)",
                          }}
                        >
                          {compiledPreview || "No compiled preview available."}
                        </pre>
                      </div>

                      <div className="space-y-2">
                        <h3 className="font-sans text-xs font-semibold">SOUL.md Mirror</h3>
                        <pre
                          className="max-h-72 overflow-auto whitespace-pre-wrap break-words border p-3 font-mono text-xs leading-relaxed"
                          style={{
                            backgroundColor: "var(--term-bg)",
                            borderColor: "var(--term-rule)",
                            color: "var(--term-muted)",
                          }}
                        >
                          {markdown || "No SOUL.md content generated yet."}
                        </pre>
                      </div>
                    </div>
                  )}
                </div>

                <div
                  className="flex flex-wrap items-center justify-between gap-3 border-t px-5 py-3"
                  style={{ borderColor: "var(--term-rule)" }}
                >
                  <button
                    type="button"
                    disabled={saving || resetting !== null}
                    onClick={() => void handleResetPreset("jarvis")}
                    className="font-sans text-xs hover:underline disabled:opacity-50"
                    style={{ color: "var(--term-muted)" }}
                  >
                    Reset to Jarvis Default
                  </button>
                  <span className="font-mono text-[11px] tabular-nums" style={{ color: "var(--term-muted)" }}>
                    {isDirty ? "Unsaved changes" : "Synced to soul.json & SOUL.md"}
                  </span>
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </main>
  );
}
