"""Native hardware register-description importers (`.rdl`, `.svd`, IP-XACT `.xml`).

License-safe design:
  - Optional dynamic imports for `systemrdl-compiler` (MIT), `peakrdl-svd` (MIT),
    and `peakrdl-ipxact` (LGPL-3.0, never vendored).
  - Pure-stdlib fallback parser for CMSIS-SVD XML so `.svd` works out of the box
    even when optional PeakRDL plugins are not installed.
  - All importers normalize into `rtlgen.spec_ir.RegisterSpec` / `FieldSpec`.
"""
from __future__ import annotations

import io
import re
from pathlib import Path
from typing import List, Optional, Tuple, Union
from xml.etree import ElementTree as ET

from rtlgen.spec_ir import FieldSpec, RegisterSpec

_SVD_ACCESS_MAP = {
    "read-write": "RW",
    "read-only": "RO",
    "write-only": "WO",
    "read-writeonce": "RW1",
    "writeonce": "W1",
}

_SVD_MOD_WRITE_MAP = {
    "onetoclear": "W1C",
    "onetoset": "W1S",
    "onetotoggle": "W1T",
    "zerotoclear": "W0C",
    "zerotoset": "W0S",
    "clear": "WCLR",
    "set": "WSET",
}


def _parse_int(text: Optional[str], default: int = 0) -> int:
    if not text:
        return default
    s = text.strip().lower().replace("_", "")
    try:
        if s.startswith("0x"):
            return int(s, 16)
        if s.startswith("0b"):
            return int(s, 2)
        if s.startswith("#"):
            return int(s[1:], 2)
        return int(s, 10)
    except ValueError:
        return default


def _parse_bit_range(field_el: ET.Element) -> Tuple[int, int]:
    """Support all 3 CMSIS-SVD bit-range notations: bitRange, lsb+msb, bitOffset+bitWidth."""
    br = field_el.findtext("bitRange")
    if br:
        m = re.match(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", br.strip())
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            return max(a, b), min(a, b)
    lsb_t = field_el.findtext("lsb")
    msb_t = field_el.findtext("msb")
    if lsb_t is not None and msb_t is not None:
        a, b = _parse_int(msb_t), _parse_int(lsb_t)
        return max(a, b), min(a, b)
    off = _parse_int(field_el.findtext("bitOffset"), 0)
    wid = max(1, _parse_int(field_el.findtext("bitWidth"), 1))
    return off + wid - 1, off


def _local_tag(el: ET.Element) -> str:
    return el.tag.split("}")[-1] if "}" in el.tag else el.tag


def _find_text(el: ET.Element, name: str) -> Optional[str]:
    for ch in el:
        if _local_tag(ch) == name:
            return ch.text
    return None


def _svd_access(raw_access: Optional[str], mod_write: Optional[str], default: str = "RW") -> str:
    mw = (mod_write or "").strip().lower()
    if mw in _SVD_MOD_WRITE_MAP:
        return _SVD_MOD_WRITE_MAP[mw]
    acc = (raw_access or "").strip().lower()
    return _SVD_ACCESS_MAP.get(acc, default)


def _import_svd_stdlib(xml_bytes: bytes, *, peripheral: Optional[str] = None) -> List[RegisterSpec]:
    """Zero-dependency CMSIS-SVD XML importer."""
    root = ET.fromstring(xml_bytes)
    dev_size = _parse_int(_find_text(root, "size"), 32)
    dev_access = _svd_access(_find_text(root, "access"), None, "RW")
    dev_rst = _parse_int(_find_text(root, "resetValue"), 0)

    out: List[RegisterSpec] = []
    for periph in root.iter():
        if _local_tag(periph) != "peripheral":
            continue
        pname = (_find_text(periph, "name") or "").strip()
        if peripheral and pname.lower() != peripheral.lower():
            continue
        base_addr = _parse_int(_find_text(periph, "baseAddress"), 0)
        p_size = _parse_int(_find_text(periph, "size"), dev_size)
        p_acc = _svd_access(_find_text(periph, "access"), None, dev_access)
        p_rst = _parse_int(_find_text(periph, "resetValue"), dev_rst)

        for reg_el in periph.iter():
            if _local_tag(reg_el) != "register":
                continue
            rname = (_find_text(reg_el, "name") or "REG").strip()
            off = base_addr + _parse_int(_find_text(reg_el, "addressOffset"), 0)
            r_size = _parse_int(_find_text(reg_el, "size"), p_size)
            r_mw = _find_text(reg_el, "modifiedWriteValues")
            r_acc = _svd_access(_find_text(reg_el, "access"), r_mw, p_acc)
            r_rst = _parse_int(_find_text(reg_el, "resetValue"), p_rst)
            r_desc = (_find_text(reg_el, "description") or "").strip()

            fields: List[FieldSpec] = []
            for fel in reg_el.iter():
                if _local_tag(fel) != "field":
                    continue
                fname = (_find_text(fel, "name") or "FIELD").strip()
                msb, lsb = _parse_bit_range(fel)
                f_mw = _find_text(fel, "modifiedWriteValues")
                f_rd = _find_text(fel, "readAction")
                f_acc = _svd_access(_find_text(fel, "access"), f_mw, r_acc)
                width = max(1, msb - lsb + 1)
                mask = (1 << width) - 1
                f_rst = (r_rst >> lsb) & mask
                fields.append(
                    FieldSpec(
                        name=fname,
                        msb=msb,
                        lsb=lsb,
                        access=f_acc,
                        reset_value=f_rst,
                        on_write=(f_mw or "").strip(),
                        on_read=(f_rd or "").strip(),
                        description=(_find_text(fel, "description") or "").strip(),
                    )
                )

            if not fields:
                fields.append(
                    FieldSpec(
                        name=rname.lower(),
                        msb=max(0, r_size - 1),
                        lsb=0,
                        access=r_acc,
                        reset_value=r_rst,
                    )
                )

            out.append(
                RegisterSpec(
                    name=rname,
                    offset=off,
                    width=r_size,
                    access=r_acc,
                    reset_value=r_rst,
                    fields=fields,
                    description=r_desc,
                )
            )
    return out


def _rdl_root_to_registers(root: object) -> List[RegisterSpec]:
    """Convert an elaborated `systemrdl` root node into `List[RegisterSpec]`."""
    regs: List[RegisterSpec] = []
    for node in root.descendants(unroll=True):  # type: ignore[attr-defined]
        if type(node).__name__ != "RegNode":
            continue
        rname = str(node.inst_name)
        off = int(node.absolute_address)
        r_width = int(node.get_property("regwidth", default=32))
        r_desc = str(node.get_property("desc", default="") or "")
        fields: List[FieldSpec] = []
        r_rst = 0
        r_acc = "RW"
        for f in node.fields():
            msb, lsb = int(f.high), int(f.low)
            f_rst = int(f.get_property("reset", default=0) or 0)
            sw = f.get_property("sw", default=None)
            onw = f.get_property("onwrite", default=None)
            onr = f.get_property("onread", default=None)
            sw_s = getattr(sw, "name", str(sw or "rw")).upper()
            onw_s = getattr(onw, "name", str(onw or "")) if onw is not None else ""
            onr_s = getattr(onr, "name", str(onr or "")) if onr is not None else ""
            acc = "W1C" if onw_s.lower() == "woclr" else ("W1S" if onw_s.lower() == "woset" else sw_s)
            r_rst |= f_rst << lsb
            r_acc = acc
            fields.append(
                FieldSpec(
                    name=str(f.inst_name),
                    msb=msb,
                    lsb=lsb,
                    access=acc,
                    reset_value=f_rst,
                    on_write=onw_s,
                    on_read=onr_s,
                    description=str(f.get_property("desc", default="") or ""),
                )
            )
        regs.append(
            RegisterSpec(
                name=rname,
                offset=off,
                width=r_width,
                access=r_acc,
                reset_value=r_rst,
                fields=fields,
                description=r_desc,
            )
        )
    return regs


def import_systemrdl(source: Union[str, Path]) -> Tuple[List[RegisterSpec], str]:
    """Import SystemRDL 2.0 `.rdl` file via optional `systemrdl-compiler` (MIT)."""
    try:
        from systemrdl import RDLCompiler  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "SystemRDL import requires `systemrdl-compiler` (`pip install systemrdl-compiler`)."
        ) from exc

    rdlc = RDLCompiler()
    p = Path(source)
    if p.exists() and p.is_file():
        rdlc.compile_file(str(p))
    else:
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".rdl", delete=True, encoding="utf-8") as tmp:
            tmp.write(str(source))
            tmp.flush()
            rdlc.compile_file(tmp.name)
    root = rdlc.elaborate()
    return _rdl_root_to_registers(root), "systemrdl-compiler"


def import_cmsis_svd(
    source: Union[str, Path, bytes],
    *,
    peripheral: Optional[str] = None,
) -> Tuple[List[RegisterSpec], str]:
    """Import CMSIS-SVD XML via optional `peakrdl-svd` (MIT) or stdlib fallback."""
    if isinstance(source, bytes):
        data = source
    elif isinstance(source, Path) or (len(str(source)) < 260 and "\n" not in str(source) and Path(str(source)).exists()):
        data = Path(source).read_bytes()
    else:
        data = str(source).encode("utf-8")

    try:
        from systemrdl import RDLCompiler  # type: ignore
        from peakrdl_svd.importer import SVDImporter  # type: ignore
        import tempfile

        with tempfile.NamedTemporaryFile("wb", suffix=".svd", delete=True) as tmp:
            tmp.write(data)
            tmp.flush()
            rdlc = RDLCompiler()
            imp = SVDImporter(rdlc, peripheral_filter=peripheral)
            imp.import_file(tmp.name)
            return _rdl_root_to_registers(rdlc.elaborate()), "peakrdl-svd"
    except ImportError:
        return _import_svd_stdlib(data, peripheral=peripheral), "svd_stdlib"


def import_ipxact(source: Union[str, Path, bytes]) -> Tuple[List[RegisterSpec], str]:
    """Import IP-XACT XML via optional `peakrdl-ipxact` (LGPL-3.0, dynamic import only)."""
    try:
        from systemrdl import RDLCompiler  # type: ignore
        from peakrdl_ipxact import IPXACTImporter  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "IP-XACT import requires `systemrdl-compiler` and `peakrdl-ipxact`."
        ) from exc

    if isinstance(source, bytes):
        data = source
    elif isinstance(source, Path) or (len(str(source)) < 260 and "\n" not in str(source) and Path(str(source)).exists()):
        data = Path(source).read_bytes()
    else:
        data = str(source).encode("utf-8")

    import tempfile

    with tempfile.NamedTemporaryFile("wb", suffix=".xml", delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        rdlc = RDLCompiler()
        imp = IPXACTImporter(rdlc)
        imp.import_file(tmp.name)
        return _rdl_root_to_registers(rdlc.elaborate()), "peakrdl-ipxact"


def detect_and_import_registers(
    source: Union[str, Path, bytes],
    *,
    filename: str = "",
) -> Optional[Tuple[List[RegisterSpec], str]]:
    """Auto-route `.rdl`, `.svd`, or IP-XACT `.xml` sources to the matching importer."""
    name = filename or (str(source) if isinstance(source, Path) else "")
    ext = Path(name).suffix.lower()
    if ext == ".rdl":
        return import_systemrdl(source)  # type: ignore[arg-type]
    if ext == ".svd":
        return import_cmsis_svd(source)
    if ext == ".xml" and isinstance(source, (bytes, Path)):
        raw = source if isinstance(source, bytes) else source.read_bytes()
        head = raw[:512].decode("utf-8", errors="ignore").lower()
        if "<device" in head:
            return import_cmsis_svd(raw)
        if "memorymaps" in head or "ipxact" in head or "spirit:" in head:
            return import_ipxact(raw)
    return None
