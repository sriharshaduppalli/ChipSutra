"""Tests for binary doc ingestion (`spec_ingest`), ASCII diagrams, and sync-reset normalizer."""
from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.datapath_graph import normalize_sync_reset
from spec_ingest import load_spec_text
from spec_nlp import parse_ascii_diagrams, parse_spec_doc


def test_parse_ascii_diagrams_extracts_boxes_edges_and_cdc():
    diag = (
        "+--------------+\n"
        "| TX Async FIFO|\n"
        "| (512 x 37b)  |\n"
        "+--------------+\n"
        "       | (CDC)\n"
        "       v\n"
        "+--------------+\n"
        "| TX Gearbox   |\n"
        "| (32b -> 8b)  |\n"
        "+--------------+\n"
    )
    out = parse_ascii_diagrams(diag)
    assert len(out) == 1
    boxes = out[0]["boxes"]
    edges = out[0]["edges"]
    assert len(boxes) == 2
    assert "TX Async FIFO" in boxes[0]["label"]
    assert "TX Gearbox" in boxes[1]["label"]
    assert len(edges) == 1
    assert edges[0]["direction"] == "down"
    assert edges[0]["cdc"] is True

    doc = parse_spec_doc(diag)
    assert doc.summary()["diagrams"] == 1
    assert doc.summary()["diagram_boxes"] == 2
    assert doc.summary()["diagram_edges"] == 1


def test_load_spec_text_docx_bytes():
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        '<w:p><w:r><w:t>1. Overview</w:t></w:r></w:p>'
        '<w:tbl>'
        '<w:tr><w:tc><w:p><w:r><w:t>Offset</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Name</w:t></w:r></w:p></w:tc></w:tr>'
        '<w:tr><w:tc><w:p><w:r><w:t>0x00</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>CTRL</w:t></w:r></w:p></w:tc></w:tr>'
        '</w:tbl>'
        '</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    txt = load_spec_text(buf.getvalue(), filename="spec.docx")
    assert "1. Overview" in txt
    assert "Offset\tName" in txt
    assert "0x00\tCTRL" in txt


def test_normalize_sync_reset_strips_async_edge():
    src = "always_ff @(posedge clk or negedge rst_n) begin\n  if (!rst_n) y <= 0;\nend\n"
    fixed = normalize_sync_reset(src)
    assert "always_ff @(posedge clk) begin" in fixed
    assert "negedge" not in fixed
