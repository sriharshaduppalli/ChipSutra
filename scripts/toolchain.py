#!/usr/bin/env python3
"""Read, verify and propagate `toolchain.json`, ChipSutra's single source of truth.

    python scripts/toolchain.py get ports.backend
    python scripts/toolchain.py github-output >> "$GITHUB_OUTPUT"   # runtime_node=24, ...
    python scripts/toolchain.py check   # CI: fail when any copy drifts
    python scripts/toolchain.py sync    # rewrite every copy from toolchain.json

Some files cannot read toolchain.json at run time: Dockerfile FROM lines (Dependabot
bumps them in place, and image builds see only their own directory), compose YAML,
example env files, shell defaults on the deploy host, and the backend image. Each such
copy is listed in MIRRORS; `check` fails CI on drift and `sync` fixes it. A Dependabot
base-image bump therefore fails `check` until toolchain.json is updated in the same PR.

Stdlib only: runs on a bare CI runner before setup-python.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
TOOLCHAIN_FILE = ROOT / "toolchain.json"
WORKFLOWS_DIR = ROOT / ".github" / "workflows"

COMPOSE_DEV = ("docker-compose.yml", "docker-compose.atlas.yml")
COMPOSE_OLLAMA = COMPOSE_DEV + ("docker-compose.prod.yml",)
COMPOSE_BACKEND = COMPOSE_DEV + ("docker-compose.backend-verilator.yml",)


def load(path: Path = TOOLCHAIN_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def flatten(tc: dict) -> Dict[str, str]:
    """`{"ports": {"backend": 8001}}` -> `{"ports.backend": "8001"}`; `_`-keys are docs."""
    flat: Dict[str, str] = {}

    def walk(prefix: str, node: dict) -> None:
        for key, value in node.items():
            if key.startswith("_"):
                continue
            if isinstance(value, dict):
                walk(f"{prefix}{key}.", value)
            else:
                flat[f"{prefix}{key}"] = str(value)

    walk("", tc)
    return flat


def expand(template: str, flat: Dict[str, str]) -> str:
    """Fill `{dotted.key}` placeholders; unknown keys are a MIRRORS bug, so raise."""
    return re.sub(r"\{([\w.]+)\}", lambda m: flat[m.group(1)], template)


@dataclass(frozen=True)
class Mirror:
    """A copy of one toolchain value: regex group `v` in each file must equal `value`."""

    files: Tuple[str, ...]
    pattern: str
    value: str

    def regex(self) -> "re.Pattern[str]":
        return re.compile(self.pattern, re.MULTILINE)


MIRRORS: Tuple[Mirror, ...] = (
    Mirror(("frontend/Dockerfile",), r"^FROM (?P<v>\S+) AS builder$", "{images.node}"),
    Mirror(("frontend/Dockerfile",), r"^FROM (?P<v>\S+) AS runtime$", "{images.nginx}"),
    Mirror(
        ("frontend/Dockerfile",),
        r"^ARG REACT_APP_BACKEND_URL=(?P<v>\S+)$",
        "http://localhost:{ports.backend}",
    ),
    Mirror(("backend/Dockerfile",), r"^FROM (?P<v>\S+) AS system$", "{images.debian}"),
    Mirror(("backend/Dockerfile",), r"^ARG OSS_CAD_SUITE_URL=(?P<v>\S+)$", "{eda.oss_cad_suite_url}"),
    Mirror(("docker-compose.yml",), r"^\s*image: (?P<v>mongo:\S+)$", "{images.mongo}"),
    Mirror(("docker-compose.yml",), r"^\s*image: (?P<v>redis:\S+)$", "{images.redis}"),
    Mirror(COMPOSE_OLLAMA, r"^\s*image: (?P<v>ollama/ollama:\S+)$", "{images.ollama}"),
    Mirror(("deploy/gcp/llm.Dockerfile",), r"^ARG OLLAMA_VERSION=(?P<v>\S+)$", "{ollama.version}"),
    Mirror(("docker-compose.prod.yml",), r"^\s*image: (?P<v>caddy:\S+)$", "{images.caddy}"),
    Mirror(
        COMPOSE_OLLAMA + ("docker-compose.backend-verilator.yml",
                          "models/chipsutra-vlsi/ollama-bootstrap.sh", "deploy/gce-enable-ip.sh"),
        r"\$\{OLLAMA_MODEL:-(?P<v>[^}]+)\}",
        "{models.fast}",
    ),
    Mirror(
        COMPOSE_OLLAMA + ("models/chipsutra-vlsi/ollama-bootstrap.sh", "deploy/gce-enable-ip.sh",
                          "backend/.env.example"),
        r"(?P<v>http://ollama:\d+)",
        "http://ollama:{ports.ollama}",
    ),
    Mirror(
        ("docker-compose.backend-verilator.yml",),
        r"(?P<v>http://host\.docker\.internal:\d+)",
        "http://host.docker.internal:{ports.ollama}",
    ),
    Mirror(COMPOSE_BACKEND, r'- "(?P<v>\d+):8001"', "{ports.backend}"),
    Mirror(COMPOSE_DEV, r'- "(?P<v>\d+):80"$', "{ports.frontend}"),
    Mirror(
        COMPOSE_BACKEND + ("frontend/.env.example",),
        r"(?:REACT_APP|VITE)_BACKEND_URL[:=] ?(?P<v>http://localhost:\d+)",
        "http://localhost:{ports.backend}",
    ),
    Mirror(
        ("docker-compose.prod.yml", "scripts/deploy-prod.sh"),
        r"\$\{PUBLIC_API_URL:-(?P<v>[^}]+)\}",
        "{urls.public_api}",
    ),
    Mirror(("scripts/prod-smoke.sh",), r'^API="\$\{1:-(?P<v>[^}]+)\}"$', "{urls.public_api}"),
    Mirror(("scripts/prod-smoke.sh",), r'^APP="\$\{2:-(?P<v>[^}]+)\}"$', "{urls.public_app}"),
    Mirror(("deploy/env.prod.example",), r"^PUBLIC_API_URL=(?P<v>\S+)$", "{urls.public_api}"),
    Mirror(
        ("deploy/env.prod.example", "deploy/gce-enable-ip.sh", "deploy/gce-finish-env.sh"),
        r"OLLAMA_MODEL=(?P<v>[\w.:-]+)",
        "{models.fast}",
    ),
    Mirror(
        ("deploy/env.prod.example", "deploy/gce-enable-ip.sh"),
        r"^OLLAMA_BASE_MODEL=(?P<v>\S+)$",
        "{models.fast_base}",
    ),
    Mirror(("backend/.env.example",), r'^OLLAMA_MODEL="(?P<v>[^"]+)"$', "{models.default}"),
    Mirror(("backend/.env.example",), r'^# CHIPSUTRA_MODEL_7B="(?P<v>[^"]+)"$', "{models.default}"),
    Mirror(("backend/.env.example",), r'^# CHIPSUTRA_MODEL_3B="(?P<v>[^"]+)"$', "{models.fast}"),
    Mirror(("backend/.env.example",), r'^# CHIPSUTRA_MODEL_14B="(?P<v>[^"]+)"', "{models.large}"),
    Mirror(("backend/.env.production.example",), r"^OLLAMA_MODEL=(?P<v>\S+)$", "{models.default}"),
    Mirror(("backend/core/toolchain.py",), r'^MODEL_DEFAULT = "(?P<v>[^"]+)"$', "{models.default}"),
    Mirror(("backend/core/toolchain.py",), r'^MODEL_FAST = "(?P<v>[^"]+)"$', "{models.fast}"),
    Mirror(("backend/core/toolchain.py",), r'^MODEL_LARGE = "(?P<v>[^"]+)"$', "{models.large}"),
    Mirror(("backend/core/toolchain.py",), r"^OLLAMA_PORT = (?P<v>\d+)$", "{ports.ollama}"),
    Mirror(("backend/core/toolchain.py",), r"^BACKEND_PORT = (?P<v>\d+)$", "{ports.backend}"),
    Mirror(("backend/core/toolchain.py",), r'^PYTHON_VERSION = "(?P<v>[^"]+)"$', "{runtime.python}"),
    Mirror(("backend/core/layout.py",), r'^MODELFILES_REL = "(?P<v>[^"]+)"$', "{paths.modelfiles}"),
    Mirror(
        (".github/workflows/reusable-python-ci.yml",),
        r'^      python-version:\n(?:        [^\n]*\n)*?        default: "(?P<v>[^"]+)"$',
        "{runtime.python}",
    ),
)

# Workflows must take runtime versions from the toolchain step, never a literal.
_WORKFLOW_LITERAL_VERSION = re.compile(r"^\s*(node|python)-version:\s*[\"']?\d", re.MULTILINE)


def _matches(mirror: Mirror, text: str) -> Iterator["re.Match[str]"]:
    return mirror.regex().finditer(text)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def modelfile_base(path: Path) -> str:
    """The `FROM` image of an Ollama Modelfile ('' when there is none)."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("FROM "):
            return line.split(None, 1)[1].strip()
    return ""


def check_models(tc: dict) -> List[str]:
    """Every models.* tag has a Modelfile, and models.fast_base is that Modelfile's FROM."""
    models_dir = ROOT / tc["paths"]["modelfiles"]
    errors: List[str] = []
    for key in ("default", "fast", "large"):
        tag = tc["models"][key].split(":", 1)[1]
        if not (models_dir / f"Modelfile.{tag}").is_file():
            errors.append(f"toolchain.json: models.{key} ({tc['models'][key]}) has no Modelfile.{tag}")
    fast_mf = models_dir / f"Modelfile.{tc['models']['fast'].split(':', 1)[1]}"
    if fast_mf.is_file() and modelfile_base(fast_mf) != tc["models"]["fast_base"]:
        errors.append(
            f"toolchain.json: models.fast_base ({tc['models']['fast_base']}) != FROM in "
            f"{fast_mf.relative_to(ROOT).as_posix()} ({modelfile_base(fast_mf)})"
        )
    return errors


def check(tc: dict) -> List[str]:
    flat = flatten(tc)
    errors: List[str] = check_models(tc)
    major = flat["runtime.node"].split(".")[0]
    if not flat["images.node"].startswith(f"node:{major}"):
        errors.append(
            f"toolchain.json: images.node ({flat['images.node']}) must match runtime.node ({major})"
        )
    ollama_image = f"ollama/ollama:{flat['ollama.version']}"
    if flat["images.ollama"] != ollama_image:
        errors.append(
            f"toolchain.json: images.ollama ({flat['images.ollama']}) must be {ollama_image}"
        )
    for mirror in MIRRORS:
        want = expand(mirror.value, flat)
        for rel in mirror.files:
            path = ROOT / rel
            if not path.is_file():
                errors.append(f"{rel}: missing (listed in scripts/toolchain.py MIRRORS)")
                continue
            text = path.read_text(encoding="utf-8")
            found = list(_matches(mirror, text))
            if not found:
                errors.append(f"{rel}: no match for /{mirror.pattern}/ (update MIRRORS)")
            for m in found:
                if m.group("v") != want:
                    errors.append(
                        f"{rel}:{_line_of(text, m.start('v'))}: {m.group('v')!r} != toolchain "
                        f"{mirror.value} = {want!r}"
                    )
    for wf in sorted(WORKFLOWS_DIR.glob("*.yml")):
        text = wf.read_text(encoding="utf-8")
        for m in _WORKFLOW_LITERAL_VERSION.finditer(text):
            errors.append(
                f".github/workflows/{wf.name}:{_line_of(text, m.start())}: literal {m.group(1)}-version; "
                f"use the toolchain step output instead"
            )
    return errors


def sync(tc: dict) -> List[str]:
    flat = flatten(tc)
    changed: List[str] = []
    for rel in sorted({f for m in MIRRORS for f in m.files}):
        path = ROOT / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        new = text
        for mirror in MIRRORS:
            if rel not in mirror.files:
                continue
            want = expand(mirror.value, flat)
            new = mirror.regex().sub(
                lambda m: m.group(0)[: m.start("v") - m.start()] + want + m.group(0)[m.end("v") - m.start():],
                new,
            )
        if new != text:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(new)
            changed.append(rel)
    return changed


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    get = sub.add_parser("get", help="print one value, e.g. ports.backend")
    get.add_argument("key")
    sub.add_parser("github-output", help="print key=value lines for $GITHUB_OUTPUT")
    sub.add_parser("check", help="fail when a copy drifts from toolchain.json")
    sub.add_parser("sync", help="rewrite every copy from toolchain.json")
    args = ap.parse_args(argv)

    tc = load()
    if args.cmd == "get":
        flat = flatten(tc)
        if args.key not in flat:
            print(f"unknown key {args.key!r}; known: {', '.join(sorted(flat))}", file=sys.stderr)
            return 2
        print(flat[args.key])
        return 0
    if args.cmd == "github-output":
        for key, value in flatten(tc).items():
            print(f"{key.replace('.', '_')}={value}")
        return 0
    if args.cmd == "check":
        errors = check(tc)
        for e in errors:
            print(f"::error::{e}" if "GITHUB_ACTIONS" in os.environ else e)
        if errors:
            print(
                f"toolchain: {len(errors)} problem(s). `python scripts/toolchain.py sync` rewrites stale "
                "copies; workflow literals must use the toolchain step output.",
                file=sys.stderr,
            )
            return 1
        print(f"toolchain: {len(MIRRORS)} mirror rules consistent with toolchain.json")
        return 0
    changed = sync(tc)
    print("\n".join(f"synced {c}" for c in changed) or "toolchain: nothing to sync")
    return 0


if __name__ == "__main__":
    sys.exit(main())
