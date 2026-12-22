"""Tests for the inmem cron ``end_time`` string-compat patch.

Regression: the inmem runtime stores a cron ``end_time`` from the REST body
as a raw ISO string, and ``Crons.next`` compares it to a ``datetime``, so one
poison row crashes every ``cron_scheduler`` tick of the ``langgraph dev``
process (TypeError: '<' not supported between 'str' and 'datetime').
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

import agent.compat.inmem_cron_endtime as cron_patch
from agent.compat import inmem_cron_endtime


@pytest.fixture(scope="module")
def inmem_ops() -> Any:
    pytest.importorskip("langgraph_runtime_inmem.ops")
    import langgraph_runtime_inmem.ops as ops

    return ops


def _cron_row(cron_id: str, end_time: object, next_run_date: object, enabled: bool = True) -> dict:
    now = datetime.now(UTC)
    return {
        "cron_id": cron_id,
        "end_time": end_time,
        "next_run_date": next_run_date,
        "enabled": enabled,
        "schedule": "* * * * *",
        "timezone": "UTC",
        "payload": {},
        "metadata": {},
        "on_run_completed": None,
        "assistant_id": None,
        "thread_id": None,
        "user_id": "",
        "created_at": now,
        "updated_at": now,
    }


class TestCoerceDatetime:
    def test_datetime_passthrough(self) -> None:
        value = datetime.now(UTC)
        assert inmem_cron_endtime._coerce_datetime(value) is value

    def test_none_passthrough(self) -> None:
        assert inmem_cron_endtime._coerce_datetime(None) is None

    def test_iso_zulu_parsed(self) -> None:
        value = inmem_cron_endtime._coerce_datetime("2026-12-18T05:04:30Z")
        assert value == datetime(2026, 12, 18, 5, 4, 30, tzinfo=UTC)

    def test_iso_offset_parsed(self) -> None:
        value = inmem_cron_endtime._coerce_datetime("2026-12-18T05:04:30+00:00")
        assert value == datetime(2026, 12, 18, 5, 4, 30, tzinfo=UTC)

    def test_unparsable_falls_back_to_epoch(self) -> None:
        value = inmem_cron_endtime._coerce_datetime("not-a-date")
        assert isinstance(value, datetime)
        assert value < datetime.now(UTC)


class TestPatchedCrons:
    def test_wrappers_installed(self, inmem_ops: Any) -> None:
        assert cron_patch.apply_inmem_cron_endtime_patch() is True
        assert inmem_cron_endtime._applied
        for name in ("put", "update", "next"):
            func = getattr(inmem_ops.Crons, name)
            assert getattr(func, "__module__", None) == "agent.compat.inmem_cron_endtime", name

    def test_apply_is_idempotent(self, inmem_ops: Any) -> None:
        first = inmem_ops.Crons.next
        assert inmem_cron_endtime.apply_inmem_cron_endtime_patch() is True
        assert inmem_ops.Crons.next is first

    def test_next_skips_poison_rows(self, inmem_ops: Any) -> None:
        now = datetime.now(UTC)
        store = {
            "crons": [
                _cron_row("expired-str", (now - timedelta(hours=1)).isoformat(), now),
                _cron_row("live-str", (now + timedelta(hours=1)).isoformat(), now),
                _cron_row("live-dt", now + timedelta(hours=1), now),
                _cron_row("bad-str", "not-a-date", "not-a-date"),
                _cron_row("str-next-run", (now + timedelta(hours=1)), now.isoformat()),
            ]
        }
        conn = SimpleNamespace(store=store)

        async def run() -> list[str]:
            ids = []
            async for item in inmem_ops.Crons.next(conn, None):
                cron = item[0] if isinstance(item, tuple) else item
                ids.append(str(cron["cron_id"]))
            return ids

        assert asyncio.run(run()) == ["live-str", "live-dt", "str-next-run"]

    def test_next_repairs_rows_in_place(self, inmem_ops: Any) -> None:
        now = datetime.now(UTC)
        store = {"crons": [_cron_row("live-str", (now + timedelta(hours=1)).isoformat(), now)]}
        conn = SimpleNamespace(store=store)

        async def run() -> None:
            async for _item in inmem_ops.Crons.next(conn, None):
                pass

        asyncio.run(run())
        assert isinstance(store["crons"][0]["end_time"], datetime)

    def test_next_ignores_disabled_rows(self, inmem_ops: Any) -> None:
        now = datetime.now(UTC)
        store = {
            "crons": [_cron_row("off", (now + timedelta(hours=1)).isoformat(), now, enabled=False)]
        }
        conn = SimpleNamespace(store=store)

        async def run() -> int:
            count = 0
            async for _item in inmem_ops.Crons.next(conn, None):
                count += 1
            return count

        assert asyncio.run(run()) == 0
