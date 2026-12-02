from __future__ import annotations

from typing import Dict
import requests

from ..base import TextProvider, TextResponse, clean_html_output, remove_think_tags
from ._diagnostics import ProviderRequestError, StreamLog, request_failed, request_finished, request_http_returned, request_started, safe_failure, safe_url, start_gate
from ._protocol import parse_ndjson, parse_sse, _finish


class OllamaTextProvider(TextProvider):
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
        model = body["model"]; started, debug = request_started("ollama", model, "POST", url, config, body)
        log = StreamLog(config.get("_request_id", ""), config.get("_log_secrets", ()), started) if debug else None
        response = None
        try:
            streaming = bool(body.get("stream", True))
            response = requests.post(url, json=body, stream=streaming, timeout=(15, 300 if streaming else 900))
            elapsed = request_http_returned(started, response, debug); response.raise_for_status()
            if streaming and hasattr(response, "iter_content"):
                result = parse_ndjson(response.iter_content(chunk_size=1), str((config or {}).get("_request_id", "")), log.feed if log else None, log.event if log else None)
            else:
                data = response.json() or {}; message = data.get("message") or {}
                result = TextResponse(str(message.get("content") or ""), bool(data.get("done", True)),
                                      _finish(data.get("done_reason")),
                                      {k: data[k] for k in ("prompt_eval_count", "eval_count") if k in data} or None,
                                      str((config or {}).get("_request_id", "")), str(message.get("thinking") or ""))
                if log:
                    log.feed("reasoning", result.reasoning)
                    log.feed("answer", result.content)
            if not result.protocol_complete: raise ValueError("Streaming protocol ended without done")
            request_finished("ollama", model, url, response, started, elapsed, result.content, {"usage": result.usage}, debug, config=config, reasoning=result.reasoning, finish=result.finish)
            return result
        except Exception as exc:
            raise request_failed("ollama", model, url, started, exc, debug, response, vision=vision,
                                 inspect_response=response is not None and getattr(response, "status_code", 200) >= 400, log=log,
                                 request_id=config.get("_request_id", "")) from None
        finally:
            if log: log.close()
            close = getattr(response, "close", None) if response is not None else None
            if callable(close): close()

    def _openai_vision(self, url, body, config) -> TextResponse:
        # The historical visual fallback is an OpenAI wire protocol, not NDJSON.
        if not start_gate(config): raise ProviderRequestError("cancelled", None, "", "Generation was cancelled before request start.")
        model = body["model"]; started, debug = request_started("ollama", model, "POST", url, config, body); response = None
        log = StreamLog(config.get("_request_id", ""), config.get("_log_secrets", ()), started) if debug else None
        try:
            streaming = bool(body.get("stream", True))
            response = requests.post(url, json=body, stream=streaming, timeout=(15, 300 if streaming else 900)); elapsed = request_http_returned(started, response, debug); response.raise_for_status()
            if streaming and hasattr(response, "iter_content"):
                result = parse_sse(response.iter_content(chunk_size=1), str((config or {}).get("_request_id", "")), log.feed if log else None, log.event if log else None)
            else:
                data = response.json() or {}; first = (data.get("choices") or [{}])[0]; message = first.get("message") or {}
                result = TextResponse(str(message.get("content") or ""), True, _finish(first.get("finish_reason")), data.get("usage"), str((config or {}).get("_request_id", "")))
                if log: log.feed("answer", result.content)
            if not result.protocol_complete: raise ValueError("Streaming protocol ended without [DONE]")
            request_finished("ollama", model, url, response, started, elapsed, result.content, {"usage": result.usage}, debug, config=config, reasoning=result.reasoning, finish=result.finish)
            return result
        except Exception as exc:
            raise request_failed("ollama", model, url, started, exc, debug, response, vision=True,
                                 inspect_response=response is not None and getattr(response, "status_code", 200) >= 400, log=log,
                                 request_id=config.get("_request_id", "")) from None
        finally:
            if log: log.close()
            close = getattr(response, "close", None) if response is not None else None
            if callable(close): close()

    def generate_response(self, prompt: str, config: Dict) -> TextResponse:
        body = {"model": (config or {}).get("model") or "llama3", "messages": [{"role": "user", "content": prompt}], "stream": True, "options": {"temperature": (config or {}).get("temperature", .7)}}
        if (config or {}).get("json_schema"): body["format"] = config["json_schema"]
        self._apply_reasoning(body, config)
        return self._with_fallback(self._native, f"{self._base(config)}/api/chat", body, config)

    def _with_fallback(self, call, url, body, config, **kwargs):
        try:
            return call(url, body, config, **kwargs)
        except ProviderRequestError as exc:
            if exc.category != "stream-unsupported":
                raise
        fallback = dict(body)
        fallback["stream"] = False
        config.pop("_request_id", None)
        return call(url, fallback, config, **kwargs)

    def generate(self, prompt: str, config: Dict) -> str:
        value = remove_think_tags(self.generate_response(prompt, config).content)
        return value if (config or {}).get("preserve_output") else clean_html_output(value)

    def generate_image_response(self, image_url: str, prompt: str, config: Dict) -> TextResponse:
        base = self._base(config)
        if image_url.startswith("data:image/") and ";base64," in image_url:
            body = {"model": (config or {}).get("model") or "llava", "messages": [{"role": "user", "content": prompt, "images": [image_url.split(";base64,", 1)[1]]}], "stream": True, "options": {"temperature": (config or {}).get("temperature", .7)}}
            if (config or {}).get("json_schema"): body["format"] = config["json_schema"]
            self._apply_reasoning(body, config)
            result = self._with_fallback(self._native, f"{base}/api/chat", body, config, vision=True)
        else:
            body = {"model": (config or {}).get("model") or "llava", "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": image_url}}]}], "stream": True, "temperature": (config or {}).get("temperature", .7)}
            if (config or {}).get("json_schema"): body["response_format"] = {"type": "json_schema", "json_schema": {"name": "ainotepro_output", "strict": True, "schema": config["json_schema"]}}
            self._apply_reasoning(body, config); result = self._with_fallback(self._openai_vision, base + "/v1/chat/completions", body, config)
        return result

    def generate_with_image(self, image_url: str, prompt: str, config: Dict) -> str:
        result = self.generate_image_response(image_url, prompt, config)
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
