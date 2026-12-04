"""Regression tests for SEC-07 (src-layout log paths, Ruff S gate, CI action pin) and AC-10 (synthetic minor 0-4 Wire v1 frames)."""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path

import msgpack
import pytest

from bt_api_base.functions import log_message, utils
from bt_api_base.wire_codec_v1 import (
    StreamPosition,
    WireCodecError,
    decode_message,
    encode_message,
)
from test_wire_exit_gates import SAMPLES

REPO_ROOT = Path(__file__).resolve().parent.parent
STREAM = StreamPosition("ac10-stream", "epoch-1", 1)


def test_sec07_src_layout_logs_resolve_to_repo_logs_not_src_logs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BT_API_LOG_DIR", raising=False)
    logs_dir = Path(log_message._get_project_logs_dir()).resolve()
    assert logs_dir == (REPO_ROOT / "logs").resolve()
    assert logs_dir.parent.name != "src"

    log_file = Path(utils.get_project_log_path("audit.log")).resolve()
    assert log_file == (REPO_ROOT / "logs" / "audit.log").resolve()

    with pytest.raises(ValueError, match="Invalid log_filename"):
        utils.get_project_log_path("../escape.log")


def test_sec07_site_packages_install_falls_back_to_cwd_logs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("BT_API_LOG_DIR", raising=False)
    fake_site_pkg = tmp_path / "lib" / "python3.12" / "site-packages" / "bt_api_base"
    fake_site_pkg.mkdir(parents=True)
    work_dir = tmp_path / "app_workdir"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    resolved = log_message._resolve_logs_dir_from_pkg(fake_site_pkg)
    assert resolved.resolve() == (work_dir / "logs").resolve()
    assert "site-packages" not in str(resolved)


def test_sec07_pyproject_enables_bandit_s_rules_and_ci_pins_publish_action() -> None:
    pyproject_data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    selected = pyproject_data["tool"]["ruff"]["lint"]["select"]
    assert "S" in selected

    ci_yaml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pypa/gh-action-pypi-publish/release/v1" not in ci_yaml
    assert "pypa/gh-action-pypi-publish@v1.12.4" in ci_yaml


def _repack_with_minor(kind: str, payload: object, minor: int) -> bytes:
    raw = msgpack.unpackb(encode_message(kind, payload, stream=STREAM), raw=False)
    raw["minor"] = minor
    return msgpack.packb(raw, use_bin_type=True)


def test_ac10_synthetic_minor_0_through_4_forward_backward_matrix() -> None:
    # Minor 0: tick with non-null quality_contract_ref, bar, fill succeed;
    # tick with null quality_contract_ref fails with WIRE_PAYLOAD_INVALID.
    for kind in ("tick", "bar", "fill"):
        decoded = decode_message(_repack_with_minor(kind, SAMPLES[kind], 0))
        assert decoded.kind == kind and decoded.minor == 0

    null_ref_tick = replace(
        SAMPLES["tick"],
        quality_contract_ref=None,
        execution_eligible=False,
    )
    with pytest.raises(WireCodecError, match="WIRE_PAYLOAD_INVALID"):
        decode_message(_repack_with_minor("tick", null_ref_tick, 0))

    # Minor 1: tick with null quality_contract_ref is accepted; account* kinds refused.
    decoded_m1 = decode_message(_repack_with_minor("tick", null_ref_tick, 1))
    assert decoded_m1.minor == 1 and decoded_m1.payload.quality_contract_ref is None
    for newer_kind in ("account", "account_position", "account_open_order"):
        with pytest.raises(WireCodecError, match="WIRE_MINOR_UNSUPPORTED"):
            decode_message(_repack_with_minor(newer_kind, SAMPLES[newer_kind], 1))

    # Minor 2: account, account_position, account_open_order succeed; execution_* refused.
    for m2_kind in ("account", "account_position", "account_open_order"):
        decoded_m2 = decode_message(_repack_with_minor(m2_kind, SAMPLES[m2_kind], 2))
        assert decoded_m2.kind == m2_kind and decoded_m2.minor == 2
    for newer_kind in ("execution_order", "execution_trade", "strategy_account_book"):
        with pytest.raises(WireCodecError, match="WIRE_MINOR_UNSUPPORTED"):
            decode_message(_repack_with_minor(newer_kind, SAMPLES[newer_kind], 2))

    # Minor 3: execution_order & execution_trade succeed; strategy_account_book & commands refused.
    for m3_kind in ("execution_order", "execution_trade"):
        decoded_m3 = decode_message(_repack_with_minor(m3_kind, SAMPLES[m3_kind], 3))
        assert decoded_m3.kind == m3_kind and decoded_m3.minor == 3
    for newer_kind in (
        "strategy_account_book",
        "strategy_submit",
        "strategy_cancel",
        "strategy_result",
    ):
        with pytest.raises(WireCodecError, match="WIRE_MINOR_UNSUPPORTED"):
            decode_message(_repack_with_minor(newer_kind, SAMPLES[newer_kind], 3))

    # Minor 4: strategy_account_book succeeds; minor-5 strategy commands refused;
    # receiver pinned to supported_minor=3 refuses minor 4.
    decoded_m4 = decode_message(
        _repack_with_minor("strategy_account_book", SAMPLES["strategy_account_book"], 4)
    )
    assert decoded_m4.kind == "strategy_account_book" and decoded_m4.minor == 4
    with pytest.raises(WireCodecError, match="WIRE_MINOR_UNSUPPORTED"):
        decode_message(
            _repack_with_minor("strategy_account_book", SAMPLES["strategy_account_book"], 4),
            supported_minor=3,
        )
    for cmd_kind in ("strategy_submit", "strategy_cancel", "strategy_result"):
        with pytest.raises(WireCodecError, match="WIRE_MINOR_UNSUPPORTED"):
            decode_message(_repack_with_minor(cmd_kind, SAMPLES[cmd_kind], 4))
