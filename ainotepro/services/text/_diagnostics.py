"""Small, local diagnostics helpers for the two existing Text HTTP adapters."""
from __future__ import annotations

import re
import time
import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit, parse_qsl, unquote

_LOG_LOCK = threading.Lock()


def diagnostic_call(function, *args, default=None, **kwargs):
    """Diagnostics must never change request or response semantics.

    Do not print exception text: it can contain prompts or credentials. If
    output itself is broken, even the fixed warning must be best-effort.
    """
    try:
        return function(*args, **kwargs)
    except Exception:
        try:
            print("[AINotePro] Diagnostic output failed; continuing without that diagnostic.")
        except Exception:
            pass
        return default


class SafeStreamLog:
    """Disable an individual log after any redaction/output failure."""
    def __init__(self, request_id, secrets, started, *, streaming):
        self.log = diagnostic_call(StreamLog, request_id, secrets, started, streaming=streaming)

    def _invoke(self, method, *args):
        if self.log is None:
            return
        try:
            getattr(self.log, method)(*args)
        except Exception:
            self.log = None
            diagnostic_call(print, "[AINotePro] Diagnostic stream disabled after an output failure.")

    def feed(self, category, value): self._invoke("feed", category, value)
    def event(self): self._invoke("event")
    def close(self): self._invoke("close")


class StreamLog:
    """Redact secrets across event categories before emitting log fragments."""
    def __init__(self, request_id, secret, started=None, *, streaming=True):
        self.request_id = request_id
        self.started = started
        self.first_event = None
        self.streaming = streaming
        self.reasoning_seen = False
        self.closed = False
        values = [secret] if isinstance(secret, str) else list(secret or ())
        self.secrets = tuple(sorted({form for value in values if value for form in
                                     (value, json.dumps(value, ensure_ascii=False)[1:-1],
                                      json.dumps(value, ensure_ascii=True)[1:-1]) if form}, key=len, reverse=True))
        self.pending = []
        self.encoded_pending = []

    def feed(self, category, value):
        if not value:
            return
        if category == "reasoning": self.reasoning_seen = True
        emitted = []
        if category == "error" and self.pending:
            try:
                obj = json.loads(value)
                prefix = "".join(char for _, char in self.pending)
                suffixes = [secret[len(prefix):] for secret in self.secrets
                            if secret.startswith(prefix) and len(secret) > len(prefix)]
                suffix_pattern = re.compile("|".join(re.escape(suffix) for suffix in suffixes)) if suffixes else None
                def redact_values(item):
                    if isinstance(item, str):
                        original = item
                        if suffix_pattern:
                            item = suffix_pattern.sub("<redacted-api-key>", item)
                        return item, item != original
                    if isinstance(item, dict):
                        result = {}; changed = False
                        for key, child in item.items():
                            clean_key, key_changed = redact_values(key)
                            unique_key = clean_key
                            index = 2
                            while unique_key in result:
                                unique_key = f"{clean_key}#{index}"; index += 1
                            result[unique_key], done = redact_values(child)
                            changed |= done or key_changed
                        return result, changed
                    if isinstance(item, list):
                        result = []; changed = False
                        for child in item:
                            cleaned, done = redact_values(child)
                            result.append(cleaned); changed |= done
                        return result, changed
                    return item, False
                redacted, replaced = redact_values(obj)
                if replaced:
                    value = json.dumps(redacted, ensure_ascii=False, separators=(",", ":"))
                    emitted.append((self.pending[0][0], "<redacted-api-key>"))
                    self.pending.clear()
            except (TypeError, ValueError, RecursionError):
                pass
        for char in value:
            self.pending.append((category, char))
            self._flush(False, emitted)
        self._write(emitted)

    def event(self):
        if self.streaming and self.first_event is None:
            self.first_event = time.perf_counter()
            if self.started is not None:
                with _LOG_LOCK:
                    print(f"[AINotePro] LLM debug id={self.request_id} first_event_ms={(self.first_event - self.started) * 1000:.1f}")

    def close(self):
        if self.closed: return
        self.closed = True
        emitted = []
        self._flush(True, emitted)
        self._write(emitted, final=True)
        if self.first_event is None and self.started is not None:
            with _LOG_LOCK:
                print(f"[AINotePro] LLM debug id={self.request_id} first_event_ms=N/A")
        if not self.reasoning_seen:
            with _LOG_LOCK:
                print(f"[AINotePro] LLM debug id={self.request_id} reasoning=unavailable")

    def _flush(self, final, emitted):
        while self.pending:
            text = "".join(char for _category, char in self.pending)
            if not final and any(len(secret) > len(text) and secret.startswith(text) for secret in self.secrets):
                break
            match = next((secret for secret in self.secrets if text.startswith(secret)), None)
            if match:
                category = self.pending[0][0]
                del self.pending[:len(match)]
                emitted.append((category, "<redacted-api-key>"))
                continue
            if not final and any(secret.startswith(text) for secret in self.secrets):
                break
            category, char = self.pending.pop(0)
            emitted.append((category, char))

    def _write(self, emitted, final=False):
        encoded = []
        for category, value in emitted:
            for char in value:
                self.encoded_pending.append((category, char, json.dumps(char, ensure_ascii=True)[1:-1]))
                self._flush_encoded(False, encoded)
        if final:
            self._flush_encoded(True, encoded)
        grouped = []
        for category, value in encoded:
            if grouped and grouped[-1][0] == category: grouped[-1][1].append(value)
            else: grouped.append((category, [value]))
        with _LOG_LOCK:
            for category, values in grouped:
                print(f"[AINotePro] LLM debug id={self.request_id} {category}={json.dumps(''.join(values), ensure_ascii=True)}")

    def _flush_encoded(self, final, emitted):
        while self.encoded_pending:
            text = "".join(unit for _, _, unit in self.encoded_pending)
            matches = [(text.find(secret), len(secret)) for secret in self.secrets if secret in text]
            first = min((pos for pos, _ in matches), default=len(text))
            partial = len(text)
            if not final:
                for secret in self.secrets:
                    for size in range(1, min(len(secret) - 1, len(text)) + 1):
                        if text.endswith(secret[:size]): partial = min(partial, len(text) - size)
                first = min(first, partial)
            category, char, unit = self.encoded_pending[0]
            if first >= len(unit):
                self.encoded_pending.pop(0); emitted.append((category, char)); continue
            covering = [(pos, length) for pos, length in matches if pos < len(unit)]
            if not covering:
                break
            start = min(pos for pos, _ in covering)
            if partial <= start:
                break
            end = max(pos + length for pos, length in covering if pos == start)
            consumed = 0
            while self.encoded_pending and consumed < end:
                consumed += len(self.encoded_pending.pop(0)[2])
            emitted.append((category, "<redacted-api-key>"))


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


def known_credentials(url: str, config: dict) -> tuple[str, ...]:
    values = {str((config or {}).get("api_key") or "")}
    try:
        parts = urlsplit(str(url))
        values.update(unquote(v) for v in (parts.username, parts.password) if v)
        sensitive = {"key", "api_key", "apikey", "token", "access_token", "authorization", "password", "secret"}
        values.update(value for name, value in parse_qsl(parts.query, keep_blank_values=True)
                      if name.lower() in sensitive and value)
    except ValueError:
        pass
    return tuple(sorted(values - {""}, key=len, reverse=True))


def debug_enabled(config: dict) -> bool:
    """Read the authoritative flag at HTTP-start time, never an env override."""
    try:
        # Import lazily: ConfigManager itself imports Text-adjacent modules.
        from ...config.manager import ConfigManager
        return ConfigManager.read_debug_logging()
    except Exception:
        diagnostic_call(print, "[AINotePro] Debug configuration read failed; detailed logging is disabled.")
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
    secrets = (config or {}).get("_log_secrets") or known_credentials("", config or {})
    def redact(value):
        if isinstance(value, dict):
            return {redact(k): redact(v) for k, v in value.items()}
        if isinstance(value, list):
            return [redact(v) for v in value]
        if isinstance(value, str):
            for secret in secrets:
                value = value.replace(secret, "<redacted-api-key>")
        return value
    text = json.dumps(redact(scrub(body)), ensure_ascii=False, sort_keys=True)
    for secret in secrets:
        for ascii_only in (False, True):
            encoded = json.dumps(secret, ensure_ascii=ascii_only)[1:-1]
            text = text.replace(encoded, "<redacted-api-key>")
            # A pre-escaped JSON representation is escaped again when the
            # request body is serialized for logging.
            text = text.replace(json.dumps(encoded, ensure_ascii=False)[1:-1], "<redacted-api-key>")
    return text


def _safe_metadata(value, secrets):
    value = str(value)
    for secret in secrets:
        for form in (secret, json.dumps(secret, ensure_ascii=False)[1:-1], json.dumps(secret, ensure_ascii=True)[1:-1]):
            value = value.replace(form, "<redacted-api-key>")
    return value.replace("\n", "\\n").replace("\r", "\\r")


def status_of(response: Any) -> str:
    status = getattr(response, "status_code", None)
    return str(status) if type(status) is int and 100 <= status <= 599 else "unknown"


def safe_failure(exc: Exception) -> str:
    """Never pass an exception's potentially credential-bearing message on."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__}" + (f" HTTP {status}" if status is not None else "")


def request_started(provider: str, model: str, method: str, url: str, config: dict,
                    body: dict) -> tuple[float, bool]:
    started = time.perf_counter()
    debug = debug_enabled(config)
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    request_id = uuid.uuid4().hex
    if isinstance(config, dict):
        config["_request_id"] = request_id
        config["_log_secrets"] = known_credentials(url, config)
    safe_model = _safe_metadata(model, config.get("_log_secrets", ()))
    print(f"[AINotePro] LLM request start id={request_id} provider={provider} model={safe_model} method={method} "
          f"url={_safe_metadata(safe_url(url), config.get('_log_secrets', ()))} started_at={stamp}")
    if config.get("_fallback_from"):
        print(f"[AINotePro] LLM compatibility fallback id={request_id} previous_id={config['_fallback_from']} started=yes")
    if debug:
        print(f"[AINotePro] LLM debug id={request_id} request-dispatch t={started:.6f}")
        temperature = body.get("temperature", (body.get("options") or {}).get("temperature", "server_default"))
        reasoning = [(name, body[name]) for name in ("reasoning_effort", "thinking", "think") if name in body]
        reasoning_text = ", ".join(f"{name}={value!r}" for name, value in reasoning) or "server_default"
        summary = redacted_body({"temperature": temperature, "reasoning": reasoning_text, "max_tokens": body.get("max_tokens", "server_default"), "stream": body.get("stream", "server_default")}, config)
        print(f"[AINotePro] LLM debug id={request_id} request-body {summary}")
        print(f"[AINotePro] LLM debug id={request_id} body={redacted_body(body, config)}")
    return started, debug


def request_http_returned(started: float, response: Any, debug: bool, request_id: str = "N/A") -> float:
    elapsed = time.perf_counter() - started
    if debug:
        print(f"[AINotePro] LLM debug id={request_id} http-returned status={status_of(response)} http_ms={elapsed * 1000:.1f}")
    return elapsed


def request_finished(provider: str, model: str, url: str, response: Any, started: float,
                     http_elapsed: float, content: str, data: Any, debug: bool,
                     *, config: dict | None = None, reasoning: str = "", finish: str = "unknown", finish_reason: str | None = None) -> None:
    total = time.perf_counter() - started
    processing = max(0.0, total - http_elapsed)
    usage = data.get("usage") if isinstance(data, dict) else None
    usage_text = " input_tokens=N/A output_tokens=N/A"
    if isinstance(usage, dict):
        input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
        output_tokens = usage.get("completion_tokens", usage.get("output_tokens"))
        input_tokens = input_tokens if type(input_tokens) is int and input_tokens >= 0 else "N/A"
        output_tokens = output_tokens if type(output_tokens) is int and output_tokens >= 0 else "N/A"
        usage_text = f" input_tokens={input_tokens} output_tokens={output_tokens}"
        for key in ("prompt_eval_count", "eval_count"):
            value = usage.get(key)
            usage_text += f" {key}={value if type(value) is int and value >= 0 else 'N/A'}"
    safe_model = _safe_metadata(model, (config or {}).get("_log_secrets", ()))
    safe_reason = _safe_metadata(finish_reason[:120], (config or {}).get("_log_secrets", ())) if isinstance(finish_reason, str) else "N/A"
    print(f"[AINotePro] LLM request complete provider={provider} model={safe_model} status={status_of(response)} "
          f"id={(config or {}).get('_request_id', 'N/A')} url={_safe_metadata(safe_url(url), (config or {}).get('_log_secrets', ()))} http_ms={http_elapsed * 1000:.1f} total_ms={total * 1000:.1f} "
          f"chars={len(content)} finish={finish} finish_reason={safe_reason!r}{usage_text}")
    if debug:
        request_id = str((config or {}).get("_request_id") or "N/A")
        print(f"[AINotePro] LLM debug id={request_id} response-processed processing_ms={processing * 1000:.1f}")
        safe_usage = redacted_body({"usage": usage if usage is not None else "N/A"}, config or {})
        print(f"[AINotePro] LLM debug id={request_id} finish={finish} finish_reason={safe_reason!r} {safe_usage}")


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
_INVALID_REQUEST_CODES = frozenset({"invalid_request_error", "invalid_parameter", "invalid_parameter_error", "invalid_request", "unsupported_parameter"})


def _vision_input_rejected(body: Any, code: str) -> bool:
    """Classify explicit server vision errors; never expose untrusted messages."""
    if code in _VISION_UNSUPPORTED_CODES:
        return True
    if body is None:
        return False
    try:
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



def _structured_error_code(body: Any) -> str:
    """Only bounded, syntactically safe structured codes are admissible."""
    if body is None:
        return ""
    try:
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
    if status in (400, 422) and code in _STREAM_UNSUPPORTED_CODES:
        return "stream-unsupported"
    if code in _SCHEMA_UNSUPPORTED_CODES:
        return "schema-unsupported"
    if code in _LIMIT_CODES:
        return "request-limit"
    if code in _INVALID_REQUEST_CODES:
        return "invalid-request"
    if code in _MODEL_CODES or status == 404:
        return "invalid-model-or-endpoint"
    if status in (408, 425, 429) or (status is not None and 500 <= status < 600):
        return "retryable"
    pending = [exc]; seen = set(); names = set()
    while pending:
        item = pending.pop()
        if id(item) in seen: continue
        seen.add(id(item)); names.add(type(item).__name__)
        for nested in (getattr(item, "__cause__", None), getattr(item, "__context__", None), *getattr(item, "args", ())):
            if isinstance(nested, BaseException): pending.append(nested)
    if names & {"ConnectTimeout", "ConnectTimeoutError"}: return "connect-timeout"
    if names & {"ReadTimeout", "ReadTimeoutError"}: return "read-timeout"
    if names & {"ConnectionError", "ConnectError", "ProtocolError", "ChunkedEncodingError"}: return "network-error"
    if "Timeout" in names: return "read-timeout"
    return "unknown"


def request_failed(provider: str, model: str, url: str, started: float,
                   exc: Exception, debug: bool, response: Any = None,
                   *, vision: bool = False, inspect_response: bool = True,
                   log: StreamLog | None = None, request_id: str = "", secrets=()) -> ProviderRequestError:
    elapsed = time.perf_counter() - started
    status = getattr(response, "status_code", None)
    if not isinstance(status, int):
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if not isinstance(status, int):
        status = None
    from ._protocol import StreamServiceError
    error_body = exc.error_body if isinstance(exc, StreamServiceError) else None
    if inspect_response and response is not None:
        try:
            if hasattr(type(response), "content"):
                raw = response.content
                try: error_body = json.loads(raw)
                except (ValueError, TypeError, UnicodeError): error_body = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            else:
                error_body = response.json()
        except Exception as read_exc:
            error_body = None
            if status not in (401, 403, 404) and not (status is not None and status >= 500):
                exc = read_exc
    code = _structured_error_code(error_body)
    if log is not None and inspect_response and error_body is not None:
        from ._protocol import _log_error
        diagnostic_call(_log_error, error_body, log.feed)
    if log is not None:
        diagnostic_call(log.close)
    category = _failure_category(exc, status, code)
    if category == "unknown" and (status is None or status < 400) and isinstance(exc, ValueError):
        category = "protocol-error"
    if vision and category != "auth" and _vision_input_rejected(error_body, code):
        category = "vision-unsupported"
    status_part = f"HTTP {status}" if status is not None else type(exc).__name__
    if type(exc).__name__ == "ConnectTimeout":
        status_part = "connection timeout"
    elif type(exc).__name__ == "ReadTimeout":
        status_part = "read timeout"
    # Service-controlled codes may themselves contain credentials; classification
    # does not require exposing the raw value in the terminal.
    code_part = ""
    # Never interpolate an untrusted service message, endpoint query,
    # credentials, request prompt, or model-generated content.
    summary = f"{category}: {status_part}{code_part}"[:160]
    def report_failure():
        print(f"[AINotePro] LLM request failed provider={provider} model={_safe_metadata(model, secrets)} "
              f"id={request_id or 'N/A'} url={_safe_metadata(safe_url(url), secrets)} error={summary} total_ms={elapsed * 1000:.1f}")
    diagnostic_call(report_failure)
    if debug:
        diagnostic_call(print, f"[AINotePro] LLM debug id={request_id or 'N/A'} failure-after-dispatch total_ms={elapsed * 1000:.1f}")
    failure = ProviderRequestError(category, status, code, summary)
    failure.request_id = request_id
    return failure
