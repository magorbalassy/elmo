# LLM chat over HTTP (aiohttp, already installed with the async Elasticsearch client), streamed token by token.
# Two protocols: OpenAI-compatible chat completions (OpenAI, Azure OpenAI, Ollama, vLLM, LM Studio, LiteLLM...)
# and the Anthropic Messages API. Nothing is stored: each call gets the whole conversation.

import json
import logging
from typing import Any, AsyncIterator, Dict, List

import aiohttp

from models import LlmEndpointConfig

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are an Elasticsearch expert helping an operator who monitors Elasticsearch clusters with Elmo, a read-only "
    "monitoring tool. The user shares data collected from a cluster (hot threads, health checks, shard allocation "
    "explanations...) and asks about it. Explain what the data shows, the likely causes and what to check or change, "
    "concretely and briefly. Say when the data is not enough to be sure. Answer in Markdown."
)
# Anthropic requires max_tokens
ANTHROPIC_DEFAULT_MAX_TOKENS = 4096
ANTHROPIC_VERSION = "2023-06-01"
# Seconds: connecting, and the whole answer (long answers from slow local models)
CONNECT_TIMEOUT = 15
TOTAL_TIMEOUT = 600


class LlmError(Exception):
    pass


def _request(endpoint: LlmEndpointConfig, messages: List[Dict[str, str]], max_tokens: Any) -> Dict[str, Any]:
    """URL, headers and body of a streamed chat request."""
    base = endpoint.base_url.rstrip("/")
    if endpoint.provider == "anthropic":
        headers = {"anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
        if endpoint.api_key:
            headers["x-api-key"] = endpoint.api_key
        url = base + ("/messages" if base.endswith("/v1") else "/v1/messages")
        body = {"model": endpoint.model, "system": SYSTEM_PROMPT, "messages": messages, "stream": True,
                "max_tokens": max_tokens or ANTHROPIC_DEFAULT_MAX_TOKENS}
    else:
        headers = {"content-type": "application/json"}
        if endpoint.api_key:
            headers["authorization"] = f"Bearer {endpoint.api_key}"
        url = base + "/chat/completions"
        body = {"model": endpoint.model, "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *messages],
                "stream": True}
        if max_tokens:
            body["max_tokens"] = max_tokens
    return {"url": url, "headers": headers, "json": body}


def _error_message(status: int, text: str) -> str:
    """Error from the provider's answer ({"error": {"message": ...}} for both), else the start of the body."""
    try:
        body = json.loads(text)
        error = body.get("error") if isinstance(body, dict) else None
        message = error.get("message") if isinstance(error, dict) else error
        if message:
            return f"HTTP {status}: {message}"
    except ValueError:
        pass
    return f"HTTP {status}: {text[:300] or 'no details'}"


def parse_event(provider: str, data: str) -> str:
    """Text of one server-sent event's data ("" when it carries none); raises LlmError for an error event."""
    if data == "[DONE]":
        return ""
    try:
        event = json.loads(data)
    except ValueError:
        return ""
    if not isinstance(event, dict):
        return ""
    if event.get("type") == "error" or ("error" in event and provider == "openai"):
        error = event.get("error")
        raise LlmError(error.get("message") if isinstance(error, dict) else str(error))
    if provider == "anthropic":
        delta = event.get("delta") or {}
        return delta.get("text") or "" if event.get("type") == "content_block_delta" else ""
    choices = event.get("choices") or []
    return ((choices[0].get("delta") or {}).get("content") or "") if choices else ""


async def stream_chat(endpoint: LlmEndpointConfig, messages: List[Dict[str, str]],
                      max_tokens: Any = None) -> AsyncIterator[str]:
    """Answer text as it arrives. Raises LlmError (HTTP error, error event) or aiohttp errors."""
    req = _request(endpoint, messages, max_tokens if max_tokens is not None else endpoint.max_tokens)
    timeout = aiohttp.ClientTimeout(total=TOTAL_TIMEOUT, sock_connect=CONNECT_TIMEOUT)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(req["url"], headers=req["headers"], json=req["json"],
                                ssl=None if endpoint.verify_certs else False) as resp:
            if resp.status >= 400:
                raise LlmError(_error_message(resp.status, await resp.text()))
            buffer = ""
            async for chunk in resp.content.iter_any():
                buffer += chunk.decode("utf-8", errors="replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    line = line.strip()
                    if line.startswith("data:"):
                        text = parse_event(endpoint.provider, line[5:].strip())
                        if text:
                            yield text


async def test_endpoint(endpoint: LlmEndpointConfig) -> str:
    """A tiny chat to check URL, key and model; returns the start of the answer."""
    answer = ""
    async for text in stream_chat(endpoint, [{"role": "user", "content": "Reply with the single word: OK"}], max_tokens=16):
        answer += text
    return answer.strip()[:100]
