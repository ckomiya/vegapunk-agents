<!--
SPDX-License-Identifier: Apache-2.0
Copyright 2026 Christian Gonzales Komiya
-->

# flavors/_shared/

Source of the code shared between flavors. This folder is **not** a flavor.

- `punk_core/` is the single source of the reusable Punk Records core.
- No flavor imports from this folder at run time. Each flavor stays self-contained and carries a generated copy inside its own folder (flavor 01: `flavors/01-claude-code/.claude/vegapunk/punk_core/`).
- Edit the files here, never the copies.

From the repository root (dependencies: `flavors/01-claude-code/requirements.txt`):

```
python flavors/01-claude-code/tools/generate_agents.py          # regenerate the copy
python flavors/01-claude-code/tools/generate_agents.py --check  # fail on a missing, different or extra file
```

Regenerating never deletes files. If a source file is removed or renamed, `--check` reports the old copy as unexpected: delete it by hand.
