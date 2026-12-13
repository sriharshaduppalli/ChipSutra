"""Plain text out of uploaded specification files.

PDF needs `pypdf` (soft dependency, listed in requirements-oss.txt). DOCX is a
zip of XML, so it is read with the standard library. Everything else is
treated as UTF-8 text. Returns "" when nothing readable is found; callers
then refuse with `no_port_list` instead of guessing.
"""
from __future__ import annotations

import html
import io
import re
import zipfile
from typing import Optional

TEXT_EXTS = {"v", "sv", "vh", "svh", "vhd", "vhdl", "txt", "md", "markdown", "rst", "json", "csv", "log", "rpt", "lib", "sdc", "xml", "yaml", "yml", "hjson"}
SPEC_EXTS = {"pdf", "docx", "md", "markdown", "txt", "rst"}

_MAX_PDF_PAGES = 60


def pdf_to_text(data: bytes, *, max_pages: int = _MAX_PDF_PAGES) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception:
        return ""
    parts = []
    for page in list(reader.pages)[:max_pages]:
        try:
            parts.append(page.extract_text() or "")
        except Exception:
            continue
    return "\n".join(parts).strip()


def docx_to_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
    except Exception:
        return ""
    # Paragraph and table-cell ends become newlines; tabs stay tabs.
    xml = re.sub(r"</w:p>|</w:tc>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    return html.unescape(text).strip()


def extract_text(data: bytes, ext: str) -> str:
    """Best-effort text for an uploaded file; "" when it cannot be read."""
    e = (ext or "").lower().lstrip(".")
    if not data:
        return ""
    if e == "pdf":
        return pdf_to_text(data)
    if e == "docx":
        return docx_to_text(data)
    return data.decode("utf-8", errors="ignore")


def pdf_support() -> Optional[str]:
    """Installed pypdf version, or None when PDF specs cannot be read."""
    try:
        import pypdf  # type: ignore

        return getattr(pypdf, "__version__", "installed")
    except Exception:
        return None
