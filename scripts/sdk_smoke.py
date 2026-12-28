"""OpenAI SDK smoke test for Tijori Lite.

Runs against http://localhost:8080/v1 by default with model qwen2.5:3b and a
synthetic PAN. Set TIJORI_API_KEY to the key printed by:
    python -m tijori_lite.auth genkey --id demo
Optional env: TIJORI_SMOKE_BASE_URL, TIJORI_SMOKE_MODEL.
"""

from __future__ import annotations

import os
import sys

from openai import OpenAI

FAKE_PAN = "ABCPE1234F"


def main() -> int:
    base_url = os.environ.get("TIJORI_SMOKE_BASE_URL", "http://localhost:8080/v1")
    model = os.environ.get("TIJORI_SMOKE_MODEL", "qwen2.5:3b")
    api_key = os.environ.get("TIJORI_API_KEY", "")
    if not api_key:
        print("error: set TIJORI_API_KEY to a key from config/keys.yaml", file=sys.stderr)
        return 2

    client = OpenAI(base_url=base_url, api_key=api_key, timeout=240.0)
    reply = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "user",
                "content": (
                    "Repeat this line exactly and nothing else: "
                    f"PAN {FAKE_PAN}"
                ),
            }
        ],
    )
    content = reply.choices[0].message.content or ""
    print(f"model={model} reply={content!r}")
    if FAKE_PAN not in content:
        print("warning: fake PAN was not present in the restored reply", file=sys.stderr)
        return 1
    print("ok: fake PAN was restored in the reply")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
