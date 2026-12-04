"""Regression tests for OCR-04: EventService FIFO sync publish before stop() and handler snapshot dispatch."""

from __future__ import annotations

import pytest

from bt_api_base.core.services import EventService

pytestmark = pytest.mark.asyncio


async def test_ocr04_sync_publish_immediately_followed_by_stop_delivers_all_events() -> None:
    svc = EventService()
    await svc.start()
    delivered: list[int] = []
    svc.subscribe("order_fill", lambda payload: delivered.append(payload))

    # Synchronous publish() inside a running loop followed immediately by stop()
    # without yielding beforehand must NOT lose events behind the None sentinel.
    for idx in range(5):
        svc.publish("order_fill", idx)
    await svc.stop()

    assert delivered == [0, 1, 2, 3, 4]


async def test_ocr04_unsubscribe_during_dispatch_does_not_skip_subsequent_handlers() -> None:
    svc = EventService()
    seen: list[str] = []

    def first(_data: object) -> None:
        seen.append("first")
        svc.unsubscribe("topic", first)

    def second(_data: object) -> None:
        seen.append("second")

    svc.subscribe("topic", first)
    svc.subscribe("topic", second)

    svc.publish("topic", {"k": 1})
    assert seen == ["first", "second"]

    # Emitting an unseen topic must not populate empty defaultdict keys.
    svc.publish("unseen_topic", {})
    assert "unseen_topic" not in svc._handlers
    assert "unseen_topic" not in svc._async_handlers
