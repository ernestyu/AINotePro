"""Focused regression coverage for Issue 4 audit fixes."""
import io
import ast
import json
import sys
import types
import tempfile
import threading
from pathlib import Path
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

try:
    import requests  # noqa: F401
except ImportError:
    requests = types.ModuleType("requests")
    requests.post = lambda *_args, **_kwargs: None
    requests.get = lambda *_args, **_kwargs: None
    sys.modules["requests"] = requests

from ainotepro.services.text._diagnostics import redacted_body, request_finished, StreamLog
from ainotepro.services.text._protocol import parse_sse, parse_ndjson
from ainotepro.config.manager import ConfigManager
from ainotepro.config import manager
from ainotepro.core.advanced_batch import parse_schema_batch_response, MAX_LINE_BYTES, MAX_RESPONSE_BYTES
from ainotepro.core.advanced_batch import BatchRequestGate, generate_batches
from ainotepro.core.advanced_text import AdvancedRequest, build_snapshot, validate_prompt
from ainotepro.services.text.ollama_text import OllamaTextProvider
from ainotepro.services.text.openai_text import OpenAITextProvider
from ainotepro.services.text._diagnostics import ProviderRequestError, request_failed
from ainotepro.services.base import TextResponse, clean_html_output, remove_think_tags


class DiagnosticRedactionTests(unittest.TestCase):
    @staticmethod
    def _text_log_values(output):
        import re
        values = []
        for line in output.splitlines():
            match = re.search(r' (reasoning|answer|error)=(".*")$', line)
            if match:
                values.append((match.group(1), json.loads(match.group(2))))
        return values

    def test_encoded_redaction_preserves_valid_json_escape_units(self):
        for chunks in (("\n", "z"), ("\nabc123",)):
            output = io.StringIO()
            with self.subTest(chunks=chunks), redirect_stdout(output):
                log = StreamLog("id", "nabc123")
                for chunk in chunks: log.feed("answer", chunk)
                log.close()
            values = self._text_log_values(output.getvalue())
            self.assertTrue(values)
            self.assertNotIn("nabc123", output.getvalue())
            if chunks == ("\n", "z"):
                self.assertEqual("".join(text for _, text in values), "\nz")
            else:
                self.assertIn("<redacted-api-key>", "".join(text for _, text in values))

    def test_text_log_fragments_round_trip_unicode_and_escapes(self):
        output = io.StringIO(); expected = 'line\nquote " slash \\ unicode é中'
        with redirect_stdout(output):
            log = StreamLog("id", [r"test\u00e9key", "short", "short-long"])
            for char in expected: log.feed("answer", char)
            log.close()
        self.assertEqual("".join(value for _, value in self._text_log_values(output.getvalue())), expected)
        self.assertNotIn(r"test\u00e9key", output.getvalue())

    def test_encoded_secret_and_pending_prefix_flush_have_valid_json(self):
        for secret, chunks in ((r"test\u00e9key", [("answer", "testékey")]),
                               ('key"part', [("reasoning", "key"), ("answer", '"part')]),
                               ("back\\slash", [("answer", "back\\"), ("error", "slash")])):
            output = io.StringIO()
            with self.subTest(secret=secret), redirect_stdout(output):
                log = StreamLog("id", secret)
                try:
                    for category, chunk in chunks: log.feed(category, chunk)
                    raise RuntimeError("synthetic disconnect")
                except RuntimeError:
                    log.close()
            entries = self._text_log_values(output.getvalue())
            self.assertTrue(entries)
            self.assertNotIn(secret, output.getvalue())
            self.assertIn("<redacted-api-key>", "".join(text for _, text in entries))

    def test_structured_error_redaction_is_independent_of_field_order(self):
        for error in ({"code": "internal_error", "message": "abcdef", "count": 3, "retry": False, "detail": None},
                      {"message": "abcdef", "code": "internal_error", "count": 3, "retry": False, "detail": None},
                      {"error": {"code": "internal_error", "message": "abcdef"}, "count": 3, "retry": False, "detail": None}):
            output = io.StringIO()
            with self.subTest(error=error), redirect_stdout(output):
                log = StreamLog("id", "sk-abcdef")
                log.feed("reasoning", "sk-")
                log.feed("error", json.dumps(error))
                log.close()
            entries = self._text_log_values(output.getvalue())
            self.assertNotIn("sk-", "".join(value for _, value in entries))
            serialized = "".join(value for category, value in entries if category == "error")
            logged = json.loads(serialized)
            self.assertEqual((logged["count"], logged["retry"], logged["detail"]), (3, False, None))
            inner = logged.get("error", logged)
            self.assertEqual(inner["code"], "internal_error")
            self.assertEqual(inner["message"], "<redacted-api-key>")

    def test_encoded_output_and_overlapping_credentials_are_redacted(self):
        for secrets, chunks in (([r"test\u00e9key"], ["testé", "key"]),
                                (["short", "short-long"], ["short", "-long"]),
                                (['key"part'], ["key", '"part'])):
            output = io.StringIO()
            with self.subTest(secrets=secrets), redirect_stdout(output):
                log = StreamLog("id", secrets)
                log.feed("reasoning", chunks[0]); log.feed("answer", chunks[1]); log.close()
            for secret in secrets:
                self.assertNotIn(secret, output.getvalue())
            self.assertIn("<redacted-api-key>", output.getvalue())

    def test_structured_error_is_emitted_once_across_category_boundary(self):
        output = io.StringIO()
        log = StreamLog("id", 'key"part')
        chunks = [b'data: {"choices":[{"delta":{"reasoning_content":"key"}}]}\n\n',
                  b'event: error\ndata: {"message":"\\"part", "count":7, "ok":false}\n\n']
        with redirect_stdout(output), self.assertRaises(ValueError):
            try: parse_sse(chunks, "id", log.feed)
            finally: log.close()
        self.assertNotIn('key\\"part', output.getvalue())
        self.assertEqual(output.getvalue().count("count"), 1)
        self.assertIn("false", output.getvalue())

    def test_error_response_body_read_failure_classifies_transport(self):
        class ReadTimeout(Exception): pass
        class ConnectionError(Exception): pass
        for error, expected in ((ReadTimeout(), "read-timeout"), (ConnectionError(), "network-error")):
            class Response:
                status_code = 400
                @property
                def content(self): raise error
            with redirect_stdout(io.StringIO()):
                result = request_failed("p", "m", "http://example.test", 1, ValueError(), False, Response(), request_id="id")
            self.assertEqual((result.category, result.http_status, result.request_id), (expected, 400, "id"))

    def test_invalid_debug_config_is_off_and_warns(self):
        from ainotepro.services.text._diagnostics import debug_enabled
        for raw in (None, {"text": {"debug_logging": "false"}}, {"text": {"debug_logging": 1}}):
            output = io.StringIO()
            with patch.object(ConfigManager, "_read_raw", return_value=raw), redirect_stdout(output):
                self.assertFalse(debug_enabled({}))
            self.assertIn("configuration read failed", output.getvalue())

    def test_external_usage_and_error_code_do_not_leak_secrets(self):
        out = io.StringIO()
        class ErrorResponse:
            status_code = 400
            def json(self): return {"error": {"code": "SECRET_API_KEY"}}
        with redirect_stdout(out):
            request_finished("provider", "model", "https://example.test", None, 1, 0, "", {"usage": {"completion_tokens": "SECRET_API_KEY"}}, False, config={"_request_id": "id"})
            request_failed("provider", "model", "https://example.test", 1, ValueError(), False, ErrorResponse(), request_id="id")
        self.assertNotIn("SECRET_API_KEY", out.getvalue())
        self.assertIn("output_tokens=N/A", out.getvalue())

    def test_untrusted_status_is_not_written_to_summary(self):
        response = type("Response", (), {"status_code": "SECRET_API_KEY"})()
        output = io.StringIO()
        with redirect_stdout(output):
            request_finished("provider", "model", "https://example.test", response, 1, 0, "", {}, False, config={"_request_id": "id"})
        self.assertNotIn("SECRET_API_KEY", output.getvalue())
        self.assertIn("status=unknown", output.getvalue())

    def test_wrapped_read_timeout_is_distinguished(self):
        from urllib3.exceptions import ReadTimeoutError
        class ConnectionError(Exception): pass
        error = ConnectionError(ReadTimeoutError(None, "/", "timed out"))
        with redirect_stdout(io.StringIO()):
            result = request_failed("provider", "model", "https://example.test", 1, error, False, inspect_response=False)
        self.assertEqual(result.category, "read-timeout")

    def test_connection_timeout_and_disconnect_are_distinct(self):
        class ConnectTimeout(Exception): pass
        class ConnectionError(Exception): pass
        with redirect_stdout(io.StringIO()):
            connect = request_failed("provider", "model", "https://example.test", 1, ConnectTimeout(), False, inspect_response=False)
            disconnect = request_failed("provider", "model", "https://example.test", 1, ConnectionError(), False, inspect_response=False)
        self.assertEqual(connect.category, "connect-timeout")
        self.assertEqual(disconnect.category, "network-error")

    def test_schema_prefix_and_outer_json_rules(self):
        prefix = '{"records":[{"note_id":"1","fields":{"Out":"ok"}},'
        for tail in ('{"note_id":"2","fields":{"Out":"abc\\u12',
                     '{"note_id":"2","fields":{"Out":"abc\\',
                     '{"note_id":"2","fields":{"Out":tru'):
            self.assertEqual(parse_schema_batch_response(prefix + tail, [1, 2], ["Out"], output_limit=True), {1: {"Out": "ok"}})
        self.assertEqual(parse_schema_batch_response(prefix + '{"note_id":"2","fields":{"Out":"abc\\u12q', [1, 2], ["Out"], output_limit=True), {})
        self.assertEqual(parse_schema_batch_response('{"rec\\u006frds":[{"note_id":"1","fields":{"Out":"ok"}}]}', [1], ["Out"]), {1: {"Out": "ok"}})
        self.assertEqual(parse_schema_batch_response('\u00a0{"records":[]}', [1], ["Out"]), {})
        self.assertEqual(parse_schema_batch_response('{"records":[]}\u00a0', [1], ["Out"]), {})
        self.assertEqual(parse_schema_batch_response('{"records":[' + '9' * 5000 + ']}', [1], ["Out"]), {})

    def test_string_wrappers_reject_abnormal_finish(self):
        for provider in (OpenAITextProvider(), OllamaTextProvider()):
            with self.subTest(provider=type(provider).__name__), patch.object(provider, "generate_response", return_value=TextResponse("unsafe", True, "other", None, "id")):
                with self.assertRaises(ProviderRequestError):
                    provider.generate("prompt", {})

    def test_string_wrappers_reject_incomplete_image_responses(self):
        for provider in (OpenAITextProvider(), OllamaTextProvider()):
            with self.subTest(provider=type(provider).__name__), patch.object(provider, "generate_image_response", return_value=TextResponse("partial", False, "unknown")):
                with self.assertRaises(ProviderRequestError):
                    provider.generate_with_image("data:image/png;base64,AAAA", "prompt", {})

    def test_known_tool_call_finish_is_not_a_successful_answer(self):
        for reason in ("tool_calls", "function_call", "content_filter"):
            wire = ('data: ' + json.dumps({"choices": [{"delta": {"content": "partial"}, "finish_reason": reason}]}) + '\n\ndata: [DONE]\n\n').encode()
            with self.subTest(reason=reason):
                result = parse_sse([wire])
                self.assertEqual((result.finish, result.finish_reason), ("other", reason))
                with patch.object(OpenAITextProvider, "generate_response", return_value=result):
                    with self.assertRaises(ProviderRequestError):
                        OpenAITextProvider().generate("prompt", {})

    def test_schema_identity_preserves_routing_without_storing_credentials(self):
        identity = ConfigManager._schema_endpoint_identity
        a = identity("openai", {"chat_endpoint": "https://user:pw@example.com/chat?deployment=A&api_key=secret"})
        b = identity("openai", {"chat_endpoint": "https://example.com/chat?deployment=B&api_key=secret"})
        same = identity("openai", {"chat_endpoint": "https://example.com/chat?deployment=A&api_key=other"})
        self.assertNotEqual(a, b)
        self.assertEqual(a, same)
        self.assertNotEqual(identity("openai", {"chat_endpoint": "https://example.com/chat"}), identity("openai", {"chat_endpoint": "https://example.com/chat/"}))
        self.assertNotEqual(identity("openai", {"chat_endpoint": "https://example.com/chat?flag"}), identity("openai", {"chat_endpoint": "https://example.com/chat?flag="}))
        self.assertNotEqual(identity("openai", {"chat_endpoint": "https://example.com/chat?route=%2F"}), identity("openai", {"chat_endpoint": "https://example.com/chat?route=/"}))
        self.assertNotEqual(identity("openai", {"chat_endpoint": "http://[2001:db8::1]:80/chat"}), identity("openai", {"chat_endpoint": "http://[2001:db8::1:80]/chat"}))
        self.assertNotEqual(identity("ollama", {"base_url": "http://example.test/a", "chat_endpoint": "http://stale"}), identity("ollama", {"base_url": "http://example.test/b", "chat_endpoint": "http://stale"}))
        self.assertNotEqual(identity("ollama", {"base_url": "http://example.test/v1"}), identity("ollama", {"base_url": "http://example.test"}))
        self.assertNotIn("secret", a)
    def test_request_body_redacts_json_escaped_credential_without_mutation(self):
        secret = 'key"\\part'
        body = {"messages": [{"content": "before " + secret + " after"}]}
        output = redacted_body(body, {"api_key": secret})
        self.assertNotIn(secret, output)
        self.assertNotIn('key\\"\\\\part', output)
        self.assertEqual(body["messages"][0]["content"], "before " + secret + " after")

    def test_request_body_redacts_preescaped_unicode_credential(self):
        secret = "clé"
        body = {"content": "before cl\\u00e9 after"}
        output = redacted_body(body, {"api_key": secret})
        self.assertIn("<redacted-api-key>", output)
        self.assertNotIn("cl\\\\u00e9", output)
        self.assertEqual(body["content"], "before cl\\u00e9 after")

    def test_response_redacts_credential_crossing_reasoning_answer(self):
        class Response:
            status_code = 200
            def raise_for_status(self): pass
            def close(self): pass
            def iter_content(self, chunk_size):
                yield b'data: {"choices":[{"delta":{"reasoning_content":"visible se"}}]}\n\n'
                yield b'data: {"choices":[{"delta":{"content":"cret answer"},"finish_reason":"stop"}]}\n\n'
                yield b'data: [DONE]\n\n'
        out = io.StringIO()
        cfg = {"chat_endpoint": "https://example.test/chat", "api_key": "secret"}
        with redirect_stdout(out), patch("ainotepro.services.text._diagnostics.debug_enabled", return_value=True), patch("ainotepro.services.text.openai_text.requests.post", return_value=Response()):
            result = OpenAITextProvider().generate_response("hello", cfg)
        self.assertNotIn("secret", out.getvalue())
        self.assertIn("visible", out.getvalue())
        self.assertIn("answer", out.getvalue())
        self.assertIn("<redacted-api-key>", out.getvalue())
        self.assertEqual((result.reasoning, result.content), ("visible se", "cret answer"))
        self.assertIn("id=" + result.request_id, out.getvalue())

    def test_stream_redacts_across_categories_and_flushes_on_failure(self):
        out = io.StringIO()
        log = StreamLog("request", "secret")
        with redirect_stdout(out):
            log.feed("reasoning", "se")
            log.feed("answer", "cret!")
            log.feed("answer", "se")
            log.close()
        self.assertIn("<redacted-api-key>", out.getvalue())
        self.assertNotIn("secret", out.getvalue())
        self.assertIn('answer="!"', out.getvalue())

    def test_concurrent_streams_redact_independently(self):
        barrier = threading.Barrier(2); output = io.StringIO()
        def produce(request_id):
            log = StreamLog(request_id, "secret")
            log.feed("reasoning", request_id + " se")
            barrier.wait()
            log.feed("answer", "cret end")
            log.close()
        with redirect_stdout(output):
            workers = [threading.Thread(target=produce, args=(name,)) for name in ("one", "two")]
            for worker in workers: worker.start()
            for worker in workers: worker.join(timeout=2)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertNotIn("secret", output.getvalue())
        self.assertEqual(output.getvalue().count("<redacted-api-key>"), 2)
        for line in output.getvalue().splitlines():
            self.assertTrue("id=one " in line or "id=two " in line)

    def test_sse_error_decodes_before_cross_category_redaction(self):
        out = io.StringIO()
        log = StreamLog("id", 'key"part')
        chunks = [b'data: {"choices":[{"delta":{"reasoning_content":"key"}}]}\n\n',
                  b'event: error\ndata: {"message":"\\\"part"}\n\n']
        with redirect_stdout(out), self.assertRaises(ValueError):
            try:
                parse_sse(chunks, "id", log.feed)
            finally:
                log.close()
        self.assertIn("<redacted-api-key>", out.getvalue())
        self.assertNotIn('key\\"part', out.getvalue())

    def test_structured_stream_error_preserves_full_json_and_redacts(self):
        from ainotepro.services.text._protocol import _log_error
        value = {"error": {"message": "secret", "attempt": 7, "retry": False, "detail": None}}
        fragments = []
        _log_error(value, lambda category, text: fragments.append((category, text)))
        self.assertEqual(json.loads(fragments[-1][1]), value)
        output = io.StringIO()
        with redirect_stdout(output):
            log = StreamLog("id", "secret")
            _log_error(value, log.feed)
            log.close()
        self.assertNotIn("secret", output.getvalue())
        self.assertIn("<redacted-api-key>", output.getvalue())
        self.assertIn('attempt', output.getvalue())

    def test_sse_stream_forwards_fragment_and_stops_at_done(self):
        fragments = []
        def chunks():
            yield b'data: {"choices":[{"delta":{"reasoning_content":"r"}}]}\n\n'
            yield b'data: {"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}\n\n'
            yield b'data: [DONE]\n\n'
            raise AssertionError("must not read after terminal event")
        result = parse_sse(chunks(), "id", lambda category, text: fragments.append((category, text)))
        self.assertEqual(fragments, [("reasoning", "r"), ("answer", "a")])
        self.assertEqual((result.content, result.finish), ("a", "normal"))

    def test_sse_error_event_and_utf8_split(self):
        value = 'data: {"choices":[{"delta":{"content":"你好"}}]}\r\n\r\ndata: [DONE]\r\n\r\n'.encode()
        result = parse_sse([value[i:i + 1] for i in range(len(value))])
        self.assertEqual(result.content, "你好")
        self.assertTrue(result.protocol_complete)
        errors = []
        with self.assertRaises(ValueError):
            parse_sse([b'event: error\ndata: rejected\n\n'], on_fragment=lambda kind, text: errors.append((kind, text)))
        self.assertEqual(errors, [("error", "rejected")])

    def test_sse_multiline_data_comments_and_missing_finish(self):
        wire = (b': keepalive\r\n\r\n'
                b'data: {"choices":\r\n'
                b'data: [{"delta":{"content":"ok"}}]}\r\n\r\n'
                b'data: [DONE]\r\n\r\n')
        result = parse_sse([wire[i:i + 3] for i in range(0, len(wire), 3)])
        self.assertTrue(result.protocol_complete)
        self.assertEqual((result.content, result.finish, result.finish_reason), ("ok", "unknown", None))

    def test_incomplete_schema_never_recovers_for_unknown_finish(self):
        response = '{"records":[{"note_id":"1","fields":{"Out":"ok"}},'
        self.assertEqual(parse_schema_batch_response(response, [1, 2], ["Out"], output_limit=False), {})
        self.assertEqual(parse_schema_batch_response(response, [1, 2], ["Out"], output_limit=True), {1: {"Out": "ok"}})

    def test_ndjson_utf8_terminal_usage_and_missing_end(self):
        wire = ('{"message":{"thinking":"想","content":"你"},"done":false}\n'
                '{"message":{"content":"好"},"done":true,"done_reason":"length",'
                '"prompt_eval_count":3,"eval_count":4}\n').encode()
        fragments = []
        result = parse_ndjson([wire[i:i + 1] for i in range(len(wire))], "id", lambda kind, value: fragments.append((kind, value)))
        self.assertEqual((result.content, result.reasoning, result.finish), ("你好", "想", "output_limit"))
        self.assertEqual(result.finish_reason, "length")
        self.assertEqual(result.usage, {"prompt_eval_count": 3, "eval_count": 4})
        self.assertEqual(fragments, [("reasoning", "想"), ("answer", "你"), ("answer", "好")])
        self.assertFalse(parse_ndjson([b'{"message":{"content":"partial"},"done":false}\n']).protocol_complete)
        with self.assertRaises(ValueError):
            parse_ndjson([b'{"error":"failure"}\n'])
        with self.assertRaises(ValueError):
            parse_ndjson([b'{"error":{}}\n'])
        with self.assertRaises(ValueError):
            parse_sse([b'data: {"error":{}}\n\n'])

    def test_unknown_finish_reason_is_preserved_and_redacted_in_summary(self):
        result = parse_sse([b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"vendor-secret"}]}\n\ndata: [DONE]\n\n'])
        self.assertEqual((result.finish, result.finish_reason), ("unknown", "vendor-secret"))
        output = io.StringIO()
        with redirect_stdout(output):
            request_finished("provider", "model", "https://example.test", None, 1, 0, "ok", {}, False, config={"_request_id": "id", "_log_secrets": ("secret",)}, finish=result.finish, finish_reason=result.finish_reason)
        self.assertNotIn("secret", output.getvalue())
        self.assertIn("vendor-<redacted-api-key>", output.getvalue())

    def test_sse_null_finish_does_not_erase_reported_reason(self):
        wire = (b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"length"}]}\n\n'
                b'data: {"choices":[{"delta":{},"finish_reason":null}]}\n\n'
                b'data: [DONE]\n\n')
        result = parse_sse([wire])
        self.assertEqual((result.finish, result.finish_reason), ("output_limit", "length"))

    def test_invalid_stream_fragments_discard_partial_answer(self):
        sse = (b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
               b'data: {"choices":[{"delta":{"content":["bad"]},"finish_reason":"stop"}]}\n\n'
               b'data: [DONE]\n\n')
        ndjson = (b'{"message":{"content":"partial"},"done":false}\n'
                  b'{"message":{"content":42},"done":true}\n')
        with self.assertRaises(ValueError): parse_sse([sse])
        with self.assertRaises(ValueError): parse_ndjson([ndjson])

    def test_debug_is_reloaded_between_actual_http_requests(self):
        class Response:
            status_code = 200
            def raise_for_status(self): pass
            def close(self): pass
            def iter_content(self, chunk_size):
                yield b'data: {"choices":[{"delta":{"content":"private-answer"},"finish_reason":"stop"}]}\n\n'
                yield b'data: [DONE]\n\n'
        config = {"chat_endpoint": "https://example.test/chat", "model": "model", "debug_logging": True}
        output = io.StringIO()
        with patch.object(ConfigManager, "_read_raw", side_effect=[{"text": {"debug_logging": True}}, {"text": {"debug_logging": False}}]), \
             patch("ainotepro.services.text.openai_text.requests.post", side_effect=[Response(), Response()]), redirect_stdout(output):
            provider = OpenAITextProvider()
            provider.generate_response("first-private-prompt", config)
            provider.generate_response("second-private-prompt", config)
        log = output.getvalue()
        self.assertIn("first-private-prompt", log)
        self.assertIn("private-answer", log)
        self.assertNotIn("second-private-prompt", log)
        self.assertEqual(log.count("private-answer"), 1)


class SchemaBatchParsingTests(unittest.TestCase):
    def parse(self, text, limit=False, fields=("Out",)):
        return parse_schema_batch_response(text, [1, 2], fields, output_limit=limit)

    def test_explicit_truncation_and_illegal_record_prefix(self):
        prefix = '{ "records" : [ {"note_id":"1","fields":{"Out":"ok"}}'
        self.assertEqual(self.parse(prefix, True), {1: {"Out": "ok"}})
        self.assertEqual(self.parse(prefix, False), {})
        self.assertEqual(self.parse(prefix + ',{@BAD', True), {})

    def test_resource_limits_and_malformed_nested_prefix_fail_closed(self):
        prefix = '{"records":[{"note_id":"1","fields":{"Out":"ok"}},'
        self.assertEqual(self.parse(prefix + '{"note_id":"2","fields":{"Out":' + '[' * 1200, True), {})
        self.assertEqual(self.parse(prefix + '{"note_id":"2","fields":{"Out":"bad\\u12q', True), {})
        self.assertEqual(self.parse(prefix + '{"note_id":"2","fields":{"Out":"\\ud800"}}]}'), {1: {"Out": "ok"}})
        self.assertEqual(self.parse(prefix + '{"note_id":"2","fields":{"Out":' + '9' * 5000 + '}}]}'), {})

    def test_partial_literals_numbers_and_nested_structures_are_strict(self):
        prefix = '{"records":[{"note_id":"1","fields":{"Out":"ok"}},'
        for value in ("tru", "nul", "-", "1.", "1e+", '[{"x":false},'):
            with self.subTest(value=value):
                self.assertEqual(self.parse(prefix + '{"note_id":"2","fields":{"Out":' + value, True), {1: {"Out": "ok"}})
        for value in ("trux", "01", "1e+x", '[{"x":false},]'):
            with self.subTest(value=value):
                self.assertEqual(self.parse(prefix + '{"note_id":"2","fields":{"Out":' + value, True), {})

    def test_record_errors_are_independent_and_duplicate_identity_is_untrusted(self):
        text = '{"records":[{"note_id":"1","fields":{"Out":"ok"}},' \
               '{"note_id":"1","note_id":"2","fields":{"Out":"bad"}},' \
               '{"note_id":"2","fields":{"Out":NaN}}]}'
        self.assertEqual(self.parse(text), {1: {"Out": "ok"}})

    def test_root_duplicate_rejects_document_but_late_record_duplicate_is_local(self):
        records = [f'{{"note_id":"{i}","fields":{{"Out":"ok"}}}}' for i in range(1, 20)]
        records.append('{"note_id":"20","fields":{"Out":"a","Out":"b"}}')
        document = '{"records":[' + ','.join(records) + ']}'
        accepted = parse_schema_batch_response(document, list(range(1, 21)), ["Out"])
        self.assertEqual(set(accepted), set(range(1, 20)))
        duplicate_root = document[:-1] + ',"records":[]}'
        self.assertEqual(parse_schema_batch_response(duplicate_root, list(range(1, 21)), ["Out"]), {})

    def test_oversized_record_keeps_duplicate_identity_and_later_record(self):
        large = 'x' * MAX_LINE_BYTES
        text = '{"records":[{"note_id":"1","fields":{"Out":"' + large + '"}},' \
               '{"note_id":"2","fields":{"Out":"ok"}}]}'
        self.assertEqual(self.parse(text), {2: {"Out": "ok"}})

    def test_size_limits_use_utf8_bytes_and_reject_oversized_document(self):
        value = "你" * (MAX_LINE_BYTES // 3 + 1)
        text = '{"records":[{"note_id":"1","fields":{"Out":"' + value + '"}},' \
               '{"note_id":"2","fields":{"Out":"ok"}}]}'
        self.assertEqual(self.parse(text), {2: {"Out": "ok"}})
        prefix = '{"records":[{"note_id":"1","fields":{"Out":"ok"}}'
        self.assertEqual(self.parse(prefix + ' ' * MAX_RESPONSE_BYTES, True), {})

    def test_field_named_like_old_duplicate_marker_is_valid(self):
        text = '{"records":[{"note_id":"1","fields":{"__ainotepro_duplicate__x":"ok"}}]}'
        self.assertEqual(self.parse(text, fields=("__ainotepro_duplicate__x",)),
                         {1: {"__ainotepro_duplicate__x": "ok"}})


class CompatibilityTests(unittest.TestCase):
    def test_batch_diagnostics_failures_preserve_results_and_request_counts(self):
        parsed = validate_prompt("{Text} {OUT:Out} Translate.", ["Text"], ["Out"], ["Text", "Out"])
        batch = [AdvancedRequest(build_snapshot(i, 9, ["Text", "Out"], {"Text": "input", "Out": ""}, ["Text"], ["Out"]), "") for i in range(1, 5)]
        gate = BatchRequestGate()
        class Provider:
            calls = 0
            def generate_response(self, _prompt, config):
                self.assert_registered = gate.try_start(config["_request_register"])
                self.calls += 1
                ids = config["json_schema"]["properties"]["records"]["items"]["properties"]["note_id"]["enum"]
                selected = ids[:1] if self.calls == 1 else ids
                content = json.dumps({"records": [{"note_id": i, "fields": {"Out": "ok"}} for i in selected]})
                return TextResponse(content, True, "normal", request_id=f"request-{self.calls}")
        provider = Provider()
        with patch("builtins.print", side_effect=OSError("terminal unavailable")):
            result = generate_batches(batch, parsed, 2, provider, {"json_schema_enabled": True}, gate)
        self.assertEqual((result.accepted_count, result.request_count, result.retry_count), (4, 3, 1))
        self.assertEqual(provider.calls, 3)
        self.assertTrue(provider.assert_registered)

    class Response:
        def __init__(self, status, data): self.status_code, self.data = status, data
        def raise_for_status(self):
            if self.status_code >= 400: raise RuntimeError("rejected")
        def json(self): return self.data
        def close(self): pass

    def test_ollama_native_and_visual_stream_use_their_protocols(self):
        class StreamResponse(self.Response):
            def iter_content(self, chunk_size):
                yield from (self.data[i:i + 2] for i in range(0, len(self.data), 2))
        native = StreamResponse(200, b'{"message":{"content":"native","thinking":"reason"},"done":true,"done_reason":"stop"}\n')
        visual = StreamResponse(200, b'data: {"choices":[{"delta":{"content":"visual"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        with patch("ainotepro.services.text.ollama_text.requests.post", side_effect=[native, visual]) as post:
            provider = OllamaTextProvider()
            first = provider.generate_image_response("data:image/png;base64,AAAA", "look", {"base_url": "http://test"})
            second = provider.generate_image_response("https://example.test/image", "look", {"base_url": "http://test"})
        self.assertEqual((first.content, first.reasoning, second.content), ("native", "reason", "visual"))
        self.assertTrue(post.call_args_list[0].args[0].endswith("/api/chat"))
        self.assertTrue(post.call_args_list[1].args[0].endswith("/v1/chat/completions"))

    def test_schema_is_sent_on_both_ollama_visual_routes_without_downgrade(self):
        schema = {"type": "object", "properties": {"content": {"type": "string"}}, "required": ["content"], "additionalProperties": False}
        rejection = self.Response(400, {"error": {"code": "schema_unsupported"}})
        for image, expected_key in (("data:image/png;base64,AAAA", "format"), ("https://example.test/image", "response_format")):
            with self.subTest(image=image), patch("ainotepro.services.text.ollama_text.requests.post", return_value=rejection) as post:
                with self.assertRaises(ProviderRequestError) as caught:
                    OllamaTextProvider().generate_image_response(image, "prompt", {"base_url": "http://test", "json_schema": schema})
                self.assertEqual(caught.exception.category, "schema-unsupported")
                self.assertEqual(post.call_count, 1)
                body = post.call_args.kwargs["json"]
                self.assertTrue(body["stream"])
                if expected_key == "format": self.assertEqual(body[expected_key], schema)
                else: self.assertEqual(body[expected_key]["json_schema"]["schema"], schema)

    def test_ollama_visual_nonstream_reasoning_and_usage(self):
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        accepted = self.Response(200, {"choices": [{"message": {"content": "answer", "reasoning_content": "reason"}, "finish_reason": "stop"}], "usage": {"completion_tokens": 7}})
        with patch("ainotepro.services.text.ollama_text.requests.post", side_effect=[rejected, accepted]):
            result = OllamaTextProvider().generate_image_response("https://example.test/image.png", "describe", {"base_url": "http://test"})
        self.assertEqual((result.content, result.reasoning, result.finish), ("answer", "reason", "normal"))
        self.assertEqual(result.usage, {"completion_tokens": 7})

    def test_nonstream_completion_has_no_stream_first_event(self):
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        accepted = self.Response(200, {"message": {"content": "ok"}, "done": True})
        output = io.StringIO()
        with patch("ainotepro.services.text._diagnostics.debug_enabled", return_value=True), patch("ainotepro.services.text.ollama_text.requests.post", side_effect=[rejected, accepted]), redirect_stdout(output):
            result = OllamaTextProvider().generate_response("hello", {"base_url": "http://test"})
        lines = [line for line in output.getvalue().splitlines() if "id=" + result.request_id in line]
        self.assertTrue(any("first_event_ms=N/A" in line for line in lines))
        self.assertTrue(any("reasoning=unavailable" in line for line in lines))
        self.assertTrue(any('answer="ok"' in line for line in lines))
        self.assertTrue(any("input_tokens=N/A output_tokens=N/A" in line for line in lines))

    def test_malformed_nonstream_responses_fail(self):
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        for provider, method, config in ((OllamaTextProvider(), "generate_response", {"base_url": "http://test"}),
                                         (OpenAITextProvider(), "generate_response", {"chat_endpoint": "https://example.test/chat"})):
            module = "ollama_text" if isinstance(provider, OllamaTextProvider) else "openai_text"
            with self.subTest(module=module), patch(f"ainotepro.services.text.{module}.requests.post", side_effect=[rejected, self.Response(200, {})]):
                with self.assertRaises(ProviderRequestError):
                    getattr(provider, method)("hello", config)

    def test_nonstream_openai_shapes_reject_nonstring_content(self):
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        malformed = self.Response(200, {"choices": [{"message": {"content": ["not", "text"]}, "finish_reason": "stop"}]})
        for provider, module, args in ((OpenAITextProvider(), "openai_text", ("prompt", {"chat_endpoint": "https://example.test/chat"})),
                                       (OllamaTextProvider(), "ollama_text", ("https://example.test/image", "prompt", {"base_url": "http://test"}))):
            with self.subTest(module=module), patch(f"ainotepro.services.text.{module}.requests.post", side_effect=[rejected, malformed]):
                with self.assertRaises(ProviderRequestError):
                    if module == "openai_text": provider.generate_response(*args)
                    else: provider.generate_image_response(*args)

    def test_ollama_explicit_stream_rejection_retries_once_nonstream(self):
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        accepted = self.Response(200, {"message": {"content": "ok"}, "done": True})
        with patch("ainotepro.services.text.ollama_text.requests.post", side_effect=[rejected, accepted]) as post:
            result = OllamaTextProvider().generate_response("hello", {"base_url": "http://test"})
        self.assertEqual(result.content, "ok")
        self.assertEqual([call.kwargs["timeout"] for call in post.call_args_list], [(15, 300), (15, 900)])
        self.assertEqual([call.kwargs["json"]["stream"] for call in post.call_args_list], [True, False])

    def test_fallback_log_links_two_real_request_ids(self):
        import re
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        accepted = self.Response(200, {"message": {"content": "ok"}, "done": True})
        output = io.StringIO()
        with patch("ainotepro.services.text.ollama_text.requests.post", side_effect=[rejected, accepted]), redirect_stdout(output):
            OllamaTextProvider().generate_response("hello", {"base_url": "http://test"})
        ids = re.findall(r"LLM request start id=([0-9a-f]+)", output.getvalue())
        self.assertEqual(len(ids), 2)
        self.assertNotEqual(ids[0], ids[1])
        self.assertIn(f"fallback id={ids[1]} previous_id={ids[0]} started=yes", output.getvalue())

    def test_compatibility_attempts_have_distinct_correlated_ids(self):
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        accepted = self.Response(200, {"message": {"content": "ok"}, "done": True})
        output = io.StringIO()
        with patch("ainotepro.services.text._diagnostics.debug_enabled", return_value=True), patch("ainotepro.services.text.ollama_text.requests.post", side_effect=[rejected, accepted]), redirect_stdout(output):
            result = OllamaTextProvider().generate_response("hello", {"base_url": "http://test"})
        lines = output.getvalue().splitlines()
        starts = [line for line in lines if "LLM request start id=" in line]
        ids = [line.split("id=", 1)[1].split()[0] for line in starts]
        self.assertEqual(len(ids), 2)
        self.assertNotEqual(ids[0], ids[1])
        self.assertEqual(result.request_id, ids[1])
        for line in lines:
            if "LLM " in line:
                self.assertTrue(any("id=" + request_id in line for request_id in ids), line)

    def test_cancel_between_rejection_and_fallback_stops_second_post(self):
        gate = BatchRequestGate()
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        def reject(*args, **kwargs):
            gate.set()
            return rejected
        with patch("ainotepro.services.text.ollama_text.requests.post", side_effect=reject) as post:
            with self.assertRaises(ProviderRequestError) as caught:
                OllamaTextProvider().generate_response("hello", {"base_url": "http://test", "_request_gate": gate})
        self.assertEqual(caught.exception.category, "cancelled")
        self.assertEqual(post.call_count, 1)

    def test_disconnect_never_reads_error_body_or_retries(self):
        class Disconnect(self.Response):
            def iter_content(self, chunk_size):
                yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
                raise ConnectionError("disconnected")
            def json(self): raise AssertionError("must not consume stream as error JSON")
        with patch("ainotepro.services.text.openai_text.requests.post", return_value=Disconnect(200, {})) as post:
            with self.assertRaises(ProviderRequestError):
                OpenAITextProvider().generate_response("hello", {"chat_endpoint": "https://example.test/chat"})
        self.assertEqual(post.call_count, 1)

    def test_stream_error_codes_are_classified_without_compatibility_retry(self):
        for provider, module, config, native in (
            (OpenAITextProvider(), "openai_text", {"chat_endpoint": "https://example.test/chat"}, False),
            (OllamaTextProvider(), "ollama_text", {"base_url": "http://test"}, True),
        ):
            for code, expected in (("schema_unsupported", "schema-unsupported"),
                                   ("context_length_exceeded", "request-limit"),
                                   ("model_not_found", "invalid-model-or-endpoint"),
                                   ("stream_unsupported", "protocol-error")):
                class StreamResponse(self.Response):
                    def iter_content(self, chunk_size):
                        payload = json.dumps({"error": {"code": code, "message": "private"}})
                        yield ((payload + "\n") if native else ("data: " + payload + "\n\n")).encode()
                with self.subTest(module=module, code=code), patch(f"ainotepro.services.text.{module}.requests.post", return_value=StreamResponse(200, {})) as post:
                    with self.assertRaises(ProviderRequestError) as caught:
                        provider.generate_response("prompt", dict(config))
                    self.assertEqual(caught.exception.category, expected)
                    self.assertNotIn("private", str(caught.exception))
                    self.assertEqual(post.call_count, 1)

    def test_error_response_read_failure_keeps_status_and_request_id(self):
        class BrokenResponse(self.Response):
            def json(self): raise ConnectionError("sensitive response text")
        with patch("ainotepro.services.text.openai_text.requests.post", return_value=BrokenResponse(401, {})) as post:
            with self.assertRaises(ProviderRequestError) as caught:
                OpenAITextProvider().generate_response("prompt", {"chat_endpoint": "https://example.test/chat"})
        self.assertEqual(caught.exception.category, "auth")
        self.assertEqual(caught.exception.http_status, 401)
        self.assertTrue(caught.exception.request_id)
        self.assertNotIn("sensitive", str(caught.exception))
        self.assertEqual(post.call_count, 1)

    def test_error_response_body_is_read_once_even_when_read_raises(self):
        class BrokenResponse(self.Response):
            reads = 0
            @property
            def content(self):
                self.reads += 1
                raise ConnectionError("sensitive response text")
            def json(self): raise AssertionError("must not reread response")
        response = BrokenResponse(401, {})
        with patch("ainotepro.services.text._diagnostics.debug_enabled", return_value=True), \
             patch("ainotepro.services.text.openai_text.requests.post", return_value=response):
            with self.assertRaises(ProviderRequestError) as caught:
                OpenAITextProvider().generate_response("prompt", {"chat_endpoint": "https://example.test/chat"})
        self.assertEqual(response.reads, 1)
        self.assertEqual(caught.exception.category, "auth")
        self.assertTrue(caught.exception.request_id)

    def test_ollama_openai_vision_stream_error_is_classified(self):
        class StreamResponse(self.Response):
            def iter_content(self, chunk_size):
                yield b'data: {"error":{"code":"schema_unsupported","message":"private"}}\n\n'
        with patch("ainotepro.services.text.ollama_text.requests.post", return_value=StreamResponse(200, {})) as post:
            with self.assertRaises(ProviderRequestError) as caught:
                OllamaTextProvider().generate_image_response("https://image.test/image.png", "prompt", {"base_url": "http://test"})
        self.assertEqual(caught.exception.category, "schema-unsupported")
        self.assertEqual(post.call_count, 1)

    def test_disconnect_flushes_redacted_stream_before_failure_summary(self):
        class Disconnect(self.Response):
            def iter_content(self, chunk_size):
                yield b'data: {"choices":[{"delta":{"reasoning_content":"se"}}]}\n\n'
                yield b'data: {"choices":[{"delta":{"content":"cret se"}}]}\n\n'
                raise ConnectionError("disconnected")
            def json(self): raise AssertionError("must not reread stream")
        output = io.StringIO(); config = {"chat_endpoint": "https://example.test/chat", "api_key": "secret"}
        with patch("ainotepro.services.text._diagnostics.debug_enabled", return_value=True), \
             patch("ainotepro.services.text.openai_text.requests.post", return_value=Disconnect(200, {})), redirect_stdout(output):
            with self.assertRaises(ProviderRequestError) as caught:
                OpenAITextProvider().generate_response("hello", config)
        log = output.getvalue()
        self.assertNotIn("secret", log)
        self.assertIn("<redacted-api-key>", log)
        self.assertIn('answer="se"', log)
        self.assertLess(log.index('answer="se"'), log.index("LLM request failed"))
        self.assertEqual(caught.exception.request_id, config["_request_id"])

    def test_timeouts_never_trigger_stream_fallback(self):
        class ConnectTimeout(Exception): pass
        class ReadTimeout(Exception): pass
        class StreamResponse(self.Response):
            def iter_content(self, chunk_size):
                yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
                raise ReadTimeout("read timeout")
        for side_effect, expected in ((ConnectTimeout("connect timeout"), "connect-timeout"),
                                      (None, "read-timeout")):
            with self.subTest(expected=expected):
                kwargs = {"side_effect": side_effect} if side_effect else {"return_value": StreamResponse(200, {})}
                with patch("ainotepro.services.text.openai_text.requests.post", **kwargs) as post:
                    with self.assertRaises(ProviderRequestError) as caught:
                        OpenAITextProvider().generate_response("hello", {"chat_endpoint": "https://example.test/chat"})
                self.assertEqual(caught.exception.category, expected)
                self.assertEqual(post.call_count, 1)

    def test_sustained_stream_has_no_client_total_time_limit(self):
        clock = [0.0]
        class StreamResponse(self.Response):
            def iter_content(self, chunk_size):
                for _ in range(6):
                    clock[0] += 60
                    yield b': keepalive\n\n'
                yield b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        output = io.StringIO()
        with patch("ainotepro.services.text._diagnostics.time.perf_counter", side_effect=lambda: clock[0]), \
             patch("ainotepro.services.text.openai_text.requests.post", return_value=StreamResponse(200, {})) as post, redirect_stdout(output):
            result = OpenAITextProvider().generate_response("hello", {"chat_endpoint": "https://example.test/chat"})
        self.assertEqual(result.content, "ok")
        self.assertEqual(post.call_args.kwargs["timeout"], (15, 300))
        self.assertIn("total_ms=360000.0", output.getvalue())
        self.assertEqual(post.call_count, 1)

    def test_model_discovery_keeps_its_short_timeout(self):
        cases = ((OpenAITextProvider(), "openai_text", {"chat_endpoint": "https://example.test/v1/chat/completions"}, {"data": []}, 12),
                 (OllamaTextProvider(), "ollama_text", {"base_url": "http://test"}, {"models": []}, 30))
        for provider, module, config, body, timeout in cases:
            with self.subTest(module=module), patch(f"ainotepro.services.text.{module}.requests.get", return_value=self.Response(200, body)) as get:
                self.assertEqual(provider.list_models(config), [])
                self.assertEqual(get.call_args.kwargs["timeout"], timeout)

    def test_generic_bad_request_never_retries(self):
        rejected = self.Response(400, {"error": {"code": "invalid_request"}})
        with patch("ainotepro.services.text.ollama_text.requests.post", return_value=rejected) as post:
            with self.assertRaises(ProviderRequestError):
                OllamaTextProvider().generate_response("hello", {"base_url": "http://test"})
        self.assertEqual(post.call_count, 1)

    def test_real_provider_batch_retry_rebuilds_prompt_and_schema_for_pending_ids(self):
        class StreamResponse(self.Response):
            def iter_content(self, chunk_size):
                payload = json.dumps({"choices": [{"delta": {"content": self.data}, "finish_reason": "stop"}]})
                yield ("data: " + payload + "\n\ndata: [DONE]\n\n").encode()
        first = StreamResponse(200, '{"records":[{"note_id":"1","fields":{"Out":"first"}}]}')
        second = StreamResponse(200, '{"records":[{"note_id":"2","fields":{"Out":"second"}}]}')
        parsed = validate_prompt("{Text} {OUT:Out} Translate.", ["Text"], ["Out"], ["Text", "Out"])
        requests = [AdvancedRequest(build_snapshot(i, 9, ["Text", "Out"], {"Text": f"input-{i}", "Out": ""}, ["Text"], ["Out"]), "") for i in (1, 2)]
        with patch("ainotepro.services.text.openai_text.requests.post", side_effect=[first, second]) as post:
            result = generate_batches(requests, parsed, 2, OpenAITextProvider(),
                                      {"chat_endpoint": "https://example.test/chat", "model": "model", "json_schema_enabled": True}, BatchRequestGate())
        self.assertEqual(result.accepted_count, 2)
        bodies = [call.kwargs["json"] for call in post.call_args_list]
        self.assertEqual(len(bodies), 2)
        for body, expected in zip(bodies, (["1", "2"], ["2"])):
            schema = body["response_format"]["json_schema"]["schema"]
            enum = schema["properties"]["records"]["items"]["properties"]["note_id"]["enum"]
            self.assertEqual(enum, expected)
            notes = json.loads(body["messages"][0]["content"].split("Notes as JSON data:\n", 1)[1])
            self.assertEqual([record["note_id"] for record in notes], expected)

    def test_cancel_after_parsing_does_not_log_unstarted_retry(self):
        class StreamResponse(self.Response):
            def iter_content(self, chunk_size):
                payload = json.dumps({"choices": [{"delta": {"content": '{"records":[{"note_id":"1","fields":{"Out":"ok"}}]}'}, "finish_reason": "stop"}]})
                yield ("data: " + payload + "\n\ndata: [DONE]\n\n").encode()
        parsed = validate_prompt("{Text} {OUT:Out} Translate.", ["Text"], ["Out"], ["Text", "Out"])
        batch = [AdvancedRequest(build_snapshot(i, 9, ["Text", "Out"], {"Text": "input", "Out": ""}, ["Text"], ["Out"]), "") for i in (1, 2)]
        gate = BatchRequestGate(); output = io.StringIO()
        with patch("ainotepro.services.text.openai_text.requests.post", return_value=StreamResponse(200, {})) as post, redirect_stdout(output):
            result = generate_batches(batch, parsed, 2, OpenAITextProvider(), {"chat_endpoint": "https://example.test/chat", "json_schema_enabled": True}, gate, progress=lambda *_: gate.set())
        self.assertEqual(post.call_count, 1)
        self.assertEqual(result.accepted_count, 1)
        self.assertIn("retry=no", output.getvalue())
        self.assertNotIn("retry=yes", output.getvalue())

    def test_cancelled_length_response_keeps_eighteen_of_twenty(self):
        parsed = validate_prompt("{Text} {OUT:Out} Translate.", ["Text"], ["Out"], ["Text", "Out"])
        batch = [AdvancedRequest(build_snapshot(i, 9, ["Text", "Out"], {"Text": "input", "Out": ""}, ["Text"], ["Out"]), "") for i in range(1, 21)]
        gate = BatchRequestGate()
        class Provider:
            calls = 0
            def generate_response(self, _prompt, config):
                self.assert_started = gate.try_start(config["_request_register"])
                self.calls += 1
                records = [{"note_id": str(i), "fields": {"Out": f"answer {i}"}} for i in range(1, 19)]
                content = '{"records":[' + ','.join(json.dumps(record) for record in records) + ','
                gate.set()
                return TextResponse(content, True, "output_limit", request_id="length-id")
        provider = Provider()
        with redirect_stdout(io.StringIO()) as output:
            result = generate_batches(batch, parsed, 20, provider, {"json_schema_enabled": True}, gate)
        self.assertTrue(provider.assert_started)
        self.assertEqual(provider.calls, 1)
        self.assertEqual(result.accepted_count, 18)
        self.assertEqual(set(result.current_batch_pending), {19, 20})
        self.assertEqual(result.stop_reason, "cancelled")
        self.assertIn("retry=no", output.getvalue())

    def test_length_response_retries_only_the_two_missing_records(self):
        parsed = validate_prompt("{Text} {OUT:Out} Translate.", ["Text"], ["Out"], ["Text", "Out"])
        batch = [AdvancedRequest(build_snapshot(i, 9, ["Text", "Out"], {"Text": "input", "Out": ""}, ["Text"], ["Out"]), "") for i in range(1, 21)]
        gate = BatchRequestGate()
        class Provider:
            calls = []
            def generate_response(self, _prompt, config):
                gate.try_start(config["_request_register"])
                ids = config["json_schema"]["properties"]["records"]["items"]["properties"]["note_id"]["enum"]
                self.calls.append(ids)
                records = [{"note_id": i, "fields": {"Out": "answer"}} for i in (ids[:18] if len(self.calls) == 1 else ids)]
                content = '{"records":[' + ','.join(json.dumps(record) for record in records)
                return TextResponse(content + (',' if len(self.calls) == 1 else ']}'), True, "output_limit" if len(self.calls) == 1 else "normal", request_id=f"id-{len(self.calls)}")
        provider = Provider()
        with redirect_stdout(io.StringIO()):
            result = generate_batches(batch, parsed, 20, provider, {"json_schema_enabled": True}, gate)
        self.assertEqual(result.accepted_count, 20)
        self.assertEqual(provider.calls[1], ["19", "20"])
        self.assertEqual(result.request_count, 2)
        self.assertEqual(result.retry_count, 1)

    def test_resource_failure_in_later_batch_preserves_prior_results(self):
        parsed = validate_prompt("{Text} {OUT:Out} Translate.", ["Text"], ["Out"], ["Text", "Out"])
        batch = [AdvancedRequest(build_snapshot(i, 9, ["Text", "Out"], {"Text": "input", "Out": ""}, ["Text"], ["Out"]), "") for i in range(1, 5)]
        gate = BatchRequestGate()
        class Provider:
            calls = 0
            def generate_response(self, _prompt, config):
                gate.try_start(config["_request_register"]); self.calls += 1
                if self.calls == 1:
                    content = json.dumps({"records": [{"note_id": str(i), "fields": {"Out": "ok"}} for i in (1, 2)]})
                else:
                    content = '{"records":[' + '[' * 1200
                return TextResponse(content, True, "output_limit", request_id=f"id-{self.calls}")
        provider = Provider()
        with redirect_stdout(io.StringIO()):
            result = generate_batches(batch, parsed, 2, provider, {"json_schema_enabled": True}, gate)
        self.assertEqual([snapshot.note_id for snapshot, _ in result.accepted], [1, 2])
        self.assertEqual(set(result.current_batch_pending), {3, 4})
        self.assertEqual(result.stop_reason, "no-progress")
        self.assertEqual(provider.calls, 4)

    def test_schema_compile_failure_preserves_prior_batch(self):
        from ainotepro.core import advanced_batch
        parsed = validate_prompt("{Text} {OUT:Out} Translate.", ["Text"], ["Out"], ["Text", "Out"])
        batch = [AdvancedRequest(build_snapshot(i, 9, ["Text", "Out"], {"Text": "input", "Out": ""}, ["Text"], ["Out"]), "") for i in range(1, 5)]
        gate = BatchRequestGate(); original = advanced_batch.compile_schema_batch_prompt; count = [0]
        def compile_or_fail(*args):
            count[0] += 1
            if count[0] == 2: raise ValueError("failure")
            return original(*args)
        class Provider:
            def generate_response(self, _prompt, config):
                gate.try_start(config["_request_register"])
                return TextResponse(json.dumps({"records": [{"note_id": str(i), "fields": {"Out": "ok"}} for i in (1, 2)]}), True, "normal")
        with patch.object(advanced_batch, "compile_schema_batch_prompt", side_effect=compile_or_fail):
            result = generate_batches(batch, parsed, 2, Provider(), {"json_schema_enabled": True}, gate)
        self.assertEqual([snapshot.note_id for snapshot, _ in result.accepted], [1, 2])
        self.assertEqual(result.not_started, (3, 4))
        self.assertEqual(result.stop_reason, "worker-failed")


class SchemaGenerationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(manager, "USER_FILES_DIR", self.tmp.name),
                        patch.object(manager, "CONFIG_FILE", str(Path(self.tmp.name) / "config.json")),
                        patch.object(manager, "LEGACY_USER_DATA_DIR", str(Path(self.tmp.name) / "absent"))]
        for item in self.patches: item.start()
        self.addCleanup(self.tmp.cleanup)
        for item in self.patches: self.addCleanup(item.stop)
        self.config = ConfigManager()

    def test_stale_probe_cannot_override_other_window_off(self):
        cfg = {"chat_endpoint": "https://example.test/chat", "model": "model"}
        self.config.set_provider_config("text", "openai", cfg)
        other = ConfigManager()
        identity = self.config._schema_endpoint_identity("openai", cfg)
        old_generation = self.config.schema_generation()
        other.confirm_schema_model_state("openai", cfg, "model", identity, old_generation)
        other.set_schema_model_state("openai", cfg, "another", enabled=True, verified=True)
        other.set_schema_model_state("openai", cfg, "model", enabled=False, verified=False)
        with self.assertRaises(RuntimeError):
            self.config.confirm_schema_model_state("openai", cfg, "model", identity, old_generation)
        self.assertFalse(self.config.schema_model_state("openai", cfg, "model")[0]["enabled"])
        self.assertTrue(self.config.schema_model_state("openai", cfg, "another")[0]["enabled"])
        generation = self.config.schema_generation()
        other.set_debug_logging(True); other.set_debug_logging(False)
        self.assertEqual(self.config.schema_generation(), generation)
        self.assertTrue(self.config.schema_model_state("openai", cfg, "another")[0]["enabled"])

    def test_a_to_b_to_a_invalidates_probe_across_windows(self):
        a = {"chat_endpoint": "https://example.test/chat?deployment=A", "model": "model"}
        b = {"chat_endpoint": "https://example.test/chat?deployment=B", "model": "model"}
        self.config.set_provider_config("text", "openai", a)
        identity = self.config._schema_endpoint_identity("openai", a)
        generation = self.config.schema_generation()
        other = ConfigManager()
        other.set_provider_config("text", "openai", b)
        other.set_provider_config("text", "openai", a)
        with self.assertRaises(RuntimeError):
            self.config.confirm_schema_model_state("openai", a, "model", identity, generation)
        state, _key = self.config.schema_model_state("openai", a, "model")
        self.assertFalse(state.get("enabled", False))

    def test_missing_and_invalid_schema_config_are_not_silent_off(self):
        cfg = {"chat_endpoint": "https://example.test/chat"}
        with patch.object(ConfigManager, "_read_raw", return_value=None):
            with self.assertRaises(ValueError): self.config.schema_model_state("openai", cfg, "model")
            with self.assertRaises(ValueError): self.config.schema_generation()
        for raw in ({"text": None}, {"text": {"schema_models": []}}, {"text": {"schema_generation": True}}):
            with self.subTest(raw=raw), patch.object(ConfigManager, "_read_raw", return_value=raw):
                if isinstance(raw.get("text"), dict) and "schema_generation" in raw["text"]:
                    with self.assertRaises(ValueError): self.config.schema_generation()
                else:
                    with self.assertRaises(ValueError): self.config.schema_model_state("openai", cfg, "model")

    def test_latest_provider_config_reads_another_windows_saved_endpoint(self):
        self.config.set_provider_config("text", "openai", {"chat_endpoint": "https://a.test/chat"})
        stale = ConfigManager()
        self.config.set_provider_config("text", "openai", {"chat_endpoint": "https://b.test/chat"})
        self.assertEqual(stale.get_provider_config("text", "openai")["chat_endpoint"], "https://a.test/chat")
        self.assertEqual(stale.get_provider_config("text", "openai", latest=True)["chat_endpoint"], "https://b.test/chat")

    def test_old_schema_endpoint_copy_is_scrubbed_and_invalidated(self):
        raw = ConfigManager._read_raw()
        raw["text"]["schema_models"] = {"old": {"provider": "openai", "endpoint": "https://user:secret@example.test/chat?token=hidden", "enabled": True, "verified": True}}
        ConfigManager._atomic_write(raw)
        ConfigManager()
        saved = ConfigManager._read_raw()
        self.assertNotIn("secret", json.dumps(saved["text"]["schema_models"]))
        self.assertNotIn("hidden", json.dumps(saved["text"]["schema_models"]))
        self.assertFalse(saved["text"]["schema_models"]["old"]["enabled"])


class EasyWorkerTests(SchemaGenerationTests):
    @staticmethod
    def worker_class():
        source = (Path(__file__).resolve().parents[1] / "ainotepro/ui/text_tab.py").read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GenerationWorker")
        class Signal:
            def __init__(self): self.values = []
            def emit(self, value): self.values.append(value)
        class Descriptor:
            def __set_name__(self, owner, name): self.name = name
            def __get__(self, obj, owner):
                if obj is None: return self
                return obj.__dict__.setdefault(self.name, Signal())
        namespace = {"QObject": object, "pyqtSignal": lambda *_args: Descriptor(), "Dict": dict,
                     "clean_html_output": clean_html_output, "remove_think_tags": remove_think_tags,
                     "_easy_schema_content": lambda value: value}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), "<worker>", "exec"), namespace)
        return namespace["GenerationWorker"]

    def test_inflight_eighth_result_is_delivered_and_ninth_never_sent(self):
        for mode in ("text", "ocr"):
            with self.subTest(mode=mode):
                gate = BatchRequestGate()
                class Provider:
                    calls = 0
                    def generate_response(self, _prompt, cfg):
                        if not cfg["_request_gate"].try_start(cfg["_request_register"]):
                            raise ProviderRequestError("cancelled", None, "", "cancelled")
                        self.calls += 1
                        if self.calls == 8: gate.set()
                        return TextResponse("result", True, "normal")
                    def generate_image_response(self, _image, prompt, cfg):
                        return self.generate_response(prompt, cfg)
                provider = Provider()
                items = [(i, ("data:image", "prompt") if mode == "ocr" else "text") for i in range(1, 21)]
                worker = self.worker_class()({"items": items, "provider": provider, "prompt_tpl": "{Source}",
                                              "dst": "Out", "base_cfg": {}, "mode": mode, "gate": gate})
                worker.run()
                self.assertEqual(provider.calls, 8)
                self.assertEqual([x[0] for x in worker.resultReady.values], list(range(1, 9)))
                self.assertEqual(worker.finished.values, ["Generation cancelled."])

    def test_gate_race_does_not_count_unsent_as_failed(self):
        gate = BatchRequestGate()
        class Provider:
            def generate_response(self, _prompt, cfg):
                gate.set()
                if not gate.try_start(cfg["_request_register"]):
                    raise ProviderRequestError("cancelled", None, "", "cancelled")
        worker = self.worker_class()({"items": [(1, "text")], "provider": Provider(), "prompt_tpl": "{Source}",
                                      "dst": "Out", "base_cfg": {}, "mode": "text", "gate": gate})
        worker.run()
        self.assertEqual(worker.resultReady.values, [])
        self.assertEqual(worker.progressUpdated.values, [])

    def test_vision_rejection_stops_following_requests(self):
        gate = BatchRequestGate()
        class Provider:
            calls = 0
            def generate_image_response(self, _image, _prompt, cfg):
                gate.try_start(cfg["_request_register"])
                self.calls += 1
                raise ProviderRequestError("vision-unsupported", 400, "", "unsupported")
        provider = Provider()
        worker = self.worker_class()({"items": [(i, ("image", "prompt")) for i in range(20)],
                                      "provider": provider, "prompt_tpl": "{Source}", "dst": "Out",
                                      "base_cfg": {}, "mode": "ocr", "gate": gate})
        worker.run()
        self.assertEqual(provider.calls, 1)
        self.assertEqual(len(worker.resultReady.values), 1)

    def test_auth_failure_stops_following_notes_without_leaking_exception(self):
        gate = BatchRequestGate()
        class Provider:
            calls = 0
            def generate_response(self, _prompt, cfg):
                gate.try_start(cfg["_request_register"])
                self.calls += 1
                raise ProviderRequestError("auth", 401, "", "Authentication failed")
        provider = Provider()
        worker = self.worker_class()({"items": [(i, "text") for i in range(3)], "provider": provider,
                                      "prompt_tpl": "{Source}", "dst": "Out", "base_cfg": {}, "gate": gate})
        worker.run()
        self.assertEqual(provider.calls, 1)
        self.assertEqual(len(worker.resultReady.values), 1)
        self.assertIn("Authentication failed", worker.resultReady.values[0][2])
        self.assertIn("non-retryable", worker.finished.values[0])

    def test_unknown_exception_is_not_exposed_in_worker_result(self):
        gate = BatchRequestGate()
        class Provider:
            def generate_response(self, _prompt, cfg):
                gate.try_start(cfg["_request_register"])
                raise RuntimeError("credential-secret")
        worker = self.worker_class()({"items": [(1, "text")], "provider": Provider(), "prompt_tpl": "{Source}", "dst": "Out", "base_cfg": {}, "gate": gate})
        worker.run()
        self.assertNotIn("credential-secret", worker.resultReady.values[0][2])

    def test_restoring_cloud_endpoint_invalidates_validation(self):
        a = {"chat_endpoint": "https://custom.test/chat", "model": "model"}
        self.config.set_provider_config("text", "openai", a)
        self.config.set_schema_model_state("openai", a, "model", enabled=True, verified=True)
        generation = self.config.schema_generation()
        self.config.restore_provider_defaults("openai")
        self.assertGreater(self.config.schema_generation(), generation)
        state, _key = self.config.schema_model_state("openai", a, "model")
        self.assertFalse(state.get("enabled", False))


if __name__ == "__main__":
    unittest.main()
