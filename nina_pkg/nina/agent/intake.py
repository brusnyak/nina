"""Offline proposal sources. Sources never approve or write queue state."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
import subprocess
import sys

GATE = "python3 -B -m pytest -q -p no:cacheprovider tests"


def from_overseer(findings_path: str | Path, since: float = 0) -> list[dict]:
    path = Path(findings_path).expanduser()
    if ".env" in path.name:
        raise ValueError("environment files are not intake sources")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    proposals, seen = [], set()
    for line in lines:
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                continue
            if not all(isinstance(row.get(k), str) for k in
                       ("check", "session", "severity", "what", "should", "evidence")):
                continue
            if row["severity"].lower() not in {"medium", "high", "critical"}:
                continue
            timestamp = row.get("timestamp", row.get("ts"))
            if timestamp is not None:
                stamp = (float(timestamp) if isinstance(timestamp, (int, float))
                         else datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp())
                if stamp < since:
                    continue
            if "/bench-" in row["session"] or row["check"] == "benchmark":
                continue
            key = json.dumps([row["check"], row["session"]])
            if key in seen:
                continue
            seen.add(key)
            should = row["should"].strip()
            acceptance = should if should.startswith("cmd: ") and should[5:].strip() else "needs owner verification"
            proposals.append(dict(title=row["what"], acceptance=acceptance,
                                  provenance="overseer:" + row["evidence"], priority=0,
                                  dedupe_key="overseer:" + key))
        except (ValueError, TypeError):
            continue
    return proposals


def from_repo(path: str | Path) -> list[dict]:
    root = Path(path).resolve()
    cwd = root / "nina_pkg" if (root / "nina_pkg" / "tests").is_dir() else root
    if not (cwd / "tests").is_dir():
        return []
    branch = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root,
                            capture_output=True, text=True, timeout=10)
    if branch.returncode:
        return []
    acceptance = "cmd: " + GATE
    try:
        gate = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q",
                               "-p", "no:cacheprovider", "tests"], cwd=cwd,
                              capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        failed = True
    else:
        err_text = str(getattr(gate, "stderr", "") or "") + "\n" + str(getattr(gate, "stdout", "") or "")
        if gate.returncode != 0 and "No module named pytest" in err_text:
            try:
                ugate = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"],
                                       cwd=cwd, capture_output=True, text=True, timeout=120)
                failed = ugate.returncode != 0
            except subprocess.TimeoutExpired:
                failed = True
            acceptance = "cmd: python3 -B -m unittest discover -s tests"
        else:
            failed = gate.returncode != 0
    if not failed:
        return []
    key = hashlib.sha256(str(root).encode()).hexdigest()
    return [dict(title="fix failing tests", acceptance=acceptance,
                 provenance=f"repo:{cwd}:{branch.stdout.strip()}", priority=0,
                 dedupe_key=f"repo:{key}:{branch.stdout.strip()}")]


def from_backlog_tickets(vault) -> list[dict]:
    if vault is None:
        return []
    proposals: list[dict] = []
    try:
        items = vault.list_backlog()
    except Exception:
        return []
    for item in items:
        if not isinstance(item, dict) or item.get("status") not in {"queued", "blocked"}:
            continue
        tid = str(item.get("id") or "")
        title = str(item.get("title") or "").strip()
        if not tid or not title:
            continue
        acceptance = str(item.get("acceptance_criteria") or "needs owner verification").strip()
        proposals.append(
            dict(
                title=title[:180],
                acceptance=acceptance if acceptance.startswith("cmd: ") else "needs owner verification",
                provenance=f"backlog:{tid}",
                priority=int(item.get("priority") or 0),
                dedupe_key=f"backlog:{tid}",
            )
        )
    return proposals[:5]


def from_vault_failures(vault, min_count: int = 2) -> list[dict]:
    if vault is None:
        return []
    try:
        ev = vault.eval_summary(limit=25)
    except Exception:
        return []
    flags = ev.get("recent_flags") or {}
    proposals: list[dict] = []
    for flag, count in sorted(flags.items(), key=lambda kv: -int(kv[1] or 0)):
        if int(count or 0) < min_count:
            continue
        proposals.append(
            dict(
                title=f"investigate recurring '{flag}' episode flag ({count}x)",
                acceptance="needs owner verification",
                provenance=f"vault_eval:{flag}:{count}",
                priority=1,
                dedupe_key=f"vault_eval:{flag}",
            )
        )
    return proposals[:3]


def collect(store, proposals) -> int:
    added = 0
    for proposal in proposals:
        if added >= 5:
            break
        if store.propose(**proposal) is not None:
            added += 1
    store.trim_proposals(20)
    return added


def run_intake(store, workdir: str | Path, findings_path=None, vault=None) -> int:
    findings = Path.home() / ".overseer" / "findings.jsonl" if findings_path is None else findings_path
    gathered = (
        from_overseer(findings, since=0)
        + from_repo(workdir)
        + from_backlog_tickets(vault)
        + from_vault_failures(vault)
    )
    return collect(store, gathered)
