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


async def ensure_indexes(db: Any) -> dict:
    """Create the indexes above. Returns {"created": n, "failed": [names]} for logging/tests."""
    created = 0
    failed: List[str] = []
    for coll, keys, opts in INDEXES:
        name = f"{coll}:{keys}"
        try:
            await getattr(db, coll).create_index(keys, **opts)
            created += 1
        except Exception as exc:
            failed.append(name)
            logger.warning("index %s not created: %s", name, str(exc)[:200])
    return {"created": created, "failed": failed}
