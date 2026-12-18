"""Exercise the real Text-tab library Import/Load methods without a Qt runtime.

Extracting the methods from the source AST ensures this test calls the actual
user-facing handlers, not a rewritten version of their logic.
"""
from __future__ import annotations

import ast
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from ainotepro.config import manager
from ainotepro.config.audio_profiles import default_profile
from ainotepro.core.prompt_bundle import make_bundle, parse_bundle


ROOT = Path(__file__).resolve().parents[1]
UI_SOURCE = ROOT / "ainotepro" / "ui" / "text_tab.py"
METHOD_NAMES = (
    "_on_import_prompt",
    "_github_saved",
    "_confirm_github_library_replace",
    "_finish_github_library_replace",
    "_github_loaded",
    "_finish_library_import",
)


def load_ui_methods(namespace):
    tree = ast.parse(UI_SOURCE.read_text(encoding="utf-8-sig"))
    widget = next(node for node in tree.body
                  if isinstance(node, ast.ClassDef) and node.name == "TextTab")
    methods = [node for node in widget.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name in METHOD_NAMES]
    if len(methods) != len(METHOD_NAMES):
        raise AssertionError("Missing one or more library UI handlers")
    module = ast.fix_missing_locations(ast.Module(body=methods, type_ignores=[]))
    exec(compile(module, str(UI_SOURCE), "exec"), namespace)


class LibraryImportUITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        changes = [
            patch.object(manager, "USER_FILES_DIR", self.root),
            patch.object(manager, "CONFIG_FILE", os.path.join(self.root, "user_config.json")),
            patch.object(manager, "LEGACY_USER_DATA_DIR",
                         os.path.join(self.root, "missing-legacy")),
        ]
        for p in changes:
            p.start()
            self.addCleanup(p.stop)
        self.store = manager.ConfigManager()
        self.messages = []
        self.refreshes = []
        self.path = os.path.join(self.root, "import.json")
        self.mirror_path = os.path.join(self.root, "gen_text", "prompt.json")

        def write_mirror(path, data):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False)

        self.confirm_choice = 1  # Yes by default in helper; Cancel tests override.
        self.confirm_calls = []

        class _FakeQMessageBox:
            class StandardButton:
                Yes = 1
                Cancel = 2

            @staticmethod
            def question(_parent, title, text, buttons, default_button):
                self.confirm_calls.append(
                    {"title": title, "text": text, "buttons": buttons, "default": default_button}
                )
                return self.confirm_choice

        self.env = {
            "ConfigManager": lambda: self.store,
            "parse_bundle": parse_bundle,
            "QFileDialog": types.SimpleNamespace(
                getOpenFileName=lambda *args: (self.path, "JSON")),
            "QMessageBox": _FakeQMessageBox,
            "PROMPT_FILE": self.mirror_path,
            "_write_json_file": write_mirror,
            "showInfo": lambda message: self.messages.append(("info", message)),
            "showWarning": lambda message: self.messages.append(("warning", message)),
            "json": json,
            "os": os,
        }
        load_ui_methods(self.env)
        self.audio_refreshes = 0
        self.load_prompt_list_calls = 0
        self.widget = types.SimpleNamespace(
            _advanced_closing=False,
            _prompt_is_dirty=lambda: False,
            _audio_ready_for_library_transfer=lambda: True,
            _confirm_leave_prompt=lambda: True,
            _load_prompt_list=lambda: setattr(self, "load_prompt_list_calls", self.load_prompt_list_calls + 1),
            _audio_library_tab=lambda: types.SimpleNamespace(
                refresh_after_library_import=lambda: (
                    setattr(self, "audio_refreshes", self.audio_refreshes + 1) or True
                )
            ),
            _library_changed=lambda stats: self.refreshes.append(stats),
            _prompt_merge_summary=lambda stats: (
                f"Easy: {stats['easy']['added']}; Audio: {stats['audio_profiles']['added']}"
            ),
        )
        for name in METHOD_NAMES:
            setattr(self.widget, name, types.MethodType(self.env[name], self.widget))

        self.library = make_bundle(
            {"New easy": "Simple test"},
            {"New advanced": "{Text}"},
            [default_profile("New imported voice")],
        )
        with open(self.path, "w", encoding="utf-8") as stream:
            json.dump(self.library, stream)

    def _verify_committed(self):
        saved = self.store.library_snapshot()
        self.assertIn("New easy", saved["prompts"]["easy"])
        self.assertIn("New advanced", saved["prompts"]["advanced"])
        self.assertIn("New imported voice",
                      [p["name"] for p in saved["audio_profiles"]])
        return saved

    def test_local_import_uses_nested_easy_and_reports_success(self):
        self.widget._on_import_prompt()
        self._verify_committed()
        with open(self.mirror_path, "r", encoding="utf-8") as stream:
            mirror = json.load(stream)
        self.assertIn("New easy", mirror)
        self.assertNotIn("prompts", mirror)
        self.assertEqual([k for k, _ in self.messages], ["info"])
        self.assertEqual(len(self.refreshes), 1)

    def test_github_load_replaces_local_v1_to_v4_with_remote_v5_after_confirmation(self):
        # Populate local library with V1-V4 prompts and profiles
        local_old = make_bundle(
            {"V1": "p1", "V2": "p2"},
            {"V3": "a3", "V4": "a4"},
            [default_profile("Local Old Voice 1"), default_profile("Local Old Voice 2")],
        )
        self.store.replace_library_snapshot(local_old)

        remote_v5 = make_bundle(
            {"V5": "remote v5 easy"},
            {"V5Adv": "remote v5 adv"},
            [default_profile("Remote V5 Voice")],
        )
        self.widget._github_loaded(remote_v5)

        self.assertEqual(len(self.confirm_calls), 1)
        self.assertEqual(self.confirm_calls[0]["default"], 2)  # Cancel is default
        self.assertIn("Replace local AINotePro Library?", self.confirm_calls[0]["text"])

        saved = self.store.library_snapshot()
        self.assertEqual(saved["prompts"]["easy"], {"V5": "remote v5 easy"})
        self.assertEqual(saved["prompts"]["advanced"], {"V5Adv": "remote v5 adv"})
        self.assertEqual([p["name"] for p in saved["audio_profiles"]], ["Remote V5 Voice"])

        with open(self.mirror_path, "r", encoding="utf-8") as stream:
            mirror = json.load(stream)
        self.assertEqual(mirror, {"V5": "remote v5 easy"})
        self.assertEqual(self.load_prompt_list_calls, 1)
        self.assertEqual(self.audio_refreshes, 1)
        self.assertEqual(len(self.messages), 1)
        kind, msg = self.messages[0]
        self.assertEqual(kind, "info")
        self.assertIn("replaced", msg.lower())
        self.assertNotIn("imported", msg.lower())
        self.assertNotIn("merged", msg.lower())

    def test_github_load_cancel_leaves_local_library_untouched(self):
        before = self.store.library_snapshot()
        with open(manager.CONFIG_FILE, "rb") as stream:
            before_bytes = stream.read()
        self.confirm_choice = 2  # Cancel
        self.widget._github_loaded(self.library)
        self.assertEqual(self.store.library_snapshot(), before)
        with open(manager.CONFIG_FILE, "rb") as stream:
            self.assertEqual(stream.read(), before_bytes)
        self.assertEqual(self.load_prompt_list_calls, 0)
        self.assertEqual(self.audio_refreshes, 0)
        self.assertEqual(self.messages, [])

    def test_github_saved_reports_snapshot_without_merge_stats(self):
        self.widget._github_saved({"changed": False, "upgraded_version": False})
        self.widget._github_saved({"changed": True, "upgraded_version": False})
        self.assertEqual(self.messages[0], ("info", "GitHub AINotePro library snapshot is already up to date."))
        self.assertEqual(self.messages[1], ("info", "AINotePro library snapshot saved to GitHub."))
        for _k, msg in self.messages:
            self.assertNotIn("added", msg.lower())
            self.assertNotIn("renamed", msg.lower())
            self.assertNotIn("merged", msg.lower())

    def test_mirror_write_failure_does_not_claim_replace_failed(self):
        def fail(*args):
            raise OSError("simulated legacy mirror error")
        self.env["_write_json_file"] = fail
        self.widget._github_loaded(self.library)
        self._verify_committed()
        self.assertEqual(len(self.messages), 1)
        kind, message = self.messages[0]
        self.assertEqual(kind, "warning")
        self.assertIn("replaced", message.lower())
        self.assertIn("main configuration is already saved", message)
        self.assertNotIn("Could not replace", message)

    def test_editor_refresh_failure_does_not_claim_import_failed(self):
        self.widget._library_changed = lambda stats: (_ for _ in ()).throw(
            RuntimeError("simulated view update failure")
        )
        self.widget._on_import_prompt()
        self._verify_committed()
        self.assertEqual(len(self.messages), 1)
        kind, message = self.messages[0]
        self.assertEqual(kind, "warning")
        self.assertIn("imported successfully", message)
        self.assertIn("Reopen AINotePro", message)

    def test_invalid_audio_prevents_any_commit(self):
        invalid = json.loads(json.dumps(self.library))
        invalid["audio_profiles"][0]["provider_configs"]["edge_tts"]["voices"][0]["speed"] = 999
        before = self.store.library_snapshot()
        self.widget._github_loaded(invalid)
        self.assertEqual(before, self.store.library_snapshot())
        self.assertEqual(self.messages[0][0], "warning")
        self.assertIn("Could not replace the local AINotePro Library", self.messages[0][1])
        self.assertEqual(self.load_prompt_list_calls, 0)
        self.assertEqual(self.audio_refreshes, 0)

        # Empty audio_profiles snapshot also rejected before any write
        empty_audio = make_bundle({"P": "x"}, {}, [])
        self.widget._github_loaded(empty_audio)
        self.assertEqual(before, self.store.library_snapshot())
        self.assertEqual(self.messages[1][0], "warning")
        self.assertEqual(self.load_prompt_list_calls, 0)

    def test_dirty_prompt_or_unready_audio_blocks_github_replace(self):
        before = self.store.library_snapshot()
        self.widget._prompt_is_dirty = lambda: True
        self.widget._github_loaded(self.library)
        self.assertEqual(self.store.library_snapshot(), before)
        self.assertEqual(self.confirm_calls, [])
        self.assertIn("unsaved edits", self.messages[-1][1])

        self.widget._prompt_is_dirty = lambda: False
        self.widget._audio_ready_for_library_transfer = lambda: False
        self.widget._github_loaded(self.library)
        self.assertEqual(self.store.library_snapshot(), before)
        self.assertEqual(self.confirm_calls, [])


if __name__ == "__main__":
    unittest.main()
