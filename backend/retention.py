"""Retention and blob garbage collection.

Two problems this solves:

1. Deleting a file or project only set `is_deleted` and left the bytes behind, both the
   object-storage blob and the inline copy in Mongo. Nothing ever reclaimed them.
2. Run collections (simulations, regressions, coverage, ...) grow forever.

Rules that keep this safe:
  * A blob is only deleted when no generation or simulation still references the file id,
    because evidence records pin artifacts by hash and must stay re-verifiable.
  * Pruning old runs is OFF by default (CHIPSUTRA_RUN_HISTORY_KEEP=0). When enabled it keeps
    the newest N per project and never touches a run marked `pinned: true`. Sign-off records
    live inside the generation document and embed artifact hashes rather than run ids, so
    pruning a run row cannot invalidate an evidence record.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from core.errors import log_exception

from storage_policy import RUN_COLLECTIONS

logger = logging.getLogger("chipsutra.retention")


def run_history_keep() -> int:
    try:
        return max(0, int(os.environ.get("CHIPSUTRA_RUN_HISTORY_KEEP", "0")))
    except ValueError:
        return 0


async def file_is_referenced(db: Any, file_id: str) -> bool:
    """True if a generation or simulation still points at this file."""
    for coll in ("generations", "simulations"):
        try:
            if await getattr(db, coll).find_one({"file_ids": file_id}, {"_id": 0, "id": 1}):
                return True
        except Exception:
            # Cannot prove it is unreferenced, so treat it as referenced.
            return True
    return False


async def purge_file(db: Any, fdoc: Dict[str, Any], delete_blob) -> Dict[str, Any]:
    """Reclaim a deleted file: drop the inline copy and, if unreferenced, the stored blob.

    `delete_blob` is an async callable taking the storage path (storage_provider.adelete_object).
    Returns what was done, for logging and tests.
    """
    fid = fdoc.get("id")
    result = {"id": fid, "inline_dropped": False, "blob_deleted": False, "kept_reason": None}
    if fdoc.get("inline_content") is not None:
        await db.files.update_one({"id": fid}, {"$unset": {"inline_content": ""}})
        result["inline_dropped"] = True
    path = fdoc.get("storage_path")
    if not path:
        return result
    if await file_is_referenced(db, fid):
        result["kept_reason"] = "referenced_by_evidence"
        return result
    try:
        result["blob_deleted"] = bool(await delete_blob(path))
    except Exception as exc:
        result["kept_reason"] = f"delete_failed (log ref {log_exception(exc, f'Blob delete {path}', log=logger)})"
    return result


async def purge_project(db: Any, pid: str, delete_blob) -> Dict[str, int]:
    """Remove everything a deleted project owned. Blobs referenced by nothing else are deleted.

    The project document itself is deleted by the caller after the ownership check.
    """
    counts: Dict[str, int] = {"files": 0, "blobs": 0}
    files: List[dict] = await db.files.find({"project_id": pid}, {"_id": 0}).to_list(100000)
    gen_ids = [g["id"] for g in await db.generations.find({"project_id": pid}, {"_id": 0, "id": 1}).to_list(100000)]
    # Generations and runs go with the project, so its files are no longer referenced by
    # anything that survives it. Delete those first, then reclaim the blobs.
    if gen_ids:
        await db.generation_events.delete_many({"generation_id": {"$in": gen_ids}})
        await db.comments.delete_many({"generation_id": {"$in": gen_ids}})
    counts["generations"] = (await db.generations.delete_many({"project_id": pid})).deleted_count
    for coll in RUN_COLLECTIONS:
        res = await getattr(db, coll).delete_many({"project_id": pid})
        counts[coll] = res.deleted_count
    for f in files:
        r = await purge_file(db, f, delete_blob)
        counts["files"] += 1
        counts["blobs"] += 1 if r["blob_deleted"] else 0
    await db.files.delete_many({"project_id": pid})
    return counts


async def prune_runs(db: Any, keep: Optional[int] = None) -> Dict[str, int]:
    """Keep the newest `keep` runs per project in each run collection; delete the rest.

    Skips runs marked `pinned`. `keep` of 0 means "do nothing" (the default), so retention is
    always an explicit choice.
    """
    keep = run_history_keep() if keep is None else max(0, int(keep))
    removed: Dict[str, int] = {}
    if keep <= 0:
        return removed
    for coll in RUN_COLLECTIONS:
        c = getattr(db, coll)
        project_ids = await c.distinct("project_id")
        total = 0
        for pid in project_ids:
            rows = await c.find({"project_id": pid}, {"_id": 0, "id": 1, "pinned": 1}).sort("created_at", -1).to_list(100000)
            for row in rows[keep:]:
                if row.get("pinned") or not row.get("id"):
                    continue
                await c.delete_one({"id": row["id"]})
                total += 1
        if total:
            removed[coll] = total
    return removed
