"""MongoDB indexes for hot lookups that were missing.

Nearly every route finds a document by its application `id` (a uuid4 string), for example
`db.generations.find_one({"id": gen_id})`. Without an index each of those is a full
collection scan, which is invisible on a laptop and painful once a few hundred thousand
generations and files exist.

Each index is created independently and failures are logged, not raised: an index that
cannot be built (existing duplicate ids, a permissions limit on a shared Atlas tier) must
not stop the API from starting.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, List, Tuple

logger = logging.getLogger("chipsutra.indexes")

# (collection, keys, options)
INDEXES: List[Tuple[str, List[Tuple[str, int]], dict]] = [
    # Lookup by application id.
    ("projects", [("id", 1)], {"unique": True}),
    ("files", [("id", 1)], {"unique": True}),
    ("generations", [("id", 1)], {"unique": True}),
    ("simulations", [("id", 1)], {"unique": True}),
    ("coverage_runs", [("id", 1)], {}),
    ("regressions", [("id", 1)], {}),
    ("workspaces", [("id", 1)], {}),
    ("orgs", [("id", 1)], {}),
    ("users", [("id", 1)], {"unique": True}),
    # Project detail: live files by project, newest generations first.
    ("files", [("project_id", 1), ("is_deleted", 1)], {}),
    ("generations", [("project_id", 1), ("created_at", -1)], {}),
    ("comments", [("generation_id", 1), ("created_at", 1)], {}),
]


_CONTENTION_CODE = 112


async def create_index_safe(coll: Any, keys: Any, **opts: Any) -> Any:
    """Create one index, retrying transient Firestore/Mongo schema contention (code 112)."""
    delay = 0.5
    for attempt in range(6):
        try:
            return await coll.create_index(keys, **opts)
        except Exception as exc:
            code = getattr(exc, "code", None)
            if (code == _CONTENTION_CODE or "cross-transaction contention" in str(exc).lower()) and attempt < 5:
                await asyncio.sleep(delay)
                delay *= 2
                continue
            raise


async def ensure_indexes(db: Any, *, concurrency: int = 4) -> dict:
    """Create the indexes above with bounded concurrency. Returns {"created": n, "failed": [names]}."""
    created = 0
    failed: List[str] = []
    sem = asyncio.Semaphore(max(1, concurrency))

    async def _one(coll: str, keys: List[Tuple[str, int]], opts: dict) -> tuple[str, bool]:
        name = f"{coll}:{keys}"
        async with sem:
            try:
                await create_index_safe(getattr(db, coll), keys, **opts)
                return name, True
            except Exception as exc:
                logger.warning("index %s not created: %s", name, str(exc)[:200])
                return name, False

    for name, ok in await asyncio.gather(*(_one(c, k, o) for c, k, o in INDEXES)):
        if ok:
            created += 1
        else:
            failed.append(name)
    return {"created": created, "failed": failed}
