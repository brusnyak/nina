import express from "express";
import { execFile } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import { createServer as createViteServer } from "vite";

const execFileAsync = promisify(execFile);

const PORT = 3000;
const ROOT_DIR = process.cwd();
const NINA_PKG_DIR = path.resolve(ROOT_DIR, "nina_pkg");
const ALLOWED_PROVIDERS = new Set(["", "nim", "gemini", "openrouter", "openai_compatible"]);
const SAFE_ID_RE = /^[a-zA-Z0-9_.:-]{1,64}$/;

function redactSecrets(text: string): string {
  const keys = [
    "NVIDIA_API_KEY",
    "NIM_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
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
  app.use(express.json({ limit: "256kb" }));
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

  app.post("/api/turn", async (req, res) => {
    const prompt = typeof req.body?.prompt === "string" ? req.body.prompt.trim() : "";
    const provider = typeof req.body?.provider === "string" ? req.body.provider.trim() : "";
    const session = typeof req.body?.session === "string" ? req.body.session.trim() : "studio_main";
    if (!prompt || prompt.length > 8000) {
      res.status(400).json({ error: "Prompt must be between 1 and 8000 characters." });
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
      const args = ["turn", "--prompt", prompt, "--surface", "terminal", "--session", session];
      if (provider) args.push("--provider", provider);
      const data = await runBridge(args, 120_000);
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: (err as Error).message });
    }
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
