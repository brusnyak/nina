from pathlib import Path
import json
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nina.core.goals import GoalStore


def test_proposal_lifecycle(tmp_path):
    s = GoalStore(tmp_path / 'goals.db')
    args = dict(title='fix tests', acceptance='cmd: python3 -m unittest', provenance='repo', priority=1, dedupe_key='one')
    gid = s.propose(**args)
    assert s.propose(**args) is None
    assert s.lease(100, 10) is None
    s.approve(gid)
    assert s.lease(100, 10)['id'] == gid
    other = s.propose(**dict(args, dedupe_key='two'))
    s.reject(other, 'not needed')
    assert s.get(other)['blocker'] == 'not needed'
    with pytest.raises(ValueError):
        s.approve(other)
    assert s.propose(**dict(args, dedupe_key='two')) is None


def test_findings_and_caps(tmp_path):
    import json
    from nina.core.intake import from_overseer, collect
    path = tmp_path / 'findings.jsonl'
    rows = [dict(check=str(i), session='s', severity='medium', what='fix tests',
                 should='cmd: python3 -m unittest', evidence='log') for i in range(30)]
    path.write_text('\n'.join(json.dumps(r) for r in rows) + '\ninvalid\n')
    proposals = from_overseer(path, since=0)
    assert len(proposals) == 30
    assert proposals[0]['provenance'] == 'overseer:log'
    s = GoalStore(tmp_path / 'db')
    for _ in range(6):
        assert collect(s, proposals) <= 5
    assert len(s.proposals()) == 20
    assert s.get(1)['blocker'] == 'stale'


@pytest.mark.parametrize('word', ['send', 'post', 'email', 'deploy', 'install', 'buy', 'push'])
def test_outbound_requires_explicit_owner(tmp_path, word):
    s = GoalStore(tmp_path / 'db')
    gid = s.propose(word + ' update', 'needs owner verification', 'owner', 0, word)
    assert s.get(gid)['needs_owner'] == 1
    with pytest.raises(ValueError):
        s.approve(gid)
    assert s.lease(1, 1) is None
    s.approve(gid, yes_outbound=True)
    assert s.lease(1, 1)['id'] == gid


def test_rejected_cannot_be_released(tmp_path):
    s = GoalStore(tmp_path / 'db')
    gid = s.propose('fix', 'verify', 'owner', 0, 'key')
    with pytest.raises(ValueError):
        s.release(gid)
    s.reject(gid, 'no')
    with pytest.raises(ValueError):
        s.release(gid)
    assert s.lease(999999, 10) is None


def test_model_visible_tools_have_no_decisions(tmp_path):
    from nina.core.__main__ import build
    reg, ctx = build(tmp_path, tmp_path, False)
    declarations = reg.declarations(ctx.loaded)
    assert declarations
    assert all(not any(word in t['function']['name'] for word in ('approve', 'reject'))
               for t in declarations)
    assert reg.get('approve') is None
    assert reg.get('reject') is None


def test_cli_decisions(tmp_path):
    from core.test_goals_cli import run
    s = GoalStore(tmp_path / 'goals.db')
    gid = s.propose('deploy update', 'verify', 'owner', 0, 'key')
    base = ('--home', str(tmp_path), '--workdir', str(tmp_path))
    assert run(*base, '--proposals')[0] == 0
    assert run(*base, '--approve', str(gid))[0] == 2
    assert run(*base, '--approve', str(gid), '--yes-outbound')[0] == 0
    other = s.propose('fix', 'verify', 'owner', 0, 'other')
    assert run(*base, '--reject', str(other), '--reason', 'unneeded')[0] == 0
    assert s.get(other)['blocker'] == 'unneeded'


def test_migration_preserves_existing_rows(tmp_path):
    import sqlite3
    path = tmp_path / 'db'
    # Build the pre-M4 schema without relying on migration implementation.
    with sqlite3.connect(path) as c:
        c.execute("""CREATE TABLE goals (
            id INTEGER PRIMARY KEY, title TEXT, acceptance TEXT, status TEXT,
            priority INTEGER, provenance TEXT, next_action TEXT, attempts INTEGER,
            blocker TEXT, due_ts REAL, lease_until REAL, evidence TEXT)""")
        c.execute("INSERT INTO goals (id,title,acceptance,status,priority,provenance,attempts) VALUES (1,'old','a','open',0,'p',0)")
    s = GoalStore(path)
    assert s.get(1)['needs_owner'] == 0
    assert s.lease(1, 1)['title'] == 'old'
    assert GoalStore(path).get(1)['status'] == 'leased'


def test_front_flags_forward(monkeypatch):
    from nina import cli
    calls = []
    monkeypatch.setattr(cli, 'run_core', lambda argv: calls.append(argv) or 0)
    assert cli.main(['--approve', '12', '--yes-outbound']) == 0
    assert '--approve' in calls[0] and '12' in calls[0] and '--yes-outbound' in calls[0]


def test_repo_gate(tmp_path, monkeypatch):
    from nina.core.intake import from_repo
    from types import SimpleNamespace
    (tmp_path / 'tests').mkdir()
    calls = []
    def run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0 if argv[0] == 'git' else 1, stdout='topic\n')
    monkeypatch.setattr('nina.core.intake.subprocess.run', run)
    p = from_repo(tmp_path)
    assert p[0]['title'] == 'fix failing tests'
    assert p[0]['acceptance'] == 'cmd: python3 -B -m pytest -q -p no:cacheprovider tests'
    assert '-B' in calls[1]


def test_findings_filter_and_since(tmp_path):
    import json
    from nina.core.intake import from_overseer
    row = dict(check='gate', session='one', severity='high', what='fix',
               should='look at output', evidence='file:1', ts=100)
    path = tmp_path / 'findings.jsonl'
    path.write_text('\n'.join(json.dumps(r) for r in [
        row, row, dict(row, severity='low', session='two'), {}, [],
        dict(row, ts=1, session='old')]))
    proposals = from_overseer(path, since=50)
    assert len(proposals) == 1
    assert proposals[0]['acceptance'] == 'needs owner verification'
    assert from_overseer(tmp_path / 'absent', since=0) == []


def test_idle_cli_calls_intake_before_lease(tmp_path, monkeypatch):
    from core.test_goals_cli import run
    from nina.core import intake
    calls = []
    def collect(store, workdir):
        calls.append(workdir)
        store.propose('noticed', 'needs owner verification', 'fixture', 0, 'idle')
    monkeypatch.setattr(intake, 'run_intake', collect)
    rc, out = run('--home', str(tmp_path), '--workdir', str(tmp_path), '--idle-once')
    assert rc == 0 and 'idle' in out
    assert calls == [tmp_path]
    assert len(GoalStore(tmp_path / 'goals.db').proposals()) == 1


class TestBenchNoise:
    def test_benchmark_sessions_are_not_proposed(self):
        import tempfile
        from nina.core.intake import from_overseer
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.jsonl"
            base = dict(severity="high", what="w", should="s", evidence="e")
            p.write_text("\n".join(json.dumps(r) for r in [
                dict(base, check="success-without-check", session="/x/sessions/bench-1.jsonl"),
                dict(base, check="benchmark", session="/x/results/h.jsonl"),
                dict(base, check="stopped", session="/x/sessions/main.jsonl")]))
            got = from_overseer(p)
        assert [g["dedupe_key"] for g in got] == ["overseer:" + json.dumps(["stopped", "/x/sessions/main.jsonl"])]
