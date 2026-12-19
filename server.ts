import express from "express";
import { execFile, spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { createServer as createViteServer } from "vite";

const execFileAsync = promisify(execFile);

const PORT = 3000;
const ROOT_DIR = process.cwd();
const NINA_PKG_DIR = path.resolve(ROOT_DIR, "nina_pkg");
const ALLOWED_PROVIDERS = new Set(["", "nim", "gemini", "openrouter", "litellm", "anthropic", "openai_compatible"]);
const ALLOWED_APPROVALS = new Set(["", "auto", "prompt", "plan"]);
const SAFE_ID_RE = /^[a-zA-Z0-9_.:-]{1,64}$/;
const SAFE_MODEL_RE = /^[a-zA-Z0-9_./:-]{1,128}$/;
const INT_ID_RE = /^\d{1,12}$/;

function resolveBackupsDir(): string {
  const ninaHome = process.env.NINA_HOME
    ? path.resolve(process.env.NINA_HOME)
    : path.join(os.homedir(), ".nina");
  return path.resolve(ninaHome, "backups");
}

function redactSecrets(text: string): string {
  const keys = [
    "NVIDIA_API_KEY",
    "NIM_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "LITELLM_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "GITHUB_TOKEN",
  ];
  let out = text;
  for (const k of keys) {
    const val = process.env[k];
    if (val && val.length > 4 && out.includes(val)) {
      out = out.split(val).join(`${val.slice(0, 4)}****`);
    }
  }
  return out;
}

async function runBridge(args: string[], timeoutMs = 120_000): Promise<unknown> {
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    PYTHONPATH: process.env.PYTHONPATH
      ? `${NINA_PKG_DIR}${path.delimiter}${process.env.PYTHONPATH}`
      : NINA_PKG_DIR,
    NINA_WORKDIR: process.env.NINA_WORKDIR || ROOT_DIR,
  };

  try {
    const { stdout } = await execFileAsync("python3", ["-m", "nina.bridge", ...args], {
      cwd: ROOT_DIR,
      env,
      timeout: timeoutMs,
      maxBuffer: 4 * 1024 * 1024,
    });
    const trimmed = stdout.trim();
    if (!trimmed) {
      throw new Error("Empty response from Nina Python bridge.");
    }
    return JSON.parse(trimmed);
  } catch (err: unknown) {
    const e = err as { stdout?: string; stderr?: string; message?: string };
    const stdout = (e.stdout || "").trim();
    if (stdout.startsWith("{")) {
      let parsed: unknown = null;
      try {
        parsed = JSON.parse(stdout);
      } catch {
        parsed = null;
      }
      if (parsed && typeof parsed === "object" && "error" in parsed && !("ok" in parsed)) {
        throw new Error(redactSecrets(String((parsed as { error: unknown }).error)));
      }
      if (parsed !== null) {
        return parsed;
      }
    }
    const detail = redactSecrets((e.stderr || e.message || "Bridge command failed").trim());
    throw new Error(detail);
  }
}

async function startServer() {
  const app = express();
  const captureRaw = (req: express.Request, _res: express.Response, buf: Buffer) => {
    (req as express.Request & { rawBody?: string }).rawBody = buf.toString("utf8");
  };
  app.use(express.json({ limit: "256kb", verify: captureRaw }));
  app.use(express.urlencoded({ extended: false, limit: "256kb", verify: captureRaw }));
  app.use((err: unknown, _req: express.Request, res: express.Response, next: express.NextFunction) => {
    if (err instanceof SyntaxError && "body" in err) {
      res.status(400).json({ error: "Invalid JSON request body." });
      return;
    }
    next(err);
  });

  app.get("/api/health", (_req, res) => {
    res.json({ ok: true, workdir: process.env.NINA_WORKDIR || ROOT_DIR });
  });

  app.get("/api/state", async (_req, res) => {
    try {
      const data = await runBridge(["state"], 20_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.get("/api/vault", async (_req, res) => {
    try {
      const data = await runBridge(["vault-details"], 20_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.get("/api/telegram/status", async (_req, res) => {
    try {
      const data = await runBridge(["telegram-status"], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.get("/api/sessions/:sessionId/messages", async (req, res) => {
    const sessionId = String(req.params.sessionId || "").trim();
    if (!SAFE_ID_RE.test(sessionId)) {
      res.status(400).json({ error: "Invalid session identifier." });
      return;
    }
    try {
      const data = await runBridge(["session-messages", "--session", sessionId, "--limit", "40"], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/sessions/:sessionId/clear", async (req, res) => {
    const sessionId = String(req.params.sessionId || "").trim();
    if (!SAFE_ID_RE.test(sessionId)) {
      res.status(400).json({ error: "Invalid session identifier." });
      return;
    }
    try {
      const data = await runBridge(["clear-session", "--session", sessionId], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/doctor", async (req, res) => {
    const provider = typeof req.body?.provider === "string" ? req.body.provider.trim() : "";
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }
    try {
      const args = provider ? ["doctor", "--provider", provider] : ["doctor"];
      const data = await runBridge(args, 60_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/test", async (req, res) => {
    const provider = typeof req.body?.provider === "string" ? req.body.provider.trim() : "";
    const live = Boolean(req.body?.live);
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }
    try {
      const args = ["test"];
      if (live) args.push("--live");
      if (provider) args.push("--provider", provider);
      const data = await runBridge(args, 120_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/pulse", async (_req, res) => {
    try {
      const data = await runBridge(["pulse", "--force"], 60_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/proposals/:id/resolve", async (req, res) => {
    const id = String(req.params.id || "").trim();
    const decision = String(req.body?.decision || "").trim();
    if (!SAFE_ID_RE.test(id)) {
      res.status(400).json({ error: "Invalid proposal identifier." });
      return;
    }
    if (decision !== "approved" && decision !== "rejected") {
      res.status(400).json({ error: "Decision must be approved or rejected." });
      return;
    }
    try {
      const data = await runBridge(["resolve-proposal", "--id", id, "--decision", decision], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/watchers/:id/toggle", async (req, res) => {
    const id = String(req.params.id || "").trim();
    if (!SAFE_ID_RE.test(id)) {
      res.status(400).json({ error: "Invalid watcher identifier." });
      return;
    }
    try {
      const data = await runBridge(["toggle-watcher", "--id", id], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/backup", async (_req, res) => {
    try {
      const data = await runBridge(["backup"], 20_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/restore", async (req, res) => {
    const rawSnapshot = typeof req.body?.snapshot === "string" ? req.body.snapshot.trim() : "";
    if (!rawSnapshot) {
      res.status(400).json({ error: "Snapshot filename or path is required." });
      return;
    }
    const backupsDir = resolveBackupsDir();
    const candidate = path.isAbsolute(rawSnapshot)
      ? path.resolve(rawSnapshot)
      : path.resolve(backupsDir, path.basename(rawSnapshot));
    if (!candidate.startsWith(backupsDir + path.sep) || !candidate.endsWith(".json")) {
      res.status(400).json({ error: "Snapshot path must reference a .json backup inside Nina's backups directory." });
      return;
    }
    try {
      const data = await runBridge(["restore", "--snapshot", candidate], 20_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/providers/cooldowns/clear", async (_req, res) => {
    try {
      const data = await runBridge(["clear-cooldowns"], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.get("/api/backlog", async (_req, res) => {
    try {
      const data = await runBridge(["backlog"], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/backlog/:id", async (req, res) => {
    const id = String(req.params.id || "").trim();
    const status = typeof req.body?.status === "string" ? req.body.status.trim() : "";
    const evidence = typeof req.body?.evidence === "string" ? req.body.evidence.trim().slice(0, 400) : "";
    if (!SAFE_ID_RE.test(id)) {
      res.status(400).json({ error: "Invalid backlog ticket identifier." });
      return;
    }
    if (!["queued", "in_progress", "done", "blocked"].includes(status)) {
      res.status(400).json({ error: "Status must be queued, in_progress, done, or blocked." });
      return;
    }
    try {
      const args = ["backlog-update", "--id", id, "--status", status];
      if (evidence) args.push("--evidence", evidence);
      const data = await runBridge(args, 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/digest/parse", async (req, res) => {
    const text = typeof req.body?.text === "string" ? req.body.text.trim() : "";
    const title = typeof req.body?.title === "string" && req.body.title.trim()
      ? req.body.title.trim().slice(0, 140)
      : "Daily Digest";
    const noLlm = Boolean(req.body?.no_llm);
    if (!text || text.length > 40000) {
      res.status(400).json({ error: "Digest text must be between 1 and 40000 characters." });
      return;
    }
    try {
      const args = ["digest-parse", "--text", text, "--title", title];
      if (noLlm) args.push("--no-llm");
      const data = await runBridge(args, 60_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/digest/run", async (req, res) => {
    const id = typeof req.body?.id === "string" ? req.body.id.trim() : "";
    const provider = typeof req.body?.provider === "string" ? req.body.provider.trim() : "";
    const runAll = Boolean(req.body?.all);
    const rawMax = Number(req.body?.max_tickets ?? 5);
    const maxTickets = Number.isFinite(rawMax) ? Math.max(1, Math.min(20, Math.round(rawMax))) : 5;
    if (id && !SAFE_ID_RE.test(id)) {
      res.status(400).json({ error: "Invalid ticket identifier." });
      return;
    }
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }
    try {
      const args = ["digest-run"];
      if (runAll) {
        args.push("--all", "--max-tickets", String(maxTickets));
      } else if (id) {
        args.push("--id", id);
      }
      if (provider) args.push("--provider", provider);
      const data = await runBridge(args, runAll ? 240_000 : 120_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.get("/api/kb/search", async (req, res) => {
    const q = typeof req.query?.q === "string" ? req.query.q.trim() : "";
    const rawLimit = Number(req.query?.limit ?? 8);
    const limit = Number.isFinite(rawLimit) ? Math.max(1, Math.min(20, Math.round(rawLimit))) : 8;
    try {
      const data = await runBridge(["kb-search", "--query", q, "--limit", String(limit)], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/kb/reindex", async (_req, res) => {
    try {
      const data = await runBridge(["kb-reindex"], 60_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.get("/api/models", async (req, res) => {
    const provider = typeof req.query?.provider === "string" ? req.query.provider.trim() : "";
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }
    try {
      const args = provider ? ["models", "--provider", provider] : ["models"];
      const data = await runBridge(args, 20_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: redactSecrets((err as Error).message) });
    }
  });

  app.get("/api/models/catalog", async (_req, res) => {
    try {
      const data = await runBridge(["models-catalog"], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: redactSecrets((err as Error).message) });
    }
  });

  app.get("/api/goals", async (_req, res) => {
    try {
      const data = await runBridge(["goals-list"], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: redactSecrets((err as Error).message) });
    }
  });

  app.post("/api/goals/add", async (req, res) => {
    const title = typeof req.body?.title === "string" ? req.body.title.trim() : "";
    const acceptance = typeof req.body?.acceptance === "string" ? req.body.acceptance.trim() : "";
    const provenance = typeof req.body?.provenance === "string" && req.body.provenance.trim()
      ? req.body.provenance.trim().slice(0, 120)
      : "web";
    const rawPriority = Number(req.body?.priority ?? 0);
    const priority = Number.isFinite(rawPriority) ? Math.max(-10, Math.min(100, Math.round(rawPriority))) : 0;
    if (!title || title.length > 200) {
      res.status(400).json({ error: "Goal title must be between 1 and 200 characters." });
      return;
    }
    if (!acceptance || acceptance.length > 500) {
      res.status(400).json({ error: "Goal acceptance criteria must be between 1 and 500 characters." });
      return;
    }
    try {
      const data = await runBridge(
        ["goal-add", "--title", title, "--acceptance", acceptance, "--provenance", provenance, "--priority", String(priority)],
        15_000,
      );
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: redactSecrets((err as Error).message) });
    }
  });

  app.post("/api/goals/:id/approve", async (req, res) => {
    const id = String(req.params.id || "").trim();
    const yesOutbound = Boolean(req.body?.yes_outbound);
    if (!INT_ID_RE.test(id)) {
      res.status(400).json({ error: "Invalid goal identifier." });
      return;
    }
    try {
      const args = ["goal-approve", "--id", id];
      if (yesOutbound) args.push("--yes-outbound");
      const data = await runBridge(args, 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: redactSecrets((err as Error).message) });
    }
  });

  app.post("/api/goals/:id/reject", async (req, res) => {
    const id = String(req.params.id || "").trim();
    const reason = typeof req.body?.reason === "string" ? req.body.reason.trim() : "";
    if (!INT_ID_RE.test(id)) {
      res.status(400).json({ error: "Invalid goal identifier." });
      return;
    }
    if (!reason || reason.length > 300) {
      res.status(400).json({ error: "Rejection reason must be between 1 and 300 characters." });
      return;
    }
    try {
      const data = await runBridge(["goal-reject", "--id", id, "--reason", reason], 15_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: redactSecrets((err as Error).message) });
    }
  });

  app.post("/api/goals/idle-once", async (req, res) => {
    const provider = typeof req.body?.provider === "string" ? req.body.provider.trim() : "";
    const rawTokens = Number(req.body?.daily_tokens ?? 300_000);
    const dailyTokens = Number.isFinite(rawTokens) ? Math.max(1000, Math.min(2_000_000, Math.round(rawTokens))) : 300_000;
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }
    try {
      const args = ["idle-once", "--daily-tokens", String(dailyTokens)];
      if (provider) args.push("--provider", provider);
      const data = await runBridge(args, 120_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: redactSecrets((err as Error).message) });
    }
  });

  app.post("/api/slash", async (req, res) => {
    const command = typeof req.body?.command === "string" ? req.body.command.trim() : "";
    const provider = typeof req.body?.provider === "string" ? req.body.provider.trim() : "";
    const session = typeof req.body?.session === "string" ? req.body.session.trim() : "studio_main";
    if (!command.startsWith("/") || command.length > 2000) {
      res.status(400).json({ error: "Slash command must start with '/' and be under 2000 characters." });
      return;
    }
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }
    if (!SAFE_ID_RE.test(session)) {
      res.status(400).json({ error: "Invalid session identifier." });
      return;
    }
    try {
      const args = ["slash", "--command", command, "--surface", "terminal", "--session", session];
      if (provider) args.push("--provider", provider);
      const data = await runBridge(args, 60_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/webhook/:channel", async (req, res) => {
    const channel = String(req.params.channel || "").trim().toLowerCase();
    const allowedChannels = new Set(["telegram", "viber", "whatsapp", "sms", "web", "webhook", "slack", "discord"]);
    if (!allowedChannels.has(channel)) {
      res.status(400).json({ error: "Unsupported channel surface." });
      return;
    }

    const body = (req.body && typeof req.body === "object" ? req.body : {}) as Record<string, unknown>;
    const rawBody =
      (req as express.Request & { rawBody?: string }).rawBody ?? JSON.stringify(body);
    if (rawBody.length > 64_000) {
      res.status(400).json({ error: "Webhook payload exceeds size limit." });
      return;
    }
    const provider = typeof body.provider === "string" ? body.provider.trim() : "";
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }

    const safeHeaders: Record<string, string> = {};
    for (const [k, v] of Object.entries(req.headers)) {
      if (typeof v === "string") safeHeaders[k] = v;
    }
    const requestUrl = `${req.protocol}://${req.get("host") || ""}${req.originalUrl}`;
    const sendReply = Boolean(body.send_reply) || req.query?.send_reply === "1";

    try {
      const args = [
        "webhook",
        "--channel",
        channel,
        "--raw-body",
        rawBody || JSON.stringify(body),
        "--headers-json",
        JSON.stringify(safeHeaders),
        "--request-url",
        requestUrl,
      ];
      if (provider) args.push("--provider", provider);
      if (sendReply) args.push("--send-reply");
      const data = (await runBridge(args, 120_000)) as Record<string, unknown>;
      if (data && data.status_code === 401) {
        res.status(401).json(data);
        return;
      }
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
  });

  app.post("/api/turn", async (req, res) => {
    const prompt = typeof req.body?.prompt === "string" ? req.body.prompt.trim() : "";
    const provider = typeof req.body?.provider === "string" ? req.body.provider.trim() : "";
    const model = typeof req.body?.model === "string" ? req.body.model.trim() : "";
    const approve = typeof req.body?.approve === "string" ? req.body.approve.trim() : "";
    const session = typeof req.body?.session === "string" ? req.body.session.trim() : "studio_main";
    if (!prompt || prompt.length > 8000) {
      res.status(400).json({ error: "Prompt must be between 1 and 8000 characters." });
      return;
    }
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }
    if (model && !SAFE_MODEL_RE.test(model)) {
      res.status(400).json({ error: "Invalid model identifier." });
      return;
    }
    if (!ALLOWED_APPROVALS.has(approve)) {
      res.status(400).json({ error: "Unsupported approval mode." });
      return;
    }
    if (!SAFE_ID_RE.test(session)) {
      res.status(400).json({ error: "Invalid session identifier." });
      return;
    }
    try {
      const args = ["turn", "--prompt", prompt, "--surface", "terminal", "--session", session];
      if (provider) args.push("--provider", provider);
      if (model) args.push("--model", model);
      if (approve) args.push("--approve", approve);
      const data = await runBridge(args, 120_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: redactSecrets((err as Error).message) });
    }
  });

  app.post("/api/turn/stream", (req, res) => {
    const prompt = typeof req.body?.prompt === "string" ? req.body.prompt.trim() : "";
    const provider = typeof req.body?.provider === "string" ? req.body.provider.trim() : "";
    const model = typeof req.body?.model === "string" ? req.body.model.trim() : "";
    const approve = typeof req.body?.approve === "string" ? req.body.approve.trim() : "";
    const session = typeof req.body?.session === "string" ? req.body.session.trim() : "studio_main";
    if (!prompt || prompt.length > 8000) {
      res.status(400).json({ error: "Prompt must be between 1 and 8000 characters." });
      return;
    }
    if (!ALLOWED_PROVIDERS.has(provider)) {
      res.status(400).json({ error: "Unsupported provider selection." });
      return;
    }
    if (model && !SAFE_MODEL_RE.test(model)) {
      res.status(400).json({ error: "Invalid model identifier." });
      return;
    }
    if (!ALLOWED_APPROVALS.has(approve)) {
      res.status(400).json({ error: "Unsupported approval mode." });
      return;
    }
    if (!SAFE_ID_RE.test(session)) {
      res.status(400).json({ error: "Invalid session identifier." });
      return;
    }

    res.setHeader("Content-Type", "text/event-stream; charset=utf-8");
    res.setHeader("Cache-Control", "no-cache, no-transform");
    res.setHeader("Connection", "keep-alive");
    res.flushHeaders?.();

    const env: NodeJS.ProcessEnv = {
      ...process.env,
      PYTHONUNBUFFERED: "1",
      PYTHONPATH: process.env.PYTHONPATH
        ? `${NINA_PKG_DIR}${path.delimiter}${process.env.PYTHONPATH}`
        : NINA_PKG_DIR,
      NINA_WORKDIR: process.env.NINA_WORKDIR || ROOT_DIR,
    };

    const args = ["-u", "-m", "nina.bridge", "turn", "--prompt", prompt, "--surface", "terminal", "--session", session, "--stream"];
    if (provider) args.push("--provider", provider);
    if (model) args.push("--model", model);
    if (approve) args.push("--approve", approve);

    const child = spawn("python3", args, {
      cwd: ROOT_DIR,
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });

    let stdoutBuf = "";
    let stderrBuf = "";
    let sentTerminalEvent = false;
    let closed = false;

    const sendEvent = (payload: unknown) => {
      if (closed || res.writableEnded) return;
      res.write(`data: ${JSON.stringify(payload)}\n\n`);
    };

    const timeout = setTimeout(() => {
      if (!closed) {
        child.kill("SIGTERM");
        if (!sentTerminalEvent) {
          sentTerminalEvent = true;
          sendEvent({ type: "error", error: "Turn timed out after 180s." });
        }
        closed = true;
        if (!res.writableEnded) res.end();
      }
    }, 180_000);

    child.stdout.on("data", (chunk: Buffer) => {
      stdoutBuf += chunk.toString("utf8");
      let nl = stdoutBuf.indexOf("\n");
      while (nl !== -1) {
        const line = stdoutBuf.slice(0, nl).trim();
        stdoutBuf = stdoutBuf.slice(nl + 1);
        if (line.startsWith("{")) {
          try {
            const parsed = JSON.parse(line) as { type?: string };
            if (parsed.type === "result" || parsed.type === "error") {
              sentTerminalEvent = true;
            }
            sendEvent(parsed);
          } catch {
            // ignore non-JSON debug lines
          }
        }
        nl = stdoutBuf.indexOf("\n");
      }
    });

    child.stderr.on("data", (chunk: Buffer) => {
      if (stderrBuf.length < 8192) {
        stderrBuf += chunk.toString("utf8");
      }
    });

    child.on("error", (err) => {
      clearTimeout(timeout);
      if (!sentTerminalEvent) {
        sentTerminalEvent = true;
        sendEvent({ type: "error", error: redactSecrets(err.message) });
      }
      closed = true;
      if (!res.writableEnded) res.end();
    });

    child.on("close", (code) => {
      clearTimeout(timeout);
      const trailing = stdoutBuf.trim();
      if (trailing.startsWith("{")) {
        try {
          const parsed = JSON.parse(trailing) as { type?: string };
          if (parsed.type === "result" || parsed.type === "error") {
            sentTerminalEvent = true;
          }
          sendEvent(parsed);
        } catch {
          // ignore
        }
      }
      if (!sentTerminalEvent) {
        sentTerminalEvent = true;
        const detail = redactSecrets(stderrBuf.trim() || `Nina turn exited with code ${code ?? "unknown"}.`);
        sendEvent({ type: "error", error: detail });
      }
      closed = true;
      if (!res.writableEnded) res.end();
    });

    res.on("close", () => {
      clearTimeout(timeout);
      if (!res.writableEnded && !closed) {
        closed = true;
        child.kill("SIGTERM");
      }
    });
  });

  if (process.env.NODE_ENV === "production") {
    const distDir = path.resolve(ROOT_DIR, "dist");
    app.use(express.static(distDir));
    app.get("/{*path}", (_req, res) => {
      const indexHtml = path.join(distDir, "index.html");
      if (fs.existsSync(indexHtml)) {
        res.sendFile(indexHtml);
      } else {
        res.status(404).send("Build output not found.");
      }
    });
  } else {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: "spa",
    });
    app.use(vite.middlewares);
  }

  app.listen(PORT, "0.0.0.0", () => {
    console.log(`Nina Workspace Server listening on http://0.0.0.0:${PORT}`);
  });
}

startServer().catch((err) => {
  console.error("Failed to start Nina server:", err);
  process.exit(1);
});
