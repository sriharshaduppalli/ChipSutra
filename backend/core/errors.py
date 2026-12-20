"""Client-safe text for exceptions."""
from __future__ import annotations

import logging
import uuid
from typing import Optional

_log = logging.getLogger("chipsutra.errors")


class PublicError(Exception):
    """An error whose message ChipSutra wrote itself and may show to the client.

    The text lives in `public`, not in `str(exc)`, so client responses never
    stringify an exception object.
    """

    def __init__(self, public: str):
        super().__init__(public)
        self.public = public


def log_exception(exc: BaseException, ctx: str, *, log: Optional[logging.Logger] = None) -> str:
    """Log `exc` with its traceback; return the reference id to show instead of its text."""
    ref = uuid.uuid4().hex[:8]
    (log or _log).warning("%s failed [ref %s]", ctx, ref, exc_info=exc)
    return ref


def public_error(exc: BaseException, ctx: str, *, log: Optional[logging.Logger] = None) -> str:
    """Client note for an unexpected exception: none of its text, plus the log reference.

    Exception text can hold paths, hostnames, or tool output.
    """
    return f"{ctx}: internal error (ref {log_exception(exc, ctx, log=log)}); details are in the server log"
