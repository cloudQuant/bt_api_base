"""Regression tests for OCR-08: optional dependency guards in utils.py and BaseDataStream lifecycle/monotonic wait."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from bt_api_base.feeds.base_stream import BaseDataStream, ConnectionState
from bt_api_base.functions import utils as utils_mod


class _DummyStream(BaseDataStream):
    def __init__(self) -> None:
        super().__init__()
        self.loop_entries = 0
        self._exit_event = threading.Event()

    def connect(self) -> None:
        self.state = ConnectionState.CONNECTED

    def disconnect(self) -> None:
        self._exit_event.set()
        self.state = ConnectionState.DISCONNECTED

    def subscribe_topics(self, topics: list[dict[str, Any]]) -> None:
        return None

    def _run_loop(self) -> None:
        self.loop_entries += 1
        self._exit_event.wait(timeout=5.0)


def test_ocr08_utils_optional_dependency_guards(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(utils_mod, "requests", None)
    assert utils_mod.get_public_ip() is None

    configs = tmp_path / "configs"
    configs.mkdir()
    (configs / "sample.yaml").write_text("k: v\n", encoding="utf-8")
    monkeypatch.setattr(utils_mod, "yaml", None)
    with pytest.raises(ImportError, match="PyYAML is required"):
        utils_mod.read_yaml_file("sample.yaml", data_root=tmp_path)

    monkeypatch.setattr(utils_mod, "load_dotenv", None)
    monkeypatch.setattr(utils_mod, "find_dotenv", None)
    monkeypatch.setenv("OKX_API_KEY", "okx-env-only")
    cfg = utils_mod.read_account_config()
    assert cfg["okx"]["public_key"] == "okx-env-only"


def test_ocr08_base_data_stream_idempotent_start_and_monotonic_wait_connected() -> None:
    stream = _DummyStream()
    for bad_timeout, bad_interval in (
        (-1, 0.1),
        (True, 0.1),
        (float("nan"), 0.1),
        (1.0, 0.0),
        (1.0, -0.5),
        (1.0, False),
    ):
        with pytest.raises(ValueError):
            stream.wait_connected(timeout=bad_timeout, interval=bad_interval)  # type: ignore[arg-type]

    assert stream.wait_connected(timeout=0.02, interval=0.05) is False

    stream.start()
    first_thread = stream._thread
    time.sleep(0.01)
    # Calling start() again while alive must NOT spawn a duplicate worker thread.
    stream.start()
    assert stream._thread is first_thread
    assert stream.loop_entries == 1

    stream.connect()
    assert stream.wait_connected(timeout=0.0, interval=0.1) is True

    stream.stop()
    assert first_thread is not None and not first_thread.is_alive()
