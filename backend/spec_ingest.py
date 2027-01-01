"""Unified specification document loader (text, markdown, TSV, RST, DOCX, PDF).

Uses only Python stdlib for `.txt`, `.md`, `.rst`, `.tsv`, `.csv`, `.json`, and
`.docx` (OOXML `word/document.xml`). Uses `pypdf` or `pymupdf` (`fitz`) when
installed for `.pdf` files, raising a clear `RuntimeError` if neither is present.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Union
from xml.etree import ElementTree as ET

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _extract_docx_text(data: bytes) -> str:
    """Extract paragraphs and tables (as TSV rows) from a `.docx` byte stream."""
    out: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Invalid DOCX: missing word/document.xml")
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find(f"{_W_NS}body")
    if body is None:
        return ""
    for child in body:
        if child.tag == f"{_W_NS}p":
            txt = "".join(t.text or "" for t in child.iter(f"{_W_NS}t")).strip()
            if txt:
                out.append(txt)
        elif child.tag == f"{_W_NS}tbl":
            for tr in child.findall(f"{_W_NS}tr"):
                cells = []
                for tc in tr.findall(f"{_W_NS}tc"):
                    ctxt = " ".join(
                        "".join(t.text or "" for t in p.iter(f"{_W_NS}t")).strip()
                        for p in tc.findall(f"{_W_NS}p")
                    ).strip()
                    cells.append(ctxt)
                if any(cells):
                    out.append("\t".join(cells))
            out.append("")
    return "\n".join(out)


def _extract_pdf_text(data: bytes) -> str:
    """Extract text from a `.pdf` byte stream via `pypdf` or `fitz` when installed."""
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((p.extract_text() or "") for p in reader.pages)
    except ImportError:
        pass
    try:
        import fitz  # type: ignore

        doc = fitz.open(stream=data, filetype="pdf")
        return "\n\n".join(page.get_text("text") for page in doc)
    except ImportError as exc:
        raise RuntimeError(
            "PDF ingestion requires `pypdf` or `pymupdf` (`pip install pypdf`)."
        ) from exc


def load_spec_text(source: Union[str, Path, bytes], *, filename: str = "") -> str:
    """Load specification text from a file path, raw bytes, or inline string."""
    if isinstance(source, bytes):
        ext = Path(filename).suffix.lower()
        if ext == ".docx":
            return _extract_docx_text(source)
        if ext == ".pdf":
            return _extract_pdf_text(source)
        return source.decode("utf-8", errors="replace")

    if isinstance(source, Path):
        ext = source.suffix.lower()
        data = source.read_bytes()
        if ext == ".docx":
            return _extract_docx_text(data)
        if ext == ".pdf":
            return _extract_pdf_text(data)
        return data.decode("utf-8", errors="replace")

    # `source` is str: treat as path if it points to an existing file.
    p = Path(source)
    if len(source) < 260 and "\n" not in source and p.exists() and p.is_file():
        return load_spec_text(p)
    return source
