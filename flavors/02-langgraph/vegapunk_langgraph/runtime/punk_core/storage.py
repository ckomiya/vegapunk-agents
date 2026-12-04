# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
#
# SOURCE: this package lives in flavors/_shared/punk_core/. The copies under
# flavors/*/... are generated with generate_agents.py: do not edit them by hand.
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from punk_core.protocol import SCHEMA_VERSION, EngineError


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def dump_json(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


# HERE is the folder that holds the schemas and roles.json; the caller passes it in.
def load_runtime_files(HERE: Path) -> tuple[dict, dict, dict]:
    try:
        records_schema = json.loads((HERE / "punk-records.schema.json").read_text(encoding="utf-8"))
        event_schema = json.loads((HERE / "event.schema.json").read_text(encoding="utf-8"))
        roles = json.loads((HERE / "roles.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EngineError(
            f"cannot load schemas/roles.json from {HERE} (run generate_agents.py): {exc}"
        ) from None
    return records_schema, event_schema, roles


def schema_errors(schema: dict, instance, label: str) -> list[str]:
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    out = []
    for err in sorted(validator.iter_errors(instance), key=lambda e: list(map(str, e.absolute_path))):
        where = "/".join(str(p) for p in err.absolute_path) or "<root>"
        out.append(f"{label} schema violation at {where}: {err.message}")
    return out


def atomic_write_all(files: dict[Path, bytes]) -> None:
    """Write several files so that a failure leaves every one as it was."""
    tmp_paths: dict[Path, Path] = {}
    originals: dict[Path, bytes | None] = {}
    replaced: list[Path] = []
    try:
        for path, data in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
            tmp_paths[path] = Path(tmp)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            originals[path] = path.read_bytes() if path.exists() else None
        for path, tmp in tmp_paths.items():
            os.replace(tmp, path)
            replaced.append(path)
    except BaseException:
        for path in replaced:  # roll back files already replaced
            try:
                if originals[path] is None:
                    path.unlink()
                else:
                    path.write_bytes(originals[path])
            except OSError:
                pass
        raise
    finally:
        for tmp in tmp_paths.values():
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass


def check_schema_version(doc) -> None:
    """Reject documents of another format before anything reads their fields."""
    if not isinstance(doc, dict) or "schema_version" not in doc:
        raise EngineError(
            f"mission has no schema_version; this script reads {SCHEMA_VERSION} (start a new mission)"
        )
    if doc["schema_version"] != SCHEMA_VERSION:
        raise EngineError(
            f"mission was written with schema {doc['schema_version']}; this script reads {SCHEMA_VERSION}; "
            "missions written with a different schema version are not read (start a new mission)"
        )
