"""Document text extraction and minimal .docx generation for the UI.

Uses only the standard library plus system tools already expected on the host
(`pdftotext`, `pdftoppm`, `tesseract`, `soffice`). No uploaded content is ever
logged or embedded in exception messages.
"""

from __future__ import annotations

import io
import math
import os
import re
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


_OCR_PSM_MODES = ("3", "6", "11")
_PDF_RENDER_DPI = 300
_PDF_OCR_PAGE_LIMIT = 50
_OCR_STOP_CONFIDENCE = 93.0
_OCR_LOW_CONFIDENCE = 60.0

_OCR_SCRIPT_LANGUAGES: dict[str, str] = {
    "Latin": "eng",
    "Devanagari": "eng+hin+mar",
    "Bengali": "eng+ben",
    "Gujarati": "eng+guj",
    "Kannada": "eng+kan",
    "Malayalam": "eng+mal",
    "Oriya": "eng+ori",
    "Odia": "eng+ori",
    "Gurmukhi": "eng+pan",
    "Tamil": "eng+tam",
    "Telugu": "eng+tel",
}

_UPSCALE_FILTER = (
    "scale=w='if(lt(iw,1200),iw*2,iw)':"
    "h='if(lt(iw,1200),ih*2,ih)':flags=lanczos"
)
_FILTER_NORMALIZED = (
    _UPSCALE_FILTER
    + ",format=gray,normalize=blackpt=black:whitept=white:smoothing=0"
    + ",unsharp=5:5:1.2:5:5:0"
)
_FILTER_BINARY = (
    _UPSCALE_FILTER
    + ",format=gray,eq=contrast=1.9:brightness=0.05:gamma=1.1"
    + ",median=radius=1"
    + ",lutyuv=y='if(lt(val,150),0,255)'"
    + ",unsharp=3:3:0.8:3:3:0"
)
_FILTER_DENOISED = (
    _UPSCALE_FILTER
    + ",format=gray,hqdn3d=1.5:1.5:2:2"
    + ",normalize=blackpt=black:whitept=white:smoothing=0"
    + ",unsharp=5:5:1.2:5:5:0"
)
_FILTER_INVERTED = (
    _UPSCALE_FILTER
    + ",format=gray,negate"
    + ",normalize=blackpt=black:whitept=white:smoothing=0"
    + ",unsharp=5:5:1.2:5:5:0"
)


@dataclass
class _OcrPass:
    text: str
    confidence: float | None
    words: int
    skew_deg: float | None = None


def _parse_tsv_metrics(raw: str) -> tuple[float | None, int, float | None]:
    """Return confidence, word count and skew estimate from Tesseract TSV."""
    lines: dict[tuple[str, str, str], list[tuple[float, float]]] = {}
    conf_sum = 0.0
    conf_weight = 0
    words = 0
    for row in raw.splitlines()[1:]:
        parts = row.split("\t")
        if len(parts) < 12 or parts[0] != "5":
            continue
        word = "\t".join(parts[11:]).strip()
        if not word:
            continue
        words += 1
        try:
            conf = float(parts[10])
        except ValueError:
            conf = -1.0
        if conf >= 0:
            weight = max(1, len(word))
            conf_sum += conf * weight
            conf_weight += weight
        try:
            left = float(parts[6])
            top = float(parts[7])
            width = float(parts[8])
            height = float(parts[9])
        except ValueError:
            continue
        key = (parts[2], parts[3], parts[4])
        lines.setdefault(key, []).append((left + width / 2.0, top + height / 2.0))

    slopes: list[float] = []
    for points in lines.values():
        if len(points) < 2:
            continue
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        if max(xs) - min(xs) < 40.0:
            continue
        count = len(points)
        sum_x = sum(xs)
        sum_y = sum(ys)
        sum_xx = sum(x * x for x in xs)
        sum_xy = sum(x * y for x, y in zip(xs, ys, strict=True))
        denom = count * sum_xx - sum_x * sum_x
        if denom <= 0:
            continue
        slope = (count * sum_xy - sum_x * sum_y) / denom
        if abs(slope) <= 0.5:
            slopes.append(slope)

    skew_deg: float | None = None
    if slopes:
        slopes.sort()
        skew_deg = math.degrees(math.atan(slopes[len(slopes) // 2]))
    confidence = conf_sum / conf_weight if conf_weight else None
    return confidence, words, skew_deg


def _score_ocr_pass(result: _OcrPass) -> float:
    text = result.text.strip()
    if not text:
        return -1.0
    base = result.confidence if result.confidence is not None else 65.0
    words = max(1, result.words or len(text.split()))
    alnum = sum(ch.isalnum() for ch in text if not ch.isspace())
    nonspace = sum(1 for ch in text if not ch.isspace())
    ratio = alnum / nonspace if nonspace else 0.0
    penalty = max(0.0, 0.55 - ratio) * 60.0
    penalty += text.count("\ufffd") * 3.0
    return base + min(15.0, 4.0 * math.log1p(words)) - penalty


def _pick_best(best: _OcrPass | None, candidate: _OcrPass) -> _OcrPass | None:
    if not candidate.text.strip():
        return best
    if best is None or not best.text.strip():
        return candidate
    if _score_ocr_pass(candidate) > _score_ocr_pass(best):
        return candidate
    return best


def _ocr_pass(
    path: Path,
    mode: str,
    outbase: Path,
    timeout: int,
    lang: str,
) -> _OcrPass:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        raise DocumentError("image OCR tool is not available")
    proc = _run_tool(
        [
            tesseract,
            str(path),
            str(outbase),
            "-l",
            lang,
            "--dpi",
            "300",
            "-c",
            "tessedit_create_txt=1",
            "-c",
            "tessedit_create_tsv=1",
            "-c",
            "preserve_interword_spaces=1",
            "--psm",
            mode,
        ],
        timeout=timeout,
    )
    if proc.returncode != 0:
        if lang != "eng":
            return _ocr_pass(path, mode, outbase, timeout, "eng")
        return _OcrPass("", None, 0, None)
    txt_path = Path(str(outbase) + ".txt")
    tsv_path = Path(str(outbase) + ".tsv")
    if txt_path.exists():
        text = txt_path.read_text(encoding="utf-8", errors="replace")
    else:
        text = proc.stdout.decode("utf-8", errors="replace")
    if tsv_path.exists():
        raw_tsv = tsv_path.read_text(encoding="utf-8", errors="replace")
        confidence, words, skew_deg = _parse_tsv_metrics(raw_tsv)
    else:
        confidence = None
        words = len(text.split()) if text.strip() else 0
        skew_deg = None
    return _OcrPass(text=text, confidence=confidence, words=words, skew_deg=skew_deg)


def _run_ffmpeg_filter(
    src: Path,
    dst: Path,
    filter_chain: str,
    timeout: int = 30,
) -> Path | None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        proc = _run_tool(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src),
                "-vf",
                filter_chain,
                "-frames:v",
                "1",
                str(dst),
            ],
            timeout=timeout,
        )
    except DocumentError:
        return None
    if proc.returncode != 0 or not dst.exists():
        return None
    return dst


def _variant_specs() -> list[tuple[str, str | None]]:
    specs: list[tuple[str, str | None]] = []
    if shutil.which("ffmpeg"):
        specs.append(("normalized", _FILTER_NORMALIZED))
        specs.append(("binary", _FILTER_BINARY))
    specs.append(("original", None))
    if shutil.which("ffmpeg"):
        specs.append(("denoised", _FILTER_DENOISED))
        specs.append(("inverted", _FILTER_INVERTED))
    return specs


def _ocr_candidates(
    source: Path,
    workdir: Path,
    timeout: int,
    lang: str,
) -> tuple[_OcrPass, Path]:
    workdir.mkdir(parents=True, exist_ok=True)
    specs = _variant_specs()
    best: _OcrPass | None = None
    best_path = source
    pass_index = 0
    for name, filter_chain in specs:
        if (
            best is not None
            and best.confidence is not None
            and best.confidence >= _OCR_STOP_CONFIDENCE
        ):
            break
        if (
            name == "denoised"
            and best is not None
            and best.confidence is not None
            and best.confidence >= 86.0
        ):
            continue
        if (
            name == "inverted"
            and best is not None
            and best.confidence is not None
            and best.confidence >= 72.0
        ):
            continue
        if filter_chain is None:
            variant = source
        else:
            variant_dst = workdir / f"{name}.png"
            variant = _run_ffmpeg_filter(source, variant_dst, filter_chain)
            if variant is None:
                continue

        pass_index += 1
        primary = _ocr_pass(
            variant, _OCR_PSM_MODES[0], workdir / f"pass-{pass_index}", timeout, lang
        )
        if primary.text.strip() and primary.confidence is None:
            return primary, variant
        if primary.text.strip():
            new_best = _pick_best(best, primary)
            if new_best is primary:
                best = primary
                best_path = variant
        elif best is None:
            best = primary

        needs_fallback = not primary.text.strip() or (
            primary.confidence is not None and primary.confidence < 70.0
        )
        if needs_fallback:
            for mode in ("6", "11"):
                if mode == "11":
                    if (
                        best is not None
                        and best.text.strip()
                        and (best.confidence is None or best.confidence >= 55.0)
                    ):
                        break
                pass_index += 1
                fallback = _ocr_pass(
                    variant,
                    mode,
                    workdir / f"pass-{pass_index}",
                    timeout,
                    lang,
                )
                if fallback.text.strip() and fallback.confidence is None:
                    return fallback, variant
                new_best = _pick_best(best, fallback)
                if new_best is fallback:
                    best = fallback
                    best_path = variant
                if fallback.text.strip() and (
                    fallback.confidence is not None and fallback.confidence >= 72.0
                ):
                    break
    return best or _OcrPass("", None, 0, None), best_path


def _run_osd(path: Path, timeout: int = 30) -> tuple[int | None, str | None]:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        return None, None
    try:
        proc = _run_tool(
            [tesseract, str(path), "stdout", "--psm", "0", "-l", "osd"],
            timeout=min(timeout, 30),
        )
    except DocumentError:
        return None, None
    if proc.returncode != 0:
        return None, None
    output = proc.stdout.decode("utf-8", errors="replace")
    rotate_match = re.search(r"Rotate:\s*(\d+)", output)
    script_match = re.search(r"Script:\s*([A-Za-z]+)", output)
    rotate = int(rotate_match.group(1)) if rotate_match else None
    script = script_match.group(1) if script_match else None
    return rotate, script


def _language_for_script(script: str | None) -> str:
    if not script:
        return "eng"
    return _OCR_SCRIPT_LANGUAGES.get(script, "eng")


def _rotate_image_quarter(path: Path, dst: Path, rotate: int) -> Path | None:
    if rotate == 90:
        filter_chain = "transpose=1"
    elif rotate == 180:
        filter_chain = "hflip,vflip"
    elif rotate == 270:
        filter_chain = "transpose=2"
    else:
        return path
    return _run_ffmpeg_filter(path, dst, filter_chain)


def _deskew_image(path: Path, dst: Path, skew_deg: float) -> Path | None:
    angle = -math.radians(skew_deg)
    filter_chain = (
        f"rotate={angle:.6f}:"
        f"ow=rotw({angle:.6f}):oh=roth({angle:.6f}):c=white"
    )
    return _run_ffmpeg_filter(path, dst, filter_chain)


def _ocr_image_detailed(path: Path, timeout: int = 60) -> tuple[str, float | None]:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        raise DocumentError("image OCR tool is not available")
    with tempfile.TemporaryDirectory(prefix="tijori-ocr-") as tmp:
        work = Path(tmp)
        active_lang = "eng"
        best, best_path = _ocr_candidates(
            path, work / "initial", timeout, active_lang
        )
        if best.text.strip() and best.confidence is None:
            return best.text, best.confidence

        needs_osd = not best.text.strip() or (
            best.confidence is not None and best.confidence < 78.0
        )
        if needs_osd:
            rotate, script = _run_osd(path, timeout)
            detected_lang = _language_for_script(script)
            corrected = path
            if rotate in (90, 180, 270):
                rotated = _rotate_image_quarter(path, work / "rotated.png", rotate)
                if rotated is not None:
                    corrected = rotated
            if corrected is not path or detected_lang != active_lang:
                active_lang = detected_lang
                candidate, candidate_path = _ocr_candidates(
                    corrected, work / "corrected", timeout, active_lang
                )
                if not candidate.text.strip() and not best.text.strip():
                    best = candidate
                elif candidate.text.strip() and (
                    not best.text.strip()
                    or _score_ocr_pass(candidate) > _score_ocr_pass(best)
                ):
                    best = candidate
                    best_path = candidate_path

        if (
            best.text.strip()
            and best.skew_deg is not None
            and abs(best.skew_deg) >= 0.8
            and best_path.exists()
        ):
            deskewed = _deskew_image(best_path, work / "deskewed.png", best.skew_deg)
            if deskewed is not None:
                candidate, _candidate_path = _ocr_candidates(
                    deskewed, work / "deskewed-ocr", timeout, active_lang
                )
                if candidate.text.strip() and (
                    not best.text.strip()
                    or _score_ocr_pass(candidate) > _score_ocr_pass(best)
                ):
                    best = candidate

        return best.text, best.confidence


def _ocr_image(path: Path, timeout: int = 60) -> str:
    text, _confidence = _ocr_image_detailed(path, timeout=timeout)
    return text


def _is_useful_text(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 8:
        return False
    tokens = re.findall(r"[A-Za-z0-9]+", stripped)
    if not tokens:
        return False
    if len(tokens) < 2 and len(stripped) < 12:
        return False
    nonspace = sum(1 for ch in stripped if not ch.isspace())
    alnum = sum(ch.isalnum() for ch in stripped if not ch.isspace())
    if nonspace and alnum / nonspace < 0.35:
        return False
    if stripped.count("\ufffd") > max(2, int(len(stripped) * 0.05)):
        return False
    printable = sum(1 for ch in stripped if ch.isprintable() or ch in "\n\t\r")
    return printable / len(stripped) >= 0.85


def _pdf_page_count(src: Path, timeout: int = 30) -> int | None:
    pdfinfo = shutil.which("pdfinfo")
    if not pdfinfo:
        return None
    try:
        proc = _run_tool([pdfinfo, str(src)], timeout=timeout)
    except DocumentError:
        return None
    if proc.returncode != 0:
        return None
    output = proc.stdout.decode("utf-8", errors="replace")
    match = re.search(r"^Pages:\s+(\d+)", output, re.MULTILINE)
    return int(match.group(1)) if match else None


def _ocr_pdf_page(
    src: Path,
    page_no: int,
    timeout: int = 120,
) -> tuple[str, float | None]:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        return "", None
    with tempfile.TemporaryDirectory(prefix="tijori-pdfpage-") as tmp:
        prefix = Path(tmp) / "page"
        proc = _run_tool(
            [
                pdftoppm,
                "-png",
                "-r",
                str(_PDF_RENDER_DPI),
                "-f",
                str(page_no),
                "-l",
                str(page_no),
                str(src),
                str(prefix),
            ],
            timeout=timeout,
        )
        if proc.returncode != 0:
            return "", None
        rendered = sorted(Path(tmp).glob("page-*.png"))
        if not rendered:
            return "", None
        text, confidence = _ocr_image_detailed(rendered[0], timeout=timeout)
        return text.strip(), confidence


def _ocr_rendered_pages(
    pages: list[Path], timeout: int = 60
) -> list[tuple[str, float | None]]:
    def _ocr_page(page: Path) -> tuple[str, float | None]:
        text, confidence = _ocr_image_detailed(page, timeout=timeout)
        return text.strip(), confidence

    workers = min(len(pages), max(1, min(4, os.cpu_count() or 1)))
    if workers <= 1:
        return [_ocr_page(page) for page in pages]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_ocr_page, pages))


def _extract_pdf(data: bytes) -> tuple[str, list[str]]:
    warnings: list[str] = []
    pdftext = shutil.which("pdftotext")
    if not pdftext:
        raise DocumentError("PDF extraction tool is not available")
    with tempfile.TemporaryDirectory(prefix="tijori-pdf-") as tmp:
        src = Path(tmp) / "upload.pdf"
        src.write_bytes(data)
        proc = _run_tool([pdftext, "-layout", str(src), "-"], timeout=120)
        if proc.returncode != 0:
            raise DocumentError("could not read PDF document")
        full_text = proc.stdout.decode("utf-8", errors="replace")
        page_count = _pdf_page_count(src)
        pdftoppm = shutil.which("pdftoppm")
        tesseract = shutil.which("tesseract")

        if page_count is None:
            if _is_useful_text(full_text):
                return full_text, warnings
            if not pdftoppm or not tesseract:
                raise DocumentError("no readable text found in PDF")
            prefix = Path(tmp) / "page"
            proc = _run_tool(
                [
                    pdftoppm,
                    "-png",
                    "-r",
                    str(_PDF_RENDER_DPI),
                    "-f",
                    "1",
                    "-l",
                    str(_PDF_OCR_PAGE_LIMIT),
                    str(src),
                    str(prefix),
                ],
                timeout=120,
            )
            if proc.returncode != 0:
                raise DocumentError("no readable text found in PDF")
            pages = sorted(Path(tmp).glob("page-*.png"))
            results = _ocr_rendered_pages(pages, timeout=60)
            chunks = [text for text, _conf in results if text]
            if not chunks:
                raise DocumentError("no readable text found in PDF")
            warnings.append(
                "PDF text was extracted with OCR; check for recognition errors."
            )
            if any(
                conf is not None and conf < _OCR_LOW_CONFIDENCE
                for _text, conf in results
            ):
                warnings.append(
                    "Some OCR text had low recognition confidence; "
                    "verify against the original document."
                )
            return "\n\n".join(chunks), warnings

        raw_pages = full_text.split("\f")
        if len(raw_pages) > page_count:
            raw_pages = raw_pages[:page_count]
        while len(raw_pages) < page_count:
            raw_pages.append("")

        page_texts = list(raw_pages)
        needed = [
            index
            for index, page_text in enumerate(raw_pages)
            if not _is_useful_text(page_text)
        ]
        if not needed:
            return full_text, warnings

        renderable = [index for index in needed if index < _PDF_OCR_PAGE_LIMIT]
        if len(renderable) < len(needed):
            warnings.append(
                f"Only the first {_PDF_OCR_PAGE_LIMIT} PDF pages were OCR-processed."
            )
        if renderable and (not pdftoppm or not tesseract):
            if not any(_is_useful_text(text) for text in page_texts):
                raise DocumentError("no readable text found in PDF")
            warnings.append(
                "PDF OCR tools are not available; scanned pages were skipped."
            )
            renderable = []

        results: dict[int, tuple[str, float | None]] = {}
        if renderable:
            workers = min(len(renderable), max(1, min(4, os.cpu_count() or 1)))
            if workers <= 1:
                for index in renderable:
                    results[index] = _ocr_pdf_page(src, index + 1, timeout=120)
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = {
                        index: pool.submit(_ocr_pdf_page, src, index + 1, 120)
                        for index in renderable
                    }
                    for index, future in futures.items():
                        results[index] = future.result()

        used_ocr = False
        low_confidence = False
        for index, (page_text, confidence) in results.items():
            if page_text:
                page_texts[index] = page_text
                used_ocr = True
                if confidence is not None and confidence < _OCR_LOW_CONFIDENCE:
                    low_confidence = True

        chunks = [page_text.strip() for page_text in page_texts if page_text.strip()]
        if not chunks:
            raise DocumentError("no readable text found in PDF")
        if used_ocr:
            warnings.append(
                "PDF text was extracted with OCR; check for recognition errors."
            )
            if low_confidence:
                warnings.append(
                    "Some OCR text had low recognition confidence; "
                    "verify against the original document."
                )
        return "\n\n".join(chunks), warnings


def _extract_image(data: bytes, ext: str) -> tuple[str, list[str]]:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        raise DocumentError("image OCR tool is not available")
    with tempfile.TemporaryDirectory(prefix="tijori-img-") as tmp:
        src = Path(tmp) / f"upload{ext}"
        src.write_bytes(data)
        text, confidence = _ocr_image_detailed(src, timeout=60)
        if not text.strip():
            raise DocumentError("no readable text found in image")
        warnings = ["Image text was extracted with OCR; check for recognition errors."]
        if confidence is not None and confidence < _OCR_LOW_CONFIDENCE:
            warnings.append(
                "Some OCR text had low recognition confidence; "
                "verify against the original document."
            )
        return text, warnings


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
