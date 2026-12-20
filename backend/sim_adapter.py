"""Simulator adapter interface.

Community: Verilator (default) and optional Icarus (`iverilog`, extra include dirs via
CHIPSUTRA_IVERILOG_INCDIR).
Questa/VCS/Xcelium stay Enterprise stubs — ChipSutra does not claim vendor UVM sign-off.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Tuple


class SimulatorAdapter(Protocol):
    name: str

    def available(self) -> bool: ...
    def lint(self, sources: List[Tuple[str, str]]) -> Dict[str, Any]: ...


class VerilatorAdapter:
    name = "verilator"

    def available(self) -> bool:
        from dv_verify import verilator_bin

        return bool(verilator_bin())

    def lint(self, sources: List[Tuple[str, str]]) -> Dict[str, Any]:
        from dv_verify import verify_testbench

        rtl = sources[:-1] if len(sources) > 1 else sources
        tb = sources[-1][1] if sources else ""
        tb_name = sources[-1][0] if sources else "tb.sv"
        return verify_testbench(rtl, tb, tb_name=tb_name, mode="lint")


from core.errors import public_error
from core.toolchain import has_tool
from core.names import safe_basename as _safe_name


def iverilog_incdirs() -> List[str]:
    raw = os.environ.get("CHIPSUTRA_IVERILOG_INCDIR") or ""
    return [d for d in (x.strip() for x in raw.split(os.pathsep)) if d and Path(d).is_dir()]


class IcarusAdapter:
    """Icarus Verilog lint. Not UVM sign-off; closed-loop sim stays on Verilator."""

    name = "iverilog"

    def available(self) -> bool:
        return has_tool("iverilog")

    def lint(self, sources: List[Tuple[str, str]]) -> Dict[str, Any]:
        note = "Icarus lint only — not UVM sign-off and not the Verilator closed-loop sim."
        if not self.available():
            return {"ok": False, "skipped": True, "reason": "iverilog not on PATH", "note": note}
        incdirs = iverilog_incdirs()
        cmd = ["iverilog", "-t", "null", "-g2012"]
        for inc in incdirs:
            cmd += ["-I", inc]
        with tempfile.TemporaryDirectory(prefix="chipsutra_iverilog_") as tmp:
            paths: List[str] = []
            for i, (name, body) in enumerate(sources[:16]):
                p = Path(tmp) / _safe_name(name, i)
                p.write_text(body or "", encoding="utf-8")
                paths.append(str(p))
            if not paths:
                return {"ok": True, "skipped": True, "reason": "no sources", "note": note}
            try:
                proc = subprocess.run(
                    cmd + paths, capture_output=True, text=True, timeout=30, cwd=tmp
                )
            except Exception as e:
                return {
                    "ok": False, "engine": self.name,
                    "log": public_error(e, f"{self.name} run"), "note": note,
                }
            log = ((proc.stderr or "") + "\n" + (proc.stdout or ""))[-2000:]
            return {
                "ok": proc.returncode == 0,
                "engine": self.name,
                "log": log,
                "note": note,
                "incdirs": len(incdirs),
            }


class _EnterpriseStub:
    def __init__(self, name: str):
        self.name = name

    def available(self) -> bool:
        return False

    def lint(self, sources: List[Tuple[str, str]]) -> Dict[str, Any]:
        return {
            "ok": False,
            "skipped": True,
            "reason": (
                f"{self.name} is an Enterprise adapter. Community uses Verilator "
                "(optional Icarus). ChipSutra does not claim Questa/VCS/Xcelium sign-off here."
            ),
        }


ADAPTERS = {
    "verilator": VerilatorAdapter,
    "iverilog": IcarusAdapter,
    "ivl": IcarusAdapter,
    "questa": lambda: _EnterpriseStub("questa"),
    "vcs": lambda: _EnterpriseStub("vcs"),
    "xcelium": lambda: _EnterpriseStub("xcelium"),
}


def resolve_adapter(name: Optional[str] = None) -> SimulatorAdapter:
    raw = (name or os.environ.get("CHIPSUTRA_SIM_ADAPTER") or "verilator").strip().lower()
    factory = ADAPTERS.get(raw) or ADAPTERS["verilator"]
    return factory() if callable(factory) else factory
