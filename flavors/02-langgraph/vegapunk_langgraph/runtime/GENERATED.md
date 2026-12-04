<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 Christian Gonzales Komiya -->

# Generated folder

Everything in this folder is GENERATED. Do not edit it by hand.

- `punk_core/*.py`: copy of `flavors/_shared/punk_core/`.
- `punk-records.schema.json`, `event.schema.json`: copy of `core/schemas/`.
- `roles.json`: built from the front matter of `core/prompts/`.
- `prompts/*.md`: copy of `core/prompts/*.md` (without `README.md`).

To change any of it, edit the source (`core/` or `flavors/_shared/`), then regenerate:

    python flavors/02-langgraph/tools/generate_runtime.py

To verify that nothing drifted (exit code 1 on any difference):

    python flavors/02-langgraph/tools/generate_runtime.py --check
