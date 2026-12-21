"""`/generate/stream` crashed on every call because `learning` was used before it existed.

`event_gen` wrote `learning["tb_route"] = ...` at the routing step, but the dict was only
created near the end of the function. Because the name is assigned in that scope, Python
treats it as local for the whole function, so the early write raised UnboundLocalError and
the catch-all turned it into an SSE error event.

Running the whole generator needs an LLM and Mongo, so this pins the cause statically: the
first appearance of `learning` inside `event_gen` must be its creation, and the function
must not create it a second time with `learning = ...` (which would discard early keys).
"""
import ast
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "server.py"


def _event_gen():
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    found = [
        n for n in ast.walk(tree)
        if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == "event_gen"
    ]
    # generate_stream's nested generator is by far the largest.
    return max(found, key=lambda n: n.end_lineno - n.lineno)


def _learning_refs(fn):
    refs = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == "learning"]
    return sorted(refs, key=lambda n: (n.lineno, n.col_offset))


def test_learning_is_created_before_any_use():
    refs = _learning_refs(_event_gen())
    assert refs, "event_gen no longer uses `learning`; update this test"
    first = refs[0]
    assert isinstance(first.ctx, ast.Store), (
        f"`learning` is first used at server.py:{first.lineno} before it is created; "
        "create it at the top of event_gen"
    )


def test_learning_is_not_rebound_later():
    """A second `learning = {...}` would silently drop keys written during routing and fill."""
    fn = _event_gen()
    stores = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        for t in targets:
            if isinstance(t, ast.Name) and t.id == "learning":
                stores.append(node.lineno)
    assert len(stores) == 1, f"`learning` is (re)bound on lines {stores}; extend it with .update() instead"


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _own_names(fn):
    """Name nodes in fn's own scope (not nested functions or comprehensions)."""
    out, stack = [], list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Name):
            out.append(node)
        if not isinstance(node, _SCOPES):
            stack.extend(ast.iter_child_nodes(node))
    return out


def test_no_closure_variable_is_shadowed_before_assignment():
    """Assigning an outer name anywhere in event_gen makes every earlier read an UnboundLocalError.

    `spec_blob` was reassigned for the auto-formal pack, which broke the spec-checker route.
    """
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    outer = next(
        n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "generate_stream"
    )
    inner = _event_gen()
    outer_bound = {n.id for n in _own_names(outer) if isinstance(n.ctx, ast.Store)}
    declared = {name for n in ast.walk(inner) if isinstance(n, ast.Nonlocal) for name in n.names}
    first: dict = {}
    for n in sorted(_own_names(inner), key=lambda n: (n.lineno, n.col_offset)):
        first.setdefault(n.id, n)
    bad = [
        f"{name} (server.py:{node.lineno})"
        for name, node in first.items()
        if name in outer_bound and name not in declared and not isinstance(node.ctx, ast.Store)
        and any(isinstance(m.ctx, ast.Store) and m.id == name for m in _own_names(inner))
    ]
    assert not bad, f"read before a local assignment shadows the outer variable: {bad}"
