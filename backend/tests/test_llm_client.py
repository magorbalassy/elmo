# llm_client.py: requests per provider, streamed event parsing, errors (a local fake server, no real LLM)
import asyncio
import json

import pytest
from aiohttp import web

import llm_client
from models import LlmEndpointConfig


def endpoint(provider, url="http://llm", **kw):
    return LlmEndpointConfig(id="e1", name="e", provider=provider, base_url=url, model="m", api_key="k", **kw)


def test_requests():
    r = llm_client._request(endpoint("openai", "http://llm/v1/"), [{"role": "user", "content": "hi"}], None)
    assert r["url"] == "http://llm/v1/chat/completions" and r["headers"]["authorization"] == "Bearer k"
    assert r["json"]["messages"][0]["role"] == "system" and "max_tokens" not in r["json"] and r["json"]["stream"]
    r = llm_client._request(endpoint("anthropic", "https://api.anthropic.com"), [{"role": "user", "content": "hi"}], None)
    assert r["url"] == "https://api.anthropic.com/v1/messages" and r["headers"]["x-api-key"] == "k"
    assert r["json"]["max_tokens"] == llm_client.ANTHROPIC_DEFAULT_MAX_TOKENS and r["json"]["system"]
    assert llm_client._request(endpoint("anthropic", "http://x/v1"), [], 100)["url"] == "http://x/v1/messages"


def test_parse_event():
    parse = llm_client.parse_event
    assert parse("openai", json.dumps({"choices": [{"delta": {"content": "Hel"}}]})) == ("text", "Hel")
    assert parse("openai", json.dumps({"choices": [{"delta": {"content": None, "reasoning_content": "hm"}}]})) == ("thinking", "hm")
    assert parse("openai", json.dumps({"choices": [{"delta": {"reasoning": "so"}}]})) == ("thinking", "so")
    assert parse("openai", "[DONE]")[1] == ""
    assert parse("anthropic", json.dumps({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "lo"}})) == ("text", "lo")
    assert parse("anthropic", json.dumps({"type": "content_block_delta",
                                          "delta": {"type": "thinking_delta", "thinking": "x"}})) == ("thinking", "x")
    assert parse("anthropic", json.dumps({"type": "message_delta", "delta": {"stop_reason": "end_turn"}}))[1] == ""
    assert parse("anthropic", json.dumps({"type": "message_start"}))[1] == ""
    with pytest.raises(llm_client.LlmError, match="overloaded"):
        llm_client.parse_event("anthropic", json.dumps({"type": "error", "error": {"message": "overloaded"}}))
    assert llm_client._error_message(401, '{"error": {"message": "bad key"}}') == "HTTP 401: bad key"


def run_with_server(handler, coro_factory):
    async def run():
        app = web.Application()
        app.router.add_post("/{tail:.*}", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            return await coro_factory(f"http://127.0.0.1:{port}")
        finally:
            await runner.cleanup()
    return asyncio.run(run())


async def sse(request, events):
    resp = web.StreamResponse(headers={"content-type": "text/event-stream"})
    await resp.prepare(request)
    for e in events:
        await resp.write(f"data: {e}\n\n".encode())
    await resp.write_eof()
    return resp


def test_stream_openai_and_anthropic():
    async def openai(request):
        body = await request.json()
        assert body["model"] == "m" and body["messages"][0]["role"] == "system"
        return await sse(request, [json.dumps({"choices": [{"delta": {"reasoning_content": "think"}}]})]
                         + [json.dumps({"choices": [{"delta": {"content": t}}]}) for t in ("O", "K")] + ["[DONE]"])

    async def collect(url, provider):
        parts = [p async for p in llm_client.stream_chat(endpoint(provider, url), [{"role": "user", "content": "q"}])]
        return "".join(t for k, t in parts if k == "text"), "".join(t for k, t in parts if k == "thinking")

    assert run_with_server(openai, lambda url: collect(url + "/v1", "openai")) == ("OK", "think")
    assert run_with_server(openai, lambda url: llm_client.test_endpoint(endpoint("openai", url + "/v1"))) == "OK"

    async def anthropic(request):
        assert request.path == "/v1/messages" and request.headers["x-api-key"] == "k"
        events = [{"type": "message_start"}, {"type": "content_block_delta", "delta": {"text": "Hi"}},
                  {"type": "message_stop"}]
        return await sse(request, [json.dumps(e) for e in events])

    assert run_with_server(anthropic, lambda url: collect(url, "anthropic")) == ("Hi", "")


def test_stream_http_error():
    async def denied(request):
        return web.json_response({"error": {"message": "invalid api key"}}, status=401)

    async def go(url):
        return [t async for t in llm_client.stream_chat(endpoint("openai", url), [{"role": "user", "content": "q"}])]

    with pytest.raises(llm_client.LlmError, match="HTTP 401: invalid api key"):
        run_with_server(denied, go)


def test_token_limit_fallback():
    seen = []

    def server(accepted):
        async def handler(request):
            body = await request.json()
            param = next((p for p in llm_client.TOKEN_LIMIT_PARAMS if p in body), None)
            seen.append(param)
            if param and param not in accepted:
                return web.json_response({"error": {"message": f"Unsupported parameter: '{param}' is not supported"}},
                                         status=400)
            return await sse(request, [json.dumps({"choices": [{"delta": {"content": "OK"}}]})])
        return handler

    async def go(url, **kw):
        parts = [p async for p in llm_client.stream_chat(endpoint("openai", url, **kw), [{"role": "user", "content": "q"}])]
        return "".join(t for _, t in parts)

    # Azure / OpenAI reasoning models: max_tokens refused, asked again with max_completion_tokens
    assert run_with_server(server({"max_completion_tokens"}), lambda url: go(url, max_tokens=100)) == "OK"
    assert seen == ["max_tokens", "max_completion_tokens"]
    # neither accepted: TokenLimitRejected (the UI offers to remove Max tokens)
    seen.clear()
    with pytest.raises(llm_client.TokenLimitRejected):
        run_with_server(server(set()), lambda url: go(url, max_tokens=100))
    assert seen == ["max_tokens", "max_completion_tokens"]
    # no Max tokens: no limit field, one request; the OpenAI-compatible test sends none either
    seen.clear()
    assert run_with_server(server(set()), lambda url: go(url)) == "OK"
    assert run_with_server(server(set()), lambda url: llm_client.test_endpoint(endpoint("openai", url))) == "OK"
    assert seen == [None, None]
