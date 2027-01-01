from dotenv import load_dotenv
from pathlib import Path
# Before any core import: core.layout and core.toolchain read .env overrides at import.
ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

import os
import re
import secrets
import sys
import time
import uuid
import json
import logging
import asyncio
import contextvars
from datetime import datetime, timezone, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

import bcrypt
import jwt
import certifi
import requests
from fastapi import FastAPI, APIRouter, HTTPException, Depends, Header, UploadFile, File, Form, Query, Request
from fastapi.responses import StreamingResponse, Response, RedirectResponse
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr, Field

from core.errors import PublicError, public_error
from core.layout import GOLDEN_DIR, MODELFILES_DIR, VENV_DIR, shown_path
from core.signup import SIGNUP_CLOSED_MESSAGE, signup_allowed
from core.toolchain import BACKEND_PORT, MODEL_DEFAULT, PYTHON_VERSION, find_tool, has_tool

# ChipSutra provider abstractions (auto-fall-back Emergent → standalone)
from eda_exec import sandboxed_exec
from llm_provider import (
    OllamaBusyError,
    available_providers as llm_available_providers,
    ollama_status as llm_ollama_status,
    stream_chat as llm_stream_chat,
)
from rag import augment_generation_context, rag_status as llm_rag_status
from rtl_ports import extract_port_context_from_texts, rtl_ports_status, extract_modules
from generation_rules import (
    rules_for_module,
    default_user_prompt,
    num_predict_for_module,
    tb_golden_hint_from_ports,
)
from lint_feedback import format_lint_feedback, lint_feedback_status
from coverage_parse import parse_text_report, summarize_coverage_dat, trend_points
from coverage_merge import merge_summary_points
from coverage_loop import rank_holes, build_closure_prompt, suggest_resim_plan, closure_status, render_hole_sequence
from formal_parse import parse_sby_log, find_cex_vcds
from formal_props import build_auto_formal, rtl_has_sva
from formal_verify import enrich_sva_with_llm, run_formal_verification, select_formal_engine
from cdc import analyze_rtl_texts
from cdc_netlist import analyze_yosys_json, merge_cdc_results
from cdc_deep import analyze_deep, merge_deep
from fst_parse import ensure_vcd, fst_status, sniff_waveform_format
import ucis_parse
from eda_tools import build_manifest, sha256_paths, tool_versions
from lint_policy import parse_policy, parse_verilator_findings, apply_lint_policy
from yosys_flow import (
    synth_script,
    equiv_script,
    eqy_config,
    parse_yosys_log,
    parse_eqy_log,
    fallback_equiv_note,
)
from cocotb_scaffold import render_cocotb_scaffold
from cocotb_runner import cocotb_available, pick_scaffold_files, build_make_cmd, parse_cocotb_log
from tb_skeleton import (
    render_randomized_tb,
    render_class_sv_tb,
)
from tb_uvm_skeleton import render_uvm_smoke_tb
from design_analyze import analyze_design, analysis_to_learning, build_tb_context_pack
from tb_lint import (
    choose_testbench_output,
    lint_testbench,
    extract_sv,
    stamp_tb_header,
    truncate_tb_reference,
)
from kg_rating import auto_score_testbench, combine_with_feedback, aggregate_learning_report
from dv_planner import plan_generation, plan_to_learning
from dv_user_config import (
    parse_dv_config,
    prompt_block as dv_config_prompt_block,
    attach_knobs,
    merge_with_design,
    example_config as dv_example_config,
)
from tb_ral import ral_prompt_block, normalize_csr_list
from generation_persist import generation_artifact_meta
from tb_architecture import analyze_tb_architecture
from tb_review import review_generated_tb
from dv_trace import build_trace_matrix
from dv_verify import verify_skip_message, verify_testbench, verify_status_for_learning, verilator_bin
from llm_router import resolve_model, prewarm_ollama, prewarm_status
from spec_checklist import (
    analyze_spec,
    checklist_prompt_block,
    exploratory_stub_rtl,
    spec_gate_blocks,
)
from dv.bench import ENGINE as ASSEMBLED_ENGINE
from dv.bench import route_bench
from dv.contract import contract_from_rtl, contract_from_spec, merge_contracts
from rtlgen import match_block_rtl_template, refine_rtl, rtl_summary, shell_prompt_block, spec2rtl_repair_rounds
from spec_ir import extract_spec_ir, spec_ir_prompt_block
from bench_claim import admit_tb_source, default_checker_source, dut_stub_sv, public_claim
from spec_text import extract_text as extract_spec_file_text, SPEC_EXTS as _SPEC_EXTS, TEXT_EXTS as _INLINE_TEXT_EXTS
from debug_classify import classify_log, debug_prompt_block
from closed_loop import run_closed_loop
from learning_loop import (
    learning_status as _learning_status,
    record_experience,
    record_failfix_pair,
    record_feedback,
    tenant_key,
)
from exemplar_memory import exemplar_prompt_block
from evidence_pack import evidence_zip_bytes
from signoff import build_signoff_board
from signoff_autopilot import (
    analyze_signoff_with_llm,
    build_signoff_analysis,
    run_auto_verify_pipeline,
)
from equiv_check import run_equivalence
from debug_agent import repair_design, repair_view
from sva_kill import assertion_kill_view, strengthen_assertions
from verify_strategies import (
    PROFILES as VERIFY_PROFILES,
    STRATEGIES as VERIFY_STRATEGIES,
    advise_plan as advise_verify_plan,
    build_plan as build_verify_plan,
    catalog as verify_strategy_catalog_data,
    design_traits as verify_design_traits,
)
import orgs as org_model
from signoff_evidence import (
    aggregate_project_verdict,
    record_markdown,
    restate_waivers,
    sign_record,
    signoff_public_key_hex,
    verify_record,
    waiver_state,
)
from auth_security import (
    VALID_API_SCOPES,
    api_key_request_allowed,
    create_oauth_state,
    extract_client_ip,
    hash_secret_token,
    is_api_key_token,
    mint_api_key,
    mint_ephemeral_token,
    send_transactional_email,
    token_hash_valid,
    validate_api_key_doc,
    verify_billing_signature,
    verify_oauth_state,
)
from audit_log import record_audit_event, verify_audit_chain
from compute_guard import ComputeBusyError, acquire_compute_slot, compute_pool_status
from rules.registry import default_registry as load_rule_registry, evaluate_rules as evaluate_lint_rules
from tb_methodology import (
    normalize_methodology,
    is_class_methodology,
    methodology_prompt_block,
    prefer_deterministic_tb,
    LABELS as TB_METH_LABELS,
)

from opensta_flow import (
    sta_bin,
    sta_command,
    build_sta_tcl,
    liberty_is_plausible,
    parse_sta_log,
    default_sdc_stub,
    demo_liberty_path,
)
from lab_flow import (
    classify_hdl_files,
    plan_lab_stages,
    stage_failed,
    pipeline_status,
    run_verible_lint,
)
from rate_limit import enforce_rate_limit, rate_limit_status
from storage_provider import init_storage as storage_init, put_object as put_object_impl, get_object as get_object_impl, storage_mode
from storage_provider import aput_object, aget_object, adelete_object
from storage_policy import inline_text_for, waveform_too_large, max_waveform_bytes
from db_indexes import create_index_safe, ensure_indexes
from retention import purge_file, purge_project, prune_runs, run_history_keep
from google_auth import google_mode, resolve_emergent_session, build_google_auth_url, exchange_code as google_exchange_code

# =========================
# Config
# =========================
def _env(key: str, default: Optional[str] = None) -> str:
    """Read env var; strip whitespace, UTF-8 BOM, and surrounding quotes (Docker env_file keeps quotes)."""
    raw = os.environ.get(key, default)
    if raw is None:
        raise KeyError(key)
    return raw.strip().strip('"').strip("'").lstrip("\ufeff")


def _learning_loops_enabled() -> bool:
    """Experience capture + exemplar memory (storage/learning). Off with CHIPSUTRA_LEARNING_LOOPS=0."""
    return os.environ.get("CHIPSUTRA_LEARNING_LOOPS", "true").lower() not in ("0", "false", "no")


def _coverage_enabled() -> bool:
    """Collect line+toggle coverage on the generate sim run.

    On by default: this is what fills g_coverage in the sign-off record, and
    without it that gate is 'missing' on every record ever produced. Costs an
    extra few seconds of build time. Off with CHIPSUTRA_GENERATE_COVERAGE=0.
    """
    return os.environ.get("CHIPSUTRA_GENERATE_COVERAGE", "true").lower() not in (
        "0", "false", "no",
    )


MONGO_URL = _env("MONGO_URL")
DB_NAME = _env("DB_NAME")
JWT_SECRET = os.environ.get("JWT_SECRET", "dev-secret")
JWT_ALGORITHM = "HS256"
EMERGENT_LLM_KEY = os.environ.get("EMERGENT_LLM_KEY", "")
APP_NAME = os.environ.get("APP_NAME", "chipsutra")
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@chipsutra.ai")
# No built-in admin password: the old default was published in this repo's history.
# Unset => a random one is generated at first seeding and logged once (lab), or the
# admin account is not seeded at all (public mode).
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "").strip()
_LEGACY_ADMIN_PASSWORD = "Admin@ChipSutra2026"  # only used to detect and refuse it

# Public / multi-user portal mode: tighter defaults for abuse + sim honesty
PUBLIC_MODE = os.environ.get("CHIPSUTRA_PUBLIC_MODE", "false").lower() in (
    "1",
    "true",
    "yes",
)
# Free-tier quota: N generations per user per day (0 = unlimited lab mode)
_quota_default = "50" if PUBLIC_MODE else "0"
FREE_DAILY_QUOTA = int(os.environ.get("FREE_DAILY_QUOTA", _quota_default))
# Set REQUIRE_EMAIL_VERIFICATION=true to block generation for unverified emails
REQUIRE_EMAIL_VERIFICATION = os.environ.get(
    "REQUIRE_EMAIL_VERIFICATION", "true" if PUBLIC_MODE else "false"
).lower() == "true"
# Refuse mock Verilator success in public mode (default on when PUBLIC_MODE)
REFUSE_MOCK_SIM = os.environ.get(
    "CHIPSUTRA_REFUSE_MOCK_SIM", "true" if PUBLIC_MODE else "false"
).lower() in ("1", "true", "yes")
_WEAK_JWT = frozenset({"", "dev-secret", "change-me", "secret", "changeme"})

STORAGE_URL = "https://integrations.emergentagent.com/objstore/api/v1/storage"  # legacy, unused

# =========================
# Logging
# =========================
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("chipsutra")

# =========================
# Database
# =========================
def _motor_client(url: str) -> AsyncIOMotorClient:
    """Atlas (mongodb+srv) on Windows needs explicit CA bundle (certifi)."""
    kwargs: dict = {}
    if url.startswith("mongodb+srv://") or "tls=true" in url.lower():
        kwargs["tlsCAFile"] = certifi.where()
    return AsyncIOMotorClient(url, **kwargs)


def _public_ipv4_for_atlas_hint() -> str:
    try:
        r = requests.get("https://api.ipify.org", timeout=4)
        if r.ok and r.text.strip():
            return (
                f" Your public IPv4 right now: {r.text.strip()}/32."
                " For a multi-user online product (or home/ISP IP that changes), set Network Access to"
                " Allow Access from Anywhere: 0.0.0.0/0 — end users hit ChipSutra API, only the API talks to Atlas."
            )
    except Exception:
        pass
    return (
        " Check https://api.ipify.org for your IPv4."
        " Multi-user / dynamic IP: Atlas Network Access → 0.0.0.0/0."
    )


def _atlas_tls_hint(err_s: str = "") -> str:
    py = sys.version.split()[0]
    return (
        " Atlas is rejecting the TLS handshake (almost always Network Access — IP not allowed),"
        " not a bad password or missing certifi."
        " Fix: https://cloud.mongodb.com/ → Network Access → Add IP Address →"
        " Allow Access from Anywhere (0.0.0.0/0)."
        " Wait 1–2 minutes after saving."
        + _public_ipv4_for_atlas_hint()
        + " Turn off VPN. Atlas whitelist is IPv4 — do not add only an IPv6 address."
        f" Python {py}. Diagnose: python scripts/test_mongo_connect.py"
    )


async def _ping_mongo_with_retries() -> None:
    """Retry Atlas ping so whitelist propagation / brief blips do not crash-loop immediately."""
    attempts = max(1, int(os.environ.get("MONGO_STARTUP_RETRIES", "8")))
    delay = float(os.environ.get("MONGO_STARTUP_RETRY_SEC", "5"))
    last: Exception | None = None
    for i in range(1, attempts + 1):
        try:
            await asyncio.wait_for(client.admin.command("ping"), timeout=12.0)
            if i > 1:
                logger.info("MongoDB ping OK on attempt %d/%d", i, attempts)
            return
        except Exception as e:
            last = e
            logger.warning(
                "MongoDB ping failed (%d/%d): %s",
                i,
                attempts,
                str(e)[:180],
            )
            if i < attempts:
                await asyncio.sleep(delay)
    assert last is not None
    raise last


client = _motor_client(MONGO_URL)
db = client[DB_NAME]

# =========================
# App
# =========================
app = FastAPI(title="ChipSutra API")

# Strong refs to detached generate producers so they are not garbage-collected
# mid-flight. A durable job must outlive the request that started it.
_JOB_TASKS: set = set()
api = APIRouter(prefix="/api")

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _sse(event: dict) -> str:
    """One Server-Sent Events frame. `_iter_sse_json` and the UI depend on this exact framing."""
    return f"data: {json.dumps(event)}\n\n"


def _sse_log(line: str, level: str = "info") -> str:
    return _sse({"type": "log", "level": level, "line": line})


def _rule_findings(sv: str, target: str, *, limit: int = 20) -> list:
    """Catalogue findings (docs/RULES.md) for a generated artifact; advisory, never edits the SV."""
    try:
        return evaluate_lint_rules(sv or "", target=target)[:limit]
    except Exception:
        logger.exception("rule catalogue evaluation failed")
        return []

_cors_raw = os.environ.get("CORS_ORIGINS", "http://localhost:3000" if PUBLIC_MODE else "*")
_cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip()]
if PUBLIC_MODE and ("*" in _cors_origins or not _cors_origins):
    logger.warning(
        "CHIPSUTRA_PUBLIC_MODE=true but CORS_ORIGINS is open/empty — "
        "pin to your portal origin(s)"
    )
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{4,64}$")


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    incoming = (request.headers.get("x-request-id") or "").strip()
    req_id = incoming if _REQ_ID_RE.match(incoming) else str(uuid.uuid4())
    request.state.request_id = req_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response


def _client_ip(request: Request) -> str:
    peer = request.client.host if (request and request.client) else "unknown"
    xff = request.headers.get("x-forwarded-for") if request else None
    return extract_client_ip(peer_host=peer, x_forwarded_for=xff)


def _assert_jwt_safe_for_public() -> None:
    secret = (JWT_SECRET or "").strip()
    if not PUBLIC_MODE:
        if secret.lower() in _WEAK_JWT or len(secret) < 16:
            logger.warning(
                "JWT_SECRET is weak/default — fine for local lab; "
                "set a strong secret before any shared deploy"
            )
        return
    if secret.lower() in _WEAK_JWT or len(secret) < 32:
        raise RuntimeError(
            "CHIPSUTRA_PUBLIC_MODE requires a strong JWT_SECRET "
            "(>=32 chars, not 'dev-secret'). "
            "Generate with: python -c \"import secrets; print(secrets.token_hex(32))\""
        )

# =========================
# Object Storage (delegates to storage_provider abstraction)
# =========================
def init_storage():
    return storage_init()

def put_object(path: str, data: bytes, content_type: str) -> dict:
    return put_object_impl(path, data, content_type)

def get_object(path: str) -> tuple[bytes, str]:
    return get_object_impl(path)


# BSON documents max out at 16 MB; keep a wide margin when a waveform has to be inlined.
_WAVEFORM_INLINE_HARD_LIMIT = 8 * 1024 * 1024


async def _store_waveform(project_id: str, filename: str, data: bytes):
    """Persist a waveform as a project file. Returns (file_id, None) or (None, reason).

    Goes to object storage, off the event loop. It is only kept inside the Mongo document if
    storage is unavailable AND it is small enough to be safe, otherwise it is dropped with a
    reason instead of risking the document limit.
    """
    if waveform_too_large(len(data)):
        return None, (
            f"waveform is {len(data) // (1024 * 1024)} MB, over the "
            f"{max_waveform_bytes() // (1024 * 1024)} MB limit (CHIPSUTRA_MAX_WAVEFORM_MB); not stored"
        )
    file_id = str(uuid.uuid4())
    storage_path = None
    try:
        r = await aput_object(f"{APP_NAME}/projects/{project_id}/{file_id}.vcd", data, "text/plain")
        storage_path = r["path"]
    except Exception as exc:
        logger.warning("waveform storage failed, falling back to inline: %s", exc)
    if storage_path is None and len(data) > _WAVEFORM_INLINE_HARD_LIMIT:
        return None, "object storage is unavailable and the waveform is too large to keep in the database"
    text = None if storage_path is not None else data.decode("utf-8", errors="ignore")
    await db.files.insert_one({
        "id": file_id,
        "project_id": project_id,
        "original_filename": filename,
        "ext": "vcd",
        "kind": "vcd",
        "size": len(data),
        "content_type": "text/plain",
        "storage_path": storage_path,
        "inline_content": inline_text_for("vcd", text, stored=storage_path is not None),
        "is_deleted": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return file_id, None

# =========================
# Auth helpers
# =========================
def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False

def _signoff_signing_secret() -> str:
    """Key that signs sign-off bundles. No hard-coded fallback: a literal in the repo would
    let anyone forge a bundle that verifies."""
    key = (os.environ.get("CHIPSUTRA_SIGNOFF_SIGNING_KEY") or JWT_SECRET or "").strip()
    if not key:
        raise RuntimeError("Set CHIPSUTRA_SIGNOFF_SIGNING_KEY (or JWT_SECRET) to sign sign-off bundles")
    if PUBLIC_MODE and key.lower() in _WEAK_JWT:
        raise RuntimeError("CHIPSUTRA_PUBLIC_MODE requires a strong sign-off signing key")
    return key


def create_access_token(user_id: str, email: str, token_version: int = 0) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "tv": int(token_version or 0),
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
        "type": "access",
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


# The scoped API key (if any) behind the current request. Set by `get_current_user`
# and read by `find_accessible_project`, so the key's project pin and read-only scope
# apply at every `require_project` call site without each route passing it along.
_REQUEST_API_KEY: contextvars.ContextVar = contextvars.ContextVar("request_api_key", default=None)


async def get_current_user(
    authorization: Optional[str] = Header(None),
    request: Request = None,
) -> dict:
    _REQUEST_API_KEY.set(None)
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Not authenticated")
    token = authorization[7:].strip()

    # Scoped CI / automation API key (`Bearer cs_key_...`)
    if is_api_key_token(token):
        api_keys_coll = getattr(db, "api_keys", None)
        if api_keys_coll is None:
            raise HTTPException(status_code=401, detail="Invalid API key")
        key_doc = await api_keys_coll.find_one({"key_hash": hash_secret_token(token)}, {"_id": 0})
        ok, reason = validate_api_key_doc(key_doc)
        if not ok or not key_doc:
            raise HTTPException(status_code=401, detail=reason or "Invalid API key")
        user = await db.users.find_one({"id": key_doc["owner_id"]}, {"_id": 0, "password_hash": 0})
        if not user:
            raise HTTPException(status_code=401, detail="API key owner not found")
        try:
            await api_keys_coll.update_one(
                {"id": key_doc["id"]},
                {"$set": {"last_used_at": datetime.now(timezone.utc).isoformat()}},
            )
        except Exception:
            pass
        user = dict(user)
        user["_api_key"] = {
            "id": key_doc.get("id"),
            "org_id": key_doc.get("org_id"),
            "project_id": key_doc.get("project_id"),
            "scopes": list(key_doc.get("scopes") or []),
        }
        if request is not None:
            allowed, why = api_key_request_allowed(
                user["_api_key"], request.method, request.url.path
            )
            if not allowed:
                raise HTTPException(status_code=403, detail=why)
        _REQUEST_API_KEY.set(user["_api_key"])
        return user

    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")
    user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    # Check token_version so logout / password reset immediately revokes old sessions.
    user_tv = int(user.get("token_version") or 0)
    tok_tv = int(payload.get("tv") or 0)
    if tok_tv != user_tv:
        raise HTTPException(status_code=401, detail="Session revoked — please sign in again")
    return user


async def find_accessible_project(
    pid: str,
    user_id: str,
    min_role: str = "viewer",
    *,
    api_key: Optional[dict] = None,
) -> Optional[dict]:
    """Return project if user is owner, collaborator, or org member with sufficient role."""
    api_key = api_key or _REQUEST_API_KEY.get()
    if api_key:
        pinned = api_key.get("project_id")
        if pinned and pinned != pid:
            return None
        need_scope = "read" if min_role == "viewer" else "generate"
        scopes = set(api_key.get("scopes") or [])
        if need_scope == "generate" and not (scopes & {"generate", "simulate", "signoff", "ci"}):
            return None
        if need_scope == "read" and not (scopes & {"read", "generate", "simulate", "signoff", "ci"}):
            return None

    doc = await db.projects.find_one({"id": pid}, {"_id": 0})
    if not doc:
        return None
    if doc.get("user_id") == user_id:
        return doc
    for c in doc.get("collaborators", []):
        if c.get("user_id") == user_id:
            if min_role == "viewer":
                return doc
            if min_role == "editor" and c.get("role") in ("editor",):
                return doc
    # Organisation-level project ownership (`doc["org_id"]`)
    org_id = doc.get("org_id")
    orgs_coll = getattr(db, "orgs", None)
    if org_id and orgs_coll is not None:
        if api_key and api_key.get("org_id") and api_key["org_id"] != org_id:
            return None
        org_doc = await orgs_coll.find_one({"id": org_id}, {"_id": 0})
        if org_doc and str(org_doc.get("status") or "active").lower() in ("active", "trialing"):
            member = org_model.find_member(org_doc, user_id)
            if member:
                if min_role == "viewer" and org_model.role_at_least(member.get("role"), "viewer"):
                    return doc
                if min_role == "editor" and org_model.role_at_least(member.get("role"), "member"):
                    return doc
    return None


async def require_project(pid: str, user_id: str, min_role: str = "viewer", *, api_key: Optional[dict] = None) -> dict:
    doc = await find_accessible_project(pid, user_id, min_role, api_key=api_key)
    if not doc:
        raise HTTPException(404, "Project not found or insufficient permission")
    return doc

# =========================
# Models
# =========================
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)
    name: str = Field(min_length=1)

class LoginIn(BaseModel):
    email: EmailStr
    password: str

class WaitlistIn(BaseModel):
    email: EmailStr
    name: Optional[str] = None
    company: Optional[str] = None
    role: Optional[str] = None
    tier: Optional[str] = None

class ContactIn(BaseModel):
    name: str
    email: EmailStr
    message: str

class ProjectIn(BaseModel):
    name: str
    description: Optional[str] = ""
    design_type: str = "block"  # block, ip, subsystem, soc, chiplet, multi-chiplet
    language: str = "systemverilog"  # verilog, systemverilog, vhdl, uvm
    workspace_id: Optional[str] = None
    org_id: Optional[str] = None

class GenerateIn(BaseModel):
    project_id: str
    module: str  # testbench, assertions, checkers, covergroups, spec2rtl, rtl2spec, testplan, coverage_holes, debug
    model_provider: str = "ollama"
    model_name: str = MODEL_DEFAULT
    prompt: Optional[str] = ""
    file_ids: Optional[List[str]] = []
    language: Optional[str] = "systemverilog"
    # Closed-loop: paste Verilator/sim log (+ optional prior code) to regenerate/fix
    tool_log: Optional[str] = None
    prior_output: Optional[str] = None
    # testbench path: auto (skeleton-first) | skeleton | llm
    gen_mode: Optional[str] = "auto"
    # testbench methodology: sv | uvm | ovm | vmm (default pure SV)
    tb_methodology: Optional[str] = "sv"
    # Optional user DV knobs: scale, protocol_knobs, memory_map, csr_list, topology
    dv_config: Optional[dict] = None

MODULE_PROMPTS = {
    "testbench": (
        "You are an expert VLSI verification engineer. Generate a Verilator-friendly "
        "SystemVerilog testbench for the provided RTL in {language}. "
        "Default: layered Pure SV (interface, generator, driver, monitor, scoreboard, env, test). "
        "UVM only when methodology=uvm. Exact DUT ports; independent golden; "
        "$dumpfile/$dumpvars/$finish. Never invent ports. Output ONLY SystemVerilog."
    ),
    "assertions": (
        "You are an expert in SystemVerilog Assertions (SVA). Generate comprehensive assertions "
        "for the provided RTL in {language}. Cover: protocol correctness, safety properties, "
        "liveness, and edge cases using ONLY real DUT ports. Output only SVA code with brief comments."
    ),
    "checkers": (
        "You are an expert verification engineer. Generate reusable checker / reference-model "
        "modules for the provided RTL in {language} using ONLY real DUT ports and behavior. "
        "Output only code."
    ),
    "covergroups": (
        "You are a coverage expert. Generate covergroups in {language} for the provided RTL. "
        "Include bins/crosses matching real ports and DUT behavior. Output only code."
    ),
    "spec2rtl": (
        "You are an expert RTL designer. Given the specification below, generate ONLY synthesizable RTL module code in {language}. "
        "Do NOT generate a testbench, interface, class, mailbox, $dumpfile, $finish, or delay-based clock generator. "
        "Output only synthesizable `module ... endmodule` code with brief comments."
    ),
    "rtl2spec": "You are a technical writer + verification expert. Given the RTL below, produce a detailed specification document in Markdown covering: overview, interface signals, functional behavior, timing, corner cases, and verification hints.",
    "testplan": "You are a verification lead. Given the RTL/spec below, produce a comprehensive testplan in Markdown covering: features, scenarios, corner cases, coverage goals, and assertion goals. Structure with sections and tables.",
    "coverage_holes": "You are a coverage closure expert. Given the coverage report / RTL below, identify coverage holes and generate additional {language} tests / sequences to close them. Output actionable test code and short rationale for each.",
    "debug": "You are a hardware debug expert. Analyze the simulation log / failure report below and provide root-cause hypotheses ranked by likelihood, with next debug steps. Output as Markdown."
}

# =========================
# Startup
# =========================
def _guard_python_for_atlas() -> None:
    """Windows + Python 3.14+ often breaks Atlas TLS; require 3.11/3.12 venv."""
    if "mongodb.net" not in MONGO_URL and not MONGO_URL.startswith("mongodb+srv://"):
        return
    if sys.platform != "win32":
        return
    if sys.version_info >= (3, 14):
        venv_py = VENV_DIR / "Scripts" / "python.exe"
        raise RuntimeError(
            f"MongoDB Atlas on Windows needs Python 3.11 or {PYTHON_VERSION} (you are on {sys.version.split()[0]}). "
            "Do not use the default `python` on PATH. Run:\n"
            f"  cd {ROOT_DIR}\n"
            f"  py -{PYTHON_VERSION} -m venv .venv\n"
            "  .\\.venv\\Scripts\\Activate.ps1\n"
            "  pip install -r requirements-oss.txt\n"
            f"  python -m uvicorn server:app --host 0.0.0.0 --port {BACKEND_PORT}\n"
            "Or: .\\run-backend.ps1\n"
            + (f"(venv exists: {venv_py})" if venv_py.is_file() else "")
        )


@app.on_event("startup")
async def startup():
    _assert_jwt_safe_for_public()
    _guard_python_for_atlas()
    try:
        await _ping_mongo_with_retries()
    except Exception as e:
        hint = ""
        err_s = str(e)
        if "localhost" in MONGO_URL or "127.0.0.1" in MONGO_URL:
            hint = (
                " In Docker, localhost is the container — use MongoDB Atlas "
                "(mongodb+srv://...) in backend/.env, not mongodb://localhost:27017."
            )
        elif "SSL" in err_s or "TLS" in err_s or "tlsv1" in err_s.lower() or "ServerSelection" in type(e).__name__:
            hint = _atlas_tls_hint(err_s)
        logger.error("MongoDB connection failed: %s.%s", e, hint)
        raise RuntimeError(f"MongoDB connection failed: {e}.{hint}") from e

    _idx_sem = asyncio.Semaphore(4)

    async def _core_idx(coll, keys, **opts):
        async with _idx_sem:
            return await create_index_safe(coll, keys, **opts)

    await asyncio.gather(
        _core_idx(db.users, "email", unique=True),
        _core_idx(db.projects, "user_id"),
        _core_idx(db.projects, "org_id"),
        _core_idx(db.files, "project_id"),
        _core_idx(db.generations, "project_id"),
        # Durable job events: one row per SSE frame, tailed by seq + auto-purged via BSON TTL.
        _core_idx(db.generation_events, [("generation_id", 1), ("seq", 1)], unique=True),
        _core_idx(db.generation_events, "expires_at", expireAfterSeconds=0),
        # Scoped CI API keys & tamper-evident security audit log + short-lived OAuth codes.
        _core_idx(db.api_keys, "key_hash", unique=True),
        _core_idx(db.api_keys, "owner_id"),
        _core_idx(db.audit_logs, [("chain_scope", 1), ("seq", 1)], unique=True),
        _core_idx(db.audit_logs, [("org_id", 1), ("created_at", -1)]),
        _core_idx(db.oauth_codes, "code_hash", unique=True),
        _core_idx(db.oauth_codes, "expires_at", expireAfterSeconds=0),
        # Organisations: billing/seat unit. Indexed by member for the org switcher.
        _core_idx(db.orgs, "members.user_id"),
        _core_idx(db.orgs, "slug"),
        _core_idx(db.waitlist, "email", unique=True),
        _core_idx(db.workspaces, "owner_id"),
        _core_idx(db.workspaces, "members.user_id"),
        _core_idx(db.notifications, [("user_id", 1), ("created_at", -1)]),
        _core_idx(db.activity, [("workspace_id", 1), ("created_at", -1)]),
        _core_idx(db.coverage_runs, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.formal_runs, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.cdc_runs, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.equiv_runs, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.assertion_kill_runs, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.repair_runs, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.simulations, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.regressions, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.synth_runs, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.cocotb_runs, [("project_id", 1), ("created_at", -1)]),
        _core_idx(db.sta_runs, [("project_id", 1), ("created_at", -1)]),
    )
    _idx = await ensure_indexes(db)
    if _idx["failed"]:
        logger.warning("%d optional index(es) not created: %s", len(_idx["failed"]), _idx["failed"])
    if run_history_keep() > 0:
        _t = asyncio.create_task(_retention_loop())
        _JOB_TASKS.add(_t)
        _t.add_done_callback(_JOB_TASKS.discard)
    # Seed admin
    existing = await db.users.find_one({"email": ADMIN_EMAIL})
    if existing and PUBLIC_MODE and verify_password(
        _LEGACY_ADMIN_PASSWORD, existing.get("password_hash") or ""
    ):
        raise RuntimeError(
            f"The admin account {ADMIN_EMAIL} still uses the published default password. "
            "Reset it (forgot-password flow or a direct DB update) before running in public mode."
        )
    if not existing:
        _admin_pw = ADMIN_PASSWORD
        _generated = False
        if not _admin_pw and PUBLIC_MODE:
            logger.warning(
                "ADMIN_PASSWORD is not set and CHIPSUTRA_PUBLIC_MODE is on: "
                "no admin account was seeded. Set ADMIN_PASSWORD to create one."
            )
        else:
            if not _admin_pw:
                _admin_pw = secrets.token_urlsafe(16)
                _generated = True
            await db.users.insert_one({
                "id": str(uuid.uuid4()),
                "email": ADMIN_EMAIL,
                "password_hash": hash_password(_admin_pw),
                "name": "ChipSutra Admin",
                "role": "admin",
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
            logger.info(f"Admin user seeded: {ADMIN_EMAIL}")
            if _generated:
                logger.warning(
                    "ADMIN_PASSWORD was not set; a one-time random admin password was generated "
                    "but is intentionally not logged. Set ADMIN_PASSWORD explicitly to control "
                    "the admin credential."
                )
    init_storage()  # storage_provider abstraction — auto Emergent or local
    # Optional anonymous telemetry (opt-in, privacy-safe)
    if os.environ.get("TELEMETRY_ENABLED", "false").lower() == "true":
        import asyncio as _asyncio
        _asyncio.create_task(_send_telemetry_ping())
    # Cut first-token latency for ChipSutra-VLSI (background; never blocks startup)
    if os.environ.get("OLLAMA_URL"):
        asyncio.create_task(prewarm_ollama())
    asyncio.create_task(_warm_rag_index())


async def _warm_rag_index():
    try:
        import rag_vector

        await asyncio.to_thread(rag_vector.warm_index)
        logger.info("RAG vector index warm: %s", rag_vector.rag_vector_status().get("backend"))
    except Exception as e:
        logger.debug("RAG vector warm skipped: %s", e)

async def _send_telemetry_ping():
    """Anonymous one-time startup ping. Sends only a random UUID + version. No user data."""
    try:
        import httpx
        install_id = os.environ.get("CHIPSUTRA_INSTALL_ID")
        if not install_id:
            install_id = str(uuid.uuid4())
            logger.info(f"[telemetry] first-run install_id={install_id} (set CHIPSUTRA_INSTALL_ID to persist)")
        payload = {"install_id": install_id, "version": "0.8.0", "ts": datetime.now(timezone.utc).isoformat()}
        endpoint = os.environ.get("TELEMETRY_ENDPOINT", "https://chipsutra-verify.emergent.host/api/telemetry/hello")
        async with httpx.AsyncClient(timeout=5.0) as c:
            await c.post(endpoint, json=payload)
        logger.info("[telemetry] anonymous startup ping sent")
    except Exception as e:
        logger.debug(f"[telemetry] ping skipped: {e}")

@api.post("/telemetry/hello")
async def telemetry_hello(request: Request):
    """Receive anonymous install ping from self-hosted installations."""
    _rate_limit(f"telemetry:{_client_ip(request)}", max_calls=20, window_s=3600)
    raw = await request.body()
    if len(raw) > 2048:
        raise HTTPException(413, "Telemetry payload too large")
    try:
        body = json.loads(raw.decode("utf-8"))
    except Exception:
        return {"ok": False}
    if not isinstance(body, dict):
        return {"ok": False}
    await db.telemetry.insert_one({
        "install_id": str(body.get("install_id") or "")[:64],
        "version": str(body.get("version") or "")[:32],
        "user_agent": request.headers.get("user-agent", "")[:200],
        "received_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"ok": True}

@app.on_event("shutdown")
async def shutdown():
    client.close()

# =========================
# Health
# =========================
@api.get("/")
async def root():
    return {"name": "ChipSutra API", "status": "ok"}

@api.get("/health")
async def health():
    providers = llm_available_providers()
    mongo = {"ok": False, "error": None}
    try:
        await asyncio.wait_for(client.admin.command("ping"), timeout=2.5)
        mongo = {"ok": True, "error": None}
    except Exception as e:
        err = str(e)
        logger.warning("health: Mongo ping failed: %s", err[:240])
        tls = "SSL" in err or "TLS" in err or "tlsv1" in err.lower()
        hint = None
        if tls:
            hint = (
                "MongoDB Atlas Network Access is blocking this host. "
                "For multi-user online ChipSutra: allow 0.0.0.0/0 (API→Atlas only; users never connect to Mongo)."
                + _public_ipv4_for_atlas_hint()
            )
        mongo = {"ok": False, "error": "tls_handshake_failed" if tls else "unreachable", "hint": hint}
    status = "healthy" if mongo["ok"] else "degraded"
    return {
        "status": status,
        "mongo": mongo,
        "storage": storage_mode(),
        "verilator": has_tool("verilator"),
        "yosys": has_tool("yosys"),
        "eqy": has_tool("eqy"),
        "sby": has_tool("sby"),
        "cocotb": has_tool("cocotb_config"),
        "iverilog": has_tool("iverilog"),
        "verible": has_tool("verible_lint"),
        "slang": has_tool("slang"),
        "opensta": bool(sta_bin()),
        "fst": fst_status(),
        "rate_limit": rate_limit_status(),
        "llm_providers": providers,
        "ollama": llm_ollama_status(),
        "rag": llm_rag_status(),
        "rtl_ports": rtl_ports_status(),
        "lint_feedback": lint_feedback_status(),
        "eda_tools": tool_versions(),
        "cdc": {"engine": "chipsutra-cdc-v0|v1-yosys", "status": "experimental"},
        "google_auth": google_mode(),
        "llm_router": {
            "prewarm": prewarm_status(),
            "verilator": bool(verilator_bin()),
        },
        "public_mode": PUBLIC_MODE,
        "free_daily_quota": FREE_DAILY_QUOTA,
        "refuse_mock_sim": REFUSE_MOCK_SIM,
        "compute_pools": compute_pool_status(),
        "signoff_public_key": signoff_public_key_hex(_signoff_signing_secret()),
    }

# =========================
# Auth endpoints
# =========================
class ForgotPasswordIn(BaseModel):
    email: EmailStr


class ResetPasswordIn(BaseModel):
    token: str = Field(min_length=8)
    new_password: str = Field(min_length=8)


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    org_id: Optional[str] = None
    project_id: Optional[str] = None
    scopes: Optional[List[str]] = None
    expires_days: Optional[int] = 90


@api.post("/auth/register")
async def register(inp: RegisterIn, request: Request):
    _rate_limit(f"register:{_client_ip(request)}", max_calls=10, window_s=600)
    email = inp.email.lower()
    if not signup_allowed(email):
        raise HTTPException(403, SIGNUP_CLOSED_MESSAGE)
    if await db.users.find_one({"email": email}):
        raise HTTPException(400, "Email already registered")
    user_id = str(uuid.uuid4())
    doc = {
        "id": user_id,
        "email": email,
        "password_hash": hash_password(inp.password),
        "name": inp.name,
        "role": "user",
        "token_version": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.users.insert_one(doc)
    await record_audit_event(
        db,
        action="auth.register",
        actor_id=user_id,
        actor_email=email,
        target_type="user",
        target_id=user_id,
        ip=_client_ip(request),
    )
    token = create_access_token(user_id, email, token_version=0)
    return {"access_token": token, "user": {"id": user_id, "email": email, "name": inp.name, "role": "user"}}


@api.post("/auth/login")
async def login(inp: LoginIn, request: Request):
    _rate_limit(f"login:{_client_ip(request)}", max_calls=30, window_s=300)
    email = inp.email.lower()
    user = await db.users.find_one({"email": email})
    if not user or not user.get("password_hash") or not verify_password(inp.password, user["password_hash"]):
        raise HTTPException(401, "Invalid email or password")
    tv = int(user.get("token_version") or 0)
    token = create_access_token(user["id"], user["email"], token_version=tv)
    await record_audit_event(
        db,
        action="auth.login",
        actor_id=user["id"],
        actor_email=user["email"],
        target_type="user",
        target_id=user["id"],
        ip=_client_ip(request),
    )
    return {
        "access_token": token,
        "user": {"id": user["id"], "email": user["email"], "name": user["name"], "role": user.get("role", "user")},
    }


@api.get("/auth/me")
async def me(user=Depends(get_current_user)):
    # Attach usage info
    today = datetime.now(timezone.utc).date().isoformat()
    u = await db.users.find_one({"id": user["id"]}, {"_id": 0, "daily_generations": 1, "daily_reset": 1})
    used_today = ((u or {}).get("daily_generations", 0) if (u or {}).get("daily_reset") == today else 0)
    out = {k: v for k, v in user.items() if k != "_api_key"}
    out["usage"] = {
        "generations_today": used_today,
        "free_daily_quota": FREE_DAILY_QUOTA,
        "unlimited": user.get("tier") == "pro" or user.get("role") == "admin",
    }
    return out


@api.post("/auth/send-verify")
async def send_verify(request: Request, user=Depends(get_current_user)):
    """Generate a hashed email verification token and deliver via SMTP when configured.

    Never returns the raw verification link in `PUBLIC_MODE`, preventing inbox bypass.
    """
    _rate_limit(f"send_verify:{user['id']}", max_calls=5, window_s=900)
    if user.get("email_verified"):
        return {"ok": True, "already_verified": True}
    tok = mint_ephemeral_token(ttl_minutes=24 * 60)
    await db.users.update_one(
        {"id": user["id"]},
        {
            "$set": {
                "email_verify_hash": tok["token_hash"],
                "email_verify_expires_at": tok["expires_at"],
                "email_verify_sent_at": datetime.now(timezone.utc).isoformat(),
            },
            "$unset": {"email_verify_token": ""},
        },
    )
    base_url = (os.environ.get("PUBLIC_API_URL") or os.environ.get("FRONTEND_URL") or "").rstrip("/")
    verify_path = f"/api/auth/verify?token={tok['raw']}"
    full_link = f"{base_url}{verify_path}" if base_url else verify_path
    mail = send_transactional_email(
        to_email=user["email"],
        subject="Verify your ChipSutra email",
        body_text=(
            f"Hello {user.get('name') or user['email']},\n\n"
            f"Verify your ChipSutra email within 24 hours:\n{full_link}\n"
        ),
    )
    if PUBLIC_MODE:
        return {"ok": True, "email_sent": mail["sent"]}
    if not mail["sent"]:
        logger.info("[email-verify:local-dev] user=%s link=%s", user["email"], verify_path)
        return {
            "ok": True,
            "email_sent": False,
            "verify_link_hint": verify_path,
            "note": "Local self-host mode only (hidden in PUBLIC_MODE). Configure SMTP_HOST for email delivery.",
        }
    return {"ok": True, "email_sent": True}


@api.get("/auth/verify")
async def verify_email(token: str = Query(...)):
    token_clean = (token or "").strip()
    if not token_clean:
        raise HTTPException(400, "Invalid or expired verification token")
    th = hash_secret_token(token_clean)
    u = await db.users.find_one(
        {"$or": [{"email_verify_hash": th}, {"email_verify_token": token_clean}]},
        {"_id": 0},
    )
    if not u:
        raise HTTPException(400, "Invalid or expired verification token")
    if u.get("email_verify_hash") and not token_hash_valid(
        stored_hash=u.get("email_verify_hash"),
        stored_expires_at=u.get("email_verify_expires_at"),
        provided_raw=token_clean,
    ):
        raise HTTPException(400, "Invalid or expired verification token")
    await db.users.update_one(
        {"id": u["id"]},
        {
            "$set": {"email_verified": True, "email_verified_at": datetime.now(timezone.utc).isoformat()},
            "$unset": {"email_verify_token": "", "email_verify_hash": "", "email_verify_expires_at": ""},
        },
    )
    return {"ok": True, "email": u["email"], "message": "Email verified. You can now generate."}


@api.post("/auth/forgot-password")
async def forgot_password(inp: ForgotPasswordIn, request: Request):
    """Enumeration-safe password reset request (30-min SHA-256 hashed token)."""
    _rate_limit(f"forgot_pw:{_client_ip(request)}", max_calls=8, window_s=900)
    email = inp.email.lower()
    generic_msg = "If an account exists for that email, password reset instructions have been sent."
    u = await db.users.find_one({"email": email}, {"_id": 0, "id": 1, "email": 1, "name": 1})
    if not u:
        return {"ok": True, "message": generic_msg}

    tok = mint_ephemeral_token(ttl_minutes=30)
    await db.users.update_one(
        {"id": u["id"]},
        {
            "$set": {
                "password_reset_hash": tok["token_hash"],
                "password_reset_expires_at": tok["expires_at"],
            }
        },
    )
    frontend_root = (os.environ.get("FRONTEND_URL") or "").rstrip("/")
    reset_url = f"{frontend_root}/login?reset_token={tok['raw']}" if frontend_root else f"/login?reset_token={tok['raw']}"
    mail = send_transactional_email(
        to_email=u["email"],
        subject="Reset your ChipSutra password",
        body_text=(
            f"Hello {u.get('name') or u['email']},\n\n"
            f"Use this one-time link within 30 minutes to reset your password:\n{reset_url}\n\n"
            "If you did not request a reset, you can safely ignore this message.\n"
        ),
    )
    await record_audit_event(
        db,
        action="auth.password_reset_requested",
        actor_id=u["id"],
        actor_email=u["email"],
        target_type="user",
        target_id=u["id"],
        ip=_client_ip(request),
        meta={"email_sent": mail["sent"]},
    )
    if not PUBLIC_MODE and not mail["sent"]:
        logger.info("[password-reset:local-dev] user=%s reset_token=%s", u["email"], tok["raw"])
    return {"ok": True, "message": generic_msg}


@api.post("/auth/reset-password")
async def reset_password(inp: ResetPasswordIn, request: Request):
    """Verify one-time reset token, set new bcrypt hash, and revoke all existing JWTs."""
    _rate_limit(f"reset_pw:{_client_ip(request)}", max_calls=10, window_s=900)
    raw_tok = inp.token.strip()
    th = hash_secret_token(raw_tok)
    u = await db.users.find_one({"password_reset_hash": th}, {"_id": 0})
    if not u or not token_hash_valid(
        stored_hash=u.get("password_reset_hash"),
        stored_expires_at=u.get("password_reset_expires_at"),
        provided_raw=raw_tok,
    ):
        raise HTTPException(400, "Invalid or expired password reset token")

    next_tv = int(u.get("token_version") or 0) + 1
    await db.users.update_one(
        {"id": u["id"]},
        {
            "$set": {
                "password_hash": hash_password(inp.new_password),
                "token_version": next_tv,
                "password_updated_at": datetime.now(timezone.utc).isoformat(),
            },
            "$unset": {"password_reset_hash": "", "password_reset_expires_at": ""},
        },
    )
    await record_audit_event(
        db,
        action="auth.password_reset_completed",
        actor_id=u["id"],
        actor_email=u["email"],
        target_type="user",
        target_id=u["id"],
        ip=_client_ip(request),
    )
    return {"ok": True, "message": "Password updated. Please sign in with your new password."}


@api.post("/auth/logout")
async def logout(request: Request, user=Depends(get_current_user)):
    """Increment `token_version` to revoke active JWT sessions immediately."""
    if not user.get("_api_key"):
        await db.users.update_one({"id": user["id"]}, {"$inc": {"token_version": 1}})
        await record_audit_event(
            db,
            action="auth.logout",
            actor_id=user["id"],
            actor_email=user.get("email") or "",
            target_type="user",
            target_id=user["id"],
            ip=_client_ip(request),
        )
    return {"ok": True, "revoked": True}


# =========================
# Scoped CI / Automation API Keys (`cs_key_...`)
# =========================
@api.post("/api-keys")
async def create_api_key(inp: ApiKeyIn, request: Request, user=Depends(get_current_user)):
    """Create a scoped CI/CD API key (`cs_key_...`). Raw secret is returned once only."""
    if user.get("_api_key"):
        raise HTTPException(403, "API keys cannot mint secondary API keys; use an interactive user session.")
    _rate_limit(f"api_keys:{user['id']}", max_calls=15, window_s=3600)
    if inp.org_id:
        await _require_org(inp.org_id, user["id"], "admin")
    if inp.project_id:
        await require_project(inp.project_id, user["id"], "editor")
    try:
        raw_key, doc = mint_api_key(
            name=inp.name,
            owner_id=user["id"],
            org_id=inp.org_id,
            project_id=inp.project_id,
            scopes=inp.scopes,
            expires_days=inp.expires_days,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    await db.api_keys.insert_one(dict(doc))
    await record_audit_event(
        db,
        action="api_key.created",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        org_id=inp.org_id,
        project_id=inp.project_id,
        target_type="api_key",
        target_id=doc["id"],
        ip=_client_ip(request),
        meta={"name": doc["name"], "scopes": doc["scopes"], "prefix": doc["key_prefix"]},
    )
    safe = {k: v for k, v in doc.items() if k != "key_hash"}
    return {"api_key": raw_key, "key": safe, "available_scopes": sorted(VALID_API_SCOPES)}


@api.get("/api-keys")
async def list_api_keys(user=Depends(get_current_user)):
    docs = (
        await db.api_keys.find({"owner_id": user["id"], "revoked": {"$ne": True}}, {"_id": 0, "key_hash": 0})
        .sort("created_at", -1)
        .to_list(100)
    )
    return {"items": docs}


@api.delete("/api-keys/{key_id}")
async def revoke_api_key(key_id: str, request: Request, user=Depends(get_current_user)):
    doc = await db.api_keys.find_one({"id": key_id, "owner_id": user["id"]}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "API key not found")
    await db.api_keys.update_one(
        {"id": key_id},
        {"$set": {"revoked": True, "revoked_at": datetime.now(timezone.utc).isoformat()}},
    )
    await record_audit_event(
        db,
        action="api_key.revoked",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        org_id=doc.get("org_id"),
        project_id=doc.get("project_id"),
        target_type="api_key",
        target_id=key_id,
        ip=_client_ip(request),
    )
    return {"ok": True}

# =========================
# Waitlist / Contact
# =========================
@api.post("/waitlist")
async def waitlist(inp: WaitlistIn, request: Request):
    _rate_limit(f"waitlist:{_client_ip(request)}", max_calls=20, window_s=3600)
    doc = {
        "id": str(uuid.uuid4()),
        "email": inp.email.lower(),
        "name": inp.name,
        "company": inp.company,
        "role": inp.role,
        "tier": inp.tier,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        await db.waitlist.insert_one(doc)
    except Exception:
        raise HTTPException(400, "Email already on waitlist")
    return {"ok": True, "message": "Added to waitlist"}

@api.post("/contact")
async def contact(inp: ContactIn, request: Request):
    _rate_limit(f"contact:{_client_ip(request)}", max_calls=20, window_s=3600)
    doc = inp.model_dump()
    doc["id"] = str(uuid.uuid4())
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    await db.contact_messages.insert_one(doc)
    return {"ok": True}

# =========================
# Projects
# =========================
@api.post("/projects")
async def create_project(inp: ProjectIn, user=Depends(get_current_user)):
    pid = str(uuid.uuid4())
    if inp.workspace_id:
        role = await get_workspace_role(inp.workspace_id, user["id"])
        if not role:
            raise HTTPException(403, "You are not a member of that workspace")
    clean_org_id = (inp.org_id or "").strip() or None
    if clean_org_id:
        org_doc = await _require_org(clean_org_id, user["id"], "member")
        proj_ent = org_model.entitlement(org_doc, "projects")
        if proj_ent["value"] is not None:
            existing_count = await db.projects.count_documents({"org_id": clean_org_id})
            if existing_count >= int(proj_ent["value"]):
                raise HTTPException(
                    402,
                    f"Organisation project limit reached ({proj_ent['value']} projects on the "
                    f"{org_doc.get('plan')} plan). Upgrade the plan to create more.",
                )
    doc = {
        "id": pid,
        "user_id": user["id"],
        "workspace_id": inp.workspace_id,
        "org_id": clean_org_id,
        "name": inp.name,
        "description": inp.description,
        "design_type": inp.design_type,
        "language": inp.language,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.projects.insert_one(doc)
    if inp.workspace_id:
        await log_activity(inp.workspace_id, user["id"], user.get("name") or user["email"],
                           "project_created", "project", pid, inp.name)
    doc.pop("_id", None)
    return doc


@api.post("/projects/quickstart")
async def quickstart_counter(user=Depends(get_current_user)):
    """First-project wizard: create a project and import the golden counter DUT."""
    pid = str(uuid.uuid4())
    doc = {
        "id": pid,
        "user_id": user["id"],
        "workspace_id": None,
        "name": "First project — counter",
        "description": "60-second wizard: golden counter.sv → Generate testbench → Simulate.",
        "design_type": "block",
        "language": "systemverilog",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "wizard": True,
    }
    await db.projects.insert_one(doc)
    path = GOLDEN_DIR / "counter.sv"
    if not path.is_file():
        raise HTTPException(404, "Golden counter.sv missing from this install")
    saved = await _persist_project_text_file(
        project_id=pid,
        filename="counter.sv",
        content=path.read_text(encoding="utf-8"),
        kind="rtl",
        content_type="text/plain",
    )
    doc.pop("_id", None)
    return {
        "project": doc,
        "files": [saved],
        "steps": [
            "Select counter.sv",
            "Generate → Testbench (Pure SV)",
            "Simulate (Verilator)",
        ],
    }

@api.get("/projects")
async def list_projects(user=Depends(get_current_user)):
    org_ids: List[str] = []
    orgs_coll = getattr(db, "orgs", None)
    if orgs_coll is not None:
        user_orgs = await orgs_coll.find(
            {"members.user_id": user["id"], "status": {"$in": ["active", "trialing"]}},
            {"_id": 0, "id": 1},
        ).to_list(100)
        org_ids = [o["id"] for o in user_orgs if o.get("id")]

    clauses: List[dict] = [{"user_id": user["id"]}, {"collaborators.user_id": user["id"]}]
    if org_ids:
        clauses.append({"org_id": {"$in": org_ids}})

    docs = await db.projects.find({"$or": clauses}, {"_id": 0}).sort("created_at", -1).to_list(500)
    api_key = user.get("_api_key")
    if api_key and api_key.get("project_id"):
        docs = [d for d in docs if d.get("id") == api_key["project_id"]]
    for d in docs:
        d["is_owner"] = d.get("user_id") == user["id"]
    return docs

async def _retention_loop() -> None:
    """Optional: prune old run rows every few hours when CHIPSUTRA_RUN_HISTORY_KEEP > 0."""
    while True:
        try:
            removed = await prune_runs(db)
            if removed:
                logger.info("retention pruned run history: %s", removed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("retention pass failed: %s", exc)
        await asyncio.sleep(6 * 3600)


GEN_PREVIEW_CHARS = 6000


@api.get("/projects/{pid}")
async def get_project(pid: str, gen_limit: int = Query(200, ge=1, le=500), user=Depends(get_current_user)):
    doc = await require_project(pid, user["id"], "viewer")
    # File bodies are fetched on demand (/files/{id}/content); the project payload only
    # needs metadata. Generations keep a preview of their output so opening a project does
    # not ship every full testbench; the history list loads the rest from /generations/{id}.
    files = await db.files.find(
        {"project_id": pid, "is_deleted": {"$ne": True}}, {"_id": 0, "inline_content": 0}
    ).to_list(500)
    generations = await db.generations.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(
        max(1, min(gen_limit, 500))
    )
    for g in generations:
        out = g.get("output")
        if isinstance(out, str) and len(out) > GEN_PREVIEW_CHARS:
            g["output"] = out[:GEN_PREVIEW_CHARS]
            g["output_truncated"] = True
            g["output_chars"] = len(out)
    doc["files"] = files
    doc["generations"] = generations
    doc["is_owner"] = doc.get("user_id") == user["id"]
    return doc

@api.delete("/projects/{pid}")
async def delete_project(pid: str, user=Depends(get_current_user)):
    res = await db.projects.delete_one({"id": pid, "user_id": user["id"]})
    if res.deleted_count == 0:
        raise HTTPException(404, "Project not found or you are not the owner")
    # Reclaim everything the project owned (runs, events, blobs). Without this the rows and
    # stored files were orphaned and never freed.
    try:
        purged = await purge_project(db, pid, adelete_object)
    except Exception as exc:
        await db.files.update_many({"project_id": pid}, {"$set": {"is_deleted": True}})
        purged = {"error": public_error(exc, f"Project {pid} purge", log=logger)}
    return {"ok": True, "purged": purged}

# =========================
# Collaboration
# =========================
class InviteIn(BaseModel):
    email: EmailStr
    role: str = "editor"  # editor | viewer

@api.post("/projects/{pid}/collaborators")
async def add_collaborator(pid: str, inp: InviteIn, user=Depends(get_current_user)):
    proj = await db.projects.find_one({"id": pid, "user_id": user["id"]})
    if not proj:
        raise HTTPException(404, "Project not found or you are not the owner")
    email = inp.email.lower()
    if email == user["email"]:
        raise HTTPException(400, "You are already the owner")
    invited_user = await db.users.find_one({"email": email})
    if not invited_user:
        raise HTTPException(404, "No ChipSutra user with that email. Ask them to sign up first.")
    for c in proj.get("collaborators", []):
        if c.get("user_id") == invited_user["id"]:
            raise HTTPException(400, "Already a collaborator")
    entry = {
        "user_id": invited_user["id"],
        "email": email,
        "name": invited_user.get("name"),
        "role": inp.role if inp.role in ("editor", "viewer") else "editor",
        "added_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.projects.update_one({"id": pid}, {"$push": {"collaborators": entry}})
    # Notify invited user
    await create_notification(
        invited_user["id"],
        kind="project_invite",
        title=f"You were added to '{proj['name']}'",
        body=f"{user.get('name') or user['email']} invited you as {entry['role']}.",
        link=f"/app/projects/{pid}",
        meta={"project_id": pid, "role": entry["role"]},
    )
    await log_activity(
        workspace_id=proj.get("workspace_id"),
        actor_id=user["id"], actor_name=user.get("name") or user["email"],
        action="collaborator_added",
        target_type="project", target_id=pid, target_name=proj["name"],
        meta={"invited_email": email, "role": entry["role"]},
    )
    return entry

@api.get("/projects/{pid}/collaborators")
async def list_collaborators(pid: str, user=Depends(get_current_user)):
    proj = await require_project(pid, user["id"], "viewer")
    return proj.get("collaborators", [])

@api.delete("/projects/{pid}/collaborators/{collab_user_id}")
async def remove_collaborator(pid: str, collab_user_id: str, user=Depends(get_current_user)):
    proj = await db.projects.find_one({"id": pid, "user_id": user["id"]})
    if not proj:
        raise HTTPException(404, "Project not found or you are not the owner")
    await db.projects.update_one({"id": pid}, {"$pull": {"collaborators": {"user_id": collab_user_id}}})
    return {"ok": True}

# =========================
# Comments on generations
# =========================
class CommentIn(BaseModel):
    text: str

@api.post("/generations/{gen_id}/comments")
async def add_comment(gen_id: str, inp: CommentIn, user=Depends(get_current_user)):
    gen = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not gen:
        raise HTTPException(404, "Generation not found")
    await require_project(gen["project_id"], user["id"], "viewer")
    doc = {
        "id": str(uuid.uuid4()),
        "generation_id": gen_id,
        "user_id": user["id"],
        "user_name": user.get("name") or user["email"],
        "user_email": user["email"],
        "text": inp.text[:2000],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.comments.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api.get("/generations/{gen_id}/comments")
async def list_comments(gen_id: str, user=Depends(get_current_user)):
    gen = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not gen:
        raise HTTPException(404, "Generation not found")
    await require_project(gen["project_id"], user["id"], "viewer")
    docs = await db.comments.find({"generation_id": gen_id}, {"_id": 0}).sort("created_at", 1).to_list(200)
    return docs

@api.delete("/comments/{comment_id}")
async def delete_comment(comment_id: str, user=Depends(get_current_user)):
    doc = await db.comments.find_one({"id": comment_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Comment not found")
    if doc["user_id"] != user["id"]:
        raise HTTPException(403, "You can only delete your own comments")
    await db.comments.delete_one({"id": comment_id})
    return {"ok": True}

# =========================
# File uploads
# =========================
ALLOWED_EXTS = {"v", "sv", "vhd", "vhdl", "pdf", "md", "docx", "txt", "vcd", "fst", "csv", "json", "log", "rpt", "lib", "sdc", "xml"}

@api.post("/projects/{pid}/files")
async def upload_file(pid: str, file: UploadFile = File(...), kind: str = Form("rtl"), user=Depends(get_current_user)):
    await require_project(pid, user["id"], "editor")
    ext = (file.filename.rsplit(".", 1)[-1] if "." in file.filename else "bin").lower()
    if ext not in ALLOWED_EXTS:
        raise HTTPException(400, f"Unsupported file extension: .{ext}")
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(400, "File too large (max 10MB)")
    file_id = str(uuid.uuid4())
    path = f"{APP_NAME}/projects/{pid}/{file_id}.{ext}"
    try:
        result = await aput_object(path, data, file.content_type or "application/octet-stream")
        storage_path = result["path"]
    except Exception as e:
        logger.warning(f"Storage upload failed, storing inline: {e}")
        storage_path = None
    if ext in _INLINE_TEXT_EXTS:
        _text = data.decode("utf-8", errors="ignore")
    elif ext in ("pdf", "docx"):
        # PDF/DOCX specs are text-extracted so a port list inside them can drive a bench.
        _text = extract_spec_file_text(data, ext) or None
    else:
        _text = None
    doc = {
        "id": file_id,
        "project_id": pid,
        "original_filename": file.filename,
        "ext": ext,
        "kind": kind,
        "size": len(data),
        "content_type": file.content_type or "application/octet-stream",
        "storage_path": storage_path,
        # Small RTL/spec text stays inline so Generate works even if local storage paths
        # differ between Docker and native hosts. Large text and every waveform live only in
        # object storage (see storage_policy). If storage failed, keep it inline: no data loss.
        "inline_content": inline_text_for(ext, _text, stored=storage_path is not None),
        "is_deleted": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.files.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api.get("/projects/{pid}/files/{file_id}/content")
async def get_file_content(pid: str, file_id: str, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "viewer")
    doc = await db.files.find_one({"id": file_id, "project_id": pid, "is_deleted": False}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "File not found")
    if doc.get("inline_content") is not None:
        return {"content": doc["inline_content"], "filename": doc["original_filename"], "ext": doc["ext"]}
    if doc.get("storage_path"):
        try:
            data, _ = await aget_object(doc["storage_path"])
            text = data.decode("utf-8", errors="ignore")
            return {"content": text, "filename": doc["original_filename"], "ext": doc["ext"]}
        except Exception as e:
            raise HTTPException(500, f"Cannot read file: {e}")
    return {"content": "", "filename": doc["original_filename"], "ext": doc["ext"]}

@api.delete("/projects/{pid}/files/{file_id}")
async def delete_file(pid: str, file_id: str, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "editor")
    await db.files.update_one({"id": file_id, "project_id": pid}, {"$set": {"is_deleted": True}})
    fdoc = await db.files.find_one({"id": file_id, "project_id": pid}, {"_id": 0})
    if fdoc:
        try:
            await purge_file(db, fdoc, adelete_object)
        except Exception as exc:
            logger.warning("file purge failed for %s: %s", file_id, exc)
    return {"ok": True}

# =========================
# AI Generation
# =========================
def _tb_contract(*, spec_text: str, rtl_text: str, top: str) -> Optional[dict]:
    """Verification contract summary for a testbench run (None when nothing parses)."""
    try:
        spec = contract_from_spec(spec_text) if (spec_text or "").strip() else None
        rtl = contract_from_rtl(rtl_text, top=top) if (rtl_text or "").strip() else None
        merged = merge_contracts(spec, rtl)
        return merged.summary() if merged else None
    except Exception:
        logger.exception("verification contract build failed")
        return None


def _is_spec_doc(fdoc: dict) -> bool:
    """A specification document (intent), as opposed to RTL or tool output."""
    if (fdoc.get("kind") or "").lower() == "spec":
        return True
    ext = (fdoc.get("ext") or "").lower()
    if not ext and "." in (fdoc.get("original_filename") or ""):
        ext = fdoc["original_filename"].rsplit(".", 1)[-1].lower()
    return ext in _SPEC_EXTS


def _get_file_text(fdoc: dict) -> str:
    inline = fdoc.get("inline_content")
    if inline:
        return inline
    path = fdoc.get("storage_path")
    if path:
        try:
            data, _ = get_object(path)
            ext = (fdoc.get("ext") or "").lower()
            if ext in ("pdf", "docx"):
                return extract_spec_file_text(data, ext)
            return data.decode("utf-8", errors="ignore")
        except Exception as e:
            logger.warning(
                "Cannot read file %s from storage_path=%s: %s",
                fdoc.get("original_filename") or fdoc.get("id"),
                path,
                e,
            )
            return ""
    return ""

def _get_file_bytes(fdoc: dict) -> bytes:
    """Raw bytes of a stored file (binary-safe — FST waveforms cannot round-trip as text)."""
    if fdoc.get("storage_path"):
        try:
            data, _ = get_object(fdoc["storage_path"])
            return data
        except Exception:
            return b""
    inline = fdoc.get("inline_content")
    if inline:
        return inline.encode("utf-8", errors="ignore")
    return b""

@api.post("/generate/stream")
async def generate_stream(
    inp: GenerateIn,
    request: Request,
    user=Depends(get_current_user),
):
    _rate_limit(f"generate:{user['id']}", max_calls=40, window_s=3600)
    _rate_limit(f"generate_ip:{_client_ip(request)}", max_calls=80, window_s=3600)
    # One switch for the whole request: durable job events (default) so a client
    # disconnect cannot discard a finished 4-5 minute generate.
    _durable = (os.environ.get("CHIPSUTRA_DURABLE_JOBS", "true").strip().lower()
                not in ("0", "false", "no"))
    proj = await require_project(inp.project_id, user["id"], "editor")
    # Promoted goldens are tenant-private: scope this request's lookups to the project's org/user.
    from tb_promote import set_tenant as _set_promote_tenant
    _set_promote_tenant(proj.get("org_id") or proj.get("user_id") or user["id"])
    if inp.module not in MODULE_PROMPTS:
        raise HTTPException(400, "Unknown module")

    # ---- Quota + email verification enforcement (skip for admins & Pro tier) ----
    tier = user.get("tier", "free")
    if user.get("role") != "admin" and tier == "free":
        if REQUIRE_EMAIL_VERIFICATION and not user.get("email_verified", False) and user.get("auth_provider") != "google":
            raise HTTPException(403, "Please verify your email before generating. Check /api/auth/send-verify to resend the link.")
        if FREE_DAILY_QUOTA > 0:
            today = datetime.now(timezone.utc).date().isoformat()
            u = await db.users.find_one({"id": user["id"]}, {"_id": 0, "daily_generations": 1, "daily_reset": 1})
            if u.get("daily_reset") != today:
                await db.users.update_one({"id": user["id"]}, {"$set": {"daily_generations": 0, "daily_reset": today}})
                used = 0
            else:
                used = u.get("daily_generations", 0)
            if used >= FREE_DAILY_QUOTA:
                raise HTTPException(429, f"Daily quota reached ({FREE_DAILY_QUOTA} generations/day on Free tier). Upgrade to Pro for unlimited.")
            await db.users.update_one({"id": user["id"]}, {"$inc": {"daily_generations": 1}})

    # ---- Org entitlement enforcement (project belongs to an organisation) ----
    # The user-level quota above is the self-host / personal path. When a project
    # is owned by an org, the org's plan is the authority: it carries the seat
    # cap, the daily generation cap, and the feature flags. Checked here so a
    # downgrade takes effect immediately rather than at the next billing cycle.
    _org: Optional[dict] = None
    if proj.get("org_id"):
        _org = await db.orgs.find_one({"id": proj["org_id"]}, {"_id": 0})
        if not _org:
            raise HTTPException(
                409, "This project's organisation no longer exists. Contact an admin."
            )
        _member = org_model.find_member(_org, user["id"])
        if not _member:
            raise HTTPException(403, "You are no longer a member of this organisation")
        _seat_ok = org_model.entitlement(_org, "seats")
        if _seat_ok["allowed"] is False:
            raise HTTPException(402, _seat_ok["reason"] or "Seat limit exceeded")
        _gen = org_model.entitlement(_org, "generations_per_day")
        if _gen["value"] is not None:
            _today = datetime.now(timezone.utc).date().isoformat()
            _used = await db.usage_daily.find_one(
                {"org_id": _org["id"], "date": _today}, {"_id": 0, "generations": 1}
            )
            _n = int((_used or {}).get("generations") or 0)
            if _n >= int(_gen["value"]):
                raise HTTPException(
                    429,
                    f"Organisation daily limit reached ({_gen['value']} generations/day "
                    f"on the {_org.get('plan')} plan). Upgrade the plan to continue.",
                )
            await db.usage_daily.update_one(
                {"org_id": _org["id"], "date": _today},
                {"$inc": {"generations": 1}},
                upsert=True,
            )
        # Feature gate for the methodology being requested. tb_meth is not
        # resolved yet at this point in the handler, so normalise here.
        _need = (
            "uvm_tb"
            if inp.module == "testbench"
            and normalize_methodology(inp.tb_methodology or "sv", prompt=inp.prompt or "")
            == "uvm"
            else ""
        )
        if _need and not org_model.feature_enabled(_org, _need):
            _fe = org_model.entitlement(_org, _need)
            raise HTTPException(402, _fe["reason"] or f"{_need} is not in this plan")

    _tenant = tenant_key(org_id=proj.get("org_id"), user_id=user["id"])
    _tenant_learn_ok = _learning_loops_enabled() and org_model.org_allows_learning(_org)

    # Gather file contexts
    file_context = ""
    file_names: List[str] = []
    file_bodies: List[str] = []
    missing_content: List[str] = []
    fdocs: List[dict] = []
    if inp.file_ids:
        fdocs = await db.files.find(
            {"id": {"$in": inp.file_ids}, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
            {"_id": 0},
        ).to_list(50)
        found_ids = {f.get("id") for f in fdocs}
        for fid in inp.file_ids:
            if fid not in found_ids:
                missing_content.append(f"unknown-id:{fid}")

    # Stale UI selections (deleted/re-uploaded files) → fall back to project spec/RTL.
    if inp.module == "spec2rtl" and not fdocs:
        fdocs = await db.files.find(
            {
                "project_id": inp.project_id,
                "is_deleted": {"$ne": True},
                "$or": [
                    {"kind": "spec"},
                    {"ext": {"$in": ["md", "txt", "pdf", "docx", "markdown", "rst"]}},
                    {"original_filename": {"$regex": r"\.(md|txt|pdf|docx|markdown|rst)$", "$options": "i"}},
                ],
            },
            {"_id": 0},
        ).to_list(10)
        if fdocs:
            missing_content = []
            logger.info(
                "generate: spec2rtl no file_ids selected; falling back to %d project spec file(s)",
                len(fdocs),
            )
    if inp.module in ("testbench", "assertions", "covergroups", "checkers", "spec2rtl", "formal_hints") and not fdocs:
        fdocs = await db.files.find(
            {
                "project_id": inp.project_id,
                "is_deleted": {"$ne": True},
                "$or": [
                    {"ext": {"$in": ["v", "sv", "vhd", "vhdl"]}},
                    {"original_filename": {"$regex": r"\.(v|sv|vhd|vhdl)$", "$options": "i"}},
                ],
            },
            {"_id": 0},
        ).to_list(20)
        if not fdocs and inp.module == "testbench":
            # No RTL in the project: a specification with a port list can still drive a bench.
            fdocs = await db.files.find(
                {
                    "project_id": inp.project_id,
                    "is_deleted": {"$ne": True},
                    "ext": {"$in": ["md", "txt", "pdf", "docx", "markdown", "rst"]},
                },
                {"_id": 0},
            ).to_list(10)
        if fdocs:
            missing_content = []
            logger.info(
                "generate: selected file_ids missing; falling back to %d project RTL/spec file(s)",
                len(fdocs),
            )

    spec_bodies: List[str] = []
    rtl_bodies: List[str] = []
    for f in fdocs:
        file_names.append(f.get("original_filename") or "")
        text = _get_file_text(f)
        if text:
            file_bodies.append(text)
            (spec_bodies if _is_spec_doc(f) else rtl_bodies).append(text)
            _rtl_cap = (
                4000
                if inp.module == "testbench"
                else 8000
                if inp.module in ("assertions", "covergroups", "checkers")
                else 20000
            )
            file_context += (
                f"\n\n--- FILE: {f['original_filename']} (kind={f.get('kind','')}) ---\n"
                f"{text[:_rtl_cap]}\n"
            )
        else:
            missing_content.append(f.get("original_filename") or f.get("id") or "file")

    lang = inp.language or proj.get("language", "systemverilog")
    system_msg = MODULE_PROMPTS[inp.module].format(language=lang)
    if inp.module == "spec2rtl":
        system_msg += "\n\nYou are ChipSutra, an RTL design assistant. Be concise, precise, and technical."
    else:
        system_msg += "\n\nYou are ChipSutra, an EDA verification assistant. Be concise, precise, and technical."
    # RAG injected after DV plan (adaptive top_k for simple DUTs — G10 latency).

    port_block = extract_port_context_from_texts(file_bodies)
    if port_block:
        system_msg += "\n\n--- Parsed RTL interfaces ---\n" + port_block

    tb_meth = normalize_methodology(inp.tb_methodology or "sv", prompt=inp.prompt or "")
    if inp.module == "testbench":
        system_msg += "\n\n" + methodology_prompt_block(tb_meth)
        # Soften MODULE_PROMPTS default when class methodology selected
        if is_class_methodology(tb_meth):
            system_msg += (
                f"\nUser selected methodology={tb_meth} ({TB_METH_LABELS.get(tb_meth, tb_meth)}). "
                "Do not emit a pure SV Fast-random TB unless explicitly asked."
            )

    dut_hint = None
    parsed_modules: List[dict] = []
    if file_bodies:
        for body in file_bodies:
            parsed_modules.extend(extract_modules(body))
        if parsed_modules:
            dut_hint = f"module {parsed_modules[0]['name']}"

    # One intake for RTL and specs: what may this Generate claim? (golden / unproven / refuse)
    tb_claim: Optional[dict] = None
    dut_source = "rtl"
    # Declared here so a testbench driven by a *specification* can populate it
    # (the spec-derived checker needs requirements). Only spec2rtl used to set
    # this, which meant the checker could never activate for a testbench.
    spec_ir: Optional[dict] = None
    tb_spec_text = ""
    # Never let the LLM invent a fake DUT (e.g. ChipSutra / data_in) when no RTL was attached.
    if inp.module == "testbench":
        if not file_bodies:
            if not inp.file_ids and not fdocs:
                raise HTTPException(
                    400,
                    "Select at least one RTL file (.v/.sv) or a specification with a port list before generating a testbench.",
                )
            names = ", ".join(missing_content[:5]) or "selected file(s)"
            raise HTTPException(
                400,
                f"Could not read content for: {names}. "
                "Re-upload the file, then select it and Generate again.",
            )
        tb_claim = admit_tb_source("\n\n".join(file_bodies), prompt=inp.prompt or "")
        if tb_claim.get("action") != "bench":
            if tb_claim.get("reason") == "no_port_list":
                raise HTTPException(
                    400,
                    "No port list found in the selected files. RTL needs a module (...) port list; "
                    "a specification needs lines like `input [7:0] data` or `data: input, 8-bit`.",
                )
            raise HTTPException(400, f"Refused ({tb_claim.get('reason')}): {tb_claim.get('note')}")
        benched = tb_claim.get("module") or {}
        if tb_claim.get("source") == "spec":
            parsed_modules = [benched]
            dut_source = "spec"
            dut_hint = f"module {benched.get('name') or 'dut'}"
            tb_spec_text = "\n\n".join(file_bodies) + "\n" + (inp.prompt or "")
        else:
            if parsed_modules and not (parsed_modules[0].get("ports") or []):
                # Bench the first module that has ports, not a port-less wrapper.
                parsed_modules = [m for m in parsed_modules if m.get("ports")] + [
                    m for m in parsed_modules if not m.get("ports")
                ]
                dut_hint = f"module {parsed_modules[0]['name']}"
            # RTL is the DUT, but an attached spec is still the intent: its
            # requirements drive an RTL-independent checker. Prompt text alone
            # does not, so "write a testbench" never displaces the RTL route.
            if spec_bodies:
                tb_spec_text = "\n\n".join(spec_bodies) + "\n" + (inp.prompt or "")
        # Requirements feed the spec-derived checker below.
        if tb_spec_text.strip():
            try:
                spec_ir = extract_spec_ir(tb_spec_text, prompt=inp.prompt or "")
            except Exception:
                logger.exception("spec IR extraction failed for testbench")
                spec_ir = None

    user_text = (inp.prompt or "").strip()
    if not user_text:
        user_text = default_user_prompt(inp.module, dut_hint=dut_hint, tb_methodology=tb_meth)
    if file_context:
        user_text += "\n\n" + file_context
    if inp.tool_log:
        user_text += "\n\n" + format_lint_feedback(inp.tool_log, prior_code=inp.prior_output)

    dv_cfg = parse_dv_config(inp.dv_config, prompt=inp.prompt or "")
    dv_cfg = merge_with_design(
        dv_cfg,
        parsed_modules,
        rtl_text="\n".join(file_bodies[:3]) if file_bodies else "",
        tb_methodology=tb_meth if inp.module == "testbench" else "sv",
    )
    if parsed_modules:
        attach_knobs(parsed_modules[0], dv_cfg)

    dv_plan = plan_generation(
        module=inp.module,
        prompt=inp.prompt or "",
        tool_log=inp.tool_log or "",
        gen_mode=inp.gen_mode or "auto",
        tb_methodology=tb_meth if inp.module == "testbench" else "sv",
        modules=parsed_modules,
        rtl_text="\n".join(file_bodies[:3]),
        user_config=dv_cfg,
    )

    # Design analysis FIRST — tight context pack (brief + VIP), not a knowledge dump
    design_analysis = None
    if inp.module == "testbench" and parsed_modules:
        design_analysis = analyze_design(
            parsed_modules,
            rtl_text="\n".join(file_bodies[:3]),
            tb_methodology=tb_meth,
            prompt=inp.prompt or "",
            user_config=dv_cfg,
        )
        pack = build_tb_context_pack(design_analysis, max_chars=4000, vip_chars=2000)
        if pack:
            system_msg += "\n\n" + pack
        dv_plan = dict(dv_plan)
        dv_plan["design_analysis"] = analysis_to_learning(design_analysis)
        if design_analysis.get("protocol_variant"):
            dv_plan["protocol_variant"] = design_analysis["protocol_variant"]
        cfg_block = dv_config_prompt_block(dv_cfg)
        if cfg_block:
            system_msg += "\n\n" + cfg_block
        ral_block = ral_prompt_block(
            normalize_csr_list(dv_cfg.get("csr_list") or []),
            methodology=tb_meth,
            enable_ral=bool(dv_cfg.get("enable_ral")),
        )
        if ral_block:
            system_msg += "\n\n" + ral_block

    # Adaptive RAG: protocol-routed, small budget (VIP already in analysis pack)
    _simple_proto = {
        "counter", "parity", "mux", "alu", "shifter", "edge", "cdc",
        "encoder", "gray", "debounce", "pwm", "generic", "switch",
    }
    _proto = (
        (design_analysis or {}).get("protocol")
        or dv_plan.get("protocol_pack")
        or "generic"
    ).lower()
    _variant = ((design_analysis or {}).get("protocol_variant") or "").lower()
    if inp.module == "testbench":
        _rag_k = 1 if _proto in _simple_proto else 2
        _rag_chars = 1800 if _proto in _simple_proto else 2800
        if tb_meth == "uvm":
            _rag_k = max(_rag_k, 2)
            _rag_chars = max(_rag_chars, 2400)
    elif inp.module in ("assertions", "covergroups", "checkers"):
        _rag_k, _rag_chars = 2, 2800
    elif inp.module in ("rtl", "spec2rtl"):
        # Rule 8 (no clock on comb, single driver, (W+1)-bit math, 1'b0/1'b1) is now
        # baked into Modelfile.3b v1.10.0; keep RAG to 1 compact chunk to cut CPU TTFT.
        _rag_k, _rag_chars = 1, 450
        system_msg += (
            "\n\nRTL rules: (W+1)-bit math before overflow/sat; one always_comb/always_ff/assign per output; "
            "1-bit outputs use 1'b0/1'b1."
        )
    else:
        _rag_k, _rag_chars = 3, 3200
    rag_block = augment_generation_context(
        module=inp.module,
        prompt=(inp.prompt or "") + " " + file_context[:800],
        filenames=file_names,
        top_k=_rag_k,
        protocol=_proto,
        protocol_variant=_variant,
        methodology=tb_meth if inp.module == "testbench" else "",
        max_chars=_rag_chars,
    )
    if rag_block:
        system_msg += (
            "\n\n--- Retrieved knowledge (secondary; RTL/analysis override) ---\n"
            + rag_block
        )
    # Exemplar memory: proven benches from this workspace (sim PASS / mutant kills /
    # engineer thumbs-up) + recurring failure categories for this protocol.
    exemplar_used: Optional[dict] = None
    if inp.module == "testbench" and parsed_modules and _tenant_learn_ok:
        try:
            _ex = exemplar_prompt_block(
                protocol=_proto,
                ports=list(parsed_modules[0].get("ports") or []),
                methodology=tb_meth,
                tenant_id=_tenant,
            )
            if _ex.get("text"):
                system_msg += "\n\n" + _ex["text"]
                exemplar_used = {"exemplar": _ex.get("used"), "anti_patterns": _ex.get("anti_patterns")}
        except Exception:
            logger.exception("exemplar memory lookup failed")
    if dv_cfg.get("enable_ral") and inp.module == "testbench":
        ral_rag = augment_generation_context(
            module=inp.module,
            prompt="RAL uvm_reg_block user CSR map",
            filenames=file_names,
            top_k=2,
            protocol="ral",
            protocol_variant="uvm_ral" if tb_meth == "uvm" else "ral",
            methodology=tb_meth,
            max_chars=1600,
        )
        if ral_rag:
            system_msg += "\n\n--- RAL knowledge (user map only) ---\n" + ral_rag
    _scale = (dv_cfg.get("scale") or "block").lower()
    if inp.module == "testbench" and _scale not in ("block", ""):
        scale_rag = augment_generation_context(
            module=inp.module,
            prompt=f"scale {_scale} testbench orchestration topology",
            filenames=file_names,
            top_k=2,
            protocol=_scale,
            protocol_variant=_scale,
            methodology=tb_meth,
            max_chars=1400,
        )
        if scale_rag:
            system_msg += f"\n\n--- Scale knowledge ({_scale}) ---\n" + scale_rag

    spec_analysis = None
    spec2rtl_contract = None
    spec_blob = (inp.prompt or "") + "\n" + file_context[:16000]
    debug_analysis = None
    _spec_kg_learning: dict = {}
    if inp.module == "spec2rtl":
        spec_blob = (inp.prompt or "") + "\n" + file_context[:16000]
        spec_analysis = analyze_spec(spec_blob, prompt=inp.prompt or "")
        spec_ir = extract_spec_ir(spec_blob, prompt=inp.prompt or "")
        try:
            from spec_kg import build_spec_kg, spec_kg_prompt_block, spec_kg_summary

            _spec_kg = build_spec_kg(
                spec_ir,
                spec_blob,
                module_name=(spec_ir.get("module_name") or "dut") if isinstance(spec_ir, dict) else "dut",
            )
            _spec_kg_block = spec_kg_prompt_block(_spec_kg)
            _spec_kg_learning = spec_kg_summary(_spec_kg)
        except Exception:
            logger.exception("spec KG build failed for spec2rtl")
            _spec_kg_block = ""
            _spec_kg_learning = {}
        block = checklist_prompt_block(spec_analysis)
        ir_block = spec_ir_prompt_block(spec_ir)
        if block:
            system_msg += "\n\n" + block
            if not spec_analysis.get("ready"):
                user_text += (
                    "\n\n[ChipSutra] Spec checklist incomplete — generate exploratory RTL with "
                    "documented // assumptions for missing clock/reset/I/O."
                )
        if ir_block:
            system_msg += "\n\n" + ir_block
        if _spec_kg_block:
            system_msg += "\n\n" + _spec_kg_block
        try:
            spec2rtl_contract = contract_from_spec(spec_blob)
        except Exception:
            logger.exception("spec contract failed for spec2rtl")
            spec2rtl_contract = None
        shell_block = shell_prompt_block(spec2rtl_contract) if spec2rtl_contract else ""
        if shell_block:
            system_msg += "\n\n" + shell_block
    if inp.module == "debug" or (inp.tool_log or "").strip():
        debug_analysis = classify_log(inp.tool_log or "", prior_code=inp.prior_output or "")
        dblock = debug_prompt_block(debug_analysis)
        if dblock and (inp.module == "debug" or (inp.tool_log or "").strip()):
            system_msg += "\n\n" + dblock

    protocol_pack = dv_plan.get("protocol_pack") or "generic"
    extra_rules = rules_for_module(
        inp.module,
        has_ports=bool(port_block),
        tb_methodology=inp.tb_methodology or "sv",
        protocol=protocol_pack,
        claim_label=(tb_claim or {}).get("label") or "",
        ports_module=(parsed_modules[0] if parsed_modules else None),
    )
    if extra_rules:
        system_msg += "\n\n" + extra_rules
    cycles = 32
    seed = 1
    m_cyc = re.search(r"\bcycles\s*=\s*(\d+)\b", inp.prompt or "", re.I)
    m_seed = re.search(r"\bseed\s*=\s*(\d+)\b", inp.prompt or "", re.I)
    if m_cyc:
        cycles = int(m_cyc.group(1))
    if m_seed:
        seed = int(m_seed.group(1))

    # Product intent: ALWAYS call the LLM for testbench. Templates are STYLE HINTS only.
    # UVM: DUT-correct smoke skeleton is also the lint fallback when LLM fails hard.
    skeleton_sv = ""
    ref_tb = ""
    hint_tb = ""
    routed_bench = None
    gen_mode_l = (inp.gen_mode or "auto").lower().strip()
    if inp.module == "testbench" and parsed_modules and parsed_modules[0].get("ports"):
        ref_tb = render_randomized_tb(parsed_modules[0], cycles=max(cycles, 48), seed=seed)
        if tb_meth == "sv" and gen_mode_l in ("skeleton", "fast", "template", "smoke"):
            hint_tb = ref_tb
            style = "procedural_smoke"
        elif tb_meth == "sv":
            hint_tb = render_class_sv_tb(parsed_modules[0], cycles=cycles, seed=seed)
            # Bus Pure-SV: procedural smoke has proven AXI/APB handshakes for sim gate.
            _bus_proto = (
                (design_analysis or {}).get("protocol")
                or protocol_pack
                or ""
            ).lower()
            if _bus_proto in ("axi_lite", "axi4_lite", "axi", "apb", "apb3", "apb4"):
                skeleton_sv = ref_tb  # render_randomized_tb — VIP handshake + model_reg
            else:
                routed_bench = route_bench(parsed_modules[0], "sv", seed=seed)
                if routed_bench is not None:
                    hint_tb = routed_bench.tb
                skeleton_sv = hint_tb
            style = "class_sv"
        elif tb_meth == "uvm":
            routed_bench = route_bench(parsed_modules[0], "uvm", seed=seed)
            hint_tb = routed_bench.tb if routed_bench is not None else render_uvm_smoke_tb(parsed_modules[0], cycles=cycles)
            skeleton_sv = hint_tb  # DUT-correct fallback for choose_testbench_output
            style = "uvm"
        elif tb_meth in ("ovm", "vmm"):
            # Honest legacy path: Pure SV layered equivalent (no invented ovm_*/vmm_* VIP).
            hint_tb = render_class_sv_tb(parsed_modules[0], cycles=cycles, seed=seed)
            banner = (
                f"// ChipSutra methodology={tb_meth} (legacy) — "
                f"Pure SV equivalent; no invented {tb_meth.upper()} library APIs.\n"
            )
            skeleton_sv = banner + hint_tb.lstrip()
            style = f"{tb_meth}_sv_equiv"
        else:
            style = tb_meth

        port_names = [
            p.get("name") for p in (parsed_modules[0].get("ports") or []) if p.get("name")
        ]
        golden_hint = tb_golden_hint_from_ports(port_names)
        # Simple DUTs: short outline only (full gold/skeleton in prompt = multi-minute CPU TTFT).
        # Bus protocols: optional full golden few-shot.
        try:
            from generation_rules import inject_protocol_golden, style_ref_for_protocol

            golden_ref = inject_protocol_golden(protocol_pack, methodology=tb_meth)
            ref_compact = style_ref_for_protocol(
                protocol_pack, hint_tb, max_lines=40, methodology=tb_meth
            )
        except Exception:
            golden_ref = ""
            ref_compact = truncate_tb_reference(hint_tb, max_lines=40) if hint_tb else ""
        if golden_ref and tb_meth == "sv":
            ref_compact = (
                "GOLD reference TB for this protocol class (adapt module/port names "
                "to THIS DUT exactly):\n" + golden_ref
            )

        if is_class_methodology(tb_meth):
            shape = (
                (design_analysis or {}).get("recommendation") or {}
            ).get("tb_shape") or "uvm_smoke"
            variant = (design_analysis or {}).get("protocol_variant") or protocol_pack
            prefix = (
                f"Generate a {tb_meth.upper()} testbench via ChipSutra-VLSI LLM. "
                f"First follow DESIGN ANALYSIS above (protocol={protocol_pack}, "
                f"variant={variant}, shape={shape}). "
                f"Golden/port hint: {golden_hint}. "
                f"Methodology: {TB_METH_LABELS.get(tb_meth, tb_meth)}. "
                "MUST include: DUT instance + interface + uvm_config_db set + run_test(); "
                "scoreboard uvm_analysis_imp + write(); TLM only in connect_phase; "
                "phase.raise_objection in test. "
                "Use the first-TB wiring: monitor extends uvm_monitor (NOT uvm_subscriber); "
                "drv.seq_item_port.connect(sqr.seq_item_export); mon.ap.connect(sb.imp); "
                "sequence class with task body() — never uvm_sequence#(T) seq=new(). "
                "Real UVM only — not Pure-SV $urandom smoke.\n"
            )
            if ref_compact and tb_meth == "uvm":
                # Keep skeleton compact — VIP rules already in DESIGN ANALYSIS pack
                prefix += (
                    "DUT-correct UVM STYLE skeleton (adapt golden/predict; keep top structure):\n"
                    f"{ref_compact}\n\n"
                )
            else:
                prefix += "\n"
        elif style == "procedural_smoke":
            prefix = (
                "Generate a procedural Pure SV smoke testbench via LLM (NO UVM). "
                f"Golden/port hint: {golden_hint}. "
                "YOU write the code; use this only as STYLE/port guidance:\n"
                f"{ref_compact}\n\n"
            )
        else:
            prefix = (
                "Generate a LAYERED Pure SystemVerilog testbench via LLM "
                "(NO uvm_*/ovm_*/vmm_*). Required components: interface, generator, "
                "driver, monitor, scoreboard, environment, test, and top "
                "(mailboxes + virtual interface; NOT txn+scoreboard-only). "
                f"Golden/port hint: {golden_hint}.\n"
            )
            if ref_compact:
                prefix += (
                    "Structural STYLE reference (adapt to this DUT; do not paste blindly):\n"
                    f"{ref_compact}\n\n"
                )
        user_text = prefix + "User request:\n" + user_text

    session_id = str(uuid.uuid4())
    gen_id = str(uuid.uuid4())
    route = resolve_model(
        provider=inp.model_provider or "ollama",
        requested_model=inp.model_name or "",
        model_tier=(dv_plan.get("model_tier") or "3b"),
    )
    resolved_provider = route.get("provider") or inp.model_provider
    resolved_model = route.get("model") or inp.model_name
    gen_doc = {
        "id": gen_id,
        "project_id": inp.project_id,
        "user_id": user["id"],
        "module": inp.module,
        "provider": resolved_provider,
        "model": resolved_model,
        "prompt": inp.prompt or "",
        "file_ids": inp.file_ids or [],
        "output": "",
        "status": "streaming",
        "engine": "llm",
        "router": route,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    claim_public = public_claim(tb_claim) if tb_claim else None
    if claim_public:
        gen_doc["claim"] = claim_public
    await db.generations.insert_one(gen_doc)

    async def _llm_stream(*args, **kwargs):
        async with acquire_compute_slot("llm", user_id=user["id"]):
            async for _d in llm_stream_chat(*args, **kwargs):
                yield _d

    async def event_gen():
        _plan_learn = plan_to_learning(dv_plan)
        if design_analysis is not None:
            _plan_learn["design_analysis"] = analysis_to_learning(design_analysis)
        yield _sse({'type': 'meta', 'generation_id': gen_id, 'engine': 'llm', 'tb_methodology': tb_meth if inp.module == 'testbench' else None, 'router': route, 'plan': _plan_learn, 'claim': claim_public})
        if claim_public:
            _cl = claim_public
            _src = "specification port list" if _cl.get("source") == "spec" else "RTL"
            yield _sse({
                "type": "progress",
                "stage": "claim",
                "message": (
                    f"Bench target: {_cl.get('benched_module') or 'dut'} from {_src} · "
                    f"claim={_cl.get('label')}"
                    + (" (first module only)" if _cl.get("first_module_only") else "")
                ),
                "claim": _cl,
            })
        if design_analysis is not None:
            _da = design_analysis
            _rec = _da.get("recommendation") or {}
            yield _sse({
                "type": "progress",
                "stage": "design_analysis",
                "message": (
                    f"Analyzed DUT: protocol={_da.get('protocol')} "
                    f"variant={_da.get('protocol_variant')} "
                    f"timing={_da.get('timing_style')} → "
                    f"{_rec.get('methodology')}/{_rec.get('tb_shape')}"
                ),
                "protocol": _da.get("protocol"),
                "protocol_variant": _da.get("protocol_variant"),
                "timing_style": _da.get("timing_style"),
                "tb_shape": _rec.get("tb_shape"),
                "brief": (_da.get("brief") or "")[:800],
            })
        if spec_analysis is not None:
            _spec_msg = (
                f"Spec checklist: {spec_analysis.get('grade')} "
                f"(score={spec_analysis.get('score')})"
            )
            yield _sse({
                "type": "progress",
                "stage": "spec_checklist",
                "message": _spec_msg,
                "grade": spec_analysis.get("grade"),
                "ready": spec_analysis.get("ready"),
            })
        if debug_analysis is not None and not debug_analysis.get("empty"):
            yield _sse({
                "type": "progress",
                "stage": "debug_classify",
                "message": debug_analysis.get("summary"),
                "top_category": debug_analysis.get("top_category"),
            })
        # Created up front: routing, spec-fill and model-fill write to it long before the
        # final record is assembled. It used to be created at the end, which made every one
        # of those writes an UnboundLocalError.
        learning: dict = {}
        _gen_t0 = time.perf_counter()
        _timings: dict = {}
        accumulated = []
        try:
            raw_chunks: List[str] = []
            ntok = 0
            streamed = 0
            cancelled = False
            skip_llm = False
            raw = ""
            final = ""
            engine_tag = "llm"
            issues: List[str] = []
            if inp.module == "testbench" and skeleton_sv and parsed_modules:
                try:
                    from tb_skeleton import prefer_known_golden_skeleton

                    skip_llm = prefer_known_golden_skeleton(
                        gen_mode=gen_mode_l,
                        tb_methodology=tb_meth,
                        parsed_module=parsed_modules[0],
                        prompt=inp.prompt or "",
                    )
                except Exception:
                    skip_llm = False

            # Syntax-clean routing for any design: prefer Python structure over
            # whole-file LLM (truncation/syntax risk). Fine-tune is gated elsewhere
            # (FINETUNE_MIN_PAIRS); this is the zero-cost path that works today.
            _has_spec_reqs = bool((spec_ir or {}).get("requirements"))
            _tb_route = prefer_deterministic_tb(
                methodology=tb_meth,
                claim_label=(tb_claim or {}).get("label") or "",
                gen_mode=gen_mode_l,
                has_rtl_bodies=bool(file_bodies),
                has_spec_requirements=_has_spec_reqs,
            )
            learning["tb_route"] = _tb_route

            scaffold_fill = False
            spec_fill = False
            if (
                inp.module == "testbench"
                and parsed_modules
                and skeleton_sv
                and not skip_llm
            ):
                if _tb_route == "scaffold_fill":
                    # Structure from emitter; model writes only scoreboard bodies.
                    scaffold_fill = True
                elif _tb_route == "spec_fill":
                    from tb_spec_fill import function_is_opaque

                    # Do not even ask: if the spec withholds the function, a model
                    # will invent one. Measured — a 3B wrote `expected = key ^ salt`
                    # for a spec stating the mixing function is proprietary.
                    if function_is_opaque(
                        list((spec_ir or {}).get("requirements") or []), tb_spec_text or spec_blob or ""
                    ):
                        learning["spec_checker_skipped"] = "function_not_specified"
                        skip_llm = True
                        final = skeleton_sv
                        engine_tag = "skeleton"
                        yield _sse({
                            "type": "progress",
                            "stage": "skeleton",
                            "message": (
                                "Spec withholds the functional mapping (proprietary/unstated) — "
                                "emitting X-check bench instead of an invented model."
                            ),
                        })
                    else:
                        spec_fill = True
                elif _tb_route == "skeleton":
                    skip_llm = True
                    final = skeleton_sv
                    engine_tag = (
                        "skeleton_legacy_equiv"
                        if tb_meth in ("ovm", "vmm")
                        else "skeleton"
                    )
                    yield _sse({
                        "type": "progress",
                        "stage": "skeleton",
                        "message": (
                            f"Deterministic {tb_meth.upper()} path "
                            f"({(tb_claim or {}).get('label') or 'generic'}): "
                            "DUT-correct structure without whole-file LLM "
                            "(syntax-clean for any design)."
                        ),
                    })

            if inp.module == "spec2rtl" and spec_analysis is not None and spec_gate_blocks(spec_analysis):
                skip_llm = True
                final = exploratory_stub_rtl(spec_analysis, prompt=inp.prompt or "")
                engine_tag = "spec_gate"

            async def _disconnected() -> bool:
                """Single source of truth for 'did the client leave?'.

                In durable mode the producer is detached from the request, so a
                disconnect must never cancel it. Every check in this handler goes
                through here; a bare request.is_disconnected() would silently
                re-introduce the bug this feature exists to fix.
                """
                if _durable:
                    return False
                return await request.is_disconnected()

            # Passed as cancel_check into the LLM stream. Same policy: a durable
            # job keeps generating after the client leaves.
            _client_gone = _disconnected

            if skip_llm:
                if engine_tag == "spec_gate":
                    yield _sse({
                        "type": "progress",
                        "stage": "spec_gate",
                        "message": (
                            "Spec incomplete (clock/reset/I/O) — emitting exploratory stub. "
                            "Set CHIPSUTRA_SPEC_GATE=0 to force LLM."
                        ),
                        "grade": (spec_analysis or {}).get("grade"),
                    })
                elif engine_tag in ("skeleton", "skeleton_legacy_equiv") and final:
                    # prefer_deterministic_tb / opaque-spec already filled final + progress.
                    pass
                elif routed_bench is not None and skeleton_sv == routed_bench.tb:
                    yield _sse({
                        "type": "progress",
                        "stage": "skeleton",
                        "message": (
                            f"{routed_bench.message()} (skipped LLM). "
                            "Set gen_mode=llm to force chipsutra-vlsi."
                        ),
                    })
                    final = skeleton_sv
                    engine_tag = "skeleton"
                else:
                    yield _sse({
                        "type": "progress",
                        "stage": "skeleton",
                        "message": (
                            "DUT-matched golden skeleton (skipped LLM — faster and lint-clean). "
                            "Set gen_mode=llm to force chipsutra-vlsi."
                        ),
                    })
                    final = skeleton_sv
                    engine_tag = "skeleton"
            elif spec_fill and parsed_modules:
                # Checker from the requirements, not the RTL. Independence is
                # the whole point: no DUT source is shown to the model.
                from tb_spec_fill import (
                    build_spec_fill_prompt,
                    get_cached_spec_fill,
                    parse_spec_fill,
                    put_cached_spec_fill,
                    spec_checker_claim,
                    spec_fill_cache_key,
                )
                from tb_model_fill import ScoreboardFillError

                _mod0 = parsed_modules[0]
                _reqs = list((spec_ir or {}).get("requirements") or [])
                _sf_t0 = time.perf_counter()
                _sf_ttft_ms = None
                _sf_tokens = 0
                _sf_key = spec_fill_cache_key(_mod0, _reqs, protocol=protocol_pack)
                _sf_cached = get_cached_spec_fill(_sf_key)
                fill_chunks: List[str] = []
                if _sf_cached is not None:
                    _timings["spec_fill_cache_hit"] = True
                    yield _sse({
                        "type": "progress",
                        "stage": "llm",
                        "message": "Spec mode: reused cached spec-derived checker (0 LLM tokens).",
                        "model": resolved_model,
                    })
                else:
                    _timings["spec_fill_cache_hit"] = False
                    yield _sse({
                        "type": "progress",
                        "stage": "llm",
                        "message": (
                            f"Spec mode: {len(_reqs)} requirement(s) found — asking "
                            f"{resolved_model} for a spec-derived checker (no RTL shown)"
                        ),
                        "model": resolved_model,
                    })
                    try:
                        async for delta in _llm_stream(
                            provider=resolved_provider,
                            model=resolved_model,
                            system=(
                                "You are a VLSI verification engineer. Implement the checker "
                                "from the REQUIREMENTS only. Output only the two functions."
                            ),
                            user_text=build_spec_fill_prompt(
                                module=_mod0, requirements=_reqs, protocol=protocol_pack
                            ),
                            session_id=session_id,
                            num_predict=420,
                            module="testbench",
                            cancel_check=_client_gone,
                        ):
                            if await _disconnected():
                                break
                            if _sf_ttft_ms is None:
                                _sf_ttft_ms = round((time.perf_counter() - _sf_t0) * 1000)
                            _sf_tokens += 1
                            fill_chunks.append(delta)
                            yield _sse({"type": "delta", "content": delta})
                    except Exception as fill_err:
                        logger.warning("spec fill failed: %s", fill_err)
                        fill_chunks = []
                _timings["spec_fill_ms"] = round((time.perf_counter() - _sf_t0) * 1000)
                _timings["spec_fill_tokens"] = _sf_tokens
                if _sf_ttft_ms is not None:
                    _timings["spec_fill_ttft_ms"] = _sf_ttft_ms

                _out_name = next(
                    (
                        p.get("name")
                        for p in _mod0.get("ports") or []
                        if (p.get("direction") or "").lower() in ("output", "inout")
                    ),
                    "y",
                )
                try:
                    parsed_spec = _sf_cached if _sf_cached is not None else parse_spec_fill(
                        "".join(fill_chunks), out_name=str(_out_name), requirements=_reqs,
                        spec_text=tb_spec_text or spec_blob,
                    )
                    if _sf_cached is None:
                        put_cached_spec_fill(_sf_key, parsed_spec)
                    final = render_class_sv_tb(
                        _mod0, cycles=cycles, seed=seed,
                        scoreboard_fill={
                            "predict_fn": parsed_spec["predict_fn"],
                            "check_fn": parsed_spec["check_fn"],
                        },
                    )
                    engine_tag = "llm_spec_fill"
                    _claim = spec_checker_claim(parsed_spec)
                    learning["checker_source"] = _claim["checker_source"]
                    learning["spec_checker"] = {
                        "requirements_total": parsed_spec.get("requirements_total"),
                        "mapped": parsed_spec.get("requirements_mapped"),
                        "unmapped": parsed_spec.get("requirements_unmapped"),
                        "coverage_ratio": parsed_spec.get("coverage_ratio"),
                    }
                    if claim_public is not None:
                        # Provenance only: the label stays with the intake claim.
                        # Generate runs no mutant check, so a spec checker cannot
                        # earn "promoted" here.
                        learning["claim"] = dict(claim_public)
                        learning["claim"]["checker_source"] = _claim["checker_source"]
                    yield _sse({
                        "type": "progress",
                        "stage": "llm",
                        "message": (
                            f"Spec checker accepted — covers "
                            f"{len(parsed_spec.get('requirements_mapped') or [])}/"
                            f"{parsed_spec.get('requirements_total') or 0} requirements "
                            f"(checker source: {_claim['checker_source']}; run Auto-Verify "
                            "to promote it with a mutant kill)"
                        ),
                    })
                except ScoreboardFillError as rej:
                    final = skeleton_sv
                    engine_tag = "skeleton_fallback"
                    learning["checker_source"] = "x_check_only"
                    learning["fill_rejected"] = rej.public[:200]
                    yield _sse({
                        "type": "progress",
                        "stage": "skeleton",
                        "message": f"Spec checker rejected ({rej.public}); using X-check skeleton.",
                    })
                raw = final
            elif scaffold_fill and parsed_modules:
                # Structure from the emitter, checking logic from the model.
                # This is the only place a small local model reliably finishes
                # inside its context window.
                from tb_model_fill import (
                    ScoreboardFillError,
                    build_fill_prompt,
                    scoreboard_from_reply,
                )

                _mod0 = parsed_modules[0]
                _rtl0 = "\n\n".join(file_bodies)[:4000]
                yield _sse({
                    "type": "progress",
                    "stage": "llm",
                    "message": (
                        f"Scaffold mode: emitting structure, asking {resolved_model} "
                        "for the scoreboard only"
                    ),
                    "model": resolved_model,
                })
                fill_prompt = build_fill_prompt(
                    module=_mod0, rtl=_rtl0, protocol=protocol_pack
                )
                fill_chunks: List[str] = []
                try:
                    async for delta in _llm_stream(
                        provider=resolved_provider,
                        model=resolved_model,
                        system=(
                            "You are a VLSI verification engineer. Output only the two "
                            "SystemVerilog functions requested, nothing else."
                        ),
                        user_text=fill_prompt,
                        session_id=session_id,
                        num_predict=320,
                        module="testbench",
                        cancel_check=_client_gone,
                    ):
                        if await _disconnected():
                            break
                        fill_chunks.append(delta)
                        yield _sse({"type": "delta", "content": delta})
                except Exception as fill_err:
                    logger.warning("scoreboard fill failed: %s", fill_err)
                    fill_chunks = []

                fill_reply = "".join(fill_chunks)
                out_name = next(
                    (
                        p.get("name")
                        for p in _mod0.get("ports") or []
                        if (p.get("direction") or "").lower() in ("output", "inout")
                    ),
                    "y",
                )
                try:
                    _fill = scoreboard_from_reply(fill_reply, out_name=str(out_name))
                    final = render_class_sv_tb(
                        _mod0, cycles=cycles, seed=seed, scoreboard_fill=_fill
                    )
                    engine_tag = "llm_scaffold_fill"
                    learning["checker_source"] = "model_from_rtl"
                    yield _sse({
                        "type": "progress",
                        "stage": "llm",
                        "message": (
                            "Model scoreboard accepted — checker derived from the DUT "
                            "implementation (catches bugs, not spec deviations)"
                        ),
                    })
                except ScoreboardFillError as rej:
                    final = skeleton_sv
                    engine_tag = "skeleton_fallback"
                    learning["checker_source"] = "x_check_only"
                    learning["fill_rejected"] = rej.public[:200]
                    yield _sse({
                        "type": "progress",
                        "stage": "skeleton",
                        "message": (
                            f"Model scoreboard rejected ({rej.public}); using X-check skeleton."
                        ),
                    })
                raw = final
            elif (
                inp.module == "spec2rtl"
                and spec2rtl_contract is not None
                and (inp.gen_mode or "auto").lower() != "llm"
                and (rtl_tpl := match_block_rtl_template(spec2rtl_contract)) is not None
            ):
                final = rtl_tpl["rtl"]
                raw = final
                engine_tag = "template"
                learning["rtl_template"] = rtl_tpl["template"]
                yield _sse({"type": "replace", "content": final, "engine": "template"})
                yield _sse({
                    "type": "progress",
                    "stage": "rtl_template",
                    "message": (
                        f"Matched verified block RTL template `{rtl_tpl['template']}` "
                        "(0 LLM tokens — running Verilator gates). Set gen_mode=llm to force chipsutra-vlsi."
                    ),
                    "template": rtl_tpl["template"],
                })
            else:
                yield _sse({
                    "type": "progress",
                    "stage": "llm",
                    "message": (
                        f"Calling {resolved_model}… "
                        "(unknown/generic DUT: LLM + skeleton floor; time-boxed)"
                    ),
                    "model": resolved_model,
                })
                try:
                    _llm_t0 = time.perf_counter()
                    _llm_ttft_ms = None
                    async for delta in _llm_stream(
                        provider=resolved_provider,
                        model=resolved_model,
                        system=system_msg,
                        user_text=user_text,
                        session_id=session_id,
                        num_predict=num_predict_for_module(
                            inp.module,
                            tb_methodology=tb_meth,
                            protocol=(dv_plan.get("protocol_pack") or "generic"),
                        ),
                        module=inp.module,
                        cancel_check=_client_gone,
                    ):
                        if await _disconnected():
                            cancelled = True
                            break
                        if _llm_ttft_ms is None:
                            _llm_ttft_ms = round((time.perf_counter() - _llm_t0) * 1000)
                        raw_chunks.append(delta)
                        ntok += 1
                        accumulated.append(delta)
                        yield _sse({"type": "delta", "content": delta})
                        streamed += 1
                        if ntok == 1 or ntok % 24 == 0:
                            yield _sse({
                                "type": "progress",
                                "stage": "llm",
                                "message": f"Generating… ({ntok} chunks)",
                                "chunks": ntok,
                            })
                except Exception as llm_err:
                    if inp.module == "testbench" and skeleton_sv:
                        logger.warning("LLM generate failed; using skeleton: %s", llm_err)
                        yield _sse({
                            "type": "progress",
                            "stage": "skeleton",
                            "message": f"LLM timed out or failed ({type(llm_err).__name__}); using DUT skeleton.",
                        })
                        final = skeleton_sv
                        engine_tag = "skeleton_fallback"
                        issues = ["llm_timeout_or_error"]
                    else:
                        raise
                else:
                    _timings["llm_ms"] = round((time.perf_counter() - _llm_t0) * 1000)
                    _timings["llm_tokens"] = ntok
                    if _llm_ttft_ms is not None:
                        _timings["llm_ttft_ms"] = _llm_ttft_ms
                    if cancelled or await _disconnected():
                        await db.generations.update_one(
                            {"id": gen_id},
                            {"$set": {"status": "cancelled", "error": "client_disconnected"}},
                        )
                        yield _sse({'type': 'error', 'error': 'client_disconnected'})
                        return
                    raw = "".join(raw_chunks)
                    final = raw
                    engine_tag = "llm"
            if (
                inp.module == "testbench"
                and routed_bench is not None
                and engine_tag == "skeleton"
                and final == routed_bench.tb
            ):
                engine_tag = ASSEMBLED_ENGINE
                learning["assembled_bench"] = routed_bench.summary()
                learning["checker_source"] = routed_bench.plan.model.checker_source
            sva_learning: Optional[dict] = None
            checker_learning: Optional[dict] = None
            fcov_learning: Optional[dict] = None
            fpga_learning: Optional[dict] = None
            soft_gate: Optional[dict] = None
            dut_outs: List[str] = []
            if parsed_modules:
                for p in parsed_modules[0].get("ports") or []:
                    d = (p.get("direction") or "").lower()
                    n = p.get("name")
                    if n and d in ("output", "out", "inout"):
                        dut_outs.append(n)
            if inp.module == "testbench" and engine_tag not in (
                "skeleton",
                "skeleton_fallback",
                "skeleton_legacy_equiv",
                ASSEMBLED_ENGINE,
            ):
                ports = [
                    p.get("name")
                    for p in (parsed_modules[0].get("ports") or [])
                    if p.get("name")
                ] if parsed_modules else []
                port_specs = list((parsed_modules[0].get("ports") or [])) if parsed_modules else []
                protocol_name = (dv_plan.get("protocol_pack") or protocol_pack or "generic")
                yield _sse({
                    "type": "progress",
                    "stage": "lint",
                    "message": f"Quality-gating {tb_meth.upper()} LLM TB (lint/repair — no template replace)…",
                })
                # LLM-first; UVM may fall back to DUT-correct smoke skeleton if lint fails hard.
                final, engine_tag, issues = choose_testbench_output(
                    raw,
                    skeleton=skeleton_sv,
                    dut_name=(parsed_modules[0].get("name") if parsed_modules else None),
                    required_ports=ports if tb_meth == "sv" else None,
                    dut_outputs=dut_outs or None,
                    force_uvm=(tb_meth == "uvm"),
                    protocol=protocol_name,
                    port_specs=port_specs or None,
                )
                final = extract_sv(final) or final
                # Second-pass LLM repair when class-SV still below premium bar
                try:
                    from tb_class_lint import score_class_sv_competitive
                    from tb_llm_repair import should_llm_repair, llm_repair_class_sv
                except Exception:
                    score_class_sv_competitive = None  # type: ignore
                    should_llm_repair = None  # type: ignore
                    llm_repair_class_sv = None  # type: ignore
                if (
                    engine_tag not in ("skeleton", "skeleton_fallback", "skeleton_legacy_equiv")
                    and score_class_sv_competitive
                    and should_llm_repair
                    and llm_repair_class_sv
                    and re.search(r"\bclass\b", final or "")
                    and not re.search(r"\b(uvm_|ovm_|vmm_)", final or "", re.I)
                ):
                    comp0 = score_class_sv_competitive(
                        final,
                        required_ports=ports if tb_meth == "sv" else None,
                        dut_outputs=dut_outs or None,
                        protocol=protocol_name,
                        port_specs=port_specs or None,
                    )
                    if should_llm_repair(
                        issues=issues or comp0.get("issues") or [],
                        competitive_score=comp0.get("score"),
                        premium_bar=bool(comp0.get("premium_bar")),
                    ):
                        yield _sse({
                            "type": "progress",
                            "stage": "repair",
                            "message": f"LLM self-repair via {resolved_model} (score={comp0.get('score')})…",
                        })
                        dut_hint = ""
                        if parsed_modules:
                            dut_hint = str(parsed_modules[0].get("name") or "")
                            if ports:
                                dut_hint += " ports=" + ",".join(ports[:16])
                        repaired_raw, ok_stream = await llm_repair_class_sv(
                            provider=resolved_provider,
                            model=resolved_model,
                            broken_sv=final,
                            issues=issues or comp0.get("issues") or [],
                            dut_hint=dut_hint,
                            session_id=session_id,
                            cancel_check=_client_gone,
                        )
                        if ok_stream and repaired_raw:
                            final2, _, issues2 = choose_testbench_output(
                                repaired_raw,
                                skeleton=skeleton_sv,
                                dut_name=(parsed_modules[0].get("name") if parsed_modules else None),
                                required_ports=ports if tb_meth == "sv" else None,
                                dut_outputs=dut_outs or None,
                                force_uvm=(tb_meth == "uvm"),
                                protocol=protocol_name,
                                port_specs=port_specs or None,
                            )
                            final2 = extract_sv(final2) or final2
                            comp1 = score_class_sv_competitive(
                                final2,
                                required_ports=ports if tb_meth == "sv" else None,
                                dut_outputs=dut_outs or None,
                                protocol=protocol_name,
                                port_specs=port_specs or None,
                            )
                            if (comp1.get("score") or 0) >= (comp0.get("score") or 0):
                                final, engine_tag, issues = final2, "llm_repaired", issues2
                                logger.info(
                                    "LLM repair kept score %s -> %s",
                                    comp0.get("score"),
                                    comp1.get("score"),
                                )
                if engine_tag not in ("llm", "llm_repaired", "skeleton", "skeleton_fallback"):
                    engine_tag = "llm"
                if issues:
                    logger.info("TB lint issues=%s engine=%s (kept LLM output)", issues, engine_tag)
            elif inp.module in ("assertions", "formal_hints"):
                # SVA quality gate (mirror TB lint/repair path, lighter)
                try:
                    from sva_lint import lint_sva, repair_sva, score_sva
                    from tb_lint import extract_sv as _extract_sv

                    ports = [
                        p.get("name")
                        for p in (parsed_modules[0].get("ports") or [])
                        if p.get("name")
                    ] if parsed_modules else []
                    final = _extract_sv(final) or final
                    ok_s, iss_s = lint_sva(final, required_ports=ports or None)
                    if not ok_s or iss_s:
                        clk = "clk"
                        rst = "rst_n"
                        for n in ports or []:
                            nl = n.lower()
                            if nl in ("clk", "aclk", "pclk", "hclk"):
                                clk = n
                            if nl in ("rst_n", "aresetn", "presetn", "hresetn"):
                                rst = n
                        final = repair_sva(
                            final, clk=clk, rst_n=rst, required_ports=ports or None
                        )
                        ok_s, iss_s = lint_sva(final, required_ports=ports or None)
                        engine_tag = "llm_repaired"
                    if not rtl_has_sva(final):
                        rtl_blob = "\n\n".join(file_bodies)
                        pack = build_auto_formal(
                            rtl_text=rtl_blob,
                            spec_text=inp.prompt or "",
                            prompt=inp.prompt or "",
                            dut=(parsed_modules[0].get("name") if parsed_modules else "") or "dut",
                        )
                        if pack.get("has_clocked_props") and pack.get("sva"):
                            final = pack["sva"]
                            engine_tag = "auto_formal"
                            sva_learning = {
                                "ok": True,
                                "engine": "auto_formal",
                                "property_count": len(pack.get("properties") or []),
                            }
                    if engine_tag != "auto_formal":
                        sva_learning = score_sva(final, required_ports=ports or None)
                    sva_learning["rules"] = _rule_findings(final, "sva")
                except Exception:
                    logger.exception("SVA lint failed; keeping raw LLM output")
                    engine_tag = "llm"
            elif inp.module == "covergroups":
                try:
                    from fcov_lint import lint_fcov, repair_fcov, score_fcov
                    from tb_lint import extract_sv as _extract_sv

                    ports = [
                        p.get("name")
                        for p in (parsed_modules[0].get("ports") or [])
                        if p.get("name")
                    ] if parsed_modules else []
                    final = _extract_sv(final) or final
                    ok_f, iss_f = lint_fcov(final, required_ports=ports or None)
                    if not ok_f or iss_f:
                        final = repair_fcov(final)
                        ok_f, iss_f = lint_fcov(final, required_ports=ports or None)
                        engine_tag = "llm_repaired"
                    fcov_learning = score_fcov(final, required_ports=ports or None)
                    fcov_learning["rules"] = _rule_findings(final, "fcov")
                except Exception:
                    logger.exception("FCOV lint failed; keeping raw LLM output")
                    engine_tag = "llm"
            elif inp.module == "checkers":
                try:
                    from checker_lint import lint_checker, repair_checker, score_checker
                    from tb_lint import extract_sv as _extract_sv

                    ports = [
                        p.get("name")
                        for p in (parsed_modules[0].get("ports") or [])
                        if p.get("name")
                    ] if parsed_modules else []
                    final = _extract_sv(final) or final
                    ok_c, iss_c = lint_checker(final, required_ports=ports or None)
                    if not ok_c or iss_c:
                        final = repair_checker(final)
                        ok_c, iss_c = lint_checker(final, required_ports=ports or None)
                        engine_tag = "llm_repaired"
                    checker_learning = score_checker(final, required_ports=ports or None)
                except Exception:
                    logger.exception("Checker lint failed; keeping raw LLM output")
                    engine_tag = "llm"
            elif inp.module == "spec2rtl":
                # Gate (G12): incomplete specs emit exploratory stub when CHIPSUTRA_SPEC_GATE is on.
                has_mod = bool(re.search(r"\bmodule\b", final or "", re.I))
                gated = engine_tag == "spec_gate"
                soft_gate = {
                    "module": "spec2rtl",
                    "ok": bool(has_mod and (spec_analysis is None or spec_analysis.get("ready"))),
                    "has_module": has_mod,
                    "spec_ready": (spec_analysis or {}).get("ready"),
                    "grade": (spec_analysis or {}).get("grade"),
                    "gated": gated,
                }
                engine_tag = engine_tag if (gated or engine_tag == "template") else "llm"
                if gated:
                    learning["spec2rtl"] = {"label": "exploratory", "reason": "spec_gate", "is_signoff": False}
                elif has_mod:
                    async def _rtl_repair(prompt_txt: str) -> str:
                        chunks: List[str] = []
                        async for d in _llm_stream(
                            provider=resolved_provider,
                            model=resolved_model,
                            system=system_msg,
                            user_text=prompt_txt,
                            session_id=session_id,
                            num_predict=num_predict_for_module("spec2rtl"),
                            module="spec2rtl",
                            cancel_check=_client_gone,
                        ):
                            chunks.append(d)
                        return "".join(chunks)

                    yield _sse({"type": "progress", "stage": "rtl_gates", "message": "Checking generated RTL: interface vs spec, Verilator lint, synthesis…"})
                    refined = None
                    try:
                        async for ev in refine_rtl(
                            final,
                            spec=spec2rtl_contract,
                            complete=_rtl_repair,
                            max_rounds=spec2rtl_repair_rounds(),
                            cancelled=_disconnected,
                        ):
                            if ev["type"] == "round":
                                failing = [g["id"] for g in (ev.get("result") or {}).get("gates") or [] if g["blocking"] and g["status"] == "fail"]
                                yield _sse({
                                    "type": "progress",
                                    "stage": "rtl_gates",
                                    "message": (
                                        f"RTL attempt {ev['round'] + 1}: {ev['label']}"
                                        + (f" (failing: {', '.join(failing)})" if failing else "")
                                        + (" — kept the previous attempt" if ev.get("kept_previous") else "")
                                        + (" — header restored from the spec" if ev.get("header_restored") else "")
                                    ),
                                })
                            elif ev["type"] == "error":
                                yield _sse({"type": "progress", "stage": "rtl_gates", "message": f"RTL repair stopped ({ev['error']}); keeping the best attempt."})
                            elif ev["type"] == "result":
                                refined = ev
                    except Exception:
                        logger.exception("spec2rtl gates failed; keeping raw RTL")
                    if refined is not None:
                        if refined["rounds"] and refined["rtl"] != final:
                            engine_tag = "llm_repaired"
                        final = refined["rtl"]
                        learning["spec2rtl"] = rtl_summary(
                            refined["result"], rounds=refined["rounds"], header_restored=refined["header_restored"]
                        )
                        soft_gate["ok"] = learning["spec2rtl"]["label"] == "draft"
                        soft_gate["rtl_label"] = learning["spec2rtl"]["label"]
                try:
                    from fpga_lint import lint_fpga, score_fpga
                    from tb_lint import extract_sv as _extract_sv

                    body = _extract_sv(final) or final
                    ok_f, iss_f = lint_fpga(body)
                    fpga_learning = score_fpga(body)
                    fpga_learning["ok"] = ok_f
                    fpga_learning["issues"] = iss_f
                    fpga_learning["rules"] = _rule_findings(body, "rtl")
                except Exception:
                    logger.exception("FPGA lint failed; keeping RTL")
            elif inp.module == "debug":
                soft_gate = {
                    "module": "debug",
                    "ok": bool(
                        debug_analysis
                        and not debug_analysis.get("empty")
                        and debug_analysis.get("top_category")
                    ),
                    "top_category": (debug_analysis or {}).get("top_category"),
                    "summary": (debug_analysis or {}).get("summary"),
                }
                engine_tag = "llm"
            elif inp.module != "testbench":
                engine_tag = "llm"
            stamp_engine = (
                engine_tag
                if engine_tag in ("skeleton", "skeleton_fallback", "llm_repaired", ASSEMBLED_ENGINE)
                else "llm"
            )
            final = stamp_tb_header(
                final,
                engine=stamp_engine,
                model=resolved_model or "llm",
                protocol=f"{protocol_pack}/{tb_meth}" if inp.module == "testbench" else protocol_pack,
            )
            accumulated = [final]
            yield _sse({
                "type": "replace",
                "content": final,
                "engine": stamp_engine,
            })
            full = "".join(accumulated)
            done_engine = stamp_engine
            if inp.module == "testbench" and not full.startswith("// ChipSutra engine="):
                full = stamp_tb_header(
                    full,
                    engine=stamp_engine,
                    model=resolved_model or "llm",
                    protocol=f"{protocol_pack}/{tb_meth}",
                )
                accumulated = [full]
            learning.update({
                "engine": stamp_engine,
                **plan_to_learning(dv_plan),
                "router_reason": route.get("reason"),
                "resolved_model": resolved_model,
            })
            if claim_public:
                # Keep a claim the spec-fill path already refined; otherwise start from the admitted one.
                learning.setdefault("claim", dict(claim_public))
                learning["dut_source"] = dut_source
            if sva_learning is not None:
                learning["sva"] = sva_learning
                learning["lint_ok"] = sva_learning.get("ok")
                learning["lint_issues"] = sva_learning.get("issues")
                learning["premium_bar"] = sva_learning.get("premium_bar")
            if checker_learning is not None:
                learning["checker"] = checker_learning
                learning["lint_ok"] = checker_learning.get("ok")
                learning["lint_issues"] = checker_learning.get("issues")
                learning["premium_bar"] = checker_learning.get("premium_bar")
            if fcov_learning is not None:
                learning["fcov"] = fcov_learning
                learning["lint_ok"] = fcov_learning.get("ok")
                learning["lint_issues"] = fcov_learning.get("issues")
                learning["premium_bar"] = fcov_learning.get("premium_bar")
            if fpga_learning is not None:
                learning["fpga"] = fpga_learning
            if soft_gate is not None:
                learning["soft_gate"] = soft_gate
            if spec_analysis is not None:
                learning["spec_checklist"] = {
                    "ready": spec_analysis.get("ready"),
                    "grade": spec_analysis.get("grade"),
                    "score": spec_analysis.get("score"),
                    "gaps": (spec_analysis.get("gaps") or [])[:6],
                }
            if spec_ir is not None:
                learning["spec_ir"] = {
                    "port_count": spec_ir.get("port_count"),
                    "requirement_count": spec_ir.get("requirement_count"),
                    "clocks": spec_ir.get("clocks"),
                    "resets": spec_ir.get("resets"),
                }
            if _spec_kg_learning:
                learning["spec_kg"] = _spec_kg_learning
            if inp.module == "testbench":
                _contract = _tb_contract(
                    spec_text=tb_spec_text,
                    rtl_text="\n\n".join(rtl_bodies) if dut_source == "rtl" else "",
                    top=(parsed_modules[0].get("name") if parsed_modules else "") or "",
                )
                if _contract is not None:
                    learning["contract"] = _contract
            if debug_analysis is not None and not debug_analysis.get("empty"):
                learning["debug_classify"] = {
                    "top_category": debug_analysis.get("top_category"),
                    "summary": debug_analysis.get("summary"),
                    "findings": (debug_analysis.get("findings") or [])[:5],
                }
            if inp.module == "testbench":
                ports = []
                dut_name = None
                dut_outs = []
                port_specs = []
                if parsed_modules:
                    dut_name = parsed_modules[0].get("name")
                    ports = [p.get("name") for p in (parsed_modules[0].get("ports") or []) if p.get("name")]
                    port_specs = list(parsed_modules[0].get("ports") or [])
                    for p in parsed_modules[0].get("ports") or []:
                        d = (p.get("direction") or "").lower()
                        n = p.get("name")
                        if n and d in ("output", "out", "inout"):
                            dut_outs.append(n)
                protocol_name = (dv_plan.get("protocol_pack") or protocol_pack or "generic")
                body_sv = extract_sv(full) or full
                is_class_sv = bool(
                    re.search(r"\bclass\b", body_sv)
                    and not re.search(r"\b(uvm_|ovm_|vmm_)", body_sv, re.I)
                )
                if is_class_sv:
                    from tb_class_lint import lint_class_sv_tb, score_class_sv_competitive

                    lint_ok, lint_issues = lint_class_sv_tb(
                        body_sv,
                        dut_name=dut_name,
                        required_ports=ports or None,
                        dut_outputs=dut_outs or None,
                        protocol=protocol_name,
                        port_specs=port_specs or None,
                    )
                    competitive = score_class_sv_competitive(
                        body_sv,
                        required_ports=ports or None,
                        dut_outputs=dut_outs or None,
                        protocol=protocol_name,
                        port_specs=port_specs or None,
                    )
                    auto = auto_score_testbench(full, stamp_engine, lint_ok, lint_issues)
                    learning.update(
                        {
                            "lint_ok": lint_ok,
                            "lint_issues": lint_issues,
                            **auto,
                            "final_score": auto["auto_score"],
                            "competitive": competitive,
                            "premium_bar": competitive.get("premium_bar"),
                        }
                    )
                else:
                    lint_ok, lint_issues = lint_testbench(
                        body_sv,
                        dut_name=dut_name,
                        required_ports=ports or None,
                        dut_outputs=dut_outs or None,
                    )
                    if re.search(r"\b(uvm_|ovm_|vmm_)", body_sv, re.I):
                        try:
                            from tb_uvm_lint import lint_uvm_tb

                            _uok, uiss = lint_uvm_tb(body_sv)
                            lint_issues = list(dict.fromkeys((lint_issues or []) + uiss))
                            lint_ok = lint_ok and _uok
                        except Exception:
                            pass
                    auto = auto_score_testbench(full, stamp_engine, lint_ok, lint_issues)
                    learning.update(
                        {
                            "lint_ok": lint_ok,
                            "lint_issues": lint_issues,
                            **auto,
                            "final_score": auto["auto_score"],
                        }
                    )
                learning["rules"] = _rule_findings(body_sv, "tb")
                # Verilator when available (auto) or when CHIPSUTRA_VERIFY_TB=true — never template-replace.
                _verify_env = os.environ.get("CHIPSUTRA_VERIFY_TB", "auto").lower()
                _do_verify = _verify_env in ("1", "true", "yes") or (
                    _verify_env in ("auto", "") and bool(verilator_bin())
                )
                # Deterministic benches skip the LLM-output branch that first imports this,
                # and the compiler-repair and closed-loop stages below read it on every path.
                try:
                    from tb_llm_repair import llm_repair_class_sv
                except Exception:
                    llm_repair_class_sv = None  # type: ignore
                if _do_verify and tb_meth == "sv":
                    yield _sse({'type': 'progress', 'stage': 'verify', 'message': 'Verilator lint (auto when installed)…'})
                    rtl_sources = []
                    if dut_source == "spec" and parsed_modules:
                        # No RTL: elaborate the bench against a port stub (compile proof only).
                        _stub_name = f"{parsed_modules[0].get('name') or 'dut'}_stub.sv"
                        rtl_sources.append((_stub_name, dut_stub_sv(parsed_modules[0])))
                        if claim_public is not None:
                            learning.setdefault("claim", dict(claim_public))["dut_stub_sv"] = rtl_sources[0][1]
                    else:
                        for i, body in enumerate(file_bodies[:6]):
                            fn = (file_names[i] if i < len(file_names) else f"dut_{i}.sv") or f"dut_{i}.sv"
                            rtl_sources.append((fn, body))
                    _ver_t0 = time.perf_counter()
                    vres = verify_testbench(
                        rtl_sources,
                        extract_sv(full) or full,
                        tb_name=f"{(dut_name or 'dut')}_tb.sv",
                        mode="lint",
                    )
                    _timings["verify_ms"] = round((time.perf_counter() - _ver_t0) * 1000)
                    learning.update(verify_status_for_learning(vres))
                    if vres.get("skipped"):
                        yield _sse({'type': 'progress', 'stage': 'verify', 'message': verify_skip_message(vres)})
                    elif vres.get("ok"):
                        yield _sse({'type': 'progress', 'stage': 'verify', 'message': 'Verilator lint OK'})
                    else:
                        verr = ", ".join((vres.get("errors") or ["failed"])[:3])
                        yield _sse({'type': 'progress', 'stage': 'verify', 'message': f'Verilator issues (LLM output kept): {verr}'})
                        _compile_fixed = False
                        # 1) Mechanical re-pass, then RE-VERIFY the fixed output
                        if is_class_sv:
                            try:
                                from tb_class_lint import repair_class_sv_tb, lint_class_sv_tb as _lcs

                                fixed = repair_class_sv_tb(
                                    extract_sv(full) or full,
                                    required_ports=ports or None,
                                    dut_outputs=dut_outs or None,
                                    port_specs=port_specs or None,
                                    dut_name=dut_name,
                                )
                                _okf, _issf = _lcs(
                                    fixed,
                                    dut_name=dut_name,
                                    required_ports=ports or None,
                                    dut_outputs=dut_outs or None,
                                    protocol=protocol_name,
                                    port_specs=port_specs or None,
                                )
                                vres_fix = verify_testbench(
                                    rtl_sources, fixed,
                                    tb_name=f"{(dut_name or 'dut')}_tb.sv", mode="lint",
                                )
                                if vres_fix.get("ok") or _okf or len(_issf) < len(lint_issues or []):
                                    if _tenant_learn_ok:
                                        record_failfix_pair(
                                            generation_id=gen_id,
                                            tenant_id=_tenant,
                                            dut_name=dut_name or "",
                                            protocol=protocol_name,
                                            methodology=tb_meth,
                                            stage="compile_repair",
                                            before_sv=extract_sv(full) or full,
                                            after_sv=fixed,
                                            errors=list(vres.get("errors") or []),
                                            category="verilator_mechanical",
                                            fixed_by="mechanical",
                                            verified=bool(vres_fix.get("ok")),
                                        )
                                    full = stamp_tb_header(
                                        fixed,
                                        engine="llm_repaired",
                                        model=resolved_model or "llm",
                                        protocol=f"{protocol_pack}/{tb_meth}",
                                    )
                                    learning["lint_issues"] = _issf
                                    learning["lint_ok"] = _okf
                                    learning["verify_post_repair"] = True
                                    learning.update(verify_status_for_learning(vres_fix))
                                    _compile_fixed = bool(vres_fix.get("ok"))
                                    yield _sse({
                                        "type": "replace",
                                        "content": full,
                                        "engine": "llm_repaired",
                                    })
                                    if _compile_fixed:
                                        yield _sse({'type': 'progress', 'stage': 'verify', 'message': 'Verilator OK after mechanical repair'})
                                    else:
                                        vres = vres_fix  # feed latest errors to the LLM pass
                            except Exception:
                                pass
                        # 2) Compiler-error LLM self-repair — feed real %Error lines to the model
                        _comp_repair_on = os.environ.get(
                            "CHIPSUTRA_COMPILER_REPAIR", "true"
                        ).lower() not in ("0", "false", "no")
                        if (
                            not _compile_fixed
                            and _comp_repair_on
                            # Procedural bus-protocol TBs (AXI/APB) need it too
                            and (is_class_sv or protocol_pack in ("axi_lite", "axi4_lite", "apb"))
                            and llm_repair_class_sv
                            and (vres.get("errors") or [])
                        ):
                            try:
                                from tb_class_lint import repair_class_sv_tb as _mech

                                yield _sse({'type': 'progress', 'stage': 'repair', 'message': f'Compiler-error self-repair via {resolved_model}…'})
                                _rep_t0 = time.perf_counter()
                                cand_raw, _oks = await llm_repair_class_sv(
                                    provider=resolved_provider,
                                    model=resolved_model,
                                    broken_sv=extract_sv(full) or full,
                                    issues=learning.get("lint_issues") or [],
                                    dut_hint=(dut_name or ""),
                                    session_id=session_id,
                                    compiler_errors=vres.get("errors") or [],
                                    cancel_check=_client_gone,
                                )
                                _timings["repair_ms"] = _timings.get("repair_ms", 0) + round((time.perf_counter() - _rep_t0) * 1000)
                                if _oks and cand_raw:
                                    cand = extract_sv(cand_raw) or cand_raw
                                    cand = _mech(
                                        cand,
                                        required_ports=ports or None,
                                        dut_outputs=dut_outs or None,
                                        port_specs=port_specs or None,
                                        dut_name=dut_name,
                                    )
                                    vres2 = verify_testbench(
                                        rtl_sources, cand,
                                        tb_name=f"{(dut_name or 'dut')}_tb.sv", mode="lint",
                                    )
                                    if vres2.get("ok"):
                                        if _tenant_learn_ok:
                                            record_failfix_pair(
                                                generation_id=gen_id,
                                                tenant_id=_tenant,
                                                dut_name=dut_name or "",
                                                protocol=protocol_name,
                                                methodology=tb_meth,
                                                stage="compile_repair",
                                                before_sv=extract_sv(full) or full,
                                                after_sv=cand,
                                                errors=list(vres.get("errors") or []),
                                                category="verilator_compile",
                                                fixed_by="model",
                                                verified=True,
                                            )
                                        full = stamp_tb_header(
                                            cand,
                                            engine="llm_repaired",
                                            model=resolved_model or "llm",
                                            protocol=f"{protocol_pack}/{tb_meth}",
                                        )
                                        learning.update(verify_status_for_learning(vres2))
                                        learning["verify_compiler_repair"] = True
                                        yield _sse({
                                            "type": "replace",
                                            "content": full,
                                            "engine": "llm_repaired",
                                        })
                                        yield _sse({'type': 'progress', 'stage': 'verify', 'message': 'Verilator OK after compiler-error self-repair'})
                            except Exception:
                                logger.exception("compiler-error self-repair failed")

                    # 3) Closed loop: sim-run → classify/repair ≤N → skeleton → mutation → evidence
                    if dut_source == "spec":
                        learning["sim_gate"] = "skipped_no_rtl"
                        yield _sse({'type': 'progress', 'stage': 'verify', 'message': 'No RTL — bench compiled against a port stub; simulation skipped'})
                    elif tb_meth == "sv" and rtl_sources:
                        try:
                            from tb_class_lint import repair_class_sv_tb as _loop_mech

                            async def _loop_llm(tb_code, classified, vrun, extra_hint=""):
                                if not llm_repair_class_sv:
                                    return tb_code, False
                                errs = list(vrun.get("errors") or [])[:8]
                                templates = list((classified or {}).get("templates") or [])[:4]
                                if extra_hint:
                                    templates.append(extra_hint[:400])
                                return await llm_repair_class_sv(
                                    provider=resolved_provider,
                                    model=resolved_model,
                                    broken_sv=extract_sv(tb_code) or tb_code,
                                    issues=learning.get("lint_issues") or [],
                                    dut_hint=(dut_name or ""),
                                    session_id=session_id,
                                    compiler_errors=errs + templates,
                                    cancel_check=_client_gone,
                                )

                            def _mech(code: str) -> str:
                                return _loop_mech(
                                    extract_sv(code) or code,
                                    required_ports=ports or None,
                                    dut_outputs=dut_outs or None,
                                    port_specs=port_specs or None,
                                    dut_name=dut_name,
                                )

                            _cl_t0 = time.perf_counter()
                            loop = await run_closed_loop(
                                tb_sv=extract_sv(full) or full,
                                rtl_sources=rtl_sources,
                                tb_name=f"{(dut_name or 'dut')}_tb.sv",
                                dut_name=dut_name or "dut",
                                protocol=protocol_name or protocol_pack or "generic",
                                skeleton_sv=skeleton_sv or "",
                                stamp=lambda code, engine, model, protocol: stamp_tb_header(
                                    code, engine=engine, model=model, protocol=protocol
                                ),
                                mechanical_repair=_mech if is_class_sv else None,
                                llm_repair=_loop_llm if llm_repair_class_sv else None,
                                analysis=design_analysis,
                                tool_versions=tool_versions(),
                                model=resolved_model or "llm",
                                seeds=[seed],
                                claim_label=(tb_claim or {}).get("label") or "",
                                checker_source=learning.get("checker_source")
                                or default_checker_source((tb_claim or {}).get("label") or ""),
                                level="block",
                                # Coverage feeds g_coverage in the evidence
                                # record. Without it that gate is 'missing' on
                                # every record, which is the whole reason it
                                # existed but never passed.
                                coverage=_coverage_enabled(),
                                project_id=inp.project_id,
                                generation_id=gen_id,
                                reproduce_command=[
                                    "verilator", "--binary", "--timing", "--assert",
                                    "--x-initial", "unique", "--top-module",
                                    f"{(dut_name or 'dut')}_tb",
                                    f"{(dut_name or 'dut')}.sv",
                                    f"{(dut_name or 'dut')}_tb.sv",
                                ],
                            )
                            _timings["closed_loop_ms"] = round((time.perf_counter() - _cl_t0) * 1000)
                            for ev in loop.events:
                                yield _sse(ev)
                            if loop.tb_sv and loop.tb_sv.strip():
                                full = loop.tb_sv
                            if loop.engine:
                                done_engine = loop.engine
                            learning.update(loop.learning or {})
                            if _tenant_learn_ok:
                                for _pr in getattr(loop, "repair_pairs", None) or []:
                                    record_failfix_pair(
                                        generation_id=gen_id,
                                        tenant_id=_tenant,
                                        dut_name=dut_name or "",
                                        protocol=protocol_name,
                                        methodology=tb_meth,
                                        **_pr,
                                    )
                        except Exception:
                            logger.exception("closed-loop sim/repair/mutation failed")

            if claim_public and inp.module == "testbench":
                _stub_keep = (learning.get("claim") or {}).get("dut_stub_sv")
                _src_keep = (learning.get("claim") or {}).get("checker_source")
                learning["claim"] = public_claim(tb_claim, sim_pass=learning.get("sim_pass"))
                if _src_keep:
                    # Provenance of the checker (spec-derived vs model-from-RTL vs X-only) must
                    # survive the final claim rebuild. The label itself still comes from
                    # public_claim, so this cannot raise a claim.
                    learning["claim"]["checker_source"] = _src_keep
                if _stub_keep:
                    learning["claim"]["dut_stub_sv"] = _stub_keep
                if learning.get("skeleton_fallback"):
                    learning["claim"]["skeleton_fallback"] = True

            saved_file = None
            formal_info = None
            try:
                dut_save = "dut"
                if parsed_modules:
                    dut_save = parsed_modules[0].get("name") or "dut"
                saved_file = await _persist_generation_output(
                    project_id=inp.project_id,
                    module=inp.module,
                    content=full,
                    dut_name=dut_save,
                    methodology=tb_meth if inp.module == "testbench" else "sv",
                )
                if saved_file:
                    learning["saved_file"] = {
                        "id": saved_file.get("id"),
                        "name": saved_file.get("original_filename"),
                        "kind": saved_file.get("kind"),
                    }
                if inp.module in ("testbench", "spec2rtl"):
                    rtl_blob = "\n\n".join(file_bodies)
                    formal_prompt = inp.prompt or ""
                    if inp.module == "spec2rtl":
                        rtl_blob = (extract_sv(full) or full) + "\n" + rtl_blob
                    pack = build_auto_formal(
                        rtl_text=rtl_blob,
                        spec_text=formal_prompt,
                        prompt=formal_prompt,
                        dut=dut_save,
                    )
                    if pack.get("has_clocked_props") and pack.get("sva"):
                        saved_sva = await _persist_generation_output(
                            project_id=inp.project_id,
                            module="formal_hints",
                            content=pack["sva"],
                            dut_name=pack.get("ir", {}).get("dut") or dut_save,
                        )
                        formal_info = {
                            "properties": pack.get("properties") or [],
                            "notes": pack.get("notes") or [],
                            "saved_file": (
                                {
                                    "id": saved_sva.get("id"),
                                    "name": saved_sva.get("original_filename"),
                                    "kind": saved_sva.get("kind"),
                                }
                                if saved_sva
                                else None
                            ),
                        }
                        learning["formal"] = {
                            "property_count": len(pack.get("properties") or []),
                            "dut": pack.get("ir", {}).get("dut") or dut_save,
                        }
            except Exception:
                logger.exception("auto-save generated artifact failed")
            if inp.module == "testbench" and _tenant_learn_ok:
                # Loop 1: durable experience row (what was asked, what was produced, what the tools said)
                try:
                    if exemplar_used:
                        learning["exemplar_memory"] = exemplar_used
                    _first = extract_sv(raw) or raw
                    record_experience(
                        generation_id=gen_id,
                        project_id=inp.project_id or "",
                        tenant_id=_tenant,
                        dut_name=(parsed_modules[0].get("name") if parsed_modules else "") or "",
                        ports=list(parsed_modules[0].get("ports") or []) if parsed_modules else [],
                        protocol=(dv_plan.get("protocol_pack") or protocol_pack or "generic"),
                        methodology=tb_meth,
                        gen_mode=inp.gen_mode or "auto",
                        model=resolved_model or "",
                        engine=done_engine,
                        claim=learning.get("claim"),
                        prompt=inp.prompt or "",
                        raw_draft=_first,
                        final_sv=extract_sv(full) or full,
                        learning=learning,
                    )
                except Exception:
                    logger.exception("learning experience capture failed")
            _timings["total_ms"] = round((time.perf_counter() - _gen_t0) * 1000)
            learning["timings_ms"] = _timings
            await db.generations.update_one(
                {"id": gen_id},
                {
                    "$set": {
                        "output": full,
                        "status": "done",
                        "engine": done_engine,
                        "learning": learning,
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                    }
                },
            )
            done_payload = {
                "type": "done",
                "generation_id": gen_id,
                "engine": done_engine,
                "learning": learning,
            }
            if learning.get("claim"):
                done_payload["claim"] = learning["claim"]
            if saved_file:
                done_payload["saved_file"] = {
                    "id": saved_file.get("id"),
                    "name": saved_file.get("original_filename"),
                    "kind": saved_file.get("kind"),
                }
            if inp.module == "testbench" and full:
                try:
                    done_payload["architecture"] = analyze_tb_architecture(
                        full, methodology_hint=tb_meth
                    )
                except Exception:
                    logger.exception("TB architecture extract failed")
                try:
                    ports = []
                    if parsed_modules:
                        ports = list(parsed_modules[0].get("ports") or [])
                    done_payload["review"] = review_generated_tb(
                        full, ports=ports, methodology_hint=tb_meth
                    )
                except Exception:
                    logger.exception("TB quality review failed")
            if formal_info:
                done_payload["formal"] = formal_info
            yield _sse(done_payload)
        except Exception as e:
            err = _generation_error(e)
            await db.generations.update_one({"id": gen_id}, {"$set": {"status": "error", "error": err}})
            yield _sse({'type': 'error', 'error': err})

    async def _guarded_event_gen():
        try:
            async for frame in event_gen():
                yield frame
        except ComputeBusyError as busy:
            await db.generations.update_one(
                {"id": gen_id}, {"$set": {"status": "error", "error": _LLM_BUSY_MSG}}
            )
            yield _sse({"type": "error", "error": _LLM_BUSY_MSG, "retry_after_s": busy.retry_after_s})

    async def _producer() -> None:
        """Drive event_gen to completion, persisting every event.

        Runs as its own task so a client disconnect cannot cancel it. The
        generator's own disconnect checks are disabled in durable mode (see
        _client_gone), so the work always finishes and the record is written.
        """
        from job_events import JobRecorder

        rec = JobRecorder(db, gen_id)
        try:
            async for frame in _guarded_event_gen():
                await rec.record(frame)
        except Exception as exc:  # never lose the terminal status
            err = _generation_error(exc)
            await rec.record(_sse({"type": "error", "error": err}))
            try:
                await db.generations.update_one(
                    {"id": gen_id}, {"$set": {"status": "error", "error": err}}
                )
            except Exception:
                pass
        finally:
            # Token text is coalesced; make sure none is stranded in the buffer.
            await rec.flush()

    if not _durable:
        return StreamingResponse(
            _guarded_event_gen(),
            media_type="text/event-stream",
            headers=_SSE_HEADERS,
        )

    # Durable: the producer is detached from this request.
    _job_task = asyncio.create_task(_producer())
    _JOB_TASKS.add(_job_task)
    _job_task.add_done_callback(_JOB_TASKS.discard)

    async def _tail():
        from job_events import tail_events

        try:
            async for ev in tail_events(db, gen_id, after=0):
                yield _sse(ev)
        except asyncio.CancelledError:
            # Client left. The producer keeps running and the events are on
            # disk, so a reconnect with ?after=<seq> resumes the stream.
            raise

    return StreamingResponse(
        _tail(),
        media_type="text/event-stream",
        headers={**_SSE_HEADERS, "X-ChipSutra-Job": gen_id},
    )

@api.get("/generations/{gen_id}/stream")
async def resume_generation_stream(
    gen_id: str,
    after: int = Query(0, ge=0),
    user=Depends(get_current_user),
):
    """Resume a durable generate stream from the last event the client saw.

    A disconnected client reconnects with ?after=<last seq> and receives every
    event it missed, then live events until the job finishes. This is what makes
    closing the tab safe: the producer kept running.
    """
    from job_events import tail_events

    doc = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Generation not found")
    await require_project(doc["project_id"], user["id"], "viewer")

    async def _tail():
        async for ev in tail_events(db, gen_id, after=after):
            yield _sse(ev)

    return StreamingResponse(
        _tail(),
        media_type="text/event-stream",
        headers={**_SSE_HEADERS, "X-ChipSutra-Job": gen_id},
    )


@api.get("/generations/{gen_id}/events")
async def list_generation_events(
    gen_id: str,
    after: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=1000),
    user=Depends(get_current_user),
):
    """Non-streaming view of the event log (debugging, tests, poll fallback)."""
    from job_events import events_after, job_finished

    doc = await db.generations.find_one({"id": gen_id}, {"_id": 0, "project_id": 1})
    if not doc:
        raise HTTPException(404, "Generation not found")
    await require_project(doc["project_id"], user["id"], "viewer")
    rows = await events_after(db, gen_id, after=after, limit=limit)
    return {
        "generation_id": gen_id,
        "count": len(rows),
        "finished": await job_finished(db, gen_id),
        "events": rows,
    }


@api.get("/generations/{gen_id}")
async def get_generation(gen_id: str, user=Depends(get_current_user)):
    doc = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Generation not found")
    await require_project(doc["project_id"], user["id"], "viewer")
    return doc


@api.get("/generations/{gen_id}/evidence")
async def download_generation_evidence(gen_id: str, user=Depends(get_current_user)):
    """ZIP: evidence.json + TB + attached RTL. Community sign-off lite, not UCIS."""
    doc = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Generation not found")
    await require_project(doc["project_id"], user["id"], "viewer")
    learn = doc.get("learning") or {}
    evidence = learn.get("evidence") or {
        "chipsutra_evidence": "1.0",
        "dut_name": "dut",
        "sim_pass": learn.get("sim_pass"),
        "mutation": learn.get("mutation") or {},
        "notes": ["Rebuilt on download — original evidence.json missing."],
    }
    files: dict = {}
    tb = doc.get("output") or ""
    if tb.strip():
        files["tb.sv"] = tb
    for fid in (doc.get("file_ids") or [])[:8]:
        fdoc = await db.files.find_one(
            {"id": fid, "project_id": doc["project_id"], "is_deleted": {"$ne": True}},
            {"_id": 0},
        )
        if not fdoc:
            continue
        name = fdoc.get("original_filename") or f"{fid}.sv"
        files[f"rtl/{name}"] = _get_file_text(fdoc)
    sim_tail = (learn.get("verify_errors") or [])
    if sim_tail:
        files["sim_errors.txt"] = "\n".join(str(x) for x in sim_tail)
    blob = evidence_zip_bytes(document=evidence, files=files)
    dut = (evidence.get("dut_name") or "dut").replace(" ", "_")
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="chipsutra_{dut}_evidence.zip"'},
    )


@api.get("/projects/{pid}/signoff")
async def project_signoff(pid: str, user=Depends(get_current_user)):
    """One project verdict, derived from the hash-stamped evidence records.

    Previously this returned only the soft readiness board (tiles + 0-100 score
    that can never fail) while a separate per-generation record held the real
    gates. A customer asking "can I sign this?" got two answers. The records are
    now authoritative and the board is supporting evidence: the worst record
    decides, and an unsigned PASS degrades to CONDITIONAL_PASS.
    """
    await require_project(pid, user["id"], "viewer")
    gens = await db.generations.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(40)
    covs = await db.coverage_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(10)
    cdcs = await db.cdc_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(10)
    formals = await db.formal_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(10)
    sims = await db.simulations.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(10)
    synths = await db.synth_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(5)
    stas = await db.sta_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(5)
    board = build_signoff_board(
        generations=gens,
        coverage_runs=covs,
        cdc_runs=cdcs,
        formal_runs=formals,
        simulations=sims,
        synth_runs=synths,
        sta_runs=stas,
    )
    board["project_id"] = pid

    # Per-design records: keep the newest record per DUT so fixing & re-verifying
    # a design supersedes its earlier failed draft while multi-DUT projects still
    # evaluate every design ("worst design decides").
    dedup_pairs = []
    seen_duts = set()
    for g in gens:
        rec = await _generation_signoff_record(g)
        if not rec:
            continue
        dut_key = str(((rec.get("design") or {}).get("dut") or g.get("id") or "dut")).lower()
        if dut_key in seen_duts:
            continue
        seen_duts.add(dut_key)
        dedup_pairs.append((g, rec))

    records = [rec for _g, rec in dedup_pairs]
    verdict = aggregate_project_verdict(records, board=board)
    verdict["project_id"] = pid
    verdict["readiness_score"] = board.get("score")
    verdict["not_vendor_signoff"] = True
    verdict["records"] = [
        {
            "generation_id": g.get("id"),
            "dut": (rec.get("design") or {}).get("dut"),
            "record": rec,
            "integrity": verify_record(rec),
        }
        for g, rec in dedup_pairs
    ]
    verdict["analysis"] = build_signoff_analysis(
        verdict, records, formal_runs=formals, cdc_runs=cdcs
    )
    return verdict


async def _llm_complete_once(
    prompt: str,
    *,
    system: str = "You are ChipSutra-VLSI, a principal SystemVerilog and formal verification engineer.",
    provider: str = "ollama",
    model: str = "",
    tier: str = "7b",
    module: str = "signoff",
    num_predict: int = 512,
    temperature: Optional[float] = None,
) -> tuple[str, str]:
    route = resolve_model(provider=provider or "ollama", requested_model=model or "", model_tier=tier)
    prov = route.get("provider") or provider or "ollama"
    mod = route.get("model") or model or "chipsutra-vlsi:7b"
    chunks: List[str] = []
    async for delta in llm_stream_chat(
        provider=prov,
        model=mod,
        system=system,
        user_text=prompt,
        session_id=str(uuid.uuid4()),
        num_predict=num_predict,
        module=module,
        temperature=temperature,
    ):
        chunks.append(delta)
    return "".join(chunks), mod


class SignoffAnalyzeIn(BaseModel):
    model_provider: str = "ollama"
    model_name: str = ""
    use_llm: bool = True


@api.post("/projects/{pid}/signoff/analyze")
async def project_signoff_analyze(
    pid: str, inp: SignoffAnalyzeIn, user=Depends(get_current_user)
):
    """Run ChipSutra-VLSI DV Sign-Off Analyst over stamped project evidence."""
    verdict = await project_signoff(pid, user=user)
    records = [item["record"] for item in (verdict.get("records") or []) if item.get("record")]
    formals = await db.formal_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(5)
    cdcs = await db.cdc_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(5)

    used_model = "deterministic"

    async def _complete(p: str) -> str:
        nonlocal used_model
        txt, m = await _llm_complete_once(
            p,
            provider=inp.model_provider,
            model=inp.model_name,
            tier="7b",
            module="signoff",
            num_predict=420,
        )
        used_model = m
        return txt

    analysis = await analyze_signoff_with_llm(
        verdict,
        records,
        formal_runs=formals,
        cdc_runs=cdcs,
        llm_complete=_complete if inp.use_llm else None,
        model_name=inp.model_name or "chipsutra-vlsi",
    )
    if analysis.get("llm_review"):
        analysis["llm_model"] = used_model
    return analysis


_STRATEGY_PROFILE_IDS = ("auto",) + tuple(VERIFY_PROFILES)


class AutoVerifyIn(BaseModel):
    rtl_file_ids: List[str] = Field(default_factory=list)
    spec: str = ""
    profile: str = "readiness"
    level: str = "block"
    cycles: int = 48
    seeds: List[int] = Field(default_factory=lambda: [1, 7])
    use_llm: bool = True
    model_provider: str = "ollama"
    model_name: str = ""
    strategy_profile: str = "standard"
    goal: Optional[str] = None
    budget: str = "standard"
    enable_strategies: List[str] = Field(default_factory=list)
    disable_strategies: List[str] = Field(default_factory=list)
    knobs: Dict[str, Any] = Field(default_factory=dict)
    reference_file_ids: List[str] = Field(default_factory=list)
    use_advisor: bool = True


async def _load_project_rtl(
    pid: str, file_ids: Sequence[str], *, fallback: bool = True
) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Readable RTL (name, text) pairs for a project, plus the file ids used."""
    query: Dict[str, Any] = {"project_id": pid, "is_deleted": {"$ne": True}}
    if file_ids:
        query["id"] = {"$in": list(file_ids)[:20]}
    else:
        query["kind"] = "rtl"

    fdocs = await db.files.find(query, {"_id": 0}).to_list(20)
    if not fdocs and not file_ids and fallback:
        # Fallback: pick any .sv/.v file that does not look like a testbench or SVA file
        all_docs = await db.files.find({"project_id": pid, "is_deleted": {"$ne": True}}, {"_id": 0}).to_list(30)
        fdocs = [
            f
            for f in all_docs
            if str(f.get("original_filename") or "").lower().endswith((".sv", ".v"))
            and not str(f.get("original_filename") or "").lower().endswith(("_tb.sv", "_tb.v", "_sva.sv", "_formal.sv"))
        ]
    sources: List[Tuple[str, str]] = []
    used: List[str] = []
    for f in fdocs:
        txt = _get_file_text(f)
        if (txt or "").strip():
            sources.append((f.get("original_filename") or f["id"], txt))
            if f.get("id"):
                used.append(f["id"])
    return sources, used


def _validate_strategy_request(profile_id: str, enable: Sequence[str], disable: Sequence[str]) -> None:
    if (profile_id or "standard") not in _STRATEGY_PROFILE_IDS:
        raise HTTPException(400, f"Unknown strategy profile `{profile_id}`.")
    unknown = sorted({s for s in list(enable) + list(disable) if s not in VERIFY_STRATEGIES})
    if unknown:
        raise HTTPException(400, f"Unknown verification strategy id(s): {', '.join(unknown)}")


@api.get("/verify/strategies")
async def verify_strategy_catalog(user=Depends(get_current_user)):
    """Verification algorithm registry, profiles and the engines installed on this host."""
    return verify_strategy_catalog_data()


class VerifyPlanIn(BaseModel):
    rtl_file_ids: List[str] = Field(default_factory=list)
    reference_file_ids: List[str] = Field(default_factory=list)
    spec: str = ""
    strategy_profile: str = "auto"
    goal: Optional[str] = None
    budget: str = "standard"
    enable_strategies: List[str] = Field(default_factory=list)
    disable_strategies: List[str] = Field(default_factory=list)
    knobs: Dict[str, Any] = Field(default_factory=dict)
    use_llm: bool = False
    model_provider: str = "ollama"
    model_name: str = ""


@api.post("/projects/{pid}/verify/plan")
async def project_verify_plan(pid: str, inp: VerifyPlanIn, user=Depends(get_current_user)):
    """Measure the design and recommend which verification algorithms to run (no simulation)."""
    await require_project(pid, user["id"], "viewer", api_key=user.get("_api_key"))
    _validate_strategy_request(inp.strategy_profile, inp.enable_strategies, inp.disable_strategies)
    rtl_sources, _ = await _load_project_rtl(pid, inp.rtl_file_ids)
    if not rtl_sources:
        raise HTTPException(400, "No readable RTL files found in this project. Upload or create an RTL file first.")
    blob = "\n\n".join(b for _, b in rtl_sources)
    mods = extract_modules(blob)
    if not mods or not mods[0].get("ports"):
        raise HTTPException(400, "Could not extract a SystemVerilog module with ports from the selected RTL.")
    ref_sources: List[Tuple[str, str]] = []
    if inp.reference_file_ids:
        ref_sources, _ = await _load_project_rtl(pid, inp.reference_file_ids, fallback=False)
    analysis = analyze_design(mods, rtl_text=blob, prompt=inp.spec or "")
    claim = str(admit_tb_source(blob, prompt=inp.spec or "").get("label") or "unproven")
    knobs = dict(inp.knobs or {})
    traits = verify_design_traits(
        mods[0],
        rtl_text=blob,
        analysis=analysis,
        claim=claim,
        has_reference=bool(ref_sources),
        max_bits=int(knobs.get("exhaustive_max_bits") or 16),
    )
    plan = build_verify_plan(
        traits,
        profile=None if inp.strategy_profile == "auto" else inp.strategy_profile,
        goal=inp.goal,
        budget=inp.budget,
        enable=inp.enable_strategies,
        disable=inp.disable_strategies,
        knobs=knobs,
    )
    if inp.use_llm and plan["knobs"].get("use_llm"):
        async def _advise(p: str) -> str:
            txt, _ = await _llm_complete_once(
                p, provider=inp.model_provider, model=inp.model_name, module="signoff", num_predict=260
            )
            return txt

        plan = await advise_verify_plan(
            plan, spec_text=inp.spec or "", llm_complete=_advise, model_name=inp.model_name or "chipsutra-vlsi"
        )
    return plan


class EquivalenceIn(BaseModel):
    rtl_file_ids: List[str] = Field(default_factory=list)
    reference_file_ids: List[str] = Field(default_factory=list)
    top: Optional[str] = None
    depth: int = 20
    seeds: List[int] = Field(default_factory=lambda: [1, 7, 13])


@api.post("/projects/{pid}/equivalence")
async def project_equivalence(pid: str, inp: EquivalenceIn, user=Depends(get_current_user)):
    """RTL-vs-RTL equivalence: reference RTL is gold, the selected project RTL is the revision."""
    await require_project(pid, user["id"], "editor", api_key=user.get("_api_key"))
    if not inp.reference_file_ids:
        raise HTTPException(400, "Select the reference (golden) RTL to compare against.")
    gate_sources, gate_ids = await _load_project_rtl(pid, inp.rtl_file_ids)
    gold_sources, gold_ids = await _load_project_rtl(pid, inp.reference_file_ids, fallback=False)
    if not gate_sources or not gold_sources:
        raise HTTPException(400, "Both the revised RTL and the reference RTL must be readable files.")
    if set(gate_ids) & set(gold_ids):
        raise HTTPException(400, "The reference and the revised RTL must be different files.")
    res = await asyncio.to_thread(
        run_equivalence,
        gold_sources,
        gate_sources,
        top=inp.top or None,
        depth=max(4, min(int(inp.depth or 20), 40)),
        seeds=tuple(int(s) for s in (inp.seeds or [1, 7, 13])[:8]),
    )
    doc = {
        "id": str(uuid.uuid4()),
        "project_id": pid,
        "user_id": user["id"],
        "reference_file_ids": gold_ids,
        "rtl_file_ids": gate_ids,
        "created_at": datetime.now(timezone.utc).isoformat(),
        **{k: v for k, v in res.items() if k != "log"},
        "log": str(res.get("log") or "")[-6000:],
    }
    await db.equiv_runs.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@api.get("/projects/{pid}/equivalence")
async def project_equivalence_list(pid: str, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "viewer", api_key=user.get("_api_key"))
    rows = await db.equiv_runs.find({"project_id": pid}, {"_id": 0, "log": 0}).sort("created_at", -1).to_list(20)
    return {"runs": rows}


_ASSERTION_SYSTEM = (
    "You are a formal verification engineer. Output only SystemVerilog property and "
    "assert property statements in one fenced block, nothing else."
)


async def _assertion_llm(prompt_txt: str, *, provider: str, model: str) -> str:
    txt, _ = await _llm_complete_once(
        prompt_txt,
        system=_ASSERTION_SYSTEM,
        provider=provider,
        model=model,
        module="formal_hints",
        num_predict=420,
    )
    return txt


class AssertionScoreIn(BaseModel):
    rtl_file_ids: List[str] = Field(default_factory=list)
    sva_file_id: Optional[str] = None
    sva: str = ""
    spec: str = ""
    seeds: List[int] = Field(default_factory=lambda: [1])
    cycles: int = 96
    max_mutants: int = 6
    use_llm: bool = False
    max_targets: int = 3
    model_provider: str = "ollama"
    model_name: str = ""


@api.post("/projects/{pid}/formal/assertion-score")
async def project_assertion_score(pid: str, inp: AssertionScoreIn, user=Depends(get_current_user)):
    """Score SVA assertions against injected RTL faults; optionally synthesize assertions for survivors."""
    await require_project(pid, user["id"], "editor", api_key=user.get("_api_key"))
    rtl_sources, rtl_ids = await _load_project_rtl(pid, inp.rtl_file_ids)
    if not rtl_sources:
        raise HTTPException(400, "No readable RTL files found in this project. Upload or create an RTL file first.")
    sva_text = inp.sva or ""
    if inp.sva_file_id:
        sdoc = await db.files.find_one(
            {"project_id": pid, "id": inp.sva_file_id, "is_deleted": {"$ne": True}}, {"_id": 0}
        )
        if not sdoc:
            raise HTTPException(404, "SVA file not found in this project.")
        sva_text = _get_file_text(sdoc) or ""
    if len(sva_text) > 200_000:
        raise HTTPException(400, "SVA text is too large (limit 200 KB).")

    llm: Optional[Callable[[str], Awaitable[str]]] = None
    model_used = None
    if inp.use_llm:
        route = resolve_model(
            provider=inp.model_provider or "ollama", requested_model=inp.model_name or "", model_tier="7b"
        )
        prov = route.get("provider") or inp.model_provider or "ollama"
        model_used = route.get("model") or inp.model_name or "chipsutra-vlsi:7b"

        async def _assert_llm(p: str) -> str:
            return await _assertion_llm(p, provider=prov, model=model_used)

        llm = _assert_llm

    res = await strengthen_assertions(
        rtl_sources,
        sva_text=sva_text or None,
        spec_text=inp.spec or "",
        seeds=tuple(int(s) for s in (inp.seeds or [1])[:4]) or (1,),
        cycles=max(32, min(int(inp.cycles or 96), 512)),
        max_mutants=max(1, min(int(inp.max_mutants or 6), 10)),
        llm_complete=llm,
        max_targets=max(0, min(int(inp.max_targets or 0), 6)),
    )
    doc = {
        "id": str(uuid.uuid4()),
        "project_id": pid,
        "user_id": user["id"],
        "rtl_file_ids": rtl_ids,
        "sva_file_id": inp.sva_file_id,
        "model": model_used,
        "created_at": datetime.now(timezone.utc).isoformat(),
        **assertion_kill_view(res),
        "strengthened_sva": res.get("sva") if res.get("accepted") else None,
    }
    await db.assertion_kill_runs.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


_REPAIR_SYSTEM = (
    "You are an RTL debug engineer. Reply only with lines of the form "
    "`FIX <line number>: <complete replacement line>`, nothing else."
)


class RepairIn(BaseModel):
    rtl_file_ids: List[str] = Field(default_factory=list)
    tb_file_id: Optional[str] = None
    seeds: List[int] = Field(default_factory=lambda: [1, 7, 13])
    max_candidates: int = 48
    use_llm: bool = False
    model_provider: str = "ollama"
    model_name: str = ""
    apply: bool = False


@api.post("/projects/{pid}/debug/repair")
async def project_debug_repair(pid: str, inp: RepairIn, user=Depends(get_current_user)):
    """Localize the bug behind a failing testbench and return simulator-verified patches."""
    await require_project(pid, user["id"], "editor", api_key=user.get("_api_key"))
    rtl_sources, rtl_ids = await _load_project_rtl(pid, inp.rtl_file_ids)
    if not rtl_sources:
        raise HTTPException(400, "No readable RTL files found in this project. Upload or create an RTL file first.")
    tb_query: Dict[str, Any] = {"project_id": pid, "is_deleted": {"$ne": True}}
    if inp.tb_file_id:
        tb_query["id"] = inp.tb_file_id
    else:
        tb_query["kind"] = "tb"
    tb_docs = await db.files.find(tb_query, {"_id": 0}).to_list(5)
    tb_docs = [d for d in tb_docs if str(d.get("original_filename") or "").lower().endswith((".sv", ".v"))]
    if not tb_docs:
        raise HTTPException(400, "No SystemVerilog testbench found. Generate or upload a testbench first.")
    tb_doc = tb_docs[-1]
    tb_sv = _get_file_text(tb_doc) or ""

    llm: Optional[Callable[[str], Awaitable[str]]] = None
    model_used = None
    if inp.use_llm:
        route = resolve_model(
            provider=inp.model_provider or "ollama", requested_model=inp.model_name or "", model_tier="7b"
        )
        prov = route.get("provider") or inp.model_provider or "ollama"
        model_used = route.get("model") or inp.model_name or "chipsutra-vlsi:7b"

        async def _repair_llm(p: str) -> str:
            txt, _ = await _llm_complete_once(
                p, system=_REPAIR_SYSTEM, provider=prov, model=model_used, module="debug", num_predict=200
            )
            return txt

        llm = _repair_llm

    res = await repair_design(
        rtl_sources,
        tb_sv,
        tb_name=tb_doc.get("original_filename") or "dut_tb.sv",
        seeds=tuple(int(s) for s in (inp.seeds or [1, 7, 13])[:6]) or (1,),
        max_candidates=max(1, min(int(inp.max_candidates or 48), 120)),
        llm_complete=llm,
    )
    view = repair_view(res)
    doc = {
        "id": str(uuid.uuid4()),
        "project_id": pid,
        "user_id": user["id"],
        "rtl_file_ids": rtl_ids,
        "tb_file_id": tb_doc.get("id"),
        "model": model_used,
        "applied": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
        **view,
    }
    if inp.apply and res.get("status") == "repaired" and not res.get("ambiguous"):
        stem, dot, ext = str(res.get("patched_file") or "dut.sv").rpartition(".")
        saved = await _persist_project_text_file(
            project_id=pid,
            filename=f"{stem or 'dut'}_repaired{dot}{ext}" if dot else f"{ext}_repaired.sv",
            content=res["patched_rtl"],
            kind="artifact",
        )
        doc["applied"] = True
        doc["repaired_file_id"] = (saved or {}).get("id")
    await db.repair_runs.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@api.get("/projects/{pid}/debug/repair")
async def project_debug_repair_list(pid: str, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "viewer", api_key=user.get("_api_key"))
    rows = await db.repair_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(20)
    return {"runs": rows}


@api.get("/projects/{pid}/formal/assertion-score")
async def project_assertion_score_list(pid: str, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "viewer", api_key=user.get("_api_key"))
    rows = await db.assertion_kill_runs.find(
        {"project_id": pid}, {"_id": 0, "strengthened_sva": 0}
    ).sort("created_at", -1).to_list(20)
    return {"runs": rows}


@api.post("/projects/{pid}/auto-verify/stream")
async def project_auto_verify_stream(
    pid: str, inp: AutoVerifyIn, user=Depends(get_current_user)
):
    """1-Click Auto-Verify SSE pipeline: strategy plan + Auto TB + Formal + selected algorithms + Sign-Off Stamp."""
    await require_project(pid, user["id"], "editor", api_key=user.get("_api_key"))
    _validate_strategy_request(inp.strategy_profile, inp.enable_strategies, inp.disable_strategies)

    rtl_sources, used_file_ids = await _load_project_rtl(pid, inp.rtl_file_ids)
    if not rtl_sources:
        raise HTTPException(400, "No readable RTL files found in this project. Upload or create an RTL file first.")
    ref_sources: List[Tuple[str, str]] = []
    if inp.reference_file_ids:
        ref_sources, ref_ids = await _load_project_rtl(pid, inp.reference_file_ids, fallback=False)
        if set(ref_ids) & set(used_file_ids):
            raise HTTPException(400, "The reference RTL must be a different file from the RTL under verification.")

    route = resolve_model(
        provider=inp.model_provider or "ollama",
        requested_model=inp.model_name or "",
        model_tier="7b",
    )
    resolved_provider = route.get("provider") or inp.model_provider or "ollama"
    resolved_model = route.get("model") or inp.model_name or "chipsutra-vlsi:7b"
    gen_id = str(uuid.uuid4())
    now_iso = datetime.now(timezone.utc).isoformat()

    await db.generations.insert_one(
        {
            "id": gen_id,
            "project_id": pid,
            "user_id": user["id"],
            "module": "testbench",
            "provider": resolved_provider,
            "model": resolved_model,
            "prompt": inp.spec or "[1-Click Auto-Verify]",
            "file_ids": used_file_ids,
            "output": "",
            "status": "streaming",
            "engine": "auto_verify",
            "created_at": now_iso,
        }
    )

    async def _fill_cb(prompt_txt: str) -> str:
        txt, _ = await _llm_complete_once(
            prompt_txt,
            system="You are a VLSI verification engineer. Output only the two SystemVerilog functions requested, nothing else.",
            provider=resolved_provider,
            model=resolved_model,
            module="testbench",
            num_predict=320,
        )
        return txt

    async def _sva_cb(prompt_txt: str) -> str:
        txt, _ = await _llm_complete_once(
            prompt_txt,
            provider=resolved_provider,
            model=resolved_model,
            module="formal_hints",
            num_predict=700,
        )
        return txt

    async def _review_cb(prompt_txt: str) -> str:
        txt, _ = await _llm_complete_once(
            prompt_txt,
            provider=resolved_provider,
            model=resolved_model,
            module="signoff",
            num_predict=420,
        )
        return txt

    async def _candidate_cb(prompt_txt: str, temperature: float) -> str:
        txt, _ = await _llm_complete_once(
            prompt_txt,
            system="You are a VLSI verification engineer. Output only the two SystemVerilog functions requested, nothing else.",
            provider=resolved_provider,
            model=resolved_model,
            module="testbench",
            num_predict=320,
            temperature=temperature,
        )
        return txt

    async def _advisor_cb(prompt_txt: str) -> str:
        txt, _ = await _llm_complete_once(
            prompt_txt,
            provider=resolved_provider,
            model=resolved_model,
            module="signoff",
            num_predict=260,
        )
        return txt

    async def _assertion_cb(prompt_txt: str) -> str:
        return await _assertion_llm(prompt_txt, provider=resolved_provider, model=resolved_model)

    async def evgen():
        yield _sse({"type": "meta", "generation_id": gen_id, "model": resolved_model, "provider": resolved_provider})
        final_res: Optional[Dict[str, Any]] = None
        try:
            async for ev in run_auto_verify_pipeline(
                project_id=pid,
                generation_id=gen_id,
                rtl_sources=rtl_sources,
                spec_text=inp.spec or "",
                profile=inp.profile or "readiness",
                level=inp.level or "block",
                seeds=inp.seeds or [1, 7],
                cycles=max(16, min(int(inp.cycles or 48), 256)),
                use_llm=bool(inp.use_llm),
                llm_fill_complete=_fill_cb if inp.use_llm else None,
                llm_sva_complete=_sva_cb if inp.use_llm else None,
                llm_review_complete=_review_cb if inp.use_llm else None,
                model_label=resolved_model,
                strategy_profile=inp.strategy_profile or "standard",
                strategy_goal=inp.goal,
                budget=inp.budget or "standard",
                enable_strategies=inp.enable_strategies,
                disable_strategies=inp.disable_strategies,
                knob_overrides=inp.knobs or None,
                reference_sources=ref_sources or None,
                llm_candidate_complete=_candidate_cb if inp.use_llm else None,
                llm_advisor_complete=_advisor_cb if (inp.use_llm and inp.use_advisor) else None,
                llm_assertion_complete=_assertion_cb if inp.use_llm else None,
            ):
                if ev.get("type") == "pipeline_result":
                    final_res = ev
                else:
                    yield _sse(ev)

            if not final_res:
                await db.generations.update_one(
                    {"id": gen_id},
                    {"$set": {"status": "error", "completed_at": datetime.now(timezone.utc).isoformat()}},
                )
                yield _sse({"type": "done", "status": "error", "generation_id": gen_id})
                return

            dut_name = final_res.get("dut_name") or "dut"
            tb_sv = final_res.get("tb_sv") or ""
            sva_sv = final_res.get("sva_sv") or ""
            fres = final_res.get("formal_result") or {}
            cdc_res = final_res.get("cdc_result") or {}
            learning = dict(final_res.get("learning") or {})
            signoff_rec = final_res.get("signoff_record")
            analysis = final_res.get("analysis") or {}

            saved_tb = await _persist_generation_output(
                project_id=pid,
                module="testbench",
                content=tb_sv,
                dut_name=dut_name,
                methodology="class_sv",
            )
            saved_sva = None
            if sva_sv.strip():
                saved_sva = await _persist_generation_output(
                    project_id=pid,
                    module="formal_hints",
                    content=sva_sv,
                    dut_name=dut_name,
                )
            if saved_tb:
                learning["saved_file"] = {
                    "id": saved_tb.get("id"),
                    "name": saved_tb.get("original_filename"),
                    "kind": saved_tb.get("kind"),
                }

            formal_id = str(uuid.uuid4())
            await db.formal_runs.insert_one(
                {
                    "id": formal_id,
                    "project_id": pid,
                    "user_id": user["id"],
                    "engine": fres.get("engine") or "static_sva",
                    "status": "done" if fres.get("ok") else "error",
                    "mode": fres.get("requested_mode") or "bmc",
                    "modes_requested": fres.get("modes_requested") or ["bmc"],
                    "mode_results": fres.get("mode_results"),
                    "proof_kind": fres.get("proof_kind"),
                    "cover_summary": fres.get("cover_summary"),
                    "depth": fres.get("depth") or 20,
                    "properties": fres.get("properties") or [],
                    "manifest": fres.get("manifest"),
                    "log": fres.get("log") or "",
                    "created_at": now_iso,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            strat_res = final_res.get("strategy_results") or {}
            equiv_id = None
            if strat_res.get("equivalence"):
                equiv_id = str(uuid.uuid4())
                await db.equiv_runs.insert_one(
                    {
                        "id": equiv_id,
                        "project_id": pid,
                        "user_id": user["id"],
                        "generation_id": gen_id,
                        "reference_file_ids": list(inp.reference_file_ids or []),
                        "rtl_file_ids": used_file_ids,
                        "created_at": now_iso,
                        **strat_res["equivalence"],
                    }
                )
            await db.cdc_runs.insert_one(
                {
                    "id": str(uuid.uuid4()),
                    "project_id": pid,
                    "user_id": user["id"],
                    "engine": "deep",
                    "status": "done",
                    "summary": cdc_res.get("summary") or {},
                    "heuristic": cdc_res.get("heuristic"),
                    "created_at": now_iso,
                }
            )
            await db.generations.update_one(
                {"id": gen_id},
                {
                    "$set": {
                        "output": tb_sv,
                        "status": "done",
                        "engine": final_res.get("tb_engine") or "auto_verify",
                        "claim": learning.get("claim"),
                        "learning": learning,
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                    }
                },
            )
            yield _sse(
                {
                    "type": "done",
                    "status": "done",
                    "generation_id": gen_id,
                    "formal_id": formal_id,
                    "dut": dut_name,
                    "saved_tb": {"id": saved_tb.get("id"), "name": saved_tb.get("original_filename")} if saved_tb else None,
                    "saved_sva": {"id": saved_sva.get("id"), "name": saved_sva.get("original_filename")} if saved_sva else None,
                    "record_id": (signoff_rec or {}).get("record_id"),
                    "decision": ((signoff_rec or {}).get("decision") or {}).get("status"),
                    "ready_to_sign": bool(analysis.get("ready_to_sign")),
                    "analysis": analysis,
                    "plan": final_res.get("plan"),
                    "findings": final_res.get("findings") or [],
                    "strategy_results": strat_res,
                    "equiv_id": equiv_id,
                }
            )
        except Exception as exc:
            err_msg = _client_error(exc, "Auto-Verify failed")
            await db.generations.update_one(
                {"id": gen_id},
                {"$set": {"status": "error", "error": err_msg, "completed_at": datetime.now(timezone.utc).isoformat()}},
            )
            yield _sse({"type": "error", "stage": "auto_verify", "message": err_msg})
            yield _sse({"type": "done", "status": "error", "generation_id": gen_id})

    return StreamingResponse(evgen(), media_type="text/event-stream", headers=_SSE_HEADERS)


@api.get("/projects/{pid}/signoff.zip")
async def project_signoff_zip(pid: str, user=Depends(get_current_user)):
    """ZIP of the auditable artifacts: the hash-stamped records, plus the board.

    Previously this shipped only the readiness board and the old community
    evidence pack — omitting the hash-stamped record entirely, so the download
    contained the one artifact that cannot fail and none that can be audited.
    """
    await require_project(pid, user["id"], "viewer")
    gens = await db.generations.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(40)
    board = build_signoff_board(generations=gens)
    board["project_id"] = pid

    records = []
    for g in gens:
        rec = await _generation_signoff_record(g)
        if rec:
            records.append((g, rec))
    verdict = aggregate_project_verdict([r for _g, r in records], board=board)

    files: dict = {
        "signoff.json": json.dumps(verdict, indent=2),
        "readiness_board.json": json.dumps(board, indent=2),
        "signoff_report.md": record_markdown(records[0][1]) if records else _no_record_report(pid),
    }
    # Every record, plus a human-readable report per design.
    for g, rec in records:
        dut = ((rec.get("design") or {}).get("dut") or g.get("id") or "dut")
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(dut))[:40]
        files[f"records/{safe}.json"] = json.dumps(rec, indent=2)
        files[f"records/{safe}.md"] = record_markdown(rec)

    tb = next((g for g in gens if g.get("module") == "testbench"), None)
    if tb and (tb.get("output") or "").strip():
        files["tb.sv"] = tb["output"]
    blob = evidence_zip_bytes(document=verdict, files=files)
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="chipsutra_{pid[:8]}_signoff.zip"'},
    )


def _no_record_report(pid: str) -> str:
    return (
        f"# Sign-off evidence — project {pid[:8]}\n\n"
        "No hash-stamped evidence record exists for this project.\n\n"
        "A record is created when a generate reaches a simulation run. "
        "The readiness board in `readiness_board.json` is supporting evidence only "
        "and cannot be used to sign off a design.\n"
    )


class SignoffWaiverIn(BaseModel):
    id: str = ""
    gate: str
    owner: str = ""
    reason: str = ""
    expires: str = ""


class SignoffRestateIn(BaseModel):
    waivers: List[SignoffWaiverIn] = []


class SignoffSignIn(BaseModel):
    signed_by: str
    note: str = ""


async def _generation_signoff_record(gen: dict) -> Optional[dict]:
    """Latest sign-off record attached to a generation, if any."""
    rec = ((gen.get("learning") or {}).get("signoff_record")) or None
    return rec if isinstance(rec, dict) else None


@api.get("/generations/{gen_id}/signoff-record")
async def generation_signoff_record(gen_id: str, user=Depends(get_current_user)):
    """Hash-stamped evidence record: SHAs, tools, seeds, gates, verdict.

    `verify` re-derives the content hash so a modified record is detectable.
    A PASS is reported as `signature_ok: false` until a named human signs it.
    """
    gen = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not gen:
        raise HTTPException(404, "Generation not found")
    await require_project(gen["project_id"], user["id"], "viewer")
    rec = await _generation_signoff_record(gen)
    if not rec:
        return {
            "available": False,
            "reason": "No sim-run evidence on this generation (sim gate skipped or not reached).",
        }
    checks = verify_record(rec)
    return {
        "available": True,
        "record": rec,
        "integrity": {
            "record_id_matches": checks.get("record_id") == checks.get("recomputed_id"),
            "crypto_verified": checks.get("crypto_verified"),
            "problems": [p for p in (checks.get("problems") or []) if p != "PASS record is unsigned — no human has accepted it"],
        },
        "signature_ok": bool((rec.get("signature") or {}).get("signed_by")) and (checks.get("crypto_verified") is not False),
        "decision": (rec.get("decision") or {}).get("status"),
        "tool_of_record": (rec.get("simulator") or {}).get("is_tool_of_record"),
    }


async def _load_gen_for_edit(gen_id: str, user: dict) -> dict:
    gen = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not gen:
        raise HTTPException(404, "Generation not found")
    proj = await require_project(gen["project_id"], user["id"], "editor", api_key=user.get("_api_key"))
    orgs_coll = getattr(db, "orgs", None)
    if isinstance(proj, dict) and proj.get("org_id") and orgs_coll is not None:
        org_doc = await orgs_coll.find_one({"id": proj["org_id"]}, {"_id": 0})
        member = org_model.find_member(org_doc or {}, user["id"])
        if not member or not org_model.role_at_least(member.get("role"), "signoff_lead"):
            raise HTTPException(
                403,
                "Sign-off waivers and human acceptance in an organisation require at least the 'signoff_lead' role.",
            )
    return gen


@api.post("/generations/{gen_id}/signoff-record/waivers")
async def restate_generation_waivers(
    gen_id: str, inp: SignoffRestateIn, user=Depends(get_current_user)
):
    """Restate the verdict with a waiver set. Voids any existing signature."""
    gen = await _load_gen_for_edit(gen_id, user)
    rec = await _generation_signoff_record(gen)
    if not rec:
        raise HTTPException(400, "No evidence record on this generation")
    waived = []
    for w in inp.waivers:
        st = waiver_state(w.model_dump())
        if not st["valid"]:
            raise HTTPException(
                400,
                f"Waiver for gate '{w.gate}' is not usable: {', '.join(st['problems'])}. "
                "A waiver needs an owner, a reason and a future expiry.",
            )
        waived.append(w.model_dump())

    learn = dict(gen.get("learning") or {})
    learn["signoff_record"] = restate_waivers(
        rec, waivers=waived, today=datetime.now(timezone.utc).date()
    )
    await db.generations.update_one({"id": gen_id}, {"$set": {"learning": learn}})
    out = learn["signoff_record"]
    await record_audit_event(
        db,
        action="signoff.waivers_restated",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        project_id=gen.get("project_id"),
        target_type="generation",
        target_id=gen_id,
        meta={"record_id": out.get("record_id"), "waiver_count": len(waived), "decision": (out.get("decision") or {}).get("status")},
    )
    return {
        "ok": True,
        "record_id": out.get("record_id"),
        "decision": (out.get("decision") or {}).get("status"),
        "conditions": (out.get("decision") or {}).get("conditions"),
        "blockers": (out.get("decision") or {}).get("blockers"),
    }


@api.post("/generations/{gen_id}/signoff-record/sign")
async def sign_generation_record(gen_id: str, inp: SignoffSignIn, user=Depends(get_current_user)):
    """Human acceptance + Ed25519 attestation. Does not upgrade an OSS run into vendor sign-off."""
    gen = await _load_gen_for_edit(gen_id, user)
    rec = await _generation_signoff_record(gen)
    if not rec:
        raise HTTPException(400, "No evidence record on this generation")
    who = (inp.signed_by or "").strip()
    if not who:
        raise HTTPException(400, "signed_by is required — an unnamed signature is worthless")
    decision = (rec.get("decision") or {}).get("status")
    if decision == "FAIL":
        raise HTTPException(
            400,
            "Refusing to sign a FAIL record. Clear the blockers or add valid waivers first.",
        )
    sim = rec.get("simulator") or {}
    learn = dict(gen.get("learning") or {})
    learn["signoff_record"] = sign_record(
        rec,
        signed_by=who,
        note=inp.note or "",
        signer_user_id=user.get("id"),
        signer_email=user.get("email"),
        signing_secret=_signoff_signing_secret(),
    )
    await db.generations.update_one({"id": gen_id}, {"$set": {"learning": learn}})
    await record_audit_event(
        db,
        action="signoff.record_signed",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        project_id=gen.get("project_id"),
        target_type="generation",
        target_id=gen_id,
        meta={
            "record_id": learn["signoff_record"].get("record_id"),
            "signed_by": who,
            "decision": decision,
            "tool_of_record": sim.get("is_tool_of_record"),
        },
    )
    return {
        "ok": True,
        "record_id": learn["signoff_record"].get("record_id"),
        "signed_by": who,
        "signer_email": user.get("email"),
        "crypto_scheme": (learn["signoff_record"].get("signature") or {}).get("scheme"),
        "decision": decision,
        "tool_of_record": sim.get("is_tool_of_record"),
        "warning": None
        if sim.get("is_tool_of_record")
        else (
            f"Signed on {sim.get('engine')} evidence. This is a ChipSutra internal "
            "acceptance, not a vendor tapeout sign-off."
        ),
    }


@api.get("/generations/{gen_id}/signoff-report.md")
async def generation_signoff_report(gen_id: str, user=Depends(get_current_user)):
    """Reviewer-facing markdown report derived from the evidence record."""
    gen = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not gen:
        raise HTTPException(404, "Generation not found")
    await require_project(gen["project_id"], user["id"], "viewer")
    rec = await _generation_signoff_record(gen)
    if not rec:
        raise HTTPException(404, "No evidence record on this generation")
    return Response(
        content=record_markdown(rec),
        media_type="text/markdown",
        headers={"Content-Disposition": 'attachment; filename="signoff_report.md"'},
    )

@api.get("/projects/{pid}/generations")
async def list_generations(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.generations, pid, user["id"], 200)


class GenerationFeedbackIn(BaseModel):
    rating: int  # 1 = thumbs up, -1 = thumbs down
    note: Optional[str] = ""
    # Engineer's corrected bench (optional). Becomes a human fail→fix pair the
    # model learns from — the strongest signal we have.
    corrected_output: Optional[str] = None


@api.post("/generations/{gen_id}/feedback")
async def generation_feedback(gen_id: str, inp: GenerationFeedbackIn, user=Depends(get_current_user)):
    if inp.rating not in (-1, 1):
        raise HTTPException(400, "rating must be 1 (up) or -1 (down)")
    gen = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not gen:
        raise HTTPException(404, "Generation not found")
    proj_doc = await require_project(gen["project_id"], user["id"], "editor")
    learn = dict(gen.get("learning") or {})
    auto = float(learn.get("auto_score") or 50.0)
    final = combine_with_feedback(auto, inp.rating)
    learn.update(
        {
            "user_rating": inp.rating,
            "user_note": (inp.note or "")[:500],
            "final_score": final,
            "rated_by": user["id"],
            "rated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    corrected = (inp.corrected_output or "").strip()
    if corrected and len(corrected) > 200_000:
        raise HTTPException(400, "corrected_output too large")
    fb_org = None
    if isinstance(proj_doc, dict) and proj_doc.get("org_id") and getattr(db, "orgs", None) is not None:
        fb_org = await db.orgs.find_one({"id": proj_doc["org_id"]}, {"_id": 0})
    if _learning_loops_enabled() and org_model.org_allows_learning(fb_org):
        try:
            record_feedback(
                generation_id=gen_id,
                rating=inp.rating,
                note=inp.note or "",
                user_id=user["id"],
                has_correction=bool(corrected),
            )
            if corrected and gen.get("module") == "testbench":
                _proto = learn.get("protocol_pack") or learn.get("protocol") or "generic"
                _fb_tenant = tenant_key(
                    org_id=proj_doc.get("org_id") if isinstance(proj_doc, dict) else None,
                    user_id=user["id"],
                )
                saved = record_failfix_pair(
                    generation_id=gen_id,
                    tenant_id=_fb_tenant,
                    dut_name=((learn.get("claim") or {}).get("benched_module") or ""),
                    protocol=str(_proto),
                    methodology=str(learn.get("tb_methodology") or learn.get("methodology") or "sv"),
                    stage="human",
                    before_sv=extract_sv(gen.get("output") or "") or (gen.get("output") or ""),
                    after_sv=extract_sv(corrected) or corrected,
                    errors=[(inp.note or "")[:300]] if inp.note else [],
                    category="human_correction",
                    fixed_by="human",
                    verified=None,
                )
                learn["human_correction"] = bool(saved)
        except Exception:
            logger.exception("learning feedback capture failed")
    await db.generations.update_one({"id": gen_id}, {"$set": {"learning": learn}})
    await db.kg_feedback.insert_one(
        {
            "id": str(uuid.uuid4()),
            "generation_id": gen_id,
            "project_id": gen["project_id"],
            "user_id": user["id"],
            "module": gen.get("module"),
            "rating": inp.rating,
            "note": (inp.note or "")[:500],
            "auto_score": auto,
            "final_score": final,
            "engine": gen.get("engine"),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return {"ok": True, "learning": learn}


class PromoteIn(BaseModel):
    corrected_output: Optional[str] = None
    note: Optional[str] = ""


@api.post("/generations/{gen_id}/promote")
async def promote_generation(gen_id: str, inp: PromoteIn, user=Depends(get_current_user)):
    """Save an unproven bench as a golden detector only if it kills a mutant."""
    gen = await db.generations.find_one({"id": gen_id}, {"_id": 0})
    if not gen:
        raise HTTPException(404, "Generation not found")
    _proj = await require_project(gen["project_id"], user["id"], "editor")
    if gen.get("module") != "testbench":
        raise HTTPException(400, "Only a testbench generation can be promoted")
    tb = (inp.corrected_output or gen.get("output") or "").strip()
    if not tb:
        raise HTTPException(400, "No testbench to promote")
    fdocs = []
    if gen.get("file_ids"):
        fdocs = await db.files.find(
            {"id": {"$in": gen["file_ids"]}, "project_id": gen["project_id"], "is_deleted": {"$ne": True}},
            {"_id": 0},
        ).to_list(20)
    if not fdocs:
        fdocs = await db.files.find(
            {
                "project_id": gen["project_id"],
                "is_deleted": {"$ne": True},
                "$or": [
                    {"ext": {"$in": ["v", "sv"]}},
                    {"original_filename": {"$regex": r"\.(v|sv)$", "$options": "i"}},
                ],
            },
            {"_id": 0},
        ).to_list(8)
    rtl_parts = [_get_file_text(f) for f in fdocs]
    rtl = "\n\n".join(t for t in rtl_parts if t)
    if not rtl.strip():
        raise HTTPException(400, "No RTL on this generation — cannot run a mutant kill")
    from tb_promote import try_promote

    learn = dict(gen.get("learning") or {})
    result = try_promote(
        rtl=rtl,
        tb_sv=tb,
        generation_id=gen_id,
        dut_name=((learn.get("claim") or {}).get("benched_module") or ""),
        protocol=str(learn.get("protocol_pack") or learn.get("protocol") or "generic"),
        note=inp.note or "",
        tenant=str(_proj.get("org_id") or _proj.get("user_id") or user["id"]),
    )
    learn["promote"] = {k: v for k, v in result.items() if k != "path"}
    await db.generations.update_one({"id": gen_id}, {"$set": {"learning": learn}})
    return result


@api.get("/kg/learning-score")
async def kg_learning_score(
    user=Depends(get_current_user),
    project_id: Optional[str] = None,
    limit: int = Query(50, ge=5, le=200),
):
    """Rate whether KG learning is improving from recent generations + feedback."""
    q: dict = {"status": "done", "module": "testbench"}
    if project_id:
        await require_project(project_id, user["id"], "viewer")
        q["project_id"] = project_id
    else:
        # All projects the user can access: owned + collab is heavy; scope to user's gens
        q["user_id"] = user["id"]
    docs = await db.generations.find(q, {"_id": 0, "learning": 1, "engine": 1, "created_at": 1, "module": 1}).sort(
        "created_at", -1
    ).to_list(limit)
    report = aggregate_learning_report(docs)
    report["scope"] = {"project_id": project_id, "user_id": user["id"], "limit": limit}
    return report


@api.get("/learning/status")
async def learning_loop_status(user=Depends(get_current_user)):
    """Model learning loops — reports reality, not configuration.

    `live` means the loop is enabled AND its store is writable AND it holds rows
    it can act on. A loop that is switched on but has never stored anything is
    `wired_no_data`, not `live`. A loop whose writes are failing is `broken`.
    Reporting an env flag as "live" is how a learning system dies unnoticed.
    """
    from learning_loop import learning_health

    st = _learning_status()
    enabled = _learning_loops_enabled()
    health = learning_health()
    st["enabled"] = enabled
    st["store"] = health
    rows = health.get("rows") or {}

    def _state(*, needs: int, capability: bool = False) -> str:
        if not enabled:
            return "disabled"
        if not health.get("writable"):
            return "broken"
        if capability:
            return "ready"
        return "live" if needs > 0 else "wired_no_data"

    st["loops"] = [
        {
            "id": "exemplar_memory",
            "name": "Exemplar memory (in-context)",
            "state": _state(needs=int(st.get("proven_benches") or 0) + int(st.get("rated_up") or 0)),
            "rows": int(st.get("proven_benches") or 0) + int(st.get("rated_up") or 0),
            "detail": (
                "Proven or engineer-approved benches are retrieved into the next prompt for the "
                "same DUT class. Needs at least one proven bench to do anything."
            ),
        },
        {
            "id": "failfix",
            "name": "Fail→fix pairs",
            "state": _state(needs=int(rows.get("failfix") or 0)),
            "rows": int(rows.get("failfix") or 0),
            "detail": "Every Verilator/sim repair and every engineer correction is stored as before→after evidence.",
        },
        {
            "id": "feedback",
            "name": "Engineer feedback",
            "state": _state(needs=int(rows.get("feedback") or 0)),
            "rows": int(rows.get("feedback") or 0),
            "detail": "Thumbs up/down steer exemplar selection; a corrected bench becomes a human fail→fix pair.",
        },
        {
            "id": "promote",
            "name": "Promote unproven → golden",
            "state": _state(needs=0, capability=True),
            "rows": None,
            "detail": "POST /generations/{id}/promote: a human-approved bench joins Band A only after it kills a mutant.",
        },
        {
            "id": "finetune",
            "name": "QLoRA fine-tune",
            "state": "collecting" if not (st.get("finetune") or {}).get("ready") else "ready",
            "rows": (st.get("finetune") or {}).get("pairs"),
            "detail": "Exported by scripts/learning_cycle.py when the threshold is met; trained offline (see LORA.md).",
        },
    ]
    # Back-compat: older UI reads `live`. Derive it from state so it stays honest.
    for lp in st["loops"]:
        lp["live"] = lp["state"] in ("live", "ready")
    st["training_happening"] = False
    st["truth"] = (
        "No weights are trained in this app. Learning is in-context (exemplars) plus stored "
        "evidence for a future QLoRA pass. If every loop reads wired_no_data, the system is "
        "recording nothing and cannot improve yet."
    )
    try:
        _card = MODELFILES_DIR / "learning" / "MODEL_CARD.md"
        st["model_card"] = str(_card) if _card.is_file() else None
    except Exception:
        st["model_card"] = None
    return st

# =========================
# Coverage parser (simple)
# =========================
@api.post("/coverage/parse")
async def parse_coverage(
    file: UploadFile = File(...),
    project_id: Optional[str] = Form(None),
    user=Depends(get_current_user),
):
    data = (await file.read()).decode("utf-8", errors="ignore")
    # Industry exports first (UCIS XML / IMC-URG / CSV), plain text report as the fallback.
    try:
        result = ucis_parse.detect_and_parse(data, file.filename or "")
    except ValueError:
        result = parse_text_report(data)
    if project_id:
        await require_project(project_id, user["id"], "editor")
        run_id = str(uuid.uuid4())
        doc = {
            "id": run_id,
            "project_id": project_id,
            "user_id": user["id"],
            "source": result.get("source", "text_report"),
            "detected": result.get("detected"),
            "filename": file.filename,
            "overall": result["overall"],
            "metrics": result["metrics"],
            "holes": result["holes"],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.coverage_runs.insert_one(doc)
        result["coverage_run_id"] = run_id
    return result


@api.get("/projects/{pid}/coverage")
async def list_coverage_runs(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.coverage_runs, pid, user["id"], 50)


@api.get("/projects/{pid}/coverage/trends")
async def coverage_trends(pid: str, limit: int = Query(30, ge=1, le=100), user=Depends(get_current_user)):
    await require_project(pid, user["id"], "viewer")
    docs = await db.coverage_runs.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(limit)
    return trend_points(docs, limit=limit)


class CoverageMergeIn(BaseModel):
    coverage_run_ids: List[str] = Field(default_factory=list)


@api.post("/projects/{pid}/coverage/merge")
async def coverage_merge(pid: str, inp: CoverageMergeIn, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "editor")
    ids = (inp.coverage_run_ids or [])[:20]
    if len(ids) < 2:
        raise HTTPException(400, "Provide at least two coverage_run_ids")
    docs = await db.coverage_runs.find(
        {"project_id": pid, "id": {"$in": ids}},
        {"_id": 0},
    ).to_list(20)
    if len(docs) < 2:
        raise HTTPException(404, "Need at least two persisted coverage runs")
    # Union merge: a point is covered if any run covered it (averaging under-reports).
    merged = merge_summary_points(docs)
    run_id = str(uuid.uuid4())
    doc = {
        "id": run_id,
        "project_id": pid,
        "user_id": user["id"],
        **merged,
        "source_ids": [d["id"] for d in docs],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.coverage_runs.insert_one(doc)
    merged["coverage_run_id"] = run_id
    return merged


async def _coverage_doc(pid: str, cov_id: str) -> dict:
    doc = await db.coverage_runs.find_one({"project_id": pid, "id": cov_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Coverage run not found")
    return doc


@api.get("/projects/{pid}/coverage/{cov_id}/holes")
async def coverage_holes(
    pid: str,
    cov_id: str,
    limit: int = Query(20, ge=1, le=200),
    user=Depends(get_current_user),
):
    await require_project(pid, user["id"], "viewer")
    doc = await _coverage_doc(pid, cov_id)
    return {"holes": rank_holes(doc, limit=limit)}


class CoverageClosureIn(BaseModel):
    rtl_file_ids: List[str] = Field(default_factory=list)
    top_module: Optional[str] = None
    limit: int = 12
    base_seed: int = 1
    max_cases: int = 6


@api.post("/projects/{pid}/coverage/{cov_id}/closure-plan")
async def coverage_closure_plan(pid: str, cov_id: str, inp: CoverageClosureIn, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "editor")
    doc = await _coverage_doc(pid, cov_id)
    rtl_names: List[str] = []
    if inp.rtl_file_ids:
        fdocs = await db.files.find(
            {"id": {"$in": inp.rtl_file_ids[:50]}, "project_id": pid, "is_deleted": {"$ne": True}},
            {"_id": 0},
        ).to_list(50)
        rtl_names = [f.get("original_filename") or f["id"] for f in fdocs]
    return {
        "coverage_run_id": cov_id,
        "prompt": build_closure_prompt(doc, rtl_names, top_module=inp.top_module, limit=inp.limit),
        "resim": suggest_resim_plan(doc, base_seed=inp.base_seed, max_cases=inp.max_cases),
        "rtl_names": rtl_names,
    }


class CoverageClosureStatusIn(BaseModel):
    before_id: str
    after_id: str


@api.post("/projects/{pid}/coverage/closure-status")
async def coverage_closure_status(pid: str, inp: CoverageClosureStatusIn, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "viewer")
    before = await _coverage_doc(pid, inp.before_id)
    after = await _coverage_doc(pid, inp.after_id)
    return closure_status(before, after)


class CoverageHoleSequenceIn(BaseModel):
    hole_name: str
    kind: Optional[str] = ""
    pct: Optional[float] = None
    dut: Optional[str] = None
    persist: bool = True


@api.post("/projects/{pid}/coverage/{cov_id}/hole-sequence")
async def coverage_hole_sequence(
    pid: str,
    cov_id: str,
    inp: CoverageHoleSequenceIn,
    user=Depends(get_current_user),
):
    """Named directed sequence for one ranked hole. No invented VIP pins."""
    await require_project(pid, user["id"], "editor")
    doc = await _coverage_doc(pid, cov_id)
    ranked = rank_holes(doc, limit=40)
    hole = next((h for h in ranked if str(h.get("name")) == inp.hole_name), None)
    if hole is None:
        hole = {"name": inp.hole_name, "kind": inp.kind or "", "pct": inp.pct}
    dut = (inp.dut or "").strip()
    ports: List[str] = []
    rtl_docs = await db.files.find(
        {"project_id": pid, "kind": "rtl", "is_deleted": {"$ne": True}},
        {"_id": 0},
    ).to_list(8)
    for fdoc in rtl_docs:
        text = _get_file_text(fdoc)
        mods = extract_modules(text) if text else []
        if mods:
            if not dut:
                dut = mods[0].get("name") or "dut"
            ports = [p.get("name") for p in (mods[0].get("ports") or []) if p.get("name")]
            break
    if not dut:
        gens = await db.generations.find(
            {"project_id": pid, "module": "testbench", "status": "done"},
            {"_id": 0, "learning": 1},
        ).sort("created_at", -1).to_list(1)
        dut = ((gens[0].get("learning") or {}).get("dut") if gens else None) or "dut"
    sv = render_hole_sequence(
        str(hole.get("name") or inp.hole_name),
        dut=dut,
        ports=ports,
        kind=str(hole.get("kind") or inp.kind or ""),
        pct=hole.get("pct") if hole.get("pct") is not None else inp.pct,
    )
    saved = None
    if inp.persist:
        hid = re.sub(r"[^A-Za-z0-9_]", "_", str(hole.get("name") or "hole"))[:40]
        filename = f"{dut}_close_{hid}.sv"
        saved = await _upsert_project_text_file(
            project_id=pid,
            filename=filename,
            content=sv,
            kind="tb",
        )
    return {
        "sv": sv,
        "hole": hole.get("name") or inp.hole_name,
        "dut": dut,
        "saved_file": (
            {"id": saved.get("id"), "name": saved.get("original_filename"), "kind": saved.get("kind")}
            if saved
            else None
        ),
    }


async def _latest_generation_text(pid: str, module: str) -> str:
    docs = await db.generations.find(
        {"project_id": pid, "module": module, "status": "done"},
        {"_id": 0, "output": 1},
    ).sort("created_at", -1).to_list(1)
    return (docs[0].get("output") or "") if docs else ""


@api.get("/projects/{pid}/traceability")
async def project_traceability(pid: str, user=Depends(get_current_user)):
    """Testplan ↔ TB / SVA / covergroup matrix from persisted generations."""
    await require_project(pid, user["id"], "viewer")
    testplan = await _latest_generation_text(pid, "testplan")
    tb = await _latest_generation_text(pid, "testbench")
    sva = await _latest_generation_text(pid, "assertions") or await _latest_generation_text(
        pid, "formal_hints"
    )
    cover = await _latest_generation_text(pid, "covergroups")
    if not any((testplan, tb, sva, cover)):
        fdocs = await db.files.find(
            {
                "project_id": pid,
                "is_deleted": {"$ne": True},
                "kind": {"$in": ["tb", "sva", "cover", "doc"]},
            },
            {"_id": 0},
        ).sort("created_at", -1).to_list(20)
        for f in fdocs:
            name = (f.get("original_filename") or "").lower()
            kind = f.get("kind")
            text = _get_file_text(f)
            if not text:
                continue
            if not tb and kind == "tb":
                tb = text
            elif not sva and kind == "sva":
                sva = text
            elif not cover and kind == "cover":
                cover = text
            elif not testplan and (kind == "doc" and "testplan" in name):
                testplan = text
    matrix = build_trace_matrix(testplan=testplan, tb=tb, sva=sva, covergroups=cover)
    matrix["sources"] = {
        "testplan": bool(testplan.strip()),
        "tb": bool(tb.strip()),
        "sva": bool(sva.strip()),
        "covergroups": bool(cover.strip()),
    }
    return matrix

# =========================
# VCD parser
# =========================
def _build_signal_hierarchy(signal_index: List[dict]) -> dict:
    root = {"name": "root", "path": "", "children": [], "signals": []}
    nodes = {"": root}
    for sig in signal_index:
        parts = sig["path"].split(".")
        scope_parts = parts[:-1]
        parent_path = ""
        for part in scope_parts:
            path = ".".join(filter(None, [parent_path, part]))
            if path not in nodes:
                node = {"name": part, "path": path, "children": [], "signals": []}
                nodes[parent_path]["children"].append(node)
                nodes[path] = node
            parent_path = path
        nodes[parent_path]["signals"].append(sig)
    return root


def parse_vcd(
    text: str,
    max_signals: int = 512,
    max_events: int = 50000,
    selected_signal_ids: Optional[List[str]] = None,
    t0: Optional[int] = None,
    t1: Optional[int] = None,
    max_tracks: int = 64,
    max_steps: int = 1000,
) -> dict:
    lines = text.splitlines()
    signals = {}  # id -> {name, width}
    order = []
    timescale = "1ns"
    current_scope = []
    i = 0
    in_header = True
    time_events = []  # list of (time, id, value)
    current_time = 0

    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line:
            continue
        if line.startswith("$timescale"):
            # read until $end
            buf = []
            while i < len(lines) and "$end" not in line:
                line = lines[i].strip(); i += 1
                buf.append(line)
            timescale = " ".join(buf).replace("$end", "").strip() or timescale
            continue
        if line.startswith("$scope"):
            parts = line.split()
            if len(parts) >= 3:
                current_scope.append(parts[2])
            continue
        if line.startswith("$upscope"):
            if current_scope:
                current_scope.pop()
            continue
        if line.startswith("$var"):
            parts = line.split()
            # $var wire 1 ! clk $end
            if len(parts) >= 5:
                width = int(parts[2]) if parts[2].isdigit() else 1
                sid = parts[3]
                name = parts[4]
                full = ".".join(current_scope + [name]) if current_scope else name
                if sid not in signals and len(signals) < max_signals:
                    signals[sid] = {"name": full, "width": width}
                    order.append(sid)
            continue
        if line.startswith("$enddefinitions"):
            in_header = False
            continue
        if line.startswith("#"):
            try:
                current_time = int(line[1:])
            except Exception:
                pass
            continue
        if not in_header and line and not line.startswith("$"):
            # value change
            if line[0] in ("0", "1", "x", "z", "X", "Z"):
                val = line[0]
                sid = line[1:]
                if sid in signals and len(time_events) < max_events:
                    time_events.append((current_time, sid, val))
            elif line[0] in ("b", "B"):
                # bit vector
                parts = line.split()
                if len(parts) >= 2:
                    val = parts[0][1:]
                    sid = parts[1]
                    if sid in signals and len(time_events) < max_events:
                        time_events.append((current_time, sid, val))

    # Build timeline per signal
    all_times = sorted({t for t, _, _ in time_events})
    if t0 is not None:
        all_times = [t for t in all_times if t >= t0]
    if t1 is not None:
        all_times = [t for t in all_times if t <= t1]
    truncated = len(all_times) > max_steps or len(time_events) >= max_events
    if len(all_times) > max_steps:
        # Uniformly sample large VCDs instead of silently showing only the start.
        step = max(1, len(all_times) // max_steps)
        times = all_times[::step][:max_steps]
    else:
        times = all_times
    render_order = [sid for sid in (selected_signal_ids or order) if sid in signals][:max_tracks]
    # Compute value at each time step by iterating events
    last = {sid: "x" for sid in render_order}
    events_by_time = {}
    for t, sid, v in time_events:
        events_by_time.setdefault(t, []).append((sid, v))
    tracks = []
    for sid in render_order:
        row = []
        for t in times:
            if t in events_by_time:
                for esid, ev in events_by_time[t]:
                    if esid == sid:
                        last[sid] = ev
            row.append(last[sid])
        tracks.append({"id": sid, "name": signals[sid]["name"], "width": signals[sid]["width"], "values": row})
    signal_index = [
        {"id": sid, "path": signals[sid]["name"], "name": signals[sid]["name"].split(".")[-1], "width": signals[sid]["width"]}
        for sid in order
    ]
    return {
        "timescale": timescale,
        "times": times,
        "tracks": tracks,
        "signal_count": len(order),
        "signal_index": signal_index,
        "hierarchy": _build_signal_hierarchy(signal_index),
        "t_min": all_times[0] if all_times else 0,
        "t_max": all_times[-1] if all_times else 0,
        "truncated": truncated,
    }

def _vcd_text_from_waveform(data: bytes, filename: str = "waveform") -> str:
    """VCD text from raw waveform bytes. FST is converted via fst2vcd; VCD passes through."""
    if sniff_waveform_format(data) != "fst":
        return data.decode("utf-8", errors="ignore")
    safe = re.sub(r"[^A-Za-z0-9_.\-]", "_", filename or "waveform") or "waveform"
    if not safe.lower().endswith(".fst"):
        safe += ".fst"
    with tempfile.TemporaryDirectory(prefix="chipsutra_fst_") as tmp:
        src = os.path.join(tmp, safe)
        with open(src, "wb") as fh:
            fh.write(data)
        res = ensure_vcd(src, out_dir=tmp)
        if not res.get("ok"):
            raise HTTPException(400, res.get("note") or "FST waveform could not be converted to VCD")
        with open(res["vcd_path"], encoding="utf-8", errors="ignore") as fh:
            return fh.read()


@api.post("/waveform/parse")
async def parse_waveform(file: UploadFile = File(...), user=Depends(get_current_user)):
    data = _vcd_text_from_waveform(await file.read(), file.filename or "waveform")
    try:
        result = parse_vcd(data)
    except Exception as e:
        raise HTTPException(400, f"Invalid VCD: {e}")
    return result


class WaveformProjectIn(BaseModel):
    project_id: str
    file_id: str
    signal_ids: Optional[List[str]] = None
    t0: Optional[int] = None
    t1: Optional[int] = None


@api.post("/waveform/parse-project")
async def parse_project_waveform(inp: WaveformProjectIn, user=Depends(get_current_user)):
    await require_project(inp.project_id, user["id"], "viewer")
    f = await db.files.find_one(
        {"id": inp.file_id, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
        {"_id": 0},
    )
    if not f:
        raise HTTPException(404, "VCD file not found")
    raw = _get_file_bytes(f)
    if sniff_waveform_format(raw) == "fst":
        text = _vcd_text_from_waveform(raw, f.get("original_filename") or "waveform")
    else:
        text = _get_file_text(f)
    if not text:
        raise HTTPException(400, "VCD file is empty or unreadable")
    try:
        return parse_vcd(
            text,
            selected_signal_ids=inp.signal_ids,
            t0=inp.t0,
            t1=inp.t1,
        )
    except Exception as e:
        raise HTTPException(400, f"Invalid VCD: {e}")

# =========================
# Verilator simulation
# =========================
import tempfile

VERILATOR_BIN = find_tool("verilator")

class SimulateIn(BaseModel):
    project_id: str
    rtl_file_ids: List[str] = []
    tb_file_id: Optional[str] = None
    top_module: Optional[str] = None
    mode: str = "lint"  # lint | run
    sim_time_ns: int = 1000  # for run mode
    seed: Optional[int] = None
    coverage: bool = False  # Verilator --coverage when running
    use_lint_policy: bool = True


async def _project_lint_policy(project_id: str) -> dict:
    f = await db.files.find_one(
        {
            "project_id": project_id,
            "original_filename": "chipsutra.lint.json",
            "is_deleted": {"$ne": True},
        },
        {"_id": 0},
    )
    if not f:
        return parse_policy("{}")
    try:
        return parse_policy(_get_file_text(f))
    except Exception as e:
        raise HTTPException(400, f"Invalid chipsutra.lint.json: {e}")

def _extract_top_module(sv_text: str) -> Optional[str]:
    m = re.search(r"\bmodule\s+([A-Za-z_]\w*)", sv_text or "")
    return m.group(1) if m else None

async def _stream_with_timeout(proc, timeout_s: float):
    """Yield (line, elapsed) from proc.stdout until process ends or timeout."""
    import time as _t
    start = _t.time()
    while True:
        remaining = timeout_s - (_t.time() - start)
        if remaining <= 0:
            proc.kill()
            yield (b"__TIMEOUT__", True)
            return
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=remaining)
        except asyncio.TimeoutError:
            proc.kill()
            yield (b"__TIMEOUT__", True)
            return
        if not line:
            return
        yield (line, False)


_SYNTH_ARTIFACTS = ("synth.json", "synth_netlist.v")
_COMPUTE_BUSY_MSG = (
    "EDA compute is busy (per-user job limit or a full queue). Retry in a few seconds."
)
_LLM_BUSY_MSG = (
    "Generation compute is busy (per-user job limit or a full queue). Retry in a few seconds."
)


def _generation_error(exc: BaseException) -> str:
    """Client text for a failed generation; the traceback goes to the server log."""
    if isinstance(exc, OllamaBusyError):
        logger.warning("Generation LLM busy")
        return (
            "ChipSutra-VLSI is currently busy serving another request — "
            "please retry in a moment."
        )
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        logger.warning("Generation timed out", exc_info=exc)
        return "Generation timed out: the model did not answer in time. Retry, or pick a smaller model."
    return public_error(exc, "Generation", log=logger)


class RunInputError(PublicError, RuntimeError):
    """An EDA run failed for a reason ChipSutra wrote itself (missing files, no top). Safe to show."""


def _client_error(exc: BaseException, ctx: str) -> str:
    """Text for a failed run step that is safe to stream to the client.

    Authored `RunInputError` text is shown as is. Other exceptions are logged
    server-side and the client gets a generic note with the log reference.
    """
    if isinstance(exc, PublicError):
        return f"{ctx}: {exc.public}"
    return public_error(exc, ctx, log=logger)


def _level_error_colon(line: str) -> str:
    return "error" if "error:" in line.lower() else "info"


def _level_error_word(line: str) -> str:
    return "error" if "error" in line.lower() else "info"


def _level_verilator_build(line: str) -> str:
    low = line.lower()
    if "%Error" in line or "error:" in low:
        return "error"
    return "warn" if "%Warning" in line or "warning:" in low else "info"


def _level_verilator_lint(line: str) -> str:
    return "error" if "%Error" in line else ("warn" if "%Warning" in line else "info")


def _level_info(_line: str) -> str:
    return "info"


class _ToolRun:
    """One sandboxed EDA process whose stdout+stderr is streamed as SSE log frames.

    Each non-empty output line goes to `logs` (the run document log) and `lines`.
    On timeout the process is killed, `timeout_msg` is logged, and `timed_out` is set.
    """

    def __init__(
        self,
        cmd: List[str],
        *,
        cwd: str,
        logs: List[str],
        timeout_s: float,
        timeout_msg: str,
        level_of: Callable[[str], str] = _level_error_colon,
        env: Optional[dict] = None,
        emit: bool = True,
    ):
        self.cmd = list(cmd)
        self.cwd = cwd
        self.logs = logs
        self.timeout_s = timeout_s
        self.timeout_msg = timeout_msg
        self.level_of = level_of
        self.env = env
        self.emit = emit
        self.lines: List[str] = []
        self.rc: Optional[int] = None
        self.timed_out = False

    async def events(self):
        proc = await sandboxed_exec(
            *self.cmd,
            cwd=self.cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self.env,
        )
        assert proc.stdout is not None
        async for raw, timed_out in _stream_with_timeout(proc, self.timeout_s):
            if timed_out:
                self.timed_out = True
                self.logs.append(self.timeout_msg)
                if self.emit:
                    yield _sse_log(self.timeout_msg, "error")
                break
            line = raw.decode("utf-8", errors="ignore").rstrip()
            if not line:
                continue
            self.lines.append(line)
            self.logs.append(line)
            if self.emit:
                yield _sse_log(line, self.level_of(line))
        self.rc = await proc.wait()

    async def run(self) -> int:
        """Run to completion without streaming."""
        async for _ in self.events():
            pass
        return self.rc if self.rc is not None else -1


def _eda_stream(evgen, *, user_id: str, coll, run_id: str, id_key: str) -> StreamingResponse:
    """SSE response holding one `eda` compute slot for the whole run."""

    async def guarded():
        try:
            async with acquire_compute_slot("eda", user_id=user_id):
                async for frame in evgen():
                    yield frame
        except ComputeBusyError as busy:
            logger.info("eda compute busy for %s: %s", user_id, busy)
            await coll.update_one({"id": run_id}, {"$set": {"status": "error", "log": _COMPUTE_BUSY_MSG}})
            yield _sse_log(_COMPUTE_BUSY_MSG, "error")
            yield _sse({"type": "done", "status": "error", id_key: run_id})

    return StreamingResponse(guarded(), media_type="text/event-stream", headers=_SSE_HEADERS)


async def _artifact_events(project_id: str, work_dir: str, names: Sequence[str], artifact_ids: List[str]):
    """Persist tool outputs that exist in work_dir as project artifacts; yield one SSE frame each."""
    for art_name in names:
        art_path = os.path.join(work_dir, art_name)
        if not os.path.isfile(art_path):
            continue
        with open(art_path, encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
        saved = await _persist_project_text_file(
            project_id=project_id,
            filename=art_name,
            content=text,
            kind="artifact",
            content_type="application/json" if art_name.endswith(".json") else "text/plain",
        )
        artifact_ids.append(saved["id"])
        yield _sse({"type": "artifact", "file_id": saved["id"], "filename": saved["original_filename"]})


async def _recent_runs(coll, pid: str, user_id: str, limit: int = 30) -> List[dict]:
    await require_project(pid, user_id, "viewer")
    return await coll.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(limit)


async def _write_files_to_dir(file_ids: List[str], project_id: str, work_dir: str) -> List[str]:
    """Fetch RTL/TB files and write them to work_dir. Return list of local paths."""
    if not file_ids:
        return []
    fdocs = await db.files.find({"id": {"$in": file_ids}, "project_id": project_id, "is_deleted": {"$ne": True}}, {"_id": 0}).to_list(50)
    return [path for path, _ in _write_file_docs(fdocs, work_dir)]


def _write_file_docs(fdocs: Sequence[dict], work_dir: str) -> List[tuple]:
    """Write non-empty project files into work_dir as .v/.sv. Return (path, text) pairs."""
    out = []
    for f in fdocs:
        content = _get_file_text(f)
        if not content:
            continue
        local_name = re.sub(r"[^A-Za-z0-9_.\-]", "_", f["original_filename"])
        # Verilator wants .sv / .v extensions
        if not local_name.endswith((".v", ".sv")):
            local_name += ".sv"
        p = os.path.join(work_dir, local_name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
        out.append((p, content))
    return out

@api.post("/simulate/stream")
async def simulate_stream(inp: SimulateIn, user=Depends(get_current_user)):
    await require_project(inp.project_id, user["id"], "editor")

    all_ids = list(inp.rtl_file_ids)
    if inp.tb_file_id and inp.tb_file_id not in all_ids:
        all_ids.append(inp.tb_file_id)
    if not all_ids:
        raise HTTPException(400, "Provide at least one RTL/TB file")

    sim_id = str(uuid.uuid4())
    sim_doc = {
        "id": sim_id,
        "project_id": inp.project_id,
        "user_id": user["id"],
        "engine": "verilator" if VERILATOR_BIN else "mock",
        "file_ids": all_ids,
        "top_module": inp.top_module,
        "mode": inp.mode,
        "seed": inp.seed,
        "coverage": bool(inp.coverage),
        "status": "streaming",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.simulations.insert_one(sim_doc)

    async def evgen():
        log_lines = []
        def log(line: str, level: str = "info"):
            log_lines.append(line)
            return _sse_log(line, level)

        from commercial_sim_pack import looks_like_uvm, uvm_refuse_message, uvm_test_name

        tb_blob = ""
        fdocs = await db.files.find(
            {"id": {"$in": all_ids}, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
            {"_id": 0},
        ).to_list(50)
        for f in fdocs:
            body = _get_file_text(f)
            if inp.tb_file_id and f.get("id") == inp.tb_file_id:
                tb_blob = body
                break
            if looks_like_uvm(body):
                tb_blob = body
        if looks_like_uvm(tb_blob):
            test = uvm_test_name(tb_blob)
            await db.simulations.update_one(
                {"id": sim_id},
                {"$set": {"status": "export", "engine": "vendor_export", "logs": [uvm_refuse_message(test)]}},
            )
            yield _sse({'type':'meta','simulation_id': sim_id, 'engine': 'vendor_export'})
            yield log(uvm_refuse_message(test), "warn")
            yield log("Use Export vendor pack in Simulate for filelist + Questa/VCS/Xcelium scripts.", "info")
            yield _sse({'type':'vendor_pack','test': test, 'simulation_id': sim_id})
            yield _sse({'type':'done','simulation_id': sim_id, 'status': 'export', 'engine': 'vendor_export'})
            return

        yield _sse({'type':'meta','simulation_id': sim_id, 'engine': sim_doc['engine']})

        if not VERILATOR_BIN:
            if REFUSE_MOCK_SIM:
                yield log(
                    "[error] Verilator not installed — refusing mock PASS "
                    "(set CHIPSUTRA_REFUSE_MOCK_SIM=false for lab demos only)",
                    "error",
                )
                status = "error"
                await db.simulations.update_one(
                    {"id": sim_id},
                    {"$set": {"status": status, "engine": "unavailable", "logs": log_lines}},
                )
                yield _sse({'type':'done','simulation_id': sim_id, 'status': status, 'engine': 'unavailable'})
                return
            # MOCK fallback (lab / demos only)
            yield log("[mock] Verilator not available in this environment", "warn")
            yield log("[mock] Parsing RTL files ...")
            await asyncio.sleep(0.2)
            fdocs = await db.files.find({"id": {"$in": all_ids}, "project_id": inp.project_id, "is_deleted": {"$ne": True}}, {"_id": 0}).to_list(50)
            for f in fdocs:
                yield log(f"[mock] parsed {f['original_filename']} ({f.get('size',0)} bytes)")
                await asyncio.sleep(0.15)
            yield log("[mock] Elaborating design hierarchy ...")
            await asyncio.sleep(0.3)
            yield log("[mock] Compiling C++ testbench harness ...")
            await asyncio.sleep(0.3)
            yield log("[mock] Running simulation for 1000 ns ...")
            await asyncio.sleep(0.4)
            yield log("[mock] Simulation complete. 0 errors, 0 warnings.", "success")
            status = "done"
        else:
            with tempfile.TemporaryDirectory(prefix="chipsutra_sim_") as tmp:
                try:
                    yield log(f"[verilator] work dir: {tmp}")
                    written = await _write_files_to_dir(all_ids, inp.project_id, tmp)
                    if not written:
                        yield log("[verilator] no readable RTL files", "error")
                        status = "error"
                    else:
                        for p in written:
                            yield log(f"[verilator] source: {os.path.basename(p)}")

                        top = inp.top_module
                        if not top:
                            # try TB first
                            probe = None
                            if inp.tb_file_id:
                                for p in written:
                                    if inp.tb_file_id in p:
                                        probe = p; break
                            probe = probe or written[-1]
                            with open(probe) as fh:
                                top = _extract_top_module(fh.read())
                        if not top:
                            yield log("[verilator] could not detect top module. Pass top_module explicitly.", "error")
                            status = "error"
                        else:
                            yield log(f"[verilator] top module: {top}")
                            vcd_path = None
                            if inp.mode == "run":
                                # Compile + run: needs a testbench with $dumpfile/$dumpvars or auto-inject a main
                                # We will inject a C++ main and let $dumpfile/$dumpvars trigger VCD, else fall back to lint
                                exe_name = f"V{top}"
                                cmd = [VERILATOR_BIN, "--cc", "--exe", "--build",
                                       "-Wno-fatal", "--trace", "--timing",
                                       "--top-module", top,
                                       "--Mdir", "obj_dir"]
                                if inp.coverage:
                                    cmd += ["--coverage-line", "--coverage-toggle"]
                                cmd += [os.path.basename(p) for p in written]
                                # Provide a minimal main if testbench has no $finish — we still need main.cpp
                                main_cpp = os.path.join(tmp, "sim_main.cpp")
                                seed_line = f"    srand({int(inp.seed)});\n" if inp.seed is not None else ""
                                coverage_include = "#include <verilated_cov.h>\n" if inp.coverage else ""
                                coverage_write = '    VerilatedCov::write("coverage.dat");\n' if inp.coverage else ""
                                with open(main_cpp, "w") as fh:
                                    fh.write(f"""
#include <verilated.h>
#include <verilated_vcd_c.h>
{coverage_include}#include <cstdlib>
#include "V{top}.h"
int main(int argc, char** argv) {{
    Verilated::commandArgs(argc, argv);
{seed_line}    V{top}* top = new V{top};
    Verilated::traceEverOn(true);
    VerilatedVcdC* tfp = new VerilatedVcdC;
    top->trace(tfp, 99);
    tfp->open("dump.vcd");
    vluint64_t t = 0;
    while (t < {max(50, inp.sim_time_ns)} && !Verilated::gotFinish()) {{
        top->eval();
        tfp->dump(t);
        t++;
    }}
    tfp->close();
    top->final();
{coverage_write}    delete top;
    return 0;
}}
""")
                                cmd.append(os.path.basename(main_cpp))
                                manifest = build_manifest(
                                    engine="verilator",
                                    mode="run",
                                    command=cmd,
                                    top_module=top,
                                    file_hashes=sha256_paths(written),
                                    extra={"seed": inp.seed, "coverage": inp.coverage, "sim_time_ns": inp.sim_time_ns},
                                )
                                await db.simulations.update_one({"id": sim_id}, {"$set": {"manifest": manifest}})
                                yield log(f"$ {' '.join(cmd)}")
                                yield log(f"[manifest] tools: {manifest.get('tool_versions', {})}")
                                try:
                                    build = _ToolRun(
                                        cmd, cwd=tmp, logs=log_lines, timeout_s=60.0,
                                        timeout_msg="[verilator] compile timed out after 60s",
                                        level_of=_level_verilator_build,
                                    )
                                    async for frame in build.events():
                                        yield frame
                                    rc = build.rc
                                    if rc == 0 and not build.timed_out:
                                        # Run the built executable
                                        exe_path = os.path.join(tmp, "obj_dir", exe_name)
                                        if os.name == "nt" and os.path.exists(exe_path + ".exe"):
                                            exe_path += ".exe"
                                        if os.path.exists(exe_path):
                                            yield log(f"$ ./obj_dir/{exe_name}")
                                            sim_run = _ToolRun(
                                                [exe_path], cwd=tmp, logs=log_lines, timeout_s=30.0,
                                                timeout_msg="[verilator] runtime exceeded 30s",
                                                level_of=_level_info,
                                            )
                                            async for frame in sim_run.events():
                                                yield frame
                                            vcd_file = os.path.join(tmp, "dump.vcd")
                                            if os.path.exists(vcd_file) and os.path.getsize(vcd_file) > 0:
                                                # Store the waveform as a project file. Size is checked BEFORE reading it so a
                                                # runaway dump cannot exhaust API memory; the read itself runs off the event loop.
                                                vcd_name = f"sim_{top}_{sim_id[:8]}.vcd"
                                                _vcd_size = os.path.getsize(vcd_file)
                                                if waveform_too_large(_vcd_size):
                                                    yield log(
                                                        f"[verilator] waveform is {_vcd_size // (1024 * 1024)} MB, over the "
                                                        f"{max_waveform_bytes() // (1024 * 1024)} MB limit (CHIPSUTRA_MAX_WAVEFORM_MB); not stored. "
                                                        "Dump fewer signals or shorten the run.",
                                                        "warn",
                                                    )
                                                else:
                                                    vcd_bytes = await asyncio.to_thread(Path(vcd_file).read_bytes)
                                                    new_fid, _wf_warn = await _store_waveform(inp.project_id, vcd_name, vcd_bytes)
                                                    if new_fid:
                                                        vcd_path = new_fid
                                                        yield log(f"[verilator] ✓ simulation complete. VCD saved as {vcd_name}", "success")
                                                    else:
                                                        yield log(f"[verilator] {_wf_warn}", "warn")
                                            else:
                                                yield log("[verilator] simulation ran but no VCD was produced (add $dumpfile/$dumpvars in TB)", "warn")
                                            if inp.coverage:
                                                cov = summarize_coverage_dat(tmp)
                                                if cov:
                                                    cov_id = str(uuid.uuid4())
                                                    await db.coverage_runs.insert_one({
                                                        "id": cov_id,
                                                        "project_id": inp.project_id,
                                                        "user_id": user["id"],
                                                        "simulation_id": sim_id,
                                                        "source": cov.get("source", "verilator"),
                                                        "overall": cov.get("overall", 0),
                                                        "metrics": cov.get("metrics", []),
                                                        "holes": cov.get("holes", []),
                                                        "created_at": datetime.now(timezone.utc).isoformat(),
                                                    })
                                                    await db.simulations.update_one(
                                                        {"id": sim_id},
                                                        {"$set": {"coverage_run_id": cov_id, "coverage_summary": {
                                                            "overall": cov.get("overall"),
                                                            "count": cov.get("count"),
                                                            "source": cov.get("source"),
                                                        }}},
                                                    )
                                                    yield log(
                                                        f"[coverage] overall={cov.get('overall')}% holes={len(cov.get('holes') or [])} (run {cov_id[:8]})",
                                                        "success",
                                                    )
                                                    yield _sse({'type':'coverage','coverage_run_id': cov_id, 'overall': cov.get('overall'), 'holes': cov.get('holes', [])[:20]})
                                                else:
                                                    yield log("[coverage] enabled but no coverage.dat found", "warn")
                                            status = "done"
                                        else:
                                            yield log("[verilator] executable not found after build", "error")
                                            status = "error"
                                    else:
                                        yield log(f"[verilator] build failed with exit code {rc}", "error")
                                        status = "error"
                                except Exception as e:
                                    yield log(_client_error(e, "[verilator] execution error"), "error")
                                    status = "error"
                            else:
                                # Lint-only mode
                                cmd = [VERILATOR_BIN, "--lint-only", "-Wno-fatal", "--top-module", top] + [os.path.basename(p) for p in written]
                                manifest = build_manifest(
                                    engine="verilator",
                                    mode="lint",
                                    command=cmd,
                                    top_module=top,
                                    file_hashes=sha256_paths(written),
                                )
                                await db.simulations.update_one({"id": sim_id}, {"$set": {"manifest": manifest}})
                                yield log(f"$ {' '.join(cmd)}")
                                try:
                                    lint = _ToolRun(
                                        cmd, cwd=tmp, logs=log_lines, timeout_s=60.0,
                                        timeout_msg="[verilator] lint timed out after 60s",
                                        level_of=_level_verilator_lint,
                                    )
                                    async for frame in lint.events():
                                        yield frame
                                    rc = lint.rc
                                    findings = parse_verilator_findings("\n".join(log_lines))
                                    policy = await _project_lint_policy(inp.project_id) if inp.use_lint_policy else parse_policy("{}")
                                    lint_report = apply_lint_policy(findings, policy)
                                    await db.simulations.update_one(
                                        {"id": sim_id},
                                        {"$set": {"lint_report": lint_report}},
                                    )
                                    yield _sse({'type':'lint_report', **lint_report})
                                    if rc == 0 and lint_report["gate_ok"]:
                                        yield log("[verilator] ✓ lint passed. Design is well-formed.", "success")
                                        status = "done"
                                    elif rc == 0:
                                        yield log(
                                            f"[lint-policy] gate failed: {lint_report['counts']['blocking']} blocking finding(s)",
                                            "error",
                                        )
                                        status = "error"
                                    else:
                                        yield log(f"[verilator] finished with exit code {rc}", "error")
                                        status = "error"
                                except Exception as e:
                                    yield log(_client_error(e, "[verilator] execution error"), "error")
                                    status = "error"
                except Exception as e:
                    yield log(_client_error(e, "[verilator] fatal"), "error")
                    status = "error"

        await db.simulations.update_one({"id": sim_id}, {"$set": {"status": status, "log": "\n".join(log_lines), "vcd_file_id": (locals().get('vcd_path')), "mode": inp.mode, "completed_at": datetime.now(timezone.utc).isoformat()}})
        yield _sse({'type': 'done', 'status': status, 'simulation_id': sim_id, 'vcd_file_id': locals().get('vcd_path')})

    return _eda_stream(evgen, user_id=user["id"], coll=db.simulations, run_id=sim_id, id_key="simulation_id")

@api.get("/projects/{pid}/simulations")
async def list_simulations(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.simulations, pid, user["id"], 50)


TOOL_LOG_MAX_CHARS = 8000

@api.get("/projects/{pid}/latest-tool-log")
async def latest_tool_log(pid: str, user=Depends(get_current_user)):
    """Tail of the newest simulation/lint log so Generate can auto-fill tool_log."""
    await require_project(pid, user["id"], "viewer")
    doc = await db.simulations.find_one(
        {"project_id": pid, "log": {"$nin": [None, ""]}},
        {"_id": 0},
        sort=[("created_at", -1)],
    )
    if not doc:
        return {"tool_log": None, "simulation_id": None, "status": None, "created_at": None}
    log = doc.get("log") or ""
    return {
        "tool_log": log[-TOOL_LOG_MAX_CHARS:],
        "simulation_id": doc.get("id"),
        "status": doc.get("status"),
        "created_at": doc.get("created_at"),
        "truncated": len(log) > TOOL_LOG_MAX_CHARS,
    }


# =========================
# Seeded regression matrix
# =========================
class RegressionCase(BaseModel):
    name: str
    rtl_file_ids: List[str] = Field(default_factory=list)
    tb_file_id: Optional[str] = None
    top_module: Optional[str] = None
    mode: str = "run"  # lint | run
    sim_time_ns: int = 1000
    seeds: List[int] = Field(default_factory=list)
    coverage: bool = False


class RegressionIn(BaseModel):
    project_id: str
    cases: List[RegressionCase] = Field(default_factory=list)
    stop_on_fail: bool = False
    max_workers: int = 1


def _expand_regression_cases(cases: List[RegressionCase]) -> List[tuple]:
    cells: List[tuple] = []
    for case in cases:
        for seed in (case.seeds or [None]):
            cells.append((case, seed))
    return cells


async def _run_regression_cell(
    *,
    index: int,
    case: RegressionCase,
    seed: Optional[int],
    project_id: str,
    user_id: str,
    regression_id: str,
) -> dict:
    sim_id = str(uuid.uuid4())
    all_ids = list(case.rtl_file_ids)
    if case.tb_file_id and case.tb_file_id not in all_ids:
        all_ids.append(case.tb_file_id)
    cell = {
        "index": index,
        "name": case.name,
        "seed": seed,
        "simulation_id": sim_id,
        "status": "error",
    }
    logs: List[str] = []
    engine = "verilator" if VERILATOR_BIN else "mock"
    await db.simulations.insert_one(
        {
            "id": sim_id,
            "regression_id": regression_id,
            "project_id": project_id,
            "user_id": user_id,
            "engine": engine,
            "file_ids": all_ids,
            "top_module": case.top_module,
            "mode": case.mode,
            "seed": seed,
            "status": "streaming",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    if not all_ids:
        logs.append("No RTL/TB files supplied")
    elif not VERILATOR_BIN:
        logs.append("[mock] Verilator unavailable; regression cell not executed")
        cell["status"] = "mock"
    else:
        with tempfile.TemporaryDirectory(prefix="chipsutra_reg_") as tmp:
            try:
                written = await _write_files_to_dir(all_ids, project_id, tmp)
                top = case.top_module
                if not top and written:
                    with open(written[0], encoding="utf-8", errors="ignore") as fh:
                        top = _extract_top_module(fh.read())
                if not top:
                    raise RunInputError("top module not detected")
                basenames = [os.path.basename(p) for p in written]
                if case.mode == "lint":
                    cmd = [VERILATOR_BIN, "--lint-only", "-Wno-fatal", "--top-module", top] + basenames
                else:
                    main_cpp = os.path.join(tmp, "reg_main.cpp")
                    seed_line = f"srand({int(seed)});" if seed is not None else ""
                    coverage_include = "#include <verilated_cov.h>\n" if case.coverage else ""
                    coverage_write = '  VerilatedCov::write("coverage.dat");\n' if case.coverage else ""
                    with open(main_cpp, "w", encoding="utf-8") as fh:
                        fh.write(
                            f"""#include <verilated.h>
{coverage_include}#include <cstdlib>
#include "V{top}.h"
int main(int argc, char** argv) {{
  Verilated::commandArgs(argc, argv); {seed_line}
  V{top} dut;
  for (vluint64_t t = 0; t < {max(50, case.sim_time_ns)} && !Verilated::gotFinish(); ++t) dut.eval();
  dut.final();
{coverage_write}  return 0;
}}
"""
                        )
                    cmd = [
                        VERILATOR_BIN,
                        "--cc",
                        "--exe",
                        "--build",
                        "-Wno-fatal",
                        "--timing",
                        "--top-module",
                        top,
                        "--Mdir",
                        "obj_dir",
                    ]
                    if case.coverage:
                        cmd += ["--coverage-line", "--coverage-toggle"]
                    cmd += basenames + [os.path.basename(main_cpp)]
                manifest = build_manifest(
                    engine="verilator",
                    mode=case.mode,
                    command=cmd,
                    top_module=top,
                    file_hashes=sha256_paths(written),
                    extra={"seed": seed, "regression_id": regression_id},
                )
                rc = await _ToolRun(
                    cmd, cwd=tmp, logs=logs, timeout_s=90.0,
                    timeout_msg="Regression cell timed out", emit=False,
                ).run()
                if rc == 0 and case.mode == "run":
                    exe = os.path.join(tmp, "obj_dir", f"V{top}")
                    if os.name == "nt":
                        exe_win = exe + ".exe"
                        if os.path.exists(exe_win):
                            exe = exe_win
                    rc = await _ToolRun(
                        [exe], cwd=tmp, logs=logs, timeout_s=30.0,
                        timeout_msg="Regression cell runtime exceeded 30s", emit=False,
                    ).run()
                    if case.coverage:
                        cov = summarize_coverage_dat(tmp)
                        if cov:
                            cov_id = str(uuid.uuid4())
                            await db.coverage_runs.insert_one(
                                {
                                    "id": cov_id,
                                    "project_id": project_id,
                                    "user_id": user_id,
                                    "simulation_id": sim_id,
                                    "regression_id": regression_id,
                                    **cov,
                                    "created_at": datetime.now(timezone.utc).isoformat(),
                                }
                            )
                            cell["coverage_run_id"] = cov_id
                            cell["coverage_overall"] = cov.get("overall")
                            await db.simulations.update_one(
                                {"id": sim_id},
                                {"$set": {"coverage_run_id": cov_id, "coverage_summary": cov}},
                            )
                cell["status"] = "done" if rc == 0 else "error"
                await db.simulations.update_one({"id": sim_id}, {"$set": {"manifest": manifest}})
            except Exception as e:
                logs.append(_client_error(e, "[regress] cell failed"))
                cell["status"] = "error"
    await db.simulations.update_one(
        {"id": sim_id},
        {"$set": {
            "status": cell["status"],
            "log": "\n".join(logs),
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }},
    )
    cell["log_tail"] = logs[-8:]
    return cell


@api.post("/regress/stream")
async def regression_stream(inp: RegressionIn, user=Depends(get_current_user)):
    await require_project(inp.project_id, user["id"], "editor")
    cells = _expand_regression_cases(inp.cases)
    if not cells:
        raise HTTPException(400, "Provide at least one regression case")
    if len(cells) > 20:
        raise HTTPException(400, "Regression matrix is capped at 20 runs")
    max_workers = max(1, min(4, int(inp.max_workers or 1)))

    regression_id = str(uuid.uuid4())
    await db.regressions.insert_one(
        {
            "id": regression_id,
            "project_id": inp.project_id,
            "user_id": user["id"],
            "status": "streaming",
            "requested_runs": len(cells),
            "max_workers": max_workers,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    async def evgen():
        yield _sse({'type':'meta','regression_id': regression_id, 'runs': len(cells), 'max_workers': max_workers})
        results = []
        event_q: asyncio.Queue = asyncio.Queue()
        sem = asyncio.Semaphore(max_workers)
        stop_event = asyncio.Event()

        async def worker(index: int, case: RegressionCase, seed: Optional[int]):
            if stop_event.is_set():
                return
            await event_q.put({"type": "case_start", "index": index, "name": case.name, "seed": seed, "status": "running"})
            async with sem:
                if stop_event.is_set():
                    await event_q.put({
                        "type": "case_done",
                        "index": index,
                        "name": case.name,
                        "seed": seed,
                        "status": "skipped",
                        "simulation_id": None,
                        "log_tail": ["Skipped after stop_on_fail"],
                    })
                    return
                cell = await _run_regression_cell(
                    index=index,
                    case=case,
                    seed=seed,
                    project_id=inp.project_id,
                    user_id=user["id"],
                    regression_id=regression_id,
                )
            await event_q.put({"type": "case_done", **cell})
            if inp.stop_on_fail and cell.get("status") == "error":
                stop_event.set()

        tasks = [
            asyncio.create_task(worker(index, case, seed))
            for index, (case, seed) in enumerate(cells)
        ]

        async def _join_tasks():
            await asyncio.gather(*tasks, return_exceptions=True)
            await event_q.put(None)

        joiner = asyncio.create_task(_join_tasks())
        while True:
            event = await event_q.get()
            if event is None:
                break
            if event.get("type") == "case_done":
                results.append({k: event[k] for k in event if k != "type"})
                await db.regressions.update_one(
                    {"id": regression_id},
                    {"$set": {"results": results, "passed": sum(1 for r in results if r.get("status") == "done"),
                              "failed": sum(1 for r in results if r.get("status") == "error")}},
                )
            yield _sse(event)
        await joiner
        results.sort(key=lambda r: r.get("index", 0))
        passed = sum(1 for r in results if r.get("status") == "done")
        failed = sum(1 for r in results if r.get("status") == "error")
        final_status = "done" if failed == 0 else "error"
        await db.regressions.update_one(
            {"id": regression_id},
            {"$set": {
                "status": final_status,
                "results": results,
                "passed": passed,
                "failed": failed,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
        yield _sse({'type':'done','status': final_status, 'passed': passed, 'failed': failed, 'results': results})

    return _eda_stream(evgen, user_id=user["id"], coll=db.regressions, run_id=regression_id, id_key="regression_id")


@api.get("/projects/{pid}/regressions")
async def list_regressions(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.regressions, pid, user["id"])


@api.get("/projects/{pid}/regressions/trends")
async def regression_trends(pid: str, limit: int = Query(30, ge=1, le=100), user=Depends(get_current_user)):
    await require_project(pid, user["id"], "viewer")
    docs = await db.regressions.find({"project_id": pid}, {"_id": 0}).sort("created_at", -1).to_list(limit)
    points = []
    for d in reversed(docs):
        points.append(
            {
                "id": d.get("id"),
                "created_at": d.get("created_at"),
                "passed": d.get("passed", 0),
                "failed": d.get("failed", 0),
                "status": d.get("status"),
                "requested_runs": d.get("requested_runs"),
            }
        )
    return {"points": points, "count": len(points)}

# =========================
# Templates (Verified starter packs + Chiplet prompt templates)
# =========================
_MAS_EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "docs" / "mas_examples"

CHIPLET_TEMPLATES = [
    # --- Verified starter packs (backed by golden DUTs & MAS specs) ---
    {
        "id": "golden-counter",
        "name": "4-bit Synchronous Counter",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Known-good synchronous counter RTL with self-checking class-based SV testbench. Passes Verilator lint and simulation out of the box.",
        "tags": ["Counter", "RTL", "Self-Checking TB", "Golden"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate SVA assertions and functional covergroups for a 4-bit synchronous counter with active-low reset, enable, wrap-around, and terminal count.",
        "starter_files": [
            {"source": "golden", "name": "counter.sv", "kind": "rtl"},
            {"source": "golden", "name": "counter_class_sv_tb.sv", "kind": "tb"},
        ],
    },
    {
        "id": "golden-sync-fifo",
        "name": "Synchronous FIFO",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Verified synchronous FIFO with full/empty flags, self-checking TB, and class-based SystemVerilog reference environment.",
        "tags": ["FIFO", "Memory", "Self-Checking TB", "Golden"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate protocol assertions and coverage for a synchronous FIFO covering full/empty boundary writes and reads, simultaneous push/pop, and reset recovery.",
        "starter_files": [
            {"source": "golden", "name": "fifo.sv", "kind": "rtl"},
            {"source": "golden", "name": "fifo_tb.sv", "kind": "tb"},
            {"source": "golden", "name": "sync_fifo_class_sv_tb.sv", "kind": "tb"},
        ],
    },
    {
        "id": "golden-mux-4to1",
        "name": "4:1 Combinational Mux",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Combinational 4:1 multiplexer reference RTL (no clock invented) with verified class-based SystemVerilog testbench.",
        "tags": ["Combinational", "Mux", "Golden"],
        "modules": ["testbench", "assertions"],
        "prompt_seed": "Generate exhaustive verification assertions and coverpoints for a 4:1 combinational multiplexer covering all select values and data bit toggles.",
        "starter_files": [
            {"source": "golden", "name": "mux_4to1.sv", "kind": "rtl"},
            {"source": "golden", "name": "mux_4to1_class_sv_tb.sv", "kind": "tb"},
        ],
    },
    {
        "id": "golden-axi-lite-slave",
        "name": "AXI4-Lite Register Slave",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Verified AXI4-Lite register slave RTL paired with smoke and class-based SystemVerilog testbenches.",
        "tags": ["AXI4-Lite", "AMBA", "Bus IP", "Golden"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate AXI4-Lite protocol assertions and covergroups covering AW/W/B and AR/R handshakes, backpressure stalls, and invalid address SLVERR responses.",
        "starter_files": [
            {"source": "golden", "name": "axi_lite_slave.sv", "kind": "rtl"},
            {"source": "golden", "name": "axi_lite_slave_tb.sv", "kind": "tb"},
            {"source": "golden", "name": "axi_lite_class_sv_tb.sv", "kind": "tb"},
        ],
    },
    {
        "id": "mas-axis-skid-buf",
        "name": "AXI-Stream Skid Buffer (32-bit)",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Full micro-architecture spec (ports, timing, invariants, corner cases) for a 32-bit AXI-Stream skid buffer ready for Spec → RTL.",
        "tags": ["AXI-Stream", "Skid Buffer", "MAS Spec"],
        "modules": ["spec2rtl", "assertions", "testbench"],
        "prompt_seed": "Synthesize a Verilator-clean 32-bit AXI-Stream skid buffer with zero-bubble throughput, full backpressure handling, and ready/valid stability assertions.",
        "starter_files": [
            {"source": "mas", "name": "01_block_axis_skid_buf_32.md", "kind": "spec"},
        ],
    },
    {
        "id": "mas-apb-spi-master",
        "name": "APB SPI Master (8-bit)",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "IP-level MAS spec with CSR register map, FSM table, APB interface, and SPI Mode 0 timing rules ready for Spec → RTL.",
        "tags": ["APB", "SPI", "CSR", "FSM", "MAS Spec"],
        "modules": ["spec2rtl", "testbench", "assertions"],
        "prompt_seed": "Generate an APB-controlled 8-bit SPI master with CSR register bank, explicit-width FSM, chip-select control, and protocol assertions.",
        "starter_files": [
            {"source": "mas", "name": "02_ip_apb_spi_master_8.md", "kind": "spec"},
        ],
    },
    {
        "id": "mas-dma-periph-subsys",
        "name": "Dual-Clock Stream DMA Subsystem",
        "category": "Subsystem",
        "tier": "verified",
        "design_type": "subsystem",
        "description": "Subsystem MAS spec with pclk/dclk CDC rules (cdc_sync_2ff, cdc_pulse_toggle, fifo_async_gray), register map, and invariants.",
        "tags": ["DMA", "CDC", "Dual-Clock", "Subsystem", "MAS Spec"],
        "modules": ["spec2rtl", "cdc", "assertions"],
        "prompt_seed": "Generate a dual-clock stream DMA subsystem with strict CDC crossings (2-FF sync, pulse toggle, async Gray FIFO) and formal CDC invariants.",
        "starter_files": [
            {"source": "mas", "name": "03_subsystem_dma_periph_subsys.md", "kind": "spec"},
        ],
    },
    {
        "id": "mas-mini-periph-soc",
        "name": "Mini Peripheral SoC Top",
        "category": "SoC",
        "tier": "verified",
        "design_type": "soc",
        "description": "SoC-level MAS spec with address decode, reset synchronization, IRQ aggregation, and verification exit criteria.",
        "tags": ["SoC", "Address Decode", "Reset Sync", "MAS Spec"],
        "modules": ["spec2rtl", "testplan", "assertions"],
        "prompt_seed": "Generate the mini peripheral SoC top integration with address decoder, reset synchronizer, interrupt controller, and verification plan.",
        "starter_files": [
            {"source": "mas", "name": "04_soc_mini_periph_soc_top.md", "kind": "spec"},
        ],
    },
    # --- Prompt-only chiplet / interconnect starter seeds ---
    {
        "id": "ucie-basic",
        "name": "UCIe Basic Interconnect",
        "category": "UCIe",
        "tier": "prompt_only",
        "description": "Universal Chiplet Interconnect Express — physical + link layer verification skeleton with lane-repair, sideband, and mainband checkers.",
        "tags": ["UCIe", "Chiplet", "Interconnect", "Physical Layer"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate a UCIe 1.0 verification testbench for the mainband and sideband channels. Cover: lane repair, sideband init sequence, retimer/redriver modes, error injection on FLIT boundaries, and CRC checks. Include SVA for protocol correctness."
    },
    {
        "id": "ucie-flit",
        "name": "UCIe FLIT Layer",
        "category": "UCIe",
        "tier": "prompt_only",
        "description": "FLIT-level protocol verification: 64B/256B FLIT formatting, CRC, retry buffers, and credit-based flow control.",
        "tags": ["UCIe", "FLIT", "Flow Control"],
        "modules": ["testbench", "assertions", "coverage_holes"],
        "prompt_seed": "Generate verification for UCIe FLIT layer including 64B and 256B FLIT modes, CRC validation, retry buffer overflow tests, and credit-based flow control assertions."
    },
    {
        "id": "bow-basic",
        "name": "BoW Interconnect",
        "category": "BoW",
        "tier": "prompt_only",
        "description": "Bunch-of-Wires die-to-die interconnect: single-ended parallel bus with source-synchronous clocking. Includes eye monitor and skew checks.",
        "tags": ["BoW", "OCP", "Die-to-Die", "SerDes"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate a BoW (Bunch of Wires) verification environment for a 16-bit slice. Include source-synchronous clock, eye monitor, skew tolerance tests, and per-wire error injection."
    },
    {
        "id": "chiplet-power",
        "name": "Chiplet Power Domain",
        "category": "Chiplet",
        "tier": "prompt_only",
        "description": "Multi-chiplet power sequencing, isolation cells and level shifters verification.",
        "tags": ["Power", "UPF", "Isolation", "Multi-Chiplet"],
        "modules": ["testbench", "assertions", "checkers"],
        "prompt_seed": "Generate assertions and checkers for chiplet power sequencing: verify isolation cell activation ordering, level shifter enable, and retention sequencing across sleep/wake transitions."
    },
    {
        "id": "chiplet-security",
        "name": "Chiplet Root-of-Trust",
        "category": "Chiplet",
        "tier": "prompt_only",
        "description": "Cross-chiplet root-of-trust attestation and secure boot verification patterns.",
        "tags": ["Security", "Root-of-Trust", "Secure Boot"],
        "modules": ["testbench", "assertions", "checkers"],
        "prompt_seed": "Generate a verification environment for cross-chiplet root-of-trust attestation: challenge-response flow, secure boot chain-of-trust, and side-channel resistance checks."
    },
    {
        "id": "axi4-ip",
        "name": "AXI4 IP Block",
        "category": "IP",
        "tier": "prompt_only",
        "description": "AMBA AXI4 master/slave IP verification with burst types, out-of-order responses, and QoS.",
        "tags": ["AXI4", "AMBA", "IP"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate a UVM testbench for an AXI4 slave with support for INCR/WRAP bursts, out-of-order response IDs, and QoS-based arbitration. Include cover groups for burst types × QoS × response codes."
    },
]


def _public_template(t: dict) -> dict:
    files = t.get("starter_files") or []
    out = {k: v for k, v in t.items() if k != "starter_files"}
    out["tier"] = t.get("tier", "prompt_only")
    out["starter_count"] = len(files)
    out["has_starter"] = bool(files)
    out["starter_filenames"] = [f["name"] for f in files]
    return out


def _resolve_template_file(entry: dict) -> Optional[Path]:
    src = entry.get("source")
    name = entry.get("name", "")
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    base = GOLDEN_DIR if src == "golden" else (_MAS_EXAMPLES_DIR if src == "mas" else None)
    if base is None:
        return None
    path = (base / name).resolve()
    try:
        path.relative_to(base.resolve())
    except ValueError:
        return None
    return path if path.is_file() else None


class InstantiateTemplateIn(BaseModel):
    name: Optional[str] = None
    workspace_id: Optional[str] = None


@api.get("/dv-config/example")
async def dv_config_example():
    """Example CHIPSUTRA_DV_CONFIG / GenerateIn.dv_config. RTL ports still win."""
    return dv_example_config()


@api.get("/templates")
async def list_templates():
    return [_public_template(t) for t in CHIPLET_TEMPLATES]


@api.get("/templates/{tid}")
async def get_template(tid: str):
    for t in CHIPLET_TEMPLATES:
        if t["id"] == tid:
            return _public_template(t)
    raise HTTPException(404, "Template not found")


@api.post("/templates/{tid}/instantiate")
async def instantiate_template(
    tid: str,
    inp: Optional[InstantiateTemplateIn] = None,
    user=Depends(get_current_user),
):
    """Create a new project preloaded with a verified template's starter files."""
    tpl = next((t for t in CHIPLET_TEMPLATES if t["id"] == tid), None)
    if not tpl:
        raise HTTPException(404, "Template not found")
    starter_files = tpl.get("starter_files") or []
    if not starter_files:
        raise HTTPException(400, "This template is prompt-only and has no starter files to instantiate")

    body = inp or InstantiateTemplateIn()
    if body.workspace_id:
        role = await get_workspace_role(body.workspace_id, user["id"])
        if not role:
            raise HTTPException(403, "You are not a member of that workspace")

    pid = str(uuid.uuid4())
    proj_name = (body.name or "").strip() or tpl["name"]
    doc = {
        "id": pid,
        "user_id": user["id"],
        "workspace_id": body.workspace_id,
        "org_id": None,
        "name": proj_name,
        "description": tpl["description"],
        "design_type": tpl.get("design_type", "block"),
        "language": "systemverilog",
        "collaborators": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.projects.insert_one(doc)
    doc.pop("_id", None)

    imported: List[dict] = []
    for entry in starter_files:
        p = _resolve_template_file(entry)
        if not p:
            continue
        content = p.read_text(encoding="utf-8", errors="ignore")
        rec = await _upsert_project_text_file(
            project_id=pid,
            filename=p.name,
            content=content,
            kind=entry.get("kind", "spec"),
            content_type="text/plain; charset=utf-8",
        )
        imported.append(rec)

    return {"project": doc, "files": imported, "template": _public_template(tpl)}

# =========================
# Golden reference DUTs (backend/knowledge/golden)
# =========================


def _golden_descriptions() -> dict:
    """Map filename -> one-line description from the README markdown table."""
    out: dict = {}
    readme = GOLDEN_DIR / "README.md"
    if not readme.is_file():
        return out
    try:
        text = readme.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return out
    for line in text.splitlines():
        m = re.match(r"^\|\s*`([^`]+)`\s*\|\s*(.+?)\s*\|\s*$", line.strip())
        if m:
            out[m.group(1)] = m.group(2).replace("`", "")
    return out


def _golden_entries() -> List[dict]:
    if not GOLDEN_DIR.is_dir():
        return []
    descriptions = _golden_descriptions()
    entries = []
    for path in sorted(GOLDEN_DIR.iterdir()):
        if not path.is_file():
            continue
        entries.append(
            {
                "name": path.name,
                "bytes": path.stat().st_size,
                "kind": _golden_kind(path.name),
                "description": descriptions.get(path.name),
            }
        )
    return entries


def _golden_kind(name: str) -> str:
    low = name.lower()
    if not low.endswith((".sv", ".v")):
        return "doc"
    return "tb" if low.endswith("_tb.sv") or low.endswith("_tb.v") else "rtl"


@api.get("/golden-duts")
async def list_golden_duts():
    """Known-good reference RTL/testbenches shipped with ChipSutra."""
    return {"files": _golden_entries(), "dir": shown_path(GOLDEN_DIR)}


class ImportGoldenIn(BaseModel):
    names: Optional[List[str]] = None


@api.post("/projects/{pid}/import-golden")
async def import_golden_duts(pid: str, inp: ImportGoldenIn, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "editor")
    available = {e["name"]: e for e in _golden_entries()}
    if not available:
        raise HTTPException(404, "No golden DUTs available in this installation")
    if inp.names is None:
        wanted = [n for n in available if n.lower().endswith((".sv", ".v"))]
    else:
        wanted = []
        for raw in inp.names:
            # Exact basenames only — never let a caller escape the golden directory.
            name = os.path.basename(str(raw or "").strip())
            if name not in available:
                raise HTTPException(400, f"Unknown golden DUT: {raw}")
            wanted.append(available[name]["name"])
    if not wanted:
        raise HTTPException(400, "No golden DUTs selected")

    created = []
    for name in wanted:
        path = GOLDEN_DIR / name
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except Exception as e:
            raise HTTPException(500, f"Cannot read golden DUT {name}: {e}")
        saved = await _persist_project_text_file(
            project_id=pid,
            filename=name,
            content=content,
            kind=_golden_kind(name),
            content_type="text/plain",
        )
        created.append(saved)
    return {"files": created, "count": len(created)}

# =========================
# Google OAuth (Emergent-managed OR standalone)
# =========================
class GoogleSessionIn(BaseModel):
    session_id: str


class GoogleCodeExchangeIn(BaseModel):
    code: str


@api.post("/auth/google/session")
async def google_session(inp: GoogleSessionIn, request: Request):
    """Emergent-managed Google auth: exchange session_id from hash callback for JWT."""
    if google_mode() != "emergent":
        raise HTTPException(400, "Emergent Google Auth is not enabled on this deployment. Use /auth/google/url instead.")
    client_ip = _client_ip(request)
    _rate_limit(f"gauth:{client_ip}", max_calls=20, window_s=300)
    try:
        userinfo = resolve_emergent_session(inp.session_id)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(401, f"Google auth failed: {e}")
    return await _issue_google_user_token(userinfo)


@api.get("/auth/google/url")
async def google_auth_url(request: Request):
    """Standalone Google OAuth: returns the URL with an HMAC-signed CSRF `state`."""
    if google_mode() != "standalone":
        raise HTTPException(400, "Standalone Google OAuth is not configured. Set GOOGLE_CLIENT_ID/SECRET/REDIRECT_URI.")
    signed_state = create_oauth_state(JWT_SECRET, ttl_seconds=600)
    return {"url": build_google_auth_url(state=signed_state)}


@api.get("/auth/google/callback")
async def google_auth_callback(code: str = Query(...), state: Optional[str] = Query(None), request: Request = None):
    """Standalone Google OAuth: validates HMAC `state`, issues a 60s one-time `#gcode` instead of raw URL JWT."""
    if google_mode() != "standalone":
        raise HTTPException(400, "Standalone Google OAuth is not configured.")
    client_ip = _client_ip(request) if request else "unknown"
    _rate_limit(f"gauth:{client_ip}", max_calls=20, window_s=300)
    if not verify_oauth_state(state, JWT_SECRET):
        raise HTTPException(400, "Invalid or expired OAuth state parameter (CSRF check failed)")
    try:
        userinfo = google_exchange_code(code)
    except Exception as e:
        raise HTTPException(401, f"Google exchange failed: {e}")
    result = await _issue_google_user_token(userinfo)
    frontend_root = os.environ.get("FRONTEND_URL", "").rstrip("/")
    if frontend_root:
        ephem = mint_ephemeral_token(ttl_minutes=2)
        await db.oauth_codes.insert_one(
            {
                "code_hash": ephem["token_hash"],
                "access_token": result["access_token"],
                "user": result["user"],
                "expires_at": datetime.now(timezone.utc) + timedelta(seconds=90),
            }
        )
        return RedirectResponse(url=f"{frontend_root}/#gcode={ephem['raw']}")
    return result


@api.post("/auth/google/exchange")
async def google_exchange_short_code(inp: GoogleCodeExchangeIn, request: Request):
    """Consume one-time `#gcode` issued by `/auth/google/callback` and return JWT in JSON body."""
    _rate_limit(f"gauth_ex:{_client_ip(request)}", max_calls=20, window_s=300)
    ch = hash_secret_token(inp.code.strip())
    doc = await db.oauth_codes.find_one_and_delete({"code_hash": ch})
    if not doc:
        raise HTTPException(401, "Invalid or already-used Google sign-in code")
    exp = doc.get("expires_at")
    if isinstance(exp, datetime):
        exp_utc = exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > exp_utc:
            raise HTTPException(401, "Google sign-in code expired")
    return {"access_token": doc["access_token"], "user": doc["user"]}


async def _issue_google_user_token(userinfo: dict) -> dict:
    email = (userinfo.get("email") or "").lower()
    name = userinfo.get("name") or email.split("@")[0]
    picture = userinfo.get("picture")
    if not email:
        raise HTTPException(400, "Google returned no email")
    user = await db.users.find_one({"email": email})
    tv = 0
    if not user:
        if not signup_allowed(email):
            raise HTTPException(403, SIGNUP_CLOSED_MESSAGE)
        user_id = str(uuid.uuid4())
        await db.users.insert_one({
            "id": user_id, "email": email, "name": name, "role": "user",
            "picture": picture, "auth_provider": "google", "email_verified": True,
            "token_version": 0,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
    else:
        user_id = user["id"]
        tv = int(user.get("token_version") or 0)
        if picture and user.get("picture") != picture:
            await db.users.update_one({"id": user_id}, {"$set": {"picture": picture, "name": name}})
    token = create_access_token(user_id, email, token_version=tv)
    return {"access_token": token, "user": {"id": user_id, "email": email, "name": name, "role": (user or {}).get("role", "user"), "picture": picture}}

# =========================
# Users search (for invites)
# =========================
@api.get("/users/lookup")
async def lookup_user(email: str = Query(...), user=Depends(get_current_user)):
    _rate_limit(f"user_lookup:{user['id']}", max_calls=20, window_s=300)
    doc = await db.users.find_one({"email": email.lower()}, {"_id": 0, "id": 1, "email": 1, "name": 1})
    if not doc:
        return {"found": False}
    return {"found": True, "id": doc["id"], "email": doc["email"], "name": doc.get("name")}

# =========================
# Notifications + Activity helpers
# =========================
async def create_notification(user_id: str, kind: str, title: str, body: str = "", link: str = "", meta: dict = None):
    doc = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "kind": kind,
        "title": title,
        "body": body,
        "link": link,
        "meta": meta or {},
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.notifications.insert_one(doc)
    return doc

async def log_activity(workspace_id: Optional[str], actor_id: str, actor_name: str, action: str,
                       target_type: str = "", target_id: str = "", target_name: str = "", meta: dict = None):
    if not workspace_id:
        return
    doc = {
        "id": str(uuid.uuid4()),
        "workspace_id": workspace_id,
        "actor_id": actor_id,
        "actor_name": actor_name,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "target_name": target_name,
        "meta": meta or {},
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.activity.insert_one(doc)

@api.get("/notifications")
async def list_notifications(user=Depends(get_current_user), unread_only: bool = False):
    q = {"user_id": user["id"]}
    if unread_only:
        q["read"] = False
    docs = await db.notifications.find(q, {"_id": 0}).sort("created_at", -1).limit(50).to_list(50)
    unread = await db.notifications.count_documents({"user_id": user["id"], "read": False})
    return {"items": docs, "unread": unread}

@api.post("/notifications/{nid}/read")
async def mark_notif_read(nid: str, user=Depends(get_current_user)):
    await db.notifications.update_one({"id": nid, "user_id": user["id"]}, {"$set": {"read": True}})
    return {"ok": True}

@api.post("/notifications/read-all")
async def mark_all_read(user=Depends(get_current_user)):
    await db.notifications.update_many({"user_id": user["id"], "read": False}, {"$set": {"read": True}})
    return {"ok": True}

# =========================
# Workspaces (Orgs)
# =========================
class WorkspaceIn(BaseModel):
    name: str
    description: Optional[str] = ""

from typing import Literal
class WorkspaceMemberIn(BaseModel):
    email: EmailStr
    role: Literal["admin", "member"] = "member"

async def get_workspace_role(ws_id: str, user_id: str) -> Optional[str]:
    ws = await db.workspaces.find_one({"id": ws_id}, {"_id": 0})
    if not ws:
        return None
    if ws.get("owner_id") == user_id:
        return "owner"
    for m in ws.get("members", []):
        if m.get("user_id") == user_id:
            return m.get("role", "member")
    return None

async def require_workspace(ws_id: str, user_id: str, min_role: str = "member") -> dict:
    role = await get_workspace_role(ws_id, user_id)
    if role is None:
        raise HTTPException(404, "Workspace not found")
    order = {"member": 0, "admin": 1, "owner": 2}
    if order[role] < order[min_role]:
        raise HTTPException(403, "Insufficient workspace role")
    ws = await db.workspaces.find_one({"id": ws_id}, {"_id": 0})
    ws["current_role"] = role
    return ws

@api.post("/workspaces")
async def create_workspace(inp: WorkspaceIn, user=Depends(get_current_user)):
    wid = str(uuid.uuid4())
    doc = {
        "id": wid,
        "owner_id": user["id"],
        "owner_email": user["email"],
        "name": inp.name,
        "description": inp.description or "",
        "members": [],
        # Seat cap now comes from the org plan when the workspace is attached to
        # one; this default only applies to a standalone workspace.
        "seat_limit": 5,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.workspaces.insert_one(doc)
    await log_activity(wid, user["id"], user.get("name") or user["email"], "workspace_created", "workspace", wid, inp.name)
    doc.pop("_id", None)
    return doc

@api.get("/workspaces")
async def list_workspaces(user=Depends(get_current_user)):
    docs = await db.workspaces.find(
        {"$or": [{"owner_id": user["id"]}, {"members.user_id": user["id"]}]},
        {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    for d in docs:
        d["is_owner"] = d.get("owner_id") == user["id"]
        d["project_count"] = await db.projects.count_documents({"workspace_id": d["id"]})
    return docs

@api.get("/workspaces/{wid}")
async def get_workspace(wid: str, user=Depends(get_current_user)):
    ws = await require_workspace(wid, user["id"], "member")
    ws["project_count"] = await db.projects.count_documents({"workspace_id": wid})
    return ws

@api.post("/workspaces/{wid}/members")
async def add_workspace_member(wid: str, inp: WorkspaceMemberIn, user=Depends(get_current_user)):
    ws = await require_workspace(wid, user["id"], "admin")
    if len(ws.get("members", [])) + 1 > ws.get("seat_limit", 5):
        raise HTTPException(400, f"Seat limit reached ({ws.get('seat_limit', 5)}). Upgrade to add more seats.")
    email = inp.email.lower()
    invited = await db.users.find_one({"email": email})
    if not invited:
        raise HTTPException(404, "No ChipSutra user with that email")
    if invited["id"] == ws["owner_id"]:
        raise HTTPException(400, "This user is already the owner")
    for m in ws.get("members", []):
        if m.get("user_id") == invited["id"]:
            raise HTTPException(400, "Already a member")
    entry = {
        "user_id": invited["id"],
        "email": email,
        "name": invited.get("name"),
        "role": inp.role if inp.role in ("admin", "member") else "member",
        "added_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.workspaces.update_one({"id": wid}, {"$push": {"members": entry}})
    await create_notification(invited["id"], "workspace_invite",
                              f"Added to workspace '{ws['name']}'",
                              f"{user.get('name') or user['email']} invited you as {entry['role']}.",
                              "/app/workspaces", {"workspace_id": wid})
    await log_activity(wid, user["id"], user.get("name") or user["email"], "member_added",
                       "workspace", wid, ws["name"], {"invited_email": email, "role": entry["role"]})
    return entry

@api.delete("/workspaces/{wid}/members/{uid}")
async def remove_workspace_member(wid: str, uid: str, user=Depends(get_current_user)):
    ws = await require_workspace(wid, user["id"], "admin")
    await db.workspaces.update_one({"id": wid}, {"$pull": {"members": {"user_id": uid}}})
    await log_activity(wid, user["id"], user.get("name") or user["email"], "member_removed",
                       "workspace", wid, ws["name"], {"user_id": uid})
    return {"ok": True}

@api.delete("/workspaces/{wid}")
async def delete_workspace(wid: str, user=Depends(get_current_user)):
    ws = await db.workspaces.find_one({"id": wid, "owner_id": user["id"]})
    if not ws:
        raise HTTPException(404, "Workspace not found or you are not the owner")
    # Unlink projects (don't cascade-delete)
    await db.projects.update_many({"workspace_id": wid}, {"$set": {"workspace_id": None}})
    await db.workspaces.delete_one({"id": wid})
    await db.activity.delete_many({"workspace_id": wid})
    return {"ok": True}

@api.get("/workspaces/{wid}/activity")
async def workspace_activity(wid: str, user=Depends(get_current_user)):
    await require_workspace(wid, user["id"], "member")
    docs = await db.activity.find({"workspace_id": wid}, {"_id": 0}).sort("created_at", -1).limit(100).to_list(100)
    return docs

@api.get("/workspaces/{wid}/projects")
async def workspace_projects(wid: str, user=Depends(get_current_user)):
    await require_workspace(wid, user["id"], "member")
    docs = await db.projects.find({"workspace_id": wid}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return docs


# =========================
# Organisations (billing + seats + entitlements)
# =========================
class OrgIn(BaseModel):
    name: str
    plan: str = "free"


class OrgMemberIn(BaseModel):
    email: EmailStr
    role: str = "member"


class OrgPlanIn(BaseModel):
    plan: str
    billing_ref: Optional[str] = None


class OrgPolicyIn(BaseModel):
    allow_model_learning: bool


class RuleEvalIn(BaseModel):
    code: str
    target: str = "any"  # any | rtl | tb | sva | fcov


async def _require_org(oid: str, user_id: str, minimum: str = "member") -> dict:
    """Load an org the caller belongs to, with at least `minimum` role."""
    doc = await db.orgs.find_one({"id": oid}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Organisation not found")
    member = org_model.find_member(doc, user_id)
    if not member or not org_model.role_at_least(member.get("role"), minimum):
        raise HTTPException(404, "Organisation not found or insufficient permission")
    doc["current_role"] = member.get("role")
    return doc


@api.get("/orgs/plans")
async def org_plans():
    """Public plan catalogue — no secrets, safe for the pricing page."""
    return {"plans": org_model.list_plans()}


@api.post("/orgs")
async def create_org(inp: OrgIn, request: Request = None, user=Depends(get_current_user)):
    is_admin = user.get("role") == "admin"
    if not org_model.can_self_assign_plan(inp.plan, is_platform_admin=is_admin):
        raise HTTPException(
            403,
            f"Self-service organisations start on the '{org_model.DEFAULT_PLAN}' plan. "
            "Paid plans ('team', 'enterprise') require billing activation or a platform administrator.",
        )
    try:
        doc = org_model.new_org(
            name=inp.name,
            owner_id=user["id"],
            owner_email=user.get("email") or "",
            plan=inp.plan,
        )
    except org_model.OrgError as exc:
        raise HTTPException(400, str(exc))
    await db.orgs.insert_one(dict(doc))
    await log_activity(None, user["id"], user.get("name") or user["email"],
                       "org_created", "org", doc["id"], doc["name"])
    await record_audit_event(
        db,
        action="org.created",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        org_id=doc["id"],
        target_type="org",
        target_id=doc["id"],
        ip=_client_ip(request) if request else "",
        meta={"plan": doc["plan"]},
    )
    return doc


@api.get("/orgs")
async def list_orgs(user=Depends(get_current_user)):
    docs = await db.orgs.find(
        {"members.user_id": user["id"]}, {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    for d in docs:
        d["seats"] = org_model.seat_status(d)
        d["current_role"] = (org_model.find_member(d, user["id"]) or {}).get("role")
    return docs


@api.get("/orgs/{oid}")
async def get_org(oid: str, user=Depends(get_current_user)):
    doc = await _require_org(oid, user["id"], "viewer")
    doc["seats"] = org_model.seat_status(doc)
    doc["current_role"] = (org_model.find_member(doc, user["id"]) or {}).get("role")
    doc["entitlements"] = {
        k: org_model.entitlement(doc, k)
        for k in ("generations_per_day", "seats", "projects", "commercial_sim", "sso", "audit_log")
    }
    return doc


@api.get("/orgs/{oid}/projects")
async def list_org_projects(oid: str, user=Depends(get_current_user)):
    await _require_org(oid, user["id"], "viewer")
    return await db.projects.find({"org_id": oid}, {"_id": 0}).sort("created_at", -1).to_list(500)


@api.patch("/orgs/{oid}/policy")
async def update_org_policy(oid: str, inp: OrgPolicyIn, request: Request = None, user=Depends(get_current_user)):
    """Toggle intra-org model exemplar capture (`allow_model_learning`)."""
    await _require_org(oid, user["id"], "admin")
    now_s = datetime.now(timezone.utc).isoformat()
    await db.orgs.update_one(
        {"id": oid},
        {"$set": {"allow_model_learning": bool(inp.allow_model_learning), "updated_at": now_s}},
    )
    await record_audit_event(
        db,
        action="org.policy_updated",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        org_id=oid,
        target_type="org",
        target_id=oid,
        ip=_client_ip(request) if request else "",
        meta={"allow_model_learning": bool(inp.allow_model_learning)},
    )
    return {"ok": True, "allow_model_learning": bool(inp.allow_model_learning)}


@api.get("/orgs/{oid}/audit-logs")
async def list_org_audit_logs(oid: str, limit: int = Query(100, ge=1, le=500), user=Depends(get_current_user)):
    """Tamper-evident hash-chained security audit trail for an organisation."""
    doc = await _require_org(oid, user["id"], "admin")
    if user.get("role") != "admin" and not org_model.feature_enabled(doc, "audit_log"):
        ent = org_model.entitlement(doc, "audit_log")
        raise HTTPException(402, ent["reason"] or "Security audit logs require the Enterprise plan")
    entries = (
        await db.audit_logs.find({"chain_scope": f"org:{oid}"}, {"_id": 0})
        .sort("seq", 1)
        .to_list(limit)
    )
    verification = verify_audit_chain(entries)
    return {"items": list(reversed(entries)), "integrity": verification}


@api.post("/orgs/{oid}/members")
async def add_org_member(oid: str, inp: OrgMemberIn, request: Request = None, user=Depends(get_current_user)):
    """Invite a seat. Rejected when the plan's seat limit is reached."""
    doc = await _require_org(oid, user["id"], "admin")
    if not org_model.can_assign_role(doc.get("current_role"), inp.role):
        raise HTTPException(403, "You can only add members with a role below your own")
    invitee = await db.users.find_one({"email": str(inp.email).lower()}, {"_id": 0, "id": 1})
    if not invitee:
        raise HTTPException(400, "No ChipSutra user with that email yet")
    try:
        updated = org_model.add_member(
            doc, user_id=invitee["id"], email=str(inp.email), role=inp.role
        )
    except org_model.OrgError as exc:
        raise HTTPException(400, str(exc))
    await db.orgs.update_one(
        {"id": oid},
        {"$set": {"members": updated["members"], "seats_used": updated["seats_used"],
                  "updated_at": updated["updated_at"]}},
    )
    await create_notification(invitee["id"], "org_invite",
                              f"Added to organisation '{doc['name']}'",
                              f"{user.get('name') or user['email']} added you as {inp.role}.")
    await record_audit_event(
        db,
        action="org.member_added",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        org_id=oid,
        target_type="user",
        target_id=invitee["id"],
        ip=_client_ip(request) if request else "",
        meta={"email": str(inp.email).lower(), "role": inp.role},
    )
    return {"ok": True, "seats": org_model.seat_status(updated)}


@api.delete("/orgs/{oid}/members/{uid}")
async def remove_org_member(oid: str, uid: str, request: Request = None, user=Depends(get_current_user)):
    doc = await _require_org(oid, user["id"], "admin")
    _target = org_model.find_member(doc, uid)
    if _target and uid != user["id"] and not org_model.can_assign_role(
        doc.get("current_role"), _target.get("role")
    ):
        raise HTTPException(403, "You can only remove members with a role below your own")
    try:
        updated = org_model.remove_member(doc, uid)
    except org_model.OrgError as exc:
        raise HTTPException(400, str(exc))
    await db.orgs.update_one(
        {"id": oid},
        {"$set": {"members": updated["members"], "seats_used": updated["seats_used"],
                  "updated_at": updated["updated_at"]}},
    )
    await record_audit_event(
        db,
        action="org.member_removed",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        org_id=oid,
        target_type="user",
        target_id=uid,
        ip=_client_ip(request) if request else "",
    )
    return {"ok": True, "seats": org_model.seat_status(updated)}


@api.put("/orgs/{oid}/plan")
async def set_org_plan(
    oid: str,
    inp: OrgPlanIn,
    request: Request = None,
    x_billing_signature: Optional[str] = Header(None),
    user=Depends(get_current_user),
):
    """Change plan. Paid upgrades require platform admin or verified billing webhook HMAC."""
    doc = await _require_org(oid, user["id"], "owner")
    raw_body = await request.body() if request else b""
    billing_ok = verify_billing_signature(raw_body, x_billing_signature)
    is_admin = user.get("role") == "admin"
    if not org_model.can_self_assign_plan(inp.plan, is_platform_admin=is_admin, billing_verified=billing_ok):
        raise HTTPException(
            403,
            f"Upgrading to '{inp.plan}' requires a verified billing subscription or platform administrator.",
        )
    try:
        updated = org_model.change_plan(doc, inp.plan)
    except org_model.OrgError as exc:
        raise HTTPException(400, str(exc))
    patch_fields: dict = {"plan": updated["plan"], "updated_at": updated["updated_at"]}
    if inp.billing_ref is not None:
        patch_fields["billing_ref"] = inp.billing_ref
    await db.orgs.update_one({"id": oid}, {"$set": patch_fields})
    await record_audit_event(
        db,
        action="org.plan_changed",
        actor_id=user["id"],
        actor_email=user.get("email") or "",
        org_id=oid,
        target_type="org",
        target_id=oid,
        ip=_client_ip(request) if request else "",
        meta={"from_plan": doc.get("plan"), "to_plan": updated["plan"], "billing_verified": billing_ok},
    )
    return {
        "ok": True,
        "plan": updated["plan"],
        "seats": org_model.seat_status(updated),
        "note": "Existing members are kept even if the new plan has fewer seats; "
                "new invites are blocked until under the cap.",
    }


# =========================
# Pluggable Lint Rule Registry (Built-in + BYOL Packs)
# =========================
@api.get("/rules")
async def list_lint_rules():
    """Published lint rule catalogue (built-in + configured BYOL customer packs)."""
    reg = load_rule_registry()
    rules = reg.list_rules()
    return {"count": len(rules), "rules": rules}


@api.post("/rules/evaluate")
async def evaluate_code_rules(inp: RuleEvalIn, user=Depends(get_current_user)):
    """Evaluate SV/SVA/TB source against the active rule registry."""
    if len(inp.code or "") > 500_000:
        raise HTTPException(413, "Code payload too large (max 500 KB)")
    findings = evaluate_lint_rules(inp.code or "", target=inp.target or "any")
    return {"count": len(findings), "findings": findings}


# =========================
# Rate limiting (Redis when REDIS_URL is set, in-memory otherwise — see rate_limit.py)
# =========================
def _rate_limit(key: str, max_calls: int = 10, window_s: float = 60.0):
    return enforce_rate_limit(key, max_calls=max_calls, window_s=window_s)

# =========================
# Include router
# =========================
# ---- Formal Verification (SymbiYosys) ----
SBY_BIN = find_tool("sby")

class FormalIn(BaseModel):
    project_id: str
    rtl_file_ids: List[str] = []
    top_module: Optional[str] = None
    depth: int = 10
    mode: str = "prove"  # prove | bmc
    auto_props: bool = True
    spec: str = ""
    use_llm: bool = False

@api.post("/formal/stream")
async def formal_stream(inp: FormalIn, user=Depends(get_current_user)):
    await require_project(inp.project_id, user["id"], "editor")
    if not inp.rtl_file_ids:
        raise HTTPException(400, "Provide at least one RTL file with assertions")

    fdocs = await db.files.find({"id": {"$in": inp.rtl_file_ids}, "project_id": inp.project_id, "is_deleted": {"$ne": True}}, {"_id": 0}).to_list(50)
    if not fdocs:
        raise HTTPException(400, "No readable RTL files")

    fallback_eng = "verilator_sva" if verilator_bin() else "static_sva"
    active_engine = "sby" if SBY_BIN else fallback_eng
    formal_id = str(uuid.uuid4())
    await db.formal_runs.insert_one({
        "id": formal_id, "project_id": inp.project_id, "user_id": user["id"],
        "engine": active_engine,
        "status": "streaming", "mode": inp.mode, "depth": inp.depth,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

    async def evgen():
        yield _sse({'type': 'meta', 'formal_id': formal_id, 'engine': active_engine})
        logs = []
        def log(line: str, lvl: str = "info"):
            logs.append(line)
            return _sse_log(line, lvl)

        if not SBY_BIN:
            try:
                rtl_pairs = [
                    (f.get("original_filename") or f["id"], _get_file_text(f))
                    for f in fdocs
                    if (_get_file_text(f) or "").strip()
                ]
                rtl_blob = "\n\n".join(t for _, t in rtl_pairs)
                top = inp.top_module or (_extract_top_module(rtl_pairs[0][1]) if rtl_pairs else "dut") or "dut"
                sva_override = None
                if inp.use_llm and inp.auto_props and rtl_blob.strip():
                    yield log("[auto-formal] Enriching SVA invariants via ChipSutra-VLSI LLM (zero-trust lint gated)…")
                    async def _sva_llm(p: str) -> str:
                        txt, _ = await _llm_complete_once(p, module="formal_hints", num_predict=700)
                        return txt
                    enriched = await enrich_sva_with_llm(
                        rtl_text=rtl_blob, spec_text=inp.spec or "", dut=top, depth=inp.depth, llm_complete=_sva_llm
                    )
                    sva_override = enriched.get("sva")
                    if enriched.get("llm_enriched"):
                        yield log("[auto-formal] ✓ ChipSutra-VLSI LLM SVA passed zero-trust lint & elaboration", "success")

                fres = await asyncio.to_thread(
                    run_formal_verification,
                    rtl_pairs,
                    spec_text=inp.spec or "",
                    top_module=top,
                    mode=inp.mode,
                    depth=inp.depth,
                    auto_props=inp.auto_props,
                    sva_override=sva_override,
                )
                for ln in (fres.get("log") or "").splitlines():
                    lvl = "error" if ("FAIL" in ln or "%Error" in ln) else ("success" if "PASS" in ln else "info")
                    yield log(ln, lvl)
                props = fres.get("properties") or []
                await db.formal_runs.update_one(
                    {"id": formal_id},
                    {"$set": {
                        "engine": fres.get("engine") or active_engine,
                        "properties": props,
                        "manifest": fres.get("manifest"),
                        "proof_kind": fres.get("proof_kind"),
                    }},
                )
                if props:
                    yield _sse({'type': 'properties', 'items': props})
                if fres.get("cex_debug"):
                    yield _sse({'type': 'cex_debug', 'debug': fres.get("cex_debug")})
                status = "done" if fres.get("ok") else "error"
            except Exception as e:
                yield log(_client_error(e, "[formal] verification error"), "error")
                status = "error"
        else:
            with tempfile.TemporaryDirectory(prefix="chipsutra_formal_") as tmp:
                try:
                    pairs = _write_file_docs(fdocs, tmp)
                    if not pairs:
                        raise RunInputError("No readable RTL files")
                    written = [p for p, _ in pairs]
                    rtl_blobs = [t for _, t in pairs]
                    top = inp.top_module or _extract_top_module(rtl_blobs[0])
                    if top and inp.auto_props and not any(rtl_has_sva(t) for t in rtl_blobs):
                        pack = build_auto_formal(
                            rtl_text="\n\n".join(rtl_blobs),
                            spec_text=inp.spec or "",
                            prompt=inp.spec or "",
                            dut=top,
                            depth=inp.depth,
                        )
                        if pack.get("has_clocked_props") and pack.get("sva"):
                            sva_name = f"{top}_sva.sv"
                            sva_path = os.path.join(tmp, sva_name)
                            with open(sva_path, "w", encoding="utf-8") as fh:
                                fh.write(pack["sva"])
                            written.append(sva_path)
                            yield log(
                                f"[auto-formal] inferred {len(pack.get('properties') or [])} properties for {top}"
                            )
                    if not top:
                        yield log("[sby] top module not detected", "error")
                        status = "error"
                    else:
                        yield log(f"[sby] top module: {top}")
                        sby_file = os.path.join(tmp, "chipsutra.sby")
                        with open(sby_file, "w", encoding="utf-8") as fh:
                            fh.write(f"""[options]
mode {inp.mode}
depth {min(max(inp.depth, 1), 30)}

[engines]
smtbmc z3

[script]
read -formal -DFORMAL {' '.join(os.path.basename(p) for p in written)}
prep -top {top}

[files]
{chr(10).join(os.path.basename(p) for p in written)}
""")
                        cmd = [SBY_BIN, "-f", "chipsutra.sby"]
                        yield log(f"$ {' '.join(cmd)}")
                        try:
                            sby = _ToolRun(
                                cmd, cwd=tmp, logs=logs, timeout_s=45.0,
                                timeout_msg="[sby] timed out after 45s",
                                level_of=lambda ln: "error" if "FAIL" in ln or "ERROR" in ln else ("success" if "PASS" in ln else "info"),
                            )
                            async for frame in sby.events():
                                yield frame
                            rc = sby.rc
                            saw_prep_error = any("formalff" in ln or "prep: ERROR" in ln for ln in sby.lines)
                            props = parse_sby_log("\n".join(logs))
                            cex_fid = None
                            for vcdp in find_cex_vcds(tmp)[:1]:
                                try:
                                    vcd_name = f"formal_cex_{top}_{formal_id[:8]}.vcd"
                                    if waveform_too_large(vcdp.stat().st_size):
                                        yield log("[sby] counterexample waveform exceeds CHIPSUTRA_MAX_WAVEFORM_MB; not stored", "warn")
                                        continue
                                    vcd_bytes = await asyncio.to_thread(vcdp.read_bytes)
                                    cex_fid, _wf_warn = await _store_waveform(inp.project_id, vcd_name, vcd_bytes)
                                    if cex_fid:
                                        yield log(f"[sby] counterexample VCD saved as {vcd_name}", "warn")
                                    else:
                                        yield log(f"[sby] {_wf_warn}", "warn")
                                except Exception as e:
                                    yield log(_client_error(e, "[sby] could not save CEX VCD"), "warn")
                            manifest = build_manifest(
                                engine="sby",
                                mode=inp.mode,
                                command=cmd,
                                top_module=top,
                                file_hashes=sha256_paths(written),
                                extra={"depth": inp.depth, "properties": props[:20]},
                            )
                            await db.formal_runs.update_one(
                                {"id": formal_id},
                                {"$set": {
                                    "properties": props,
                                    "cex_vcd_file_id": cex_fid,
                                    "manifest": manifest,
                                }},
                            )
                            if props:
                                yield _sse({'type':'properties','items': props})
                            if cex_fid:
                                yield _sse({'type':'cex','file_id': cex_fid})
                            status = "done" if rc == 0 else "error"
                            if rc == 0:
                                yield log("[sby] ✓ formal verification passed", "success")
                            elif saw_prep_error:
                                yield log("[sby] NOTE: This environment may ship an old Yosys incompatible with latest SBY 'formalff'. Prefer Yosys ≥ 0.35 / OSS CAD Suite. Use AI Formal Hints meanwhile.", "warn")
                            else:
                                yield log(f"[sby] returned {rc} — see log for details.", "error")
                        except Exception as e:
                            yield log(_client_error(e, "[sby] error"), "error"); status = "error"
                except Exception as e:
                    yield log(_client_error(e, "[sby] fatal"), "error"); status = "error"

        await db.formal_runs.update_one({"id": formal_id}, {"$set": {"status": status, "log": "\n".join(logs), "completed_at": datetime.now(timezone.utc).isoformat()}})
        yield _sse({'type':'done','status': status, 'formal_id': formal_id})

    return _eda_stream(evgen, user_id=user["id"], coll=db.formal_runs, run_id=formal_id, id_key="formal_id")

# ---- Yosys synthesis / equivalence / eqy LEC ----
YOSYS_BIN = find_tool("yosys")
EQY_BIN = find_tool("eqy")


class SynthIn(BaseModel):
    project_id: str
    rtl_file_ids: List[str] = Field(default_factory=list)
    top_module: Optional[str] = None
    mode: str = "synth"  # synth | equiv | eqy
    # Multi-revision LEC: compare two explicit file sets (eqy mode) instead of RTL vs its own netlist
    gold_file_ids: List[str] = Field(default_factory=list)
    gate_file_ids: List[str] = Field(default_factory=list)


async def _unique_project_filename(project_id: str, filename: str) -> str:
    exists = await db.files.find_one(
        {"project_id": project_id, "original_filename": filename, "is_deleted": {"$ne": True}},
        {"_id": 0, "id": 1},
    )
    if not exists:
        return filename
    if "." in filename:
        stem, ext = filename.rsplit(".", 1)
        return f"{stem}_{uuid.uuid4().hex[:8]}.{ext}"
    return f"{filename}_{uuid.uuid4().hex[:8]}"


async def _upsert_project_text_file(
    *,
    project_id: str,
    filename: str,
    content: str,
    kind: str = "artifact",
    content_type: str = "text/plain",
) -> dict:
    """Replace the live generate artifact of the same name+kind, or insert it."""
    existing = await db.files.find_one(
        {
            "project_id": project_id,
            "original_filename": filename,
            "kind": kind,
            "is_deleted": {"$ne": True},
        },
        {"_id": 0},
    )
    data = content.encode("utf-8")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if existing:
        file_id = existing["id"]
        storage_path = existing.get("storage_path")
        try:
            r = put_object(
                f"{APP_NAME}/projects/{project_id}/{file_id}.{ext or 'txt'}",
                data,
                content_type,
            )
            storage_path = r["path"]
        except Exception:
            pass
        updates = {
            "size": len(data),
            "content_type": content_type,
            "storage_path": storage_path,
            "inline_content": content if storage_path is None else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.files.update_one({"id": file_id, "project_id": project_id}, {"$set": updates})
        doc = {**existing, **updates, "original_filename": filename, "kind": kind}
        return {k: v for k, v in doc.items() if k not in ("inline_content", "_id")}
    file_id = str(uuid.uuid4())
    storage_path = None
    try:
        r = put_object(f"{APP_NAME}/projects/{project_id}/{file_id}.{ext or 'txt'}", data, content_type)
        storage_path = r["path"]
    except Exception:
        pass
    doc = {
        "id": file_id,
        "project_id": project_id,
        "original_filename": filename,
        "ext": ext,
        "kind": kind,
        "size": len(data),
        "content_type": content_type,
        "storage_path": storage_path,
        "inline_content": content if storage_path is None else None,
        "is_deleted": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.files.insert_one(doc)
    return {k: v for k, v in doc.items() if k not in ("inline_content", "_id")}


async def _persist_generation_output(
    *,
    project_id: str,
    module: str,
    content: str,
    dut_name: str,
    methodology: str = "sv",
) -> Optional[dict]:
    text = (content or "").strip()
    if len(text) < 8:
        return None
    kind, filename = generation_artifact_meta(module, dut_name, methodology)
    return await _upsert_project_text_file(
        project_id=project_id,
        filename=filename,
        content=content,
        kind=kind,
        content_type="text/plain",
    )


async def _persist_project_text_file(
    *,
    project_id: str,
    filename: str,
    content: str,
    kind: str = "artifact",
    content_type: str = "text/plain",
) -> dict:
    name = await _unique_project_filename(project_id, filename)
    file_id = str(uuid.uuid4())
    data = content.encode("utf-8")
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    storage_path = None
    try:
        r = put_object(f"{APP_NAME}/projects/{project_id}/{file_id}.{ext or 'txt'}", data, content_type)
        storage_path = r["path"]
    except Exception:
        pass
    doc = {
        "id": file_id,
        "project_id": project_id,
        "original_filename": name,
        "ext": ext,
        "kind": kind,
        "size": len(data),
        "content_type": content_type,
        "storage_path": storage_path,
        "inline_content": content if storage_path is None else None,
        "is_deleted": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.files.insert_one(doc)
    return {k: v for k, v in doc.items() if k not in ("inline_content", "_id")}


@api.post("/synth/stream")
async def synth_stream(inp: SynthIn, user=Depends(get_current_user)):
    await require_project(inp.project_id, user["id"], "editor")
    multi_rev = inp.mode == "eqy" and bool(inp.gold_file_ids) and bool(inp.gate_file_ids)
    if not inp.rtl_file_ids and not multi_rev:
        raise HTTPException(400, "Provide at least one synthesizable RTL file")
    if inp.mode not in ("synth", "equiv", "eqy"):
        raise HTTPException(400, "mode must be synth, equiv, or eqy")
    run_id = str(uuid.uuid4())
    await db.synth_runs.insert_one(
        {
            "id": run_id,
            "project_id": inp.project_id,
            "user_id": user["id"],
            "mode": inp.mode,
            "status": "streaming",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    async def evgen():
        engine = "yosys" if YOSYS_BIN else "mock"
        if inp.mode == "eqy" and EQY_BIN and YOSYS_BIN:
            engine = "eqy"
        yield _sse({'type':'meta','synth_id': run_id,'engine': engine, 'mode': inp.mode})
        logs: List[str] = []
        status = "error"
        stats: dict = {}
        artifact_ids: List[str] = []
        note: Optional[str] = None

        if not YOSYS_BIN:
            msg = "[mock] Yosys unavailable. Use Docker/OSS CAD Suite for synthesis / LEC."
            logs.append(msg)
            yield _sse_log(msg, 'warn')
            status = "mock"
            stats = {"note": msg, "equivalence": None}
        else:
            with tempfile.TemporaryDirectory(prefix="chipsutra_synth_") as tmp:
                try:
                    gold_rel: List[str] = []
                    gate_rel: List[str] = []
                    if multi_rev:
                        # Separate subdirs so a revision pair with identical filenames does not collide.
                        gold_dir = os.path.join(tmp, "gold")
                        gate_dir = os.path.join(tmp, "gate")
                        os.makedirs(gold_dir, exist_ok=True)
                        os.makedirs(gate_dir, exist_ok=True)
                        gold_written = await _write_files_to_dir(inp.gold_file_ids, inp.project_id, gold_dir)
                        gate_written = await _write_files_to_dir(inp.gate_file_ids, inp.project_id, gate_dir)
                        if not gold_written or not gate_written:
                            raise RunInputError("Multi-revision LEC needs readable gold and gate files")
                        gold_rel = ["gold/" + os.path.basename(p) for p in gold_written]
                        gate_rel = ["gate/" + os.path.basename(p) for p in gate_written]
                        written = gold_written + gate_written
                    else:
                        written = await _write_files_to_dir(inp.rtl_file_ids, inp.project_id, tmp)
                        if not written:
                            raise RunInputError("No readable RTL files")
                    top = inp.top_module
                    if not top:
                        with open(written[0], encoding="utf-8", errors="ignore") as fh:
                            top = _extract_top_module(fh.read())
                    if not top:
                        raise RunInputError("top module not detected")
                    basenames = gold_rel if multi_rev else [os.path.basename(p) for p in written]
                    effective_mode = inp.mode
                    if inp.mode == "eqy" and not EQY_BIN:
                        note = fallback_equiv_note(True)
                        effective_mode = "equiv"
                        if multi_rev:
                            note += (
                                " Multi-revision compare needs eqy; ran the internal Yosys equiv "
                                "check on the gold revision only."
                            )
                        warn = f"[eqy] {note}"
                        logs.append(warn)
                        yield _sse_log(warn, 'warn')

                    # --- eqy path: compare two revisions, or RTL vs its own synthesized netlist ---
                    if inp.mode == "eqy" and EQY_BIN:
                        hash_paths = list(written)
                        if multi_rev:
                            msg = (
                                f"[eqy] multi-revision LEC: gold={', '.join(gold_rel)} "
                                f"vs gate={', '.join(gate_rel)}"
                            )
                            logs.append(msg)
                            yield _sse_log(msg, 'info')
                        else:
                            syn_script = synth_script(top, basenames)
                            ys = os.path.join(tmp, "chipsutra_synth.ys")
                            with open(ys, "w", encoding="utf-8") as fh:
                                fh.write(syn_script)
                            synth_cmd = [YOSYS_BIN, "-s", os.path.basename(ys)]
                            logs.append("$ " + " ".join(synth_cmd))
                            yield _sse_log(logs[-1], 'info')
                            pre = _ToolRun(
                                synth_cmd, cwd=tmp, logs=logs, timeout_s=90.0,
                                timeout_msg="Yosys synth (for eqy) timed out",
                            )
                            async for frame in pre.events():
                                yield frame
                            src = pre.rc
                            netlist = os.path.join(tmp, "synth_netlist.v")
                            if src != 0 or not os.path.isfile(netlist):
                                raise RunInputError("Could not synthesize gate netlist for eqy LEC")
                            gold_rel = basenames
                            gate_rel = ["synth_netlist.v"]
                            hash_paths.append(netlist)
                        cfg = eqy_config(top, gold_rel, gate_rel)
                        eqy_path = os.path.join(tmp, "chipsutra.eqy")
                        with open(eqy_path, "w", encoding="utf-8") as fh:
                            fh.write(cfg)
                        eqy_cmd = [EQY_BIN, "-f", "chipsutra.eqy"]
                        manifest = build_manifest(
                            engine="eqy",
                            mode="eqy",
                            command=eqy_cmd,
                            top_module=top,
                            file_hashes=sha256_paths(hash_paths),
                            extra={"gold": gold_rel, "gate": gate_rel, "multi_revision": multi_rev},
                        )
                        logs.append("$ " + " ".join(eqy_cmd))
                        yield _sse_log(logs[-1], 'info')
                        eqy = _ToolRun(
                            eqy_cmd, cwd=tmp, logs=logs, timeout_s=180.0,
                            timeout_msg="eqy timed out", level_of=_level_error_word,
                        )
                        async for frame in eqy.events():
                            yield frame
                        rc = eqy.rc
                        stats = parse_eqy_log("\n".join(logs))
                        stats.update(parse_yosys_log("\n".join(logs)))
                        stats["engine"] = "eqy"
                        status = "done" if rc == 0 and stats.get("equivalence") != "fail" and not stats.get("errors") else "error"
                        # also export synth artifacts from the gate netlist step
                        async for frame in _artifact_events(inp.project_id, tmp, _SYNTH_ARTIFACTS, artifact_ids):
                            yield frame
                        await db.synth_runs.update_one(
                            {"id": run_id},
                            {"$set": {
                                "manifest": manifest,
                                "stats": stats,
                                "top_module": top,
                                "artifact_ids": artifact_ids,
                                "note": note,
                            }},
                        )
                        yield _sse({'type':'stats','stats':stats, 'note': note})
                    else:
                        # synth or equiv (including eqy fallback)
                        # Exclude SVA / formal / check-only files from Yosys synthesis.
                        synth_basenames = [
                            fn for fn in basenames
                            if not re.search(r"(?:_formal|_sva|_checks|_tb|^tb_)\.(?:s?v)$", fn, re.I)
                        ] or basenames
                        script = (
                            synth_script(top, synth_basenames)
                            if effective_mode == "synth"
                            else equiv_script(top, synth_basenames)
                        )
                        ys = os.path.join(tmp, "chipsutra.ys")
                        with open(ys, "w", encoding="utf-8") as fh:
                            fh.write(script)
                        cmd = [YOSYS_BIN, "-s", os.path.basename(ys)]
                        manifest = build_manifest(
                            engine="yosys",
                            mode=effective_mode,
                            command=cmd,
                            top_module=top,
                            file_hashes=sha256_paths(written),
                            extra={"requested_mode": inp.mode, "note": note} if note else {"requested_mode": inp.mode},
                        )
                        logs.append("$ " + " ".join(cmd))
                        yield _sse_log(logs[-1], 'info')
                        yosys = _ToolRun(cmd, cwd=tmp, logs=logs, timeout_s=90.0, timeout_msg="Yosys timed out")
                        async for frame in yosys.events():
                            yield frame
                        rc = yosys.rc
                        stats = parse_yosys_log("\n".join(logs))
                        if note:
                            stats["note"] = note
                            stats["fallback"] = "yosys-equiv"
                        status = "done" if rc == 0 and not stats.get("errors") else "error"
                        if effective_mode == "synth" or inp.mode == "eqy":
                            async for frame in _artifact_events(inp.project_id, tmp, _SYNTH_ARTIFACTS, artifact_ids):
                                yield frame
                        await db.synth_runs.update_one(
                            {"id": run_id},
                            {"$set": {
                                "manifest": manifest,
                                "stats": stats,
                                "top_module": top,
                                "artifact_ids": artifact_ids,
                                "note": note,
                            }},
                        )
                        yield _sse({'type':'stats','stats':stats, 'note': note})
                except Exception as e:
                    logs.append(_client_error(e, "[synth]"))
                    yield _sse_log(logs[-1], 'error')
        await db.synth_runs.update_one(
            {"id": run_id},
            {"$set": {
                "status": status,
                "log": "\n".join(logs),
                "stats": stats,
                "artifact_ids": artifact_ids,
                "note": note,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
        yield _sse({'type':'done','status':status,'synth_id':run_id,'stats':stats,'artifact_ids':artifact_ids,'note':note})

    return _eda_stream(evgen, user_id=user["id"], coll=db.synth_runs, run_id=run_id, id_key="synth_id")


@api.get("/projects/{pid}/synth-runs")
async def list_synth_runs(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.synth_runs, pid, user["id"])


class CocotbScaffoldIn(BaseModel):
    rtl_file_id: str
    top_module: Optional[str] = None


@api.post("/projects/{pid}/scaffold/cocotb")
async def scaffold_cocotb(pid: str, inp: CocotbScaffoldIn, user=Depends(get_current_user)):
    await require_project(pid, user["id"], "editor")
    rtl = await db.files.find_one(
        {"id": inp.rtl_file_id, "project_id": pid, "is_deleted": {"$ne": True}},
        {"_id": 0},
    )
    if not rtl:
        raise HTTPException(404, "RTL file not found")
    text = _get_file_text(rtl)
    top = inp.top_module or _extract_top_module(text)
    if not top:
        raise HTTPException(400, "Could not detect top module")
    generated = render_cocotb_scaffold(top, rtl["original_filename"], rtl_text=text)
    docs = []
    for name, content in generated.items():
        saved = await _persist_project_text_file(
            project_id=pid,
            filename=name,
            content=content,
            kind="tb" if name.endswith(".py") or name == "Makefile" else "doc",
        )
        docs.append(saved)
    return {"top_module": top, "files": docs, "runner": "scaffold-only", "command": "make SIM=verilator"}


class CocotbStreamIn(BaseModel):
    project_id: str
    top_module: Optional[str] = None
    sim: str = "verilator"


@api.post("/cocotb/stream")
async def cocotb_stream(inp: CocotbStreamIn, user=Depends(get_current_user)):
    await require_project(inp.project_id, user["id"], "editor")
    files = await db.files.find(
        {"project_id": inp.project_id, "is_deleted": {"$ne": True}},
        {"_id": 0},
    ).to_list(200)
    makefile, test_py, rtl = pick_scaffold_files(files)
    if not makefile or not test_py:
        raise HTTPException(
            400,
            "No cocotb scaffold found. Use Project → cocotb to generate Makefile + test_*.py first.",
        )
    if not rtl:
        raise HTTPException(400, "No RTL (.v/.sv) files found in project")
    run_id = str(uuid.uuid4())
    await db.cocotb_runs.insert_one(
        {
            "id": run_id,
            "project_id": inp.project_id,
            "user_id": user["id"],
            "status": "streaming",
            "sim": inp.sim,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    async def evgen():
        logs: List[str] = []
        status = "error"
        stats: dict = {}
        has_make = has_tool("make")
        has_v = bool(VERILATOR_BIN)
        has_c = cocotb_available()
        engine = "cocotb" if (has_make and has_v and has_c) else "mock"
        yield _sse({'type':'meta','cocotb_run_id': run_id, 'engine': engine})

        if not has_c or not has_make or not has_v:
            missing = []
            if not has_c:
                missing.append("cocotb-config")
            if not has_make:
                missing.append("make")
            if not has_v:
                missing.append("verilator")
            msg = (
                f"[mock] Missing tools for cocotb run: {', '.join(missing)}. "
                "Install cocotb + Verilator + make (or use OSS CAD Suite / Docker), "
                "then re-run. Scaffold files remain in the project."
            )
            logs.append(msg)
            yield _sse_log(msg, 'warn')
            status = "mock"
            stats = {"missing": missing, "status_hint": "mock"}
        else:
            with tempfile.TemporaryDirectory(prefix="chipsutra_cocotb_") as tmp:
                try:
                    write_docs = [makefile, test_py] + list(rtl)
                    written_paths = []
                    for f in write_docs:
                        content = _get_file_text(f)
                        if content is None:
                            continue
                        local_name = re.sub(r"[^A-Za-z0-9_.\-]", "_", f["original_filename"])
                        if local_name.lower() == "makefile":
                            local_name = "Makefile"
                        p = os.path.join(tmp, local_name)
                        with open(p, "w", encoding="utf-8") as fh:
                            fh.write(content)
                        written_paths.append(p)
                    try:
                        cmd = build_make_cmd(inp.sim or "verilator")
                    except RuntimeError:
                        raise RunInputError("make not found on PATH (cocotb needs GNU make)") from None
                    manifest = build_manifest(
                        engine="cocotb",
                        mode="make",
                        command=cmd,
                        top_module=inp.top_module,
                        file_hashes=sha256_paths(written_paths),
                        extra={"makefile": makefile.get("original_filename"), "test": test_py.get("original_filename")},
                    )
                    logs.append("$ " + " ".join(cmd))
                    yield _sse_log(logs[-1], 'info')
                    make = _ToolRun(
                        cmd, cwd=tmp, logs=logs, timeout_s=180.0, timeout_msg="cocotb make timed out",
                        level_of=lambda ln: "error" if "error" in ln.lower() or "fail" in ln.lower() else "info",
                        env={**os.environ},
                    )
                    async for frame in make.events():
                        yield frame
                    rc = make.rc
                    stats = parse_cocotb_log("\n".join(logs))
                    status = "done" if rc == 0 else "error"
                    await db.cocotb_runs.update_one(
                        {"id": run_id},
                        {"$set": {"manifest": manifest, "stats": stats}},
                    )
                except Exception as e:
                    logs.append(_client_error(e, "[cocotb]"))
                    yield _sse_log(logs[-1], 'error')

        await db.cocotb_runs.update_one(
            {"id": run_id},
            {"$set": {
                "status": status,
                "log": "\n".join(logs),
                "stats": stats,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
        yield _sse({'type':'done','status':status,'cocotb_run_id':run_id,'stats':stats})

    return _eda_stream(evgen, user_id=user["id"], coll=db.cocotb_runs, run_id=run_id, id_key="cocotb_run_id")


@api.get("/projects/{pid}/cocotb-runs")
async def list_cocotb_runs(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.cocotb_runs, pid, user["id"])


class OpenStaScaffoldIn(BaseModel):
    rtl_file_id: Optional[str] = None
    top_module: Optional[str] = None
    clock_name: str = "clk"
    period_ns: float = 10.0
    netlist_filename: str = "synth_netlist.v"


@api.post("/projects/{pid}/scaffold/opensta")
async def scaffold_opensta(pid: str, inp: OpenStaScaffoldIn, user=Depends(get_current_user)):
    """Generate chipsutra.sdc + opensta.tcl scaffold (not a full STA run — liberty required)."""
    await require_project(pid, user["id"], "editor")
    top = inp.top_module
    netlist_name = inp.netlist_filename
    if inp.rtl_file_id:
        rtl = await db.files.find_one(
            {"id": inp.rtl_file_id, "project_id": pid, "is_deleted": {"$ne": True}},
            {"_id": 0},
        )
        if not rtl:
            raise HTTPException(404, "RTL file not found")
        if not top:
            top = _extract_top_module(_get_file_text(rtl) or "")
        # Prefer a project synth_netlist.v artifact if present
        arts = await db.files.find(
            {
                "project_id": pid,
                "is_deleted": {"$ne": True},
                "original_filename": {"$regex": r"^synth_netlist"},
            },
            {"_id": 0},
        ).sort("created_at", -1).to_list(1)
        if arts:
            netlist_name = arts[0]["original_filename"]
    sdc = default_sdc_stub(inp.clock_name or "clk", float(inp.period_ns or 10.0))
    tcl = build_sta_tcl(
        netlist=netlist_name,
        liberty=None,
        sdc="chipsutra.sdc",
        top=top,
    )
    note = (
        "OpenSTA scaffold only — full timing needs a liberty (.lib) file. "
        "Install `sta`/`opensta`, place liberty beside the TCL, then run: sta opensta.tcl"
    )
    docs = []
    for name, content, kind in (
        ("chipsutra.sdc", sdc, "constraint"),
        ("opensta.tcl", tcl, "script"),
    ):
        saved = await _persist_project_text_file(project_id=pid, filename=name, content=content, kind=kind)
        docs.append(saved)
    return {
        "files": docs,
        "top_module": top,
        "netlist": netlist_name,
        "note": note,
        "opensta_available": bool(sta_bin()),
        "runner": "scaffold-only",
    }


class StaRunIn(BaseModel):
    project_id: str
    netlist_file_id: Optional[str] = None
    liberty_file_id: Optional[str] = None
    sdc_file_id: Optional[str] = None
    top_module: Optional[str] = None
    clock_name: str = "clk"
    period_ns: float = 10.0
    max_paths: int = 10


async def _sta_pick_netlist(pid: str, file_id: Optional[str]) -> Optional[dict]:
    """Explicit netlist file, else the newest synth_netlist* artifact in the project."""
    if file_id:
        return await db.files.find_one(
            {"id": file_id, "project_id": pid, "is_deleted": {"$ne": True}},
            {"_id": 0},
        )
    docs = await db.files.find(
        {
            "project_id": pid,
            "is_deleted": {"$ne": True},
            "original_filename": {"$regex": r"^synth_netlist"},
        },
        {"_id": 0},
    ).sort("created_at", -1).to_list(1)
    return docs[0] if docs else None


def _sta_local_name(fdoc: dict, fallback: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.\-]", "_", fdoc.get("original_filename") or "")
    return name or fallback


@api.post("/sta/stream")
async def sta_stream(inp: StaRunIn, user=Depends(get_current_user)):
    """Full OpenSTA timing run (SSE). Falls back to a mock run when sta or a liberty is missing."""
    await require_project(inp.project_id, user["id"], "editor")
    netlist_doc = await _sta_pick_netlist(inp.project_id, inp.netlist_file_id)
    if not netlist_doc:
        raise HTTPException(
            404,
            "No netlist found. Run Synthesis first (it saves synth_netlist.v) or pass netlist_file_id.",
        )
    liberty_doc = None
    if inp.liberty_file_id:
        liberty_doc = await db.files.find_one(
            {"id": inp.liberty_file_id, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
            {"_id": 0},
        )
        if not liberty_doc:
            raise HTTPException(404, "Liberty file not found")
    sdc_doc = None
    if inp.sdc_file_id:
        sdc_doc = await db.files.find_one(
            {"id": inp.sdc_file_id, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
            {"_id": 0},
        )
        if not sdc_doc:
            raise HTTPException(404, "SDC file not found")

    run_id = str(uuid.uuid4())
    await db.sta_runs.insert_one(
        {
            "id": run_id,
            "project_id": inp.project_id,
            "user_id": user["id"],
            "status": "streaming",
            "netlist_file_id": netlist_doc["id"],
            "liberty_file_id": (liberty_doc or {}).get("id"),
            "sdc_file_id": (sdc_doc or {}).get("id"),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    async def evgen():
        logs: List[str] = []
        status = "error"
        stats: dict = {}
        note: Optional[str] = None
        binary = sta_bin()
        demo_path = None if liberty_doc else demo_liberty_path()
        if binary and liberty_doc:
            engine = "opensta"
        elif binary and demo_path:
            engine = "opensta_demo"
        else:
            engine = "mock"
        top = inp.top_module or _extract_top_module(_get_file_text(netlist_doc))
        yield _sse({'type':'meta','sta_id': run_id,'engine': engine,'top_module': top})

        if engine == "mock":
            missing = []
            if not binary:
                missing.append("sta/opensta binary")
            if not liberty_doc and not demo_path:
                missing.append("liberty (.lib) file")
            note = (
                f"[mock] Timing not run — missing: {', '.join(missing)}. "
                "Install OpenSTA (`sta`) via OSS CAD Suite / Docker. "
                "ChipSutra ships backend/fixtures/chipsutra_demo.lib for smoke; "
                "sky130/foundry .lib for real STA — see docs/STA_LIBERTY.md."
            )
            logs.append(note)
            yield _sse_log(note, 'warn')
            status = "mock"
            stats = {"missing": missing, "status_hint": "mock", "engine": "opensta"}
        else:
            with tempfile.TemporaryDirectory(prefix="chipsutra_sta_") as tmp:
                try:
                    netlist_name = _sta_local_name(netlist_doc, "netlist.v")
                    netlist_path = os.path.join(tmp, netlist_name)
                    with open(netlist_path, "w", encoding="utf-8") as fh:
                        fh.write(_get_file_text(netlist_doc))
                    written = [netlist_path]

                    liberty_name = _sta_local_name(liberty_doc, "library.lib") if liberty_doc else "chipsutra_demo.lib"
                    if liberty_doc:
                        liberty_text = _get_file_text(liberty_doc)
                    else:
                        liberty_text = Path(demo_path).read_text(encoding="utf-8")
                        yield _sse_log('[sta] using ChipSutra demo liberty (not a foundry PDK)', 'info')
                    liberty_path = os.path.join(tmp, liberty_name)
                    with open(liberty_path, "w", encoding="utf-8") as fh:
                        fh.write(liberty_text)
                    written.append(liberty_path)
                    if not liberty_is_plausible(liberty_text):
                        warn = (
                            f"[sta] {liberty_name} does not look like a liberty file "
                            "(no library/cell sections) — link_design will probably fail"
                        )
                        logs.append(warn)
                        yield _sse_log(warn, 'warn')

                    if sdc_doc:
                        sdc_name = _sta_local_name(sdc_doc, "chipsutra.sdc")
                        sdc_text = _get_file_text(sdc_doc)
                    else:
                        sdc_name = "chipsutra.sdc"
                        sdc_text = default_sdc_stub(inp.clock_name or "clk", float(inp.period_ns or 10.0))
                        msg = f"[sta] No SDC supplied — generated a default stub ({inp.clock_name} @ {inp.period_ns}ns)"
                        logs.append(msg)
                        yield _sse_log(msg, 'info')
                    sdc_path = os.path.join(tmp, sdc_name)
                    with open(sdc_path, "w", encoding="utf-8") as fh:
                        fh.write(sdc_text)
                    written.append(sdc_path)

                    tcl = build_sta_tcl(
                        netlist=netlist_name,
                        liberty=liberty_name,
                        sdc=sdc_name,
                        top=top,
                        max_paths=max(1, int(inp.max_paths or 10)),
                    )
                    tcl_name = "chipsutra_sta.tcl"
                    with open(os.path.join(tmp, tcl_name), "w", encoding="utf-8") as fh:
                        fh.write(tcl)
                    cmd = sta_command(tcl_name)
                    manifest = build_manifest(
                        engine="opensta",
                        mode="sta",
                        command=cmd,
                        top_module=top,
                        file_hashes=sha256_paths(written),
                        extra={"netlist": netlist_name, "liberty": liberty_name, "sdc": sdc_name},
                    )
                    logs.append("$ " + " ".join(cmd))
                    yield _sse_log(logs[-1], 'info')
                    sta = _ToolRun(
                        cmd, cwd=tmp, logs=logs, timeout_s=300.0,
                        timeout_msg="OpenSTA timed out after 300s", level_of=_level_error_word,
                    )
                    async for frame in sta.events():
                        yield frame
                    rc = sta.rc
                    stats = parse_sta_log("\n".join(logs))
                    status = "done" if rc == 0 and not stats.get("errors") else "error"
                    await db.sta_runs.update_one(
                        {"id": run_id},
                        {"$set": {"manifest": manifest, "stats": stats, "top_module": top}},
                    )
                except Exception as e:
                    logs.append(_client_error(e, "[sta]"))
                    yield _sse_log(logs[-1], 'error')

        yield _sse({'type':'stats','stats':stats,'note':note})
        await db.sta_runs.update_one(
            {"id": run_id},
            {"$set": {
                "status": status,
                "log": "\n".join(logs),
                "stats": stats,
                "top_module": top,
                "note": note,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
        yield _sse({'type':'done','status':status,'sta_id':run_id,'stats':stats,'note':note})

    return _eda_stream(evgen, user_id=user["id"], coll=db.sta_runs, run_id=run_id, id_key="sta_id")


@api.get("/projects/{pid}/sta-runs")
async def list_sta_runs(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.sta_runs, pid, user["id"])


# ---- One-click Lab: lint → sim → synth → STA ----
class LabIn(BaseModel):
    project_id: str
    rtl_file_ids: List[str] = Field(default_factory=list)
    tb_file_id: Optional[str] = None
    top_module: Optional[str] = None
    skip_sim: bool = False
    sim_time_ns: int = 1000
    liberty_file_id: Optional[str] = None
    sdc_file_id: Optional[str] = None
    clock_name: str = "clk"
    period_ns: float = 10.0
    stop_on_fail: bool = True
    scaffold_sta: bool = True


async def _iter_sse_json(body_iterator):
    """Parse SSE `data: {...}` frames from a StreamingResponse body iterator."""
    buf = ""
    async for chunk in body_iterator:
        text = chunk.decode("utf-8", errors="ignore") if isinstance(chunk, (bytes, bytearray)) else str(chunk)
        buf += text
        while "\n\n" in buf:
            part, buf = buf.split("\n\n", 1)
            line = part.strip()
            if not line.startswith("data:"):
                continue
            try:
                yield json.loads(line[5:].strip())
            except Exception:
                continue


@api.post("/lab/plan")
async def lab_plan(inp: LabIn, user=Depends(get_current_user)):
    """Return the stage plan for a project without running tools."""
    await require_project(inp.project_id, user["id"], "viewer")
    files = await db.files.find(
        {"project_id": inp.project_id, "is_deleted": {"$ne": True}},
        {"_id": 0},
    ).to_list(500)
    buckets = classify_hdl_files(files)
    rtl_ids = list(inp.rtl_file_ids) or [f["id"] for f in buckets["rtl"]]
    tb_id = inp.tb_file_id or (buckets["tb"][0]["id"] if buckets["tb"] else None)
    stages = plan_lab_stages(
        has_rtl=bool(rtl_ids),
        has_tb=bool(tb_id),
        skip_sim=bool(inp.skip_sim),
        has_verible=has_tool("verible_lint"),
    )
    return {
        "rtl_file_ids": rtl_ids,
        "tb_file_id": tb_id,
        "liberty_file_id": inp.liberty_file_id or (buckets["liberty"][0]["id"] if buckets["liberty"] else None),
        "sdc_file_id": inp.sdc_file_id or (buckets["sdc"][0]["id"] if buckets["sdc"] else None),
        "stages": stages,
    }


@api.post("/lab/stream")
async def lab_stream(inp: LabIn, user=Depends(get_current_user)):
    """Compose lint → (sim) → synth → STA into one SSE stream."""
    await require_project(inp.project_id, user["id"], "editor")
    files = await db.files.find(
        {"project_id": inp.project_id, "is_deleted": {"$ne": True}},
        {"_id": 0},
    ).to_list(500)
    buckets = classify_hdl_files(files)
    rtl_ids = list(inp.rtl_file_ids) or [f["id"] for f in buckets["rtl"]]
    if not rtl_ids:
        raise HTTPException(400, "No synthesizable RTL files found for Lab pipeline")
    tb_id = inp.tb_file_id
    if tb_id is None and buckets["tb"]:
        tb_id = buckets["tb"][0]["id"]
    liberty_id = inp.liberty_file_id or (buckets["liberty"][0]["id"] if buckets["liberty"] else None)
    sdc_id = inp.sdc_file_id or (buckets["sdc"][0]["id"] if buckets["sdc"] else None)
    stages = plan_lab_stages(
        has_rtl=True,
        has_tb=bool(tb_id),
        skip_sim=bool(inp.skip_sim),
        has_verible=has_tool("verible_lint"),
    )
    lab_id = str(uuid.uuid4())
    await db.lab_runs.insert_one(
        {
            "id": lab_id,
            "project_id": inp.project_id,
            "user_id": user["id"],
            "status": "streaming",
            "stages": [s["id"] for s in stages],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    async def evgen():
        results: List[dict] = []
        yield _sse({'type': 'meta', 'lab_id': lab_id, 'stages': stages})

        for stage in stages:
            sid = stage["id"]
            yield _sse({'type': 'stage_start', 'stage': sid, 'label': stage['label']})
            status = "error"
            note = None
            try:
                if sid == "verible":
                    rtl_docs = [f for f in files if f.get("id") in set(rtl_ids)]
                    named = [
                        (f.get("original_filename") or "dut.sv", _get_file_text(f))
                        for f in rtl_docs
                    ]
                    vr = run_verible_lint(named)
                    status = vr.get("status") or "error"
                    note = vr.get("note")
                    for line in (vr.get("log") or note or "verible lint").splitlines()[:40]:
                        if line:
                            yield _sse({'type': 'log', 'stage': sid, 'level': 'info', 'line': line})
                    resp = None
                elif sid == "lint":
                    resp = await simulate_stream(
                        SimulateIn(
                            project_id=inp.project_id,
                            rtl_file_ids=rtl_ids,
                            tb_file_id=tb_id,
                            top_module=inp.top_module,
                            mode="lint",
                            use_lint_policy=True,
                        ),
                        user,
                    )
                elif sid == "sim":
                    resp = await simulate_stream(
                        SimulateIn(
                            project_id=inp.project_id,
                            rtl_file_ids=rtl_ids,
                            tb_file_id=tb_id,
                            top_module=inp.top_module,
                            mode="run",
                            sim_time_ns=max(50, int(inp.sim_time_ns or 1000)),
                            use_lint_policy=True,
                        ),
                        user,
                    )
                elif sid == "synth":
                    resp = await synth_stream(
                        SynthIn(
                            project_id=inp.project_id,
                            rtl_file_ids=rtl_ids,
                            top_module=inp.top_module,
                            mode="synth",
                        ),
                        user,
                    )
                elif sid == "sta":
                    nonlocal_sdc = sdc_id
                    if inp.scaffold_sta and not nonlocal_sdc:
                        try:
                            scaffolded = await scaffold_opensta(
                                inp.project_id,
                                OpenStaScaffoldIn(
                                    rtl_file_id=rtl_ids[0],
                                    top_module=inp.top_module,
                                    clock_name=inp.clock_name or "clk",
                                    period_ns=float(inp.period_ns or 10.0),
                                ),
                                user,
                            )
                            if isinstance(scaffolded, dict):
                                for fdoc in scaffolded.get("files") or []:
                                    fname = (fdoc.get("original_filename") or "").lower()
                                    if fname.endswith(".sdc") and fdoc.get("id"):
                                        nonlocal_sdc = fdoc["id"]
                                        break
                                msg = "[lab] OpenSTA SDC scaffold generated"
                                yield _sse({'type': 'log', 'stage': sid, 'level': 'info', 'line': msg})
                        except Exception as e:
                            warn = _client_error(e, "[lab] STA scaffold skipped")
                            yield _sse({'type': 'log', 'stage': sid, 'level': 'warn', 'line': warn})
                    resp = await sta_stream(
                        StaRunIn(
                            project_id=inp.project_id,
                            netlist_file_id=None,
                            liberty_file_id=liberty_id,
                            sdc_file_id=nonlocal_sdc,
                            top_module=inp.top_module,
                            clock_name=inp.clock_name or "clk",
                            period_ns=float(inp.period_ns or 10.0),
                        ),
                        user,
                    )
                else:
                    yield _sse({'type': 'log', 'stage': sid, 'level': 'error', 'line': f'unknown stage {sid}'})
                    resp = None

                if resp is not None:
                    async for event in _iter_sse_json(resp.body_iterator):
                        et = event.get("type")
                        if et == "done":
                            status = event.get("status") or "error"
                            note = event.get("note") or note
                            yield _sse({**event, 'stage': sid})
                        elif et == "log":
                            yield _sse({**event, 'stage': sid})
                        elif et in ("meta", "stats", "artifact", "lint_report"):
                            yield _sse({**event, 'stage': sid})
                            if et == "stats" and event.get("note"):
                                note = event.get("note")
            except HTTPException as he:
                status = "error"
                msg = f"[lab] {sid} HTTP {he.status_code}: {he.detail}"
                yield _sse({'type': 'log', 'stage': sid, 'level': 'error', 'line': msg})
            except Exception as e:
                status = "error"
                msg = _client_error(e, f"[lab] {sid} failed")
                yield _sse({'type': 'log', 'stage': sid, 'level': 'error', 'line': msg})

            failed = stage_failed(sid, status)
            results.append({"stage": sid, "status": status, "failed": failed, "note": note})
            yield _sse({'type': 'stage_done', 'stage': sid, 'status': status, 'failed': failed, 'note': note})
            if failed and inp.stop_on_fail:
                yield _sse({'type': 'log', 'stage': sid, 'level': 'error', 'line': f'[lab] aborting pipeline after {sid} failure'})
                break

        overall = pipeline_status(results)
        await db.lab_runs.update_one(
            {"id": lab_id},
            {
                "$set": {
                    "status": overall,
                    "results": results,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
            },
        )
        yield _sse({'type': 'done', 'status': overall, 'lab_id': lab_id, 'results': results})

    return StreamingResponse(evgen(), media_type="text/event-stream", headers=_SSE_HEADERS)


@api.get("/projects/{pid}/lab-runs")
async def list_lab_runs(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.lab_runs, pid, user["id"])


# ---- CDC / RDC analyzer (heuristic + optional Yosys JSON) ----
class CdcIn(BaseModel):
    project_id: str
    rtl_file_ids: List[str] = Field(default_factory=list)
    engine: str = "auto"  # auto | heuristic | yosys-json | deep
    top_module: Optional[str] = None


@api.post("/cdc/analyze")
async def cdc_analyze(inp: CdcIn, user=Depends(get_current_user)):
    await require_project(inp.project_id, user["id"], "editor")
    if not inp.rtl_file_ids:
        raise HTTPException(400, "Provide at least one RTL file")
    if inp.engine not in ("auto", "heuristic", "yosys-json", "deep"):
        raise HTTPException(400, "engine must be auto, heuristic, yosys-json, or deep")
    fdocs = await db.files.find(
        {"id": {"$in": inp.rtl_file_ids}, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
        {"_id": 0},
    ).to_list(50)
    files = []
    for f in fdocs:
        text = _get_file_text(f)
        if text:
            files.append((f.get("original_filename") or f["id"], text))
    heuristic = analyze_rtl_texts(files)
    structural = None
    note = None
    used_engine = "heuristic"

    deep = None
    if inp.engine in ("auto", "deep") and files:
        try:
            deep = analyze_deep(files)
        except Exception as e:
            deep = None
            note = _client_error(e, "Deep CDC engine failed") + "; using heuristic findings only"

    want_yosys = inp.engine in ("auto", "yosys-json")
    if want_yosys and YOSYS_BIN and files:
        try:
            with tempfile.TemporaryDirectory(prefix="chipsutra_cdc_") as tmp:
                written = await _write_files_to_dir(inp.rtl_file_ids, inp.project_id, tmp)
                if not written:
                    raise RunInputError("No readable RTL for Yosys CDC")
                top = inp.top_module
                if not top:
                    with open(written[0], encoding="utf-8", errors="ignore") as fh:
                        top = _extract_top_module(fh.read())
                if not top:
                    raise RunInputError("top module not detected for Yosys CDC")
                basenames = [os.path.basename(p) for p in written]
                script = synth_script(top, basenames, write_verilog=False)
                ys = os.path.join(tmp, "cdc.ys")
                with open(ys, "w", encoding="utf-8") as fh:
                    fh.write(script)
                yosys = _ToolRun(
                    [YOSYS_BIN, "-s", "cdc.ys"], cwd=tmp, logs=[], timeout_s=90.0,
                    timeout_msg="Yosys CDC synth timed out", emit=False,
                )
                async with acquire_compute_slot("eda", user_id=user["id"]):
                    rc = await yosys.run()
                if yosys.timed_out:
                    raise RunInputError(yosys.timeout_msg)
                json_path = os.path.join(tmp, "synth.json")
                if rc != 0 or not os.path.isfile(json_path):
                    raise RunInputError("Yosys did not produce synth.json for CDC")
                with open(json_path, encoding="utf-8", errors="ignore") as fh:
                    structural = analyze_yosys_json(fh.read(), filename="synth.json")
                used_engine = "yosys-json"
        except Exception as e:
            note = _client_error(e, "Yosys-JSON CDC unavailable") + "; using heuristic only"
            structural = None
            used_engine = "heuristic"
            if inp.engine == "yosys-json":
                # still return heuristic with clear fallback rather than hard-fail
                note = _client_error(e, "Requested yosys-json failed") + ". Fell back to heuristic."
    elif want_yosys and not YOSYS_BIN:
        note = "Yosys not on PATH — CDC used heuristic engine only"
        if inp.engine == "yosys-json":
            note = "Yosys not on PATH; fell back to heuristic CDC"

    if inp.engine == "heuristic":
        result = heuristic
        used_engine = "heuristic"
    elif structural and inp.engine == "yosys-json":
        result = structural
        used_engine = "yosys-json"
    elif structural:
        result = merge_cdc_results(heuristic, structural)
        used_engine = "merged"
    else:
        result = heuristic
        used_engine = "heuristic"

    if deep is not None:
        result = merge_deep(result, deep)
        used_engine = "deep" if used_engine == "heuristic" else f"{used_engine}+deep"

    result = dict(result)
    result["requested_engine"] = inp.engine
    result["engine_used"] = used_engine
    if note:
        result["note"] = note

    run_id = str(uuid.uuid4())
    doc = {
        "id": run_id,
        "project_id": inp.project_id,
        "user_id": user["id"],
        **result,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.cdc_runs.insert_one(doc)
    result["cdc_run_id"] = run_id
    return result


@api.get("/projects/{pid}/cdc")
async def list_cdc_runs(pid: str, user=Depends(get_current_user)):
    return await _recent_runs(db.cdc_runs, pid, user["id"])

# Add a new AI module: formal_hints (LLM)
MODULE_PROMPTS["formal_hints"] = "You are a formal-verification expert. Given the RTL below, generate 8–12 SVA-style formal properties suitable for SymbiYosys / JasperGold: mix of `assert property`, `assume property`, and `cover property`. Include a short comment for each explaining the intent and expected proof depth. Output only SystemVerilog code."


class FormalPackIn(BaseModel):
    spec: str = ""
    prompt: str = ""
    dut: str = "dut"
    depth: int = 20
    sby_log: Optional[str] = None
    rtl: str = ""


@api.post("/formal/pack")
async def formal_pack_from_spec(inp: FormalPackIn, user=Depends(get_current_user)):
    """Spec IR and/or RTL text → SVA + .sby. Optional CEX log classification."""
    from formal_pack import build_formal_pack, classify_cex

    pack = build_formal_pack(
        inp.spec,
        prompt=inp.prompt,
        dut=inp.dut or "dut",
        depth=inp.depth,
        rtl_text=inp.rtl or "",
    )
    if inp.sby_log:
        pack["cex_debug"] = classify_cex(inp.sby_log, prior_sva=pack.get("sva") or "")
    return pack


class FormalFromDesignIn(BaseModel):
    project_id: str
    rtl_file_ids: List[str] = Field(default_factory=list)
    spec: str = ""
    persist: bool = True
    depth: int = 16
    dut: Optional[str] = None
    use_llm: bool = False


@api.post("/formal/from-design")
async def formal_from_design(inp: FormalFromDesignIn, user=Depends(get_current_user)):
    """Infer SVA from selected RTL and/or pasted spec. Persist as {dut}_formal.sv."""
    await require_project(inp.project_id, user["id"], "editor")
    rtl_blob = ""
    if inp.rtl_file_ids:
        fdocs = await db.files.find(
            {"id": {"$in": inp.rtl_file_ids[:20]}, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
            {"_id": 0},
        ).to_list(20)
        rtl_blob = "\n\n".join(_get_file_text(f) for f in fdocs if _get_file_text(f))
    if not rtl_blob.strip() and not (inp.spec or "").strip():
        raise HTTPException(400, "Provide RTL file ids and/or a spec")
    if inp.use_llm and rtl_blob.strip():
        async def _sva_llm(p: str) -> str:
            txt, _ = await _llm_complete_once(p, module="formal_hints", num_predict=700)
            return txt
        pack = await enrich_sva_with_llm(
            rtl_text=rtl_blob,
            spec_text=inp.spec or "",
            dut=inp.dut or "",
            depth=inp.depth,
            llm_complete=_sva_llm,
        )
    else:
        pack = build_auto_formal(
            rtl_text=rtl_blob,
            spec_text=inp.spec or "",
            prompt=inp.spec or "",
            dut=inp.dut or "",
            depth=inp.depth,
        )
    saved = None
    if inp.persist and pack.get("sva"):
        dut_name = pack.get("ir", {}).get("dut") or inp.dut or "dut"
        saved = await _persist_generation_output(
            project_id=inp.project_id,
            module="formal_hints",
            content=pack["sva"],
            dut_name=dut_name,
        )
    pack["saved_file"] = (
        {"id": saved.get("id"), "name": saved.get("original_filename"), "kind": saved.get("kind")}
        if saved
        else None
    )
    return pack


class DebugClassifyIn(BaseModel):
    tool_log: str = ""
    prior_output: Optional[str] = None


class TbArchitectureIn(BaseModel):
    sv: str = ""
    tb_methodology: Optional[str] = None
    ports: List[dict] = Field(default_factory=list)


class DvPackIn(BaseModel):
    project_id: str
    file_ids: List[str] = []
    tb_methodology: str = "sv"


class VendorPackIn(BaseModel):
    project_id: str
    rtl_file_ids: List[str] = []
    tb_file_id: Optional[str] = None


@api.post("/debug/classify")
async def debug_classify_log(inp: DebugClassifyIn, user=Depends(get_current_user)):
    """Ranked fail causes from a sim/lint log. No LLM."""
    _ = user
    return classify_log(inp.tool_log or "", prior_code=inp.prior_output or "")


@api.post("/tb/architecture")
async def tb_architecture(inp: TbArchitectureIn, user=Depends(get_current_user)):
    """Layered / UVM architecture graph from generated SV. No LLM."""
    _ = user
    if not (inp.sv or "").strip():
        raise HTTPException(400, "Provide generated testbench SystemVerilog")
    return analyze_tb_architecture(inp.sv, methodology_hint=inp.tb_methodology or "")


@api.post("/tb/review")
async def tb_review(inp: TbArchitectureIn, user=Depends(get_current_user)):
    """Quality review of generated SV: fake goldens, noop constraints, missing ports."""
    _ = user
    if not (inp.sv or "").strip():
        raise HTTPException(400, "Provide generated testbench SystemVerilog")
    return review_generated_tb(
        inp.sv,
        ports=inp.ports or [],
        methodology_hint=inp.tb_methodology or "",
    )


@api.post("/generate/pack")
async def generate_dv_pack(inp: DvPackIn, user=Depends(get_current_user)):
    """TB + SVA + covergroup + testplan ZIP from parsed RTL (skeleton, no LLM)."""
    from dv_pack import build_dv_pack, dv_pack_zip

    await require_project(inp.project_id, user["id"], "editor")
    ids = list(inp.file_ids or [])
    fdocs = []
    if ids:
        fdocs = await db.files.find(
            {"id": {"$in": ids}, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
            {"_id": 0},
        ).to_list(20)
    if not fdocs:
        fdocs = await db.files.find(
            {
                "project_id": inp.project_id,
                "is_deleted": {"$ne": True},
                "$or": [
                    {"ext": {"$in": ["v", "sv"]}},
                    {"original_filename": {"$regex": r"\.(v|sv)$", "$options": "i"}},
                ],
            },
            {"_id": 0},
        ).to_list(20)
    rtl = "\n\n".join(_get_file_text(f) for f in fdocs if _get_file_text(f))
    if not rtl.strip():
        raise HTTPException(400, "Upload RTL (.v/.sv) before generating a DV pack")
    pack = build_dv_pack(rtl, methodology=inp.tb_methodology or "sv")
    blob = dv_pack_zip(pack)
    dut = (pack.get("dut") or "dut").replace(" ", "_")
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="chipsutra_{dut}_dv_pack.zip"'},
    )


@api.post("/simulate/vendor-pack")
async def simulate_vendor_pack(inp: VendorPackIn, user=Depends(get_current_user)):
    """UVM filelist + Questa/VCS/Xcelium scripts. Not a Verilator run."""
    from commercial_sim_pack import build_vendor_files, vendor_pack_zip

    await require_project(inp.project_id, user["id"], "editor")
    ids = list(inp.rtl_file_ids or [])
    if inp.tb_file_id and inp.tb_file_id not in ids:
        ids.append(inp.tb_file_id)
    fdocs = await db.files.find(
        {"id": {"$in": ids}, "project_id": inp.project_id, "is_deleted": {"$ne": True}},
        {"_id": 0},
    ).to_list(30)
    sources = []
    tb_sv = ""
    tb_name = "tb.sv"
    for f in fdocs:
        name = f.get("original_filename") or "src.sv"
        body = _get_file_text(f)
        sources.append((name, body))
        if inp.tb_file_id and f.get("id") == inp.tb_file_id:
            tb_sv = body
            tb_name = name
    if not sources:
        raise HTTPException(400, "Select RTL/TB files for the vendor pack")
    files = build_vendor_files(sources, tb_name=tb_name, tb_sv=tb_sv)
    blob = vendor_pack_zip(files)
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="chipsutra_uvm_vendor_pack.zip"'},
    )


# ---- GitHub Actions CI ----
@api.get("/ci/github-workflow")
async def ci_github_workflow():
    """Return a downloadable GitHub Actions workflow YAML for ChipSutra."""
    yaml = """name: ChipSutra Verification
on:
  pull_request:
    paths: ['**/*.v', '**/*.sv', '**/*.vhd', '**/*.md']
  workflow_dispatch:

jobs:
  chipsutra-verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Install Verilator
        run: sudo apt-get update && sudo apt-get install -y verilator
      - name: Lint RTL with Verilator
        run: |
          for f in $(git diff --name-only origin/main...HEAD | grep -E '\\.(v|sv)$'); do
            echo "Linting $f"
            verilator --lint-only -Wno-fatal "$f" || exit 1
          done
      - name: Trigger ChipSutra AI review (optional)
        if: env.CHIPSUTRA_TOKEN != ''
        env:
          CHIPSUTRA_TOKEN: ${{ secrets.CHIPSUTRA_TOKEN }}
          CHIPSUTRA_API: ${{ vars.CHIPSUTRA_API }}
          GITHUB_REPOSITORY: ${{ github.repository }}
          PR_NUMBER: ${{ github.event.number }}
          GITHUB_SHA: ${{ github.sha }}
          BASE_SHA: ${{ github.event.pull_request.base.sha }}
        run: |
          python3 - <<'PY'
          import json, os, subprocess, urllib.request
          base = os.environ.get("BASE_SHA") or "HEAD~1"
          head = os.environ.get("GITHUB_SHA") or "HEAD"
          try:
              diff = subprocess.check_output(["git", "diff", f"{base}...{head}"], text=True, errors="replace")
          except subprocess.CalledProcessError:
              diff = ""
          payload = json.dumps({
              "repo": os.environ.get("GITHUB_REPOSITORY", ""),
              "pr": str(os.environ.get("PR_NUMBER") or ""),
              "sha": head,
              "diff": diff,
              "comment": True,
          }).encode()
          url = (os.environ.get("CHIPSUTRA_API") or "https://chipsutra.ai/api").rstrip("/") + "/ci/webhook"
          req = urllib.request.Request(
              url, data=payload,
              headers={
                  "Authorization": "Bearer " + os.environ["CHIPSUTRA_TOKEN"],
                  "Content-Type": "application/json",
              },
              method="POST",
          )
          urllib.request.urlopen(req, timeout=60)
          PY
"""
    return Response(content=yaml, media_type="text/yaml", headers={"Content-Disposition": "attachment; filename=chipsutra.yml"})

class CIWebhookIn(BaseModel):
    repo: str = "local"
    pr: Optional[str] = None
    sha: Optional[str] = None
    event: Optional[str] = "pull_request"
    diff: Optional[str] = None
    comment: bool = False


@api.post("/ci/webhook")
async def ci_webhook(inp: CIWebhookIn, user=Depends(get_current_user)):
    """Review a PR diff (lint + classify). Optionally post a GitHub comment."""
    from ci_review import maybe_post_github_comment, review_diff

    review = review_diff(inp.diff or "")
    doc = {
        "id": str(uuid.uuid4()),
        "user_id": user["id"],
        "repo": inp.repo,
        "pr": inp.pr,
        "sha": inp.sha,
        "event": inp.event,
        "status": "done" if review.get("ok") else "needs_attention",
        "review": review,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    posted = {"posted": False}
    if inp.comment and inp.pr:
        posted = maybe_post_github_comment(
            repo=inp.repo,
            pr=str(inp.pr),
            body=review.get("comment") or "",
        )
        doc["github_comment"] = posted
    await db.ci_events.insert_one(doc)
    doc.pop("_id", None)
    return {"ok": True, "event_id": doc["id"], "review": review, "github_comment": posted}


@api.post("/ci/review-diff")
async def ci_review_diff(inp: CIWebhookIn, user=Depends(get_current_user)):
    """Paste a unified diff for an on-box review (no GitHub required)."""
    from ci_review import review_diff

    return review_diff(inp.diff or "")

@api.get("/ci/events")
async def list_ci_events(user=Depends(get_current_user)):
    docs = await db.ci_events.find({"user_id": user["id"]}, {"_id": 0}).sort("created_at", -1).limit(50).to_list(50)
    return docs

# ---- End-to-end bounded Agentic AI pipeline (Phase 1 of docs/AGENTIC_AI_PLAN.md) ----
class AgentRunIn(BaseModel):
    spec_text: str = Field(..., min_length=1, max_length=60000)
    project_id: Optional[str] = None
    model_provider: str = "ollama"
    model_name: str = ""
    use_llm: bool = True
    auto_promote: bool = False
    max_steps: int = Field(8, ge=1, le=12)
    max_llm_calls: int = Field(3, ge=0, le=6)
    max_repair_rounds: int = Field(2, ge=0, le=3)
    max_debug_rounds: int = Field(2, ge=1, le=3)
    enable_llm_subblocks: bool = Field(True)
    parallel_stages: bool = Field(False)
    target_verdict: str = Field("verified_oss")
    min_mutation_kill_rate: float = Field(0.60, ge=0.0, le=1.0)
    require_formal_pass: bool = Field(False)
    require_vplan_closed: bool = Field(False)
    require_tables_translated: bool = Field(False)
    methodology: str = Field("pure_sv")
    max_wall_s: float = Field(300.0, ge=5.0, le=600.0)


@api.post("/agent/parse-spec-file")
async def parse_agent_spec_file(
    file: UploadFile = File(...),
    user=Depends(get_current_user),
):
    """Extract clean spec text + metadata from an uploaded PDF/DOCX/MD/TXT/SVD/RDL file."""
    from spec_ingest import load_spec_bundle
    from rtlgen.reg_importers import detect_and_import_registers

    _ = user
    raw = await file.read()
    fname = file.filename or "spec.txt"
    reg_res = None
    try:
        reg_res = detect_and_import_registers(raw, filename=fname)
    except Exception:
        reg_res = None
    if reg_res is not None:
        regs, engine = reg_res
        lines = [f"# Imported Registers ({fname}, engine={engine})", "", "## Register Map", "| Offset | Name | Width | Access | Reset |", "|---|---|---|---|---|"]
        for r in regs:
            lines.append(f"| 0x{r.offset:X} | {r.name} | {r.width} | {r.access} | 0x{r.reset_value:X} |")
        txt = "\n".join(lines)
        return {
            "filename": fname,
            "extractor_used": engine,
            "clean_text": txt[:60000],
            "tables_count": 1,
            "figures_count": 0,
            "warnings": [],
        }

    bundle = load_spec_bundle(raw, filename=fname)
    return {
        "filename": fname,
        "extractor_used": bundle.extractor_used,
        "clean_text": (bundle.clean_text or "")[:60000],
        "tables_count": len(bundle.tables),
        "figures_count": len(bundle.figures),
        "warnings": list(bundle.warnings),
    }


@api.post("/agent/run")
async def run_agent_endpoint(inp: AgentRunIn, user=Depends(get_current_user)):
    """Stream the bounded, tool-verified end-to-end Agentic AI pipeline over SSE."""
    from agent_orchestrator import AgentBudget, AgentGoal, run_agentic_pipeline

    if inp.project_id:
        _agent_proj = await require_project(inp.project_id, user["id"], "viewer")
        agent_tenant = str(_agent_proj.get("org_id") or _agent_proj.get("user_id") or user["id"])
    else:
        agent_tenant = str(user.get("org_id") or user["id"])

    budget = AgentBudget(
        max_steps=inp.max_steps,
        max_llm_calls=inp.max_llm_calls,
        max_repair_rounds=inp.max_repair_rounds,
        max_debug_rounds=inp.max_debug_rounds,
        enable_llm_subblocks=inp.enable_llm_subblocks,
        parallel_stages=inp.parallel_stages,
        max_wall_s=inp.max_wall_s,
    )
    goal = AgentGoal(
        target_verdict=inp.target_verdict if inp.target_verdict in ("draft", "sim_pass", "verified_oss") else "verified_oss",
        min_mutation_kill_rate=inp.min_mutation_kill_rate,
        require_formal_pass=inp.require_formal_pass,
        require_vplan_closed=inp.require_vplan_closed,
        require_tables_translated=inp.require_tables_translated,
        methodology="uvm" if str(inp.methodology or "").strip().lower() == "uvm" else "pure_sv",
    )

    def _build_spec2rtl_prompt(prompt_or_spec: str, spec_contract) -> str:
        from agent_orchestrator import compact_spec_for_llm
        from hsir import build_hsir, hsir_prompt_block
        from knowledge_graph import get_default_graph
        from rtlgen.shell import shell_prompt_block

        if "module " in prompt_or_spec and "VERIFIED SUB-BLOCKS" not in prompt_or_spec:
            return prompt_or_spec
        shell_hint = shell_prompt_block(spec_contract) if spec_contract is not None else ""
        hsir_hint = ""
        kg_hint = ""
        if "VERIFIED SUB-BLOCKS" in prompt_or_spec:
            spec_part, sub_part = prompt_or_spec.split("\n\nVERIFIED SUB-BLOCKS", 1)
            body_for_llm = f"{compact_spec_for_llm(spec_part)}\n\nVERIFIED SUB-BLOCKS{sub_part}"
            spec_only = spec_part
        else:
            body_for_llm = compact_spec_for_llm(prompt_or_spec)
            spec_only = prompt_or_spec
        if spec_contract is not None:
            try:
                hsir_hint = hsir_prompt_block(build_hsir(spec_only, contract=spec_contract).to_dict())
            except Exception:
                hsir_hint = ""
            try:
                port_names = [p.name for p in (getattr(spec_contract, "ports", None) or []) if getattr(p, "name", "")]
                ctx = get_default_graph().format_context_for_spec(spec_only, port_names=port_names, max_chars=420)
                if ctx:
                    kg_hint = f"PROTOCOL GRAPH:\n{ctx}"
            except Exception:
                kg_hint = ""
        return "\n\n".join(p for p in (hsir_hint, kg_hint, shell_hint, body_for_llm) if p)

    async def _call_spec2rtl_llm(prompt_or_spec: str, spec_contract, *, provider: str, model: str, tier: str, num_predict: int) -> str:
        from tb_lint import extract_sv

        full_prompt = _build_spec2rtl_prompt(prompt_or_spec, spec_contract)
        # ALWAYS override Ollama's Modelfile SYSTEM prompt with an explicit RTL-only prompt for spec2rtl.
        sys_prompt = (
            "You are ChipSutra-VLSI, a principal SystemVerilog RTL engineer. "
            "Given the specification, generate ONLY synthesizable `module ... endmodule` RTL code that is Verilator -Wall clean. "
            "Do NOT emit a testbench, interface, class, mailbox, $dumpfile, $finish, or delay-based clock generator."
        )
        async with acquire_compute_slot("llm", user_id=user["id"]):
            raw, _mod = await _llm_complete_once(
                full_prompt,
                system=sys_prompt,
                provider=provider,
                model=model,
                tier=tier,
                module="spec2rtl",
                num_predict=num_predict,
            )
        return extract_sv(raw) or raw

    async def _rtl_llm_fn(prompt_or_spec: str, spec_contract) -> str:
        n_ports = len(getattr(spec_contract, "ports", None) or [])
        np_budget = 2048 if n_ports >= 10 else 1536
        return await _call_spec2rtl_llm(
            prompt_or_spec,
            spec_contract,
            provider=inp.model_provider or "ollama",
            model=inp.model_name or "",
            tier="3b",
            num_predict=np_budget,
        )

    _tier2_model = (os.environ.get("CHIPSUTRA_TIER2_MODEL") or "").strip()
    _tier2_provider = (os.environ.get("CHIPSUTRA_TIER2_PROVIDER") or inp.model_provider or "ollama").strip()

    async def _escalate_llm_fn(prompt_or_spec: str, spec_contract) -> str:
        return await _call_spec2rtl_llm(
            prompt_or_spec,
            spec_contract,
            provider=_tier2_provider,
            model=_tier2_model,
            tier="7b",
            num_predict=2048,
        )

    async def _stream():
        q: asyncio.Queue = asyncio.Queue()

        async def _on_event(ev: Dict[str, Any]):
            await q.put(_sse({"type": "progress", **ev}))

        async def _run():
            try:
                from agent_orchestrator import build_default_adapters, rtl_with_leaves

                adapters = build_default_adapters(methodology=goal.methodology)
                async with acquire_compute_slot("eda", user_id=user["id"]):
                    res = await run_agentic_pipeline(
                        inp.spec_text,
                        budget=budget,
                        goal=goal,
                        rtl_llm_fn=_rtl_llm_fn if inp.use_llm else None,
                        escalate_llm_fn=_escalate_llm_fn if (inp.use_llm and _tier2_model) else None,
                        on_event=_on_event,
                        **adapters,
                    )
                promotion = None
                if inp.auto_promote and res.verdict == "verified_oss":
                    from tb_promote import auto_promote_verified

                    promotion = auto_promote_verified(
                        rtl=rtl_with_leaves(res.rtl, res.leaf_rtl),
                        tb_sv=res.tb_sv,
                        verdict=res.verdict,
                        mutation=res.mutation,
                        dut_name=(res.rtl_summary.get("top") or ""),
                        tenant=agent_tenant,
                        promoted_by=str(user.get("email") or user["id"]),
                    )
                await q.put(_sse({
                    "type": "done",
                    "result": res.to_dict(),
                    "manifest": res.manifest,
                    "promotion": promotion,
                    "rtl": res.rtl,
                    "tb_sv": res.tb_sv,
                }))
            except ComputeBusyError as busy:
                await q.put(_sse({
                    "type": "error",
                    "error": _COMPUTE_BUSY_MSG,
                    "retry_after_s": busy.retry_after_s,
                }))
            except Exception as exc:
                await q.put(_sse({"type": "error", "error": _generation_error(exc)}))
            finally:
                await q.put(None)

        task = asyncio.create_task(_run())
        try:
            while True:
                item = await q.get()
                if item is None:
                    break
                yield item
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(_stream(), media_type="text/event-stream", headers=_SSE_HEADERS)


class AdminGoldenPromoteIn(BaseModel):
    rtl: str = Field(..., min_length=1, max_length=200000)
    tb_sv: str = Field(..., min_length=1, max_length=200000)
    dut_name: str = ""
    protocol: str = "generic"
    tenant: str = ""
    supersedes_id: str = ""
    note: str = ""


class AdminGoldenRevokeIn(BaseModel):
    reason: str = ""


@api.get("/goldens")
async def list_goldens_endpoint(
    all_tenants: bool = False,
    include_inactive: bool = False,
    user=Depends(get_current_user),
):
    """List promoted goldens visible to the caller's tenant (admins may inspect all)."""
    from tb_promote import list_promoted_goldens

    is_admin = user.get("role") == "admin"
    tenant = str(user.get("org_id") or user["id"])
    rows = list_promoted_goldens(
        tenant=tenant,
        all_tenants=bool(all_tenants and is_admin),
        include_inactive=bool(include_inactive and is_admin),
    )
    return {"goldens": rows, "count": len(rows)}


@api.post("/admin/goldens/promote")
async def admin_promote_golden_endpoint(inp: AdminGoldenPromoteIn, user=Depends(get_current_user)):
    """Admin-curated golden promotion/update. Still enforces real sim + mutant-kill proof."""
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin role required")
    from tb_promote import try_promote

    async with acquire_compute_slot("eda", user_id=user["id"]):
        res = await asyncio.to_thread(
            try_promote,
            rtl=inp.rtl,
            tb_sv=inp.tb_sv,
            dut_name=inp.dut_name,
            protocol=inp.protocol,
            note=inp.note,
            tenant=inp.tenant or str(user.get("org_id") or user["id"]),
            source="admin_update",
            promoted_by=str(user.get("email") or user["id"]),
            supersedes_id=inp.supersedes_id,
        )
    if not res.get("ok"):
        raise HTTPException(422, detail=res)
    return res


@api.delete("/admin/goldens/{golden_id}")
async def admin_revoke_golden_endpoint(
    golden_id: str,
    reason: str = Query("", max_length=300),
    user=Depends(get_current_user),
):
    """Admin rollback/revocation of a promoted golden (append-only audit log)."""
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin role required")
    from tb_promote import admin_revoke_golden

    res = admin_revoke_golden(
        golden_id,
        revoked_by=str(user.get("email") or user["id"]),
        reason=reason,
    )
    if not res.get("ok"):
        status = 404 if res.get("reason") == "not_found" else 409
        raise HTTPException(status, detail=res)
    return res


@api.get("/admin/goldens/digest")
async def admin_goldens_digest_endpoint(
    min_count: int = Query(1, ge=1, le=100),
    user=Depends(get_current_user),
):
    """Admin digest of promoted goldens + verified failfix clusters for global PR promotion."""
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin role required")
    from tb_promote import golden_learning_digest

    return golden_learning_digest(min_count=min_count)


# ---- Include router ----
app.include_router(api)
