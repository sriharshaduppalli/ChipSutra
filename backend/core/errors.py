"""Client-safe text for unexpected exceptions."""
from __future__ import annotations

import logging
import uuid
from typing import Optional

_log = logging.getLogger("chipsutra.errors")


def public_error(exc: BaseException, ctx: str, *, log: Optional[logging.Logger] = None) -> str:
    """Log `exc` with its traceback and return a note that carries none of its text.

    Exception text can hold paths, hostnames, or tool output; responses get a
    reference id instead, matching the server-log line.
    """
    ref = uuid.uuid4().hex[:8]
    (log or _log).warning("%s failed [ref %s]", ctx, ref, exc_info=exc)
    return f"{ctx}: internal error (ref {ref}); details are in the server log"
