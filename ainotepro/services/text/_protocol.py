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
            on_fragment("error", json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    except Exception:
        # Error rendering is diagnostic only; never output a raw fallback.
        pass


def _finish(value: Any) -> str:
    if value in ("stop", "end", "complete", "completed", "end_turn", "stop_sequence"):
        return "normal"
    if value in ("length", "max_tokens", "max_token", "output_limit"):
        return "output_limit"
    # Only explicitly abnormal server reasons are terminal ``other``; a new
    # provider-specific value is not evidence of failure.
    if value in ("content_filter", "safety", "refusal", "error", "cancelled", "tool_calls", "function_call", "tool_use"):
        return "other"
    return "unknown"


def _as_text(chunk: Any, decoder) -> str:
    if isinstance(chunk, bytes):
        return decoder.decode(chunk)
    return str(chunk or "")


def _iter_lines(chunks: Iterable[Any], decoder, remainder_out: list[str]) -> Iterable[str]:
    """Yield complete newline-delimited lines using a fragment list to avoid O(L^2) scans."""
    pending: list[str] = []
    for raw in chunks:
        piece = _as_text(raw, decoder)
        if not piece:
            continue
        if "\n" not in piece:
            pending.append(piece)
            continue
        lines = piece.split("\n")
        first = "".join(pending) + lines[0] if pending else lines[0]
        pending.clear()
        yield first
        for mid in lines[1:-1]:
            yield mid
        if lines[-1]:
            pending.append(lines[-1])
    tail = decoder.decode(b"", final=True)
    if tail:
        pending.append(tail)
    if pending:
        remainder = "".join(pending)
        if remainder:
            remainder_out.append(remainder)


def parse_sse(chunks: Iterable[Any], request_id: str = "", on_fragment=None, on_event=None) -> TextResponse:
    """Decode SSE without assuming Requests' line splitting preserves UTF-8."""
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    remainder: list[str] = []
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
        for line in _iter_lines(chunks, decoder, remainder):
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
        if remainder or data_lines:
            raise ValueError("Incomplete SSE event")
    except UnicodeDecodeError:
        raise ValueError("Invalid streaming UTF-8") from None
    return TextResponse("".join(content), done, finish, usage, request_id, "".join(reasoning), finish_reason)


def parse_anthropic_sse(chunks: Iterable[Any], request_id: str = "", on_fragment=None, on_event=None) -> TextResponse:
    """Decode Anthropic Messages SSE; message_stop is the sole completion marker."""
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    remainder: list[str] = []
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
        if on_event:
            on_event()
        if event == "error":
            try:
                error = json.loads(data)
            except (TypeError, ValueError):
                error = data
            _log_error(error, on_fragment)
            raise StreamServiceError(error)
        try:
            obj = json.loads(data)
        except (TypeError, ValueError):
            raise ValueError("Invalid SSE event") from None
        if not isinstance(obj, dict):
            raise ValueError("Invalid SSE event")
        if obj.get("type") == "error" or ("error" in obj and obj["error"] is not None):
            err = obj.get("error", obj)
            _log_error(err, on_fragment)
            raise StreamServiceError(err)

        kind = event or str(obj.get("type") or "")
        if kind == "ping":
            return
        if kind == "message_start":
            msg = obj.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
                usage = dict(msg["usage"])
            return
        if kind == "content_block_start":
            block = obj.get("content_block")
            if isinstance(block, dict):
                if block.get("type") == "text":
                    text = block.get("text")
                    if text is not None and not isinstance(text, str):
                        raise ValueError("Invalid Anthropic SSE text block")
                    if isinstance(text, str) and text:
                        content.append(text)
                        if on_fragment:
                            on_fragment("answer", text)
                elif block.get("type") == "thinking":
                    thinking = block.get("thinking")
                    if thinking is not None and not isinstance(thinking, str):
                        raise ValueError("Invalid Anthropic SSE thinking block")
                    if isinstance(thinking, str) and thinking:
                        reasoning.append(thinking)
                        if on_fragment:
                            on_fragment("reasoning", thinking)
            return
        if kind == "content_block_delta":
            delta = obj.get("delta")
            if delta is not None and not isinstance(delta, dict):
                raise ValueError("Invalid Anthropic SSE delta")
            delta = delta or {}
            delta_type = delta.get("type")
            if delta_type == "text_delta":
                text = delta.get("text")
                if text is not None and not isinstance(text, str):
                    raise ValueError("Invalid Anthropic SSE text fragment")
                if isinstance(text, str):
                    content.append(text)
                    if on_fragment:
                        on_fragment("answer", text)
            elif delta_type == "thinking_delta":
                thinking = delta.get("thinking")
                if thinking is not None and not isinstance(thinking, str):
                    raise ValueError("Invalid Anthropic SSE thinking fragment")
                if isinstance(thinking, str):
                    reasoning.append(thinking)
                    if on_fragment:
                        on_fragment("reasoning", thinking)
            return
        if kind == "message_delta":
            delta = obj.get("delta")
            if delta is not None and not isinstance(delta, dict):
                raise ValueError("Invalid Anthropic SSE message_delta")
            if isinstance(delta, dict) and "stop_reason" in delta:
                raw_reason = delta.get("stop_reason")
                if raw_reason is not None:
                    finish_reason = raw_reason if isinstance(raw_reason, str) else None
                    finish = _finish(raw_reason)
            if isinstance(obj.get("usage"), dict):
                usage = dict(obj["usage"]) if usage is None else {**usage, **obj["usage"]}
            return
        if kind == "message_stop":
            done = True

    try:
        for line in _iter_lines(chunks, decoder, remainder):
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
        if remainder or data_lines:
            raise ValueError("Incomplete SSE event")
    except UnicodeDecodeError:
        raise ValueError("Invalid streaming UTF-8") from None
    return TextResponse("".join(content), done, finish, usage, request_id, "".join(reasoning), finish_reason)


def parse_ndjson(chunks: Iterable[Any], request_id: str = "", on_fragment=None, on_event=None) -> TextResponse:
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    remainder: list[str] = []
    content: list[str] = []
    reasoning: list[str] = []
    usage = None
    finish = "unknown"
    done = False
    try:
        for line in _iter_lines(chunks, decoder, remainder):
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
        if remainder and remainder[0].strip():
            raise ValueError("Incomplete NDJSON event")
    except UnicodeDecodeError:
        raise ValueError("Invalid streaming UTF-8") from None
    return TextResponse("".join(content), done, finish, usage, request_id, "".join(reasoning))
