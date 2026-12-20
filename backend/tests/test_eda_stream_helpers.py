"""Shared EDA stream helpers in server.py: SSE framing, tool runner, compute guard."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")

import server  # noqa: E402


def _frames(chunks):
    return [json.loads(c[len("data: "):]) for c in chunks]


def _collect(gen):
    async def go():
        return [f async for f in gen]

    return asyncio.run(go())


def test_sse_framing_is_exact():
    assert server._sse({"type": "x", "n": 1}) == 'data: {"type": "x", "n": 1}\n\n'
    assert server._sse_log("hi", "warn") == 'data: {"type": "log", "level": "warn", "line": "hi"}\n\n'


def test_tool_run_streams_levels_and_rc(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    monkeypatch.delenv("CHIPSUTRA_REQUIRE_SANDBOX", raising=False)
    logs: list = []
    with tempfile.TemporaryDirectory() as tmp:
        run = server._ToolRun(
            [sys.executable, "-c", "print('ok'); print(''); print('Error: bad'); raise SystemExit(3)"],
            cwd=tmp, logs=logs, timeout_s=30.0, timeout_msg="t/o",
        )
        frames = _frames(_collect(run.events()))
    assert [f["line"] for f in frames] == ["ok", "Error: bad"]
    assert [f["level"] for f in frames] == ["info", "error"]
    assert run.rc == 3 and not run.timed_out
    assert logs == run.lines == ["ok", "Error: bad"]


def test_tool_run_timeout_never_leaks_sentinel(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    monkeypatch.delenv("CHIPSUTRA_REQUIRE_SANDBOX", raising=False)
    logs: list = []
    with tempfile.TemporaryDirectory() as tmp:
        run = server._ToolRun(
            [sys.executable, "-c", "import time; print('start', flush=True); time.sleep(20)"],
            cwd=tmp, logs=logs, timeout_s=1.5, timeout_msg="tool timed out",
        )
        frames = _frames(_collect(run.events()))
    assert run.timed_out
    assert logs[-1] == "tool timed out"
    assert frames[-1] == {"type": "log", "level": "error", "line": "tool timed out"}
    assert not any("__TIMEOUT__" in x for x in logs)


def test_tool_run_silent_mode_still_logs(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    monkeypatch.delenv("CHIPSUTRA_REQUIRE_SANDBOX", raising=False)
    logs: list = []
    with tempfile.TemporaryDirectory() as tmp:
        run = server._ToolRun(
            [sys.executable, "-c", "print('quiet')"], cwd=tmp, logs=logs,
            timeout_s=30.0, timeout_msg="t/o", emit=False,
        )
        assert _collect(run.events()) == []
    assert logs == ["quiet"] and run.rc == 0


def test_eda_stream_reports_busy_with_run_id(monkeypatch):
    updates = []

    class _Coll:
        async def update_one(self, flt, upd):
            updates.append((flt, upd))

    class _Busy:
        async def __aenter__(self):
            raise server.ComputeBusyError("busy now", pool="eda", retry_after_s=1)

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(server, "acquire_compute_slot", lambda *a, **k: _Busy())

    async def never():
        raise AssertionError("must not run while busy")
        yield  # pragma: no cover

    resp = server._eda_stream(never, user_id="u1", coll=_Coll(), run_id="r1", id_key="synth_id")
    assert resp.headers["cache-control"] == "no-cache"
    frames = _frames(_collect(resp.body_iterator))
    assert frames[0] == {"type": "log", "level": "error", "line": server._COMPUTE_BUSY_MSG}
    assert frames[-1] == {"type": "done", "status": "error", "synth_id": "r1"}
    assert updates == [({"id": "r1"}, {"$set": {"status": "error", "log": server._COMPUTE_BUSY_MSG}})]


def test_client_error_hides_unexpected_detail_in_public_mode(monkeypatch):
    authored = server.RunInputError("No readable RTL files")
    leak = OSError("/tmp/chipsutra_synth_x/secret.v: permission denied")
    monkeypatch.setattr(server, "PUBLIC_MODE", True)
    assert server._client_error(authored, "[synth]") == "[synth]: No readable RTL files"
    public = server._client_error(leak, "[synth]")
    assert "/tmp" not in public and "OSError" in public
    monkeypatch.setattr(server, "PUBLIC_MODE", False)
    assert "/tmp/chipsutra_synth_x" in server._client_error(leak, "[synth]")


def test_every_eda_stream_route_is_compute_guarded():
    import inspect

    src = inspect.getsource(server)
    for coll, key in (
        ("simulations", "simulation_id"),
        ("regressions", "regression_id"),
        ("formal_runs", "formal_id"),
        ("synth_runs", "synth_id"),
        ("cocotb_runs", "cocotb_run_id"),
        ("sta_runs", "sta_id"),
    ):
        assert f'coll=db.{coll}' in src and f'id_key="{key}"' in src, coll
