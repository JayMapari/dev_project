"""Sanitized PostgreSQL and pgvector readiness probe for the API container."""
from __future__ import annotations

import json
import sys

from database.db import postgres_health


def main() -> int:
    result = postgres_health()
    print(json.dumps(result, sort_keys=True))
    return 0 if result == {
        "status": "ready", "pgvector": "ready", "role": "restricted",
    } else 1


if __name__ == "__main__":
    sys.exit(main())
