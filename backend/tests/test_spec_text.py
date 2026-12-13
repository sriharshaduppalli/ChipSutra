"""Spec file text extraction: DOCX via zip, PDF via pypdf, text passthrough."""
import io
import zipfile

import pytest

from bench_claim import admit_tb_source
from spec_text import docx_to_text, extract_text, pdf_support

_DOCX_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
    "<w:p><w:r><w:t>Module: doc_counter</w:t></w:r></w:p>"
    "<w:p><w:r><w:t>- input clk</w:t></w:r></w:p>"
    "<w:p><w:r><w:t>- input rst_n</w:t></w:r></w:p>"
    "<w:p><w:r><w:t>- input en</w:t></w:r></w:p>"
    "<w:p><w:r><w:t>- output [7:0] count</w:t></w:r></w:p>"
    "<w:p><w:r><w:t>REQ-1: count shall increment when en &amp; clk rise.</w:t></w:r></w:p>"
    "</w:body></w:document>"
)


def _docx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", _DOCX_XML)
    return buf.getvalue()


def test_docx_text_and_ports():
    text = docx_to_text(_docx_bytes())
    assert "Module: doc_counter" in text
    assert "output [7:0] count" in text
    assert "en & clk" in text
    claim = admit_tb_source(text)
    assert claim["source"] == "spec"
    assert claim["benched_module"] == "doc_counter"
    assert [p["name"] for p in claim["module"]["ports"]] == ["clk", "rst_n", "en", "count"]


def test_extract_text_dispatch():
    assert extract_text(b"module m(input a, output y); endmodule", "sv").startswith("module m")
    assert "doc_counter" in extract_text(_docx_bytes(), "docx")
    assert extract_text(b"", "pdf") == ""
    assert extract_text(b"not a zip", "docx") == ""


def test_pdf_text_when_pypdf_present():
    if not pdf_support():
        pytest.skip("pypdf not installed")
    from pypdf import PdfWriter

    w = PdfWriter()
    page = w.add_blank_page(width=300, height=300)
    # pypdf cannot draw text without a font resource; an empty page must not crash.
    buf = io.BytesIO()
    w.write(buf)
    assert extract_text(buf.getvalue(), "pdf") == ""
    assert extract_text(b"%PDF-1.4 garbage", "pdf") == ""
    del page
