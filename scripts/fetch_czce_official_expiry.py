# -*- coding: utf-8 -*-
"""Fetch Zhengzhou official option expiry (OptionDataReferenceData.xml). Never guesses."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.options.official_expiry import main

if __name__ == "__main__":
    raise SystemExit(main())
