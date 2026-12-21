"""Immutable sign-off evidence records.

A chip is not signed off because a testbench passed. It is signed off because
there is a record that says: *this* RTL (SHA), with *this* bench (SHA), ran on
*this* simulator (name + version), with *these* seeds and *these* tools, under
*these* gates, with *these* waivers owned by *these* people until *this* date,
and re-running it reproduces the same result.

This module builds, hashes, verifies and gates that record. It never upgrades
a Verilator run into vendor sign-off: `tool_of_record` stays false unless a
commercial simulator actually produced the run, and the decision text says so.

Two profiles:

- ``readiness``  — laptop/OSS evidence (Verilator, Yosys, SBY). Block-level
  "we are not blind" evidence. Coverage and formal are conditions, not blockers.
- ``signoff``    — a sign-off candidate. Requires a commercial simulator of
  record, coverage data, and a mutation run. Missing any of them is a blocker.

A waiver can turn a failed required gate into a condition, but only when it has
an owner and a future expiry. An expired or ownerless waiver is inert.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.claims import PASSING_CLAIM_LABELS, checker_is_independent, default_checker_source

RECORD_VERSION = "1.0"

# Engines whose results a tier-1 customer would accept as tool of record.
COMMERCIAL_SIMULATORS = frozenset(
    {
        "vcs",
        "xcelium",
        "incisive",
        "questa",
        "modelsim",
        "riviera",
        "vsim",
        "dsim",
    }
)

PROFILE_READINESS = "readiness"
PROFILE_SIGNOFF = "signoff"
_PROFILES = frozenset({PROFILE_READINESS, PROFILE_SIGNOFF})

# Design scope of a record. Levels above block need more evidence; the gate
# function raises the bar rather than pretending the block evidence covers them.
LEVELS = {
    "block": {"coverage_required": False, "formal_required": False, "min_mutants": 3},
    "ip": {"coverage_required": True, "formal_required": False, "min_mutants": 3},
    "subsystem": {"coverage_required": True, "formal_required": True, "min_mutants": 3},
    "soc": {"coverage_required": True, "formal_required": True, "min_mutants": 3},
    "chiplet": {"coverage_required": True, "formal_required": True, "min_mutants": 3},
    "interchiplet": {"coverage_required": True, "formal_required": True, "min_mutants": 3},
}

DEFAULT_MIN_KILL_RATE = 0.8
DEFAULT_COVERAGE_THRESHOLD = 70.0


# --------------------------------------------------------------------------
# hashing helpers
# --------------------------------------------------------------------------
def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()


def canonical_json(doc: Any) -> str:
    """Stable serialisation for hashing (sorted keys, no whitespace drift)."""
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_doc(doc: Any, *, drop: Sequence[str] = ()) -> str:
    body = {k: v for k, v in (doc or {}).items() if k not in set(drop)}
    return sha256_text(canonical_json(body))


def _norm_engine(name: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def is_commercial_simulator(engine: Optional[str]) -> bool:
    e = _norm_engine(engine)
    if not e:
        return False
    return any(c in e for c in COMMERCIAL_SIMULATORS)


def artifacts_digest(artifacts: Dict[str, Any]) -> str:
    """One digest over every (role, path, sha) in the record's artifacts."""
    rows: List[Tuple[str, str, str]] = []
    for role, items in (artifacts or {}).items():
        if not isinstance(items, list):
            continue
        for it in items:
            if isinstance(it, dict):
                rows.append((role, str(it.get("path") or ""), str(it.get("sha256") or "")))
    rows.sort()
    return sha256_text(canonical_json(rows))


def artifact_entry(path: str, content: str) -> Dict[str, str]:
    return {"path": str(path), "sha256": sha256_text(content), "bytes": str(len(content or ""))}


# --------------------------------------------------------------------------
# waivers
# --------------------------------------------------------------------------
def _parse_date(val: Any) -> Optional[date]:
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, str) and val.strip():
        try:
            return date.fromisoformat(val.strip()[:10])
        except ValueError:
            return None
    return None


def waiver_state(waiver: Dict[str, Any], *, today: Optional[date] = None) -> Dict[str, Any]:
    """A waiver only counts if it has an owner and has not expired."""
    today = today or datetime.now(timezone.utc).date()
    owner = str((waiver or {}).get("owner") or "").strip()
    reason = str((waiver or {}).get("reason") or "").strip()
    gate = str((waiver or {}).get("gate") or "").strip()
    expires = _parse_date((waiver or {}).get("expires"))
    problems: List[str] = []
    if not gate:
        problems.append("no gate id")
    if not owner:
        problems.append("no owner")
    if not reason:
        problems.append("no reason")
    if expires is None:
        problems.append("no expiry date")
    elif expires < today:
        problems.append(f"expired {expires.isoformat()}")
    return {
        "id": str((waiver or {}).get("id") or ""),
        "gate": gate,
        "owner": owner,
        "expires": expires.isoformat() if expires else None,
        "valid": not problems,
        "problems": problems,
    }


def apply_waivers(
    gates: List[Dict[str, Any]],
    waivers: Optional[Sequence[Dict[str, Any]]],
    *,
    today: Optional[date] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Downgrade a failing gate to 'waived' when a valid waiver covers it."""
    states = [waiver_state(w, today=today) for w in (waivers or [])]
    valid = {s["gate"]: s for s in states if s["valid"]}
    out: List[Dict[str, Any]] = []
    for g in gates:
        g2 = dict(g)
        if g2.get("status") == "fail" and g2.get("id") in valid:
            w = valid[g2["id"]]
            g2["status"] = "waived"
            g2["detail"] = (g2.get("detail") or "") + f" [waived by {w['id'] or 'unnamed'}, owner {w['owner']}, until {w['expires']}]"
        out.append(g2)
    return out, states


# --------------------------------------------------------------------------
# gates
# --------------------------------------------------------------------------
def _gate(
    gid: str,
    *,
    required: bool,
    passed: Optional[bool],
    detail: str = "",
    evidence: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if passed is True:
        status = "pass"
    elif passed is False:
        status = "fail"
    else:
        status = "missing"
    return {
        "id": gid,
        "required": bool(required),
        "status": status,
        "detail": (detail or "")[:400],
        **(evidence or {}),
    }


def build_gates(
    *,
    profile: str = PROFILE_READINESS,
    level: str = "block",
    compile_ok: Optional[bool] = None,
    sim_pass: Optional[bool] = None,
    claim_label: str = "",
    checker_source: str = "",
    simulator: Optional[Dict[str, Any]] = None,
    mutation: Optional[Dict[str, Any]] = None,
    coverage: Optional[Dict[str, Any]] = None,
    formal: Optional[Dict[str, Any]] = None,
    min_kill_rate: float = DEFAULT_MIN_KILL_RATE,
    coverage_threshold: float = DEFAULT_COVERAGE_THRESHOLD,
    strategies: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Ordered gate list. `required` is what makes a blocker.

    `strategies`: findings from the multi-algorithm plan (exhaustive, equivalence,
    seed regression, ...). Only added as a gate when strategies ran; any
    blocking finding is a functional failure and fails the gate.
    """
    prof = (profile or PROFILE_READINESS).lower()
    if prof not in _PROFILES:
        prof = PROFILE_READINESS
    lvl = (level or "block").lower()
    rules = LEVELS.get(lvl, LEVELS["block"])
    signoff = prof == PROFILE_SIGNOFF
    gates: List[Dict[str, Any]] = []

    gates.append(
        _gate(
            "g_compile",
            required=True,
            passed=compile_ok,
            detail="Verilator/commercial elaboration of RTL + TB" if compile_ok is not None else "no compile run recorded",
        )
    )

    gates.append(
        _gate(
            "g_sim",
            required=True,
            passed=sim_pass,
            detail="simulation PASS on clean DUT" if sim_pass is not None else "no simulation run recorded",
        )
    )

    label = (claim_label or "").lower()
    source = (checker_source or "").lower() or (default_checker_source(label) if label == "golden" else "")
    if not source:
        independent: Optional[bool] = None
        ind_detail = "checker source not recorded"
    else:
        independent = checker_is_independent(source)
        ind_detail = (
            f"checker source '{source}' is independent of the RTL under test"
            if independent
            else f"checker source '{source}' is not independent of the RTL, so it cannot show spec conformance"
        )
    if label in ("unproven", "refuse"):
        gates.append(
            _gate(
                "g_claim",
                required=True,
                passed=False,
                detail=(
                    f"bench claim is '{label}': no independent predictor, so a PASS "
                    "proves the bench ran, not that the DUT is correct"
                ),
            )
        )
    else:
        gates.append(
            _gate(
                "g_claim",
                required=True,
                passed=True if label in PASSING_CLAIM_LABELS else None,
                detail=f"bench claim '{label or 'unknown'}'",
            )
        )
    gates.append(_gate("g_independent_checker", required=signoff, passed=independent, detail=ind_detail))

    # tool of record
    sim_engine = (simulator or {}).get("engine")
    commercial = bool((simulator or {}).get("commercial")) or is_commercial_simulator(sim_engine)
    gates.append(
        _gate(
            "g_tool_of_record",
            required=signoff,
            passed=commercial,
            detail=(
                f"{sim_engine or 'no simulator'} recorded"
                if commercial
                else (
                    f"{sim_engine or 'no simulator'} is not a commercial sign-off simulator "
                    "(Verilator/Yosys/SBY evidence is not a tapeout certificate)"
                )
            ),
        )
    )

    mut = mutation or {}
    total = mut.get("total") or 0
    try:
        total_i = int(total)
    except (TypeError, ValueError):
        total_i = 0
    kill_rate = mut.get("kill_rate")
    min_mut = int(rules.get("min_mutants") or 3)
    if not mut or total_i == 0:
        gates.append(
            _gate(
                "g_mutation",
                required=signoff,
                passed=None if not signoff else False,
                detail="no mutation run recorded",
            )
        )
    else:
        kr_ok = isinstance(kill_rate, (int, float)) and float(kill_rate) >= float(min_kill_rate)
        gates.append(
            _gate(
                "g_mutation",
                required=signoff,
                passed=bool(kr_ok and total_i >= min_mut),
                detail=(
                    f"kill_rate={kill_rate} over {total_i} mutants "
                    f"(need >= {min_kill_rate} and >= {min_mut}); "
                    f"survived={mut.get('survived')}"
                ),
            )
        )

    cov = coverage or {}
    cov_overall = cov.get("overall")
    cov_required = bool(rules.get("coverage_required")) or signoff
    if cov_overall is None:
        gates.append(
            _gate(
                "g_coverage",
                required=cov_required,
                passed=None if not cov_required else False,
                detail="no coverage artifact — holes unknown",
            )
        )
    else:
        try:
            pct = float(cov_overall)
        except (TypeError, ValueError):
            pct = 0.0
        gates.append(
            _gate(
                "g_coverage",
                required=cov_required,
                passed=pct >= float(coverage_threshold),
                detail=f"overall {pct:.1f}% (threshold {coverage_threshold}%), source={cov.get('source') or 'unknown'}",
            )
        )

    fml = formal or {}
    fstatus = str(fml.get("status") or "").lower()
    fprover = str(fml.get("prover") or "").lower()
    formal_required = bool(rules.get("formal_required")) or signoff
    if not fstatus or fstatus in ("missing", "none"):
        gates.append(
            _gate(
                "g_formal",
                required=formal_required,
                passed=None if not formal_required else False,
                detail="no formal/property run — assertions unproven",
            )
        )
    elif fprover == "verilator_sva":
        sva_ok = fstatus in ("pass", "proven", "done", "success")
        gates.append(
            _gate(
                "g_formal",
                required=formal_required,
                passed=False if signoff else sva_ok,
                detail=(
                    "verilator_sva runs bounded dynamic SVA assertions, not an SMT/commercial formal proof required for signoff profile"
                    if signoff
                    else (
                        "bounded dynamic SVA assertions passed via verilator_sva (not an unbounded SMT proof)"
                        if sva_ok
                        else "SVA assertion violation detected via verilator_sva"
                    )
                ),
            )
        )
    else:
        gates.append(
            _gate(
                "g_formal",
                required=formal_required,
                passed=fstatus in ("pass", "proven", "done", "success"),
                detail=f"formal status '{fstatus}' via {fml.get('prover') or 'unknown prover'}",
            )
        )

    found = [s for s in (strategies or []) if isinstance(s, dict) and s.get("id")]
    if found:
        blocking = [s for s in found if s.get("blocking")]
        parts = [
            f"{s['id']}: {s.get('status') or 'unknown'}"
            + (" (proof)" if s.get("proof") else "")
            + (f" via {s['engine']}" if s.get("engine") else "")
            for s in found
        ]
        gates.append(
            _gate(
                "g_strategies",
                required=True,
                passed=not blocking,
                detail=("BLOCKING " if blocking else "") + "; ".join(parts),
            )
        )

    return gates


def compact_strategies(strategies: Optional[Sequence[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    keys = ("id", "status", "engine", "proof_kind", "proof", "blocking", "detail")
    return [
        {k: s.get(k) for k in keys}
        for s in (strategies or [])
        if isinstance(s, dict) and s.get("id")
    ]


def decide(
    gates: Sequence[Dict[str, Any]],
    *,
    profile: str = PROFILE_READINESS,
    waivers: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """PASS / CONDITIONAL_PASS / FAIL plus the exact reasons."""
    blockers: List[str] = []
    conditions: List[str] = []
    for g in gates:
        status = g.get("status")
        if status == "pass":
            continue
        line = f"{g['id']}: {g.get('detail') or status}"
        if status == "waived":
            conditions.append(f"waived — {line}")
        elif g.get("required") and status in ("fail", "missing"):
            blockers.append(line)
        else:
            conditions.append(line)

    if blockers:
        verdict = "FAIL"
    elif conditions:
        verdict = "CONDITIONAL_PASS"
    else:
        verdict = "PASS"

    return {
        "status": verdict,
        "profile": profile,
        "blockers": blockers,
        "conditions": conditions,
        "meaning": (
            "ChipSutra evidence record. PASS/ CONDITIONAL_PASS describe the gates in "
            "this record only; they are not a vendor tapeout certificate and do not "
            "replace the signing authority's own review."
        ),
    }


def build_record(
    *,
    project_id: str = "",
    dut_name: str = "dut",
    top_module: Optional[str] = None,
    level: str = "block",
    profile: str = PROFILE_READINESS,
    protocol: str = "generic",
    claim_label: str = "",
    checker_source: str = "",
    generation_id: Optional[str] = None,
    artifacts: Optional[Dict[str, Any]] = None,
    simulator: Optional[Dict[str, Any]] = None,
    tool_versions: Optional[Dict[str, Any]] = None,
    compile_ok: Optional[bool] = None,
    sim_pass: Optional[bool] = None,
    seeds: Optional[Sequence[Any]] = None,
    sim_log: str = "",
    mutation: Optional[Dict[str, Any]] = None,
    coverage: Optional[Dict[str, Any]] = None,
    formal: Optional[Dict[str, Any]] = None,
    waivers: Optional[Sequence[Dict[str, Any]]] = None,
    min_kill_rate: float = DEFAULT_MIN_KILL_RATE,
    coverage_threshold: float = DEFAULT_COVERAGE_THRESHOLD,
    reproduce_command: Optional[Sequence[str]] = None,
    reviewer: Optional[str] = None,
    created_at: Optional[str] = None,
    today: Optional[date] = None,
    strategies: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build a hash-stamped evidence record. record_id covers all content."""
    arts = dict(artifacts or {})
    arts["combined_digest"] = artifacts_digest(arts)

    sim_engine = (simulator or {}).get("engine")
    sim_doc = {
        "engine": sim_engine,
        "version": (simulator or {}).get("version"),
        "commercial": bool((simulator or {}).get("commercial")) or is_commercial_simulator(sim_engine),
        "is_tool_of_record": is_commercial_simulator(sim_engine),
        "provenance": (simulator or {}).get("provenance") or "local",
    }

    gates = build_gates(
        profile=profile,
        level=level,
        compile_ok=compile_ok,
        sim_pass=sim_pass,
        claim_label=claim_label,
        checker_source=checker_source,
        simulator=sim_doc,
        mutation=mutation,
        coverage=coverage,
        formal=formal,
        min_kill_rate=min_kill_rate,
        coverage_threshold=coverage_threshold,
        strategies=strategies,
    )
    gates, waiver_states = apply_waivers(gates, waivers, today=today)
    decision = decide(gates, profile=profile, waivers=waivers)

    seeds_list = [s for s in (seeds or []) if s is not None]

    record: Dict[str, Any] = {
        "chipsutra_signoff_record": RECORD_VERSION,
        "created_at": created_at or datetime.now(timezone.utc).isoformat(),
        "project_id": project_id,
        "generation_id": generation_id,
        "design": {
            "dut": dut_name,
            "top_module": top_module or dut_name,
            "level": (level or "block").lower(),
            "protocol": protocol,
            "claim": claim_label,
            "checker_source": checker_source or None,
        },
        "artifacts": arts,
        "simulator": sim_doc,
        "tool_versions": tool_versions or {},
        "runs": {
            "compile": {"ok": compile_ok},
            "sim": {
                "pass": sim_pass,
                "seeds": seeds_list,
                "log_sha256": sha256_text(sim_log) if sim_log else None,
                "log_bytes": len(sim_log or ""),
            },
            "mutation": {
                "kill_rate": (mutation or {}).get("kill_rate"),
                "killed": (mutation or {}).get("killed"),
                "survived": (mutation or {}).get("survived"),
                "invalid": (mutation or {}).get("invalid"),
                "total": (mutation or {}).get("total"),
                "baseline_pass": (mutation or {}).get("baseline_pass"),
            },
            "coverage": {
                "overall": (coverage or {}).get("overall"),
                "source": (coverage or {}).get("source"),
                "count": (coverage or {}).get("count"),
            },
            "formal": {
                "status": (formal or {}).get("status"),
                "prover": (formal or {}).get("prover"),
            },
        },
        "gates": gates,
        "waivers": waiver_states,
        "decision": decision,
        "reviewer": reviewer,
        "reproduce": {
            "command": list(reproduce_command or []),
            "seeds": seeds_list,
            "note": "Re-run with the same RTL/TB SHAs, simulator version and seeds to reproduce.",
        },
        "signature": {"signed_by": None, "signed_at": None},
    }
    if strategies:
        record["runs"]["strategies"] = compact_strategies(strategies)

    record["record_id"] = "sha256:" + sha256_doc(record, drop=("record_id",))
    return record


def restate_waivers(
    record: Dict[str, Any],
    *,
    waivers: Sequence[Dict[str, Any]],
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Re-derive the decision on an existing record with a new waiver set.

    Waivers are the one thing allowed to move a verdict without new simulation
    evidence, so the re-stamp keeps the original runs and artifacts intact and
    only recomputes gates/decision. The change of verdict is therefore auditable.
    """
    out = dict(record or {})
    # Start from a clean slate: undo any previously waived status first.
    base: List[Dict[str, Any]] = []
    for g in (record or {}).get("gates") or []:
        g2 = dict(g)
        if g2.get("status") == "waived":
            g2["status"] = "fail"
            detail = str(g2.get("detail") or "")
            g2["detail"] = detail.split(" [waived by")[0]
        base.append(g2)
    gates, states = apply_waivers(base, waivers, today=today)
    out["gates"] = gates
    out["waivers"] = states
    out["decision"] = decide(gates, profile=(record or {}).get("decision", {}).get("profile") or PROFILE_READINESS)
    # A restated verdict is a new statement of record: any prior signature is void.
    out["signature"] = {"signed_by": None, "signed_at": None, "note": "void — waivers restated"}
    out["record_id"] = "sha256:" + sha256_doc(out, drop=("record_id",))
    return out


_CRYPTO_SIG_KEYS = ("scheme", "public_key", "signed_digest", "ed25519_sig")


def _ed25519_keypair_from_secret(secret: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    seed = hashlib.sha256(f"chipsutra-signoff-ed25519:v1:{secret}".encode("utf-8")).digest()
    priv = Ed25519PrivateKey.from_private_bytes(seed)
    pub_hex = priv.public_key().public_bytes_raw().hex()
    return priv, pub_hex


def signoff_public_key_hex(secret: str) -> str:
    """Deterministic Ed25519 public key (hex) derived from `secret` for external verifiers."""
    _, pub_hex = _ed25519_keypair_from_secret(secret)
    return pub_hex


def sign_record(
    record: Dict[str, Any],
    *,
    signed_by: str,
    signed_at: Optional[str] = None,
    note: str = "",
    signer_user_id: Optional[str] = None,
    signer_email: Optional[str] = None,
    signing_secret: Optional[str] = None,
) -> Dict[str, Any]:
    """Attach a human acceptance (+ optional Ed25519 attestation) and re-stamp the content hash.

    The signature is part of the record content, so it must be applied before
    the record is frozen. Signing after a record was stamped invalidates it.
    """
    out = dict(record or {})
    sig_obj: Dict[str, Any] = {
        "signed_by": (signed_by or "").strip(),
        "signed_at": signed_at or datetime.now(timezone.utc).isoformat(),
        "note": (note or "").strip(),
    }
    if signer_user_id:
        sig_obj["signer_user_id"] = str(signer_user_id)
    if signer_email:
        sig_obj["signer_email"] = str(signer_email).strip().lower()
    out["signature"] = sig_obj

    if signing_secret and signing_secret.strip():
        priv, pub_hex = _ed25519_keypair_from_secret(signing_secret.strip())
        signed_digest = sha256_doc(out, drop=("record_id",))
        ed_sig = priv.sign(signed_digest.encode("ascii")).hex()
        out["signature"] = {
            **sig_obj,
            "scheme": "ed25519",
            "public_key": pub_hex,
            "signed_digest": signed_digest,
            "ed25519_sig": ed_sig,
        }

    out["record_id"] = "sha256:" + sha256_doc(out, drop=("record_id",))
    return out


# --------------------------------------------------------------------------
# integrity
# --------------------------------------------------------------------------
def verify_record(
    record: Dict[str, Any],
    *,
    expected_public_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Recompute the content hash, artifact digest, and optional Ed25519 signature."""
    problems: List[str] = []
    stored = str((record or {}).get("record_id") or "")
    recomputed = "sha256:" + sha256_doc(record or {}, drop=("record_id",))
    if not stored:
        problems.append("record has no record_id")
    elif stored != recomputed:
        problems.append("content hash mismatch — record was modified after it was stamped")

    arts = (record or {}).get("artifacts") or {}
    stored_digest = arts.get("combined_digest")
    if stored_digest and stored_digest != artifacts_digest(arts):
        problems.append("artifact digest mismatch — artifact list changed")

    sim = (record or {}).get("simulator") or {}
    engine = sim.get("engine")
    if is_commercial_simulator(engine) and not sim.get("commercial"):
        problems.append(f"{engine} is a commercial simulator but the record marks it non-commercial")
    if not is_commercial_simulator(engine) and sim.get("is_tool_of_record"):
        problems.append(f"{engine} cannot be the tool of record")

    sig_meta = (record or {}).get("signature") or {}
    crypto_verified: Optional[bool] = None
    if sig_meta.get("scheme") == "ed25519" or sig_meta.get("ed25519_sig"):
        crypto_verified = False
        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

            pub_hex = str(sig_meta.get("public_key") or "")
            sig_hex = str(sig_meta.get("ed25519_sig") or "")
            claimed_digest = str(sig_meta.get("signed_digest") or "")
            stripped_sig = {k: v for k, v in sig_meta.items() if k not in _CRYPTO_SIG_KEYS}
            unsigned_view = {**(record or {}), "signature": stripped_sig}
            recomputed_sig_digest = sha256_doc(unsigned_view, drop=("record_id",))
            if expected_public_key and pub_hex != expected_public_key:
                problems.append("Ed25519 public key does not match trusted authority key")
            elif recomputed_sig_digest != claimed_digest:
                problems.append("Ed25519 signed_digest mismatch — signed payload was altered")
            else:
                pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
                pub.verify(bytes.fromhex(sig_hex), recomputed_sig_digest.encode("ascii"))
                crypto_verified = True
        except (ValueError, InvalidSignature, Exception):
            problems.append("Ed25519 cryptographic signature verification failed")

    decision = (record or {}).get("decision") or {}
    if decision.get("status") == "PASS" and not sig_meta.get("signed_by"):
        problems.append("PASS record is unsigned — no human has accepted it")

    return {
        "ok": not problems,
        "record_id": stored,
        "recomputed_id": recomputed,
        "crypto_verified": crypto_verified,
        "problems": problems,
    }


def rehash_with_content(record: Dict[str, Any], contents: Dict[str, str]) -> Dict[str, Any]:
    """Check that supplied file contents match the SHAs the record claims."""
    arts = (record or {}).get("artifacts") or {}
    mismatches: List[Dict[str, str]] = []
    checked = 0
    for role, items in arts.items():
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            path = str(it.get("path") or "")
            want = str(it.get("sha256") or "")
            if path and path in contents:
                checked += 1
                got = sha256_text(contents[path])
                if want and got != want:
                    mismatches.append({"path": path, "role": role, "expected": want, "actual": got})
    return {"checked": checked, "mismatches": mismatches, "ok": not mismatches}


# --------------------------------------------------------------------------
# human report
# --------------------------------------------------------------------------
def record_markdown(record: Dict[str, Any]) -> str:
    """Sign-off report a reviewer can actually read."""
    r = record or {}
    d = r.get("design") or {}
    sim = r.get("simulator") or {}
    dec = r.get("decision") or {}
    runs = r.get("runs") or {}
    lines: List[str] = []
    lines.append(f"# Sign-off evidence — {d.get('dut') or 'dut'}")
    lines.append("")
    lines.append(f"- Record: `{r.get('record_id')}`")
    lines.append(f"- Created: {r.get('created_at')}")
    lines.append(f"- Level: {d.get('level')} · protocol: {d.get('protocol')} · bench claim: {d.get('claim')}")
    lines.append(f"- Decision: **{dec.get('status')}** ({dec.get('profile')} profile)")
    lines.append("")
    lines.append("## Provenance")
    lines.append("")
    lines.append(f"- Simulator: {sim.get('engine')} {sim.get('version') or ''} (provenance: {sim.get('provenance')})")
    lines.append(f"- Tool of record: {'yes' if sim.get('is_tool_of_record') else 'no'}")
    seeds = (runs.get("sim") or {}).get("seeds") or []
    lines.append(f"- Seeds: {', '.join(str(s) for s in seeds) if seeds else 'none recorded'}")
    lines.append("")
    lines.append("## Artifacts")
    lines.append("")
    lines.append("| Role | File | SHA-256 |")
    lines.append("|---|---|---|")
    for role, items in (r.get("artifacts") or {}).items():
        if not isinstance(items, list):
            continue
        for it in items:
            lines.append(f"| {role} | `{it.get('path')}` | `{str(it.get('sha256'))[:16]}…` |")
    lines.append("")
    lines.append("## Gates")
    lines.append("")
    lines.append("| Gate | Required | Status | Detail |")
    lines.append("|---|---|---|---|")
    for g in r.get("gates") or []:
        lines.append(f"| {g.get('id')} | {'yes' if g.get('required') else 'no'} | {g.get('status')} | {g.get('detail')} |")
    lines.append("")
    if dec.get("blockers"):
        lines.append("## Blockers")
        lines.append("")
        for b in dec["blockers"]:
            lines.append(f"- {b}")
        lines.append("")
    if dec.get("conditions"):
        lines.append("## Conditions / waived")
        lines.append("")
        for c in dec["conditions"]:
            lines.append(f"- {c}")
        lines.append("")
    lines.append("## Statement")
    lines.append("")
    lines.append(dec.get("meaning") or "")
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# project-level verdict
# --------------------------------------------------------------------------
def aggregate_project_verdict(
    records: Sequence[Dict[str, Any]],
    *,
    board: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """One verdict for a project, derived from its per-generation records.

    Why this exists: the codebase had two sign-off surfaces that never spoke.
    `signoff.py` produced a soft readiness board (tiles + 0-100 score that could
    never fail); `signoff_evidence.py` produced hash-stamped records with real
    gates. A customer asking "can I sign this?" got two answers and no way to
    reconcile them.

    This is the reconciliation: records are authoritative, the board is
    supporting evidence, and the worst record decides. A project is never PASS
    while any design in it is FAIL. An unsigned PASS degrades to
    CONDITIONAL_PASS, because a human has not accepted it yet.
    """
    recs = [r for r in (records or []) if isinstance(r, dict) and r.get("gates")]
    if not recs:
        return {
            "status": "NO_EVIDENCE",
            "designs": [],
            "design_count": 0,
            "failing": [],
            "unsigned": [],
            "blockers": [
                "No hash-stamped evidence record exists for any design in this project."
            ],
            "conditions": [],
            "board": board or {},
            "meaning": (
                "A project verdict needs at least one generate that reached a simulation "
                "run. Nothing here has been verified yet."
            ),
        }

    per_design: List[Dict[str, Any]] = []
    blockers: List[str] = []
    conditions: List[str] = []
    any_fail = any_conditional = False

    for r in recs:
        design = r.get("design") or {}
        name = design.get("dut") or r.get("generation_id") or "dut"
        dec = r.get("decision") or {}
        status = str(dec.get("status") or "FAIL")
        sim = r.get("simulator") or {}
        runs = r.get("runs") or {}
        cov = runs.get("coverage") or {}
        per_design.append(
            {
                "design": name,
                "record_id": r.get("record_id"),
                "status": status,
                "claim": design.get("claim"),
                "simulator": sim.get("engine"),
                "tool_of_record": sim.get("is_tool_of_record"),
                "coverage": cov.get("overall"),
                "signed_by": (r.get("signature") or {}).get("signed_by"),
                "blockers": list(dec.get("blockers") or []),
                "conditions": list(dec.get("conditions") or []),
            }
        )
        if status == "FAIL":
            any_fail = True
            for b in dec.get("blockers") or []:
                blockers.append(f"{name}: {b}")
        elif status == "CONDITIONAL_PASS":
            any_conditional = True
        for c in dec.get("conditions") or []:
            conditions.append(f"{name}: {c}")

    if any_fail:
        status = "FAIL"
    elif any_conditional:
        status = "CONDITIONAL_PASS"
    else:
        status = "PASS"

    unsigned = sorted(
        d["design"] for d in per_design if not d.get("signed_by") and d["status"] != "FAIL"
    )
    if unsigned and status == "PASS":
        status = "CONDITIONAL_PASS"
    if unsigned:
        conditions.append("Awaiting human acceptance on: " + ", ".join(unsigned))

    return {
        "status": status,
        "designs": per_design,
        "design_count": len(per_design),
        "failing": sorted(d["design"] for d in per_design if d["status"] == "FAIL"),
        "unsigned": unsigned,
        "blockers": blockers,
        "conditions": conditions,
        "board": board or {},
        "meaning": (
            "Project verdict is the worst of its design records. The readiness board is "
            "supporting evidence only. This is not a vendor tapeout certificate."
        ),
    }
