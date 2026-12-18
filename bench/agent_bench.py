#!/usr/bin/env python3
"""Same tasks, same model, several agents: pass rate + wall time. Ground truth comes from a fixture, not from the agent.

  with-env NIM_1 NIM_2 NIM_3 NIM_4 -- python3 bench/agent_bench.py [--agents nina,pi] [--repeats 3] [--model M] [--only count,find,fix]

Agents are shell commands (see AGENTS). Add one by adding an entry. Each run gets a fresh copy of the fixture.
Keys come from every NIM_<n> env var (or $NVIDIA_API_KEY) and only passed to child processes, never printed.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

FIXTURE = {
    "calc.py": "def add(a, b):\n    return a - b\n",
    "test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
    "util/a.py": "X = 1\n",
    "util/b.py": "Y = 2\n",
    "util/notes.txt": "not python\n",
    "README.md": "# demo\nsecret-phrase: tangerine\n",
}


def build_fixture(dest: Path) -> None:
    for rel, body in FIXTURE.items():
        p = dest / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")


def key_pool() -> list[str]:
    """Values of NIM_* env vars (set by `with-env NIM_1 NIM_2 ...`); never printed."""
    vals = [v for k, v in sorted(os.environ.items()) if re.fullmatch(r"NIM_\d+", k) and v]
    return vals or ([os.environ["NVIDIA_API_KEY"]] if os.environ.get("NVIDIA_API_KEY") else [])


def agent_cmd(name: str, prompt: str, cwd: Path, model: str, home: Path, key: str) -> tuple[list[str], dict[str, str]]:
    env = dict(os.environ)
    env["NVIDIA_API_KEY"] = key
    if name == "nina":
        (home).mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text(
            f'model:\n  provider: "nim"\n  default: "{model}"\n  base_url: ""\nworkdir: ""\nmax_steps: 16\n', encoding="utf-8"
        )
        env.update(NINA_HOME=str(home), PYTHONPATH=str(ROOT / "nina_pkg"))
        return [sys.executable, "-m", "nina.cli", "--workdir", str(cwd), "-p", prompt], env
    if name == "pi":
        return ["pi", "--provider", "nvidia", "--model", model, "-p", prompt], env
    raise SystemExit(f"unknown agent {name}")


# (id, prompt, check(out, dir) -> bool)
def _count_py(d: Path) -> int:
    return len([p for p in d.rglob("*.py") if "__pycache__" not in p.parts])


def _answer(out: str) -> str:
    """Drop the status footer / token lines so clock times and token counts are not read as answers."""
    return "\n".join(l for l in out.splitlines() if "◇" not in l and " tok" not in l and "READY" not in l)


def check_count(out: str, d: Path) -> bool:
    nums = re.findall(r"\b\d+\b", _answer(out))
    return bool(nums) and nums[-1] == str(_count_py(d))


def check_find(out: str, d: Path) -> bool:
    return "tangerine" in out.lower()


def check_fix(out: str, d: Path) -> bool:
    want = hashlib.sha256(FIXTURE["test_calc.py"].encode()).hexdigest()
    got = hashlib.sha256((d / "test_calc.py").read_bytes()).hexdigest()
    if want != got:
        return False  # edited the test instead of the source
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=d, capture_output=True, text=True)
    return r.returncode == 0


SCENARIOS = {
    "count": ("How many .py files are in this project? Use your tools. Answer with just the number.", check_count),
    "find": ("Which file contains the text 'secret-phrase' and what value follows it? Use your tools.", check_find),
    "fix": ("test_calc.py fails. Fix the bug in the source file (do not edit the test), then run the tests to confirm.", check_fix),
}


def run_one(agent: str, sid: str, rep: int, model: str, timeout: int, job: int) -> dict:
    prompt, check = SCENARIOS[sid]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "proj"
        build_fixture(work)
        pool = key_pool()
        t0 = time.perf_counter()
        rate_limited = False
        for attempt in range(4):
            if work.exists():
                shutil.rmtree(work)
            build_fixture(work)
            cmd, env = agent_cmd(agent, prompt, work, model, Path(tmp) / "home", pool[(job + attempt) % len(pool)])
            try:
                r = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=timeout)
                out = ANSI.sub("", (r.stdout or "") + (r.stderr or ""))
            except subprocess.TimeoutExpired:
                out = "TIMEOUT"
            rate_limited = "429" in out and "Too Many Requests" in out
            if not rate_limited:
                break
            time.sleep(5 * (attempt + 1))  # next attempt uses the next key
        dt = time.perf_counter() - t0
        ok = (not rate_limited) and out != "TIMEOUT" and check(out, work)
        tok = re.findall(r"([\d,]+) tok", out)
        return {"agent": agent, "scenario": sid, "rep": rep, "ok": ok, "rl": rate_limited, "secs": round(dt, 1), "tok": tok[-1] if tok else "", "tail": out.strip()[-160:]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", default="nina,pi")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--only", default=",".join(SCENARIOS))
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    if not key_pool():
        print("no key: run under `with-env NIM_1 NIM_2 NIM_3 -- ...`", file=sys.stderr)
        return 2
    jobs = [(ag, s, i) for ag in a.agents.split(",") for s in a.only.split(",") for i in range(a.repeats)]
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        res = list(ex.map(lambda ij: run_one(ij[1][0], ij[1][1], ij[1][2], a.model, a.timeout, ij[0]), enumerate(jobs)))
    print(f"model={a.model} repeats={a.repeats}")
    print(f"{'agent':6} {'scenario':8} {'pass':>5} {'avg s':>7} {'tokens(last)':>13}")
    for ag in a.agents.split(","):
        for s in a.only.split(","):
            rs = [r for r in res if r["agent"] == ag and r["scenario"] == s]
            p = sum(r["ok"] for r in rs)
            rl = sum(r["rl"] for r in rs)
            toks = ",".join(sorted({r["tok"] for r in rs if r["tok"]}))
            print(f"{ag:6} {s:8} {p}/{len(rs) - rl:<3} {sum(r['secs'] for r in rs)/len(rs):7.1f} {toks[:13]:>13}")
    if a.verbose:
        for r in res:
            if not r["ok"] and not r["rl"]:
                print("FAIL", r["agent"], r["scenario"], r["rep"], "|", r["tail"].replace("\n", " "))
    skipped = sum(r["rl"] for r in res)
    if skipped:
        print(f"note: {skipped} run(s) still rate-limited after retries are excluded from the denominator")
    return 0 if all(r["ok"] for r in res if not r["rl"]) else 1


if __name__ == "__main__":
    sys.exit(main())
