# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""Specification version 0.4.0 (one value everywhere), schema version 0.3.0, and the WebFetch notes."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))
try:
    import test_citation_rule_ids as walker  # the proven directory walk (_walk, scanned)
finally:
    sys.path.remove(str(HERE.parent))

SPEC_VERSION = "0.4.0"
SCHEMA_VERSION = "0.3.0"
ARCH = REPO / "core" / "architecture.md"
FLAVOR_README = REPO / "flavors" / "01-claude-code" / "README.md"
VERSION_RE = r"(\d+\.\d+\.\d+)"
PHRASE = ("The budget counts searches; opening a page whose address is already known is not counted, "
          "and a flavor MAY limit that too.")
TOOL_NAMES = re.compile(r"WebFetch|WebSearch", re.IGNORECASE)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def spec_version_sites() -> dict[str, str]:
    """Every place that states the version of the specification, as {site: value read}."""
    sites = {}
    m = re.search(r"^Specification version: " + VERSION_RE + r"\s*$", read(ARCH), re.M)
    sites["core/architecture.md"] = m.group(1) if m else "<missing>"
    m = re.search(r"implements core " + VERSION_RE + r" \(", read(FLAVOR_README))
    sites["flavors/01-claude-code/README.md"] = m.group(1) if m else "<missing>"
    return sites


def schema_version_sites() -> dict[str, str]:
    """Every place that states the version of the records schema, as {site: value read}."""
    sites = {}
    for rel in ("core/schemas/punk-records.schema.json",
                "flavors/01-claude-code/.claude/vegapunk/punk-records.schema.json"):
        sites[rel] = json.loads(read(REPO / rel))["properties"]["schema_version"]["const"]
    sites["core/schemas/examples/punk-records.example.json"] = json.loads(
        read(REPO / "core/schemas/examples/punk-records.example.json"))["schema_version"]
    for rel in ("flavors/_shared/punk_core/protocol.py",
                "flavors/01-claude-code/.claude/vegapunk/punk_core/protocol.py"):
        m = re.search(r'^SCHEMA_VERSION = "([^"]+)"', read(REPO / rel), re.M)
        sites[rel] = m.group(1) if m else "<missing>"
    m = re.search(r"`schema_version` \| Version of the document format: `\"" + VERSION_RE + r"\"`", read(REPO / "core/punk-records.md"))
    sites["core/punk-records.md"] = m.group(1) if m else "<missing>"
    return sites


def section(text: str, heading: str) -> str:
    """The body of the `## heading` section: from its heading to the next `## ` heading."""
    parts = re.split(r"^(?=## )", text, flags=re.M)
    for part in parts:
        if part.startswith("## " + heading + "\n"):
            return part
    return ""


def subsection(text: str, heading: str) -> str:
    parts = re.split(r"^(?=#{2,3} )", text, flags=re.M)
    for part in parts:
        if re.match(r"#{2,3} " + re.escape(heading) + r"( \(.*\))?\n", part):
            return part
    return ""


def tool_mentions(root: Path) -> list[str]:
    return [rel for rel, text in walker._walk(root, set()) if rel.endswith(".md") and TOOL_NAMES.search(text)]


class SpecVersion(unittest.TestCase):
    def test_every_site_reads_the_same_spec_version(self):
        sites = spec_version_sites()
        self.assertEqual(sites, {"core/architecture.md": SPEC_VERSION,
                                 "flavors/01-claude-code/README.md": SPEC_VERSION})

    def test_the_sites_are_all_the_same_value(self):
        self.assertEqual(set(spec_version_sites().values()), {SPEC_VERSION})

    def test_schema_version_is_still_0_3_0_everywhere(self):
        self.assertEqual(schema_version_sites(), {
            "core/schemas/punk-records.schema.json": SCHEMA_VERSION,
            "flavors/01-claude-code/.claude/vegapunk/punk-records.schema.json": SCHEMA_VERSION,
            "core/schemas/examples/punk-records.example.json": SCHEMA_VERSION,
            "flavors/_shared/punk_core/protocol.py": SCHEMA_VERSION,
            "flavors/01-claude-code/.claude/vegapunk/punk_core/protocol.py": SCHEMA_VERSION,
            "core/punk-records.md": SCHEMA_VERSION})


class CoreNamesNoTools(unittest.TestCase):
    def test_core_markdown_has_no_tool_names(self):
        self.assertEqual(tool_mentions(REPO / "core"), [])

    def test_the_walk_covers_core(self):
        names = walker.scanned(REPO / "core", set())
        self.assertIn("architecture.md", names)
        self.assertIn("punk-records.md", names)
        self.assertGreater(len([n for n in names if n.endswith(".md")]), 5)

    def test_tool_sweep_finds_planted_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "deep").mkdir()
            (root / "deep" / "a.md").write_text("see webfetch here\n", encoding="utf-8")
            (root / "b.md").write_text("clean\n", encoding="utf-8")
            (root / "c.md").write_text("uses WebSearch\n", encoding="utf-8")
            (root / "d.txt").write_text("WebFetch\n", encoding="utf-8")
            self.assertEqual(tool_mentions(root), ["c.md", "deep/a.md"])
            self.assertEqual(tool_mentions(root / "deep"), ["a.md"])


class WebFetchNotes(unittest.TestCase):
    def test_flavor_search_budget_section_mentions_webfetch(self):
        body = section(read(FLAVOR_README), "Search budget")
        self.assertTrue(body.startswith("## Search budget\n"))
        self.assertIn("WebFetch", body)
        self.assertRegex(body, r"WebFetch[^\n]*(does not count|not limited)")

    def test_flavor_known_limitations_mentions_webfetch(self):
        body = section(read(FLAVOR_README), "Known limitations (this release)")
        self.assertTrue(body.startswith("## Known limitations"))
        self.assertRegex(body, r"WebFetch[^\n]*neither counted nor limited")

    def test_status_line_is_honest_about_the_0_4_0_additions(self):
        lines = [l for l in read(FLAVOR_README).splitlines() if l.startswith("- **Status:**")]
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertIn("implements core 0.4.0 (", line)
        self.assertNotIn("none has been observed in a full real run yet", line)
        self.assertNotIn("were observed in one complete real run", line)
        self.assertEqual(line.count("with these additions in place"), 1)
        self.assertEqual(line.count("single run"), 1)
        self.assertEqual(line.count("not every addition"), 1)
        self.assertRegex(line, r"guard's rejection of searches was not observed")

    def test_section_split_is_by_heading(self):
        text = "## A\nWebFetch\n\n## B\nnone\n"
        self.assertIn("WebFetch", section(text, "A"))
        self.assertNotIn("WebFetch", section(text, "B"))
        self.assertEqual(section(text, "C"), "")

    def test_core_search_budget_has_the_generic_sentence(self):
        body = subsection(read(ARCH), "Search budget")
        self.assertTrue(body.startswith("### Search budget"))
        self.assertIn(PHRASE, body)
        self.assertIsNone(TOOL_NAMES.search(body))
        self.assertEqual(read(ARCH).count(PHRASE), 1)


if __name__ == "__main__":
    unittest.main()
