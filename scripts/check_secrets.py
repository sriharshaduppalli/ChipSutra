"""CI guard: fail if a credential-shaped string or key file is tracked in git.

This is a backstop for GitHub push protection, not a replacement: it also catches
generic shapes (private keys, connection strings with a real password, signed JWTs)
that provider-specific scanners skip. Placeholders such as `<db_password>` are allowed.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PATTERNS = {
    "AWS access key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "Anthropic key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "OpenAI key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    "Slack token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "Hugging Face token": re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),
    "Stripe live key": re.compile(r"\b[sr]k_live_[0-9a-zA-Z]{20,}"),
    "ChipSutra API key": re.compile(r"\bcs_key_[0-9a-f]{40,}\b"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"),
    "signed JWT": re.compile(r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{20,}"),
    "DB URI with password": re.compile(
        r"\b(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|redis|amqp)://([^:/\s\"'<>@]+):([^@\s\"'<>]+)@"
    ),
}

# An absolute path into a real user's home folder leaks the account name and local layout.
HOME_PATH = re.compile(r"(?:\b[A-Za-z]:[\\/]+|/)(?:Users|home)[\\/]+([^\\/\s\"'`<>%$]+)[\\/]")
_HOME_PLACEHOLDER = re.compile(r"(?i)^(?:x+|me|you|your_?(?:user|name)|user(?:name)?|runner|public|default|shared|\w*example\w*)$")

# Credential-looking user:password pairs that are obviously documentation.
_PLACEHOLDER = re.compile(r"(?i)^(?:<.*>|\$\{?[A-Z_]+\}?|x+|\*+|user(name)?|pass(word)?|changeme|secret)$")

FORBIDDEN_NAME = re.compile(
    r"(?:^|/)(?:\.env(?:\.(?!example$|production\.example$)[^/]+)?|id_rsa[^/]*|id_ed25519[^/]*"
    r"|[^/]*\.(?:pem|key|p12|pfx|jks|kubeconfig)|service-account[^/]*\.json|[^/]*credentials[^/]*)$"
)

SKIP_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff", ".woff2", ".ttf", ".pdf", ".zip", ".gz")
SKIP_FILES = {"frontend/package-lock.json", "frontend/yarn.lock", "scripts/check_secrets.py"}


def tracked_files() -> list[str]:
    res = subprocess.run(["git", "ls-files"], cwd=str(ROOT), capture_output=True, text=True, check=True)
    return [line.strip().replace("\\", "/") for line in res.stdout.splitlines() if line.strip()]


def scan_text(path: str, text: str) -> list[str]:
    found: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for label, rx in PATTERNS.items():
            for m in rx.finditer(line):
                if label == "DB URI with password":
                    user, pw = m.group(1), m.group(2)
                    if _PLACEHOLDER.match(pw) or _PLACEHOLDER.match(user) or "<" in pw:
                        continue
                found.append(f"{path}:{lineno}: {label}")
        for m in HOME_PATH.finditer(line):
            if not _HOME_PLACEHOLDER.match(m.group(1)):
                found.append(f"{path}:{lineno}: local home-folder path (use a repo-relative path or env var)")
    return found


def find_violations(paths: list[str], read=None) -> list[str]:
    read = read or (lambda p: (ROOT / p).read_text(encoding="utf-8", errors="ignore"))
    bad: list[str] = []
    for p in paths:
        if FORBIDDEN_NAME.search(p):
            bad.append(f"{p}: key/env/credentials file must not be tracked")
            continue
        if p in SKIP_FILES or p.lower().endswith(SKIP_SUFFIXES):
            continue
        try:
            text = read(p)
        except (OSError, UnicodeError):
            continue
        bad.extend(scan_text(p, text))
    return bad


def main() -> int:
    bad = find_violations(tracked_files())
    if bad:
        sys.stderr.write("Possible secrets tracked in git (values not printed):\n")
        for item in bad:
            sys.stderr.write(f"  - {item}\n")
        sys.stderr.write("Remove them, rotate the credential, and use a <placeholder> in docs.\n")
        return 1
    print("check_secrets: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
