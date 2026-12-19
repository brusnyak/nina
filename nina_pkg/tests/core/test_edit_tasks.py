from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
BENCH = REPO / "bench" / "edit_tasks.py"

spec = importlib.util.spec_from_file_location("edit_tasks_for_tests", BENCH)
edit_tasks = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(edit_tasks)


def task_tests(task: dict) -> list[str]:
    return [p for p in task["files"] if Path(p).name.startswith("test_")]


class TestTasks(unittest.TestCase):
    def test_sixteen_tasks_with_unique_ids(self) -> None:
        self.assertEqual(len(edit_tasks.TASKS), 16)
        ids = [task["id"] for task in edit_tasks.TASKS]
        self.assertEqual(len(set(ids)), 16)

    def test_task_shape(self) -> None:
        for task in edit_tasks.TASKS:
            with self.subTest(task=task["id"]):
                for key in ("id", "prompt", "files", "solution", "test"):
                    self.assertIn(key, task)

                prompt = task["prompt"].strip()
                self.assertTrue(prompt)
                sentences = [s for s in re.split(r"[.!?](?=\s|$)", prompt) if s.strip()]
                self.assertTrue(1 <= len(sentences) <= 3, f"{task['id']}: {len(sentences)} sentences")

                self.assertTrue(3 <= len(task["files"]) <= 5, f"{task['id']}: {len(task['files'])} files")
                total_lines = sum(len(content.splitlines()) for content in task["files"].values())
                self.assertTrue(30 <= total_lines <= 150, f"{task['id']}: {total_lines} lines")

                self.assertIn(task["test"], task["files"])
                self.assertTrue(task["test"].startswith("test_"))
                self.assertEqual(task_tests(task), [task["test"]])

                self.assertTrue(set(task["solution"]))
                self.assertLessEqual(set(task["solution"]), set(task["files"]))
                self.assertFalse(set(task["solution"]) & set(task_tests(task)))

                for path, content in task["files"].items():
                    self.assertTrue(content.strip(), f"{task['id']}: empty {path}")
                    self.assertTrue(content.endswith("\n"), f"{task['id']}: no newline in {path}")

    def test_mix_covers_all_requested_categories(self) -> None:
        ids = " ".join(task["id"] for task in edit_tasks.TASKS).lower()
        for needle in ("off_by_one", "default_argument", "cli_flag", "export",
                       "rename", "regex", "empty", "string_format",
                       "slash", "default", "dataclass", "serializer",
                       "path", "none", "import"):
            self.assertIn(needle, ids)

    def test_new_tasks_exercise_double_quoted_dicts_and_lambdas(self) -> None:
        registry = next(t for t in edit_tasks.TASKS if "slash" in t["id"])
        source = registry["files"]["commands.py"]
        self.assertIn('"help": lambda', source)
        self.assertIn('"quit": lambda', source)
        self.assertIn('"version": lambda', registry["solution"]["commands.py"])
        self.assertIn('ALIASES = {"?": "help", "exit": "quit"}', source)

    def test_gate_returns_argv_list(self) -> None:
        for task in edit_tasks.TASKS:
            argv = edit_tasks.gate(task)
            self.assertIsInstance(argv, list)
            self.assertTrue(argv)
            self.assertTrue(all(isinstance(part, str) for part in argv))
            self.assertIn("-m", argv)
            self.assertIn("pytest", argv)
            self.assertIn(task["test"], argv)


class TestMaterialize(unittest.TestCase):
    def test_materialize_writes_files_and_git_baseline_on_agent_bench_branch(self) -> None:
        task = edit_tasks.TASKS[0]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "repo"
            returned = edit_tasks.materialize(task, dest)
            self.assertEqual(Path(returned), dest)
            for rel, content in task["files"].items():
                self.assertEqual((dest / rel).read_text(encoding="utf-8"), content)
            branch = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=dest, capture_output=True, text=True, check=True,
            ).stdout.strip()
            self.assertEqual(branch, "agent/bench")
            status = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=dest, capture_output=True, text=True, check=True,
            ).stdout.strip()
            self.assertEqual(status, "")
            subject = subprocess.run(
                ["git", "log", "-1", "--format=%s"],
                cwd=dest, capture_output=True, text=True, check=True,
            ).stdout.strip()
            self.assertEqual(subject, "baseline")


class TestSolve(unittest.TestCase):
    def test_solve_writes_solution_and_leaves_tests_alone(self) -> None:
        task = edit_tasks.TASKS[0]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "repo"
            edit_tasks.materialize(task, dest)
            tests = task_tests(task)
            before = {p: (dest / p).read_text(encoding="utf-8") for p in tests}
            edit_tasks.solve(task, dest)
            for rel, content in task["solution"].items():
                self.assertEqual((dest / rel).read_text(encoding="utf-8"), content)
            for path, content in before.items():
                self.assertEqual((dest / path).read_text(encoding="utf-8"), content)

    def test_solve_refuses_solution_that_edits_test_files(self) -> None:
        task = dict(edit_tasks.TASKS[0])
        task["solution"] = {task["test"]: "def test_x():\n    assert True\n"}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                edit_tasks.solve(task, Path(tmp))


class TestCheckMode(unittest.TestCase):
    @unittest.skipIf(importlib.util.find_spec("pytest") is None, "pytest not installed")
    def test_check_mode_is_red_at_baseline_and_green_after_solve_for_all_16(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(BENCH), "--check"],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=240,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for task in edit_tasks.TASKS:
            self.assertIn(f"ok   {task['id']}", proc.stdout)
        self.assertIn("16/16 tasks passed check", proc.stdout)


if __name__ == "__main__":
    unittest.main()
