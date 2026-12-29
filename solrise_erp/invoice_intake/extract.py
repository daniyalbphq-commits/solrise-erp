# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Text extraction and field parsing for invoice attachments (docs/22).

The OCR libraries are imported lazily inside the extraction functions. A
missing runtime (Tesseract binary, poppler, a Python package) therefore never
breaks import or the scheduler: the caller gets an ``error`` string and holds
the attachment for review, while PDFs with a text layer keep flowing.
"""

import calendar
import datetime
import io
import mimetypes
import os
import re
import shutil

PDF_MAGIC = b"%PDF-"
MIN_TEXT_CHARS = 40
MAX_TEXT_CHARS = 50000
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}

_AMOUNT_KEYWORD = re.compile(
    r"\b(?:total\s+due|amount\s+due|balance\s+due|invoice\s+total|"
    r"total\s+amount|grand\s+total|amount\s+payable|please\s+pay|total)\b",
    re.IGNORECASE,
)
#: Requires comma grouping or cents, so phone numbers and account numbers are
#: not mistaken for money.
_MONEY = re.compile(
    r"(?:\$|usd\s*)?([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?|[0-9]+\.[0-9]{2})",
    re.IGNORECASE,
)

_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_DATE_RE = re.compile(
    r"\b(?:\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}-\d{1,2}-\d{2,4}|\d{4}-\d{1,2}-\d{1,2}|"
    r"(?:" + _MONTHS + r")[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{2,4}|"
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:" + _MONTHS + r")[a-z]*\.?,?\s+\d{2,4})\b",
    re.IGNORECASE,
)
_DATE_KEYWORD = re.compile(
    r"\b(?:invoice\s+date|bill\s+date|statement\s+date|date)\b", re.IGNORECASE
)
_DUE_KEYWORD = re.compile(
    r"\b(?:due\s+date|payment\s+due(?:\s+date)?|due\s+on|pay\s+by|due)\b",
    re.IGNORECASE,
)


def _to_float(value):
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    if number <= 0 or number > 1e9:
        return None
    return number


def parse_amount(text):
    """The invoice total, or ``None``.

    Looks for a money value after a total keyword and takes the last such
    line (totals follow subtotals). Falls back to the largest money value.
    """
    if not text:
        return None
    candidates = []
    for match in _AMOUNT_KEYWORD.finditer(text):
        window = text[match.end() : match.end() + 160]
        money = _MONEY.search(window)
        if not money:
            continue
        value = _to_float(money.group(1))
        if value is not None:
            candidates.append((match.start(), value))
    if candidates:
        candidates.sort(key=lambda pair: pair[0])
        return candidates[-1][1]

    values = [
        value
        for value in (_to_float(m.group(1)) for m in _MONEY.finditer(text))
        if value is not None
    ]
    return max(values) if values else None


def _parse_date_token(token, today):
    token = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", token, flags=re.IGNORECASE)
    token = re.sub(r"\s+", " ", token.replace(",", " ")).strip()
    token = re.sub(r"\bsept\b", "Sep", token, flags=re.IGNORECASE).title()
    formats = (
        "%m/%d/%Y",
        "%m/%d/%y",
        "%m-%d-%Y",
        "%m-%d-%y",
        "%Y-%m-%d",
        "%B %d %Y",
        "%b %d %Y",
        "%d %B %Y",
        "%d %b %Y",
    )
    max_year = (today.year + 2) if today else 2100
    for fmt in formats:
        try:
            parsed = datetime.datetime.strptime(token, fmt).date()
        except ValueError:
            continue
        if 1990 <= parsed.year <= max_year:
            return parsed.isoformat()
    return None


def parse_invoice_date(text, today=None):
    """The invoice date as ``YYYY-MM-DD``, or ``None``."""
    if not text:
        return None
    today = today or datetime.date.today()
    for match in _DATE_KEYWORD.finditer(text):
        window = text[match.end() : match.end() + 80]
        date_match = _DATE_RE.search(window)
        if date_match:
            parsed = _parse_date_token(date_match.group(0), today)
            if parsed:
                return parsed
    for date_match in _DATE_RE.finditer(text):
        parsed = _parse_date_token(date_match.group(0), today)
        if parsed:
            return parsed
    return None


def parse_due_date(text, today=None):
    """The printed payment due-date as ``YYYY-MM-DD``, or ``None``."""
    if not text:
        return None
    today = today or datetime.date.today()
    for match in _DUE_KEYWORD.finditer(text):
        window = text[match.end() : match.end() + 80]
        date_match = _DATE_RE.search(window)
        if date_match:
            parsed = _parse_date_token(date_match.group(0), today)
            if parsed:
                return parsed
    return None


def parse_terms_days(terms):
    """Days after the invoice date from a terms string, or ``None``.

    Handles ``Net 30``, ``30 Day EFT``, ``7 Day EFT``, ``COD`` and
    ``due on receipt``. A month-based term (``10th of Next Month``) needs the
    invoice date and is handled by ``due_date_from_terms``.
    """
    if not terms:
        return None
    folded = str(terms).lower()
    match = re.search(r"\bnet\s*(\d{1,3})\b", folded)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(\d{1,3})\s*days?\b", folded)
    if match:
        return int(match.group(1))
    if any(
        marker in folded
        for marker in ("cod", "cash on delivery", "due on receipt", "upon receipt", "immediate")
    ):
        return 0
    return None


def due_date_from_terms(invoice_date, terms):
    """ISO due date derived from the invoice date and a terms string, or ``None``."""
    if not invoice_date or not terms:
        return None
    try:
        base = datetime.date.fromisoformat(str(invoice_date)[:10])
    except ValueError:
        return None

    folded = str(terms).lower()
    match = re.search(
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+of\s+(?:the\s+)?(next\s+)?month\b", folded
    )
    if match:
        day = max(1, min(31, int(match.group(1))))
        year = base.year
        month = base.month + (1 if match.group(2) else 0)
        if month > 12:
            month -= 12
            year += 1
        last_day = calendar.monthrange(year, month)[1]
        return datetime.date(year, month, min(day, last_day)).isoformat()

    days = parse_terms_days(terms)
    if days is None:
        return None
    return (base + datetime.timedelta(days=days)).isoformat()


def content_file_name(filename, sha):
    """A stored File name unique to the content: `<sha12>-<original>`.

    The cloud_storage app versions a File whenever a new upload uses the same
    file_name, even with different bytes. Prefixing the content hash keeps two
    different invoices that are both called ``BLOP25A1.pdf`` separate while the
    original name stays visible.
    """
    original = os.path.basename(str(filename or "")).strip() or "attachment"
    stem, extension = os.path.splitext(original)
    stem = (stem or "attachment")[:100]
    extension = extension[:16]
    return "{0}-{1}{2}".format(str(sha or "")[:12], stem, extension)


def parse_fields(text):
    """The structured fields we read from an invoice's text."""
    return {
        "amount": parse_amount(text),
        "invoice_date": parse_invoice_date(text),
        "due_date": parse_due_date(text),
    }


def is_pdf(content, filename=""):
    return content[:5] == PDF_MAGIC or str(filename or "").lower().endswith(".pdf")


def is_image(content, filename=""):
    extension = os.path.splitext(str(filename or "").lower())[1]
    if extension in IMAGE_EXTENSIONS:
        return True
    return (
        content[:3] == b"\xff\xd8\xff"
        or content[:8] == b"\x89PNG\r\n\x1a\n"
        or content[:4] in (b"II*\x00", b"MM\x00*")
        or content[:4] == b"RIFF"
    )


def ocr_available():
    """True when the Tesseract binary and its Python bindings can be loaded."""
    if not shutil.which("tesseract"):
        return False
    try:
        import pytesseract  # noqa: F401
        from PIL import Image  # noqa: F401
    except Exception:
        return False
    return True


def _pdf_text_layer(content):
    """Text from a PDF's own text layer; empty string for a scan."""
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(content)) as pdf:
            pages = [(page.extract_text() or "") for page in pdf.pages[:5]]
        text = "\n".join(pages).strip()
        if text:
            return text
    except Exception:
        pass
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:5]).strip()
    except Exception:
        return ""


def _pdf_to_images(content, max_pages=3):
    """Rasterise the first pages of a PDF to PNG bytes."""
    from pdf2image import convert_from_bytes

    pages = convert_from_bytes(
        content, dpi=200, first_page=1, last_page=max(1, int(max_pages))
    )
    images = []
    for page in pages:
        buffer = io.BytesIO()
        page.convert("RGB").save(buffer, format="PNG")
        images.append(buffer.getvalue())
    return images


def _image_ocr(image_bytes):
    """Tesseract OCR for one image."""
    if not shutil.which("tesseract"):
        raise RuntimeError("tesseract binary is not installed")
    import pytesseract
    from PIL import Image

    image = Image.open(io.BytesIO(image_bytes))
    if image.mode not in ("L", "RGB"):
        image = image.convert("L")
    return pytesseract.image_to_string(image)


def _guess_image_mime(filename=""):
    mime = mimetypes.guess_type(str(filename or ""))[0]
    if mime and mime.startswith("image/"):
        return mime
    return "image/png"


def extract_text(filename, content, engine="Auto", vision_fn=None, max_pages=3):
    """Extract text from an attachment.

    Returns ``{"text": str, "method": str, "error": str | None}``. ``engine`` is
    one of ``Auto``, ``Tesseract``, ``Vision LLM`` or ``Off``. ``vision_fn``
    receives ``(image_bytes, mime)`` and returns text; it is only consulted
    when the engine allows it.
    """
    engine = (engine or "Auto").strip()
    result = {"text": "", "method": "none", "error": None}
    if not content:
        result["error"] = "empty attachment"
        return result

    try:
        if is_pdf(content, filename):
            text_layer = _pdf_text_layer(content)
            if len(text_layer) >= MIN_TEXT_CHARS:
                return {"text": text_layer, "method": "pdf-text", "error": None}
            if engine == "Off":
                return {
                    "text": text_layer,
                    "method": "pdf-text",
                    "error": "PDF has no text layer and OCR is disabled",
                }

            try:
                images = _pdf_to_images(content, max_pages=max_pages)
            except Exception as exc:  # noqa: BLE001 - report the runtime gap
                return {
                    "text": text_layer,
                    "method": "pdf-text" if text_layer else "none",
                    "error": "PDF page rasterization failed: {0}: {1}".format(
                        type(exc).__name__, exc
                    ),
                }

            tesseract_error = None
            if engine in ("Auto", "Tesseract"):
                try:
                    parts = [_image_ocr(image) for image in images]
                    ocr_text = "\n".join(part for part in parts if part).strip()
                    if ocr_text:
                        return {
                            "text": "\n".join(x for x in (text_layer, ocr_text) if x),
                            "method": "pdf-ocr",
                            "error": None,
                        }
                except Exception as exc:  # noqa: BLE001
                    tesseract_error = "{0}: {1}".format(type(exc).__name__, exc)

            if vision_fn and (
                engine == "Vision LLM" or (engine == "Auto" and tesseract_error)
            ):
                try:
                    for image in images:
                        vision_text = vision_fn(image, "image/png")
                        if vision_text:
                            return {
                                "text": vision_text,
                                "method": "pdf-vision",
                                "error": None,
                            }
                except Exception as exc:  # noqa: BLE001
                    return {
                        "text": text_layer,
                        "method": "pdf-text" if text_layer else "none",
                        "error": "Vision OCR failed: {0}: {1}".format(
                            type(exc).__name__, exc
                        ),
                    }

            return {
                "text": text_layer,
                "method": "pdf-text" if text_layer else "none",
                "error": tesseract_error
                or ("OCR unavailable" if not vision_fn else "no text extracted"),
            }

        if is_image(content, filename):
            if engine == "Off":
                return {"text": "", "method": "none", "error": "OCR is disabled"}
            tesseract_error = None
            if engine in ("Auto", "Tesseract"):
                try:
                    text = _image_ocr(content)
                    if text.strip():
                        return {"text": text.strip(), "method": "image-ocr", "error": None}
                except Exception as exc:  # noqa: BLE001
                    tesseract_error = "{0}: {1}".format(type(exc).__name__, exc)
            if vision_fn and (
                engine == "Vision LLM" or (engine == "Auto" and tesseract_error)
            ):
                try:
                    text = vision_fn(content, _guess_image_mime(filename))
                    if text:
                        return {"text": text, "method": "image-vision", "error": None}
                except Exception as exc:  # noqa: BLE001
                    return {
                        "text": "",
                        "method": "none",
                        "error": "Vision OCR failed: {0}: {1}".format(
                            type(exc).__name__, exc
                        ),
                    }
            return {
                "text": "",
                "method": "none",
                "error": tesseract_error or "no text extracted",
            }

        return {"text": "", "method": "none", "error": "unsupported attachment type"}
    except Exception as exc:  # noqa: BLE001 - never let extraction kill the job
        return {
            "text": "",
            "method": "none",
            "error": "{0}: {1}".format(type(exc).__name__, exc),
        }
