# Parallel Elasticsearch calls where each one may fail on its own.
import asyncio
from typing import Any, Awaitable, List


async def gather_parts(*calls: Awaitable[Any]) -> List[Any]:
    """asyncio.gather(..., return_exceptions=True), but a call that was cancelled (seen when the connection to the
    cluster fails) gets the error of a call that really failed, or a RuntimeError: a CancelledError is a
    BaseException, not an Exception, so callers would take it for a response."""
    results = await asyncio.gather(*calls, return_exceptions=True)
    cause = next((r for r in results if isinstance(r, Exception)), None)
    return [(cause or RuntimeError("Request cancelled")) if isinstance(r, asyncio.CancelledError) else r
            for r in results]
