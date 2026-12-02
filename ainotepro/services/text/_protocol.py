"""Small, bounded streaming protocol decoders used by the Requests adapters."""
from __future__ import annotations

import codecs
import json
from typing import Any, Iterable

from ..base import TextResponse


def _finish(value: Any) -> str:
    if value in ("stop", "end", "complete", "completed"):
        return "normal"
    if value in ("length", "max_tokens", "max_token", "output_limit"):
        return "output_limit"
    # Only explicitly abnormal server reasons are terminal ``other``; a new
    # provider-specific value is not evidence of failure.
    if value in ("content_filter", "safety", "refusal", "error", "cancelled"):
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
    done = False

    def consume() -> None:
        nonlocal usage, finish, done, event_type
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
            if on_fragment: on_fragment("error", data)
            raise ValueError("SSE service error")
        if data == "[DONE]":
            done = True
            return
        try:
            obj = json.loads(data)
        except (TypeError, ValueError):
            raise ValueError("Invalid SSE event") from None
        if not isinstance(obj, dict):
            raise ValueError("Invalid SSE event")
        if obj.get("error"):
            if on_fragment: on_fragment("error", json.dumps(obj["error"], ensure_ascii=False))
            raise ValueError("SSE service error")
        if isinstance(obj.get("usage"), dict):
            usage = obj["usage"]
        choices = obj.get("choices")
        if not isinstance(choices, list) or not choices:
            return
        first = choices[0] if isinstance(choices[0], dict) else {}
        delta = first.get("delta") if isinstance(first.get("delta"), dict) else {}
        for key, value in delta.items():
            if key == "content" and isinstance(value, str):
                content.append(value)
                if on_fragment: on_fragment("answer", value)
            elif key in ("reasoning_content", "reasoning") and isinstance(value, str):
                reasoning.append(value)
                if on_fragment: on_fragment("reasoning", value)
        if "finish_reason" in first:
            finish = _finish(first.get("finish_reason"))

    try:
        for raw in chunks:
            buffer += _as_text(raw, decoder)
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line[:-1] if line.endswith("\r") else line
                if not line:
                    consume()
                    if done:
                        return TextResponse("".join(content), True, finish, usage, request_id, "".join(reasoning))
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
                return TextResponse("".join(content), True, finish, usage, request_id, "".join(reasoning))
        buffer += decoder.decode(b"", final=True)
        if buffer:
            raise ValueError("Incomplete SSE event")
        if data_lines:
            raise ValueError("Incomplete SSE event")
    except UnicodeDecodeError:
        raise ValueError("Invalid streaming UTF-8") from None
    return TextResponse("".join(content), done, finish, usage, request_id, "".join(reasoning))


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
                if obj.get("error"):
                    if on_fragment: on_fragment("error", json.dumps(obj["error"], ensure_ascii=False))
                    raise ValueError("NDJSON service error")
                message = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                for key, value in message.items():
                    if key == "content" and isinstance(value, str):
                        content.append(value)
                        if on_fragment: on_fragment("answer", value)
                    elif key == "thinking" and isinstance(value, str):
                        reasoning.append(value)
                        if on_fragment: on_fragment("reasoning", value)
                if obj.get("done") is True:
                    done = True
                    finish = _finish(obj.get("done_reason"))
                    usage = {key: obj[key] for key in ("prompt_eval_count", "eval_count", "total_duration", "eval_duration") if key in obj} or None
                    return TextResponse("".join(content), True, finish, usage, request_id, "".join(reasoning))
        buffer += decoder.decode(b"", final=True)
        if buffer.strip():
            raise ValueError("Incomplete NDJSON event")
    except UnicodeDecodeError:
        raise ValueError("Invalid streaming UTF-8") from None
    return TextResponse("".join(content), done, finish, usage, request_id, "".join(reasoning))
