# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Christian Gonzales Komiya
"""``python -m vegapunk_langgraph`` runs the command line."""
import sys

from vegapunk_langgraph.cli import main

if __name__ == "__main__":
    sys.exit(main())
