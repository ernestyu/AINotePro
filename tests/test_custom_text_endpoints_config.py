"""Offline config, URL normalization, Schema identity, and isolation tests (C01, C02, C03, C08)."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

if "requests" not in sys.modules:
    requests_stub = types.ModuleType("requests")
    requests_stub.get = lambda *_args, **_kwargs: None
    requests_stub.post = lambda *_args, **_kwargs: None
    sys.modules["requests"] = requests_stub

from ainotepro.config import manager
from ainotepro.config.audio_profiles import default_profile
from ainotepro.core.endpoint_urls import (
    ANTHROPIC_COMPATIBLE_FORMAT,
    OPENAI_COMPATIBLE_FORMAT,
    custom_anthropic_messages_endpoint,
    custom_anthropic_models_endpoint,
    custom_endpoint_provider_key,
    custom_openai_chat_endpoint,
    custom_openai_models_endpoint,
    normalize_custom_base_url,
    validate_custom_base_url,
)
from ainotepro.core.prompt_bundle import make_bundle, serialize_bundle


class CustomTextEndpointsConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (
            manager.USER_FILES_DIR,
            manager.LEGACY_USER_DATA_DIR,
            manager.CONFIG_FILE,
        )
        manager.USER_FILES_DIR = self.tmp.name
        manager.LEGACY_USER_DATA_DIR = str(Path(self.tmp.name) / "no-legacy")
        manager.CONFIG_FILE = str(Path(self.tmp.name) / "user_config.json")

    def tearDown(self):
        manager.USER_FILES_DIR, manager.LEGACY_USER_DATA_DIR, manager.CONFIG_FILE = self.old
        self.tmp.cleanup()

    def _raw(self):
        return json.loads(Path(manager.CONFIG_FILE).read_text(encoding="utf-8"))

    # C01: CRUD, no artificial count cap, name uniqueness, legacy non-collision
    def test_c01_crud_no_count_limit_and_name_uniqueness(self):
        cfg = manager.ConfigManager()
        created_ids = []
        for idx in range(7):
            fmt = (
                ANTHROPIC_COMPATIBLE_FORMAT
                if idx % 2
                else OPENAI_COMPATIBLE_FORMAT
            )
            eid, record = cfg.save_custom_endpoint(
                {
                    "name": f"Endpoint {idx}",
                    "api_format": fmt,
                    "base_url": f"https://ep{idx}.example.com",
                    "api_key": "" if idx == 0 else f"sk-key-{idx}",
                    "model": f"model-{idx}",
                }
            )
            created_ids.append(eid)
            self.assertRegex(eid, manager.CUSTOM_ENDPOINT_ID_RE)
            self.assertEqual(record["name"], f"Endpoint {idx}")

        reopened = manager.ConfigManager()
        self.assertEqual(len(reopened.list_custom_endpoints()), 7)

        # Case-insensitive & NFC duplicate name rejected
        with self.assertRaisesRegex(ValueError, "already exists"):
            reopened.save_custom_endpoint(
                {
                    "name": "  endpoint 0 ",
                    "api_format": OPENAI_COMPATIBLE_FORMAT,
                    "base_url": "https://other.example.com",
                    "api_key": "",
                    "model": "m",
                }
            )

        # Rename preserves stable UUIDv4 ID
        target_id = created_ids[2]
        renamed_id, renamed = reopened.save_custom_endpoint(
            {
                "name": "Renamed Endpoint",
                "api_format": OPENAI_COMPATIBLE_FORMAT,
                "base_url": "https://ep2.example.com/v1",
                "api_key": "sk-updated",
                "model": "model-2",
            },
            endpoint_id=target_id,
            normalize_url=False,
        )
        self.assertEqual(renamed_id, target_id)
        self.assertEqual(renamed["name"], "Renamed Endpoint")

        # Empty name / control chars / oversized key rejected
        with self.assertRaises(ValueError):
            reopened.save_custom_endpoint(
                {
                    "name": "   ",
                    "api_format": OPENAI_COMPATIBLE_FORMAT,
                    "base_url": "https://a.example.com",
                    "api_key": "",
                    "model": "m",
                }
            )
        with self.assertRaises(ValueError):
            reopened.save_custom_endpoint(
                {
                    "name": "Valid",
                    "api_format": OPENAI_COMPATIBLE_FORMAT,
                    "base_url": "https://a.example.com",
                    "api_key": "x" * (manager.MAX_CUSTOM_API_KEY_LEN + 1),
                    "model": "m",
                }
            )

        # Legacy custom_providers / custom:* pruning does not touch custom_endpoints
        raw = self._raw()
        raw["text"]["custom_providers"] = {"old": {}}
        raw["text"]["provider"] = custom_endpoint_provider_key(target_id)
        Path(manager.CONFIG_FILE).write_text(json.dumps(raw), encoding="utf-8")
        healed = manager.ConfigManager()
        self.assertNotIn("custom_providers", self._raw()["text"])
        self.assertEqual(
            healed.get_text_setting("provider"),
            custom_endpoint_provider_key(target_id),
        )
        self.assertEqual(len(healed.list_custom_endpoints()), 7)

    # C02: Active deletion fallback, dangling fallback, Schema invalidation
    def test_c02_active_deletion_fallback_and_schema_invalidation(self):
        cfg = manager.ConfigManager()
        eid1, rec1 = cfg.save_custom_endpoint(
            {
                "name": "Local OAI",
                "api_format": OPENAI_COMPATIBLE_FORMAT,
                "base_url": "http://127.0.0.1:8080",
                "api_key": "",
                "model": "qwen-test",
            }
        )
        eid2, _rec2 = cfg.save_custom_endpoint(
            {
                "name": "Proxy Claude",
                "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
                "base_url": "https://claude.proxy.example",
                "api_key": "sk-ant-123",
                "model": "claude-sonnet-4-5",
            }
        )
        pkey1 = custom_endpoint_provider_key(eid1)
        pkey2 = custom_endpoint_provider_key(eid2)
        cfg.set_active_provider("text", pkey1)
        cfg.set_github_prompt_settings({"repository": "owner/repo", "branch": "main", "path": "lib.json"})
        cfg.set_schema_model_state(pkey1, rec1, "qwen-test", enabled=True, verified=True)
        cfg.set_schema_model_state(pkey2, _rec2, "claude-sonnet-4-5", enabled=True, verified=True)

        # Management sentinel cannot be persisted
        with self.assertRaises(ValueError):
            cfg.set_active_provider("text", manager.MANAGE_CUSTOM_ENDPOINTS_KEY)

        # Deleting active endpoint resets provider to openai, invalidates only eid1 schema, preserves others
        fell_back = cfg.delete_custom_endpoint(eid1)
        self.assertTrue(fell_back)
        self.assertEqual(cfg.get_text_setting("provider"), "openai")
        self.assertIsNone(cfg.get_custom_endpoint(eid1))
        self.assertIsNotNone(cfg.get_custom_endpoint(eid2))
        state1, _ = cfg.schema_model_state(pkey1, rec1, "qwen-test")
        self.assertFalse(state1.get("enabled"))
        self.assertFalse(state1.get("verified"))
        state2, _ = cfg.schema_model_state(pkey2, _rec2, "claude-sonnet-4-5")
        self.assertTrue(state2.get("enabled"))
        self.assertEqual(cfg.github_prompt_settings()["repository"], "owner/repo")

        # Editing Base URL invalidates eid2 schema
        gen_before = cfg.schema_generation()
        cfg.save_custom_endpoint(
            {
                "name": "Proxy Claude",
                "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
                "base_url": "https://claude2.proxy.example",
                "api_key": "sk-ant-123",
                "model": "claude-sonnet-4-5",
            },
            endpoint_id=eid2,
        )
        self.assertGreater(cfg.schema_generation(), gen_before)
        state2_after, _ = cfg.schema_model_state(pkey2, _rec2, "claude-sonnet-4-5")
        self.assertFalse(state2_after.get("enabled"))

        # Dangling provider key on disk safely heals to openai
        raw = self._raw()
        raw["text"]["provider"] = "custom_endpoint:00000000-0000-4000-8000-000000000099"
        Path(manager.CONFIG_FILE).write_text(json.dumps(raw), encoding="utf-8")
        healed = manager.ConfigManager()
        self.assertEqual(healed.get_text_setting("provider"), "openai")

    # C03: URL validation & 4-case OpenAI + Anthropic normalization
    def test_c03_url_normalization_and_validation(self):
        # 1. Root URL appends /v1
        base = normalize_custom_base_url("http://127.0.0.1:8080", OPENAI_COMPATIBLE_FORMAT)
        self.assertEqual(base, "http://127.0.0.1:8080/v1")
        self.assertEqual(custom_openai_chat_endpoint(base), "http://127.0.0.1:8080/v1/chat/completions")
        self.assertEqual(custom_openai_models_endpoint(base), "http://127.0.0.1:8080/v1/models")

        # 2. Existing /v1 or non-empty prefix preserved
        for raw, expected in (
            ("http://127.0.0.1:8080/v1/", "http://127.0.0.1:8080/v1"),
            ("https://generativelanguage.googleapis.com/v1beta/openai", "https://generativelanguage.googleapis.com/v1beta/openai"),
        ):
            normalized = normalize_custom_base_url(raw, OPENAI_COMPATIBLE_FORMAT)
            self.assertEqual(normalized, expected)
            self.assertEqual(custom_openai_chat_endpoint(normalized), f"{expected}/chat/completions")
            self.assertEqual(custom_openai_models_endpoint(normalized), f"{expected}/models")

        # 3. Full /chat/completions strips only that suffix without appending /v1
        ds_base = normalize_custom_base_url("https://api.deepseek.com/chat/completions", OPENAI_COMPATIBLE_FORMAT)
        self.assertEqual(ds_base, "https://api.deepseek.com")
        self.assertEqual(custom_openai_chat_endpoint(ds_base), "https://api.deepseek.com/chat/completions")
        self.assertEqual(custom_openai_models_endpoint(ds_base), "https://api.deepseek.com/models")

        proxy_base = normalize_custom_base_url("https://proxy.example/custom/v1/chat/completions", OPENAI_COMPATIBLE_FORMAT)
        self.assertEqual(proxy_base, "https://proxy.example/custom/v1")
        self.assertEqual(custom_openai_chat_endpoint(proxy_base), "https://proxy.example/custom/v1/chat/completions")

        # 4. Full /models strips only that suffix without appending /v1
        ds_models_base = normalize_custom_base_url("https://api.deepseek.com/models", OPENAI_COMPATIBLE_FORMAT)
        self.assertEqual(ds_models_base, "https://api.deepseek.com")
        self.assertEqual(custom_openai_chat_endpoint(ds_models_base), "https://api.deepseek.com/chat/completions")
        self.assertEqual(custom_openai_models_endpoint(ds_models_base), "https://api.deepseek.com/models")

        # Re-saving saved base_url with normalize_url=False preserves DeepSeek root without appending /v1
        cfg = manager.ConfigManager()
        ds_id, ds_rec = cfg.save_custom_endpoint(
            {
                "name": "DeepSeek Custom",
                "api_format": OPENAI_COMPATIBLE_FORMAT,
                "base_url": "https://api.deepseek.com/chat/completions",
                "api_key": "sk-ds",
                "model": "deepseek-chat",
            }
        )
        self.assertEqual(ds_rec["base_url"], "https://api.deepseek.com")
        cfg.set_provider_config("text", custom_endpoint_provider_key(ds_id), {"temperature": 0.7})
        self.assertEqual(
            cfg.get_custom_endpoint(ds_id)["base_url"],
            "https://api.deepseek.com",
        )

        # Anthropic normalization
        for raw, expected in (
            ("https://api.anthropic.com", "https://api.anthropic.com"),
            ("https://proxy.example/anthropic/v1", "https://proxy.example/anthropic"),
            ("http://127.0.0.1:4000/v1/messages", "http://127.0.0.1:4000"),
            ("http://127.0.0.1:4000/v1/models", "http://127.0.0.1:4000"),
        ):
            anth_base = normalize_custom_base_url(raw, ANTHROPIC_COMPATIBLE_FORMAT)
            self.assertEqual(anth_base, expected)
            self.assertEqual(custom_anthropic_messages_endpoint(anth_base), f"{expected}/v1/messages")
            self.assertEqual(custom_anthropic_models_endpoint(anth_base), f"{expected}/v1/models")

        # Rejected unsafe URLs
        for bad in (
            "",
            "ftp://example.com",
            "https://user:pass@example.com/v1",
            "https://example.com/v1?key=secret",
            "https://example.com/v1#frag",
            "https://example.com:99999",
            "http://example.com/v1\nHeader: x",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_custom_base_url(bad)

    # C08: Private Library & Public Resource isolation
    def test_c08_library_and_public_recipe_isolation(self):
        cfg = manager.ConfigManager()
        eid, _ = cfg.save_custom_endpoint(
            {
                "name": "Secret Server",
                "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
                "base_url": "https://secret.example",
                "api_key": "SUPER_SECRET_ENDPOINT_KEY",
                "model": "claude-test",
            }
        )
        pkey = custom_endpoint_provider_key(eid)
        cfg.set_active_provider("text", pkey)

        snapshot = cfg.library_snapshot()
        dumped = serialize_bundle(snapshot).decode("utf-8")
        self.assertNotIn("custom_endpoints", dumped)
        self.assertNotIn("SUPER_SECRET_ENDPOINT_KEY", dumped)
        self.assertNotIn("Secret Server", dumped)

        # Importing / replacing library leaves custom_endpoints & active provider intact
        incoming = make_bundle(
            {"Default": "Translate: {Source Field}", "Imported": "Summarize: {Source Field}"},
            {},
            [default_profile("English")],
        )
        cfg.merge_library(incoming)
        cfg.replace_library_snapshot(incoming)
        cfg.add_public_recipe_prompt("easy", "Public Recipe", "Analyze: {Source Field}")

        reopened = manager.ConfigManager()
        self.assertEqual(reopened.get_text_setting("provider"), pkey)
        self.assertEqual(
            reopened.get_custom_endpoint(eid)["api_key"],
            "SUPER_SECRET_ENDPOINT_KEY",
        )


if __name__ == "__main__":
    unittest.main()
