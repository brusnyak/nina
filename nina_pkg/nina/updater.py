"""Self-contained `nina update` — pulls via git or remote zipball with syntax verification."""
from __future__ import annotations

import compileall
import io
import json
import posixpath
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .config import NinaConfig


def _safe_extract_zip(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extract zip members only if every resolved path stays inside dest (zip-slip guard)."""
    dest_resolved = dest.resolve()
    for member in zf.infolist():
        target = Path(posixpath.normpath(member.filename))
        # Reject absolute paths, drive-letter paths (Windows "C:/..."), and any member
        # whose normalized path resolves outside the destination directory (zip-slip).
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


def sync_from_source(cfg: NinaConfig, target_dir: Path) -> dict[str, object]:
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

    req = urllib.request.Request(source, headers={"User-Agent": "nina-updater/0.3"})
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
