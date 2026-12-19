from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.registry import CORE, Registry
from nina.core.types import Tool


def mk(name: str, desc: str = "d", tags: tuple[str, ...] = ()) -> Tool:
    return Tool(name=name, description=desc, schema={"type": "object", "properties": {}}, run=lambda c, a: {"ok": True}, tags=tags)


def reg_with_core() -> Registry:
    r = Registry()
    for n in CORE:
        r.register(mk(n, f"core {n}"))
    r.register(mk("tool_search", "Find more tools."))
    r.register(mk("vault_query", "Search the long-term memory vault for facts.", ("memory",)))
    r.register(mk("page_fetch", "Fetch a web page as markdown.", ("web", "network")))
    return r


def names(decls):
    return [d["function"]["name"] for d in decls]


class TestRegistry(unittest.TestCase):
    def test_core_is_exactly_ten(self) -> None:
        self.assertEqual(len(CORE), 10)
        self.assertIn("todo", CORE)

    def test_declarations_default_is_core_plus_search(self) -> None:
        r = reg_with_core()
        got = names(r.declarations(set()))
        self.assertEqual(set(got), set(CORE) | {"tool_search"})

    def test_search_finds_by_description_and_tag(self) -> None:
        r = reg_with_core()
        self.assertEqual([t.name for t in r.search("memory")], ["vault_query"])
        self.assertEqual([t.name for t in r.search("fetch page")], ["page_fetch"])

    def test_search_excludes_core_and_empty_lists_all_noncore(self) -> None:
        r = reg_with_core()
        self.assertEqual({t.name for t in r.search("")}, {"vault_query", "page_fetch"})
        self.assertEqual(r.search("core fs_read"), [])

    def test_loaded_tool_appears_in_declarations(self) -> None:
        r = reg_with_core()
        self.assertIn("vault_query", names(r.declarations({"vault_query"})))

    def test_plugin_dir_adds_tool_and_bad_plugin_is_collected_not_raised(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "good.py").write_text(
                "from nina.core.types import Tool\nTOOLS=[Tool('hello','Say hello.',{'type':'object','properties':{}},lambda c,a:{'ok':True})]\n"
            )
            (Path(d) / "bad.py").write_text("raise RuntimeError('boom')\n")
            r = reg_with_core()
            r.load_plugins([Path(d), Path(d) / "missing"])
            self.assertIsNotNone(r.get("hello"))
            self.assertEqual(len(r.errors), 1)
            self.assertIn("bad.py", r.errors[0])

    def test_declarations_token_budget(self) -> None:
        self.assertLess(len(json.dumps(reg_with_core().declarations(set()))), 6000)


if __name__ == "__main__":
    unittest.main()
