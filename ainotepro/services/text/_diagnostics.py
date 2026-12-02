"""Small, local diagnostics helpers for the two existing Text HTTP adapters."""
from __future__ import annotations

import re
import time
import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit


def safe_url(url: str) -> str:
    """Log only scheme/host/port; custom paths may contain credentials."""
    try:
        parts = urlsplit(str(url))
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return "<invalid-url>"
        host = parts.hostname
        if ":" in host:  # IPv6 authorities need brackets.
            host = "[" + host + "]"
        port = parts.port  # Raises ValueError for invalid or ambiguous ports.
        authority = host + (f":{port}" if port is not None else "")
        return urlunsplit((parts.scheme, authority, "", "", ""))
    except (TypeError, ValueError):
        return "<invalid-url>"


def debug_enabled(config: dict) -> bool:
    """Read the authoritative flag at HTTP-start time, never an env override."""
    try:
        # Import lazily: ConfigManager itself imports Text-adjacent modules.
        from ...config.manager import ConfigManager, _CONFIG_LOCK
        with _CONFIG_LOCK:
            raw = ConfigManager._read_raw()
        return bool(isinstance(raw, dict) and raw.get("text", {}).get("debug_logging", False))
    except Exception:
        print("[AINotePro] Debug configuration read failed; detailed logging is disabled.")
        return False


def start_gate(config: dict) -> bool:
    """The single linearization point immediately before an HTTP attempt."""
    gate = (config or {}).get("_request_gate")
    register = (config or {}).get("_request_register") or (lambda: None)
    try_start = getattr(gate, "try_start", None)
    if callable(try_start):
        return bool(try_start(register))
    if gate is not None and getattr(gate, "is_set", lambda: False)():
        return False
    register()
    return True


def redacted_body(body: dict, config: dict) -> str:
    """A log-only body representation; request data is never mutated."""
    def scrub(value, key=""):
        if isinstance(value, dict):
            return {str(k): scrub(v, str(k)) for k, v in value.items()}
        if isinstance(value, list):
            return [scrub(v, key) for v in value]
        if isinstance(value, str) and (value.startswith("data:") or key == "images"):
            return f"<redacted-media length={len(value)}>"
        return value
    text = json.dumps(scrub(body), ensure_ascii=False, sort_keys=True)
    key = str((config or {}).get("api_key") or "")
    return text.replace(key, "<redacted-api-key>") if key else text


def status_of(response: Any) -> str:
    status = getattr(response, "status_code", None)
    return str(status) if status is not None else "unknown"


def safe_failure(exc: Exception) -> str:
    """Never pass an exception's potentially credential-bearing message on."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__}" + (f" HTTP {status}" if status is not None else "")


def request_started(provider: str, model: str, method: str, url: str, config: dict,
                    body: dict) -> tuple[float, bool]:
    started = time.perf_counter()
    debug = debug_enabled(config)
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    request_id = str((config or {}).get("_request_id") or uuid.uuid4().hex[:12])
    if isinstance(config, dict):
        config["_request_id"] = request_id
    print(f"[AINotePro] LLM request start id={request_id} provider={provider} model={model} method={method} "
          f"url={safe_url(url)} started_at={stamp}")
    if debug:
        print(f"[AINotePro] LLM debug request-dispatch t={started:.6f}")
        temperature = body.get("temperature", (body.get("options") or {}).get("temperature", "server_default"))
        reasoning = [(name, body[name]) for name in ("reasoning_effort", "thinking", "think") if name in body]
        reasoning_text = ", ".join(f"{name}={value!r}" for name, value in reasoning) or "server_default"
        print(f"[AINotePro] LLM debug request-body temperature={temperature!r} reasoning={reasoning_text} "
              f"max_tokens={body.get('max_tokens', 'server_default')!r} stream={body.get('stream', 'server_default')!r}")
        print(f"[AINotePro] LLM debug id={request_id} body={redacted_body(body, config)}")
    return started, debug


def request_http_returned(started: float, response: Any, debug: bool) -> float:
    elapsed = time.perf_counter() - started
    if debug:
        print(f"[AINotePro] LLM debug http-returned status={status_of(response)} http_ms={elapsed * 1000:.1f}")
    return elapsed


def request_finished(provider: str, model: str, url: str, response: Any, started: float,
                     http_elapsed: float, content: str, data: Any, debug: bool,
                     *, config: dict | None = None, reasoning: str = "", finish: str = "unknown") -> None:
    total = time.perf_counter() - started
    processing = max(0.0, total - http_elapsed)
    usage = data.get("usage") if isinstance(data, dict) else None
    usage_text = ""
    if isinstance(usage, dict):
        input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
        output_tokens = usage.get("completion_tokens", usage.get("output_tokens"))
        pairs = []
        if input_tokens is not None:
            pairs.append(f"input_tokens={input_tokens}")
        if output_tokens is not None:
            pairs.append(f"output_tokens={output_tokens}")
        if pairs:
            usage_text = " " + " ".join(pairs)
    print(f"[AINotePro] LLM request complete provider={provider} model={model} status={status_of(response)} "
          f"url={safe_url(url)} http_ms={http_elapsed * 1000:.1f} total_ms={total * 1000:.1f} "
          f"chars={len(content)}{usage_text}")
    if debug:
        print(f"[AINotePro] LLM debug response-processed processing_ms={processing * 1000:.1f}")
        key = str((config or {}).get("api_key") or "")
        redact = lambda value: value.replace(key, "<redacted-api-key>") if key else value
        request_id = str((config or {}).get("_request_id") or "N/A")
        if reasoning:
            print(f"[AINotePro] LLM debug id={request_id} reasoning={redact(reasoning)}")
        print(f"[AINotePro] LLM debug id={request_id} answer={redact(content)} finish={finish} usage={usage or 'N/A'}")


class ProviderRequestError(RuntimeError):
    """Safe, structured HTTP failure; the raw response is never exposed."""

    def __init__(self, category: str, http_status: int | None,
                 service_code: str, safe_summary: str):
        self.category = category
        self.http_status = http_status
        self.service_code = service_code
        self.safe_summary = safe_summary
        super().__init__(f"LLM request failed ({safe_summary}); see terminal diagnostics.")


_LIMIT_CODES = frozenset({
    "context_length_exceeded", "context_window_exceeded",
    "context_length_error", "maximum_context_length_exceeded",
    "prompt_too_long", "input_too_long", "input_length_exceeded",
    "max_tokens_exceeded", "max_output_tokens_exceeded",
    "output_token_limit_exceeded", "token_limit_exceeded",
})
_MODEL_CODES = frozenset({"model_not_found", "model_not_available",
                          "invalid_model", "unknown_model", "endpoint_not_found"})

_VISION_UNSUPPORTED_CODES = frozenset({
    "vision_not_supported", "vision_unsupported", "image_not_supported",
    "image_unsupported", "image_input_not_supported",
    "image_input_unsupported", "unsupported_image_input",
    "unsupported_image", "multimodal_not_supported",
    "multimodal_unsupported", "model_does_not_support_images",
})
_STREAM_UNSUPPORTED_CODES = frozenset({"stream_unsupported", "stream_not_supported", "unsupported_stream"})
_SCHEMA_UNSUPPORTED_CODES = frozenset({"json_schema_unsupported", "schema_unsupported", "response_format_unsupported"})


def _vision_input_rejected(response: Any, code: str) -> bool:
    """Classify explicit server vision errors; never expose untrusted messages."""
    if code in _VISION_UNSUPPORTED_CODES:
        return True
    if response is None:
        return False
    try:
        body = response.json()
        if not isinstance(body, dict):
            return False
        error = body.get("error", body)
        # Ollama native APIs may return {"error": "model does not support images"}.
        if isinstance(error, str):
            message = error
        elif isinstance(error, dict):
            message = error.get("message")
        else:
            return False
        if not isinstance(message, str) or len(message) > 2048:
            return False
        normalized = " ".join(message.lower().split())
        image_term = re.search(r"\b(image|images|vision|multimodal|image_url)\b", normalized)
        unsupported_term = re.search(
            r"\b(not supported|unsupported|does not support|doesn't support|cannot process|"
            r"can't process|not capable|not available|not a vision|text.only|only supports text)\b",
            normalized,
        )
        return bool(image_term and unsupported_term)
    except (ValueError, TypeError, AttributeError):
        return False



def _structured_error_code(response: Any) -> str:
    """Only bounded, syntactically safe structured codes are admissible."""
    if response is None:
        return ""
    try:
        body = response.json()
        if not isinstance(body, dict):
            return ""
        obj = body.get("error")
        if not isinstance(obj, dict):
            obj = body
        code = obj.get("code") or obj.get("type")
        if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", code):
            return code.lower()
    except (ValueError, TypeError, AttributeError):
        pass
    return ""


def _failure_category(exc: Exception, status: int | None, code: str) -> str:
    # Authentication HTTP statuses are authoritative even when a proxy sends
    # a contradictory service code in its error JSON.
    if status in (401, 403):
        return "auth"
    if code in _STREAM_UNSUPPORTED_CODES:
        return "stream-unsupported"
    if code in _SCHEMA_UNSUPPORTED_CODES:
        return "schema-unsupported"
    if code in _LIMIT_CODES:
        return "context-or-output-limit"
    if code in _MODEL_CODES or status == 404:
        return "invalid-model-or-endpoint"
    if status in (408, 425, 429) or (status is not None and 500 <= status < 600):
        return "retryable"
    if type(exc).__name__ in {"Timeout", "ConnectTimeout", "ReadTimeout",
                              "ConnectionError", "ConnectError"}:
        return "retryable"
    return "unknown"


def request_failed(provider: str, model: str, url: str, started: float,
                   exc: Exception, debug: bool, response: Any = None,
                   *, vision: bool = False) -> ProviderRequestError:
    elapsed = time.perf_counter() - started
    status = getattr(response, "status_code", None)
    if not isinstance(status, int):
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if not isinstance(status, int):
        status = None
    code = _structured_error_code(response)
    category = _failure_category(exc, status, code)
    if vision and category != "auth" and _vision_input_rejected(response, code):
        category = "vision-unsupported"
    status_part = f"HTTP {status}" if status is not None else type(exc).__name__
    code_part = f", code={code}" if code else ""
    # Never interpolate an untrusted service message, endpoint query,
    # credentials, request prompt, or model-generated content.
    summary = f"{category}: {status_part}{code_part}"[:160]
    print(f"[AINotePro] LLM request failed provider={provider} model={model} "
          f"url={safe_url(url)} error={summary} total_ms={elapsed * 1000:.1f}")
    if debug:
        print(f"[AINotePro] LLM debug failure-after-dispatch total_ms={elapsed * 1000:.1f}")
    return ProviderRequestError(category, status, code, summary)
