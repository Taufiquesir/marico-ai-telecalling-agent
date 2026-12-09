#!/usr/bin/env python3
"""Create the Phase 1 operational tables in the configured database (idempotent)."""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import DATABASE_URL
from engine.db import get_engine
from engine.ops_schema import ensure_schema

if __name__ == "__main__":
    ensure_schema(get_engine(DATABASE_URL))
    print(f"Phase 1 schema ensured in {DATABASE_URL}")
