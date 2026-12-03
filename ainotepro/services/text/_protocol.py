"""Small, bounded streaming protocol decoders used by the Requests adapters."""
from __future__ import annotations

import codecs
import json
from typing import Any, Iterable

from ..base import TextResponse


class StreamServiceError(ValueError):
    """A service error event; untrusted details stay out of exception text."""
    def __init__(self, value):
        super().__init__("Streaming service error")
        self.error_body = value


def _log_error(value, on_fragment):
    """Preserve complete error structure in the redacted log stream."""
    if on_fragment is None: return
    try:
        if isinstance(value, str):
            on_fragment("error", value)
        else:
            # Feed decoded values before the encoded object so redaction can
            # span a previous reasoning/answer fragment and an error value.
            def strings(item):
                if isinstance(item, str):
                    on_fragment("error", item)
                elif isinstance(item, dict):
                    for child in item.values(): strings(child)
                elif isinstance(item, list):
                    for child in item: strings(child)
            strings(value)
            on_fragment("error", json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    except Exception:
        # Error rendering is diagnostic only; never output a raw fallback.
        pass


def _finish(value: Any) -> str:
    if value in ("stop", "end", "complete", "completed"):
        return "normal"
    if value in ("length", "max_tokens", "max_token", "output_limit"):
        return "output_limit"
    # Only explicitly abnormal server reasons are terminal ``other``; a new
    # provider-specific value is not evidence of failure.
    if value in ("content_filter", "safety", "refusal", "error", "cancelled", "tool_calls", "function_call"):
        return "other"
    return "unknown"


def _as_text(chunk: Any, decoder) -> str:
    if isinstance(chunk, bytes):
        return decoder.decode(chunk)
    return str(chunk or "")


def parse_sse(chunks: Iterable[Any], request_id: str = "", on_fragment=None, on_event=None) -> TextResponse:
    """Decode SSE without assuming Requests' line splitting preserves UTF-8."""
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    buffer = ""
    data_lines: list[str] = []
    event_type = ""
    content: list[str] = []
    reasoning: list[str] = []
    usage = None
    finish = "unknown"
    finish_reason = None
    done = False

    def consume() -> None:
        nonlocal usage, finish, finish_reason, done, event_type
        if not data_lines:
            if event_type == "error":
                raise ValueError("SSE service error")
            event_type = ""
            return
        data = "\n".join(data_lines)
        data_lines.clear()
        event = event_type
        event_type = ""
        if on_event: on_event()
        if event == "error":
            try:
                error = json.loads(data)
            except (TypeError, ValueError):
                error = data
            _log_error(error, on_fragment)
            raise StreamServiceError(error)
        if data == "[DONE]":
            done = True
            return
        try:
            obj = json.loads(data)
        except (TypeError, ValueError):
            raise ValueError("Invalid SSE event") from None
        if not isinstance(obj, dict):
            raise ValueError("Invalid SSE event")
        if "error" in obj and obj["error"] is not None:
            _log_error(obj["error"], on_fragment)
            raise StreamServiceError(obj["error"])
        if isinstance(obj.get("usage"), dict):
            usage = obj["usage"]
        choices = obj.get("choices")
        if choices is None:
            return
        if not isinstance(choices, list): raise ValueError("Invalid SSE choices")
        if not choices: return
        if not isinstance(choices[0], dict): raise ValueError("Invalid SSE choice")
        first = choices[0]
        delta = first.get("delta")
        if delta is not None and not isinstance(delta, dict): raise ValueError("Invalid SSE delta")
        delta = delta or {}
        for key, value in delta.items():
            if key in ("content", "reasoning_content", "reasoning") and value is not None and not isinstance(value, str):
                raise ValueError("Invalid SSE text fragment")
            if key == "content" and isinstance(value, str):
                content.append(value)
                if on_fragment: on_fragment("answer", value)
            elif key in ("reasoning_content", "reasoning") and isinstance(value, str):
                reasoning.append(value)
                if on_fragment: on_fragment("reasoning", value)
        if "finish_reason" in first:
            raw_reason = first.get("finish_reason")
            if raw_reason is not None:
                finish_reason = raw_reason if isinstance(raw_reason, str) else None
                finish = _finish(raw_reason)

    try:
        for raw in chunks:
            buffer += _as_text(raw, decoder)
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line[:-1] if line.endswith("\r") else line
                if not line:
                    consume()
                    if done:
                        return TextResponse("".join(content), True, finish, usage, request_id, "".join(reasoning), finish_reason)
                elif line.startswith(":"):
                    continue
                else:
                    name, sep, value = line.partition(":")
                    if sep and value.startswith(" "):
                        value = value[1:]
                    if name == "data":
                        data_lines.append(value)
                    elif name == "event":
                        event_type = value
            if done:
                return TextResponse("".join(content), True, finish, usage, request_id, "".join(reasoning), finish_reason)
        buffer += decoder.decode(b"", final=True)
        if buffer:
            raise ValueError("Incomplete SSE event")
        if data_lines:
            raise ValueError("Incomplete SSE event")
    except UnicodeDecodeError:
        raise ValueError("Invalid streaming UTF-8") from None
    return TextResponse("".join(content), done, finish, usage, request_id, "".join(reasoning), finish_reason)


def parse_ndjson(chunks: Iterable[Any], request_id: str = "", on_fragment=None, on_event=None) -> TextResponse:
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    buffer = ""
    content: list[str] = []
    reasoning: list[str] = []
    usage = None
    finish = "unknown"
    done = False
    try:
        for raw in chunks:
            buffer += _as_text(raw, decoder)
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                if not line.strip():
                    continue
                if on_event: on_event()
                try:
                    obj = json.loads(line)
                except ValueError:
                    raise ValueError("Invalid NDJSON event") from None
                if not isinstance(obj, dict):
                    raise ValueError("Invalid NDJSON event")
                if "error" in obj and obj["error"] is not None:
                    _log_error(obj["error"], on_fragment)
                    raise StreamServiceError(obj["error"])
                message = obj.get("message")
                if message is not None and not isinstance(message, dict): raise ValueError("Invalid NDJSON message")
                message = message or {}
                for key, value in message.items():
                    if key in ("content", "thinking") and value is not None and not isinstance(value, str):
                        raise ValueError("Invalid NDJSON text fragment")
                    if key == "content" and isinstance(value, str):
                        content.append(value)
                        if on_fragment: on_fragment("answer", value)
                    elif key == "thinking" and isinstance(value, str):
                        reasoning.append(value)
                        if on_fragment: on_fragment("reasoning", value)
                if "done" in obj and not isinstance(obj["done"], bool): raise ValueError("Invalid NDJSON done flag")
                if obj.get("done") is True:
                    done = True
                    finish = _finish(obj.get("done_reason"))
                    usage = {key: obj[key] for key in ("prompt_eval_count", "eval_count", "total_duration", "eval_duration") if key in obj} or None
                    reason = obj.get("done_reason")
                    return TextResponse("".join(content), True, finish, usage, request_id, "".join(reasoning), reason if isinstance(reason, str) else None)
        buffer += decoder.decode(b"", final=True)
        if buffer.strip():
            raise ValueError("Incomplete NDJSON event")
    except UnicodeDecodeError:
        raise ValueError("Invalid streaming UTF-8") from None
    return TextResponse("".join(content), done, finish, usage, request_id, "".join(reasoning))
