"""Document text extraction and minimal .docx generation for the UI.

Uses only the standard library plus system tools already expected on the host
(`pdftotext`, `pdftoppm`, `tesseract`, `soffice`). No uploaded content is ever
logged or embedded in exception messages.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

ALLOWED_EXTENSIONS: dict[str, str] = {
    ".txt": "text",
    ".md": "text",
    ".markdown": "text",
    ".pdf": "pdf",
    ".docx": "docx",
    ".doc": "doc",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
}


class DocumentError(ValueError):
    """Document could not be read. Messages are static and contain no content."""


@dataclass
class Extraction:
    text: str
    kind: str
    warnings: list[str] = field(default_factory=list)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _decode_text(data: bytes) -> tuple[str, list[str]]:
    warnings: list[str] = []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("utf-8-sig", errors="replace")
        warnings.append("Some bytes were not valid UTF-8 and were replaced.")
    return text, warnings


def _extract_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml_bytes = archive.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
    except (KeyError, zipfile.BadZipFile, ET.ParseError):
        raise DocumentError("could not read DOCX document") from None

    paragraphs: list[str] = []
    for paragraph in root.iter(f"{_W}p"):
        parts: list[str] = []
        for node in paragraph.iter():
            if node.tag == f"{_W}t":
                parts.append(node.text or "")
            elif node.tag == f"{_W}tab":
                parts.append("\t")
            elif node.tag == f"{_W}br":
                parts.append("\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def _run_tool(args: list[str], timeout: int) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            args,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise DocumentError("document conversion timed out") from None
    except OSError:
        raise DocumentError("document conversion tool is not available") from None


def _extract_doc(data: bytes) -> str:
    tool = shutil.which("soffice") or shutil.which("libreoffice")
    if not tool:
        raise DocumentError("DOC conversion tool is not available")
    with tempfile.TemporaryDirectory(prefix="tijori-doc-") as tmp:
        src = Path(tmp) / "upload.doc"
        src.write_bytes(data)
        profile = Path(tmp) / "lo-profile"
        proc = _run_tool(
            [
                tool,
                f"-env:UserInstallation=file://{profile}",
                "--headless",
                "--convert-to",
                "txt:Text",
                "--outdir",
                tmp,
                str(src),
            ],
            timeout=60,
        )
        out = Path(tmp) / "upload.txt"
        if proc.returncode != 0 or not out.exists():
            raise DocumentError("could not read DOC document")
        text, _ = _decode_text(out.read_bytes())
        return text


_OCR_PSM_MODES = ("3", "6")


def _ocr_image(path: Path, timeout: int = 60) -> str:
    """OCR an image using page-segmentation mode 3, with a 6 fallback.

    PSM 3 keeps separate text blocks (name, DOB, gender, address) on card-like
    layouts. PSM 6 assumes one uniform block and can silently drop those lines,
    so it is kept only as a fallback when mode 3 returns no text.
    """
    tesseract = shutil.which("tesseract")
    if not tesseract:
        raise DocumentError("image OCR tool is not available")
    for mode in _OCR_PSM_MODES:
        ocr = _run_tool(
            [tesseract, str(path), "stdout", "--psm", mode],
            timeout=timeout,
        )
        if ocr.returncode != 0:
            continue
        text = ocr.stdout.decode("utf-8", errors="replace")
        if text.strip():
            return text
    return ""


def _extract_pdf(data: bytes) -> tuple[str, list[str]]:
    warnings: list[str] = []
    pdftext = shutil.which("pdftotext")
    if not pdftext:
        raise DocumentError("PDF extraction tool is not available")
    with tempfile.TemporaryDirectory(prefix="tijori-pdf-") as tmp:
        src = Path(tmp) / "upload.pdf"
        src.write_bytes(data)
        proc = _run_tool([pdftext, "-layout", str(src), "-"], timeout=60)
        if proc.returncode != 0:
            raise DocumentError("could not read PDF document")
        text = proc.stdout.decode("utf-8", errors="replace")
        if text.strip():
            return text, warnings

        pdftoppm = shutil.which("pdftoppm")
        tesseract = shutil.which("tesseract")
        if not pdftoppm or not tesseract:
            raise DocumentError("no readable text found in PDF")
        prefix = Path(tmp) / "page"
        proc = _run_tool(
            [pdftoppm, "-png", "-r", "200", "-f", "1", "-l", "20", str(src), str(prefix)],
            timeout=120,
        )
        if proc.returncode != 0:
            raise DocumentError("no readable text found in PDF")
        pages = sorted(Path(tmp).glob("page-*.png"))

        def _ocr_page(page: Path) -> str:
            return _ocr_image(page, timeout=60).strip()

        workers = min(len(pages), max(1, min(4, os.cpu_count() or 1)))
        if workers <= 1:
            results = [_ocr_page(page) for page in pages]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_ocr_page, pages))
        chunks: list[str] = [page_text for page_text in results if page_text]
        if not chunks:
            raise DocumentError("no readable text found in PDF")
        warnings.append("PDF text was extracted with OCR; check for recognition errors.")
        return "\n\n".join(chunks), warnings


def _extract_image(data: bytes, ext: str) -> tuple[str, list[str]]:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        raise DocumentError("image OCR tool is not available")
    with tempfile.TemporaryDirectory(prefix="tijori-img-") as tmp:
        src = Path(tmp) / f"upload{ext}"
        src.write_bytes(data)
        text = _ocr_image(src, timeout=60)
        if not text.strip():
            raise DocumentError("no readable text found in image")
        return text, ["Image text was extracted with OCR; check for recognition errors."]


def extract_text(filename: str, data: bytes) -> Extraction:
    """Extract plain text from an allowed uploaded file."""
    ext = Path(filename).suffix.lower()
    kind = ALLOWED_EXTENSIONS.get(ext)
    if kind is None:
        raise DocumentError("unsupported file type")
    if not data:
        raise DocumentError("file is empty")

    warnings: list[str] = []
    if kind == "text":
        text, warnings = _decode_text(data)
    elif kind == "docx":
        text = _extract_docx(data)
    elif kind == "doc":
        text = _extract_doc(data)
    elif kind == "pdf":
        text, warnings = _extract_pdf(data)
    else:
        text, warnings = _extract_image(data, ext)

    if not text.strip():
        raise DocumentError("no readable text found in document")
    return Extraction(text=text, kind=kind, warnings=warnings)


def _xml_text(value: str) -> str:
    cleaned = "".join(
        ch for ch in value if ch in "\t\n\r" or ord(ch) >= 0x20
    )
    return escape(cleaned)


def build_docx(title: str, content: str) -> bytes:
    """Build a minimal valid Word .docx from a title and plain text."""
    paragraphs: list[str] = []
    safe_title = _xml_text(title.strip() or "Tijori Lite document")
    paragraphs.append(
        "<w:p><w:r><w:rPr><w:b/></w:rPr>"
        f'<w:t xml:space="preserve">{safe_title}</w:t></w:r></w:p>'
    )
    body_lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for line in body_lines:
        if line:
            paragraphs.append(
                f'<w:p><w:r><w:t xml:space="preserve">{_xml_text(line)}</w:t></w:r></w:p>'
            )
        else:
            paragraphs.append("<w:p/>")

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + "".join(paragraphs) + "<w:sectPr/></w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in (
            ("[Content_Types].xml", content_types),
            ("_rels/.rels", rels),
            ("word/document.xml", document_xml),
        ):
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()
