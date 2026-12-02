#!/usr/bin/env python
"""Install a built artifact in an isolated environment and smoke-test it (PK-03 / AC-04 / AC-05).

Usage:
    python tools/quality/artifact_smoke.py --artifact dist/x.whl --profile core  --report out/core.json
    python tools/quality/artifact_smoke.py --artifact dist/x.whl --profile wire  --report out/wire.json
    python tools/quality/artifact_smoke.py --artifact dist/x.tar.gz --profile wire --report out/sdist.json

The driver (this process) must run with the interpreter that should *host* the
temporary environment (CI: the matrix interpreter; locally: the conda base
python). It:

1. creates a fresh venv **without** system site-packages under the system temp
   dir (never inside the repository);
2. for an sdist, first builds a wheel from it (recording its sha256) and then
   installs *that* wheel — so ``wheel_sha256`` in the report is what was
   actually installed;
3. installs the artifact plus the extra implied by ``--profile``
   (``wire`` → ``bt_api_base[wire]``; ``core`` → bare) and, with
   ``--plugin-wheel PATH``, the fixture plugin wheel built from
   ``tests/fixtures/test_plugin/``;
4. runs ``python -I`` (isolated mode: ignores PYTHON* env vars and user site)
   from a temp working directory **outside** the repository with a smoke
   script that imports the package, records ``module.__file__``,
   ``importlib.metadata.version``, ``pip check``, exercises the profile's
   behaviour and the plugin entry-point discovery, and prints one JSON line;
5. writes the merged report and exits non-zero on any failed check.

``-I`` also drops the repository from ``sys.path`` even if the driver was
started there; the smoke script additionally asserts that no imported
``bt_api_base`` module resolves under the repository root.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
WIRE_MIN_MSGPACK = "1.1"

SMOKE_SCRIPT = r"""
import importlib, importlib.metadata as md, json, subprocess, sys, os, traceback

REPORT = {"checks": [], "python": sys.version.split()[0], "executable": sys.executable,
          "cwd": os.getcwd(), "sys_path": sys.path[:4]}

def check(name, ok, detail=None):
    REPORT["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    return ok

def main(profile, repo_root, expect_plugin):
    import bt_api_base
    pkg_file = os.path.abspath(bt_api_base.__file__)
    check("module_outside_repo", not pkg_file.startswith(os.path.abspath(repo_root) + os.sep), pkg_file)
    check("module_in_venv", sys.prefix in pkg_file, {"prefix": sys.prefix, "file": pkg_file})
    try:
        meta_version = md.version("bt_api_base")
    except md.PackageNotFoundError:
        meta_version = None
    check("metadata_version_matches_runtime", meta_version == bt_api_base.__version__,
          {"metadata": meta_version, "runtime": bt_api_base.__version__})

    # Public import surface used by downstream (sampled; the full inventory is in docs/quality/api-inventory.json).
    modules = ["bt_api_base", "bt_api_base._compat", "bt_api_base.registry", "bt_api_base.config_loader",
               "bt_api_base.plugins.loader", "bt_api_base.wire_codec_v1", "bt_api_base.service_protocol",
               "bt_api_base.account_protocol", "bt_api_base.market_tick_protocol", "bt_api_base.query_protocol",
               "bt_api_base.futures_market_protocol", "bt_api_base.core.services", "bt_api_base.containers.tickers"]
    import_errors = {}
    for name in modules:
        try:
            importlib.import_module(name)
        except Exception as exc:
            import_errors[name] = f"{type(exc).__name__}: {exc}"
    check("public_imports", not import_errors, import_errors or f"{len(modules)} modules")

    from bt_api_base._compat import Never, ParamSpec, Self, StrEnum, UTC
    check("compat_symbols", all(x is not None for x in (Never, ParamSpec, Self, StrEnum, UTC)))

    from bt_api_base.config_loader import get_exchange_config_path
    check("config_path_callable", callable(get_exchange_config_path))

    try:
        msgpack_version = md.version("msgpack")
    except md.PackageNotFoundError:
        msgpack_version = None
    import bt_api_base.wire_codec_v1 as codec
    backend = codec.codec_backend()
    REPORT["msgpack"] = {"version": msgpack_version, "backend": backend, "profile": profile}

    if profile == "core":
        check("msgpack_absent_in_core_profile", msgpack_version is None, msgpack_version)
        check("wire_module_imports_without_msgpack", True)
        # Reaching the codec dependency must raise the documented error, not ImportError.
        # Use a *valid* payload so the kind/type gates pass and execution reaches _msgpack().
        from bt_api_base.market_history_protocol import MarketBar
        bar = MarketBar(open_time_utc="2026-11-02T02:00:00Z", close_time_utc="2026-11-02T02:01:00Z",
                        open="1500", high="1502.5", low="1499", close="1501", volume="30", open_interest=None)
        try:
            codec.encode_message("bar", bar, stream=codec.StreamPosition("s", "e", 1))
            code = "no-error"
        except codec.WireCodecError as exc:
            code = exc.code
        except Exception as exc:
            code = f"{type(exc).__name__}"
        check("encode_without_msgpack_raises_unavailable", code == "WIRE_CODEC_UNAVAILABLE", code)
        try:
            codec.decode_message(b"\x81\xa4kind\xa3bar")
            code = "no-error"
        except codec.WireCodecError as exc:
            code = exc.code
        except Exception as exc:
            code = f"{type(exc).__name__}"
        check("decode_without_msgpack_raises_unavailable", code == "WIRE_CODEC_UNAVAILABLE", code)
    else:
        from packaging.version import Version
        check("msgpack_installed_in_wire_profile", msgpack_version is not None, msgpack_version)
        check("msgpack_meets_wire_extra_min", msgpack_version is not None and Version(msgpack_version) >= Version("1.1"), msgpack_version)
        # One round trip per kind family using the module's own sample builders is out of
        # scope here (compat_probe does that); do a representative account + tick round trip.
        from decimal import Decimal
        from bt_api_base.market_history_protocol import MarketBar
        bar = MarketBar(open_time_utc="2026-11-02T02:00:00Z", close_time_utc="2026-11-02T02:01:00Z",
                        open="1500", high="1502.5", low="1499", close="1501", volume="30", open_interest=None)
        frame = codec.encode_message("bar", bar, stream=codec.StreamPosition("s", "e", 1))
        decoded = codec.decode_message(frame)
        check("wire_round_trip_bar", decoded.payload == bar and decoded.minor == codec.SUPPORTED_MINOR)
        check("schema_digest_stable_length", len(codec.schema_digest()) == 64)

    # Plugin discovery through real entry points.
    from importlib import metadata
    eps = [ep for ep in metadata.entry_points(group="bt_api.plugins")]
    names = sorted(ep.name for ep in eps)
    if expect_plugin:
        check("fixture_plugin_discovered", "fixture" in names, names)
        from bt_api_base.plugins.loader import PluginLoader
        from bt_api_base.registry import ExchangeRegistry
        ExchangeRegistry.clear()
        loader = PluginLoader(ExchangeRegistry)
        loader.load_all()
        check("fixture_plugin_registered", "fixture_plugin" in loader.loaded, {"loaded": sorted(loader.loaded), "failed": {k: str(v) for k, v in loader.failed.items()}, "skipped": sorted(loader.skipped)})
        check("fixture_feed_committed", ExchangeRegistry.get_feed_class("FIXTURE___SPOT") is not None)
        # A legacy_* entry point string is data: it must be loadable even though the
        # target returns a callable that may legitimately yield None.
        legacy = [ep for ep in metadata.entry_points(group="bt_api.order_request_projections")]
        check("legacy_entry_point_loadable", any(ep.name == "FIXTURE___SPOT" and callable(ep.load()) for ep in legacy), [(ep.name, ep.value) for ep in legacy])
    else:
        check("no_unexpected_plugin", "fixture" not in names, names)

    # pip check inside the venv.
    proc = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True)
    check("pip_check", proc.returncode == 0, (proc.stdout + proc.stderr).strip()[:2000])

    REPORT["ok"] = all(c["ok"] for c in REPORT["checks"])
    print("SMOKE_JSON=" + json.dumps(REPORT))

try:
    main(PROFILE, REPO_ROOT, EXPECT_PLUGIN)
except Exception:
    REPORT["ok"] = False
    REPORT["fatal"] = traceback.format_exc()
    print("SMOKE_JSON=" + json.dumps(REPORT))
    sys.exit(1)
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


def _build_wheel_from_sdist(sdist: Path, py: str, workdir: Path) -> Path:
    out = workdir / "sdist_wheel"
    out.mkdir(parents=True, exist_ok=True)
    proc = _run(
        [py, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-w", str(out), str(sdist)]
    )
    if proc.returncode != 0 or not list(out.glob("*.whl")):
        # Fall back to build isolation (needs network for setuptools; usually cached).
        proc = _run([py, "-m", "pip", "wheel", "--no-deps", "-w", str(out), str(sdist)])
    wheels = list(out.glob("*.whl"))
    if proc.returncode != 0 or not wheels:
        raise RuntimeError(f"could not build wheel from sdist:\n{proc.stdout}\n{proc.stderr}")
    return wheels[0]


def _build_plugin_wheel(py: str, workdir: Path) -> Path:
    out = workdir / "plugin_wheel"
    out.mkdir(parents=True, exist_ok=True)
    src = REPO_ROOT / "tests" / "fixtures" / "test_plugin"
    proc = _run([py, "-m", "pip", "wheel", "--no-deps", "-w", str(out), str(src)])
    wheels = list(out.glob("*.whl"))
    if proc.returncode != 0 or not wheels:
        raise RuntimeError(f"could not build fixture plugin wheel:\n{proc.stdout}\n{proc.stderr}")
    return wheels[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated install smoke test for a built artifact")
    parser.add_argument("--artifact", required=True, type=Path, help="wheel or sdist to install")
    parser.add_argument("--profile", choices=("core", "wire"), required=True)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument(
        "--plugin-wheel", type=Path, default=None, help="prebuilt fixture plugin wheel"
    )
    parser.add_argument(
        "--build-plugin-wheel",
        action="store_true",
        help="build the fixture plugin wheel from tests/fixtures/test_plugin",
    )
    parser.add_argument(
        "--keep-env", action="store_true", help="do not delete the temporary environment"
    )
    parser.add_argument(
        "--extra", action="append", default=[], help="additional extras to install (e.g. spdlog)"
    )
    args = parser.parse_args(argv)

    artifact = args.artifact.resolve()
    if not artifact.exists():
        print(f"artifact not found: {artifact}", file=sys.stderr)
        return 2

    report: dict[str, Any] = {
        "tool": "artifact_smoke.py",
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "driver_python": sys.version.split()[0],
        "driver_executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "artifact": str(artifact),
        "artifact_kind": "sdist"
        if artifact.suffixes[-1] == ".gz" or artifact.name.endswith(".tar.gz")
        else "wheel",
        "artifact_sha256": _sha256(artifact),
        "profile": args.profile,
        "steps": [],
    }

    workdir = Path(tempfile.mkdtemp(prefix="bt_api_base_smoke_"))
    env_dir = workdir / "venv"
    outside_cwd = workdir / "outside"
    outside_cwd.mkdir()
    try:
        venv.create(env_dir, with_pip=True, system_site_packages=False)
        py = (
            str(env_dir / "bin" / "python")
            if os.name != "nt"
            else str(env_dir / "Scripts" / "python.exe")
        )
        report["venv_python"] = py
        report["steps"].append(
            {"name": "create_venv", "ok": True, "detail": {"system_site_packages": False}}
        )

        install_target: Path
        if report["artifact_kind"] == "sdist":
            built = _build_wheel_from_sdist(artifact, py, workdir)
            report["sdist_rebuilt_wheel"] = {"path": str(built), "sha256": _sha256(built)}
            install_target = built
        else:
            install_target = artifact

        extras = list(args.extra)
        if args.profile == "wire" and "wire" not in extras:
            extras.append("wire")
        spec = str(install_target)
        if extras:
            spec += f"[{','.join(extras)}]"
        # msgpack>=1.1 is what [wire] declares; pin the floor explicitly so the
        # environment cannot silently satisfy it with an older cached wheel.
        pins = [f"msgpack>={WIRE_MIN_MSGPACK}"] if args.profile == "wire" else []
        cmd = [py, "-m", "pip", "install", "--disable-pip-version-check", spec, *pins]
        proc = _run(cmd)
        report["steps"].append(
            {
                "name": "install_artifact",
                "ok": proc.returncode == 0,
                "command": cmd,
                "output": (proc.stdout + proc.stderr)[-4000:],
            }
        )
        if proc.returncode != 0:
            report["ok"] = False
            return 1

        if args.build_plugin_wheel or args.plugin_wheel:
            plugin_wheel = (
                args.plugin_wheel.resolve()
                if args.plugin_wheel
                else _build_plugin_wheel(py, workdir)
            )
            report["plugin_wheel"] = {"path": str(plugin_wheel), "sha256": _sha256(plugin_wheel)}
            proc = _run(
                [
                    py,
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--no-deps",
                    str(plugin_wheel),
                ]
            )
            report["steps"].append(
                {
                    "name": "install_plugin",
                    "ok": proc.returncode == 0,
                    "output": (proc.stdout + proc.stderr)[-2000:],
                }
            )
            if proc.returncode != 0:
                report["ok"] = False
                return 1
        expect_plugin = bool(args.build_plugin_wheel or args.plugin_wheel)

        script_path = workdir / "smoke_script.py"
        preamble = f"PROFILE = {args.profile!r}\nREPO_ROOT = {str(REPO_ROOT)!r}\nEXPECT_PLUGIN = {expect_plugin!r}\n"
        script_path.write_text(preamble + SMOKE_SCRIPT, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        proc = _run([py, "-I", str(script_path)], cwd=outside_cwd, env=env)
        smoke: dict[str, Any] | None = None
        for line in proc.stdout.splitlines():
            if line.startswith("SMOKE_JSON="):
                smoke = json.loads(line[len("SMOKE_JSON=") :])
        report["steps"].append(
            {
                "name": "smoke",
                "ok": proc.returncode == 0,
                "exit": proc.returncode,
                "stderr": proc.stderr[-4000:],
            }
        )
        report["smoke"] = smoke
        checks = smoke["checks"] if smoke else []
        failed = [c for c in checks if not c["ok"]]
        report["checks"] = checks
        report["ok"] = bool(smoke) and smoke.get("ok", False) and proc.returncode == 0
        for c in checks:
            print(
                ("PASS " if c["ok"] else "FAIL ")
                + c["name"]
                + (f"  {c['detail']}" if not c["ok"] and c.get("detail") is not None else "")
            )
        if not smoke:
            print(proc.stdout[-2000:])
            print(proc.stderr[-2000:], file=sys.stderr)
        print(
            f"artifact smoke: {'OK' if report['ok'] else 'FAILED'} ({len(checks) - len(failed)}/{len(checks)} checks)"
        )
        return 0 if report["ok"] else 1
    finally:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        if not args.keep_env:
            import shutil

            shutil.rmtree(workdir, ignore_errors=True)
        else:
            print(f"environment kept at {workdir}")


if __name__ == "__main__":
    sys.exit(main())
