# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""The citation rules are named R1, R2, R3, R4 (renamed from R2, R3, R7, R8): keys, command output, text and sweep."""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
VEGAPUNK_DIR = HERE.parent.parent / ".claude" / "vegapunk"
REPO = HERE.parents[3]
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import punk_records
    from punk_core.citations import check_citations
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

READABLE = {"goal", "finding", "proposal", "revision", "verdict", "approval", "flag", "note"}
NEW_IDS = ["R1", "R2", "R3", "R4"]

# Files allowed to mention the retired ids R7/R8 (they name them on purpose). Nothing else may.
SWEEP_EXCEPTIONS = {"flavors/01-claude-code/tests/test_citation_rule_ids.py"}
OLD_ID = re.compile(r"(?<![A-Za-z0-9])R[78](?![A-Za-z0-9])|Rule[RS]?[78]\b", re.IGNORECASE)
SWEEP_SUFFIXES = {".py", ".md", ".json", ".yml", ".yaml", ".toml", ".txt", ".cff", ".cfg"}


SKIPPED_DIRS = {".git", "__pycache__"}


def _walk(root: Path, exceptions: set[str]):
    """Yield (posix relative path, text) for every readable file the sweep looks at."""
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if (not path.is_file() or path.suffix not in SWEEP_SUFFIXES
                or SKIPPED_DIRS & set(path.relative_to(root).parts) or rel in exceptions):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError):
            continue
        yield rel, text


def scanned(root: Path, exceptions: set[str]) -> list[str]:
    """The files the sweep actually reads, as posix relative paths."""
    return [rel for rel, _ in _walk(root, exceptions)]


def sweep(root: Path, exceptions: set[str]) -> tuple[list[str], int]:
    """Return ("rel/path.ext:line" for each line naming a retired id, number of files scanned)."""
    hits, count = [], 0
    for rel, text in _walk(root, exceptions):
        count += 1
        for n, line in enumerate(text.splitlines(), 1):
            if OLD_ID.search(line):
                hits.append(f"{rel}:{n}")
    return hits, count


def assert_swept_clean(test: unittest.TestCase, root: Path, exceptions: set[str]) -> int:
    """Fail the test if any scanned file names a retired id; return the number of files scanned."""
    hits, count = sweep(root, exceptions)
    test.assertEqual(hits, [])
    return count


def finding(rid, url):
    return {"id": rid, "type": "finding", "content": "x", "sources": [{"locator": url, "access": "opened"}]}


RECORDS = [finding("r-001", "https://s1.example/a"), finding("r-002", "https://s2.example/b")]


def verdicts(out):
    return {k: v["ok"] for k, v in out["rules"].items()}


class RuleKeys(unittest.TestCase):
    def check(self, texts):
        return check_citations(RECORDS, texts, READABLE)

    def test_the_keys_are_r1_to_r4_in_order_and_no_old_one_remains(self):
        out = self.check({"d.md": "https://s1.example/a"})
        self.assertEqual(list(out["rules"]), NEW_IDS)
        self.assertEqual(list(out), ["ok", "rules", "coverage"])
        for old in ("R7", "R8", "R9", "R5", "R6"):
            self.assertNotIn(old, out["rules"])
        self.assertNotIn("R9", out)

    def test_coverage_is_not_a_rule(self):
        out = self.check({"d.md": "https://s1.example/a"})
        self.assertEqual(out["coverage"], {"cited_backed_urls": 1, "available_locators": 2})
        self.assertNotIn("coverage", out["rules"])
        self.assertEqual(len(out["rules"]), 4)

    def test_each_rule_fails_alone_under_its_new_name(self):
        cases = {
            "R1": {"d.md": "https://s1.example/a https://invented.example/z"},
            "R2": {"d.md": "https://s1.example/a r-099"},
            "R3": {"d.md": "https://s2.example/b r-001"},
            "R4": {"d.md": "no source here"},
        }
        for rule, texts in cases.items():
            with self.subTest(rule=rule):
                out = self.check(texts)
                self.assertEqual(verdicts(out), {k: k != rule for k in NEW_IDS})
                self.assertFalse(out["ok"])
                self.assertTrue(out["rules"][rule]["violations"])

    def test_the_violation_shapes_per_new_name(self):
        self.assertEqual(self.check({"d.md": "https://s1.example/a https://x.example/q"})["rules"]["R1"]["violations"],
                         [{"url": "https://x.example/q", "files": ["d.md"]}])
        self.assertEqual(self.check({"d.md": "https://s1.example/a r-099"})["rules"]["R2"]["violations"],
                         [{"id": "r-099", "reason": "missing", "files": ["d.md"]}])
        self.assertEqual(self.check({"d.md": "https://s2.example/b r-001"})["rules"]["R3"]["violations"],
                         [{"id": "r-001", "locators": ["https://s1.example/a"], "files": ["d.md"]}])
        self.assertEqual(self.check({"d.md": "nothing"})["rules"]["R4"]["violations"], [{"reason": "no backed URL cited"}])

    def test_no_message_carries_a_rule_id(self):
        for text in ("https://x.example/q r-099 r-001", "nothing"):
            rules = self.check({"d.md": text})["rules"]
            blob = json.dumps(rules)
            for rule, body in rules.items():
                self.assertNotRegex(json.dumps(body), r"\bR\d\b", rule)
            self.assertEqual(sorted(set(re.findall(r'"(R\d)":', blob))), NEW_IDS)


class CommandOutput(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.dir = self.tmp / "mission"
        self.run_main(["init", "--mission-dir", str(self.dir), "--goal", "g", "--mode", "full"])
        path = self.dir / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["records"] = [
            {"id": r["id"], "author": "punk-04-pythagoras", "type": "finding", "phase": "RESEARCH", "iteration": 0,
             "content": "x", "refs": [], "created_at": "2026-01-01T00:00:00Z", "provenance": "external",
             "sources": r["sources"]} for r in RECORDS]
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = punk_records.main(argv)
        return code, out.getvalue()

    def test_the_real_output_uses_the_new_ids_for_a_violation_of_each_rule(self):
        cases = {
            "R1": "https://s1.example/a https://invented.example/z",
            "R2": "https://s1.example/a r-099",
            "R3": "https://s2.example/b r-001",
            "R4": "no source here",
        }
        for rule, text in cases.items():
            with self.subTest(rule=rule):
                path = self.tmp / f"{rule}.md"
                path.write_text(text, encoding="utf-8", newline="\n")
                code, out = self.run_main(["check-citations", "--mission-dir", str(self.dir), "--file", str(path)])
                printed = json.loads(out)
                self.assertEqual(code, 1)
                self.assertEqual(list(printed["rules"]), NEW_IDS)
                self.assertEqual(verdicts(printed), {k: k != rule for k in NEW_IDS})
                self.assertEqual(sorted(set(re.findall(r'"(R\d)"', out))), NEW_IDS)


class PublicText(unittest.TestCase):
    def read(self, rel):
        return (REPO / rel).read_text(encoding="utf-8")

    def test_the_architecture_lists_r1_to_r4_consecutively(self):
        text = self.read("core/architecture.md")
        section = text.split("### Citation traceability", 1)[1].split("\n### ", 1)[0]
        self.assertEqual(re.findall(r"^- (R\d+):", section, re.M), NEW_IDS)
        self.assertNotIn("R9", section)
        self.assertIn("has four rules", section)

    def test_the_flavor_readme_names_the_new_rules(self):
        text = self.read("flavors/01-claude-code/README.md")
        self.assertIn("rules R1, R2, R3 and R4 of `core/architecture.md`", text)
        self.assertIn('"rules": {"R1": {"ok", "violations"}', text)

    def test_the_docstrings_name_the_new_rules(self):
        for rel in ("flavors/_shared/punk_core/citations.py",
                    "flavors/01-claude-code/.claude/vegapunk/punk_core/citations.py"):
            self.assertIn("(R1, R2, R3, R4)", self.read(rel))
        self.assertIn("(rules R1, R2, R3, R4)", self.read("flavors/01-claude-code/.claude/vegapunk/punk_records.py"))


class NoOldIds(unittest.TestCase):
    def test_no_file_of_the_repo_names_the_retired_ids(self):
        count = assert_swept_clean(self, REPO, SWEEP_EXCEPTIONS)
        names = set(scanned(REPO, SWEEP_EXCEPTIONS))
        self.assertEqual(count, len(names))
        required = {"core/architecture.md", "README.md", "flavors/01-claude-code/README.md",
                    "flavors/_shared/punk_core/citations.py", "flavors/01-claude-code/tests/test_citations.py"}
        self.assertEqual(required - names, set())
        self.assertNotIn("flavors/01-claude-code/tests/test_citation_rule_ids.py", names)
        # The repo had 97 scanned files when this was written; the floor is half of that.
        self.assertGreater(count, 48)

    def test_the_sweep_pattern_does_catch_the_old_names(self):
        for sample in ("R7", "rule R8:", '"R7"', "RuleR8", "(R2, R3, R7, R8)",
                       "r7", "test_with_the_flag_r7_and_r8_apply", "rule_r8"):
            self.assertRegex(sample, OLD_ID)
        for sample in ("R70", "XR8", "R1", "R4", "AR7B", "r70", "xr8", "r1", "r4", "ar7b"):
            self.assertNotRegex(sample, OLD_ID)


class SweepWalk(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def put(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))

    def plant(self):
        self.put("src/deep/mod.py", "ok = 1\nvalue = R7\nvalue = r7\n")
        self.put("docs/note.md", "RuleR8 is retired\n")
        self.put("clean.txt", "nothing here\n")
        self.put("data/blob.bin", "R7\n")
        self.put("img/pic.png", "R7\n")
        self.put(".git/info.txt", "R7\n")
        self.put("pkg/__pycache__/cached.py", "R7\n")
        self.put("tools/skip.py", "R7\n")
        self.put("bad/latin.py", b"R7 \xff\xfe\x80\n")

    def test_an_empty_tree_scans_nothing(self):
        self.assertEqual(sweep(self.root, set()), ([], 0))
        self.assertEqual(scanned(self.root, set()), [])

    def test_python_files_in_nested_folders_are_reported_with_posix_path_and_line(self):
        self.put("src/deep/mod.py", "ok = 1\nvalue = R7\nvalue = r7\n")
        self.assertEqual(sweep(self.root, set()), (["src/deep/mod.py:2", "src/deep/mod.py:3"], 1))

    def test_markdown_with_rule_r8_is_reported(self):
        self.put("docs/note.md", "fine\nRuleR8 is retired\n")
        self.assertEqual(sweep(self.root, set()), (["docs/note.md:2"], 1))

    def test_unlisted_extensions_are_not_scanned(self):
        self.put("data/blob.bin", "R7\n")
        self.put("img/pic.png", "R7\n")
        self.assertEqual(sweep(self.root, set()), ([], 0))

    def test_git_and_pycache_folders_are_skipped(self):
        self.put(".git/info.txt", "R7\n")
        self.put("pkg/__pycache__/cached.py", "R7\n")
        self.put("deep/er/.git/more.md", "R8\n")
        self.assertEqual(sweep(self.root, set()), ([], 0))

    def test_an_exception_is_skipped_and_not_counted(self):
        self.put("tools/skip.py", "R7\n")
        self.put("tools/other.py", "R7\n")
        self.assertEqual(sweep(self.root, {"tools/skip.py"}), (["tools/other.py:1"], 1))

    def test_a_file_that_is_not_utf8_is_omitted_without_breaking_the_sweep(self):
        self.put("bad/latin.py", b"R7 \xff\xfe\x80\n")
        self.assertEqual(sweep(self.root, set()), ([], 0))
        self.put("good.py", "R8\n")
        self.assertEqual(sweep(self.root, set()), (["good.py:1"], 1))

    def test_the_assertion_fails_on_a_planted_name_and_passes_on_a_clean_tree(self):
        self.put("clean.md", "nothing\n")
        self.assertEqual(assert_swept_clean(self, self.root, set()), 1)
        self.put("src/mod.py", "x = R7\n")
        with self.assertRaises(AssertionError):
            assert_swept_clean(self, self.root, set())
        self.assertEqual(assert_swept_clean(self, self.root, {"src/mod.py"}), 1)

    def test_a_mixed_tree_reports_exactly_the_planted_names_and_counts_the_files_read(self):
        self.plant()
        hits, count = sweep(self.root, {"tools/skip.py"})
        self.assertEqual(hits, ["docs/note.md:1", "src/deep/mod.py:2", "src/deep/mod.py:3"])
        self.assertEqual(count, 3)
        self.assertEqual(scanned(self.root, {"tools/skip.py"}), ["clean.txt", "docs/note.md", "src/deep/mod.py"])


if __name__ == "__main__":
    unittest.main()
