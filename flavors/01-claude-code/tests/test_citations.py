# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""check_citations (rules R1, R2, R3, R4), URL extraction and normalization, and the check-citations command."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

VEGAPUNK_DIR = Path(__file__).resolve().parent.parent / ".claude" / "vegapunk"
sys.path.insert(0, str(VEGAPUNK_DIR))
try:
    import punk_records
    from punk_core.citations import check_citations, extract_record_ids, extract_urls, locator_url, normalize_url
    from punk_core.context import readable_types
    from punk_core.mission import load_mission
finally:
    sys.path.remove(str(VEGAPUNK_DIR))

READABLE = {"goal", "finding", "proposal", "revision", "verdict", "approval", "flag", "note"}


def finding(rid, locators=(), content="", access="opened"):
    return {"id": rid, "type": "finding", "content": content,
            "sources": [{"locator": loc, "access": access} for loc in locators]}


def other(rid, rtype):
    return {"id": rid, "type": rtype, "content": "x"}


def check(records, texts, **kwargs):
    return check_citations(records, texts, READABLE, **kwargs)


class UrlExtraction(unittest.TestCase):
    def test_parenthesis_and_final_period(self):
        self.assertEqual(extract_urls("see (https://a.com/x)."), ["https://a.com/x"])

    def test_markdown_link(self):
        self.assertEqual(extract_urls("[t](https://a.com/x)"), ["https://a.com/x"])

    def test_balanced_parenthesis_in_the_url_is_kept(self):
        self.assertEqual(extract_urls("https://en.wikipedia.org/wiki/Foo_(bar)"), ["https://en.wikipedia.org/wiki/Foo_(bar)"])
        self.assertEqual(extract_urls("(https://en.wikipedia.org/wiki/Foo_(bar))."), ["https://en.wikipedia.org/wiki/Foo_(bar)"])

    def test_final_punctuation_is_trimmed(self):
        for tail in (";", "]", "*", ",", ".", ":", "!", "?", "}", ">", ".;", "**", "*."):
            with self.subTest(tail=tail):
                self.assertEqual(extract_urls(f"https://a.com/x{tail}"), ["https://a.com/x"])

    def test_inner_punctuation_is_kept(self):
        self.assertEqual(extract_urls("https://a.com/x.y;z?q=1&r=2#f,"), ["https://a.com/x.y;z?q=1&r=2#f"])

    def test_two_urls_in_one_line(self):
        self.assertEqual(extract_urls("a https://a.com/x, b http://b.org/y; end"), ["https://a.com/x", "http://b.org/y"])

    def test_url_in_a_markdown_table_cell(self):
        self.assertEqual(extract_urls("| r-002 | https://a.com/x | opened |"), ["https://a.com/x"])

    def test_quotes_angle_brackets_and_backticks_end_the_url(self):
        self.assertEqual(extract_urls('<https://a.com/x> "https://b.com/y" `https://c.com/z`'),
                         ["https://a.com/x", "https://b.com/y", "https://c.com/z"])

    def test_no_urls(self):
        self.assertEqual(extract_urls("nothing, ftp://a.com and www.a.com"), [])


class RecordIds(unittest.TestCase):
    def test_whole_words_only(self):
        self.assertEqual(extract_record_ids("ver-011 and r-011, and (r-012) r-013."), ["r-011", "r-012", "r-013"])
        self.assertEqual(extract_record_ids("r-0115x xr-011 r-01 mission-r-011 r-1000"), ["r-1000"])
        self.assertEqual(extract_record_ids("[Sourced: r-003]"), ["r-003"])


class Normalize(unittest.TestCase):
    def test_case_of_scheme_host_and_final_slash(self):
        self.assertEqual(normalize_url("HTTPS://Ejemplo.COM/a/"), "https://ejemplo.com/a")
        self.assertEqual(normalize_url("HTTPS://Ejemplo.COM/a/"), normalize_url("https://ejemplo.com/a"))

    def test_fragment_is_ignored(self):
        self.assertEqual(normalize_url("https://a.com/x#frag"), "https://a.com/x")

    def test_utm_parameters(self):
        self.assertEqual(normalize_url("https://a.com/x?utm_source=x&id=1"), "https://a.com/x?id=1")
        self.assertEqual(normalize_url("https://a.com/x?UTM_Medium=x"), "https://a.com/x")
        self.assertEqual(normalize_url("https://a.com/x?id=1&utm_x=2&b=3"), "https://a.com/x?id=1&b=3")
        self.assertEqual(normalize_url("https://a.com/x?b=2&a=1"), "https://a.com/x?b=2&a=1")

    def test_root_path(self):
        self.assertEqual(normalize_url("https://a.com"), normalize_url("https://a.com/"))
        self.assertEqual(normalize_url("https://a.com/"), "https://a.com")

    def test_different_paths_stay_different(self):
        self.assertNotEqual(normalize_url("https://a.com/x"), normalize_url("https://a.com/y"))
        self.assertNotEqual(normalize_url("https://a.com/X"), normalize_url("https://a.com/x"))

    def test_no_other_transformation(self):
        self.assertNotEqual(normalize_url("http://a.com/x"), normalize_url("https://a.com/x"))
        self.assertNotEqual(normalize_url("https://www.a.com/x"), normalize_url("https://a.com/x"))
        self.assertEqual(normalize_url("https://A.com:8080/x"), "https://a.com:8080/x")

    def test_unparseable_is_ignored(self):
        self.assertIsNone(normalize_url("https://[bad/x"))
        self.assertIsNone(normalize_url("https://a.com:notaport/x"))
        self.assertEqual(check([finding("r-001", ["https://a.com/x"])], {"d.md": "https://[bad/x r-001"})["rules"]["R1"],
                         {"ok": True, "violations": []})

    def test_locator_url_criteria(self):
        self.assertEqual(locator_url("https://A.com/x/"), "https://a.com/x")
        for bad in ("docs/a.md", "file:///a/b", "ftp://a.com/x", "https://a.com/a b", "https://a.com/a\nb", "https://a.com/\x7f",
                    "https://a.com/\x00", " https://a.com/x", "https://" + "a" * 2048, None, 5):
            with self.subTest(bad=bad):
                self.assertIsNone(locator_url(bad))
        url = "https://a.com/" + "a" * (2048 - len("https://a.com/"))
        self.assertEqual(len(url), 2048)
        self.assertEqual(locator_url(url), url)
        self.assertIsNone(locator_url(url + "a"))


class RuleR1(unittest.TestCase):
    def test_an_invented_url_is_a_violation_with_its_file(self):
        out = check([finding("r-001", ["https://a.com/x"])], {"d.md": "see https://invented.com/z."})
        self.assertFalse(out["ok"])
        self.assertEqual(out["rules"]["R1"], {"ok": False, "violations": [{"url": "https://invented.com/z", "files": ["d.md"]}]})

    def test_the_backing_survives_normalization(self):
        records = [finding("r-001", ["https://a.com/x"])]
        for cited in ("https://A.COM/x/", "https://a.com/x?utm_source=n", "https://a.com/x#sec", "https://a.com/x."):
            with self.subTest(cited=cited):
                out = check(records, {"d.md": cited})
                self.assertEqual(out["rules"]["R1"], {"ok": True, "violations": []})
        out = check([finding("r-001", ["https://a.com/x/#frag?utm_a=1"])], {"d.md": "https://a.com/x"})
        self.assertTrue(out["rules"]["R1"]["ok"])

    def test_the_backing_may_come_from_a_finding_nobody_cites(self):
        records = [finding("r-001", ["https://a.com/x"]), finding("r-002", ["https://b.com/y"])]
        out = check(records, {"d.md": "https://b.com/y"})
        self.assertTrue(out["ok"])

    def test_the_first_form_and_every_file_are_reported(self):
        out = check([finding("r-001", ["https://a.com/x"])],
                    {"b.md": "https://bad.com/Z/ https://bad.com/Z", "a.md": "https://bad.com/Z#f"})
        self.assertEqual(out["rules"]["R1"]["violations"], [{"url": "https://bad.com/Z#f", "files": ["a.md", "b.md"]}])

    def test_a_non_finding_record_does_not_back_a_url(self):
        record = other("r-001", "note")
        record["sources"] = [{"locator": "https://a.com/x", "access": "opened"}]
        self.assertFalse(check([record], {"d.md": "https://a.com/x"})["rules"]["R1"]["ok"])


class RuleR2(unittest.TestCase):
    RECORDS = [other("r-001", "goal"), finding("r-002"), other("r-003", "critique"), other("r-004", "artifact")]

    def test_a_missing_id(self):
        out = check(self.RECORDS, {"d.md": "r-099"})
        self.assertEqual(out["rules"]["R2"], {"ok": False, "violations": [{"id": "r-099", "reason": "missing", "files": ["d.md"]}]})

    def test_an_unreadable_type(self):
        out = check(self.RECORDS, {"d.md": "r-003 and r-004"})
        self.assertEqual(out["rules"]["R2"]["violations"], [
            {"id": "r-003", "reason": "unreadable", "files": ["d.md"]},
            {"id": "r-004", "reason": "unreadable", "files": ["d.md"]}])

    def test_a_readable_id_is_ok(self):
        self.assertEqual(check(self.RECORDS, {"d.md": "r-001, r-002."})["rules"]["R2"], {"ok": True, "violations": []})

    def test_ids_inside_words_do_not_count(self):
        self.assertTrue(check(self.RECORDS, {"d.md": "ver-099 r-0999x"})["rules"]["R2"]["ok"])
        self.assertFalse(check(self.RECORDS, {"d.md": "r-099,"})["rules"]["R2"]["ok"])

    def test_the_readable_types_come_from_the_argument(self):
        out = check_citations(self.RECORDS, {"d.md": "r-001 r-003"}, {"critique"})
        self.assertEqual([v["id"] for v in out["rules"]["R2"]["violations"]], ["r-001"])


class RuleR3(unittest.TestCase):
    def test_one_of_two_locators_is_enough(self):
        records = [finding("r-001", ["https://a.com/1", "https://a.com/2"])]
        out = check(records, {"d.md": "r-001 https://a.com/2"})
        self.assertEqual(out["rules"]["R3"], {"ok": True, "violations": []})

    def test_none_of_the_locators(self):
        records = [finding("r-001", ["https://a.com/1", "https://a.com/2"]), finding("r-002", ["https://b.com/1"])]
        out = check(records, {"d.md": "r-001 and https://b.com/1", "e.md": "r-001"})
        self.assertEqual(out["rules"]["R3"], {"ok": False, "violations": [
            {"id": "r-001", "locators": ["https://a.com/1", "https://a.com/2"], "files": ["d.md", "e.md"]}]})

    def test_the_locator_in_another_file_of_the_set_is_enough(self):
        records = [finding("r-001", ["https://a.com/1"])]
        out = check(records, {"report.md": "r-001", "plan.md": "https://a.com/1"})
        self.assertTrue(out["rules"]["R3"]["ok"])

    def test_an_external_finding_not_cited_by_id_is_not_required(self):
        records = [finding("r-001", ["https://a.com/1"]), finding("r-002", ["https://b.com/1"])]
        out = check(records, {"d.md": "r-002 https://b.com/1"})
        self.assertTrue(out["rules"]["R3"]["ok"])

    def test_a_finding_without_locators_cited_by_id_is_not_required(self):
        records = [finding("r-001"), finding("r-002", ["https://a.com/1"]), finding("r-003", ["docs/a.md", "file:///x"])]
        out = check(records, {"d.md": "r-001 r-002 r-003 https://a.com/1"})
        self.assertTrue(out["rules"]["R3"]["ok"])

    def test_a_non_finding_is_never_required(self):
        record = other("r-001", "proposal")
        record["sources"] = [{"locator": "https://a.com/1", "access": "opened"}]
        out = check([record, finding("r-002", ["https://b.com/1"])], {"d.md": "r-001 https://b.com/1"})
        self.assertTrue(out["rules"]["R3"]["ok"])

    def test_the_p12_shape_gives_exactly_eight_violations(self):
        records, texts = p12_shape()
        out = check(records, texts)
        self.assertEqual([v["id"] for v in out["rules"]["R3"]["violations"]],
                         ["r-001", "r-003", "r-004", "r-006", "r-007", "r-008", "r-010", "r-012"])
        self.assertEqual(len(out["rules"]["R3"]["violations"]), 8)
        first = out["rules"]["R3"]["violations"][0]
        self.assertEqual(first, {"id": "r-001", "locators": ["https://s1.example/a", "https://s1.example/b", "https://s1.example/c"],
                                 "files": ["experiment-plan.md", "validation-report.md"]})
        self.assertFalse(out["ok"])
        for rule in ("R1", "R2", "R4"):
            self.assertEqual(out["rules"][rule], {"ok": True, "violations": []})
        self.assertEqual(out["coverage"], {"cited_backed_urls": 3, "available_locators": 26})


def p12_shape():
    """12 external findings (27 locators, 26 distinct), all cited by id; 3 URLs cited, 4 findings reached."""
    records = [other("r-000", "goal")]
    for n in range(1, 13):
        count = 3 if n <= 3 else 2
        locators = [f"https://s{n}.example/{'abc'[i]}" for i in range(count)]
        records.append(finding(f"r-{n:03d}", locators))
    records[9]["sources"][0] = dict(records[5]["sources"][0])  # r-009 shares its first URL with r-005
    ids = " ".join(f"[Sourced: r-{n:03d}]" for n in range(1, 13))
    urls = ["https://s2.example/a", "https://s5.example/a", "https://s11.example/a"]
    return records, {"validation-report.md": f"{ids}\n\nSources: {urls[0]}; {urls[1]}; {urls[2]}.\n",
                     "experiment-plan.md": f"{ids}\n"}


class RuleR4(unittest.TestCase):
    def test_external_findings_and_no_url(self):
        out = check([finding("r-001", ["https://a.com/1"])], {"d.md": "r-001"})
        self.assertEqual(out["rules"]["R4"], {"ok": False, "violations": [{"reason": "no backed URL cited"}]})

    def test_one_backed_url_is_enough(self):
        out = check([finding("r-001", ["https://a.com/1"]), finding("r-002", ["https://a.com/2"])], {"d.md": "https://a.com/2"})
        self.assertEqual(out["rules"]["R4"], {"ok": True, "violations": []})

    def test_no_external_findings_and_no_urls_is_ok(self):
        out = check([other("r-001", "goal"), finding("r-002")], {"d.md": "just text"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["rules"]["R4"], {"ok": True, "violations": []})

    def test_an_unbacked_url_does_not_count(self):
        out = check([finding("r-001", ["https://a.com/1"])], {"d.md": "https://other.com/9"})
        self.assertFalse(out["rules"]["R4"]["ok"])
        self.assertFalse(out["rules"]["R1"]["ok"])
        self.assertFalse(out["ok"])

    def test_empty_texts(self):
        out = check([finding("r-001", ["https://a.com/1"])], {})
        self.assertEqual(out["rules"]["R4"]["violations"], [{"reason": "no backed URL cited"}])
        self.assertEqual(out["rules"]["R3"], {"ok": True, "violations": []})
        self.assertEqual(out["rules"]["R1"], {"ok": True, "violations": []})
        self.assertEqual(out["coverage"], {"cited_backed_urls": 0, "available_locators": 1})
        self.assertTrue(check([], {})["ok"])


class ContentUrlsFlag(unittest.TestCase):
    """Schema 0.1.0 findings have no sources[]: their URLs live in the content."""

    def old_records(self):
        return [finding("r-002", content="Price in https://a.com/p and (https://b.com/q)."),
                finding("r-003", content="See https://c.com/z.")]

    TEXTS = {"report.md": "r-002 r-003\n\nhttps://a.com/p https://b.com/q https://c.com/z\n"}

    def test_without_the_flag_the_urls_have_no_backing(self):
        out = check(self.old_records(), self.TEXTS)
        self.assertFalse(out["rules"]["R1"]["ok"])
        self.assertEqual(len(out["rules"]["R1"]["violations"]), 3)
        self.assertEqual(out["rules"]["R3"], {"ok": True, "violations": []})
        self.assertEqual(out["rules"]["R4"], {"ok": True, "violations": []})
        self.assertEqual(out["coverage"], {"cited_backed_urls": 0, "available_locators": 0})

    def test_with_the_flag_everything_is_ok(self):
        out = check(self.old_records(), self.TEXTS, include_content_urls=True)
        self.assertTrue(out["ok"])
        self.assertEqual(out["coverage"], {"cited_backed_urls": 3, "available_locators": 3})

    def test_with_the_flag_r3_and_r4_apply_to_the_content_urls(self):
        out = check(self.old_records(), {"report.md": "r-002 r-003"}, include_content_urls=True)
        self.assertEqual([v["id"] for v in out["rules"]["R3"]["violations"]], ["r-002", "r-003"])
        self.assertFalse(out["rules"]["R4"]["ok"])

    def test_the_flag_adds_to_the_sources(self):
        record = finding("r-001", ["https://a.com/1"], content="https://a.com/2")
        out = check([record], {"d.md": "https://a.com/2"}, include_content_urls=True)
        self.assertTrue(out["ok"])
        self.assertFalse(check([record], {"d.md": "https://a.com/2"})["rules"]["R1"]["ok"])


class SchemeCase(unittest.TestCase):
    """The scheme is not case sensitive: HTTPS://A.com/x and https://a.com/x are the same source."""

    def test_extraction_keeps_the_first_form_and_trims(self):
        self.assertEqual(extract_urls("(HTTPS://A.com/x)."), ["HTTPS://A.com/x"])
        self.assertEqual(extract_urls("Http://a.com/x; and hTTp://b.com/y,"), ["Http://a.com/x", "hTTp://b.com/y"])

    def test_locator_predicate(self):
        self.assertEqual(locator_url("HTTPS://A.com/x/"), "https://a.com/x")
        self.assertEqual(locator_url("Http://a.com/x"), "http://a.com/x")
        self.assertIsNone(locator_url("HTTPS://a.com/a b"))
        self.assertIsNone(locator_url("HTTP://" + "a" * 2048))
        self.assertIsNone(locator_url("FTP://a.com/x"))

    def test_an_uppercase_citation_is_backed_by_a_lowercase_locator_and_the_reverse(self):
        out = check([finding("r-001", ["https://a.com/x"])], {"d.md": "r-001 (HTTPS://A.com/x)."})
        self.assertEqual(out["rules"]["R1"], {"ok": True, "violations": []})
        self.assertEqual(out["coverage"], {"cited_backed_urls": 1, "available_locators": 1})
        self.assertTrue(out["ok"])
        out = check([finding("r-001", ["HTTPS://A.com/x"])], {"d.md": "r-001 https://a.com/x"})
        self.assertEqual(out["rules"]["R1"], {"ok": True, "violations": []})
        self.assertTrue(out["ok"])

    def test_a_finding_whose_only_locator_is_uppercase_is_external(self):
        records = [finding("r-001", ["HTTPS://A.com/x"])]
        out = check(records, {"d.md": "r-001"})
        self.assertEqual(out["rules"]["R3"], {"ok": False, "violations": [
            {"id": "r-001", "locators": ["HTTPS://A.com/x"], "files": ["d.md"]}]})
        self.assertFalse(out["rules"]["R4"]["ok"])
        self.assertTrue(check(records, {"d.md": "r-001 https://a.com/x"})["ok"])

    def test_an_uppercase_unbacked_url_is_a_violation(self):
        out = check([finding("r-001", ["https://a.com/x"])], {"d.md": "HTTPS://Other.com/y."})
        self.assertEqual(out["rules"]["R1"]["violations"], [{"url": "HTTPS://Other.com/y", "files": ["d.md"]}])


class Properties(unittest.TestCase):
    def test_coverage_counts_distinct_normalized_urls(self):
        records = [finding(f"r-{n:03d}", [f"https://a.com/{n}/", f"https://a.com/{n}"]) for n in range(1, 14)]  # 13 distinct
        records.append(finding("r-014", [f"https://b.com/{n}" for n in range(1, 14)]))  # 26 distinct
        texts = {"d.md": "https://a.com/1 https://A.COM/1/ https://a.com/2#x https://b.com/1?utm_a=1 https://zzz.com/none"}
        out = check(records, texts)
        self.assertEqual(out["coverage"], {"cited_backed_urls": 3, "available_locators": 26})

    def test_violations_are_sorted_and_deterministic(self):
        records = [finding("r-020", ["https://a.com/1"]), finding("r-003", ["https://a.com/2"]), finding("r-011", ["https://a.com/3"])]
        texts = {"z.md": "r-011 r-003 r-020 r-500 r-100 https://z.com/9 https://b.com/1 https://m.com/1",
                 "a.md": "r-020 https://z.com/9"}
        out = check(records, texts)
        self.assertEqual([v["id"] for v in out["rules"]["R3"]["violations"]], ["r-003", "r-011", "r-020"])
        self.assertEqual([v["id"] for v in out["rules"]["R2"]["violations"]], ["r-100", "r-500"])
        self.assertEqual([v["url"] for v in out["rules"]["R1"]["violations"]],
                         ["https://b.com/1", "https://m.com/1", "https://z.com/9"])
        self.assertEqual(out["rules"]["R3"]["violations"][2]["files"], ["a.md", "z.md"])
        self.assertEqual(out, check(records, texts))
        self.assertEqual(out, check(records, dict(reversed(list(texts.items())))))

    def test_the_inputs_are_not_mutated(self):
        records, texts = p12_shape()
        before = (copy.deepcopy(records), copy.deepcopy(texts))
        readable = set(READABLE)
        first = check_citations(records, texts, readable, include_content_urls=True)
        self.assertEqual((records, texts), before)
        self.assertEqual(readable, READABLE)
        self.assertEqual(first, check_citations(records, texts, readable, include_content_urls=True))

    def test_the_output_shape(self):
        out = check([], {})
        self.assertEqual(list(out), ["ok", "rules", "coverage"])
        self.assertEqual(list(out["rules"]), ["R1", "R2", "R3", "R4"])
        self.assertEqual(list(out["coverage"]), ["cited_backed_urls", "available_locators"])
        self.assertEqual(list(out["rules"]["R1"]), ["ok", "violations"])


def folder_hash(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


class Command(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.dir = self.tmp / "mission"
        self.run_main(["init", "--mission-dir", str(self.dir), "--goal", "g", "--mode", "full"])
        path = self.dir / "punk-records.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        records, _ = p12_shape()
        full = [{"id": r["id"], "author": "punk-04-pythagoras" if r["type"] == "finding" else "stella", "type": r["type"],
                 "phase": "RESEARCH", "iteration": 0, "content": r["content"], "refs": [],
                 "created_at": "2026-01-01T00:00:00Z",
                 **({"provenance": "external", "sources": r["sources"]} if r["type"] == "finding" else {})}
                for r in records]
        doc["records"] = full
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        self.records = full

    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = punk_records.main(argv)
        return code, out.getvalue()

    def write(self, name, text, encoding="utf-8"):
        path = self.tmp / name
        path.write_bytes(text.encode(encoding))
        return str(path)

    def command(self, *files, extra=()):
        argv = ["check-citations", "--mission-dir", str(self.dir)]
        for f in files:
            argv += ["--file", f]
        return self.run_main(argv + list(extra))

    def test_the_output_is_the_json_of_the_rules_and_a_failed_rule_exits_1(self):
        _, texts = p12_shape()
        files = [self.write(n, t) for n, t in texts.items()]
        code, out = self.command(*files)
        printed = json.loads(out)
        mission, _, _ = load_mission(self.dir, punk_records.HERE)
        by_path = {str(self.tmp / n): t for n, t in texts.items()}
        expected = check_citations(mission.doc["records"], by_path, readable_types(mission, "punk-05-atlas"))
        self.assertEqual(printed, expected)
        self.assertEqual(code, 1)
        self.assertFalse(printed["ok"])
        self.assertEqual(len(printed["rules"]["R3"]["violations"]), 8)
        self.assertEqual(list(printed), ["ok", "rules", "coverage"])

    def test_a_passing_check_exits_0(self):
        urls = [r["sources"][0]["locator"] for r in self.records if r["type"] == "finding"]
        ids = " ".join(r["id"] for r in self.records if r["type"] == "finding")
        code, out = self.command(self.write("ok.md", ids + " " + " ".join(urls)))
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

    def test_a_bom_is_tolerated(self):
        path = self.write("bom.md", "﻿r-002 https://s2.example/a", "utf-8")
        code, out = self.command(path)
        self.assertEqual(json.loads(out)["coverage"]["cited_backed_urls"], 1)
        self.assertEqual(json.loads(out)["rules"]["R2"], {"ok": True, "violations": []})

    def test_a_missing_file_is_a_normal_error(self):
        code, out = self.command(str(self.tmp / "nope.md"))
        printed = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(list(printed), ["ok", "errors"])
        self.assertFalse(printed["ok"])
        self.assertIn("cannot read", printed["errors"][0])
        self.assertNotIn("unexpected error", printed["errors"][0])

    def test_an_unreadable_file_is_a_normal_error(self):
        path = self.tmp / "bin.md"
        path.write_bytes(b"\xff\xfe\x00bad \xc3\x28")
        code, out = self.command(str(path))
        self.assertEqual(code, 1)
        self.assertIn("cannot read", json.loads(out)["errors"][0])
        code, out = self.command(str(self.tmp))  # a folder
        self.assertEqual(code, 1)
        self.assertIn("cannot read", json.loads(out)["errors"][0])

    def test_without_a_file_it_is_an_error(self):
        code, out = self.command()
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), {"ok": False, "errors": ["pass at least one --file"]})

    def test_the_mission_folder_is_unchanged(self):
        before = folder_hash(self.dir)
        _, texts = p12_shape()
        self.command(*[self.write(n, t) for n, t in texts.items()])
        self.command(self.write("c.md", "r-002"), extra=["--include-content-urls"])
        self.command(str(self.tmp / "nope.md"))
        self.assertEqual(folder_hash(self.dir), before)

    def test_include_content_urls_reaches_the_check(self):
        doc_path = self.dir / "punk-records.json"
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        for r in doc["records"]:
            if r["type"] == "finding":
                r["sources"], r["content"] = [], "see https://old.example/" + r["id"]
        doc_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")
        path = self.write("c.md", "r-001 https://old.example/r-001")
        self.assertFalse(json.loads(self.command(path)[1])["rules"]["R1"]["ok"])
        code, out = self.command(path, extra=["--include-content-urls"])
        self.assertEqual((code, json.loads(out)["ok"]), (0, True))


if __name__ == "__main__":
    unittest.main()
