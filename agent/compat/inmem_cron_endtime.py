"""Patch the inmem runtime cron scheduler for string-typed ``end_time`` rows.

The in-memory runtime (langgraph-runtime-inmem, served by ``langgraph dev``)
accepts cron ``end_time`` from the REST JSON body and stores the raw ISO
string in ``conn.store["crons"]`` without coercion, while ``Crons.next``
compares it against a ``datetime``. A single such row makes every
``cron_scheduler`` tick raise ``TypeError`` and disables all cron-driven
work (background tasks, baby-sit fallback, analyzer, schedules).

Applied on import (idempotent); a no-op when the inmem runtime is absent.
"""

import logging
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

_applied = False

_EPOCH = datetime.fromtimestamp(0, tz=UTC)


def _coerce_datetime(value: Any) -> Any:
    """Parse an ISO string into a ``datetime``.

    Unparsable strings fall back to epoch so the scheduler treats the row as
    expired and skips it instead of crashing on the comparison. ``datetime``
    and ``None`` pass through unchanged.
    """
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return _EPOCH
    return value


def _coerce_conn_crons(conn: Any) -> int:
    """Coerce string datetime fields of the given connection's crons in place.

    Repairs rows written before this patch (and any written out-of-process),
    so ``Crons.next`` never compares a string to a ``datetime``. Returns the
    number of fields repaired.
    """
    store = getattr(conn, "store", None)
    crons = store.get("crons") if isinstance(store, dict) else None
    if not isinstance(crons, list):
        return 0
    repaired = 0
    for cron in crons:
        if not isinstance(cron, dict):
            continue
        for field in ("end_time", "next_run_date"):
            if isinstance(cron.get(field), str):
                cron[field] = _coerce_datetime(cron[field])
                repaired += 1
    return repaired


def apply_inmem_cron_endtime_patch() -> bool:
    """Patch ``Crons.put``/``Crons.update``/``Crons.next`` for string ``end_time``.

    Returns True when the patch was applied (or already applied).
    """
    global _applied
    if _applied:
        return True
    try:
        import langgraph_runtime_inmem.ops as inmem_ops
    except Exception:
        return False
    _applied = True

    crons = inmem_ops.Crons

    original_put = crons.put
    original_update = crons.update
    original_next = crons.next

    async def put(*args: Any, **kwargs: Any) -> Any:
        kwargs["end_time"] = _coerce_datetime(kwargs.get("end_time"))
        return await original_put(*args, **kwargs)

    async def update(*args: Any, **kwargs: Any) -> Any:
        kwargs["end_time"] = _coerce_datetime(kwargs.get("end_time"))
        return await original_update(*args, **kwargs)

    async def next(*args: Any, **kwargs: Any):
        if args and args[0] is not None:
            try:
                _coerce_conn_crons(args[0])
            except Exception:
                logger.warning("Failed to coerce inmem cron datetimes before next()", exc_info=True)
        async for item in original_next(*args, **kwargs):
            yield item

    crons.put = staticmethod(put)
    crons.update = staticmethod(update)
    crons.next = staticmethod(next)
    logger.info("Patched inmem Crons (put/update/next) for string end_time")
    return True


def _apply_once() -> None:
    apply_inmem_cron_endtime_patch()


_apply_once()
