# LLM chat over HTTP (aiohttp, already installed with the async Elasticsearch client), streamed token by token.
# Two protocols: OpenAI-compatible chat completions (OpenAI, Azure OpenAI, Ollama, vLLM, LM Studio, LiteLLM...)
# and the Anthropic Messages API. Nothing is stored: each call gets the whole conversation.

import json
import logging
from typing import Any, AsyncIterator, Dict, List, Tuple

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
# Max tokens field of OpenAI-compatible servers: the classic name first, then the newer one (OpenAI reasoning models
# and Azure accept only max_completion_tokens, some local servers only max_tokens)
TOKEN_LIMIT_PARAMS = ("max_tokens", "max_completion_tokens")
# Seconds: connecting, and the whole answer (long answers from slow local models)
CONNECT_TIMEOUT = 15
TOTAL_TIMEOUT = 600


class LlmError(Exception):
    pass


class TokenLimitRejected(LlmError):
    """The endpoint takes neither max tokens field: the endpoint's Max tokens setting has to be cleared."""


def _request(endpoint: LlmEndpointConfig, messages: List[Dict[str, str]], max_tokens: Any,
             limit_param: str = "max_tokens") -> Dict[str, Any]:
    """URL, headers and body of a streamed chat request (limit_param: the max tokens field, OpenAI-compatible)."""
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
            body[limit_param] = max_tokens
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


def parse_event(provider: str, data: str) -> Tuple[str, str]:
    """("text" | "thinking", text) of one server-sent event's data (text "" when it carries none); raises LlmError
    for an error event. Thinking: `reasoning_content` (llama.cpp, vLLM, DeepSeek) or `reasoning` (Ollama,
    OpenRouter) in OpenAI-compatible deltas, thinking deltas from Anthropic."""
    if data == "[DONE]":
        return "text", ""
    try:
        event = json.loads(data)
    except ValueError:
        return "text", ""
    if not isinstance(event, dict):
        return "text", ""
    if event.get("type") == "error" or ("error" in event and provider == "openai"):
        error = event.get("error")
        raise LlmError(error.get("message") if isinstance(error, dict) else str(error))
    if provider == "anthropic":
        delta = (event.get("delta") or {}) if event.get("type") == "content_block_delta" else {}
        if delta.get("thinking"):
            return "thinking", delta["thinking"]
        return "text", delta.get("text") or ""
    choices = event.get("choices") or []
    delta = (choices[0].get("delta") or {}) if choices else {}
    if delta.get("content"):
        return "text", delta["content"]
    return "thinking", delta.get("reasoning_content") or delta.get("reasoning") or ""


async def stream_chat(endpoint: LlmEndpointConfig, messages: List[Dict[str, str]],
                      max_tokens: Any = None) -> AsyncIterator[Tuple[str, str]]:
    """("text" | "thinking", text) as the answer arrives. Raises LlmError (HTTP error, error event),
    TokenLimitRejected or aiohttp errors. OpenAI-compatible with a token limit: a 400 naming max_tokens is asked
    again with max_completion_tokens; when that is refused too, TokenLimitRejected."""
    limit = max_tokens if max_tokens is not None else endpoint.max_tokens
    retry_limit = endpoint.provider == "openai" and bool(limit)
    params = TOKEN_LIMIT_PARAMS if retry_limit else TOKEN_LIMIT_PARAMS[:1]
    timeout = aiohttp.ClientTimeout(total=TOTAL_TIMEOUT, sock_connect=CONNECT_TIMEOUT)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for i, param in enumerate(params):
            req = _request(endpoint, messages, limit, param)
            async with session.post(req["url"], headers=req["headers"], json=req["json"],
                                    ssl=None if endpoint.verify_certs else False) as resp:
                if resp.status >= 400:
                    text = await resp.text()
                    if retry_limit and resp.status == 400 and param in text:
                        if i + 1 < len(params):
                            logger.info(f"LLM endpoint {endpoint.name} refused {param}, asking with {params[i + 1]}")
                            continue
                        raise TokenLimitRejected(f"The model accepts neither max_tokens nor max_completion_tokens "
                                                 f"({_error_message(resp.status, text)})")
                    raise LlmError(_error_message(resp.status, text))
                buffer = ""
                async for chunk in resp.content.iter_any():
                    buffer += chunk.decode("utf-8", errors="replace")
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        line = line.strip()
                        if line.startswith("data:"):
                            kind, text = parse_event(endpoint.provider, line[5:].strip())
                            if text:
                                yield kind, text
                return


async def test_endpoint(endpoint: LlmEndpointConfig) -> str:
    """A tiny chat to check URL, key and model, sent like a chat question (the endpoint's Max tokens; Anthropic,
    where a limit is required: 16); returns the start of the answer (or of the thinking, when no text came)."""
    parts = {"text": "", "thinking": ""}
    limit = 16 if endpoint.provider == "anthropic" else None
    async for kind, text in stream_chat(endpoint, [{"role": "user", "content": "Reply with the single word: OK"}], max_tokens=limit):
        parts[kind] += text
    if parts["text"].strip() or not parts["thinking"].strip():
        return parts["text"].strip()[:100]
    return f"(thinking) {parts['thinking'].strip()[:100]}"
