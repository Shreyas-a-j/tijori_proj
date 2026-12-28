"""Build a publishable Chromium extension zip from the ``extension/`` folder.

Usage:
    python scripts/build_extension.py [--out dist/tijori-lite-extension-0.3.0.zip]

The zip contains the extension files at the archive root (manifest.json,
background.js, chatgpt-bridge.js, sidepanel.html/css/js, icons and fonts), ready for Chrome Web
Store or Microsoft Edge Add-ons upload, and for "Load unpacked" after
extracting.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTENSION_DIR = REPO_ROOT / "extension"
FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


class ExtensionBuildError(ValueError):
    """Raised when the extension sources fail a packaging check."""


def _validate_manifest(extension_dir: Path) -> dict:
    manifest_path = extension_dir / "manifest.json"
    if not manifest_path.exists():
        raise ExtensionBuildError("extension/manifest.json is missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ExtensionBuildError(f"manifest.json is invalid: {type(exc).__name__}") from None
    if not isinstance(manifest, dict):
        raise ExtensionBuildError("manifest.json must be a JSON object")
    required = (
        "manifest_version",
        "name",
        "version",
        "description",
        "background",
        "side_panel",
        "action",
        "icons",
    )
    for key in required:
        if not manifest.get(key):
            raise ExtensionBuildError(f"manifest.json is missing required key: {key}")
    if manifest.get("manifest_version") != 3:
        raise ExtensionBuildError("manifest.json must use manifest_version 3")

    referenced: list[str] = []
    background = manifest.get("background")
    if isinstance(background, dict) and isinstance(background.get("service_worker"), str):
        referenced.append(background["service_worker"])
    side_panel = manifest.get("side_panel")
    if isinstance(side_panel, dict) and isinstance(side_panel.get("default_path"), str):
        referenced.append(side_panel["default_path"])
    content_scripts = manifest.get("content_scripts")
    if content_scripts is not None:
        if not isinstance(content_scripts, list) or not content_scripts:
            raise ExtensionBuildError("manifest.json content_scripts must be a non-empty list")
        for index, entry in enumerate(content_scripts):
            if not isinstance(entry, dict):
                raise ExtensionBuildError(f"manifest.json content_scripts[{index}] must be an object")
            matches = entry.get("matches")
            if not isinstance(matches, list) or not matches or not all(isinstance(item, str) and item for item in matches):
                raise ExtensionBuildError(f"manifest.json content_scripts[{index}] matches must be non-empty strings")
            js_files = entry.get("js")
            if not isinstance(js_files, list) or not js_files or not all(isinstance(item, str) and item for item in js_files):
                raise ExtensionBuildError(f"manifest.json content_scripts[{index}] js must be non-empty strings")
            referenced.extend(js_files)
            css_files = entry.get("css", [])
            if not isinstance(css_files, list) or not all(isinstance(item, str) and item for item in css_files):
                raise ExtensionBuildError(f"manifest.json content_scripts[{index}] css must be a list of strings")
            referenced.extend(css_files)
    for section in ("icons", "action"):
        value = manifest.get(section)
        if section == "action" and isinstance(value, dict):
            value = value.get("default_icon")
        if isinstance(value, dict):
            referenced.extend(str(item) for item in value.values())
    for rel in referenced:
        if not (extension_dir / rel).is_file():
            raise ExtensionBuildError(f"manifest references missing file: {rel}")

    # sidepanel.html and sidepanel.js/css are loaded by the panel itself.
    for rel in ("sidepanel.html", "sidepanel.css", "sidepanel.js"):
        if not (extension_dir / rel).is_file():
            raise ExtensionBuildError(f"extension file is missing: {rel}")
    return manifest


def _collect_files(extension_dir: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(extension_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(extension_dir)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if path.suffix.lower() in {".pyc", ".map"} or path.name in {"Thumbs.db", "desktop.ini"}:
            continue
        files.append(path)
    if not files:
        raise ExtensionBuildError("extension folder is empty")
    return files


def build_extension(
    out_path: Path | None = None,
    extension_dir: Path = EXTENSION_DIR,
) -> Path:
    extension_dir = Path(extension_dir)
    manifest = _validate_manifest(extension_dir)
    if out_path is None:
        out_path = REPO_ROOT / "dist" / f"tijori-lite-extension-{manifest['version']}.zip"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    files = _collect_files(extension_dir)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            relative = path.relative_to(extension_dir)
            info = zipfile.ZipInfo(str(relative.as_posix()), date_time=FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Tijori Lite extension zip.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output zip path (default: dist/tijori-lite-extension-<version>.zip).",
    )
    args = parser.parse_args(argv)
    try:
        out_path = build_extension(args.out)
    except ExtensionBuildError as exc:
        print(f"Extension build failed: {exc}", file=sys.stderr)
        return 1
    with zipfile.ZipFile(out_path) as archive:
        count = len(archive.namelist())
    size_kb = out_path.stat().st_size / 1024
    print(f"Built {out_path} ({count} files, {size_kb:.1f} KiB)")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
