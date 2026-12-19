#!/usr/bin/env python3
"""Eight small, realistic edit tasks for comparing coding agents (stdlib only).

Each task is a tiny Python mini-repo (3-5 files, 30-150 lines) containing one
realistic bug or missing small feature. ``files`` holds the baseline repo
(including the failing test file that is the gate); ``solution`` holds only
the source files that make the gate pass, never test files.

API:
    TASKS                       list of task dicts
    materialize(task, dest)     write files + git init + baseline commit on agent/bench
    gate(task)                  argv list to run the gate (cwd = materialized repo)
    solve(task, dest)           write the reference solution into dest
    python3 bench/edit_tasks.py --check
                                materialize every task in a temp dir, assert the gate is
                                RED at baseline, solve(), assert GREEN and test files unchanged
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

BRANCH = "agent/bench"
BASELINE_MSG = "baseline"


TASKS: list[dict[str, Any]] = [
    {
        "id": "off_by_one_pagination",
        "prompt": (
            "When our list endpoint has 11 items with a page size of 10 it only reports 1 page, "
            "so clients never fetch the last item. Please make the pagination totals match what "
            "a client actually receives."
        ),
        "test": "test_pagination.py",
        "files": {
            "README.md": r"""# pagination

`list_response(items, page=1, page_size=10)` returns the page items plus the total page count.

A partial last page still counts as a page.
""",
            "pagination.py": r'''"""Page slices for list endpoints."""

DEFAULT_PAGE_SIZE = 10


def page_count(total_items, page_size=DEFAULT_PAGE_SIZE):
    """Number of pages needed to hold total_items."""
    if total_items <= 0:
        return 0
    return total_items // page_size


def page_slice(items, page, page_size=DEFAULT_PAGE_SIZE):
    """Return the items on a 1-based page."""
    start = (page - 1) * page_size
    return items[start:start + page_size]
''',
            "api.py": r'''"""Tiny paginated collection API used by the tests."""

from pagination import DEFAULT_PAGE_SIZE, page_count, page_slice


def list_response(items, page=1, page_size=DEFAULT_PAGE_SIZE):
    """Build the JSON-ready paginated response for one page."""
    return {
        "items": page_slice(items, page, page_size),
        "page": page,
        "pages": page_count(len(items), page_size),
    }
''',
            "test_pagination.py": r'''import pagination
from api import list_response


def test_page_count_exact_multiple():
    assert pagination.page_count(10, 10) == 1


def test_page_count_partial_last_page():
    assert pagination.page_count(11, 10) == 2


def test_page_count_empty():
    assert pagination.page_count(0, 10) == 0


def test_list_response_reports_pages():
    resp = list_response(list(range(11)), page=2)
    assert resp["items"] == [10]
    assert resp["pages"] == 2
''',
        },
        "solution": {
            "pagination.py": r'''"""Page slices for list endpoints."""

DEFAULT_PAGE_SIZE = 10


def page_count(total_items, page_size=DEFAULT_PAGE_SIZE):
    """Number of pages needed to hold total_items."""
    if total_items <= 0:
        return 0
    return (total_items + page_size - 1) // page_size


def page_slice(items, page, page_size=DEFAULT_PAGE_SIZE):
    """Return the items on a 1-based page."""
    start = (page - 1) * page_size
    return items[start:start + page_size]
''',
        },
    },
    {
        "id": "wrong_default_argument",
        "prompt": (
            "Everything in the ledger is supposed to default to USD, but amounts show € when "
            "nobody passes a currency. Please fix the defaults so totals and receipts come out "
            "in dollars by default."
        ),
        "test": "test_ledger.py",
        "files": {
            "README.md": r"""# ledger

Amounts are integer cents. The ledger's default currency is USD; pass a currency code to override.
""",
            "ledger.py": r'''"""Expense ledger helpers."""

CURRENCIES = {"USD": "$", "EUR": "€", "GBP": "£"}


def format_amount(cents, currency="EUR"):
    """Format integer cents in the given currency."""
    symbol = CURRENCIES[currency]
    return f"{symbol}{cents / 100:.2f}"


def total(entries, currency="EUR"):
    """Sum integer-cent entries and format the result."""
    return format_amount(sum(entries), currency)
''',
            "receipts.py": r'''"""Receipt line rendering."""

from ledger import format_amount


def render_line(item, cents, currency="USD"):
    """Render one receipt line."""
    return f"{item:<12} {format_amount(cents, currency)}"
''',
            "test_ledger.py": r'''from ledger import format_amount, total
from receipts import render_line


def test_default_currency_is_usd():
    assert format_amount(1250) == "$12.50"


def test_total_uses_default_currency():
    assert total([100, 250]) == "$3.50"


def test_explicit_currency_still_works():
    assert format_amount(500, "EUR") == "€5.00"


def test_receipt_line_defaults_to_usd():
    assert render_line("tea", 350).endswith("$3.50")
''',
        },
        "solution": {
            "ledger.py": r'''"""Expense ledger helpers."""

CURRENCIES = {"USD": "$", "EUR": "€", "GBP": "£"}


def format_amount(cents, currency="USD"):
    """Format integer cents in the given currency."""
    symbol = CURRENCIES[currency]
    return f"{symbol}{cents / 100:.2f}"


def total(entries, currency="USD"):
    """Sum integer-cent entries and format the result."""
    return format_amount(sum(entries), currency)
''',
        },
    },
    {
        "id": "missing_cli_flag",
        "prompt": (
            "I tried 'wc_cli.py sample.txt -l' like the README shows and argparse rejects it as "
            "an unrecognized argument. Can you make line counting work through -l and --lines "
            "without breaking the existing flags?"
        ),
        "test": "test_cli.py",
        "files": {
            "README.md": r"""# wordcount

Count lines, words or characters in a text file.

    python3 wc_cli.py FILE [-l|--lines] [-w|--words] [-c|--chars]

With no flag it prints the word count.
""",
            "wordcount.py": r'''"""Text statistics used by the command line tool."""


def count_lines(text):
    return len(text.splitlines())


def count_words(text):
    return len(text.split())


def count_chars(text):
    return len(text)
''',
            "wc_cli.py": r'''"""Command line interface for the text counter."""

import argparse

import wordcount


def build_parser():
    parser = argparse.ArgumentParser(prog="wordcount")
    parser.add_argument("file", help="input text file")
    parser.add_argument("-w", "--words", action="store_true", help="count words (default)")
    parser.add_argument("-c", "--chars", action="store_true", help="count characters")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    with open(args.file, encoding="utf-8") as fh:
        text = fh.read()
    if args.chars:
        print(wordcount.count_chars(text))
    else:
        print(wordcount.count_words(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
''',
            "test_cli.py": r'''import subprocess
import sys
from pathlib import Path

CLI = Path(__file__).resolve().parent / "wc_cli.py"
SAMPLE = "alpha beta\ngamma delta\n"


def run_cli(tmp_path, *args):
    path = tmp_path / "sample.txt"
    path.write_text(SAMPLE, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(CLI), str(path), *args],
        capture_output=True,
        text=True,
    )


def test_lines_short_flag(tmp_path):
    proc = run_cli(tmp_path, "-l")
    assert proc.returncode == 0
    assert proc.stdout.strip() == "2"


def test_lines_long_flag(tmp_path):
    proc = run_cli(tmp_path, "--lines")
    assert proc.returncode == 0
    assert proc.stdout.strip() == "2"


def test_words_still_work(tmp_path):
    proc = run_cli(tmp_path, "-w")
    assert proc.returncode == 0
    assert proc.stdout.strip() == "4"


def test_chars_still_work(tmp_path):
    proc = run_cli(tmp_path, "-c")
    assert proc.returncode == 0
    assert proc.stdout.strip() == str(len(SAMPLE))
''',
        },
        "solution": {
            "wc_cli.py": r'''"""Command line interface for the text counter."""

import argparse

import wordcount


def build_parser():
    parser = argparse.ArgumentParser(prog="wordcount")
    parser.add_argument("file", help="input text file")
    parser.add_argument("-l", "--lines", action="store_true", help="count lines")
    parser.add_argument("-w", "--words", action="store_true", help="count words (default)")
    parser.add_argument("-c", "--chars", action="store_true", help="count characters")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    with open(args.file, encoding="utf-8") as fh:
        text = fh.read()
    if args.lines:
        print(wordcount.count_lines(text))
    elif args.chars:
        print(wordcount.count_chars(text))
    else:
        print(wordcount.count_words(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
''',
        },
    },
    {
        "id": "add_function_and_export",
        "prompt": (
            "textkit needs a slug helper: slugify(text) should lowercase the text, replace runs "
            "of spaces or punctuation with single hyphens, and trim leading or trailing hyphens. "
            "Add it so 'from textkit import slugify' and textkit.__all__ both work."
        ),
        "test": "test_textkit.py",
        "files": {
            "textkit/__init__.py": r'''"""Small text helpers."""

from .casing import title_case
from .summary import truncate

__all__ = ["title_case", "truncate"]
''',
            "textkit/casing.py": r'''"""Casing helpers."""


def title_case(text):
    return " ".join(word.capitalize() for word in text.split())
''',
            "textkit/summary.py": r'''"""Summary helpers."""


def truncate(text, limit=20):
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."
''',
            "test_textkit.py": r'''import textkit


def test_title_case_existing():
    assert textkit.title_case("hello world") == "Hello World"


def test_truncate_existing():
    assert textkit.truncate("abcdefghij", 8) == "abcde..."


def test_slugify_basic():
    assert textkit.slugify("Hello, World!") == "hello-world"


def test_slugify_collapses_spaces_and_punctuation():
    assert textkit.slugify("  Multi   Space -- Test  ") == "multi-space-test"


def test_slugify_exported_in_all():
    assert "slugify" in textkit.__all__
    assert textkit.slugify("A B") == "a-b"


def test_slugify_importable():
    from textkit import slugify
    assert slugify("Hello World") == "hello-world"
''',
        },
        "solution": {
            "textkit/__init__.py": r'''"""Small text helpers."""

from .casing import slugify, title_case
from .summary import truncate

__all__ = ["slugify", "title_case", "truncate"]
''',
            "textkit/casing.py": r'''"""Casing helpers."""

import re


def title_case(text):
    return " ".join(word.capitalize() for word in text.split())


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
''',
        },
    },
    {
        "id": "rename_across_two_files",
        "prompt": (
            "The inventory team renamed calc_total to calculate_total in their docs, but our "
            "code still uses the old name. Update the repo so the function and all callers use "
            "calculate_total."
        ),
        "test": "test_checkout.py",
        "files": {
            "inventory.py": r'''"""Inventory pricing helpers."""


def calc_total(items):
    """Sum price * qty for each item."""
    return sum(item["price"] * item["qty"] for item in items)


def in_stock(items):
    return [item for item in items if item.get("qty", 0) > 0]
''',
            "checkout.py": r'''"""Checkout summary."""

from inventory import calc_total


def receipt(items):
    total = calc_total(items)
    return {"items": len(items), "total": total}


def format_receipt(items):
    summary = receipt(items)
    return f"{summary['items']} items, total {summary['total']}"
''',
            "discounts.py": r'''"""Promo eligibility."""

from inventory import in_stock


def promo_eligible(items):
    return len(in_stock(items)) > 0
''',
            "test_checkout.py": r'''import checkout
import discounts
import inventory


def test_calculate_total_sums_price_times_qty():
    items = [{"name": "pen", "price": 150, "qty": 2}, {"name": "pad", "price": 400, "qty": 1}]
    assert inventory.calculate_total(items) == 700


def test_calculate_total_empty():
    assert inventory.calculate_total([]) == 0


def test_receipt_uses_calculate_total():
    items = [{"name": "pen", "price": 150, "qty": 2}]
    assert checkout.receipt(items) == {"items": 1, "total": 300}


def test_format_receipt():
    items = [{"name": "pen", "price": 150, "qty": 1}]
    assert checkout.format_receipt(items) == "1 items, total 150"


def test_promo_eligible():
    items = [{"name": "pen", "price": 150, "qty": 0}]
    assert discounts.promo_eligible(items) is False
    items[0]["qty"] = 2
    assert discounts.promo_eligible(items) is True
''',
        },
        "solution": {
            "inventory.py": r'''"""Inventory pricing helpers."""


def calculate_total(items):
    """Sum price * qty for each item."""
    return sum(item["price"] * item["qty"] for item in items)


def in_stock(items):
    return [item for item in items if item.get("qty", 0) > 0]
''',
            "checkout.py": r'''"""Checkout summary."""

from inventory import calculate_total


def receipt(items):
    total = calculate_total(items)
    return {"items": len(items), "total": total}


def format_receipt(items):
    summary = receipt(items)
    return f"{summary['items']} items, total {summary['total']}"
''',
        },
    },
    {
        "id": "fix_regex_email",
        "prompt": (
            "Signup rejects valid addresses like Alice.Smith@Example.COM, team@startup.solutions "
            "and me+tag@example.co.uk even though they should be accepted. Fix the email "
            "validation so those work while junk like not-an-email still fails."
        ),
        "test": "test_validators.py",
        "files": {
            "README.md": r"""# forms

Signup validation for the web form.

Emails are matched case-insensitively, allow plus addressing, and may use any
top-level domain of two or more letters.
""",
            "validators.py": r'''"""Form field validators."""

import re

EMAIL_RE = re.compile(r"^[a-z0-9._-]+@[a-z0-9-]+\.[a-z]{2,4}$")


def is_valid_email(value):
    return bool(EMAIL_RE.match(value))


def normalize_email(value):
    return value.strip().lower()
''',
            "forms.py": r'''"""Signup form handling."""

from validators import is_valid_email, normalize_email


def validate_signup(email, password):
    errors = []
    if not is_valid_email(email):
        errors.append("invalid email")
    if len(password) < 8:
        errors.append("password too short")
    return errors


def signup_record(email):
    return {"email": normalize_email(email)}
''',
            "test_validators.py": r'''from forms import signup_record, validate_signup
from validators import is_valid_email


def test_simple_email_is_valid():
    assert is_valid_email("user@example.com")


def test_mixed_case_email_is_valid():
    assert is_valid_email("Alice.Smith@Example.COM")


def test_long_tld_email_is_valid():
    assert is_valid_email("team@startup.solutions")


def test_plus_addressing_is_valid():
    assert is_valid_email("me+tag@example.co.uk")


def test_missing_at_is_invalid():
    assert not is_valid_email("not-an-email")


def test_signup_record_normalizes_email():
    assert signup_record("  User@Example.COM ") == {"email": "user@example.com"}


def test_validate_signup_flags_short_password():
    assert validate_signup("user@example.com", "short") == ["password too short"]
''',
        },
        "solution": {
            "validators.py": r'''"""Form field validators."""

import re

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def is_valid_email(value):
    return bool(EMAIL_RE.match(value))


def normalize_email(value):
    return value.strip().lower()
''',
        },
    },
    {
        "id": "handle_empty_input",
        "prompt": (
            "Our stats helper blows up with ZeroDivisionError or IndexError when it gets an "
            "empty sample. Make mean, median and summarize return None (and count 0) for empty "
            "input without changing non-empty results."
        ),
        "test": "test_stats.py",
        "files": {
            "README.md": r"""# stats

Summary statistics for numeric samples.

For an empty sample, mean and median are None and summarize reports count 0.
""",
            "stats.py": r'''"""Summary statistics for numeric samples."""


def mean(values):
    return sum(values) / len(values)


def median(values):
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def summarize(values):
    return {"count": len(values), "mean": mean(values), "median": median(values)}
''',
            "report.py": r'''"""Formatting of summary reports."""

from stats import summarize


def format_summary(values):
    s = summarize(values)
    return f"n={s['count']} mean={s['mean']} median={s['median']}"
''',
            "test_stats.py": r'''from report import format_summary
from stats import mean, median, summarize


def test_mean_basic():
    assert mean([1, 2, 3, 4]) == 2.5


def test_median_odd_and_even():
    assert median([3, 1, 2]) == 2
    assert median([1, 2, 3, 4]) == 2.5


def test_mean_of_empty_is_none():
    assert mean([]) is None


def test_median_of_empty_is_none():
    assert median([]) is None


def test_summarize_empty():
    assert summarize([]) == {"count": 0, "mean": None, "median": None}


def test_summarize_non_empty():
    assert summarize([2, 4]) == {"count": 2, "mean": 3.0, "median": 3.0}


def test_format_summary():
    assert format_summary([2, 4]) == "n=2 mean=3.0 median=3.0"
    assert format_summary([]) == "n=0 mean=None median=None"
''',
        },
        "solution": {
            "stats.py": r'''"""Summary statistics for numeric samples."""


def mean(values):
    if not values:
        return None
    return sum(values) / len(values)


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def summarize(values):
    return {"count": len(values), "mean": mean(values), "median": median(values)}
''',
        },
    },
    {
        "id": "fix_string_format",
        "prompt": (
            "Invoices print prices like $3.5 instead of $3.05 whenever the cents are under ten, "
            "and whole dollars show as $5.0. Fix the money formatting so amounts always have "
            "two decimal places."
        ),
        "test": "test_invoice.py",
        "files": {
            "README.md": r"""# invoice

Invoice lines and email bodies.

Amounts are integer cents and are always shown in dollars with two decimal places.
""",
            "invoice.py": r'''"""Invoice formatting helpers."""


def format_money(cents):
    """Format integer cents as dollars, e.g. 1250 -> '$12.50'."""
    dollars, remainder = divmod(cents, 100)
    return f"${dollars}.{remainder}"


def line_item(name, qty, unit_cents):
    total = qty * unit_cents
    return f"{name} x{qty} @ {format_money(unit_cents)} = {format_money(total)}"
''',
            "mailer.py": r'''"""Invoice email body rendering."""

from invoice import format_money, line_item


def render_invoice(customer, items):
    rows = [line_item(item["name"], item["qty"], item["unit_cents"]) for item in items]
    total = sum(item["qty"] * item["unit_cents"] for item in items)
    lines = [f"Hello {customer},", "", *rows, "", f"Total: {format_money(total)}"]
    return "\n".join(lines)
''',
            "test_invoice.py": r'''from invoice import format_money, line_item
from mailer import render_invoice


def test_format_money_pads_cents():
    assert format_money(305) == "$3.05"
    assert format_money(1200) == "$12.00"
    assert format_money(99) == "$0.99"


def test_format_money_whole_dollars():
    assert format_money(500) == "$5.00"


def test_line_item():
    assert line_item("widget", 2, 305) == "widget x2 @ $3.05 = $6.10"


def test_render_invoice():
    body = render_invoice("Ada", [{"name": "widget", "qty": 2, "unit_cents": 305}])
    assert "widget x2 @ $3.05 = $6.10" in body
    assert body.endswith("Total: $6.10")
''',
        },
        "solution": {
            "invoice.py": r'''"""Invoice formatting helpers."""


def format_money(cents):
    """Format integer cents as dollars, e.g. 1250 -> '$12.50'."""
    dollars, remainder = divmod(cents, 100)
    return f"${dollars}.{remainder:02d}"


def line_item(name, qty, unit_cents):
    total = qty * unit_cents
    return f"{name} x{qty} @ {format_money(unit_cents)} = {format_money(total)}"
''',
        },
    },
]


def write_files(dest: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _git(dest: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args], cwd=dest, capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed in {dest}: {(proc.stdout + proc.stderr)[-500:]}"
        )
    return proc


def test_files(task: dict[str, Any]) -> list[str]:
    """Paths of the task's test files (baseline gate files)."""
    return [path for path in task["files"] if Path(path).name.startswith("test_")]


def gate(task: dict[str, Any]) -> list[str]:
    """Return the argv list for the gate; run it with cwd = materialized repo.

    ``-B`` and ``-p no:cacheprovider`` keep baseline/solved runs from reusing
    same-second bytecode caches or leaving .pytest_cache in the task repo.
    """
    return [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", task["test"]]


def materialize(task: dict[str, Any], dest: Path | str) -> Path:
    """Write the task files into dest, git init and commit the baseline on agent/bench."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    write_files(dest, task["files"])
    _git(dest, ["init", "-q"])
    _git(dest, ["symbolic-ref", "HEAD", f"refs/heads/{BRANCH}"])
    _git(dest, ["add", "-A"])
    _git(dest, [
        "-c", "user.name=bench",
        "-c", "user.email=bench@example.invalid",
        "-c", "commit.gpgsign=false",
        "commit", "-q", "-m", BASELINE_MSG,
    ])
    return dest


def solve(task: dict[str, Any], dest: Path | str) -> Path:
    """Write the reference solution files into dest. Never touches test files."""
    dest = Path(dest)
    overlap = set(test_files(task)) & set(task["solution"])
    if overlap:
        raise ValueError(f"solution for {task['id']} edits test files: {sorted(overlap)}")
    write_files(dest, task["solution"])
    return dest


def check_task(task: dict[str, Any], dest: Path | str) -> list[str]:
    """Materialize one task, assert RED baseline, solve, assert GREEN and tests unchanged."""
    dest = Path(dest)
    problems: list[str] = []
    tests = test_files(task)
    if not tests:
        return [f"{task['id']}: no test file in files"]
    if set(tests) & set(task["solution"]):
        return [f"{task['id']}: solution includes test files"]

    materialize(task, dest)
    baseline_tests = {path: (dest / path).read_text(encoding="utf-8") for path in tests}
    argv = gate(task)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

    red = subprocess.run(argv, cwd=dest, capture_output=True, text=True, env=env)
    if red.returncode != 1:
        problems.append(
            f"{task['id']}: expected RED baseline (pytest exit 1), got exit {red.returncode}: "
            f"{(red.stdout + red.stderr)[-300:]}"
        )

    solve(task, dest)
    green = subprocess.run(argv, cwd=dest, capture_output=True, text=True, env=env)
    if green.returncode != 0:
        problems.append(
            f"{task['id']}: expected GREEN after solve, got exit {green.returncode}: "
            f"{(green.stdout + green.stderr)[-300:]}"
        )

    for path, original in baseline_tests.items():
        if (dest / path).read_text(encoding="utf-8") != original:
            problems.append(f"{task['id']}: test file changed by solve: {path}")
    changed = subprocess.run(
        ["git", "diff", "--name-only"], cwd=dest, capture_output=True, text=True,
    ).stdout.split()
    if set(changed) & set(tests):
        problems.append(f"{task['id']}: git diff shows modified test files: {changed}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Edit-task benchmark fixtures (stdlib only).")
    parser.add_argument(
        "--check",
        action="store_true",
        help="materialize every task in a temp dir, assert RED baseline then GREEN solved",
    )
    args = parser.parse_args(argv)
    if not args.check:
        print("\n".join(task["id"] for task in TASKS))
        return 0
    failures = 0
    for task in TASKS:
        with tempfile.TemporaryDirectory(prefix=f"edit-{task['id']}-") as tmp:
            problems = check_task(task, Path(tmp) / task["id"])
        if problems:
            failures += 1
            for problem in problems:
                print(f"FAIL {problem}")
        else:
            print(f"ok   {task['id']}")
    print(f"{len(TASKS) - failures}/{len(TASKS)} tasks passed check")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
