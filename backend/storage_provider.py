"""
ChipSutra object storage abstraction.

Modes:
- 'emergent' (default in Emergent-hosted env): uses integrations.emergentagent.com
- 'local'   (default for self-host): writes to STORAGE_LOCAL_PATH on disk
- 's3'      any S3-compatible store: MinIO on your own server, AWS S3 (ap-south-1 Mumbai),
            Cloudflare R2. Selected by STORAGE_MODE=s3, or automatically in `auto` mode when
            S3_BUCKET is set. Needed as soon as more than one API/worker host shares data,
            because a local disk is invisible to the other hosts.

S3 settings: S3_BUCKET (required), S3_ENDPOINT_URL (MinIO/R2; blank for AWS), S3_REGION,
S3_PREFIX (key prefix, default "chipsutra"), S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY (or the
standard AWS credential chain). If S3 is configured but unreachable the app refuses to start
rather than silently falling back to local disk, which would split data across hosts.

Public API:
    put_object(path, data_bytes, content_type) -> {"path": <returned path>}
    get_object(path) -> (data_bytes, content_type)
    delete_object(path) -> bool
    aput_object / aget_object / adelete_object   same, run off the event loop
    storage_mode() -> "emergent" | "local" | "s3"
"""
import asyncio
import os
import logging
from pathlib import Path
import requests

from core.paths import contained_path

logger = logging.getLogger("chipsutra.storage")

EMERGENT_LLM_KEY = os.environ.get("EMERGENT_LLM_KEY", "")
STORAGE_MODE = os.environ.get("STORAGE_MODE", "auto").lower()
LOCAL_ROOT = Path(os.environ.get("STORAGE_LOCAL_PATH", "./storage")).resolve()

EMERGENT_STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"
_emergent_storage_key = None
_active_mode = None

S3_BUCKET = os.environ.get("S3_BUCKET", "").strip()
S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL", "").strip() or None
S3_REGION = os.environ.get("S3_REGION", "").strip() or None
S3_PREFIX = os.environ.get("S3_PREFIX", "chipsutra").strip().strip("/")
_s3_client = None


def _init_emergent():
    global _emergent_storage_key
    if _emergent_storage_key:
        return True
    if not EMERGENT_LLM_KEY:
        return False
    try:
        r = requests.post(f"{EMERGENT_STORAGE_URL}/init", json={"emergent_key": EMERGENT_LLM_KEY}, timeout=15)
        r.raise_for_status()
        _emergent_storage_key = r.json()["storage_key"]
        logger.info("Emergent object storage initialised")
        return True
    except Exception as e:
        logger.info(f"Emergent storage unavailable ({e}); falling back to local")
        return False


def _init_s3():
    """Create the S3 client and verify the bucket. Raises on failure (no silent fallback)."""
    global _s3_client
    if _s3_client is not None:
        return
    if not S3_BUCKET:
        raise RuntimeError("STORAGE_MODE=s3 requires S3_BUCKET")
    try:
        import boto3  # type: ignore
        from botocore.config import Config  # type: ignore
    except ImportError as e:  # pragma: no cover - boto3 is optional (S3 mode only)
        raise RuntimeError("S3 storage needs boto3 (pip install boto3)") from e
    kwargs = {
        "endpoint_url": S3_ENDPOINT_URL,
        "region_name": S3_REGION,
        "config": Config(
            retries={"max_attempts": 4, "mode": "standard"},
            connect_timeout=5,
            read_timeout=60,
            # MinIO needs path-style; AWS accepts it too.
            s3={"addressing_style": "path"} if S3_ENDPOINT_URL else {},
        ),
    }
    key_id = os.environ.get("S3_ACCESS_KEY_ID", "").strip()
    secret = os.environ.get("S3_SECRET_ACCESS_KEY", "").strip()
    if key_id and secret:
        kwargs["aws_access_key_id"] = key_id
        kwargs["aws_secret_access_key"] = secret
    client = boto3.client("s3", **kwargs)
    client.head_bucket(Bucket=S3_BUCKET)
    _s3_client = client
    logger.info("S3 object storage ready: bucket=%s endpoint=%s prefix=%s", S3_BUCKET, S3_ENDPOINT_URL or "aws", S3_PREFIX)


def _s3_key(rel_path: str) -> str:
    parts = _clean_parts(rel_path)
    return "/".join(([S3_PREFIX] if S3_PREFIX else []) + parts)


def _init_local():
    LOCAL_ROOT.mkdir(parents=True, exist_ok=True)
    logger.info(f"Local storage initialised at {LOCAL_ROOT}")


def init_storage() -> str:
    """Return the active storage mode: 's3', 'emergent' or 'local'."""
    global _active_mode
    if _active_mode:
        return _active_mode
    if STORAGE_MODE == "s3" or (STORAGE_MODE == "auto" and S3_BUCKET):
        _init_s3()
        _active_mode = "s3"
        return _active_mode
    if STORAGE_MODE == "emergent" or (STORAGE_MODE == "auto" and EMERGENT_LLM_KEY):
        if _init_emergent():
            _active_mode = "emergent"
            return _active_mode
    # Fallback to local
    _init_local()
    _active_mode = "local"
    return _active_mode


def storage_mode() -> str:
    return _active_mode or init_storage()


def _clean_parts(rel_path: str) -> list:
    """Validate an object path and return its segments. Blocks `..`, absolute and null-byte paths."""
    clean = (rel_path or "").strip().replace("\\", "/")
    if not clean or "\x00" in clean or clean.startswith("/"):
        raise ValueError("Invalid storage object path")
    parts = [p for p in clean.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or ":" in p for p in parts):
        raise ValueError("Path traversal refused in storage object path")
    return parts


def _safe_local_path(rel_path: str) -> Path:
    """Resolve `rel_path` strictly inside `LOCAL_ROOT` — blocks `..`, absolute, and null-byte traversal."""
    parts = _clean_parts(rel_path)
    try:
        return contained_path(LOCAL_ROOT, "/".join(parts))
    except ValueError:
        raise ValueError("Resolved storage path escapes LOCAL_ROOT") from None


def put_object(path: str, data: bytes, content_type: str = "application/octet-stream") -> dict:
    mode = storage_mode()
    if mode == "s3":
        _s3_client.put_object(Bucket=S3_BUCKET, Key=_s3_key(path), Body=data, ContentType=content_type)
        return {"path": path}
    if mode == "emergent":
        r = requests.put(
            f"{EMERGENT_STORAGE_URL}/objects/{path}",
            headers={"X-Storage-Key": _emergent_storage_key, "Content-Type": content_type},
            data=data, timeout=120,
        )
        r.raise_for_status()
        return r.json()
    # Local
    full = _safe_local_path(path)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(data)
    return {"path": path}


def get_object(path: str) -> tuple[bytes, str]:
    mode = storage_mode()
    if mode == "s3":
        try:
            obj = _s3_client.get_object(Bucket=S3_BUCKET, Key=_s3_key(path))
        except Exception as e:  # botocore ClientError NoSuchKey -> same contract as local
            code = getattr(e, "response", {}).get("Error", {}).get("Code", "")
            if code in ("NoSuchKey", "404", "NotFound"):
                raise FileNotFoundError(path) from e
            raise
        return obj["Body"].read(), obj.get("ContentType") or "application/octet-stream"
    if mode == "emergent":
        r = requests.get(
            f"{EMERGENT_STORAGE_URL}/objects/{path}",
            headers={"X-Storage-Key": _emergent_storage_key}, timeout=60,
        )
        r.raise_for_status()
        return r.content, r.headers.get("Content-Type", "application/octet-stream")
    # Local
    full = _safe_local_path(path)
    if not full.exists():
        raise FileNotFoundError(path)
    return full.read_bytes(), "application/octet-stream"


def delete_object(path: str) -> bool:
    """Remove one object. Returns True if a delete was issued, False if the backend cannot delete.

    Missing objects are not an error. The emergent backend exposes no delete API, so there it
    is a logged no-op.
    """
    mode = storage_mode()
    if mode == "s3":
        _s3_client.delete_object(Bucket=S3_BUCKET, Key=_s3_key(path))
        return True
    if mode == "emergent":
        logger.info("emergent storage has no delete API; leaving %s", path)
        return False
    full = _safe_local_path(path)
    try:
        full.unlink()
    except FileNotFoundError:
        pass
    return True


# Async wrappers. Storage calls are blocking (disk, or HTTP via requests/boto3); calling them
# straight from an `async def` route stalls every other request on the event loop while a
# multi-megabyte waveform is read or written.
async def aput_object(path: str, data: bytes, content_type: str = "application/octet-stream") -> dict:
    return await asyncio.to_thread(put_object, path, data, content_type)


async def aget_object(path: str) -> tuple[bytes, str]:
    return await asyncio.to_thread(get_object, path)


async def adelete_object(path: str) -> bool:
    return await asyncio.to_thread(delete_object, path)
