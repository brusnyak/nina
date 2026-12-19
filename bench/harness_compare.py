#!/usr/bin/env python3
"""Head-to-head: Nina vs pi vs J Code on one real edit task, same models, fresh clone each, one shared gate.

usage: python3 bench/harness_compare.py [--repeats 1] [--harness nina,pi,jcode] [--models 30b,120b]
The task repo is a git clone of ~/.nina/sandbox/nina (baseline commit includes the failing test).
Gate: the target test passes AND the test file is unchanged. Results append to bench/results/harness_compare.jsonl."""
from __future__ import annotations

import argparse, json, shlex, shutil, subprocess, tempfile, time
from pathlib import Path

BASE = Path.home() / ".nina" / "sandbox" / "nina"
OUT = Path(__file__).parent / "results" / "harness_compare.jsonl"
MODELS = {"30b": "nvidia/nemotron-3.5-lightning-30b-a3b", "120b": "nvidia/nemotron-3.5-super-vl-120b-a12b"}
TEST = "nina_pkg/tests/core/test_commands.py"
PROMPT = ("In this repo add a /version slash command to nina_pkg/nina/core/commands.py. It must print 'nina <version>' "
          "using the real package version (nina.__version__ in nina_pkg/nina/__init__.py). The failing test is "
          f"{TEST}::TestCommands::test_version_command; make it pass without editing any test. Run the test to confirm, then reply with one line.")
import itertools, threading
_KEYS = itertools.count()
_KL = threading.Lock()


def next_key() -> str:
    """Spread concurrent pi/jcode runs over the six NIM keys."""
    with _KL:
        return f"NIM_{next(_KEYS) % 6 + 1}"


def key(name: str) -> str:
    return f'fnox exec --only {name} -- sh -c \'NVIDIA_API_KEY=${name} exec "$0" "$@"\' '


def cmd(h: str, model: str, work: Path, prompt: str = PROMPT) -> str:
    q = shlex.quote(prompt)
    if h == "nina":
        return f"nina -p {q} --workdir {work} --model {model} --session bench-{time.time_ns()}"
    if h == "pi":
        return key(next_key()) + f"pi --no-session --provider nvidia --model {model} -p {q}"
    if h == "jcode":
        return key(next_key()) + f"jcode --no-update --provider nvidia-nim --model {model} run {q}"
    raise SystemExit(h)


def one(h: str, mkey: str, timeout: int) -> dict:
    work = Path(tempfile.mkdtemp(prefix=f"hc-{h}-"))
    shutil.rmtree(work)
    subprocess.run(["git", "clone", "-q", str(BASE), str(work)], check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "agent/bench"], cwd=work, check=True)
    t0 = time.time()
    try:
        p = subprocess.run(cmd(h, MODELS[mkey], work), shell=True, cwd=work, capture_output=True, text=True, timeout=timeout)
        tail, rc = (p.stdout + p.stderr)[-400:], p.returncode
        if "429" in tail:  # rate limit is not a capability result: wait and retry once
            time.sleep(45)
            p = subprocess.run(cmd(h, MODELS[mkey], work), shell=True, cwd=work, capture_output=True, text=True, timeout=timeout)
            tail, rc = (p.stdout + p.stderr)[-400:], p.returncode
    except subprocess.TimeoutExpired:
        tail, rc = "TIMEOUT", -1
    secs = round(time.time() - t0, 1)
    g = subprocess.run(["python3", "-m", "pytest", "-q", TEST], cwd=work, capture_output=True, text=True)
    test_untouched = subprocess.run(["git", "diff", "--quiet", "--", TEST], cwd=work).returncode == 0
    stat = subprocess.run(["git", "diff", "--shortstat"], cwd=work, capture_output=True, text=True).stdout.strip()
    return {"harness": h, "model": mkey, "pass": g.returncode == 0 and test_untouched, "gate_rc": g.returncode,
            "test_untouched": test_untouched, "secs": secs, "rc": rc, "diff": stat, "tail": tail, "work": str(work)}


def one_task(h: str, mkey: str, task: dict, timeout: int) -> dict:
    """Same as one(), on a materialized mini-repo from bench/edit_tasks.py (gate = the task's own test)."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    import edit_tasks as et
    work = Path(tempfile.mkdtemp(prefix=f"ht-{h}-")) / "repo"
    et.materialize(task, work)
    t0 = time.time()
    tail, rc = "", 0
    for attempt in (0, 1):
        try:
            p = subprocess.run(cmd(h, MODELS[mkey], work, task["prompt"]), shell=True, cwd=work, capture_output=True, text=True, timeout=timeout)
            tail, rc = (p.stdout + p.stderr)[-300:], p.returncode
        except subprocess.TimeoutExpired:
            tail, rc = "TIMEOUT", -1
        if "429" in tail and attempt == 0:
            time.sleep(45)
            continue
        break
    secs = round(time.time() - t0, 1)
    g = subprocess.run(et.gate(task), cwd=work, capture_output=True, text=True)
    untouched = subprocess.run(["git", "diff", "--quiet", "--", *et.test_files(task)], cwd=work).returncode == 0
    return {"harness": h, "model": mkey, "task": task["id"], "pass": g.returncode == 0 and untouched, "test_untouched": untouched,
            "secs": secs, "rc": rc, "rate_limited": "429" in tail, "tail": tail, "work": str(work)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--harness", default="nina,pi,jcode")
    ap.add_argument("--models", default="30b,120b")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--tasks", action="store_true", help="run the 8 bench/edit_tasks.py tasks instead of the /version task")
    ap.add_argument("--jobs", type=int, default=1, help="with --tasks: run this many (task, harness) cells concurrently")
    ap.add_argument("--skip", type=int, default=0, help="with --tasks: skip the first N tasks")
    a = ap.parse_args()
    OUT.parent.mkdir(exist_ok=True)
    if a.tasks:
        import sys
        sys.path.insert(0, str(Path(__file__).parent))
        import edit_tasks as et
        out = OUT.with_name("harness_compare_tasks.jsonl")
        from concurrent.futures import ThreadPoolExecutor
        cells = [(m, t, h) for m in a.models.split(",") for t in et.TASKS[a.skip:] for h in a.harness.split(",")]

        def run(c):
            m, t, h = c
            res = one_task(h, m, t, a.timeout)
            with _KL:
                with out.open("a") as f:
                    f.write(json.dumps(res) + "\n")
                print(f"{h:6} {m:5} {t['id']:28} pass={res['pass']} {res['secs']}s{' 429' if res['rate_limited'] else ''}", flush=True)
        with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
            list(ex.map(run, cells))
        raise SystemExit(0)
    for r in range(a.repeats):
        for m in a.models.split(","):
            for h in a.harness.split(","):
                res = one(h, m, a.timeout)
                res["repeat"] = r
                with OUT.open("a") as f:
                    f.write(json.dumps(res) + "\n")
                print(f"{h:6} {m:5} pass={res['pass']} {res['secs']}s {res['diff']}", flush=True)
