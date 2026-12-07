import os
import sys
from pathlib import Path

# Tests run on the 'areeiro' profile (the v0.1 pilot data) unless a profile is set explicitly.
os.environ.setdefault("SAFEPATH_PROFILE", "areeiro")

# Make the backend package importable as `app`.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/synthetic.py
