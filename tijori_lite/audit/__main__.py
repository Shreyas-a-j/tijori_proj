"""Entry point: python -m tijori_lite.audit --db data/audit.db --tail 20."""
from __future__ import annotations

from .log import main

if __name__ == "__main__":
    raise SystemExit(main())
