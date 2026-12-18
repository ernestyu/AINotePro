"""Minimal Anthropic-compatible Messages API adapter for Custom Endpoints."""
from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List

import requests

from ...core.endpoint_urls import (
    custom_anthropic_messages_endpoint,
    custom_anthropic_models_endpoint,
)
from ..base import TextProvider, TextResponse, clean_html_output, remove_think_tags
from ._diagnostics import (
    ProviderRequestError,
    SafeStreamLog,
    diagnostic_call,
    request_failed,
    request_finished,
    request_http_returned,
    request_started,
    safe_failure,
    safe_url,
    start_gate,
)
from ._protocol import StreamServiceError, _finish, parse_anthropic_sse

ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 4096


class AnthropicTextProvider(TextProvider):
    """Requests-based Anthropic Messages provider for Custom Endpoints."""

    def __init__(self, name: str = "anthropic_compatible") -> None:
        self.name = name
        self._non_stream_keys: set[tuple[str, str, str, bool, bool]] = set()

    @staticmethod
    def _headers(config: Dict[str, Any]) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": ANTHROPIC_VERSION,
        }
        if api_key := (config or {}).get("api_key"):
            headers["x-api-key"] = str(api_key)
        return headers

    @staticmethod
    def _messages_endpoint(config: Dict[str, Any]) -> str:
        return custom_anthropic_messages_endpoint((config or {}).get("base_url", ""))

    @staticmethod
    def _models_endpoint(config: Dict[str, Any]) -> str:
        return custom_anthropic_models_endpoint((config or {}).get("base_url", ""))

    def list_models(self, config: Dict[str, Any]) -> List[str]:
        url = self._models_endpoint(config)
        try:
            response = requests.get(
                url,
                headers=self._headers(config),
                timeout=12,
                allow_redirects=False,
            )
            status = getattr(response, "status_code", None)
            if type(status) is int and 300 <= status < 400:
                raise ValueError("HTTP redirects are not allowed for Custom Endpoints")
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            print(f"[AINotePro] Models refresh failed url={safe_url(url)} error={safe_failure(exc)}")
            raise RuntimeError("Models refresh failed; see terminal diagnostics.") from None
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ValueError("Models endpoint returned an incompatible response")
        return sorted(
            m.get("id", "")
            for m in data["data"]
            if isinstance(m, dict) and m.get("id")
        )

    @staticmethod
    def _parse_non_stream_response(data: Any, request_id: str) -> TextResponse:
        if not isinstance(data, dict):
            raise ValueError("Invalid Anthropic message response")
        if data.get("type") == "error" or ("error" in data and data["error"] is not None):
            raise StreamServiceError(data.get("error", data))
        if data.get("type") != "message":
            raise ValueError("Invalid Anthropic message response")
        stop_reason = data.get("stop_reason")
        if not isinstance(stop_reason, str) or not stop_reason:
            raise ValueError("Missing stop_reason in Anthropic response")
        finish = _finish(stop_reason)
        blocks = data.get("content")
        if not isinstance(blocks, list) or (not blocks and finish != "other"):
            raise ValueError("Invalid content in Anthropic response")
        text_parts: List[str] = []
        thinking_parts: List[str] = []
        seen_text = False
        for block in blocks:
            if not isinstance(block, dict):
                raise ValueError("Invalid content block in Anthropic response")
            block_type = block.get("type")
            if block_type == "text":
                text = block.get("text")
                if not isinstance(text, str):
                    raise ValueError("Invalid text block in Anthropic response")
                text_parts.append(text)
                seen_text = True
            elif block_type == "thinking":
                thinking = block.get("thinking")
                if not isinstance(thinking, str):
                    raise ValueError("Invalid thinking block in Anthropic response")
                thinking_parts.append(thinking)
        if not seen_text and finish != "other":
            raise ValueError("No text content returned from Anthropic API")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
        return TextResponse(
            "".join(text_parts),
            True,
            finish,
            usage,
            request_id,
            "".join(thinking_parts),
            stop_reason,
        )

    def _post(
        self,
        url: str,
        body: Dict[str, Any],
        config: Dict[str, Any],
        *,
        stream: bool,
        vision: bool,
    ) -> TextResponse:
        model = str(body["model"])
        if not start_gate(config):
            raise ProviderRequestError(
                "cancelled", None, "", "Generation was cancelled before request start."
            )
        config["_request_id"] = uuid.uuid4().hex
        started, debug = diagnostic_call(
            request_started,
            self.name,
            model,
            "POST",
            url,
            config,
            body,
            default=(time.perf_counter(), False),
        )
        log = (
            diagnostic_call(
                SafeStreamLog,
                config.get("_request_id", ""),
                config.get("_log_secrets", ()),
                started,
                streaming=stream,
            )
            if debug
            else None
        )
        response = None
        try:
            response = requests.post(
                url,
                json=body,
                headers=self._headers(config),
                stream=stream,
                timeout=(15, 300 if stream else 900),
                allow_redirects=False,
            )
            elapsed = diagnostic_call(
                request_http_returned,
                started,
                response,
                debug,
                config.get("_request_id", "N/A"),
                default=time.perf_counter() - started,
            )
            status = getattr(response, "status_code", None)
            if type(status) is int and 300 <= status < 400:
                raise ValueError("HTTP redirects are not allowed for Custom Endpoints")
            response.raise_for_status()
            req_id = str((config or {}).get("_request_id", ""))
            if stream and hasattr(response, "iter_content"):
                result = parse_anthropic_sse(
                    response.iter_content(chunk_size=1),
                    req_id,
                    log.feed if log else None,
                    log.event if log else None,
                )
            else:
                result = self._parse_non_stream_response(response.json(), req_id)
                if log:
                    log.feed("reasoning", result.reasoning)
                    log.feed("answer", result.content)
            if not result.protocol_complete:
                raise ValueError("Streaming protocol ended without message_stop")
            if log:
                log.close()
                log = None
            diagnostic_call(
                request_finished,
                self.name,
                model,
                url,
                response,
                started,
                elapsed,
                result.content,
                {"usage": result.usage},
                debug,
                config=config,
                reasoning=result.reasoning,
                finish=result.finish,
                finish_reason=result.finish_reason,
            )
            return result
        except Exception as exc:
            raise request_failed(
                self.name,
                model,
                url,
                started,
                exc,
                debug,
                response,
                vision=vision,
                inspect_response=response is not None
                and getattr(response, "status_code", 200) >= 400,
                log=log,
                request_id=config.get("_request_id", ""),
                secrets=config.get("_log_secrets", ()),
            ) from None
        finally:
            if log:
                log.close()
            close = getattr(response, "close", None) if response is not None else None
            if callable(close):
                close()

    def _response(
        self, body: Dict[str, Any], config: Dict[str, Any], *, vision: bool = False
    ) -> TextResponse:
        if (config or {}).get("json_schema"):
            raise ProviderRequestError(
                "schema-unsupported",
                None,
                "schema_unsupported",
                "Anthropic-compatible endpoints do not support OpenAI JSON Schema output.",
            )
        url = self._messages_endpoint(config)
        compat_key = (
            str(url or ""),
            str(body.get("model", "")),
            "anthropic_messages",
            bool(vision),
            False,
        )
        if compat_key in self._non_stream_keys:
            direct = dict(body)
            direct["stream"] = False
            config.pop("_request_id", None)
            config.pop("_fallback_from", None)
            return self._post(url, direct, config, stream=False, vision=vision)

        stream_body = dict(body)
        stream_body["stream"] = True
        try:
            return self._post(url, stream_body, config, stream=True, vision=vision)
        except ProviderRequestError as exc:
            if exc.category != "stream-unsupported":
                diagnostic_call(
                    print,
                    f"[AINotePro] LLM compatibility decision previous_id={getattr(exc, 'request_id', '') or 'N/A'} "
                    f"category={exc.category} allowed=no",
                )
                raise
            previous_id = getattr(exc, "request_id", "")

        diagnostic_call(
            print,
            f"[AINotePro] LLM compatibility decision previous_id={previous_id or 'N/A'} "
            "category=stream-unsupported allowed=yes",
        )
        fallback = dict(body)
        fallback["stream"] = False
        config.pop("_request_id", None)
        config["_fallback_from"] = previous_id
        try:
            result = self._post(
                self._messages_endpoint(config), fallback, config, stream=False, vision=vision
            )
            self._non_stream_keys.add(compat_key)
            return result
        except ProviderRequestError as exc:
            if exc.category == "cancelled":
                diagnostic_call(
                    print,
                    f"[AINotePro] LLM compatibility fallback previous_id={previous_id or 'N/A'} "
                    "started=no reason=cancelled",
                )
            raise
        finally:
            config.pop("_fallback_from", None)

    def generate_response(self, prompt: str, config: Dict[str, Any]) -> TextResponse:
        model = str((config or {}).get("model") or "").strip()
        if not model:
            raise ValueError("Model is required")
        body = {
            "model": model,
            "max_tokens": DEFAULT_MAX_TOKENS,
            "temperature": (config or {}).get("temperature", 0.5),
            "messages": [{"role": "user", "content": prompt}],
        }
        return self._response(body, config)

    def generate_image_response(
        self, image_url: str, prompt: str, config: Dict[str, Any]
    ) -> TextResponse:
        model = str((config or {}).get("model") or "").strip()
        if not model:
            raise ValueError("Model is required")
        if (
            not isinstance(image_url, str)
            or not image_url.startswith("data:")
            or ";base64," not in image_url
        ):
            raise ProviderRequestError(
                "vision-unsupported",
                None,
                "vision_unsupported",
                "Anthropic-compatible endpoints require inline base64 image data.",
            )
        header, b64_data = image_url.split(";base64,", 1)
        media_type = header[len("data:"):].split(";", 1)[0] or "image/png"
        body = {
            "model": model,
            "max_tokens": DEFAULT_MAX_TOKENS,
            "temperature": (config or {}).get("temperature", 0.5),
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": b64_data,
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        return self._response(body, config, vision=True)

    def generate(self, prompt: str, config: Dict[str, Any]) -> str:
        response = self.generate_response(prompt, config)
        if not response.protocol_complete or response.finish == "other":
            raise ProviderRequestError(
                "protocol-error", None, "", "Response ended abnormally."
            )
        value = remove_think_tags(response.content)
        return value if (config or {}).get("preserve_output") else clean_html_output(value)

    def generate_with_image(
        self, image_url: str, prompt: str, config: Dict[str, Any]
    ) -> str:
        response = self.generate_image_response(image_url, prompt, config)
        if not response.protocol_complete or response.finish == "other":
            raise ProviderRequestError(
                "protocol-error", None, "", "Response ended abnormally."
            )
        value = remove_think_tags(response.content)
        return value if (config or {}).get("preserve_output") else clean_html_output(value)
