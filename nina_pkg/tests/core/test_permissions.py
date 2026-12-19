from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.permissions import (  # noqa: E402
    ALLOW,
    ASK,
    DENY,
    PermissionRule,
    evaluate,
    evaluate_multi,
)


class TestPermissionRuleValidation(unittest.TestCase):
    def test_valid_effects(self) -> None:
        for effect in (ALLOW, ASK, DENY):
            PermissionRule(action="read", resource="file", effect=effect)

    def test_invalid_effect_raises(self) -> None:
        with self.assertRaises(ValueError):
            PermissionRule(action="read", resource="file", effect="maybe")  # type: ignore[arg-type]


class TestEvaluate(unittest.TestCase):
    def test_last_match_wins(self) -> None:
        rules = [
            PermissionRule(action="read", resource="*", effect=ALLOW),
            PermissionRule(action="read", resource="secret.txt", effect=DENY),
        ]
        self.assertEqual(evaluate(rules, "read", "secret.txt"), DENY)
        self.assertEqual(evaluate(rules, "read", "other.txt"), ALLOW)

    def test_default_ask_when_no_match(self) -> None:
        rules = [PermissionRule(action="write", resource="*", effect=ALLOW)]
        self.assertEqual(evaluate(rules, "read", "file.txt"), ASK)

    def test_wildcards(self) -> None:
        rules = [PermissionRule(action="read", resource="*.log", effect=ALLOW)]
        self.assertEqual(evaluate(rules, "read", "app.log"), ALLOW)
        self.assertEqual(evaluate(rules, "read", "app.txt"), ASK)

    def test_question_mark_wildcard(self) -> None:
        rules = [PermissionRule(action="read", resource="file?.txt", effect=DENY)]
        self.assertEqual(evaluate(rules, "read", "file1.txt"), DENY)
        self.assertEqual(evaluate(rules, "read", "file12.txt"), ASK)

    def test_action_wildcard(self) -> None:
        rules = [PermissionRule(action="*", resource="data.json", effect=ALLOW)]
        self.assertEqual(evaluate(rules, "delete", "data.json"), ALLOW)


class TestEvaluateMulti(unittest.TestCase):
    def test_any_deny_wins(self) -> None:
        rules = [PermissionRule(action="read", resource="*", effect=ALLOW)]
        self.assertEqual(
            evaluate_multi(rules, "read", ["a.txt", "b.txt", "c.txt"]), ALLOW
        )

    def test_deny_precedence(self) -> None:
        rules = [
            PermissionRule(action="read", resource="a.txt", effect=ALLOW),
            PermissionRule(action="read", resource="b.txt", effect=DENY),
        ]
        self.assertEqual(evaluate_multi(rules, "read", ["a.txt", "b.txt"]), DENY)

    def test_ask_precedence_over_allow(self) -> None:
        rules = [
            PermissionRule(action="read", resource="a.txt", effect=ALLOW),
            PermissionRule(action="read", resource="b.txt", effect=ASK),
        ]
        self.assertEqual(evaluate_multi(rules, "read", ["a.txt", "b.txt"]), ASK)

    def test_all_allow(self) -> None:
        rules = [PermissionRule(action="read", resource="*", effect=ALLOW)]
        self.assertEqual(evaluate_multi(rules, "read", ["a.txt", "b.txt"]), ALLOW)

    def test_deny_over_ask(self) -> None:
        rules = [
            PermissionRule(action="read", resource="a.txt", effect=ASK),
            PermissionRule(action="read", resource="b.txt", effect=DENY),
        ]
        self.assertEqual(evaluate_multi(rules, "read", ["a.txt", "b.txt"]), DENY)


if __name__ == "__main__":
    unittest.main()
