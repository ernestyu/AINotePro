from __future__ import annotations

from typing import Dict
import time
import uuid
import requests

from ..base import TextProvider, TextResponse, clean_html_output, remove_think_tags
from ._diagnostics import ProviderRequestError, SafeStreamLog, diagnostic_call, request_failed, request_finished, request_http_returned, request_started, safe_failure, safe_url, start_gate
from ._protocol import parse_ndjson, parse_sse, _finish


class OllamaTextProvider(TextProvider):
    def __init__(self, name: str = "ollama") -> None:
        self.name = name
        self._non_stream_keys: set[tuple[str, str, str, bool, bool]] = set()

    def _base(self, config: Dict) -> str:
        raw = (config or {}).get("base_url", "http://localhost:11434").rstrip("/")
        for suffix in ("/api/chat", "/api/tags", "/v1/chat/completions"):
            if raw.endswith(suffix): return raw[:-len(suffix)].rstrip("/")
        return raw

    @staticmethod
    def _apply_reasoning(body: Dict, config: Dict) -> None:
        choices = (config or {}).get("reasoning_by_model") or {}
        mode = choices.get(body.get("model", ""), "default") if isinstance(choices, dict) else "default"
        if mode == "off": body["think"] = False
        elif mode in {"low", "medium", "high"}: body["think"] = True

    def _native(self, url, body, config, *, vision=False) -> TextResponse:
        if not start_gate(config):
            raise ProviderRequestError("cancelled", None, "", "Generation was cancelled before request start.")
        model = body["model"]; config["_request_id"] = uuid.uuid4().hex
        started, debug = diagnostic_call(request_started, "ollama", model, "POST", url, config, body, default=(time.perf_counter(), False))
        log = diagnostic_call(SafeStreamLog, config.get("_request_id", ""), config.get("_log_secrets", ()), started, streaming=bool(body.get("stream", True))) if debug else None
        response = None
        try:
            streaming = bool(body.get("stream", True))
            response = requests.post(url, json=body, stream=streaming, timeout=(15, 300 if streaming else 900))
            elapsed = diagnostic_call(request_http_returned, started, response, debug, config.get("_request_id", "N/A"), default=time.perf_counter() - started); response.raise_for_status()
            if streaming and hasattr(response, "iter_content"):
                result = parse_ndjson(response.iter_content(chunk_size=1), str((config or {}).get("_request_id", "")), log.feed if log else None, log.event if log else None)
            else:
                data = response.json()
                if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
                    raise ValueError("Invalid Ollama response")
                message = data["message"]
                if not isinstance(message.get("content"), str):
                    raise ValueError("Invalid Ollama response content")
                result = TextResponse(str(message.get("content") or ""), bool(data.get("done", True)),
                                      _finish(data.get("done_reason")),
                                      {k: data[k] for k in ("prompt_eval_count", "eval_count") if k in data} or None,
                                      str((config or {}).get("_request_id", "")), str(message.get("thinking") or ""),
                                      data.get("done_reason") if isinstance(data.get("done_reason"), str) else None)
                if log:
                    log.feed("reasoning", result.reasoning)
                    log.feed("answer", result.content)
            if not result.protocol_complete: raise ValueError("Streaming protocol ended without done")
            if log:
                log.close(); log = None
            diagnostic_call(request_finished, "ollama", model, url, response, started, elapsed, result.content, {"usage": result.usage}, debug, config=config, reasoning=result.reasoning, finish=result.finish, finish_reason=result.finish_reason)
            return result
        except Exception as exc:
            raise request_failed("ollama", model, url, started, exc, debug, response, vision=vision,
                                 inspect_response=response is not None and getattr(response, "status_code", 200) >= 400, log=log,
                                 request_id=config.get("_request_id", ""), secrets=config.get("_log_secrets", ())) from None
        finally:
            if log: log.close()
            close = getattr(response, "close", None) if response is not None else None
            if callable(close): close()

    def _openai_vision(self, url, body, config) -> TextResponse:
        # The historical visual fallback is an OpenAI wire protocol, not NDJSON.
        if not start_gate(config): raise ProviderRequestError("cancelled", None, "", "Generation was cancelled before request start.")
        model = body["model"]; config["_request_id"] = uuid.uuid4().hex
        started, debug = diagnostic_call(request_started, "ollama", model, "POST", url, config, body, default=(time.perf_counter(), False)); response = None
        log = diagnostic_call(SafeStreamLog, config.get("_request_id", ""), config.get("_log_secrets", ()), started, streaming=bool(body.get("stream", True))) if debug else None
        try:
            streaming = bool(body.get("stream", True))
            response = requests.post(url, json=body, stream=streaming, timeout=(15, 300 if streaming else 900)); elapsed = diagnostic_call(request_http_returned, started, response, debug, config.get("_request_id", "N/A"), default=time.perf_counter() - started); response.raise_for_status()
            if streaming and hasattr(response, "iter_content"):
                result = parse_sse(response.iter_content(chunk_size=1), str((config or {}).get("_request_id", "")), log.feed if log else None, log.event if log else None)
            else:
                data = response.json()
                choices = data.get("choices") if isinstance(data, dict) else None
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict) or not isinstance(choices[0].get("message"), dict):
                    raise ValueError("Invalid OpenAI-compatible response")
                first = choices[0]; message = first["message"]
                finish = _finish(first.get("finish_reason")); content = message.get("content")
                if not isinstance(content, str) and not (content is None and finish == "other"):
                    raise ValueError("Invalid OpenAI-compatible response content")
                result = TextResponse(content or "", True, finish, data.get("usage") if isinstance(data.get("usage"), dict) else None, str((config or {}).get("_request_id", "")), str(message.get("reasoning_content") or message.get("reasoning") or ""), first.get("finish_reason") if isinstance(first.get("finish_reason"), str) else None)
                if log:
                    log.feed("reasoning", result.reasoning)
                    log.feed("answer", result.content)
            if not result.protocol_complete: raise ValueError("Streaming protocol ended without [DONE]")
            if log:
                log.close(); log = None
            diagnostic_call(request_finished, "ollama", model, url, response, started, elapsed, result.content, {"usage": result.usage}, debug, config=config, reasoning=result.reasoning, finish=result.finish, finish_reason=result.finish_reason)
            return result
        except Exception as exc:
            raise request_failed("ollama", model, url, started, exc, debug, response, vision=True,
                                 inspect_response=response is not None and getattr(response, "status_code", 200) >= 400, log=log,
                                 request_id=config.get("_request_id", ""), secrets=config.get("_log_secrets", ())) from None
        finally:
            if log: log.close()
            close = getattr(response, "close", None) if response is not None else None
            if callable(close): close()

    def generate_response(self, prompt: str, config: Dict) -> TextResponse:
        body = {"model": (config or {}).get("model") or "llama3", "messages": [{"role": "user", "content": prompt}], "stream": True, "options": {"temperature": (config or {}).get("temperature", .5)}}
        if (config or {}).get("json_schema"): body["format"] = config["json_schema"]
        self._apply_reasoning(body, config)
        return self._with_fallback(self._native, f"{self._base(config)}/api/chat", body, config, protocol_kind="ollama_native")

    def _with_fallback(self, call, url, body, config, *, protocol_kind: str = "ollama_native", **kwargs):
        compat_key = (
            str(url or ""),
            str(body.get("model", "")),
            str(protocol_kind),
            bool(kwargs.get("vision") or protocol_kind == "ollama_openai_vision"),
            bool((config or {}).get("json_schema")),
        )
        if compat_key in self._non_stream_keys:
            direct = dict(body)
            direct["stream"] = False
            config.pop("_request_id", None)
            config.pop("_fallback_from", None)
            return call(url, direct, config, **kwargs)
        try:
            return call(url, body, config, **kwargs)
        except ProviderRequestError as exc:
            if exc.category != "stream-unsupported":
                diagnostic_call(print, f"[AINotePro] LLM compatibility decision previous_id={getattr(exc, 'request_id', '') or 'N/A'} category={exc.category} allowed=no")
                raise
            previous_id = getattr(exc, "request_id", "")
        diagnostic_call(print, f"[AINotePro] LLM compatibility decision previous_id={previous_id or 'N/A'} category=stream-unsupported allowed=yes")
        fallback = dict(body)
        fallback["stream"] = False
        config.pop("_request_id", None)
        config["_fallback_from"] = previous_id
        try:
            result = call(url, fallback, config, **kwargs)
            self._non_stream_keys.add(compat_key)
            return result
        except ProviderRequestError as exc:
            if exc.category == "cancelled":
                diagnostic_call(print, f"[AINotePro] LLM compatibility fallback previous_id={previous_id or 'N/A'} started=no reason=cancelled")
            raise
        finally:
            config.pop("_fallback_from", None)

    def generate(self, prompt: str, config: Dict) -> str:
        response = self.generate_response(prompt, config)
        if not response.protocol_complete or response.finish == "other":
            raise ProviderRequestError("protocol-error", None, "", "Response ended abnormally.")
        value = remove_think_tags(response.content)
        return value if (config or {}).get("preserve_output") else clean_html_output(value)

    def generate_image_response(self, image_url: str, prompt: str, config: Dict) -> TextResponse:
        base = self._base(config)
        if image_url.startswith("data:image/") and ";base64," in image_url:
            body = {"model": (config or {}).get("model") or "llava", "messages": [{"role": "user", "content": prompt, "images": [image_url.split(";base64,", 1)[1]]}], "stream": True, "options": {"temperature": (config or {}).get("temperature", .5)}}
            if (config or {}).get("json_schema"): body["format"] = config["json_schema"]
            self._apply_reasoning(body, config)
            result = self._with_fallback(self._native, f"{base}/api/chat", body, config, protocol_kind="ollama_native", vision=True)
        else:
            body = {"model": (config or {}).get("model") or "llava", "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": image_url}}]}], "stream": True, "temperature": (config or {}).get("temperature", .5)}
            if (config or {}).get("json_schema"): body["response_format"] = {"type": "json_schema", "json_schema": {"name": "ainotepro_output", "strict": True, "schema": config["json_schema"]}}
            self._apply_reasoning(body, config); result = self._with_fallback(self._openai_vision, base + "/v1/chat/completions", body, config, protocol_kind="ollama_openai_vision")
        return result

    def generate_with_image(self, image_url: str, prompt: str, config: Dict) -> str:
        result = self.generate_image_response(image_url, prompt, config)
        if not result.protocol_complete or result.finish == "other":
            raise ProviderRequestError("protocol-error", None, "", "Response ended abnormally.")
        value = remove_think_tags(result.content)
        return value if (config or {}).get("preserve_output") else clean_html_output(value)

    def list_models(self, config: Dict) -> list[str]:
        url = f"{self._base(config)}/api/tags"
        try:
            response = requests.get(url, timeout=30); response.raise_for_status(); data = response.json() or {}
        except Exception as exc:
            print(f"[AINotePro] Models refresh failed url={safe_url(url)} error={safe_failure(exc)}")
            raise RuntimeError("Models refresh failed; see terminal diagnostics.") from None
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list): raise ValueError("Ollama models endpoint returned an incompatible response")
        return sorted({m.get("name") or m.get("model") for m in models if isinstance(m, dict) and (m.get("name") or m.get("model"))})
