import asyncio

from gather import gather_parts


async def ok():
    return {"a": 1}


async def fails():
    raise ConnectionError("Connection error")


async def cancelled():
    raise asyncio.CancelledError()


def test_results_and_errors_pass_through():
    res = asyncio.run(gather_parts(ok(), fails()))
    assert res[0] == {"a": 1}
    assert isinstance(res[1], ConnectionError)


def test_cancelled_gets_the_real_error():
    res = asyncio.run(gather_parts(cancelled(), fails(), cancelled()))
    assert all(isinstance(r, ConnectionError) and str(r) == "Connection error" for r in res)


def test_cancelled_alone_becomes_runtime_error():
    res = asyncio.run(gather_parts(ok(), cancelled()))
    assert res[0] == {"a": 1}
    assert isinstance(res[1], RuntimeError) and str(res[1]) == "Request cancelled"
