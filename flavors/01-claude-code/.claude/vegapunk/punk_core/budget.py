# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
"""Per-round web search budget: a ledger of numbered slots, one empty file per search.

A slot is claimed with an atomic exclusive create, so concurrent processes never get the same number.
`claim_slot` is the only function here that writes.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from punk_core.protocol import EngineError

LEDGER_DIR = "search-ledger"
ROUND_PREFIX = "round-"
SLOT_WIDTH = 4
_SLOT_NAME = re.compile(r"^\d{4}$")


def ledger_round_dir(mission_dir: Path, round_n: int) -> Path:
    """Folder of the slots of one research round (pure: touches nothing)."""
    return Path(mission_dir) / LEDGER_DIR / f"{ROUND_PREFIX}{round_n}"


def claim_slot(round_dir: Path, *, max_slots: int = 1000) -> int:
    """Create the first free slot file (0001, 0002, ...) and return its number."""
    round_dir = Path(round_dir)
    round_dir.mkdir(parents=True, exist_ok=True)
    k = 1
    while k <= max_slots:
        try:
            fd = os.open(round_dir / f"{k:0{SLOT_WIDTH}d}", os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            k += 1
            continue
        os.close(fd)
        return k
    raise EngineError(f"search ledger is full ({max_slots} slots)")


def allowed(position: int, limit: int) -> bool:
    """True if the search that holds slot `position` is inside the budget."""
    return position <= limit


def read_slots(round_dir: Path) -> list[int] | None:
    """The sorted slot numbers of a round, or None if the ledger cannot be read."""
    try:
        round_dir = Path(round_dir)
        if not round_dir.is_dir():
            return None
        return sorted(int(p.name) for p in round_dir.iterdir() if _SLOT_NAME.match(p.name) and p.is_file())
    except OSError:
        return None


def usage(slots: list[int] | None, limit: int) -> dict | None:
    """{"limit", "used", "denied"} for a round, or None when there is no ledger."""
    if slots is None:
        return None
    n = len(slots)
    return {"limit": limit, "used": min(n, limit), "denied": max(0, n - limit)}
