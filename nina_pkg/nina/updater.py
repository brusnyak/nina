"""Self-contained `nina update` — pulls git remote or update_source, compiles, and syncs active venv."""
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
from pathlib import Path
from typing import Any

from . import __version__, get_repo_root, get_version_info
from .config import NinaConfig, get_nina_home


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


def _is_editable_match(repo_root: Path) -> bool:
    """Return True if the currently imported `nina` module already executes from repo_root."""
    import nina

    loaded_path = Path(nina.__file__).resolve()
    expected_prefix = (repo_root / "nina_pkg" / "nina").resolve()
    return loaded_path.parent == expected_prefix


def _install_local_editable(repo_root: Path) -> None:
    pkg_dir = repo_root / "nina_pkg"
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
    try:
        proc = subprocess.run(
            [py, "-c", "from nina import get_version_info; print(get_version_info()['display'])"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception:
        pass
    return get_version_info()["display"]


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


def perform_self_update(cfg: NinaConfig, *, source_override: str = "") -> dict[str, Any]:
    """Unified self-update supporting local git clones, editable venvs, git URLs, zipballs, pipx, and pip."""
    before = get_version_info()["display"]
    explicit = (source_override or cfg.update_source or "").strip()

    # 1. Explicit local directory override
    if explicit and Path(explicit).expanduser().exists():
        cand = Path(explicit).expanduser().resolve()
        repo = cand.parent if cand.name == "nina_pkg" else cand
        if (repo / ".git").exists():
            proc = subprocess.run(
                ["git", "pull", "--ff-only"],
                cwd=str(repo),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"git pull failed in {repo}: {(proc.stderr or proc.stdout).strip()}")
        pkg_dir = repo / "nina_pkg" if (repo / "nina_pkg" / "nina").is_dir() else repo
        if not compileall.compile_dir(str(pkg_dir / "nina"), quiet=1):
            raise RuntimeError("Post-update Python syntax verification failed.")
        _install_local_editable(repo if (repo / "nina_pkg").is_dir() else pkg_dir.parent)
        after = _read_installed_version()
        return {
            "ok": True,
            "mode": "local_editable",
            "source": str(repo),
            "before_version": before,
            "after_version": after,
            "output": "Synced editable install from local repository.",
        }

    # 2. Explicit zipball or bundle URL
    if explicit and (explicit.endswith(".zip") or "zipball" in explicit or explicit.endswith(".json")):
        pkg_root = Path(__file__).resolve().parent.parent
        res = sync_from_source(
            NinaConfig(provider=cfg.provider, update_source=explicit, workdir=cfg.workdir),
            pkg_root,
        )
        after = _read_installed_version()
        return {
            "ok": True,
            "mode": "archive",
            "source": explicit,
            "before_version": before,
            "after_version": after,
            "output": f"Synced {res.get('updated_count', 0)} file(s) from {explicit}.",
        }

    # 3. Auto-detected local git checkout (most common developer / push-then-update path)
    if not explicit:
        repo = _discover_local_repo(cfg)
        if repo is not None:
            git_out = "Already up to date."
            has_remote = subprocess.run(
                ["git", "remote"],
                cwd=str(repo),
                capture_output=True,
                text=True,
                timeout=5,
            )
            if has_remote.returncode == 0 and has_remote.stdout.strip():
                dirty = subprocess.run(
                    ["git", "status", "--porcelain"],
                    cwd=str(repo),
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if dirty.returncode == 0 and dirty.stdout.strip():
                    git_out = "Local git tree has uncommitted changes; skipped git pull and refreshed editable package."
                else:
                    pull = subprocess.run(
                        ["git", "pull", "--ff-only"],
                        cwd=str(repo),
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    if pull.returncode != 0:
                        raise RuntimeError(f"git pull failed in {repo}: {(pull.stderr or pull.stdout).strip()}")
                    git_out = pull.stdout.strip() or "Already up to date."

            if not compileall.compile_dir(str(repo / "nina_pkg" / "nina"), quiet=1):
                raise RuntimeError("Post-pull Python syntax verification failed.")

            relinked = False
            if not _is_editable_match(repo):
                _install_local_editable(repo)
                relinked = True

            after = _read_installed_version()
            note = f"{git_out} (relinked active venv to {repo / 'nina_pkg'})" if relinked else git_out
            return {
                "ok": True,
                "mode": "git_checkout",
                "source": str(repo),
                "before_version": before,
                "after_version": after,
                "output": note,
            }

    # 4. Git URL (explicit update_source) or PyPI/pipx/pip fallback
    in_pipx = "pipx" in Path(sys.executable).parts
    pipx_bin = shutil.which("pipx")
    if explicit:
        spec = explicit if explicit.startswith("git+") or "://" not in explicit else f"git+{explicit}"
        if "subdirectory=" not in spec and spec.startswith("git+"):
            spec = f"{spec}#egg=nina-agent[tui]&subdirectory=nina_pkg"
    else:
        default_repo = os.environ.get("NINA_REPO_URL", "https://github.com/brusnyak/nina.git").strip()
        spec = (
            f"git+{default_repo}@main#egg=nina-agent[tui]&subdirectory=nina_pkg"
            if os.environ.get("NINA_INSTALL_CHANNEL") == "main"
            else "nina-agent[tui]"
        )

    if in_pipx and pipx_bin:
        cmd = [pipx_bin, "install", "--force", spec] if explicit else [pipx_bin, "upgrade", "nina-agent"]
        mode = "pipx"
    else:
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", spec]
        mode = "pip"

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "Update command failed").strip()
        raise RuntimeError(detail[-1200:])

    after = _read_installed_version()
    return {
        "ok": True,
        "mode": mode,
        "source": spec,
        "before_version": before,
        "after_version": after,
        "output": (proc.stdout or "").strip() or f"Updated via {mode} ({spec}).",
    }
