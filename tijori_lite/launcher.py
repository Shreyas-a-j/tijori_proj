"""One-command launcher: start the local gateway and open it as a browser app.

Run from anywhere with ``python -m tijori_lite.launcher`` (or ``tijori-lite``).
It binds to localhost by default, so no client key or environment file is
required to start. Keys and the model provider can be managed from the UI.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def _pick_port(host: str, preferred: int, attempts: int = 20) -> int:
    for offset in range(attempts):
        candidate = preferred + offset
        if candidate > 65535:
            break
        if _port_available(host, candidate):
            return candidate
    raise RuntimeError("no free port found near the requested port")


def _app_browser_command(url: str) -> list[str] | None:
    """Return an app-mode browser command when a Chromium browser exists."""
    candidates: list[list[str]] = []
    override = os.environ.get("TIJORI_BROWSER", "").strip()
    if override:
        candidates.append([override])
    for name in (
        "chromium",
        "chromium-browser",
        "google-chrome",
        "google-chrome-stable",
        "brave-browser",
        "microsoft-edge",
        "msedge",
    ):
        path = shutil.which(name)
        if path:
            candidates.append([path])
    mac_paths = (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    )
    candidates.extend([path] for path in mac_paths if Path(path).exists())
    for candidate in candidates:
        return [*candidate, f"--app={url}", "--no-first-run", "--no-default-browser-check"]
    return None


def _open_browser(url: str) -> None:
    command = _app_browser_command(url)
    if command is not None:
        try:
            subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return
        except OSError:
            pass
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _prepare_environment(host: str, port: int) -> None:
    os.environ["TIJORI_HOST"] = host
    os.environ["TIJORI_PORT"] = str(port)
    # When launched from outside the repo, keep the shipped policy reachable.
    if "TIJORI_POLICY_PATH" not in os.environ:
        if not Path("config/policy.yaml").exists():
            shipped = _REPO_ROOT / "config" / "policy.yaml"
            if shipped.exists():
                os.environ["TIJORI_POLICY_PATH"] = str(shipped)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tijori-lite",
        description="Run Tijori Lite locally and open the browser app.",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("TIJORI_HOST", "127.0.0.1"),
        help="Bind address (default: 127.0.0.1). Non-localhost requires keys.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("TIJORI_PORT", "8080")),
        help="Preferred port (default: 8080; the next free port is used if busy).",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open the browser window automatically.",
    )
    args = parser.parse_args(argv)
    if not (1 <= args.port <= 65535):
        parser.error("port must be between 1 and 65535")

    host = args.host.strip() or "127.0.0.1"
    port = _pick_port(host, args.port)
    if port != args.port:
        print(f"Port {args.port} is busy; using {port} instead.")
    _prepare_environment(host, port)
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}/"

    print(f"Tijori Lite is starting at {url}")
    print("Open the app, then use Client keys and Model provider inside the UI.")
    print("Press Ctrl+C to stop.")

    if not args.no_browser:
        timer = threading.Timer(0.8, _open_browser, args=(url,))
        timer.daemon = True
        timer.start()

    import uvicorn

    try:
        uvicorn.run(
            "tijori_lite.app:app",
            host=host,
            port=port,
            log_level="info",
        )
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
