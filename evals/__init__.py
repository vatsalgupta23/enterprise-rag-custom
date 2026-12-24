"""Measures search and answers against questions whose answers are known.

Run from the repository's top folder: uv run --project api python -m evals.run
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "api"))
