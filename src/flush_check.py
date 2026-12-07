"""External batch check over HTTP, run before a batch is delivered.

The check fails open: only HTTP 200 with ``{"decision": "drop"}`` drops the
batch. See ``docs/adr/0001-external-batch-check.md``.
"""

import asyncio
import logging
from typing import Any

import httpx

from . import target_file
from .config import FlushCheck

logger = logging.getLogger(__name__)

REASON_LOG_LIMIT = 200


async def _ask(check: FlushCheck, payload: dict) -> httpx.Response:
    # httpx timeouts apply to each connect/read/write; the limit here is total.
    async with httpx.AsyncClient(timeout=None) as client:
        return await client.post(check.url, json=payload)


async def check_batch(
    check: FlushCheck, instance_name: str, messages: list, trigger: Any
) -> bool:
    """Ask ``check.url`` whether the batch is still needed; ``False`` drops it.

    Any failure lets the batch through with a warning. The batch text is never
    logged, so warnings carry only the status or the error type.
    """
    ids = [m.id for m in messages]
    try:
        payload = {
            "instance": instance_name,
            "text": await target_file.build_content(messages, trigger),
        }
        response = await asyncio.wait_for(
            _ask(check, payload), timeout=check.timeout_ms / 1000
        )
        answer = response.json() if response.status_code == 200 else None
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning(
            "flush_check failed for %s batch %s, delivering: %s",
            instance_name,
            ids,
            type(exc).__name__,
        )
        return True
    decision = answer.get("decision") if isinstance(answer, dict) else None
    if decision == "keep":
        return True
    if decision != "drop":
        logger.warning(
            "flush_check gave no decision for %s batch %s (status %s), delivering",
            instance_name,
            ids,
            response.status_code,
        )
        return True
    reason = " ".join(str(answer.get("reason") or "").split())
    logger.info(
        "flush_check dropped %s batch %s: %s",
        instance_name,
        ids,
        reason[:REASON_LOG_LIMIT],
    )
    return False
