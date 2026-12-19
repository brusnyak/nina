"""Core filesystem, search, command, and check tools. Security parsing lives in guard.py."""
from __future__ import annotations

import difflib, importlib.util, os, re, shlex, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path
from typing import Any, Callable
from ..agent.web import web_tools
from ..guard import READ_COMMANDS, _glob_to_regex, _iter_repo_files, _read_paths, _tokens, command_refusal, resolve_safe_path
from .keys import KEY_NAME, clean_env
from .registry import Registry
from .todo import render as _todo_render, summarize as _todo_summarize, validate as _todo_validate
from .types import Tool, ToolCtx

MAX_READ_LINES, MAX_GREP, MAX_GLOB, MAX_OUT = 300, 100, 200, 8000
PROJECT_MARKERS = ("pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini", "package.json", "Cargo.toml", "go.mod", ".nina/checks")
_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u00a0": " "})
_FALLBACK_TEST_CMD = (
    'python3 -c "import pathlib,runpy,sys,unittest; '
    "r=unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover('.')); "
    "ps=[p for p in sorted(pathlib.Path('.').rglob('*.py')) if '.git' not in p.parts and (p.name.startswith('test_') or p.name.endswith('_test.py'))]; "
    "bad=[str(p)+':'+k for p in ps for k,v in runpy.run_path(str(p)).items() if k.startswith('test_') and callable(v) and not isinstance(v,type) and v() is False]; "
    'sys.exit(0 if r.wasSuccessful() and not bad else 1)"'
)
_err = lambda msg: {"ok": False, "error": msg}

def _rel(ctx: ToolCtx, path: str) -> str:
    p = str(path).strip()
    if p.startswith("/"):
        try: return str(Path(p).resolve().relative_to(ctx.workdir.resolve()))
        except ValueError: return p
    return p

def _safe(ctx: ToolCtx, path: str) -> Path | dict[str, Any]:
    try: return resolve_safe_path(ctx.workdir, _rel(ctx, path))
    except ValueError as e: return _err(str(e))

def fs_read(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict) or not full.is_file(): return full if isinstance(full, dict) else _err(f"file not found: {a.get('path')}")
    try: lines = full.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError: return _err("not a text file (binary or non-UTF-8)")
    s = max(1, int(a.get("start_line") or 1))
    e = min(len(lines), int(a.get("end_line") or s + 249))
    capped = e - s + 1 > MAX_READ_LINES
    e = s + MAX_READ_LINES - 1 if capped else e
    out: dict[str, Any] = {"ok": True, "path": a["path"], "total_lines": len(lines), "start_line": s, "end_line": e,
                           "content": "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))}
    if capped or e < len(lines): out["note"] = f"Showing lines {s}-{e} of {len(lines)}. Continue with start_line={e + 1}, or use fs_grep to locate the part you need."
    return out

def fs_glob(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    pat = _rel(ctx, str(a.get("pattern") or ""))
    if Path(pat).is_absolute():
        return _err(f"Glob is scoped to {ctx.workdir}. To inspect another project, open Nina there with --workdir.")
    files = _iter_repo_files(ctx.workdir)
    if pat:
        rx = _glob_to_regex(pat) if any(c in pat for c in "*?[") else None
        files = [f for f in files if (rx.match(f) if rx else pat.lower() in f.lower())]
    return {"ok": True, "files": files[:MAX_GLOB], "total": len(files)}

def fs_grep(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    if not (q := str(a.get("query") or "")): return _err("query is required")
    try: rx = re.compile(q, re.I)
    except re.error: rx = re.compile(re.escape(q), re.I)
    prefix, matches, truncated, scanned = _rel(ctx, str(a.get("path_prefix") or "")).lstrip("/"), [], False, 0
    for rel in _iter_repo_files(ctx.workdir):
        if prefix and not rel.startswith(prefix): continue
        scanned += 1
        try: text = (ctx.workdir.resolve() / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError): continue
        for n, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                if len(matches) >= MAX_GREP: truncated = True; break
                matches.append({"file": rel, "line": n, "text": line[:200]})
        if truncated: break
    if prefix and not scanned: return _err(f"path_prefix '{prefix}' matches no file in the working directory; use a path relative to it (see fs_glob)")
    out: dict[str, Any] = {"ok": True, "matches": matches, "truncated": truncated}
    if not matches: out["note"] = f"0 matches for {q!r}; verify symbol or file existence before exploring further."
    return out

def _fuzzy_replace(text: str, old: str, new: str) -> str | None:
    norm = lambda s: [ln.rstrip().translate(_QUOTES) for ln in s.replace("\r\n", "\n").split("\n")]
    want, lines, have = norm(old.strip("\n")), text.split("\n"), norm(text)
    hits = [i for i in range(len(have) - len(want) + 1) if have[i:i + len(want)] == want]
    return "\n".join(lines[:hits[0]] + new.strip("\n").split("\n") + lines[hits[0] + len(want):]) if len(hits) == 1 else None

def _closest(text: str, old: str) -> str:
    lines, want = text.split("\n"), [ln for ln in old.split("\n") if ln.strip()]
    best = difflib.get_close_matches(max(want, key=len).strip(), [ln.strip() for ln in lines], n=1, cutoff=0.5) if want and lines else []
    if not best: return "re-read the file and copy the exact text."
    i = next(k for k, ln in enumerate(lines) if ln.strip() == best[0])
    return f"closest text is at line {i + 1}; copy it exactly:\n" + "\n".join(lines[max(0, i - 2):min(len(lines), i + 3)])

def _syntax_regression(path: Path, before: str, after: str) -> str | None:
    if path.suffix != ".py": return None
    try: compile(before, str(path), "exec")
    except (SyntaxError, ValueError): return None
    try: compile(after, str(path), "exec"); return None
    except SyntaxError as e: return f"edit refused, file unchanged: it would introduce SyntaxError ({e.msg}) at line {e.lineno}. Fix your replacement text and retry."

def fs_patch(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict) or not full.is_file(): return full if isinstance(full, dict) else _err(f"file not found: {a.get('path')}")
    old, new = str(a.get("old", "")), str(a.get("new", ""))
    if not old: return _err("'old' must be a non-empty exact snippet")
    text = full.read_text(encoding="utf-8")
    n = text.count(old)
    if n == 0 and "\\" in old and (unesc := re.sub(r'\\+(["\'])', r"\1", old)) != old:
        old, new = unesc, re.sub(r'\\+(["\'])', r"\1", new); n = text.count(old)
    after = _fuzzy_replace(text, old, new) if n == 0 else (text.replace(old, new, 1) if n == 1 else None)
    if after is None: return _err(f"'old' matched {n} times; it must match exactly once." if n else "'old' not found. " + _closest(text, old))
    if bad := _syntax_regression(full, text, after): return _err(bad)
    full.write_text(after, encoding="utf-8")
    return {"ok": True, "path": a["path"], **({"note": "matched ignoring whitespace/quote differences"} if n == 0 else {})}

def fs_write(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict): return full
    full.parent.mkdir(parents=True, exist_ok=True)
    content = str(a.get("content", ""))
    if full.is_file() and full.stat().st_size >= 400 and len(content.encode()) < full.stat().st_size * 0.5:
        return _err(f"refused: {a.get('path')} is {full.stat().st_size} bytes and this write would shrink it to {len(content.encode())}. To change part of an existing file use fs_patch (or fs_read first and write the WHOLE file).")
    full.write_text(content, encoding="utf-8")
    return {"ok": True, "path": a["path"], "bytes": len(content.encode())}

def _kill_pg(proc: subprocess.Popen[str]) -> None:
    try: os.killpg(proc.pid, signal.SIGKILL) if hasattr(os, "killpg") else proc.kill()
    except OSError:
        try: proc.kill()
        except OSError: pass

def _run(argv: list[str], cwd: Path, timeout: int) -> dict[str, Any]:
    try: proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=clean_env(), start_new_session=hasattr(os, "setsid"))
    except FileNotFoundError: return _err(f"command not found: {argv[0]}")
    try: stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired: _kill_pg(proc); proc.communicate(); return _err(f"timed out after {timeout}s")
    except KeyboardInterrupt: _kill_pg(proc); proc.communicate(); raise
    out = (stdout or "") + (stderr or "")
    if len(out) > MAX_OUT: out = out[:MAX_OUT // 2] + "\n...[truncated]...\n" + out[-MAX_OUT // 2:]
    return {"ok": proc.returncode == 0, "returncode": proc.returncode, "output": out}

def run_command(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    timeout, stages = int(a.get("timeout") or 60), [[]]
    try:
        tokens, cwd = _tokens(str(a.get("cmd", ""))), ctx.workdir.resolve()
        if tokens[:1] == ["cd"]:
            if len(tokens) < 4 or tokens[2] != "&&": return _err("use cd <path inside working directory> && command")
            target = _safe(ctx, tokens[1])
            if isinstance(target, dict) or not target.is_dir(): return target if isinstance(target, dict) else _err("cd target is not a directory")
            cwd, tokens = target, tokens[3:]
        for tok in tokens: stages.append([]) if tok == "|" else stages[-1].append(tok)
        for st in stages:
            argv, why = command_refusal(shlex.join(st), cwd, ctx.workdir)
            if argv is None: return _err(why or "refused")
            if len(stages) > 1 and st[0] not in READ_COMMANDS:
                return _err(f"pipelines only support read-only commands; '{st[0]}' is not one. Run it without the pipe (output is capped for you; drop '| head' and '2>&1') or use run_checks for the test suite")
            if st[0] in READ_COMMANDS:
                for p in _read_paths(st):
                    if isinstance(res := _safe(ctx, str(cwd / p)), dict): return res
            if sys.platform == "darwin" and st[0] == "cat":
                for i, arg in enumerate(st[1:], 1):
                    if arg == "--": break
                    if arg.startswith("-"): st[i] = arg.replace("A", "vet").replace("E", "e").replace("T", "t")
        if len(stages) == 1: return _run(stages[0], cwd, timeout)
        deadline = time.monotonic() + timeout
        with tempfile.TemporaryFile() as src:
            for st in stages:
                with tempfile.TemporaryFile() as dst:
                    proc = subprocess.run(st, cwd=cwd, stdin=src, stdout=dst, stderr=subprocess.PIPE, timeout=max(0.001, deadline - time.monotonic()), env=clean_env())
                    if proc.returncode: return {"ok": False, "returncode": proc.returncode, "output": proc.stderr.decode(errors="replace")[:MAX_OUT]}
                    dst.seek(0); src.seek(0); src.truncate(); shutil.copyfileobj(dst, src); src.seek(0)
            return {"ok": True, "returncode": 0, "output": src.read(MAX_OUT + 1).decode(errors="replace")[:MAX_OUT]}
    except FileNotFoundError: return _err(f"command not found: {stages[0][0]}")
    except subprocess.TimeoutExpired: return _err(f"timed out after {timeout}s")
    except (ValueError, OSError) as exc: return _err(str(exc))

def project_root(workdir: Path, file_path: str) -> str:
    root = workdir.resolve()
    try: p = Path(file_path); d = (p if p.is_absolute() else root / p).resolve().parent; d.relative_to(root)
    except (OSError, ValueError): return "."
    while True:
        if any((d / m).exists() for m in PROJECT_MARKERS): return str(d.relative_to(root)) or "."
        if d == root: return "."
        d = d.parent

def run_checks(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    from ..agent.checks import detect_project_check_cmd

    rel, base = str(a.get("path") or ".").strip() or ".", ctx.workdir
    if rel != ".":
        target = _safe(ctx, rel)
        if isinstance(target, dict) or not target.is_dir(): return target if isinstance(target, dict) else _err("path must be a project directory inside the working directory")
        base = target
    cmd = detect_project_check_cmd(base) or (
        "python3 -m pytest -q" if importlib.util.find_spec("pytest") is not None else _FALLBACK_TEST_CMD)
    return run_command(ctx, {"cmd": f"cd {shlex.quote(rel)} && {cmd}" if rel != "." else cmd, "timeout": 180})

S, I = {"type": "string"}, {"type": "integer"}
_obj = lambda props, req: {"type": "object", "properties": props, "required": req}

def _todo_run(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    items = a.get("todos")
    if not isinstance(items, list):
        return _err("todos must be a list of {content, status}")
    try:
        _todo_validate(items)
    except ValueError as e:
        return _err(str(e))
    return {"ok": True, "summary": _todo_summarize(items), "checklist": _todo_render(items)}

def core_tools() -> list[Tool]:
    return [
        Tool("fs_read", "Read a text file with line numbers (max 300 lines per call).", _obj({"path": S, "start_line": I, "end_line": I}, ["path"]), fs_read, "read"),
        Tool("fs_glob", "List workspace files matching glob or substring.", _obj({"pattern": S}, []), fs_glob, "read"),
        Tool("fs_grep", "Search file contents with regex (max 100 matches).", _obj({"query": S, "path_prefix": S}, ["query"]), fs_grep, "read"),
        Tool("fs_patch", "Replace one exact snippet in a file.", _obj({"path": S, "old": S, "new": S}, ["path", "old", "new"]), fs_patch, "write"),
        Tool("fs_write", "Create or overwrite a file.", _obj({"path": S, "content": S}, ["path", "content"]), fs_write, "write"),
        Tool("run_command", "Run one allowed command with capped output. For GitHub try gh --version, then a gh read command. Use bare commands without redirects or fallback chains; pipes are limited to read-only Unix commands.", _obj({"cmd": S, "timeout": I}, ["cmd"]), run_command, "exec"),
        Tool("run_checks", "Run the project's check command (.nina/checks or test suite).", _obj({"path": S}, []), run_checks, "exec"),
        Tool("todo", "Track multi-step work: send the FULL list every call, each {content, status} with status pending|in_progress|completed|cancelled and exactly one in_progress. Call first on 3+ step tasks; update as items finish.", _obj({"todos": {"type": "array", "items": {"type": "object", "properties": {"content": S, "status": S}, "required": ["content", "status"]}}}, ["todos"]), _todo_run, "read"),
        *web_tools(),
    ]

def self_status_tool(info: Callable[[], dict[str, Any]]) -> Tool:
    def run(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        d = info(); names = [str(n) for n in d.get("key_names", []) if KEY_NAME.match(str(n))]
        return {"ok": True, **{k: d[k] for k in ("model", "tier", "provider", "workdir", "version", "capabilities") if k in d},
                "keys": len(names) if "keys" not in d else int(d["keys"] or 0), "key_names": names}
    return Tool("self_status", "Facts about yourself (model, tier, key names, workdir). Call instead of searching files.", _obj({}, []), run, "read")

def tool_search_tool(registry: Registry) -> Tool:
    def run(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        found = registry.search(str(a.get("query") or "")); ctx.loaded.update(t.name for t in found)
        return {"ok": True, "tools": [{"name": t.name, "description": t.description, "parameters": t.schema} for t in found], "note": "These tools are now callable."}
    return Tool("tool_search", "Find additional tools by keyword; returned tools become callable next step.", _obj({"query": S}, []), run, "read")
