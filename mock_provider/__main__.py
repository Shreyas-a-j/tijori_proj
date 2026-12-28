"""Run the mock provider: python -m mock_provider --port 9000."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence

import uvicorn


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mock_provider")
    parser.add_argument(
        "--host",
        default=os.environ.get("TIJORI_HOST", "127.0.0.1"),
        help="bind address (default: TIJORI_HOST or 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("TIJORI_PORT", "9000")),
        help="listen port (default: 9000)",
    )
    args = parser.parse_args(argv)
    uvicorn.run("mock_provider:app", host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
