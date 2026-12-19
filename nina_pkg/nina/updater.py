"""Self-contained `nina update` — supports npm, pipx, uv, local git checkouts, and zipballs."""
from __future__ import annotations

import compileall
import io
import json
import os
import posixpath
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import url2pathname

from . import __version__, get_repo_root, get_version_info, install_origin as _install_origin
from .config import NinaConfig, get_nina_home

_META_FILE = "install_meta.json"


def _meta_path() -> Path:
    return get_nina_home() / _META_FILE


def _load_install_meta() -> dict[str, Any]:
    p = _meta_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_install_meta(meta: dict[str, Any]) -> None:
    p = _meta_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    merged = _load_install_meta()
    merged.update(meta)
    merged["updated_at"] = datetime.now(timezone.utc).isoformat()
    p.write_text(json.dumps(merged, indent=2), encoding="utf-8")


def _safe_extract_zip(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extract zip members only if every resolved path stays inside dest (zip-slip guard)."""
    dest_resolved = dest.resolve()
    for member in zf.infolist():
        target = Path(posixpath.normpath(member.filename))
        if target.is_absolute():
            raise RuntimeError(f"Unsafe zip member path (zip-slip): {member.filename!r}")
        if target.parts and (":" in target.parts[0] or target.parts[0] == ".."):
            raise RuntimeError(f"Unsafe zip member path (zip-slip): {member.filename!r}")
        candidate = (dest_resolved / target).resolve()
        try:
            candidate.relative_to(dest_resolved)
        except ValueError:
            raise RuntimeError(f"Unsafe zip member path (zip-slip): {member.filename!r}")
        zf.extract(member, dest)


def _discover_local_repo(cfg: NinaConfig) -> Path | None:
    """Locate a local git repository containing nina_pkg/nina."""
    candidates: list[Path] = []
    repo_from_pkg = get_repo_root()
    if repo_from_pkg is not None:
        candidates.append(repo_from_pkg)
    if cfg.workdir.strip():
        wd = Path(cfg.workdir).expanduser().resolve()
        candidates.extend([wd, wd.parent])
    cwd = Path.cwd().resolve()
    candidates.extend([cwd, cwd.parent, get_nina_home() / "repo"])

    seen: set[Path] = set()
    for cand in candidates:
        resolved = cand.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / ".git").exists() and (resolved / "nina_pkg" / "nina" / "__init__.py").is_file():
            return resolved
    return None


def _is_editable_match(pkg_dir: Path) -> bool:
    """Check where the installed interpreter loads Nina without PYTHONPATH."""
    probe = subprocess.run(
        [sys.executable, "-I", "-B", "-c", "import nina; print(nina.__file__)"],
        capture_output=True, text=True, timeout=10,
    )
    return probe.returncode == 0 and Path(probe.stdout.strip()).resolve().parent == (pkg_dir / "nina").resolve()


def _install_local_editable(pkg_dir: Path) -> None:
    spec = f"{pkg_dir}[tui]"
    proc = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--quiet", "-e", spec],
        capture_output=True,
        text=True,
        timeout=90,
    )
    if proc.returncode != 0:
        proc_plain = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "-e", str(pkg_dir)],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if proc_plain.returncode != 0:
            detail = (proc.stderr or proc.stdout or proc_plain.stderr or "pip install failed").strip()
            raise RuntimeError(f"Failed to install editable package from {pkg_dir}: {detail[:400]}")


def _read_installed_version(python_exe: str | None = None) -> str:
    py = python_exe or sys.executable
    proc = subprocess.run(
        [py, "-I", "-B", "-m", "nina.cli", "--version"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if proc.returncode or not proc.stdout.startswith("nina "):
        raise RuntimeError(f"Installed Nina failed its version check: {(proc.stderr or proc.stdout).strip()}")
    return proc.stdout.strip().removeprefix("nina ")


def _remote_git_head(repo_url: str, branch: str = "HEAD") -> str:
    clean = repo_url.strip()
    if clean.startswith("git+"):
        clean = clean[4:]
    clean = clean.split("#", 1)[0]
    if "@" in clean.split("://", 1)[-1] and not clean.startswith("git@"):
        base, _, ref = clean.rpartition("@")
        if "/" not in ref:
            clean = base
            branch = ref
    try:
        proc = subprocess.run(
            ["git", "ls-remote", clean, branch],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().split()[0][:12]
    except Exception:
        pass
    return ""


def _git_requirement(url: str) -> str:
    source, _, fragment = url.partition("#")
    options = dict(parse_qsl(fragment))
    options.pop("egg", None)
    options.setdefault("subdirectory", "nina_pkg")
    return f"nina-agent[tui] @ {source}#{urlencode(options)}"


def _npm_global_pkg_dir(npm_bin: str) -> Path | None:
    try:
        proc = subprocess.run(
            [npm_bin, "root", "-g"],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            cand = Path(proc.stdout.strip()) / "nina-agent"
            if (cand / "package.json").is_file():
                return cand
    except Exception:
        pass
    return None


def _npm_latest_version(npm_bin: str, pkg_name: str = "nina-agent") -> str:
    try:
        proc = subprocess.run(
            [npm_bin, "view", pkg_name, "version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[-1].strip()
    except Exception:
        pass
    return ""


def _update_via_npm(before: str) -> dict[str, Any]:
    npm_bin = shutil.which("npm")
    if not npm_bin:
        raise RuntimeError("`npm` executable not found on PATH.")
    latest = _npm_latest_version(npm_bin)
    current_clean = __version__
    if latest and latest == current_clean:
        _save_install_meta({"method": "npm", "version": current_clean})
        return {
            "ok": True,
            "mode": "npm",
            "source": "npm:nina-agent",
            "before_version": before,
            "after_version": before,
            "already_up_to_date": True,
            "output": f"Already up to date ({before}).",
        }

    proc = subprocess.run(
        [npm_bin, "install", "-g", "nina-agent@latest"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "npm install -g nina-agent@latest failed").strip()
        raise RuntimeError(detail[-1200:])

    # Sync active Python venv from newly installed npm nina_pkg when bundled
    pkg_dir = _npm_global_pkg_dir(npm_bin)
    if pkg_dir and (pkg_dir / "nina_pkg" / "nina").is_dir():
        bundled = pkg_dir / "nina_pkg"
        sync_proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", f"{bundled}[tui]"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if sync_proc.returncode != 0:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", str(bundled)],
                capture_output=True,
                text=True,
                timeout=120,
            )

    after = latest or _read_installed_version()
    _save_install_meta({"method": "npm", "version": after})
    return {
        "ok": True,
        "mode": "npm",
        "source": "npm:nina-agent@latest",
        "before_version": before,
        "after_version": after,
        "already_up_to_date": False,
        "output": "Upgrade complete.",
    }


def sync_from_source(cfg: NinaConfig, target_dir: Path) -> dict[str, Any]:
    """Update Nina package from local git remote or configured update_source zipball."""
    source = cfg.update_source.strip()
    if not source:
        repo_root = target_dir.parent if (target_dir.parent / ".git").exists() else target_dir
        if (repo_root / ".git").exists():
            proc = subprocess.run(
                ["git", "pull", "--ff-only"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"git pull failed: {proc.stderr.strip() or proc.stdout.strip()}")
            if not compileall.compile_dir(str(target_dir / "nina"), quiet=1):
                raise RuntimeError("Post-pull Python syntax check failed.")
            return {"source": "git pull --ff-only", "updated_count": 1, "output": proc.stdout.strip()}
        raise RuntimeError(
            "No git repository or sync.update_source configured. Set update_source in ~/.nina/config.yaml."
        )

    req = urllib.request.Request(source, headers={"User-Agent": f"nina-updater/{__version__}"})
    with urllib.request.urlopen(req, timeout=20.0) as resp:
        raw = resp.read()

    updated_files: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / "nina_stage"
        staging.mkdir(parents=True, exist_ok=True)

        if source.endswith(".zip") or "zipball" in source:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                _safe_extract_zip(zf, staging)
            candidates = list(staging.rglob("nina/__init__.py"))
            if not candidates:
                raise RuntimeError("Archive does not contain a valid `nina/` package.")
            pkg_root = candidates[0].parent
        else:
            bundle = json.loads(raw.decode("utf-8"))
            files = bundle.get("files", [])
            if not files:
                raise RuntimeError("Remote bundle returned no files.")
            pkg_root = staging / "nina"
            for entry in files:
                rel = str(entry["path"]).lstrip("/")
                if not rel.startswith("nina/"):
                    continue
                dest = staging / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(str(entry["content"]), encoding="utf-8")
                updated_files.append(rel)

        if not compileall.compile_dir(str(pkg_root), quiet=1):
            raise RuntimeError("Update aborted: syntax verification failed on staged files.")

        nina_dest = target_dir / "nina"
        for src in pkg_root.rglob("*"):
            if src.is_file() and src.suffix in {".py", ".md", ".toml"}:
                rel_inside = src.relative_to(pkg_root)
                final_path = nina_dest / rel_inside
                final_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, final_path)
                if not updated_files:
                    updated_files.append(f"nina/{rel_inside}")

    return {"source": source, "updated_count": len(updated_files), "files": updated_files}


def perform_self_update(
    cfg: NinaConfig,
    *,
    source_override: str = "",
    method_override: str = "",
) -> dict[str, Any]:
    """Unified self-update supporting npm, local git clones, editable venvs, git URLs, zipballs, pipx, and pip."""
    before = get_version_info()["display"]
    explicit = (source_override or cfg.update_source or "").strip()
    method = (method_override or "").strip().lower()
    origin = _install_origin()
    main_channel = os.environ.get("NINA_INSTALL_CHANNEL") == "main"
    local_repo = None
    if not explicit and not main_channel and method in {"", "auto", "git"}:
        local_repo = get_repo_root()
        if local_repo is None and "dir_info" in origin:
            url = urlsplit(origin.get("url") or "")
            if url.scheme == "file" and url.netloc in {"", "localhost"}:
                source = Path(url2pathname(url.path))
                local_repo = source.parent if source.name == "nina_pkg" else source
        if method == "git" and local_repo is None:
            local_repo = _discover_local_repo(cfg)
            if local_repo is None:
                raise RuntimeError("No Nina checkout found. Pass --from /path/to/nina.")

    # 0. Explicit npm method
    if method == "npm":
        return _update_via_npm(before)

    # Treat explicit local directories and recorded local installs the same way.
    explicit_local = bool(explicit and Path(explicit).expanduser().is_dir())
    if explicit_local:
        local_repo = Path(explicit).expanduser().resolve()

    # 2. Explicit zipball or bundle URL
    if explicit and not explicit_local and (explicit.endswith(".zip") or "zipball" in explicit or explicit.endswith(".json")):
        pkg_root = Path(__file__).resolve().parent.parent
        res = sync_from_source(
            NinaConfig(provider=cfg.provider, update_source=explicit, workdir=cfg.workdir),
            pkg_root,
        )
        after = _read_installed_version()
        _save_install_meta({"method": "archive", "version": after})
        return {
            "ok": True,
            "mode": "archive",
            "source": explicit,
            "before_version": before,
            "after_version": after,
            "already_up_to_date": False,
            "output": f"Synced {res.get('updated_count', 0)} file(s) from {explicit}.",
        }

    if local_repo is not None:
        pkg_dir = local_repo / "nina_pkg" if (local_repo / "nina_pkg").is_dir() else local_repo
        repo = pkg_dir.parent if pkg_dir.name == "nina_pkg" else local_repo
        if not (pkg_dir / "nina" / "__init__.py").is_file() or not (pkg_dir / "pyproject.toml").is_file():
            raise RuntimeError(f"Nina's local source is unavailable: {pkg_dir}. Pass --from to select a source.")

        note = "Local source is current."
        if (repo / ".git").exists():
            def git(*args: str) -> str:
                proc = subprocess.run(
                    ["git", *args], cwd=repo, capture_output=True, text=True, timeout=30,
                )
                if proc.returncode:
                    raise RuntimeError(f"git {args[0]} failed in {repo}: {(proc.stderr or proc.stdout).strip()}")
                return proc.stdout.strip()

            old_head = git("rev-parse", "HEAD")
            if git("status", "--porcelain"):
                note = "Using local working changes. Skipped pulling because the checkout is dirty."
            elif (branch := git("branch", "--show-current")) and git(
                "for-each-ref", "--format=%(upstream:short)", f"refs/heads/{branch}"
            ):
                git("pull", "--ff-only")
            changed = old_head != git("rev-parse", "HEAD")
        else:
            changed = False

        if not compileall.compile_dir(str(pkg_dir / "nina"), quiet=1):
            raise RuntimeError("Local Python syntax verification failed.")
        relinked = not _is_editable_match(pkg_dir)
        if relinked:
            _install_local_editable(pkg_dir)
            if not _is_editable_match(pkg_dir):
                raise RuntimeError(f"Active launcher did not load from {pkg_dir}.")
        after = _read_installed_version()
        mode = "local_editable" if explicit_local else "git_checkout"
        _save_install_meta({"method": mode, "version": after, "source": str(pkg_dir), "commit": ""})
        return {
            "ok": True,
            "mode": mode,
            "source": str(pkg_dir),
            "before_version": before,
            "after_version": after,
            "already_up_to_date": not changed and not relinked and before == after,
            "output": note,
        }

    # 4. npm launcher / global npm fallback when not inside a git checkout or pipx venv
    in_pipx = "pipx" in Path(sys.executable).parts
    if not explicit and method in {"", "auto"}:
        if os.environ.get("NINA_INSTALL_METHOD") == "npm":
            return _update_via_npm(before)
        npm_bin = shutil.which("npm")
        if not in_pipx and npm_bin and _npm_global_pkg_dir(npm_bin) is not None:
            return _update_via_npm(before)

    # 5. Git URL (explicit update_source) or PyPI/pipx/pip fallback
    pipx_bin = shutil.which("pipx")
    meta = _load_install_meta()
    remote_sha = ""
    vcs = origin.get("vcs_info") or {}
    if not explicit and not main_channel and vcs.get("vcs") == "git" and origin.get("url"):
        revision = vcs.get("requested_revision")
        git_url = origin["url"] + (f"@{revision}" if revision else "")
        explicit = f"git+{git_url}#subdirectory={origin.get('subdirectory') or 'nina_pkg'}"
    if explicit:
        spec = explicit if explicit.startswith("git+") or "://" not in explicit else f"git+{explicit}"
        is_vcs = spec.startswith("git+")
        if is_vcs:
            spec = _git_requirement(spec)
        remote_sha = _remote_git_head(explicit)
        if remote_sha and str(vcs.get("commit_id") or "").startswith(remote_sha) and meta.get("source") == spec:
            ver_label = f"{__version__} ({remote_sha[:7]})"
            return {
                "ok": True,
                "mode": "pipx" if (in_pipx and pipx_bin) else "pip",
                "source": spec,
                "before_version": ver_label,
                "after_version": ver_label,
                "already_up_to_date": True,
                "output": f"Already up to date at {ver_label}.",
            }
    else:
        default_repo = os.environ.get("NINA_REPO_URL", "https://github.com/brusnyak/nina.git").strip()
        is_vcs = main_channel
        spec = _git_requirement(f"git+{default_repo}@main") if main_channel else "nina-agent[tui]"

    if in_pipx and pipx_bin:
        cmd = [pipx_bin, "install", "--force", spec] if explicit or main_channel else [pipx_bin, "upgrade", "nina-agent"]
        mode = "pipx"
    else:
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", spec]
        if is_vcs:
            cmd[4:4] = ["--force-reinstall"]
        mode = "pip"

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "Update command failed").strip()
        raise RuntimeError(detail[-1200:])

    after_base = _read_installed_version()
    prev_sha = str(meta.get("commit") or "")[:7]
    before_disp = f"{before} ({prev_sha})" if (prev_sha and "(" not in before) else before
    after_disp = (
        f"{after_base} ({remote_sha[:7]})"
        if (remote_sha and "(" not in after_base)
        else after_base
    )
    _save_install_meta({"method": mode, "source": spec, "version": after_base, "commit": remote_sha})
    return {
        "ok": True,
        "mode": mode,
        "source": spec,
        "before_version": before_disp,
        "after_version": after_disp,
        "already_up_to_date": False,
        "output": f"Synced from {spec}.",
    }
