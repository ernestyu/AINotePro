"""Offline contract tests for the simplified built-in Text providers."""
from __future__ import annotations

import copy
import ast
import io
import json
import tempfile
import unittest
import sys
import types
from contextlib import redirect_stdout
from pathlib import Path
from typing import Optional
from unittest.mock import patch

# The add-on bundles requests at runtime; isolated unit tests do not install it.
if "requests" not in sys.modules:
    requests_stub = types.ModuleType("requests")
    requests_stub.get = lambda *_args, **_kwargs: None
    requests_stub.post = lambda *_args, **_kwargs: None
    sys.modules["requests"] = requests_stub

from ainotepro.config import manager
from ainotepro.config.audio_profiles import migrate_audio
from ainotepro.provider_presets import PROVIDER_PRESETS, NO_MODELS_ENDPOINT_PROVIDERS
from ainotepro.core.endpoint_urls import (
    normalize_local_server_address, local_chat_endpoint,
    legacy_chat_endpoint, models_endpoint_from_chat,
)
from ainotepro.services.text._diagnostics import safe_url
from ainotepro.services.provider_factory import OPENAI_COMPATIBLE_TEXT_PROVIDERS, create_provider
from ainotepro.services.text.ollama_text import OllamaTextProvider
from ainotepro.services.text.openai_text import OpenAITextProvider


class Response:
    status_code = 200

    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class TextProviderMinimalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (manager.USER_FILES_DIR, manager.LEGACY_USER_DATA_DIR, manager.CONFIG_FILE)
        manager.USER_FILES_DIR = self.tmp.name
        manager.LEGACY_USER_DATA_DIR = str(Path(self.tmp.name) / "no-legacy")
        manager.CONFIG_FILE = str(Path(self.tmp.name) / "user_config.json")

    def tearDown(self):
        manager.USER_FILES_DIR, manager.LEGACY_USER_DATA_DIR, manager.CONFIG_FILE = self.old
        self.tmp.cleanup()

    def raw(self):
        return json.loads(Path(manager.CONFIG_FILE).read_text(encoding="utf-8"))

    def test_fresh_config_has_only_13_builtin_providers(self):
        manager.ConfigManager()
        raw = self.raw()
        self.assertEqual(len(PROVIDER_PRESETS), 13)
        self.assertEqual(set(PROVIDER_PRESETS), set(raw["text"]).intersection(PROVIDER_PRESETS))
        for removed in ("together", "perplexity", "lmstudio", "localai", "custom_providers"):
            self.assertNotIn(removed, raw["text"])

    def test_conservative_defaults_and_existing_preferences_are_preserved(self):
        cfg = manager.ConfigManager()
        raw = self.raw()["text"]
        self.assertEqual(raw["advanced_batch_size"], 1)
        self.assertEqual(raw["schema_models"], {})
        for key in PROVIDER_PRESETS:
            self.assertEqual(raw[key]["temperature"], 0.5)
            self.assertFalse(raw[key].get("reasoning_by_model"))
        cfg.set_provider_config("text", "openai", {"temperature": 0.9, "reasoning_by_model": {"custom": "high"}, "model": "custom"})
        cfg.update_text_fields({"advanced_batch_size": 5})
        reopened = manager.ConfigManager()
        self.assertEqual(reopened.get_provider_config("text", "openai")["temperature"], 0.9)
        self.assertEqual(reopened.get_provider_config("text", "openai")["reasoning_by_model"], {"custom": "high"})
        self.assertEqual(reopened.get_all()["text"]["advanced_batch_size"], 5)

    def test_legacy_models_urls_are_pruned_without_touching_chat_credentials_or_prompts(self):
        defaults = manager._get_default_config()
        raw = {"text": {"provider": "openai", "prompts": {"Keep": "unchanged"},
                        "openai": {"chat_endpoint": "http://100.75.97.86:8799/v1/chat/completions",
                                   "models_endpoint": "https://api.openai.com/v1/models",
                                   "api_key": "kept-secret", "model": "custom-model"},
                        "vllm": {"base_url": "http://host:8799/v1",
                                 "models_endpoint": "http://stale-server/v1/models"}},
               "audio": migrate_audio(defaults["audio"])}
        Path(manager.CONFIG_FILE).write_text(json.dumps(raw), encoding="utf-8")
        cfg = manager.ConfigManager()
        saved = self.raw()
        for key in ("openai", "vllm"):
            self.assertNotIn("models_endpoint", saved["text"][key])
            self.assertNotIn("models_endpoint", cfg.get_provider_config("text", key))
        self.assertEqual(saved["text"]["openai"]["chat_endpoint"],
                         "http://100.75.97.86:8799/v1/chat/completions")
        self.assertEqual(saved["text"]["openai"]["api_key"], "kept-secret")
        self.assertEqual(saved["text"]["openai"]["model"], "custom-model")
        self.assertEqual(saved["text"]["prompts"], {"Keep": "unchanged"})
        manager.ConfigManager()
        self.assertEqual(self.raw(), saved)

    def test_cleanup_persists_once_and_keeps_other_values(self):
        defaults = manager._get_default_config()
        raw = {"text": {"provider": "custom:old", "together": {"api_key": "x"},
                        "perplexity": {}, "lmstudio": {}, "localai": {},
                        "custom_providers": {"old": {}}, "prompts": {"Keep": "unchanged"},
                        "deepseek": {"api_key": "keep", "model": "m"}},
               "audio": migrate_audio(defaults["audio"]), "ui": {"keep": True}}
        Path(manager.CONFIG_FILE).write_text(json.dumps(raw), encoding="utf-8")
        cfg = manager.ConfigManager()
        disk = self.raw()
        self.assertEqual(disk["text"]["provider"], "openai")
        self.assertEqual(cfg.get_all()["text"]["provider"], "openai")
        self.assertEqual(disk["text"]["deepseek"]["api_key"], "keep")
        self.assertEqual(disk["text"]["prompts"], {"Keep": "unchanged"})
        self.assertEqual(disk["ui"], {"keep": True})
        self.assertEqual(manager.ConfigManager()._raw_config, disk)
        for removed in ("together", "perplexity", "lmstudio", "localai", "custom_providers"):
            self.assertNotIn(removed, disk["text"])

    def test_refresh_uses_chat_endpoint_even_when_old_models_url_is_present(self):
        for chat, expected_models in (
            ("http://100.75.97.86:8799/v1/chat/completions", "http://100.75.97.86:8799/v1/models"),
            ("https://proxy.example/api/v1/chat/completions", "https://proxy.example/api/v1/models"),
            ("https://api.deepseek.com/chat/completions", "https://api.deepseek.com/models"),
            ("https://proxy.example/v1beta/openai/chat/completions", "https://proxy.example/v1beta/openai/models"),
        ):
            with self.subTest(chat=chat):
                config = {"provider_key": "openai", "base_url": "https://api.openai.com",
                          "chat_endpoint": chat, "models_endpoint": "https://api.openai.com/v1/models"}
                provider = OpenAITextProvider("openai")
                with patch("ainotepro.services.text.openai_text.requests.get",
                           return_value=Response({"data": [{"id": "served-model"}]})) as get:
                    self.assertEqual(provider.list_models(config), ["served-model"])
                self.assertEqual(get.call_args.args[0], expected_models)

    def test_no_compatible_models_api_does_not_issue_requests(self):
        for key in NO_MODELS_ENDPOINT_PROVIDERS:
            config = {"provider_key": key, "chat_endpoint": "https://provider.example/v1/chat/completions"}
            with patch("ainotepro.services.text.openai_text.requests.get") as get:
                with self.assertRaisesRegex(ValueError, "enter the model manually"):
                    OpenAITextProvider(key).list_models(config)
                get.assert_not_called()

    def test_check_model_survives_terminal_failure_on_success_and_error(self):
        from ainotepro.core.advanced_batch import BatchRequestGate
        from ainotepro.services.text._diagnostics import diagnostic_call
        source = (Path(__file__).resolve().parents[1] / "ainotepro/ui/text_tab.py").read_text(encoding="utf-8-sig")
        tab = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name == "_test_model")
        module = ast.Module(body=[ast.ClassDef(name="Tab", bases=[], keywords=[], body=[method], decorator_list=[])], type_ignores=[])
        info = []; warnings = []; calls = []; workers = set()
        class Signal:
            def __init__(self): self.slots = []
            def connect(self, slot): self.slots.append(slot)
            def emit(self, *args):
                for slot in list(self.slots): slot(*args)
        class SyncTask:
            def __init__(self, target):
                self.target = target; self.finished_ok = Signal(); self.failed = Signal(); self.finished = Signal()
            def start(self):
                try:
                    self.finished_ok.emit(self.target())
                except Exception as exc:
                    self.failed.emit(str(exc))
                finally:
                    self.finished.emit()
        class Provider:
            def generate(self, prompt, cfg):
                calls.append((prompt, cfg))
                if len(calls) == 2: raise ValueError("failure")
                return "model result"
        scope = {"diagnostic_call": diagnostic_call, "print": lambda *_a, **_kw: (_ for _ in ()).throw(OSError()),
                 "create_provider": lambda *_: Provider(), "showInfo": info.append, "showWarning": warnings.append,
                 "AsyncTask": SyncTask, "BatchRequestGate": BatchRequestGate, "_PROVIDER_ACTION_WORKERS": workers}
        exec(compile(ast.fix_missing_locations(module), "<model check>", "exec"), scope)
        owner = scope["Tab"]()
        owner._advanced_closing = False; owner._generation_active = False
        owner._advanced_active = False; owner._schema_probe_active = False
        owner._provider_action_active = False; owner._provider_action_serial = 0; owner._provider_action_gate = None
        owner._set_provider_controls_busy = lambda _busy: None
        owner.cfg = type("Cfg", (), {"read_debug_logging": lambda _self: False})()
        owner._model_selection_changed = lambda: True
        owner._form_provider_config = lambda: {"base_url": "https://example.test", "model": "model", "temperature": .7}
        owner._service_map = lambda: "openai"; saved = []
        owner._save_current_provider_config = lambda: saved.append(True)
        owner._test_model(); owner._test_model()
        self.assertEqual(len(calls), 2)
        self.assertEqual(saved, [True])
        self.assertEqual(info, ["Test result:\nmodel result"])
        self.assertEqual(warnings, ["Test failed; see terminal diagnostics."])

    def test_old_cloud_base_url_keeps_refresh_enabled_and_uses_legacy_models_route(self):
        from ainotepro.services.text._diagnostics import diagnostic_call
        source = (Path(__file__).resolve().parents[1] / "ainotepro/ui/text_tab.py").read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        tab = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "TextTab")
        methods = [next(node for node in tab.body if isinstance(node, ast.FunctionDef) and node.name == name)
                   for name in ("_apply_provider_capabilities", "_refresh_models")]
        warnings = []; workers = set()
        class Signal:
            def __init__(self): self.slots = []
            def connect(self, slot): self.slots.append(slot)
            def emit(self, *args):
                for slot in list(self.slots): slot(*args)
        class SyncTask:
            def __init__(self, target):
                self.target = target; self.finished_ok = Signal(); self.failed = Signal(); self.finished = Signal()
            def start(self):
                try:
                    self.finished_ok.emit(self.target())
                except Exception as exc:
                    self.failed.emit(str(exc))
                finally:
                    self.finished.emit()
        namespace = {"Optional": Optional, "create_provider": create_provider,
                     "NO_MODELS_ENDPOINT_PROVIDERS": NO_MODELS_ENDPOINT_PROVIDERS,
                     "local_chat_endpoint": local_chat_endpoint,
                     "legacy_chat_endpoint": legacy_chat_endpoint,
                     "models_endpoint_from_chat": models_endpoint_from_chat,
                     "diagnostic_call": diagnostic_call,
                     "AsyncTask": SyncTask, "_PROVIDER_ACTION_WORKERS": workers,
                     "showWarning": lambda message: warnings.append(message)}
        module = ast.Module(body=[ast.ClassDef(name="Tab", bases=[], keywords=[], body=methods,
                                                decorator_list=[])], type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), "<text tab>", "exec"), namespace)

        class Field:
            def __init__(self): self.enabled = None
            def setEnabled(self, value): self.enabled = value
            def isEnabled(self): return bool(self.enabled)
            def setToolTip(self, _value): pass
            def setChecked(self, _value): pass
        class Model:
            def currentText(self): return "old"
            def clear(self): pass
            def addItems(self, _items): pass
            def findText(self, _text): return -1
            def setCurrentIndex(self, _index): pass
            def setEditText(self, _text): pass
        class Config:
            def get_provider_config(self, *_args): return {"base_url": "https://proxy.example/api"}
        class Tab(namespace["Tab"]):
            def __init__(self):
                self.cfg = Config(); self.reasoning_combo = Field(); self.refresh_button = Field(); self.image_checkbox = Field()
                self.model_combo = Model(); self.saved = 0
                self._advanced_closing = False; self._generation_active = False
                self._advanced_active = False; self._schema_probe_active = False
                self._provider_action_active = False; self._provider_action_serial = 0
                self._provider_action_gate = None; self._loading_provider = False
            def _service_map(self): return "deepseek"
            def _model_selection_changed(self): return True
            def _form_provider_config(self): return {"provider_key": "deepseek", "base_url": "https://proxy.example/api"}
            def _save_current_provider_config(self): self.saved += 1; return True
            def _set_provider_controls_busy(self, _busy): pass

        instance = Tab()
        for provider_key in PROVIDER_PRESETS:
            instance._apply_provider_capabilities(provider_key)
            self.assertTrue(instance.reasoning_combo.enabled)
            self.assertEqual(instance.refresh_button.enabled,
                             provider_key not in NO_MODELS_ENDPOINT_PROVIDERS)
        instance._apply_provider_capabilities("deepseek")
        self.assertTrue(instance.refresh_button.enabled)
        with patch("ainotepro.services.text.openai_text.requests.get", return_value=Response({"data": []})) as get:
            instance._refresh_models()
        self.assertEqual(get.call_args.args[0], "https://proxy.example/api/v1/models")
        self.assertNotIn("This provider has no Models Endpoint", warnings)

    def test_old_cloud_base_url_refresh_does_not_write_endpoint_fields(self):
        defaults = manager._get_default_config()
        raw = {"text": {"provider": "deepseek", "deepseek": {
                    "base_url": "https://proxy.example/api", "api_key": "keep", "model": "old", "temperature": 0.7}},
               "audio": migrate_audio(defaults["audio"])}
        Path(manager.CONFIG_FILE).write_text(json.dumps(raw), encoding="utf-8")
        config = manager.ConfigManager().get_provider_config("text", "deepseek")
        self.assertNotIn("models_endpoint", config)
        with patch("ainotepro.services.text.openai_text.requests.get", return_value=Response({"data": []})) as get:
            self.assertEqual(OpenAITextProvider("deepseek").list_models(config), [])
        self.assertEqual(get.call_args.args[0], "https://proxy.example/api/v1/models")
        saved = self.raw()["text"]["deepseek"]
        self.assertNotIn("chat_endpoint", saved)
        self.assertNotIn("models_endpoint", saved)

    def test_provider_busy_state_also_controls_main_restore_button(self):
        source = (Path(__file__).resolve().parents[1] / "ainotepro/ui/text_tab.py").read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        tab = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "TextTab")
        method = next(node for node in tab.body if isinstance(node, ast.FunctionDef)
                      and node.name == "_set_provider_controls_busy")
        module = ast.Module(body=[ast.ClassDef(name="Tab", bases=[], keywords=[], body=[method], decorator_list=[])],
                                type_ignores=[])
        namespace = {}
        exec(compile(ast.fix_missing_locations(module), "<busy controls>", "exec"), namespace)

        class Widget:
            def __init__(self): self.enabled = None
            def setEnabled(self, value): self.enabled = value
        class Window:
            def __init__(self): self.generate_button = Widget(); self.restore_llm_button = Widget()
        class Tab(namespace["Tab"]):
            def __init__(self):
                for name in ("service_combo", "base_url_edit", "api_key_edit", "model_combo", "temperature_edit",
                             "reasoning_combo", "refresh_button", "test_button"):
                    setattr(self, name, Widget())
                self._advanced_closing = False; self._generation_active = False
                self._advanced_active = False; self._schema_probe_active = False
                self._provider_action_active = False
                self.parent = Window(); self.capabilities = 0
            def window(self): return self.parent
            def _apply_provider_capabilities(self): self.capabilities += 1

        instance = Tab()
        instance._set_provider_controls_busy(True)
        self.assertFalse(instance.parent.restore_llm_button.enabled)
        instance._set_provider_controls_busy(False)
        self.assertTrue(instance.parent.restore_llm_button.enabled)
        self.assertEqual(instance.capabilities, 1)

    def test_local_llama_and_vllm_use_same_server_for_chat_and_refresh(self):
        for key in ("llama_cpp", "vllm"):
            for address in ("http://server-b:9000", "http://server-b:9000/v1",
                            "http://server-b:9000/v1/chat/completions",
                            "http://server-b:9000/prefix/v1"):
                with self.subTest(key=key, address=address):
                    config = {"provider_key": key, "chat_endpoint": address,
                              "models_endpoint": "http://server-a:8000/v1/models", "model": "m"}
                    expected_root = "http://server-b:9000/prefix" if "/prefix/" in address else "http://server-b:9000"
                    provider = OpenAITextProvider(key)
                    with patch("ainotepro.services.text.openai_text.requests.get",
                               return_value=Response({"data": []})) as get:
                        provider.list_models(config)
                    with patch("ainotepro.services.text.openai_text.requests.post",
                               return_value=Response({"choices": [{"message": {"content": "ok"}}]})) as post:
                        provider.generate("p", config)
                    self.assertEqual(get.call_args.args[0], expected_root + "/v1/models")
                    self.assertEqual(post.call_args.args[0], expected_root + "/v1/chat/completions")

    def test_local_server_address_ui_normalization(self):
        source = (Path(__file__).resolve().parents[1] / "ainotepro/ui/text_tab.py").read_text(encoding="utf-8-sig")
        tab = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef)
                      and n.name == "_local_server_address")
        module = ast.Module(body=[ast.ClassDef(name="Tab", bases=[], keywords=[],
                                               body=[method], decorator_list=[])], type_ignores=[])
        namespace = {"normalize_local_server_address": normalize_local_server_address}
        exec(compile(ast.fix_missing_locations(module), "<server address>", "exec"), namespace)
        normalize = namespace["Tab"]._local_server_address
        for address in ("http://host:8799", "http://host:8799/v1",
                        "http://host:8799/v1/chat/completions",
                        "http://host:8799/v1/models"):
            self.assertEqual(normalize(address), "http://host:8799")

    def test_query_fragment_and_trailing_slash_routes(self):
        # A query is preserved for Chat, but cannot safely be copied to Models.
        for address in (
            "http://server:8799/v1?token=abc",
            "http://server:8799/v1/chat/completions?token=abc",
            "http://server:8799/v1/chat/completions/?token=abc",
        ):
            with self.subTest(address=address):
                config = {"provider_key": "vllm", "chat_endpoint": address, "model": "m"}
                provider = OpenAITextProvider("vllm")
                with patch("ainotepro.services.text.openai_text.requests.post",
                           return_value=Response({"choices": [{"message": {"content": "ok"}}]})) as post:
                    provider.generate("hi", config)
                self.assertEqual(post.call_args.args[0],
                                 "http://server:8799/v1/chat/completions?token=abc")
                with patch("ainotepro.services.text.openai_text.requests.get") as get:
                    with self.assertRaisesRegex(ValueError, "enter the model manually"):
                        provider.list_models(config)
                    get.assert_not_called()
        for address in (
            "https://proxy.example/v1/chat/completions/?chat_only=1",
            "https://proxy.example/v1/chat/completions#client-note",
        ):
            with self.subTest(address=address):
                config = {"provider_key": "openai", "chat_endpoint": address}
                with patch("ainotepro.services.text.openai_text.requests.get") as get:
                    with self.assertRaises(ValueError):
                        OpenAITextProvider("openai").list_models(config)
                    get.assert_not_called()
        for chat, models in (
            ("https://proxy.example/v1/chat/completions/", "https://proxy.example/v1/models"),
            ("https://proxy.example/api/v1/chat/completions///", "https://proxy.example/api/v1/models"),
        ):
            self.assertEqual(models_endpoint_from_chat(chat), models)
        self.assertEqual(legacy_chat_endpoint("https://proxy.example/v1?token=abc"),
                         "https://proxy.example/v1/chat/completions?token=abc")

    def test_safe_url_redacts_userinfo_and_query_without_changing_request(self):
        cases = (
            ("https://alice:secret@api.example:8443/v1/chat/completions?key=XYZ#f",
             "https://api.example:8443"),
            ("https://alice:secret@[2001:db8::1]:8443/v1/models?key=XYZ",
             "https://[2001:db8::1]:8443"),
        )
        for url, expected in cases:
            self.assertEqual(safe_url(url), expected)
            config = {"provider_key": "openai", "chat_endpoint": url,
                      "model": "m", "debug_logging": True}
            out = io.StringIO()
            with redirect_stdout(out), patch(
                "ainotepro.services.text.openai_text.requests.post",
                return_value=Response({"choices": [{"message": {"content": "ok"}}]})
            ) as post:
                OpenAITextProvider("openai").generate("hi", config)
            self.assertEqual(post.call_args.args[0], url)
            self.assertNotIn("alice", out.getvalue())
            self.assertNotIn("secret", out.getvalue())
            self.assertNotIn("XYZ", out.getvalue())
        for invalid in ("https://alice:password@server:bad/v1/models",
                        "https://alice:password@[broken/v1/models"):
            self.assertEqual(safe_url(invalid), "<invalid-url>")

    def test_existing_config_edit_save_and_reopen_routes_to_new_server(self):
        # Execute real ConfigManager storage and the real TextTab methods
        # without instantiating Anki/Qt; test the persisted UI contract.
        source = (Path(__file__).resolve().parents[1] / "ainotepro/ui/text_tab.py").read_text(encoding="utf-8-sig")
        tab = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        names = {"_form_provider_config", "_current_provider_config",
                 "_save_current_provider_config", "_local_server_address", "_temperature_value"}
        methods = [n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name in names]
        mod = ast.Module(body=[ast.ClassDef(name="Tab", bases=[], keywords=[],
                                            body=methods, decorator_list=[])], type_ignores=[])
        from typing import Any, Dict
        from ainotepro.services.text._diagnostics import diagnostic_call
        warnings = []
        ns = {"Optional": Optional, "Dict": Dict, "Any": Any, "ConfigManager": manager.ConfigManager, "diagnostic_call": diagnostic_call,
              "local_chat_endpoint": local_chat_endpoint,
              "normalize_local_server_address": normalize_local_server_address,
              "showWarning": lambda msg: warnings.append(msg)}
        exec(compile(ast.fix_missing_locations(mod), "<ui persistence>", "exec"), ns)

        class Field:
            def __init__(self, value): self.value = value
            def text(self): return self.value
            def currentText(self): return self.value
            def currentData(self): return "default"

        for provider_name, old_url, edited, expected_chat, expected_models in (
            ("openai", "https://api.openai.com/v1/chat/completions",
             "http://server:8799/v1/chat/completions",
             "http://server:8799/v1/chat/completions", "http://server:8799/v1/models"),
            ("vllm", "http://server:8799/v1",
             "http://server:8799/prefix/v1",
             "http://server:8799/prefix/v1/chat/completions", "http://server:8799/prefix/v1/models"),
        ):
            with self.subTest(provider=provider_name):
                cfg = manager.ConfigManager()
                cfg.set_provider_config("text", provider_name,
                                        {"base_url": old_url, "chat_endpoint": old_url,
                                         "api_key": "keep", "model": "model-1",
                                         "models_endpoint": "https://stale.example/v1/models"})
                class Editor(ns["Tab"]):
                    def _service_map(self): return provider_name

                editor = Editor()
                editor.cfg = manager.ConfigManager()
                editor._active_provider = provider_name
                editor._legacy_base_url = old_url
                editor._stored_chat_endpoint = old_url
                editor._shown_chat_endpoint = old_url
                editor._reasoning_by_model = {}
                editor.base_url_edit = Field(edited)
                editor.api_key_edit = Field("keep")
                editor.model_combo = Field("model-1")
                editor.reasoning_combo = Field("default")
                editor.temperature_edit = Field("0.70")
                self.assertTrue(editor._save_current_provider_config())
                reloaded = manager.ConfigManager().get_provider_config("text", provider_name)
                self.assertNotIn("models_endpoint", reloaded)
                self.assertEqual(reloaded["api_key"], "keep")
                provider = OpenAITextProvider(provider_name)
                self.assertEqual(provider._chat_endpoint(reloaded), expected_chat)
                with patch("ainotepro.services.text.openai_text.requests.get",
                           return_value=Response({"data": []})) as get:
                    provider.list_models(reloaded)
                self.assertEqual(get.call_args.args[0], expected_models)
        self.assertEqual(warnings, [])

    def test_ollama_uses_native_routes_from_current_server(self):
        provider = OllamaTextProvider()
        config = {"base_url": "http://remote-ollama:11434", "model": "m"}
        with patch("ainotepro.services.text.ollama_text.requests.get", return_value=Response({"models": []})) as get:
            provider.list_models(config)
        with patch("ainotepro.services.text.ollama_text.requests.post", return_value=Response({"message": {"content": "ok"}})) as post:
            provider.generate("p", config)
        self.assertEqual(get.call_args.args[0], "http://remote-ollama:11434/api/tags")
        self.assertEqual(post.call_args.args[0], "http://remote-ollama:11434/api/chat")

    def test_reasoning_is_sent_for_openai_compatible_ninfer_and_default_is_omitted(self):
        provider = OpenAITextProvider("deepseek")
        config = {"provider_key": "deepseek", "chat_endpoint": "http://ninfer.example:8099/v1/chat/completions",
                  "model": "qwen3.8-27b-ninfer", "reasoning_by_model": {"qwen3.8-27b-ninfer": "off"}}
        response = Response({"choices": [{"message": {"content": "ok"}}]})
        for mode, expected in (("off", "none"), ("low", "low"), ("medium", "medium"), ("high", "high")):
            with patch("ainotepro.services.text.openai_text.requests.post", return_value=response) as post:
                provider.generate("p", {**config, "reasoning_by_model": {"qwen3.8-27b-ninfer": mode}})
            self.assertEqual(post.call_args.kwargs["json"]["reasoning_effort"], expected)
        with patch("ainotepro.services.text.openai_text.requests.post", return_value=response) as post:
            provider.generate("p", {**config, "reasoning_by_model": {"qwen3.8-27b-ninfer": "default"}})
        self.assertNotIn("reasoning_effort", post.call_args.kwargs["json"])

    def test_ollama_reasoning_uses_native_think_option(self):
        provider = OllamaTextProvider()
        response = Response({"message": {"content": "ok"}})
        config = {"base_url": "http://ollama.example", "model": "m", "debug_logging": True,
                  "reasoning_by_model": {"m": "off"}}
        out = io.StringIO()
        with redirect_stdout(out), patch("ainotepro.services.text.ollama_text.requests.post", return_value=response) as post:
            provider.generate("p", config)
        self.assertIs(post.call_args.kwargs["json"]["think"], False)
        self.assertNotIn("body=", out.getvalue())
        with patch("ainotepro.services.text.ollama_text.requests.post", return_value=response) as post:
            provider.generate("p", {**config, "reasoning_by_model": {"m": "default"}})
        self.assertNotIn("think", post.call_args.kwargs["json"])

    def test_restore_cloud_and_local_scope(self):
        cfg = manager.ConfigManager()
        cfg.set_provider_config("text", "deepseek", {"api_key": "keep", "chat_endpoint": "https://private/chat",
                                                        "models_endpoint": "https://private/models", "model": "old",
                                                        "temperature": 0.1, "reasoning_by_model": {"old": "high"}})
        self.assertNotIn("models_endpoint", self.raw()["text"]["deepseek"])
        cfg.set_provider_config("text", "openai", {"model": "untouched"})
        cfg.restore_provider_defaults("deepseek")
        raw = self.raw()["text"]
        self.assertEqual(raw["deepseek"]["api_key"], "keep")
        self.assertEqual(raw["deepseek"]["chat_endpoint"], PROVIDER_PRESETS["deepseek"][2])
        self.assertNotIn("models_endpoint", raw["deepseek"])
        self.assertEqual(raw["deepseek"]["temperature"], 0.5)
        self.assertNotIn("reasoning_by_model", raw["deepseek"])
        self.assertEqual(raw["openai"]["model"], "untouched")
        cfg.set_provider_config("text", "anthropic", {"models_endpoint": "https://private/models"})
        cfg.restore_provider_defaults("anthropic")
        self.assertNotIn("models_endpoint", self.raw()["text"]["anthropic"])
        cfg.set_provider_config("text", "vllm", {"base_url": "http://server-b:9000", "api_key": "local-key",
                                                    "model": "old", "temperature": 0.1, "reasoning_by_model": {"old": "high"}})
        cfg.restore_provider_defaults("vllm")
        vllm = self.raw()["text"]["vllm"]
        self.assertEqual(vllm["base_url"], "http://server-b:9000")
        self.assertEqual(vllm["api_key"], "local-key")
        self.assertEqual(vllm["temperature"], 0.5)
        self.assertNotIn("reasoning_by_model", vllm)

    def test_factory_has_no_removed_or_custom_routes(self):
        self.assertFalse({"together", "perplexity", "lmstudio", "localai"} & OPENAI_COMPATIBLE_TEXT_PROVIDERS)
        for name in ("together", "perplexity", "lmstudio", "localai", "custom:one"):
            with self.assertRaises(ValueError):
                create_provider("text", name, {})

    def test_success_logs_redact_query_but_request_keeps_it(self):
        url = "https://api.example/v1/chat/completions?api_key=SECRET&x=1"
        config = {"provider_key": "openai", "chat_endpoint": url, "model": "m", "debug_logging": True}
        out = io.StringIO()
        with redirect_stdout(out), patch("ainotepro.services.text.openai_text.requests.post",
                                         return_value=Response({"choices": [{"message": {"content": "ok"}}],
                                                                "usage": {"prompt_tokens": 2, "completion_tokens": 3}})) as post:
            self.assertEqual(OpenAITextProvider().generate("prompt", config), "ok")
        self.assertEqual(post.call_args.args[0], url)
        self.assertNotIn("SECRET", out.getvalue())
        self.assertIn("input_tokens=2", out.getvalue())
        self.assertNotIn("prompt\",", out.getvalue())

    def test_text_source_uses_full_temperature_label(self):
        source = (Path(__file__).resolve().parents[1] / "ainotepro/ui/text_tab.py").read_text(encoding="utf-8-sig")
        self.assertIn('QLabel("<b>Temperature:</b>")', source)
        self.assertNotIn('QLabel("<b>Temp:</b>")', source)

    def test_failure_logs_redact_query_for_openai_and_ollama(self):
        secret_url = "https://api.example/chat?token=SECRET"
        out = io.StringIO()
        with redirect_stdout(out), patch("ainotepro.services.text.openai_text.requests.post",
                                         side_effect=RuntimeError(secret_url)) as post:
            with self.assertRaisesRegex(RuntimeError, "LLM request failed"):
                OpenAITextProvider().generate("p", {"provider_key": "openai", "chat_endpoint": secret_url, "model": "m"})
        self.assertEqual(post.call_args.args[0], secret_url)
        self.assertNotIn("SECRET", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out), patch("ainotepro.services.text.ollama_text.requests.post",
                                         side_effect=RuntimeError("http://host/api/chat?key=SECRET")):
            with self.assertRaisesRegex(RuntimeError, "LLM request failed"):
                OllamaTextProvider().generate("p", {"base_url": "http://host?key=SECRET", "model": "m"})
        self.assertNotIn("SECRET", out.getvalue())


if __name__ == "__main__":
    unittest.main()
