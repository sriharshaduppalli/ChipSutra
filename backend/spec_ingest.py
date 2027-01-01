"""Unified layout-aware specification document loader.

Supports `.txt`, `.md`, `.rst`, `.tsv`, `.csv`, `.json`, `.docx`, `.pdf`,
and raw inline strings.

PDF extraction backend priority (graceful degradation, zero hard torch deps):
  1. `docling` (MIT, optional) — best structured table understanding (TableFormer)
  2. `pdfplumber` (MIT, optional) — lightweight CPU table extractor
  3. `pypdf` (default in `requirements-oss.txt`) / `pymupdf` (`fitz`) fallback

`load_spec_text()` remains 100% backward-compatible.
`load_spec_bundle()` returns a Pydantic `SpecBundle` carrying clean text,
cell-exact tables, figure/caption spans, and extractor metadata.
"""
from __future__ import annotations

import io
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import List, Optional, Tuple, Union
from xml.etree import ElementTree as ET

from pydantic import BaseModel, Field

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_FIGURE_CAPTION_RE = re.compile(r"^\s*(?:Figure|Fig\.?)\s+(\d+)[.:\s-]+(.{0,120})$", re.IGNORECASE)
_TABLE_CAPTION_RE = re.compile(r"^\s*Table\s+(\d+)[.:\s-]+(.{0,120})$", re.IGNORECASE)
_BIT_SEQ_ROW_RE = re.compile(r"^(?:[01]\s+){5,}[01]\s*$")


class ExtractedTable(BaseModel):
    """Cell-exact table extracted from PDF, DOCX, or structured text."""

    id: str = ""
    page: int = 1
    caption: str = ""
    headers: List[str] = Field(default_factory=list)
    rows: List[List[str]] = Field(default_factory=list)
    source: str = "text_heuristic"  # docling | pdfplumber | docx_xml | text_heuristic


class ExtractedFigure(BaseModel):
    """Figure/diagram region metadata for optional vision/OCR follow-up."""

    id: str = ""
    page: int = 1
    caption: str = ""
    text_span: str = ""


class SpecBundle(BaseModel):
    """Structured specification bundle passed into `SpecIR` builders."""

    source_type: str = "text"
    extractor_used: str = "raw"
    raw_text: str = ""
    clean_text: str = ""
    pages: List[str] = Field(default_factory=list)
    tables: List[ExtractedTable] = Field(default_factory=list)
    figures: List[ExtractedFigure] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


def _strip_repeated_headers_footers(pages: List[str]) -> List[str]:
    """Remove running header/footer lines that repeat identically across >= 2 pages."""
    if len(pages) < 2:
        return pages
    edge_counts: Counter[str] = Counter()
    for pg in pages:
        lines = [ln.strip() for ln in pg.splitlines() if ln.strip()]
        seen_on_page = set(lines[:3] + lines[-3:])
        for ln in seen_on_page:
            if len(ln) >= 6:
                edge_counts[ln] += 1
    drop = {ln for ln, c in edge_counts.items() if c >= 2}
    # Also drop lines matching common "Page N(M)" footer patterns when repeated.
    cleaned_pages: List[str] = []
    for pg in pages:
        kept: List[str] = []
        for ln in pg.splitlines():
            s = ln.strip()
            if s in drop:
                continue
            if re.match(r"^(?:Technical Note|Page)\s+\d+\s+\d+\(\d+\)$", s, re.IGNORECASE):
                continue
            kept.append(ln)
        cleaned_pages.append("\n".join(kept))
    return cleaned_pages


def _clean_pdf_text(text: str) -> str:
    """Normalize common PDF whitespace/kerning glitches without altering bit/hex literals."""
    s = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\u00a0", " ")
    # Rejoin hyphenated line breaks like "accele-\nration" -> "acceleration"
    s = re.sub(r"([a-z]{2,})-\n([a-z]{2,})", r"\1\2", s)
    # Collapse runs of spaces inside prose lines while keeping multi-space table separation modest
    out_lines: List[str] = []
    for ln in s.splitlines():
        if "\t" in ln or "|" in ln:
            out_lines.append(ln)
            continue
        # Fix common single-space PDF kerning artifacts on well-known short splits like "SC K" or "CS B"
        ln = re.sub(r"\bSC\s+K\b", "SCK", ln)
        ln = re.sub(r"\bCS\s+B\b", "CSB", ln)
        ln = re.sub(r"\bMO\s+SI\b", "MOSI", ln)
        ln = re.sub(r"\bMI\s+SO\b", "MISO", ln)
        out_lines.append(ln)
    return "\n".join(out_lines)


def _extract_figures_from_pages(pages: List[str]) -> List[ExtractedFigure]:
    figs: List[ExtractedFigure] = []
    for pno, pg in enumerate(pages, start=1):
        for m in _FIGURE_CAPTION_RE.finditer(pg):
            figs.append(
                ExtractedFigure(
                    id=f"FIG-{m.group(1)}",
                    page=pno,
                    caption=m.group(0).strip(),
                )
            )
    return figs


def _is_noise_table(headers: List[str], rows: List[List[str]]) -> bool:
    """Filter out waveform bit-sequences falsely detected as tables."""
    joined_h = " ".join(h.strip() for h in headers if h is not None)
    if _BIT_SEQ_ROW_RE.match(joined_h):
        return True
    non_empty = [c.strip() for c in headers if (c or "").strip()]
    if not non_empty and not rows:
        return True
    return False


def _extract_docx_bundle(data: bytes) -> SpecBundle:
    """Extract paragraphs and cell-exact OOXML tables from a `.docx` byte stream."""
    out_lines: List[str] = []
    tables: List[ExtractedTable] = []
    tbl_idx = 0
    last_caption = ""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Invalid DOCX: missing word/document.xml")
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find(f"{_W_NS}body")
    if body is None:
        return SpecBundle(source_type="docx", extractor_used="docx_xml")

    for child in body:
        if child.tag == f"{_W_NS}p":
            txt = "".join(t.text or "" for t in child.iter(f"{_W_NS}t")).strip()
            if txt:
                out_lines.append(txt)
                if _TABLE_CAPTION_RE.match(txt):
                    last_caption = txt
        elif child.tag == f"{_W_NS}tbl":
            raw_rows: List[List[str]] = []
            for tr in child.findall(f"{_W_NS}tr"):
                cells = [
                    " ".join(
                        "".join(t.text or "" for t in p.iter(f"{_W_NS}t")).strip()
                        for p in tc.findall(f"{_W_NS}p")
                    ).strip()
                    for tc in tr.findall(f"{_W_NS}tc")
                ]
                if any(cells):
                    raw_rows.append(cells)
                    out_lines.append("\t".join(cells))
            if raw_rows:
                tbl_idx += 1
                tables.append(
                    ExtractedTable(
                        id=f"TBL-{tbl_idx:02d}",
                        page=1,
                        caption=last_caption,
                        headers=raw_rows[0],
                        rows=raw_rows[1:],
                        source="docx_xml",
                    )
                )
                last_caption = ""
            out_lines.append("")

    raw = "\n".join(out_lines)
    return SpecBundle(
        source_type="docx",
        extractor_used="docx_xml",
        raw_text=raw,
        clean_text=raw,
        pages=[raw],
        tables=tables,
        figures=_extract_figures_from_pages([raw]),
    )


def _extract_pdf_docling(data: bytes, filename: str) -> Optional[SpecBundle]:
    """Optional IBM Docling (MIT) extractor for high-accuracy PDF table extraction."""
    try:
        import tempfile
        from docling.document_converter import DocumentConverter  # type: ignore
    except ImportError:
        return None

    suffix = Path(filename or "spec.pdf").suffix or ".pdf"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        converter = DocumentConverter()
        result = converter.convert(tmp.name)
        doc = result.document
        md = doc.export_to_markdown()
        tables: List[ExtractedTable] = []
        for idx, tbl in enumerate(getattr(doc, "tables", []) or [], start=1):
            try:
                df = tbl.export_to_dataframe()
                headers = [str(c).strip() for c in list(df.columns)]
                rows = [[str(v).strip() for v in r] for r in df.values.tolist()]
            except Exception:
                continue
            if _is_noise_table(headers, rows):
                continue
            prov = getattr(tbl, "prov", None) or []
            pno = int(getattr(prov[0], "page_no", 1)) if prov else 1
            tables.append(
                ExtractedTable(
                    id=f"TBL-{idx:02d}",
                    page=pno,
                    caption="",
                    headers=headers,
                    rows=rows,
                    source="docling",
                )
            )
    clean = _clean_pdf_text(md)
    pages = [clean]
    return SpecBundle(
        source_type="pdf",
        extractor_used="docling",
        raw_text=md,
        clean_text=clean,
        pages=pages,
        tables=tables,
        figures=_extract_figures_from_pages(pages),
    )


def _extract_pdf_pdfplumber(data: bytes) -> Optional[SpecBundle]:
    """Optional `pdfplumber` (MIT) lightweight CPU PDF extractor."""
    try:
        import pdfplumber  # type: ignore
    except ImportError:
        return None

    pages: List[str] = []
    tables: List[ExtractedTable] = []
    tidx = 0
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            pages.append(page.extract_text() or "")
            for raw_tbl in page.extract_tables() or []:
                cleaned = [
                    [(c or "").replace("\n", " ").strip() for c in row]
                    for row in raw_tbl
                    if row and any((c or "").strip() for c in row)
                ]
                if len(cleaned) < 2:
                    continue
                # Drop spacer columns that are empty across every row.
                ncols = max(len(r) for r in cleaned)
                keep_cols = [
                    ci for ci in range(ncols)
                    if any(ci < len(r) and r[ci] for r in cleaned)
                ]
                cleaned = [[r[ci] if ci < len(r) else "" for ci in keep_cols] for r in cleaned]
                if len(cleaned[0]) < 2 or _is_noise_table(cleaned[0], cleaned[1:]):
                    continue
                tidx += 1
                tables.append(
                    ExtractedTable(
                        id=f"TBL-{tidx:02d}",
                        page=pno,
                        headers=cleaned[0],
                        rows=cleaned[1:],
                        source="pdfplumber",
                    )
                )
    raw = "\n\n".join(pages)
    clean_pages = [_clean_pdf_text(p) for p in _strip_repeated_headers_footers(pages)]
    return SpecBundle(
        source_type="pdf",
        extractor_used="pdfplumber",
        raw_text=raw,
        clean_text="\n\n".join(clean_pages),
        pages=clean_pages,
        tables=tables,
        figures=_extract_figures_from_pages(clean_pages),
    )


def _extract_pdf_basic_pages(data: bytes) -> Tuple[List[str], str]:
    """Extract PDF page text using `pypdf` or `fitz` (PyMuPDF)."""
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(io.BytesIO(data))
        return [(p.extract_text() or "") for p in reader.pages], "pypdf"
    except ImportError:
        pass
    try:
        import fitz  # type: ignore

        doc = fitz.open(stream=data, filetype="pdf")
        return [page.get_text("text") for page in doc], "pymupdf"
    except ImportError as exc:
        raise RuntimeError(
            "PDF ingestion requires `pypdf` or `pymupdf` (`pip install pypdf`)."
        ) from exc


def _extract_pdf_text(data: bytes) -> str:
    """Extract text from a `.pdf` byte stream via `pypdf` or `fitz` when installed."""
    pages, _ = _extract_pdf_basic_pages(data)
    return "\n\n".join(pages)


def _extract_pdf_bundle(data: bytes, filename: str = "", *, prefer_docling: bool = True) -> SpecBundle:
    warnings: List[str] = []
    if prefer_docling:
        docling_res = _extract_pdf_docling(data, filename)
        if docling_res is not None:
            return docling_res
    plumber_res = _extract_pdf_pdfplumber(data)
    if plumber_res is not None:
        return plumber_res

    pages, engine = _extract_pdf_basic_pages(data)
    warnings.append(
        f"Using basic `{engine}` text extractor; install `docling` or `pdfplumber` for cell-exact PDF table extraction."
    )
    raw = "\n\n".join(pages)
    clean_pages = [_clean_pdf_text(p) for p in _strip_repeated_headers_footers(pages)]
    return SpecBundle(
        source_type="pdf",
        extractor_used=engine,
        raw_text=raw,
        clean_text="\n\n".join(clean_pages),
        pages=clean_pages,
        tables=[],
        figures=_extract_figures_from_pages(clean_pages),
        warnings=warnings,
    )


def load_spec_bundle(
    source: Union[str, Path, bytes],
    *,
    filename: str = "",
    prefer_docling: bool = True,
) -> SpecBundle:
    """Load a specification into a structured `SpecBundle`."""
    if isinstance(source, bytes):
        ext = Path(filename).suffix.lower()
        if ext == ".docx":
            return _extract_docx_bundle(source)
        if ext == ".pdf":
            return _extract_pdf_bundle(source, filename, prefer_docling=prefer_docling)
        txt = source.decode("utf-8", errors="replace")
        return SpecBundle(
            source_type=ext.lstrip(".") or "text",
            extractor_used="utf8",
            raw_text=txt,
            clean_text=txt,
            pages=[txt],
            figures=_extract_figures_from_pages([txt]),
        )

    if isinstance(source, Path):
        ext = source.suffix.lower()
        data = source.read_bytes()
        if ext == ".docx":
            return _extract_docx_bundle(data)
        if ext == ".pdf":
            return _extract_pdf_bundle(data, source.name, prefer_docling=prefer_docling)
        txt = data.decode("utf-8", errors="replace")
        return SpecBundle(
            source_type=ext.lstrip(".") or "text",
            extractor_used="utf8",
            raw_text=txt,
            clean_text=txt,
            pages=[txt],
            figures=_extract_figures_from_pages([txt]),
        )

    p = Path(source)
    if len(source) < 260 and "\n" not in source and p.exists() and p.is_file():
        return load_spec_bundle(p, prefer_docling=prefer_docling)

    return SpecBundle(
        source_type="text",
        extractor_used="inline",
        raw_text=source,
        clean_text=source,
        pages=[source],
        figures=_extract_figures_from_pages([source]),
    )


def load_spec_text(source: Union[str, Path, bytes], *, filename: str = "") -> str:
    """Load specification text from a file path, raw bytes, or inline string."""
    if isinstance(source, bytes):
        ext = Path(filename).suffix.lower()
        if ext == ".docx":
            return _extract_docx_bundle(source).raw_text
        if ext == ".pdf":
            return _extract_pdf_text(source)
        return source.decode("utf-8", errors="replace")

    if isinstance(source, Path):
        ext = source.suffix.lower()
        data = source.read_bytes()
        if ext == ".docx":
            return _extract_docx_bundle(data).raw_text
        if ext == ".pdf":
            return _extract_pdf_text(data)
        return data.decode("utf-8", errors="replace")

    p = Path(source)
    if len(source) < 260 and "\n" not in source and p.exists() and p.is_file():
        return load_spec_text(p)
    return source
