"""Focused regression coverage for Issue 4 audit fixes."""
import io
import ast
import json
import sys
import types
import tempfile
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
from ainotepro.services.text._protocol import parse_sse
from ainotepro.config.manager import ConfigManager
from ainotepro.config import manager
from ainotepro.core.advanced_batch import parse_schema_batch_response, MAX_LINE_BYTES
from ainotepro.core.advanced_batch import BatchRequestGate, generate_batches
from ainotepro.core.advanced_text import AdvancedRequest, build_snapshot, validate_prompt
from ainotepro.services.text.ollama_text import OllamaTextProvider
from ainotepro.services.text.openai_text import OpenAITextProvider
from ainotepro.services.text._diagnostics import ProviderRequestError
from ainotepro.services.base import TextResponse, clean_html_output, remove_think_tags


class DiagnosticRedactionTests(unittest.TestCase):
    def test_schema_identity_preserves_routing_without_storing_credentials(self):
        identity = ConfigManager._schema_endpoint_identity
        a = identity("openai", {"chat_endpoint": "https://user:pw@example.com/chat?deployment=A&api_key=secret"})
        b = identity("openai", {"chat_endpoint": "https://example.com/chat?deployment=B&api_key=secret"})
        same = identity("openai", {"chat_endpoint": "https://example.com/chat?deployment=A&api_key=other"})
        self.assertNotEqual(a, b)
        self.assertEqual(a, same)
        self.assertNotIn("secret", a)
    def test_request_body_redacts_json_escaped_credential_without_mutation(self):
        secret = 'key"\\part'
        body = {"messages": [{"content": "before " + secret + " after"}]}
        output = redacted_body(body, {"api_key": secret})
        self.assertNotIn(secret, output)
        self.assertNotIn('key\\"\\\\part', output)
        self.assertEqual(body["messages"][0]["content"], "before " + secret + " after")

    def test_response_redacts_credential_crossing_reasoning_answer(self):
        out = io.StringIO()
        with redirect_stdout(out), patch("ainotepro.services.text._diagnostics.time.perf_counter", return_value=2.0):
            request_finished("provider", "model", "https://example.test", None, 1.0, 0.1,
                             "cret suffix", {}, True, config={"api_key": "secret", "_request_id": "id"},
                             reasoning="prefix se")
        self.assertNotIn("secret", out.getvalue())
        self.assertIn("finish=unknown", out.getvalue())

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

    def test_record_errors_are_independent_and_duplicate_identity_is_untrusted(self):
        text = '{"records":[{"note_id":"1","fields":{"Out":"ok"}},' \
               '{"note_id":"1","note_id":"2","fields":{"Out":"bad"}},' \
               '{"note_id":"2","fields":{"Out":NaN}}]}'
        self.assertEqual(self.parse(text), {1: {"Out": "ok"}})

    def test_oversized_record_keeps_duplicate_identity_and_later_record(self):
        large = 'x' * MAX_LINE_BYTES
        text = '{"records":[{"note_id":"1","fields":{"Out":"' + large + '"}},' \
               '{"note_id":"2","fields":{"Out":"ok"}}]}'
        self.assertEqual(self.parse(text), {2: {"Out": "ok"}})

    def test_field_named_like_old_duplicate_marker_is_valid(self):
        text = '{"records":[{"note_id":"1","fields":{"__ainotepro_duplicate__x":"ok"}}]}'
        self.assertEqual(self.parse(text, fields=("__ainotepro_duplicate__x",)),
                         {1: {"__ainotepro_duplicate__x": "ok"}})


class CompatibilityTests(unittest.TestCase):
    class Response:
        def __init__(self, status, data): self.status_code, self.data = status, data
        def raise_for_status(self):
            if self.status_code >= 400: raise RuntimeError("rejected")
        def json(self): return self.data
        def close(self): pass

    def test_ollama_explicit_stream_rejection_retries_once_nonstream(self):
        rejected = self.Response(400, {"error": {"code": "stream_unsupported"}})
        accepted = self.Response(200, {"message": {"content": "ok"}, "done": True})
        with patch("ainotepro.services.text.ollama_text.requests.post", side_effect=[rejected, accepted]) as post:
            result = OllamaTextProvider().generate_response("hello", {"base_url": "http://test"})
        self.assertEqual(result.content, "ok")
        self.assertEqual([call.kwargs["timeout"] for call in post.call_args_list], [(15, 300), (15, 900)])
        self.assertEqual([call.kwargs["json"]["stream"] for call in post.call_args_list], [True, False])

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
