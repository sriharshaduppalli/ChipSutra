"""Pick the oracle for a design.

Order: a golden-family match first. Reference RTL, spec models and models
written from the RTL join this list in later milestones; until then a design
with no golden model gets None and keeps its existing bench path.
"""
from __future__ import annotations

import logging
from typing import Optional

from dv.interfaces.registry import InterfaceMap, bind_interfaces
from dv.oracle.base import Model
from dv.oracle.golden import GOLDEN_BUILDERS

logger = logging.getLogger("chipsutra.dv.oracle")


def select_oracle(module: dict, imap: Optional[InterfaceMap] = None) -> Optional[Model]:
    from tb_skeleton import classify_ports

    imap = imap or bind_interfaces(module)
    if not imap.bindings:
        return None
    roles = classify_ports(module.get("ports") or [])
    for build in GOLDEN_BUILDERS:
        try:
            model = build(module, imap, roles)
        except Exception:
            logger.warning("golden model %s failed for %s", build.__name__, module.get("name"), exc_info=True)
            continue
        if model is not None:
            return model
    return None
