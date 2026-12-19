"""The seven core tools plus tool_search. Every result is small by contract and says how to continue."""
from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from .keys import KEY_NAME, clean_env

from ..guard import ALLOWED_COMMANDS, BLOCKED_GIT_SUBCOMMANDS, FORBIDDEN_ARG_TOKENS, _glob_to_regex, _iter_repo_files, resolve_safe_path

from .registry import Registry
from .web import web_tools
from .types import Tool, ToolCtx

MAX_READ_LINES = 300
MAX_GREP = 100
MAX_GLOB = 200
MAX_OUT = 8000


def _err(msg: str) -> dict[str, Any]:
    return {"ok": False, "error": msg}


def _rel(ctx: ToolCtx, path: str) -> str:
    """Models often pass absolute paths. Accept them when they point inside the working directory."""
    p = str(path).strip()
    if p.startswith("/"):
        try:
            return str(Path(p).resolve().relative_to(ctx.workdir.resolve()))
        except ValueError:
            return p  # outside: resolve_safe_path will deny it
    return p


def _safe(ctx: ToolCtx, path: str) -> Path | dict[str, Any]:
    try:
        return resolve_safe_path(ctx.workdir, _rel(ctx, path))
    except ValueError as e:
        return _err(str(e))


def fs_read(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict):
        return full
    if not full.is_file():
        return _err(f"file not found: {a.get('path')}")
    try:
        lines = full.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return _err("not a text file (binary or non-UTF-8)")
    s = max(1, int(a.get("start_line") or 1))
    e = min(len(lines), int(a.get("end_line") or s + 249))
    capped = e - s + 1 > MAX_READ_LINES
    if capped:
        e = s + MAX_READ_LINES - 1
    out: dict[str, Any] = {"ok": True, "path": a["path"], "total_lines": len(lines), "start_line": s, "end_line": e,
                           "content": "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))}
    if capped or e < len(lines):
        out["note"] = f"Showing lines {s}-{e} of {len(lines)}. Continue with start_line={e + 1}, or use fs_grep to locate the part you need."
    return out


def fs_glob(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    files = _iter_repo_files(ctx.workdir)
    pat = str(a.get("pattern") or "").strip()
    if pat and any(c in pat for c in "*?["):
        rx = _glob_to_regex(pat)
        files = [f for f in files if rx.match(f)]
    elif pat:
        files = [f for f in files if pat.lower() in f.lower()]
    return {"ok": True, "files": files[:MAX_GLOB], "total": len(files)}


def fs_grep(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    q = str(a.get("query") or "")
    if not q:
        return _err("query is required")
    try:
        rx = re.compile(q, re.I)
    except re.error:
        rx = re.compile(re.escape(q), re.I)
    prefix = _rel(ctx, str(a.get("path_prefix") or "")).lstrip("/")
    matches: list[dict[str, Any]] = []
    truncated = False
    scanned = 0
    for rel in _iter_repo_files(ctx.workdir):
        if prefix and not rel.startswith(prefix):
            continue
        scanned += 1
        try:
            text = (ctx.workdir.resolve() / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                if len(matches) >= MAX_GREP:
                    truncated = True
                    break
                matches.append({"file": rel, "line": n, "text": line[:200]})
        if truncated:
            break
    if prefix and not scanned:
        return _err(f"path_prefix '{prefix}' matches no file in the working directory; use a path relative to it (see fs_glob)")
    return {"ok": True, "matches": matches, "truncated": truncated}


_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u00a0": " "})


def _fuzzy_lines(s: str) -> list[str]:
    return [ln.rstrip().translate(_QUOTES) for ln in s.replace("\r\n", "\n").split("\n")]


def _fuzzy_replace(text: str, old: str, new: str) -> str | None:
    """Unique match of `old` ignoring trailing whitespace, CRLF and smart quotes; None when absent or ambiguous."""
    want = _fuzzy_lines(old.strip("\n"))
    lines = text.split("\n")
    have = _fuzzy_lines(text)
    n = len(want)
    hits = [i for i in range(len(have) - n + 1) if have[i:i + n] == want]
    if len(hits) != 1:
        return None
    i = hits[0]
    return "\n".join(lines[:i] + new.strip("\n").split("\n") + lines[i + n:])


def _closest(text: str, old: str) -> str:
    """Point at the real lines most like `old` so the model can copy them instead of guessing."""
    import difflib
    lines = text.split("\n")
    want = [ln for ln in old.split("\n") if ln.strip()]
    if not want or not lines:
        return "re-read the file and copy the exact text."
    key = max(want, key=len).strip()
    best = difflib.get_close_matches(key, [ln.strip() for ln in lines], n=1, cutoff=0.5)
    if not best:
        return "no similar line found; re-read the file and copy the exact text."
    i = next(k for k, ln in enumerate(lines) if ln.strip() == best[0])
    lo, hi = max(0, i - 2), min(len(lines), i + 3)
    block = "\n".join(lines[lo:hi])
    return f"closest text is at line {i + 1}; copy it exactly:\n{block}"


def _syntax_regression(path: Path, before: str, after: str) -> str | None:
    """For .py files: an edit must not turn valid code into a SyntaxError. Returns the message, else None."""
    if path.suffix != ".py":
        return None
    try:
        compile(before, str(path), "exec")
    except (SyntaxError, ValueError):
        return None  # already broken: do not block repairs
    try:
        compile(after, str(path), "exec")
    except SyntaxError as e:
        return f"edit refused, file unchanged: it would introduce SyntaxError ({e.msg}) at line {e.lineno}. Fix your replacement text and retry."
    return None


def fs_patch(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict):
        return full
    if not full.is_file():
        return _err(f"file not found: {a.get('path')}")
    old, new = str(a.get("old", "")), str(a.get("new", ""))
    if not old:
        return _err("'old' must be a non-empty exact snippet")
    text = full.read_text(encoding="utf-8")
    n = text.count(old)
    if n == 0 and "\\" in old:  # models sometimes (double-)escape quotes inside JSON arguments
        unesc = re.sub(r'\\+(["\'])', r"\1", old)
        if unesc != old:
            old, new = unesc, re.sub(r'\\+(["\'])', r"\1", new)
            n = text.count(old)
    if n == 0:
        fixed = _fuzzy_replace(text, old, new)
        if fixed is not None:
            bad = _syntax_regression(full, text, fixed)
            if bad:
                return _err(bad)
            full.write_text(fixed, encoding="utf-8")
            return {"ok": True, "path": a["path"], "note": "matched ignoring whitespace/quote differences"}
    if n != 1:
        return _err(f"'old' matched {n} times; it must match exactly once. Add surrounding lines to make it unique." if n else "'old' not found. " + _closest(text, old))
    after = text.replace(old, new, 1)
    bad = _syntax_regression(full, text, after)
    if bad:
        return _err(bad)
    full.write_text(after, encoding="utf-8")
    return {"ok": True, "path": a["path"]}


def fs_write(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict):
        return full
    full.parent.mkdir(parents=True, exist_ok=True)
    content = str(a.get("content", ""))
    if full.is_file():
        old_size = full.stat().st_size
        if old_size >= 400 and len(content.encode()) < old_size * 0.5:
            return _err(f"refused: {a.get('path')} is {old_size} bytes and this write would shrink it to {len(content.encode())}. "
                        "To change part of an existing file use fs_patch (or fs_read first and write the WHOLE file).")
    full.write_text(content, encoding="utf-8")
    return {"ok": True, "path": a["path"], "bytes": len(str(a.get("content", "")).encode())}


def _run(argv: list[str], cwd: Path, timeout: int) -> dict[str, Any]:
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=clean_env())
    except subprocess.TimeoutExpired:
        return _err(f"timed out after {timeout}s")
    except FileNotFoundError:
        return _err(f"command not found: {argv[0]}")
    out = (p.stdout or "") + (p.stderr or "")
    if len(out) > MAX_OUT:
        out = out[:MAX_OUT // 2] + "\n...[truncated]...\n" + out[-MAX_OUT // 2:]
    return {"ok": p.returncode == 0, "returncode": p.returncode, "output": out}


READ_COMMANDS = {"cat", "head", "tail", "sed", "grep", "wc", "ls", "sort", "uniq"}


def _tokens(cmd: str) -> list[str]:
    if any(c in cmd for c in "`$\n\r"):
        raise ValueError("command substitution and multiline commands are not supported")
    lexer = shlex.shlex(cmd, posix=True, punctuation_chars="|;&><")
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def _read_paths(argv: list[str]) -> list[str]:
    """Strict read-only option grammar; everything else is a workspace path."""
    name = argv[0]
    flags = {"cat": "AbEenstTuv", "head": "qv", "tail": "qv", "sed": "n",
             "grep": "EFinvwxclhHso", "wc": "clwmL", "ls": "alhArtSd1F",
             "sort": "nrfbu", "uniq": "cdu"}[name]
    paths = []
    pattern = name in {"grep", "sed"}
    args = iter(argv[1:])
    options = True
    for arg in args:
        if options and arg == "--":
            options = False
            continue
        if options and arg.startswith("-") and arg != "-":
            if name in {"head", "tail"} and (re.fullmatch(r"-\d+", arg) or re.fullmatch(r"-[nc]\d+", arg)):
                continue
            if name in {"head", "tail"} and arg in {"-n", "-c"}:
                if not re.fullmatch(r"[+\-]?\d+", next(args, "")):
                    raise ValueError("expected a numeric count")
                continue
            if not arg[1:] or any(c not in flags for c in arg[1:]):
                raise ValueError(f"unsupported read-only option: {arg}")
            continue
        if pattern:
            if name == "sed":
                selection = re.fullmatch(r"(?:\d+|\$)(?:,(?:\d+|\$))?[pdq]", arg)
                substitution = False
                if len(arg) > 2 and arg[0] == "s" and arg[1] in "/#|:@%":
                    parts = arg[2:].split(arg[1])
                    substitution = len(parts) == 3 and bool(re.fullmatch(r"[gp0-9]*", parts[-1]))
                if not selection and not substitution:
                    raise ValueError("sed supports read-only line selection and substitutions without e/w flags")
            pattern = False
        elif arg != "-":
            paths.append(arg)
    if pattern:
        raise ValueError(f"{name} requires a pattern")
    if name == "ls" and not paths:
        paths.append(".")
    return paths


def command_refusal(cmd: str, workdir: Path | None = None, root: Path | None = None) -> tuple[list[str] | None, str | None]:
    """Validate one argv for run_command and the idle verifier; compound syntax stays in run_command."""
    try:
        argv = _tokens(str(cmd))
    except ValueError as e:
        return None, f"cannot parse command: {e}"
    if not argv:
        return None, "cmd is required"
    if any(t in {"|", "&&", ";", "&", ">", "<", ">>", "||"} for t in argv):
        return None, "shell operators are not supported; run one command at a time"
    if argv[0] in ("cd", "pushd", "popd"):
        return None, "no cd needed: commands already run in the working directory; pass a relative path instead"
    if argv[0] not in ALLOWED_COMMANDS | READ_COMMANDS:
        return None, f"command '{argv[0]}' is not allowed. Allowed: {', '.join(sorted(ALLOWED_COMMANDS))}"
    if any(t in FORBIDDEN_ARG_TOKENS for t in argv[1:]) and not (argv[0] == "python3" and argv[1:2] == ["-c"] and len(argv) >= 3):
        return None, "inline code flags (-c) are not allowed; write a file and run it"
    if argv[0] == "git" and len(argv) > 1 and argv[1] in BLOCKED_GIT_SUBCOMMANDS:
        return None, f"git {argv[1]} is not allowed"
    if argv[0] in READ_COMMANDS:
        try:
            if workdir is None:
                raise ValueError("read commands require a validated working directory")
            for path in _read_paths(argv):
                base = (root or workdir).resolve()
                relative = str((workdir / path).resolve().relative_to(base))
                resolve_safe_path(base, relative)
        except ValueError as exc:
            return None, str(exc)
    return argv, None


def run_command(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    try:
        tokens = _tokens(str(a.get("cmd", "")))
        cwd = ctx.workdir.resolve()
        if tokens[:1] == ["cd"]:
            if len(tokens) < 4 or tokens[2] != "&&":
                return _err("use cd <path inside working directory> && command")
            target = _safe(ctx, tokens[1])
            if isinstance(target, dict):
                return target
            if not target.is_dir():
                return _err("cd target is not a directory")
            cwd, tokens = target, tokens[3:]
        stages: list[list[str]] = [[]]
        for token in tokens:
            if token == "|":
                stages.append([])
            else:
                stages[-1].append(token)
        for stage in stages:
            argv, why = command_refusal(shlex.join(stage), cwd, ctx.workdir)
            if argv is None:
                return _err(why or "refused")
            if len(stages) > 1 and stage[0] not in READ_COMMANDS:
                return _err(f"pipelines only support read-only commands; '{stage[0]}' is not one. Run it without the pipe "
                            "(output is capped for you; drop '| head' and '2>&1') or use run_checks for the test suite")
            # Validate relative paths against the original workspace, even after cd.
            if stage[0] in READ_COMMANDS:
                for path in _read_paths(stage):
                    target = _safe(ctx, str(cwd / path))
                    if isinstance(target, dict):
                        return target
            if sys.platform == "darwin" and stage[0] == "cat":
                for i, arg in enumerate(stage[1:], 1):
                    if arg == "--":
                        break
                    if arg.startswith("-"):
                        stage[i] = arg.replace("A", "vet").replace("E", "e").replace("T", "t")
        timeout = int(a.get("timeout") or 60)
        if len(stages) == 1:
            return _run(stages[0], cwd, timeout)
        deadline = time.monotonic() + timeout
        # Spool each stage in process: no shell, deadlocks, or truncated intermediate data.
        with tempfile.TemporaryFile() as source:
            for stage in stages:
                with tempfile.TemporaryFile() as destination:
                    proc = subprocess.run(stage, cwd=cwd, stdin=source, stdout=destination,
                                          stderr=subprocess.PIPE, timeout=max(0.001, deadline - time.monotonic()),
                                          env=clean_env())
                    if proc.returncode:
                        return {"ok": False, "returncode": proc.returncode,
                                "output": proc.stderr.decode(errors="replace")[:MAX_OUT]}
                    destination.seek(0)
                    source.seek(0)
                    source.truncate()
                    shutil.copyfileobj(destination, source)
                    source.seek(0)
            output = source.read(MAX_OUT + 1).decode(errors="replace")
            return {"ok": True, "returncode": 0, "output": output[:MAX_OUT]}
    except (ValueError, OSError) as exc:
        return _err(str(exc))
    except subprocess.TimeoutExpired:
        return _err(f"timed out after {a.get('timeout') or 60}s")


PROJECT_MARKERS = ("pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini", "package.json", "Cargo.toml", "go.mod", ".nina/checks")


def project_root(workdir: Path, file_path: str) -> str:
    """Relative path of the nearest project directory (one with a build/test marker) above a file, stopping at the working directory.
    '.' when the file is not inside a nested project, so a plain workdir behaves exactly as before."""
    root = workdir.resolve()
    try:
        p = Path(file_path)
        d = (p if p.is_absolute() else root / p).resolve().parent
        d.relative_to(root)
    except (OSError, ValueError):
        return "."
    while True:
        if any((d / m).exists() for m in PROJECT_MARKERS):
            return str(d.relative_to(root)) or "."
        if d == root:
            return "."
        d = d.parent


def run_checks(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    """Run the project's check command in the project directory. `path` selects a nested project (a repo cloned inside the
    working directory): without it pytest would collect the parent folder's unrelated tests."""
    rel = str(a.get("path") or ".").strip() or "."
    base = ctx.workdir
    if rel != ".":
        target = _safe(ctx, rel)
        if isinstance(target, dict):
            return target
        if not target.is_dir():
            return _err("path must be a project directory inside the working directory")
        base = target
    f = base / ".nina" / "checks"
    cmd = f.read_text(encoding="utf-8").strip().splitlines()[0] if f.is_file() and f.read_text().strip() else "python3 -m pytest -q"
    return run_command(ctx, {"cmd": f"cd {shlex.quote(rel)} && {cmd}" if rel != "." else cmd, "timeout": 180})


def _obj(props: dict[str, Any], req: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": req}


S = {"type": "string"}
I = {"type": "integer"}


def core_tools() -> list[Tool]:
    return [
        Tool("fs_read", "Read a text file with line numbers (max 300 lines per call; the result says how to continue).",
             _obj({"path": S, "start_line": I, "end_line": I}, ["path"]), fs_read, "read"),
        Tool("fs_glob", "List files. pattern: glob like '*.py' (any depth), 'src/*.py' (one dir), 'src/**/*.py' (recursive), or a plain substring. Returns the exact total.",
             _obj({"pattern": S}, []), fs_glob, "read"),
        Tool("fs_grep", "Search file contents with a regex; returns file, line, text (max 100).",
             _obj({"query": S, "path_prefix": S}, ["query"]), fs_grep, "read"),
        Tool("fs_patch", "Replace one exact snippet in a file. 'old' must match exactly once.",
             _obj({"path": S, "old": S, "new": S}, ["path", "old", "new"]), fs_patch, "write"),
        Tool("fs_write", "Create or overwrite a file with the given content.",
             _obj({"path": S, "content": S}, ["path", "content"]), fs_write, "write"),
        Tool("run_command", "Run an allowed command, read-only pipeline, or workspace cd && command without a shell. python3 -c is supported.",
             _obj({"cmd": S, "timeout": I}, ["cmd"]), run_command, "exec"),
        Tool("run_checks", "Run the project's check command (.nina/checks, default: python3 -m pytest -q). Call after editing. path: project directory when the code lives in a subfolder or nested repo.",
             _obj({"path": S}, []), run_checks, "exec"),
        *web_tools(),
    ]


def self_status_tool(info: Callable[[], dict[str, Any]]) -> Tool:
    """Facts about this running Nina (model, tier, key slots by NAME, workdir, version). Never returns key values."""
    def run(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        d = info()
        names = [str(n) for n in d.get("key_names", []) if KEY_NAME.match(str(n))]
        return {"ok": True, **{k: d[k] for k in ("model", "tier", "provider", "workdir", "version", "capabilities") if k in d},
                "keys": len(names) if "keys" not in d else int(d["keys"] or 0), "key_names": names}

    return Tool("self_status", "Facts about yourself: current model, tier, number of API keys and their names, working directory, version. Call this for any question about you or your setup instead of searching files.",
                _obj({}, []), run, "read")


def tool_search_tool(registry: Registry) -> Tool:
    def run(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        found = registry.search(str(a.get("query") or ""))
        ctx.loaded.update(t.name for t in found)
        return {"ok": True, "tools": [{"name": t.name, "description": t.description, "parameters": t.schema} for t in found],
                "note": "These tools are now callable."}

    return Tool("tool_search", "Find additional tools by keyword (memory, github, release codes, accounts, external services). Call this FIRST when you need data or a capability that is not in the visible tools; returned tools become callable on the next step.",
                _obj({"query": S}, []), run, "read")
