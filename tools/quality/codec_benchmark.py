#!/usr/bin/env python
"""Benchmark wire v1 encode/decode throughput for baseline-vs-candidate comparison (AC-12).

Usage:
    python tools/quality/codec_benchmark.py --samples tests/compatibility/golden/manifest.json \
        --output bench.json [--warmup 3] [--rounds 5] [--iterations 2000]

Runs inside *the environment under test* (baseline venv or candidate). It
reads the golden frames (so the inputs are byte-identical across runs) and
measures, per round, the wall time of N encode+decode round trips for each
representative kind (tick, account, strategy_submit). The caller compares two
reports; this script never compares or judges.

Output: JSON with environment (python, msgpack version/backend, platform),
per-round raw seconds, median, and the per-kind sample counts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.metadata
import json
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Any

KINDS = ("tick", "account", "strategy_submit")


def _env() -> dict[str, Any]:
    import bt_api_base
    import bt_api_base.wire_codec_v1 as codec

    try:
        msgpack_version = importlib.metadata.version("msgpack")
    except importlib.metadata.PackageNotFoundError:
        msgpack_version = None
    return {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "bt_api_base_file": bt_api_base.__file__,
        "msgpack_version": msgpack_version,
        "codec_backend": codec.codec_backend(),
        "schema_digest": codec.schema_digest(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="wire codec micro-benchmark")
    parser.add_argument("--samples", required=True, type=Path, help="golden manifest.json")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--iterations", type=int, default=2000)
    args = parser.parse_args(argv)

    import bt_api_base.wire_codec_v1 as codec

    manifest = json.loads(args.samples.read_text(encoding="utf-8"))
    sample_dir = args.samples.parent
    stream = codec.StreamPosition("bench", "epoch-1", 1)
    frames: dict[str, bytes] = {}
    for entry in manifest["samples"]:
        if entry["id"].startswith("stream:") and entry["kind"] in KINDS:
            frames[entry["kind"]] = (sample_dir / entry["file"]).read_bytes()
    missing = [k for k in KINDS if k not in frames]
    if missing:
        print(f"golden manifest lacks kinds: {missing}", file=sys.stderr)
        return 2

    def bench(kind: str, n: int) -> float:
        frame = frames[kind]
        payload = codec.decode_message(frame).payload
        encode, decode = codec.encode_message, codec.decode_message
        t0 = time.perf_counter()
        for _ in range(n):
            decode(encode(kind, payload, stream=stream))
        return time.perf_counter() - t0

    results: dict[str, Any] = {}
    for kind in KINDS:
        for _ in range(args.warmup):
            bench(kind, max(1, args.iterations // 10))
        rounds = [bench(kind, args.iterations) for _ in range(args.rounds)]
        results[kind] = {
            "iterations": args.iterations,
            "rounds_seconds": rounds,
            "median_seconds": statistics.median(rounds),
            "min_seconds": min(rounds),
            "us_per_round_trip": statistics.median(rounds) / args.iterations * 1e6,
        }
        print(
            f"{kind:16s} median {results[kind]['us_per_round_trip']:7.2f} us/round-trip  rounds={[round(r, 5) for r in rounds]}"
        )

    report = {
        "tool": "codec_benchmark.py",
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "environment": _env(),
        "warmup": args.warmup,
        "rounds": args.rounds,
        "iterations": args.iterations,
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"-> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
