#!/usr/bin/env python
"""Generate the public/retained API inventory (PK-01 / AC-01).

Usage:
    python tools/quality/api_inventory.py --src src/bt_api_base --output docs/quality/api-inventory.json
    python tools/quality/api_inventory.py --check docs/quality/api-inventory.json --src src/bt_api_base

The inventory records, for every package module, the names that are *not*
private (no leading underscore) and every name listed in ``__all__``, with the
module that actually defines the object (``defined_module``) so implicit
re-exports become visible. Visibility is ``public`` when listed in ``__all__``
or when the module has no ``__all__`` and the name does not start with an
underscore; names that are only reachable as module attributes of a private
module are ``internal``.

``--check`` re-generates and compares the ``symbols`` set with the committed
file: a new or vanished symbol is reported and exits 1 unless the file is
regenerated (the diff is then reviewed in the same commit).

Consumers are *not* auto-discovered exhaustively. The script scans the sibling
``bt_api*`` checkouts given via ``--siblings`` (default: ``..``) with a plain
regex for ``from bt_api_base.<module> import`` / ``import bt_api_base.<module>``
and records the repository SHA. Dynamic imports, entry-point strings and
private consumers are out of scope and must be recorded by hand.
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

IMPORT_RE = re.compile(
    r"^\s*(?:from\s+(bt_api_base(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s+import\s+(.+)"
    r"|import\s+(bt_api_base(?:\.[A-Za-z_][A-Za-z0-9_]*)+))",
    re.MULTILINE,
)


def _git(cmd: list[str], cwd: Path) -> str | None:
    try:
        return subprocess.check_output(cmd, cwd=cwd, stderr=subprocess.DEVNULL).decode().strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _module_names(src: Path, package: str) -> list[str]:
    names = []
    for path in sorted(src.rglob("*.py")):
        rel = path.relative_to(src.parent).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        names.append(".".join(parts))
    return [n for n in names if n.startswith(package)]


def _definitions(tree: ast.Module) -> dict[str, str]:
    """name -> "def" | "import" | "assign" for top-level bindings."""

    kinds: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kinds[node.name] = "def"
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    kinds[target.id] = "assign"
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            kinds[node.target.id] = "assign"
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                kinds[bound] = "import"
    return kinds


def _all_list(tree: ast.Module) -> list[str] | None:
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets)
            and isinstance(node.value, (ast.List, ast.Tuple))
        ):
            out = []
            for elt in node.value.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    out.append(elt.value)
            return out
    return None


def scan(src: Path, package: str, baseline_commit: str) -> dict[str, Any]:
    import importlib.util
    import sys as _sys

    # Import the *source tree* so that ``defined_module`` resolves to the real
    # definition, including implicit re-exports.
    _sys.path.insert(0, str(src.parent))
    symbols: list[dict[str, Any]] = []
    for module_name in _module_names(src, package):
        path = src.parent / Path(*module_name.split(".")).with_suffix(".py")
        if not path.exists():
            path = src.parent / Path(*module_name.split(".")) / "__init__.py"
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        declared = _all_list(tree)
        kinds = _definitions(tree)
        try:
            mod = importlib.import_module(module_name)
        except Exception:
            mod = None
        for name, kind in sorted(kinds.items()):
            in_all = declared is not None and name in declared
            # Names outside __all__ remain reachable at runtime (``module.asyncio``);
            # record them as implicit so the inventory reflects the real
            # attribute surface, not only the declared one.
            public = in_all or not name.startswith("_")
            if not public:
                continue
            defined_module = None
            obj_type = kind
            if mod is not None and hasattr(mod, name):
                obj = getattr(mod, name)
                defined_module = getattr(obj, "__module__", None)
                obj_type = type(obj).__name__ if not isinstance(obj, type) else "type"
            symbols.append(
                {
                    "module": module_name,
                    "name": name,
                    "visibility": "public" if in_all else "public-implicit",
                    "binding": kind,
                    "defined_module": defined_module,
                    "object_type": obj_type,
                    "reexport": defined_module is not None and defined_module != module_name,
                    "decision": "retain",
                    "evidence": f"git:{baseline_commit} src scan",
                }
            )
    return {"symbols": symbols}


def scan_consumers(siblings: Path, package: str, modules: set[str]) -> list[dict[str, Any]]:
    consumers: list[dict[str, Any]] = []
    for repo in sorted(p for p in siblings.iterdir() if p.is_dir()):
        if repo.name == package or not (repo / ".git").exists():
            continue
        sha = _git(["git", "rev-parse", "--short", "HEAD"], repo)
        hits: dict[str, set[str]] = {}
        for path in repo.rglob("*.py"):
            if any(
                part in {".venv", "build", "site-packages", ".git", "node_modules"}
                for part in path.parts
            ):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for match in IMPORT_RE.finditer(text):
                mod = match.group(1) or match.group(2)
                if mod in modules:
                    hits.setdefault(mod, set()).add(str(path.relative_to(repo)))
        if hits:
            consumers.append(
                {
                    "repository": repo.name,
                    "sha": sha,
                    "coverage": "static import scan (*.py); dynamic imports and entry points not covered",
                    "modules": {m: sorted(v) for m, v in sorted(hits.items())},
                }
            )
    return consumers


def entry_points(src: Path) -> list[dict[str, Any]]:
    toml = (src.parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    try:
        import tomllib
    except ImportError:  # pragma: no cover
        return []
    data = tomllib.loads(toml)
    eps = data.get("project", {}).get("entry-points", {})
    out = []
    for group, entries in eps.items():
        for name, value in entries.items():
            out.append({"group": group, "name": name, "value": value})
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="API inventory generator/checker")
    sub = parser.add_mutually_exclusive_group(required=True)
    sub.add_argument("--output", type=Path, help="write the inventory here")
    sub.add_argument("--check", type=Path, help="compare a committed inventory with the tree")
    parser.add_argument("--src", type=Path, default=Path("src/bt_api_base"))
    parser.add_argument("--siblings", type=Path, default=Path(".."))
    parser.add_argument("--baseline-commit", default=None)
    args = parser.parse_args(argv)

    package = args.src.name
    commit = (
        args.baseline_commit
        or _git(["git", "rev-parse", "--short", "HEAD"], Path.cwd())
        or "unknown"
    )
    result = scan(args.src, package, commit)
    modules = {s["module"] for s in result["symbols"]}
    consumers = scan_consumers(args.siblings, package, modules)
    inventory = {
        "baseline_commit": commit,
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "package": package,
        "python_requires": ">=3.11",
        "deprecation_policy": "No removal without a migration note; implicit re-exports are retained.",
        "entry_points": entry_points(args.src),
        "consumers": consumers,
        "uncovered_consumers": [
            "published wheels of sibling packages",
            "dynamic imports / importlib strings",
            "private downstream checkouts not present on this machine",
        ],
        "symbols": result["symbols"],
    }

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(
            f"wrote {len(result['symbols'])} symbols, {len(consumers)} consumers -> {args.output}"
        )
        return 0

    committed = json.loads(args.check.read_text(encoding="utf-8"))
    old = {(s["module"], s["name"]) for s in committed["symbols"]}
    new = {(s["module"], s["name"]) for s in inventory["symbols"]}
    added, removed = sorted(new - old), sorted(old - new)
    for m, n in added:
        print(f"ADDED   {m}.{n}")
    for m, n in removed:
        print(f"REMOVED {m}.{n}")
    if added or removed:
        print("inventory drifted; regenerate and review in the same commit", file=sys.stderr)
        return 1
    print(f"inventory unchanged ({len(new)} symbols)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
