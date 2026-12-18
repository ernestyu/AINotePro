from __future__ import annotations

from typing import Dict, List
import time
import uuid
import requests

from ...core.endpoint_urls import (
    custom_openai_chat_endpoint,
    custom_openai_models_endpoint,
    is_custom_endpoint_provider,
    legacy_chat_endpoint,
    local_chat_endpoint,
    models_endpoint_from_chat,
    normalize_local_server_address,
)
from ...provider_presets import NO_MODELS_ENDPOINT_PROVIDERS
from ..base import TextProvider, TextResponse, clean_html_output, remove_think_tags
from ._diagnostics import ProviderRequestError, SafeStreamLog, diagnostic_call, request_failed, request_finished, request_http_returned, request_started, safe_failure, safe_url, start_gate
from ._protocol import parse_sse, _finish


class OpenAITextProvider(TextProvider):
    def __init__(self, name: str = "openai") -> None:
        self.name = name
        self._non_stream_keys: set[tuple[str, str, str, bool, bool]] = set()

    def _headers(self, config: Dict) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key := (config or {}).get("api_key"):
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    @staticmethod
    def _local_server(config: Dict) -> str:
        return normalize_local_server_address((config or {}).get("chat_endpoint") or (config or {}).get("base_url") or "")

    def _is_custom(self, config: Dict) -> bool:
        key = (config or {}).get("provider_key") or self.name
        return is_custom_endpoint_provider(key)

    def _chat_endpoint(self, config: Dict) -> str:
        if self._is_custom(config):
            return custom_openai_chat_endpoint((config or {}).get("base_url", ""))
        if (config or {}).get("provider_key") in {"llama_cpp", "vllm"}:
            return local_chat_endpoint(self._local_server(config))
        if "chat_endpoint" in (config or {}):
            return (config or {}).get("chat_endpoint", "").strip()
        return legacy_chat_endpoint((config or {}).get("base_url", ""))

    def _models_endpoint(self, config: Dict) -> str:
        if self._is_custom(config):
            return custom_openai_models_endpoint((config or {}).get("base_url", ""))
        key = (config or {}).get("provider_key") or self.name
        return "" if key in NO_MODELS_ENDPOINT_PROVIDERS else models_endpoint_from_chat(self._chat_endpoint(config))

    def list_models(self, config: Dict) -> List[str]:
        url = self._models_endpoint(config)
        if not url:
            raise ValueError("Cannot safely derive Models from this Chat Endpoint; enter the model manually.")
        is_custom = self._is_custom(config)
        try:
            get_kwargs = {"headers": self._headers(config), "timeout": 12}
            if is_custom:
                get_kwargs["allow_redirects"] = False
            response = requests.get(url, **get_kwargs)
            if is_custom:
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
        return sorted(m.get("id", "") for m in data["data"] if isinstance(m, dict) and m.get("id"))

    @staticmethod
    def _apply_reasoning(body: Dict, config: Dict) -> None:
        choices = (config or {}).get("reasoning_by_model") or {}
        mode = choices.get(body.get("model", ""), "default") if isinstance(choices, dict) else "default"
        effort = {"off": "none", "low": "low", "medium": "medium", "high": "high"}.get(mode)
        if effort is not None:
            body["reasoning_effort"] = effort

    def _post(self, url, body, config, *, stream: bool, vision: bool) -> TextResponse:
        model = body["model"]
        if not start_gate(config):
            raise ProviderRequestError("cancelled", None, "", "Generation was cancelled before request start.")
        config["_request_id"] = uuid.uuid4().hex
        started, debug = diagnostic_call(request_started, self.name, model, "POST", url, config, body, default=(time.perf_counter(), False))
        log = diagnostic_call(SafeStreamLog, config.get("_request_id", ""), config.get("_log_secrets", ()), started, streaming=stream) if debug else None
        is_custom = self._is_custom(config)
        response = None
        try:
            post_kwargs = {
                "json": body,
                "headers": self._headers(config),
                "stream": stream,
                "timeout": (15, 300 if stream else 900),
            }
            if is_custom:
                post_kwargs["allow_redirects"] = False
            response = requests.post(url, **post_kwargs)
            elapsed = diagnostic_call(request_http_returned, started, response, debug, config.get("_request_id", "N/A"), default=time.perf_counter() - started)
            if is_custom:
                status = getattr(response, "status_code", None)
                if type(status) is int and 300 <= status < 400:
                    raise ValueError("HTTP redirects are not allowed for Custom Endpoints")
            response.raise_for_status()
            if stream and hasattr(response, "iter_content"):
                result = parse_sse(response.iter_content(chunk_size=1), str((config or {}).get("_request_id", "")), log.feed if log else None, log.event if log else None)
            else:
                data = response.json() or {}
                choices = data.get("choices", []) if isinstance(data, dict) else []
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict) or not isinstance(choices[0].get("message"), dict):
                    raise ValueError("No choices returned from API")
                first = choices[0]
                message = first["message"]
                finish = _finish(first.get("finish_reason"))
                content = message.get("content")
                if not isinstance(content, str) and not (content is None and finish == "other"):
                    raise ValueError("Invalid OpenAI response content")
                result = TextResponse(content or "", True, finish,
                                      data.get("usage") if isinstance(data.get("usage"), dict) else None,
                                      str((config or {}).get("_request_id", "")),
                                      str(message.get("reasoning_content") or message.get("reasoning") or ""),
                                      first.get("finish_reason") if isinstance(first.get("finish_reason"), str) else None)
                if log:
                    log.feed("reasoning", result.reasoning)
                    log.feed("answer", result.content)
            if not result.protocol_complete:
                raise ValueError("Streaming protocol ended without [DONE]")
            if log:
                log.close(); log = None
            diagnostic_call(request_finished, self.name, model, url, response, started, elapsed, result.content, {"usage": result.usage}, debug, config=config, reasoning=result.reasoning, finish=result.finish, finish_reason=result.finish_reason)
            return result
        except Exception as exc:
            raise request_failed(self.name, model, url, started, exc, debug, response, vision=vision,
                                 inspect_response=response is not None and getattr(response, "status_code", 200) >= 400, log=log,
                                 request_id=config.get("_request_id", ""), secrets=config.get("_log_secrets", ())) from None
        finally:
            if log: log.close()
            close = getattr(response, "close", None) if response is not None else None
            if callable(close): close()

    def _response(self, body: Dict, config: Dict, *, vision=False) -> TextResponse:
        url = self._chat_endpoint(config)
        compat_key = (
            str(url or ""),
            str(body.get("model", "")),
            "openai_chat",
            bool(vision),
            bool((config or {}).get("json_schema")),
        )
        if compat_key in self._non_stream_keys:
            direct = dict(body)
            direct["stream"] = False
            config.pop("_request_id", None)
            config.pop("_fallback_from", None)
            return self._post(url, direct, config, stream=False, vision=vision)
        body = dict(body); body["stream"] = True
        try:
            return self._post(url, body, config, stream=True, vision=vision)
        except ProviderRequestError as exc:
            # This is intentionally narrower than a generic 400 fallback.
            if exc.category != "stream-unsupported":
                diagnostic_call(print, f"[AINotePro] LLM compatibility decision previous_id={getattr(exc, 'request_id', '') or 'N/A'} category={exc.category} allowed=no")
                raise
            previous_id = getattr(exc, "request_id", "")
        diagnostic_call(print, f"[AINotePro] LLM compatibility decision previous_id={previous_id or 'N/A'} category=stream-unsupported allowed=yes")
        fallback = dict(body); fallback["stream"] = False
        config.pop("_request_id", None)
        config["_fallback_from"] = previous_id
        try:
            result = self._post(self._chat_endpoint(config), fallback, config, stream=False, vision=vision)
            self._non_stream_keys.add(compat_key)
            return result
        except ProviderRequestError as exc:
            if exc.category == "cancelled":
                diagnostic_call(print, f"[AINotePro] LLM compatibility fallback previous_id={previous_id or 'N/A'} started=no reason=cancelled")
            raise
        finally:
            config.pop("_fallback_from", None)

    def generate_response(self, prompt: str, config: Dict) -> TextResponse:
        body = {"model": (config or {}).get("model") or "gpt-4o-mini", "temperature": (config or {}).get("temperature", .5), "messages": [{"role": "user", "content": prompt}]}
        if (config or {}).get("json_schema"):
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "ainotepro_output", "strict": True, "schema": config["json_schema"]}}
        self._apply_reasoning(body, config)
        return self._response(body, config)

    def generate_image_response(self, image_url: str, prompt: str, config: Dict) -> TextResponse:
        body = {"model": (config or {}).get("model") or "gpt-4o-mini", "temperature": (config or {}).get("temperature", .5), "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": image_url}}]}]}
        if (config or {}).get("json_schema"):
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "ainotepro_output", "strict": True, "schema": config["json_schema"]}}
        self._apply_reasoning(body, config)
        return self._response(body, config, vision=True)

    def generate(self, prompt: str, config: Dict) -> str:
        response = self.generate_response(prompt, config)
        if not response.protocol_complete or response.finish == "other":
            raise ProviderRequestError("protocol-error", None, "", "Response ended abnormally.")
        value = remove_think_tags(response.content)
        return value if (config or {}).get("preserve_output") else clean_html_output(value)

    def generate_with_image(self, image_url: str, prompt: str, config: Dict) -> str:
        response = self.generate_image_response(image_url, prompt, config)
        if not response.protocol_complete or response.finish == "other":
            raise ProviderRequestError("protocol-error", None, "", "Response ended abnormally.")
        value = remove_think_tags(response.content)
        return value if (config or {}).get("preserve_output") else clean_html_output(value)
