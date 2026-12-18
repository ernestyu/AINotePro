"""Protocol routing, Anthropic wire conformance, redirect blocking, and log redaction tests (C03, C04, C07)."""
from __future__ import annotations

import io
import json
import sys
import types
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

if "requests" not in sys.modules:
    requests_stub = types.ModuleType("requests")
    requests_stub.get = lambda *_args, **_kwargs: None
    requests_stub.post = lambda *_args, **_kwargs: None
    sys.modules["requests"] = requests_stub

from ainotepro.core.endpoint_urls import (
    ANTHROPIC_COMPATIBLE_FORMAT,
    OPENAI_COMPATIBLE_FORMAT,
)
from ainotepro.provider_presets import NO_MODELS_ENDPOINT_PROVIDERS
from ainotepro.services.provider_factory import create_provider
from ainotepro.services.text._diagnostics import ProviderRequestError
from ainotepro.services.text.anthropic_text import ANTHROPIC_VERSION, AnthropicTextProvider
from ainotepro.services.text.openai_text import OpenAITextProvider


class _FakeHTTPResponse:
    def __init__(self, status_code=200, *, json_data=None, chunks=None, content=b""):
        self.status_code = status_code
        self._json_data = json_data
        self._chunks = chunks
        self._content = content

    @property
    def content(self):
        return self._content

    def raise_for_status(self):
        if self.status_code >= 400:
            err = RuntimeError(f"HTTP {self.status_code}")
            err.response = self
            raise err

    def json(self):
        return self._json_data

    def iter_content(self, chunk_size=1):
        assert chunk_size == 1
        return iter(self._chunks or [])

    def close(self):
        pass


class CustomTextEndpointsProtocolTests(unittest.TestCase):
    def test_c04_factory_routes_by_api_format_without_touching_builtin_anthropic(self):
        oai = create_provider(
            "text",
            "custom_endpoint:11111111-1111-4111-8111-111111111111",
            {"api_format": OPENAI_COMPATIBLE_FORMAT},
        )
        anth = create_provider(
            "text",
            "custom_endpoint:22222222-2222-4222-8222-222222222222",
            {"api_format": ANTHROPIC_COMPATIBLE_FORMAT},
        )
        builtin_anth = create_provider("text", "anthropic", {})
        self.assertIsInstance(oai, OpenAITextProvider)
        self.assertIsInstance(anth, AnthropicTextProvider)
        self.assertIsInstance(builtin_anth, OpenAITextProvider)
        self.assertIn("anthropic", NO_MODELS_ENDPOINT_PROVIDERS)

    def test_c03_redirects_blocked_on_both_custom_protocols(self):
        redirect = _FakeHTTPResponse(status_code=302)
        oai_cfg = {
            "provider_key": "custom_endpoint:11111111-1111-4111-8111-111111111111",
            "api_format": OPENAI_COMPATIBLE_FORMAT,
            "base_url": "https://oai.example/v1",
            "api_key": "sk-oai-secret",
            "model": "gpt-test",
            "_debug_logging": False,
        }
        anth_cfg = {
            "provider_key": "custom_endpoint:22222222-2222-4222-8222-222222222222",
            "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
            "base_url": "https://anth.example",
            "api_key": "sk-ant-secret",
            "model": "claude-test",
            "_debug_logging": False,
        }
        with redirect_stdout(io.StringIO()):
            with patch("ainotepro.services.text.openai_text.requests.get", return_value=redirect) as get:
                with self.assertRaises(RuntimeError):
                    OpenAITextProvider(oai_cfg["provider_key"]).list_models(oai_cfg)
                self.assertFalse(get.call_args.kwargs["allow_redirects"])
            with patch("ainotepro.services.text.openai_text.requests.post", return_value=redirect) as post:
                with self.assertRaises(ProviderRequestError):
                    OpenAITextProvider(oai_cfg["provider_key"]).generate_response("hi", dict(oai_cfg))
                self.assertFalse(post.call_args.kwargs["allow_redirects"])

            with patch("ainotepro.services.text.anthropic_text.requests.get", return_value=redirect) as get:
                with self.assertRaises(RuntimeError):
                    AnthropicTextProvider(anth_cfg["provider_key"]).list_models(anth_cfg)
                self.assertFalse(get.call_args.kwargs["allow_redirects"])
            with patch("ainotepro.services.text.anthropic_text.requests.post", return_value=redirect) as post:
                with self.assertRaises(ProviderRequestError):
                    AnthropicTextProvider(anth_cfg["provider_key"]).generate_response("hi", dict(anth_cfg))
                self.assertFalse(post.call_args.kwargs["allow_redirects"])

    def test_c04_openai_custom_endpoint_wire_and_reasoning_effort(self):
        cfg = {
            "provider_key": "custom_endpoint:11111111-1111-4111-8111-111111111111",
            "api_format": OPENAI_COMPATIBLE_FORMAT,
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-ds-secret",
            "model": "deepseek-chat",
            "temperature": 0.4,
            "reasoning_by_model": {"deepseek-chat": "high"},
            "_debug_logging": False,
        }
        provider = OpenAITextProvider(cfg["provider_key"])
        with patch(
            "ainotepro.services.text.openai_text.requests.get",
            return_value=_FakeHTTPResponse(json_data={"data": [{"id": "deepseek-chat"}]}),
        ) as get:
            models = provider.list_models(cfg)
        self.assertEqual(models, ["deepseek-chat"])
        self.assertEqual(get.call_args.args[0], "https://api.deepseek.com/models")
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer sk-ds-secret")

        sse_chunks = [
            b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n',
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n',
            b"data: [DONE]\n\n",
        ]
        with redirect_stdout(io.StringIO()):
            with patch(
                "ainotepro.services.text.openai_text.requests.post",
                return_value=_FakeHTTPResponse(chunks=sse_chunks),
            ) as post:
                res = provider.generate_response("hi", dict(cfg))
        self.assertEqual(res.content, "Hello")
        self.assertEqual(post.call_args.args[0], "https://api.deepseek.com/chat/completions")
        self.assertEqual(post.call_args.kwargs["json"]["reasoning_effort"], "high")

        # Empty api_key omits Authorization header
        no_key_cfg = {**cfg, "api_key": ""}
        with redirect_stdout(io.StringIO()):
            with patch(
                "ainotepro.services.text.openai_text.requests.post",
                return_value=_FakeHTTPResponse(chunks=sse_chunks),
            ) as post_no_key:
                provider.generate_response("hi", no_key_cfg)
        self.assertNotIn("Authorization", post_no_key.call_args.kwargs["headers"])

    def test_c04_anthropic_models_sse_and_no_reasoning_fields(self):
        cfg = {
            "provider_key": "custom_endpoint:22222222-2222-4222-8222-222222222222",
            "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
            "base_url": "https://proxy.example/anthropic",
            "api_key": "sk-ant-secret",
            "model": "claude-sonnet-4-5",
            "temperature": 0.3,
            "reasoning_by_model": {"claude-sonnet-4-5": "high"},
            "_debug_logging": True,
        }
        provider = AnthropicTextProvider(cfg["provider_key"])
        with patch(
            "ainotepro.services.text.anthropic_text.requests.get",
            return_value=_FakeHTTPResponse(
                json_data={"data": [{"id": "claude-haiku"}, {"id": "claude-sonnet-4-5"}]}
            ),
        ) as get:
            models = provider.list_models(cfg)
        self.assertEqual(models, ["claude-haiku", "claude-sonnet-4-5"])
        self.assertEqual(get.call_args.args[0], "https://proxy.example/anthropic/v1/models")
        self.assertEqual(get.call_args.kwargs["headers"]["x-api-key"], "sk-ant-secret")
        self.assertEqual(get.call_args.kwargs["headers"]["anthropic-version"], ANTHROPIC_VERSION)

        sse = [
            b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":10}}}\n\n',
            b'event: ping\ndata: {"type":"ping"}\n\n',
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"plan"}}\n\n',
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Anki "}}\n\n',
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"output"}}\n\n',
            b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":7}}\n\n',
            b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
        ]
        log_buf = io.StringIO()
        with redirect_stdout(log_buf):
            with patch(
                "ainotepro.services.text.anthropic_text.requests.post",
                return_value=_FakeHTTPResponse(chunks=sse),
            ) as post:
                res = provider.generate_response("Prompt", dict(cfg))
        self.assertTrue(res.protocol_complete)
        self.assertEqual(res.content, "Anki output")
        self.assertEqual(res.reasoning, "plan")
        self.assertEqual(res.finish, "normal")
        self.assertEqual(res.usage, {"input_tokens": 10, "output_tokens": 7})
        sent_body = post.call_args.kwargs["json"]
        self.assertEqual(post.call_args.args[0], "https://proxy.example/anthropic/v1/messages")
        self.assertTrue(sent_body["stream"])
        self.assertEqual(sent_body["max_tokens"], 4096)
        for forbidden in ("thinking", "beta", "reasoning", "reasoning_effort"):
            self.assertNotIn(forbidden, sent_body)
        # C07: API key never appears in debug logs
        self.assertNotIn("sk-ant-secret", log_buf.getvalue())

    def test_c04_anthropic_missing_message_stop_fails(self):
        cfg = {
            "provider_key": "custom_endpoint:22222222-2222-4222-8222-222222222222",
            "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
            "base_url": "https://anth.example",
            "api_key": "",
            "model": "claude-test",
            "_debug_logging": False,
        }
        provider = AnthropicTextProvider(cfg["provider_key"])
        incomplete_sse = [
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"partial"}}\n\n',
            b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\n\n',
        ]
        with redirect_stdout(io.StringIO()):
            with patch(
                "ainotepro.services.text.anthropic_text.requests.post",
                return_value=_FakeHTTPResponse(chunks=incomplete_sse),
            ) as post:
                with self.assertRaises(ProviderRequestError) as ctx:
                    provider.generate_response("Prompt", dict(cfg))
        self.assertEqual(ctx.exception.category, "protocol-error")
        self.assertNotIn("x-api-key", post.call_args.kwargs["headers"])

    def test_c04_anthropic_stream_unsupported_fallback_and_malformed_nonstream(self):
        cfg = {
            "provider_key": "custom_endpoint:22222222-2222-4222-8222-222222222222",
            "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
            "base_url": "https://anth.example",
            "api_key": "sk-ant-fallback",
            "model": "claude-test",
            "_debug_logging": False,
        }
        provider = AnthropicTextProvider(cfg["provider_key"])
        err_body = json.dumps({"error": {"code": "stream_unsupported", "message": "no stream"}}).encode("utf-8")
        stream_err = _FakeHTTPResponse(status_code=400, content=err_body)
        non_stream_ok = _FakeHTTPResponse(
            status_code=200,
            json_data={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Part 1 "},
                    {"type": "text", "text": "Part 2"},
                ],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 5, "output_tokens": 4},
            },
        )
        with redirect_stdout(io.StringIO()):
            with patch(
                "ainotepro.services.text.anthropic_text.requests.post",
                side_effect=[stream_err, non_stream_ok],
            ) as post:
                res = provider.generate_response("Prompt", dict(cfg))
        self.assertEqual(post.call_count, 2)
        self.assertIs(post.call_args_list[1].kwargs["json"]["stream"], False)
        self.assertTrue(res.protocol_complete)
        self.assertEqual(res.content, "Part 1 Part 2")
        self.assertEqual(res.finish, "normal")
        self.assertEqual(res.usage, {"input_tokens": 5, "output_tokens": 4})

        # Second call reuses non-stream memory without sending stream=True first
        with redirect_stdout(io.StringIO()):
            with patch(
                "ainotepro.services.text.anthropic_text.requests.post",
                return_value=non_stream_ok,
            ) as post2:
                provider.generate_response("Prompt 2", dict(cfg))
        self.assertIs(post2.call_args.kwargs["json"]["stream"], False)

        # Malformed non-streaming responses must fail
        for bad_json in (
            {"type": "message", "stop_reason": "end_turn"},  # missing content
            {"type": "message", "content": [{"type": "text", "text": "ok"}]},  # missing stop_reason
            {"type": "message", "content": [], "stop_reason": "end_turn"},  # empty content
            {"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}},
        ):
            with self.subTest(bad_json=bad_json):
                p = AnthropicTextProvider(cfg["provider_key"])
                p._non_stream_keys.add(("https://anth.example/v1/messages", "claude-test", "anthropic_messages", False, False))
                with redirect_stdout(io.StringIO()):
                    with patch(
                        "ainotepro.services.text.anthropic_text.requests.post",
                        return_value=_FakeHTTPResponse(status_code=200, json_data=bad_json),
                    ):
                        with self.assertRaises(ProviderRequestError):
                            p.generate_response("Prompt", dict(cfg))

    def test_c04_anthropic_json_schema_fails_closed(self):
        cfg = {
            "provider_key": "custom_endpoint:22222222-2222-4222-8222-222222222222",
            "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
            "base_url": "https://anth.example",
            "api_key": "sk-ant-key",
            "model": "claude-test",
            "json_schema": {"type": "object"},
        }
        provider = AnthropicTextProvider(cfg["provider_key"])
        with patch("ainotepro.services.text.anthropic_text.requests.post") as post:
            with self.assertRaises(ProviderRequestError) as ctx:
                provider.generate_response("Prompt", dict(cfg))
            post.assert_not_called()
        self.assertEqual(ctx.exception.category, "schema-unsupported")

    def test_c04_anthropic_vision_image_block_and_no_reasoning(self):
        cfg = {
            "provider_key": "custom_endpoint:22222222-2222-4222-8222-222222222222",
            "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
            "base_url": "https://anth.example",
            "api_key": "sk-ant-ocr",
            "model": "claude-sonnet-4-5",
            "_debug_logging": False,
        }
        provider = AnthropicTextProvider(cfg["provider_key"])
        sse = [
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"OCR text"}}\n\n',
            b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\n\n',
            b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
        ]
        with redirect_stdout(io.StringIO()):
            with patch(
                "ainotepro.services.text.anthropic_text.requests.post",
                return_value=_FakeHTTPResponse(chunks=sse),
            ) as post:
                res = provider.generate_image_response("data:image/png;base64,QUJD", "Read text", dict(cfg))
        self.assertEqual(res.content, "OCR text")
        sent_body = post.call_args.kwargs["json"]
        content_blocks = sent_body["messages"][0]["content"]
        self.assertEqual(content_blocks[0]["type"], "image")
        self.assertEqual(
            content_blocks[0]["source"],
            {"type": "base64", "media_type": "image/png", "data": "QUJD"},
        )
        self.assertEqual(content_blocks[1], {"type": "text", "text": "Read text"})
        for forbidden in ("thinking", "beta", "reasoning", "reasoning_effort"):
            self.assertNotIn(forbidden, sent_body)

    def test_f02_remote_http_rejected_before_network_dispatch(self):
        for bad_url in ("http://example.com", "http://public-remote-host.example"):
            with self.subTest(bad_url=bad_url):
                oai_cfg = {
                    "provider_key": "custom_endpoint:11111111-1111-4111-8111-111111111111",
                    "api_format": OPENAI_COMPATIBLE_FORMAT,
                    "base_url": bad_url,
                    "api_key": "sk-secret",
                    "model": "gpt-test",
                }
                anth_cfg = {
                    "provider_key": "custom_endpoint:22222222-2222-4222-8222-222222222222",
                    "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
                    "base_url": bad_url,
                    "api_key": "sk-secret",
                    "model": "claude-test",
                }
                with patch("ainotepro.services.text.openai_text.requests.get") as oai_get, patch(
                    "ainotepro.services.text.openai_text.requests.post"
                ) as oai_post:
                    with self.assertRaises(ValueError):
                        OpenAITextProvider(oai_cfg["provider_key"]).list_models(oai_cfg)
                    with self.assertRaises(ValueError):
                        OpenAITextProvider(oai_cfg["provider_key"]).generate_response("hi", dict(oai_cfg))
                    oai_get.assert_not_called()
                    oai_post.assert_not_called()

                with patch("ainotepro.services.text.anthropic_text.requests.get") as anth_get, patch(
                    "ainotepro.services.text.anthropic_text.requests.post"
                ) as anth_post:
                    with self.assertRaises(ValueError):
                        AnthropicTextProvider(anth_cfg["provider_key"]).list_models(anth_cfg)
                    with self.assertRaises(ValueError):
                        AnthropicTextProvider(anth_cfg["provider_key"]).generate_response("hi", dict(anth_cfg))
                    anth_get.assert_not_called()
                    anth_post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
