# Export canonical ChipSutra model files to the public ChipSutra-VLSI-LLM mirror.
#
# This script used to copy the OTHER way (mirror -> ChipSutra), from when the LLM
# repo was canonical. That stopped being true: the architecture work landed in
# models/chipsutra-vlsi/ (v1.8.1) while the mirror stalled at v1.2.1. Running the
# old direction would have regressed the product, including back to
# repeat_penalty 1.18 - a measured defect that punished repeated port names.
#
# Kept under the old name so anyone running the familiar command gets the correct
# behaviour instead of a silent downgrade.
#
# Usage:
#   ./scripts/sync-vlsi-llm.sh                              # clone mirror, export
#   ./scripts/sync-vlsi-llm.sh /path/to/ChipSutra-VLSI-LLM  # use a local clone
#   ./scripts/sync-vlsi-llm.sh --check                      # drift check only

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-python3}"
EXPORT="$ROOT/scripts/export_vlsi_llm.py"

ARG1="${1:-}"
CHECK=0
REPO=""

case "$ARG1" in
  --check)
    CHECK=1
    REPO="${CHIPSUTRA_VLSI_LLM_REPO:-}"
    ;;
  "")
    REPO="${CHIPSUTRA_VLSI_LLM_REPO:-}"
    ;;
  *)
    REPO="$ARG1"
    ;;
esac

TMP_DIR=""
cleanup() {
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT

if [ -z "$REPO" ]; then
  TMP_DIR="$(mktemp -d)"
  git clone --depth 1 https://github.com/sriharshaduppalli/ChipSutra-VLSI-LLM.git "$TMP_DIR/llm"
  REPO="$TMP_DIR/llm"
  echo "[export] cloned mirror into temp dir"
fi

if [ "$CHECK" -eq 1 ]; then
  exec "$PY" "$EXPORT" --repo "$REPO" --check
fi

exec "$PY" "$EXPORT" --repo "$REPO"
