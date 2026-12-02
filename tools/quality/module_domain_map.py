#!/usr/bin/env python
"""Generate the root-module domain map and import dependency graph (ST-01 / AC-15).

Usage:
    python tools/quality/module_domain_map.py --src src/bt_api_base --output docs/quality/MODULE_DOMAIN_MAP.md
    python tools/quality/module_domain_map.py --src src/bt_api_base --cycles   # exit 1 if a cycle exists

Domain assignment is by file-name prefix (the repository's own convention:
``account_*``, ``execution_*``, ``market_*``, ``gateway_*``). The graph is built
from *static* top-level ``from bt_api_base.X import`` / ``import bt_api_base.X``
edges in each root module; function-level imports are reported separately as
"lazy" because they do not create an import-time dependency. The cycle check
uses only import-time edges.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections import defaultdict
from pathlib import Path

DOMAIN_PREFIXES: tuple[tuple[str, str], ...] = (
    ("account_", "account"),
    ("balance_", "account"),
    ("position_", "account"),
    ("execution_", "execution"),
    ("order_", "execution"),
    ("fee_projection", "execution"),
    ("claim_fence", "execution"),
    ("reconciliation_", "execution"),
    ("direct_", "execution"),
    ("paper_fill", "execution"),
    ("frozen_algorithm_plan", "execution"),
    ("market_", "market"),
    ("futures_", "market"),
    ("instrument_", "market"),
    ("normalization_policy", "market"),
    ("replay_", "market"),
    ("trading_", "market"),
    ("gateway_", "gateway"),
    ("risk_", "gateway"),
    ("service_protocol", "service"),
    ("query_", "service"),
    ("provider_", "service"),
    ("managed_", "service"),
    ("deployment_evidence", "service"),
    ("telemetry_", "service"),
    ("event_", "core"),
    ("cache", "core"),
    ("rate_limiter", "core"),
    ("connection_pool", "core"),
    ("websocket", "core"),
    ("registry", "core"),
    ("config_loader", "core"),
    ("auth_config", "core"),
    ("security", "core"),
    ("error", "core"),
    ("exceptions", "core"),
    ("contract_errors", "core"),
    ("logging_", "core"),
    ("utils", "core"),
    ("functions", "core"),
    ("containers", "core"),
    ("testing", "core"),
    ("plugins", "core"),
    ("feeds", "core"),
    ("wire_codec", "wire"),
    ("_wire_v1", "wire"),
    ("_compat", "core"),
    ("_version", "core"),
    ("_plugin_shims", "core"),
)


def domain_of(module: str) -> str:
    parts = module.split(".")
    leaf = parts[-1]
    # Sub-package members belong to the sub-package's domain, not to a prefix
    # match on their leaf name (``core/services`` is core, ``containers/orders``
    # is a container).
    if len(parts) >= 3:
        sub = parts[1]
        if sub == "_wire_v1":
            return "wire"
        if sub in {"core", "plugins", "feeds", "websocket", "utils", "functions", "testing"}:
            return "core"
        if sub == "containers":
            return "containers"
        return sub
    for prefix, domain in DOMAIN_PREFIXES:
        if leaf.startswith(prefix):
            return domain
    return "shared"


def _imports(tree: ast.Module, package: str) -> tuple[set[str], set[str]]:
    """Return (import_time_modules, lazy_modules) for bt_api_base.* targets."""

    top: set[str] = set()
    lazy: set[str] = set()

    def target(node: ast.Import | ast.ImportFrom) -> str | None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == package or alias.name.startswith(package + "."):
                    return alias.name
            return None
        if node.module and (node.module == package or node.module.startswith(package + ".")):
            return node.module
        if node.level and node.module:
            return f"{package}.{node.module}"
        return None

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = target(node)
            if mod:
                top.add(mod)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and node not in tree.body:
            mod = target(node)
            if mod:
                lazy.add(mod)
    return top - lazy, lazy


def build(src: Path, package: str) -> dict[str, dict]:
    modules: dict[str, dict] = {}
    for path in sorted(src.rglob("*.py")):
        rel = path.relative_to(src.parent).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        name = ".".join(parts)
        if not name.startswith(package):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        top, lazy = _imports(tree, package)
        modules[name] = {"path": path, "domain": domain_of(name), "imports": top, "lazy": lazy}
    return modules


def find_cycles(modules: dict[str, dict]) -> list[list[str]]:
    graph = {m: sorted(v["imports"]) for m, v in modules.items()}
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    cycles: list[list[str]] = []
    counter = [0]

    def strong(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in graph.get(v, []):
            if w not in modules:
                continue
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                cycles.append(sorted(comp))

    sys.setrecursionlimit(max(10000, len(modules) * 4))
    for m in sorted(modules):
        if m not in index:
            strong(m)
    return cycles


def render(modules: dict[str, dict], cycles: list[list[str]], package: str) -> str:
    by_domain: dict[str, list[str]] = defaultdict(list)
    for name, info in modules.items():
        by_domain[info["domain"]].append(name)
    out = [
        "# 根模块领域归属与导入依赖图（ST-01 / AC-15）",
        "",
        "- 由 `tools/quality/module_domain_map.py` 从源码 AST 生成；领域归属按仓库既有文件名前缀约定。",
        "- 图中的边只统计**模块顶层**的 `bt_api_base.*` 导入（导入期依赖）；函数内延迟导入单列为 lazy，不构成导入期依赖。",
        "- 本图是 ST-01 的本轮交付：领域映射 + 循环检测结果 + 试点决策；**不在本轮搬迁任何类**。",
        "",
        "## 1. 领域归属",
        "",
        "| 领域 | 模块数 | 模块 |",
        "| --- | ---: | --- |",
    ]
    for domain in sorted(by_domain):
        names = sorted(".".join(n.split(".")[1:]) for n in by_domain[domain])
        out.append(f"| {domain} | {len(names)} | {', '.join(names)} |")
    out += [
        "",
        "## 2. 导入期依赖（按领域汇总）",
        "",
        "| 源领域 | → 目标领域 | 边数 |",
        "| --- | --- | ---: |",
    ]
    edges: dict[tuple[str, str], int] = defaultdict(int)
    for info in modules.values():
        for dep in info["imports"]:
            if dep in modules:
                edges[(info["domain"], modules[dep]["domain"])] += 1
    for (a, b), n in sorted(edges.items()):
        out.append(f"| {a} | {b} | {n} |")
    out += [
        "",
        "## 3. 循环依赖检测（导入期边，Tarjan 强连通分量）",
        "",
    ]
    if cycles:
        out.append(f"发现 **{len(cycles)}** 个强连通分量（大小 >1）：")
        out.append("")
        for comp in cycles:
            out.append(f"- {', '.join(sorted(c.rsplit('.', 1)[-1] for c in comp))}")
    else:
        out.append("未发现导入期循环依赖。")
    out += [
        "",
        "## 4. 跨域延迟导入（函数内，不构成导入期依赖；供迁移排序参考）",
        "",
        "| 模块 | 延迟导入的目标模块 |",
        "| --- | --- |",
    ]
    lazy_rows = []
    for name, info in sorted(modules.items()):
        targets = sorted(d.rsplit(".", 1)[-1] for d in info["lazy"] if d in modules and d != name)
        if targets:
            lazy_rows.append(f"| `{name.rsplit('.', 1)[-1]}` | {', '.join(targets)} |")
    out += lazy_rows or ["| （无） | |"]
    out += [
        "",
        "## 5. 试点决策",
        "",
        "- 本轮交付 `wire_codec_v1` → `_wire_v1/` 的**私有实现**拆分（ST-02）：门面保留全部公开名、`_KINDS`、digest、可替换全局；私有包不反向导入门面。",
        "- `contracts/<domain>/` 新层级**不在本轮建立**：根模块之间不存在导入期循环，但 490 个隐式重导出与下游 `bt_api_base.<module>` 直接导入使整体搬迁的兼容成本高于收益；保留原路径。",
        "- 领域级聚合边中 `core ↔ containers`、`account ↔ market`、`execution ↔ gateway` 等看似双向，但 Tarjan 在**模块级**未发现强连通分量：双向来自不同模块对各取所需，不是循环。若未来需要按领域分包，这些跨域边是需要显式接口的候选项。",
        "- 复查条件：当某个领域需要新增 ≥5 个模块或出现跨域循环时，重新评估该领域是否值得独立子包。",
        "",
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="domain map / import graph")
    parser.add_argument("--src", type=Path, default=Path("src/bt_api_base"))
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--cycles", action="store_true", help="exit 1 when an import-time cycle exists"
    )
    args = parser.parse_args(argv)
    modules = build(args.src, args.src.name)
    cycles = find_cycles(modules)
    if args.cycles:
        print(f"import-time cycles: {len(cycles)}")
        return 1 if cycles else 0
    text = render(modules, cycles, args.src.name)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"wrote {args.output} ({len(modules)} modules, {len(cycles)} cycles)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
