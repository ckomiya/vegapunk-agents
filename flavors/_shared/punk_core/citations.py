# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
"""Deterministic citation checks: pure functions, no I/O, no clock."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

MAX_URL_LENGTH = 2048

_URL = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING = ".,;:!?*]}>"
_BAD_LOCATOR_CHARS = re.compile(r"[\s\x00-\x1f\x7f]")
_RECORD_ID = re.compile(r"(?<![\w-])r-\d{3,}(?!\w)")


def normalize_url(url: str) -> str | None:
    """The comparison form of a URL, or None if it cannot be parsed.

    Lowercase scheme and host, no fragment, no utm_* parameters, no final "/" in the path.
    """
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError for an invalid port
    except ValueError:
        return None
    host = parts.netloc
    if not parts.hostname:
        return None
    userinfo, at, hostport = host.rpartition("@")
    netloc = f"{userinfo}{at}{hostport.lower()}"
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    query = "&".join(
        part for part in parts.query.split("&") if not part.partition("=")[0].lower().startswith("utm_")
    ) if parts.query else ""
    return f"{parts.scheme.lower()}://{netloc}{path}" + (f"?{query}" if query else "")


def locator_url(locator: object) -> str | None:
    """The normalized URL of a source locator, or None if the locator does not count as a URL."""
    if not isinstance(locator, str):
        return None
    if not locator.lower().startswith(("http://", "https://")):
        return None
    if len(locator) > MAX_URL_LENGTH or _BAD_LOCATOR_CHARS.search(locator):
        return None
    return normalize_url(locator)


def extract_urls(text: str) -> list[str]:
    """The URLs written in a text, in order, without the punctuation that closes a sentence or a link."""
    urls = []
    for match in _URL.finditer(text):
        url = match.group(0)
        while url:
            if url[-1] in _TRAILING or (url[-1] == ")" and url.count(")") > url.count("(")):
                url = url[:-1]
            else:
                break
        urls.append(url)
    return urls


def extract_record_ids(text: str) -> list[str]:
    """The record ids (r-NNN) written in a text, in order, only when they are whole words."""
    return _RECORD_ID.findall(text)


def _first_forms(urls: list[str]) -> dict[str, str]:
    """normalized URL -> the first form seen, for the URLs that count (in order)."""
    forms: dict[str, str] = {}
    for url in urls:
        norm = locator_url(url)
        if norm is not None:
            forms.setdefault(norm, url)
    return forms


def _rule(violations: list[dict]) -> dict:
    return {"ok": not violations, "violations": violations}


def check_citations(
    records: list[dict], texts: dict[str, str], readable_types: set[str] | frozenset[str],
    *, include_content_urls: bool = False,
) -> dict:
    """Check that the deliverables cite sources a reader can open (R2, R3, R7, R8)."""
    by_id = {r["id"]: r for r in records}

    # Locators of every finding, as {normalized: first form}, in order.
    locators: dict[str, dict[str, str]] = {}
    for r in records:
        if r.get("type") != "finding":
            continue
        raw = [s.get("locator") for s in r.get("sources") or [] if isinstance(s, dict)]
        if include_content_urls:
            raw += extract_urls(r.get("content") or "")
        locators[r["id"]] = _first_forms([x for x in raw if isinstance(x, str)])
    backed = {norm for forms in locators.values() for norm in forms}

    # What the texts cite: normalized URL -> (first form, files), id -> files.
    cited_urls: dict[str, tuple[str, set[str]]] = {}
    cited_ids: dict[str, set[str]] = {}
    for name in sorted(texts):
        for url in extract_urls(texts[name]):
            norm = locator_url(url)
            if norm is not None:
                cited_urls.setdefault(norm, (url, set()))[1].add(name)
        for rid in extract_record_ids(texts[name]):
            cited_ids.setdefault(rid, set()).add(name)
    cited_backed = set(cited_urls) & backed

    r2 = sorted(
        ({"url": first, "files": sorted(files)} for norm, (first, files) in cited_urls.items() if norm not in backed),
        key=lambda v: v["url"],
    )

    r3 = []
    for rid in sorted(cited_ids):
        if rid not in by_id:
            reason = "missing"
        elif by_id[rid].get("type") not in readable_types:
            reason = "unreadable"
        else:
            continue
        r3.append({"id": rid, "reason": reason, "files": sorted(cited_ids[rid])})

    external = {rid: forms for rid, forms in locators.items() if forms}
    r7 = [
        {"id": rid, "locators": list(external[rid].values()), "files": sorted(cited_ids[rid])}
        for rid in sorted(cited_ids)
        if rid in external and not (set(external[rid]) & set(cited_urls))
    ]

    r8 = [{"reason": "no backed URL cited"}] if external and not cited_backed else []

    rules = {"R2": _rule(r2), "R3": _rule(r3), "R7": _rule(r7), "R8": _rule(r8)}
    return {
        "ok": all(rule["ok"] for rule in rules.values()),
        "rules": rules,
        "coverage": {"cited_backed_urls": len(cited_backed), "available_locators": len(backed)},
    }
