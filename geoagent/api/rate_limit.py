"""Shared SlowAPI limiter (Phase 0).

The limiter used to live in main.py but no route was decorated with it, so
configured limits had no effect. Keeping it here lets routes import it without
a circular dependency.
"""

import os

from slowapi import Limiter
from slowapi.util import get_remote_address

RATE_LIMIT_QUERY = os.getenv("RATE_LIMIT_QUERY", "30/minute")
RATE_LIMIT_DEFAULT = os.getenv("RATE_LIMIT_DEFAULT", "120/minute")

limiter = Limiter(key_func=get_remote_address, default_limits=[RATE_LIMIT_DEFAULT])
