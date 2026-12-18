"""Tests for narrow public recipe import and TextTab dirty/refresh bridge (R06)."""
from __future__ import annotations

import ast
import copy
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from ainotepro.config import manager

ROOT = Path(__file__).resolve().parents[1]
TEXT_TAB_SOURCE = ROOT / "ainotepro" / "ui" / "text_tab.py"
BRIDGE_METHODS = ("confirm_public_recipe_import", "refresh_after_public_recipe_import")


def load_text_tab_bridge(namespace):
    tree = ast.parse(TEXT_TAB_SOURCE.read_text(encoding="utf-8-sig"))
    widget = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "TextTab"
    )
    methods = [
        node
        for node in widget.body
        if isinstance(node, ast.FunctionDef) and node.name in BRIDGE_METHODS
    ]
    if len(methods) != len(BRIDGE_METHODS):
        raise AssertionError("Missing expected TextTab public recipe bridge methods")
    module = ast.fix_missing_locations(ast.Module(body=methods, type_ignores=[]))
    exec(compile(module, str(TEXT_TAB_SOURCE), "exec"), namespace)


class PublicRecipeImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        patchers = [
            patch.object(manager, "USER_FILES_DIR", self.root),
            patch.object(
                manager, "CONFIG_FILE", os.path.join(self.root, "user_config.json")
            ),
            patch.object(
                manager,
                "LEGACY_USER_DATA_DIR",
                os.path.join(self.root, "missing-legacy"),
            ),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        self.store = manager.ConfigManager()
        self.store.set_provider_config(
            "text", "openai", {"api_key": "sk-secret", "model": "gpt-4o-mini"}
        )
        self.store.set_github_prompt_settings(
            {"repository": "owner/private-lib", "branch": "main", "path": "lib.json"}
        )

    def test_add_idempotence_collision_and_default_protection(self):
        before = copy.deepcopy(self.store._read_raw())

        # 1. Easy add
        res1 = self.store.add_public_recipe_prompt("easy", "Scenario", "Prompt v1")
        self.assertEqual((res1.mode, res1.status, res1.final_name, res1.changed),
                         ("easy", "added", "Scenario", True))

        # 2. Repeat exact same content -> unchanged and zero disk writes
        writes = []
        orig_write = self.store._atomic_write

        def track_write(data):
            writes.append(data)
            return orig_write(data)

        with patch.object(self.store, "_atomic_write", side_effect=track_write):
            res2 = self.store.add_public_recipe_prompt("easy", "Scenario", "Prompt v1")
        self.assertEqual((res2.status, res2.final_name, res2.changed),
                         ("unchanged", "Scenario", False))
        self.assertEqual(writes, [])

        # 3. Collision with different content -> preserves local, adds numbered sibling
        res3 = self.store.add_public_recipe_prompt("easy", "Scenario", "Prompt v2")
        self.assertEqual((res3.status, res3.final_name, res3.changed),
                         ("renamed", "Scenario (1)", True))
        easy_prompts, _ = self.store.prompt_snapshot("easy")
        self.assertEqual(easy_prompts["Scenario"], "Prompt v1")
        self.assertEqual(easy_prompts["Scenario (1)"], "Prompt v2")

        # 4. Easy Default protection
        orig_default = easy_prompts["Default"]
        res4 = self.store.add_public_recipe_prompt("easy", "Default", "Public Default")
        self.assertEqual((res4.status, res4.final_name, res4.changed),
                         ("renamed", "Default (1)", True))
        easy_after, _ = self.store.prompt_snapshot("easy")
        self.assertEqual(easy_after["Default"], orig_default)
        self.assertEqual(easy_after["Default (1)"], "Public Default")

        # 5. Advanced add and virtual Default rejection
        res5 = self.store.add_public_recipe_prompt(
            "advanced", "Advanced Helper", "{Text}\n{OUT:Out}"
        )
        self.assertEqual((res5.mode, res5.status, res5.final_name, res5.changed),
                         ("advanced", "added", "Advanced Helper", True))
        with self.assertRaises(ValueError):
            self.store.add_public_recipe_prompt("advanced", "Default", "{Text}")

        # 6. Unsupported modes rejected
        for bad_mode in ("audio", "mixed", "unknown"):
            with self.assertRaises(ValueError):
                self.store.add_public_recipe_prompt(bad_mode, "Name", "Body")

        # 7. Unrelated domains completely preserved
        after = self.store._read_raw()
        self.assertEqual(after["text"]["openai"], before["text"]["openai"])
        self.assertEqual(
            after["text"]["github_prompt_sync"], before["text"]["github_prompt_sync"]
        )
        self.assertEqual(after["audio"], before["audio"])
        self.assertEqual(after["ui"], before["ui"])

    def test_text_tab_dirty_bridge_and_non_intrusive_selector_refresh(self):
        mirror_path = os.path.join(self.root, "gen_text", "prompt.json")
        written_mirrors = []

        def write_mirror(path, data):
            written_mirrors.append((path, copy.deepcopy(data)))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False)

        env = {
            "PROMPT_FILE": mirror_path,
            "_write_json_file": write_mirror,
            "DEFAULT_PROMPTS": {"Default": "Default text"},
            "default_prompt": lambda s, d: "Dynamic default",
        }
        load_text_tab_bridge(env)

        filter_calls = []
        editor_texts = ["User unsaved draft"]
        widget = types.SimpleNamespace(
            cfg=self.store,
            _field_mode="easy",
            _prompt_digest="",
            _active_prompt_name="MyExisting",
            _new_prompt_name=None,
            _saved_prompt_text="Saved existing text",
            all_prompts={"Default": "Default text", "MyExisting": "Saved existing text"},
            prompt_edit=types.SimpleNamespace(
                toPlainText=lambda: editor_texts[-1],
                setPlainText=lambda txt: editor_texts.append(txt),
            ),
            _prompt_is_dirty=lambda: widget._new_prompt_name is not None
            or editor_texts[-1] != widget._saved_prompt_text,
            _confirm_leave_prompt=lambda: False,  # simulate Cancel
            _restore_prompt_selector=lambda: filter_calls.append("restored"),
            _update_prompt_actions=lambda: filter_calls.append("updated_actions"),
            _filter_prompts=lambda **kwargs: filter_calls.append(("filter", kwargs)),
        )
        for name in BRIDGE_METHODS:
            setattr(widget, name, types.MethodType(env[name], widget))

        # 1. Cancel dirty prompt -> returns False, zero config writes
        with open(manager.CONFIG_FILE, "rb") as stream:
            before_cfg = stream.read()
        self.assertFalse(widget.confirm_public_recipe_import())
        with open(manager.CONFIG_FILE, "rb") as stream:
            self.assertEqual(stream.read(), before_cfg)

        # 2. Discard dirty prompt -> clears draft and returns True
        widget._confirm_leave_prompt = lambda: True
        self.assertTrue(widget.confirm_public_recipe_import())
        self.assertEqual(editor_texts[-1], "Saved existing text")
        self.assertFalse(widget._prompt_is_dirty())

        # 3. Import commits and refresh updates selector WITHOUT changing active prompt
        result = self.store.add_public_recipe_prompt("easy", "Public Recipe", "New content")
        warnings = widget.refresh_after_public_recipe_import(result)
        self.assertEqual(warnings, [])
        self.assertEqual(len(written_mirrors), 1)
        self.assertIn("Public Recipe", widget.all_prompts)
        self.assertEqual(widget._active_prompt_name, "MyExisting")
        self.assertEqual(editor_texts[-1], "Saved existing text")
        self.assertIn(
            ("filter", {"preferred_name": "MyExisting", "load_selected": False}),
            filter_calls,
        )

        # 4. Mirror failure reports non-fatal warning after main commit
        def fail_mirror(_path, _data):
            raise OSError("disk readonly")

        env["_write_json_file"] = fail_mirror
        result2 = self.store.add_public_recipe_prompt("easy", "Second Recipe", "Body 2")
        warnings2 = widget.refresh_after_public_recipe_import(result2)
        self.assertEqual(len(warnings2), 1)
        self.assertIn("prompt.json mirror", warnings2[0])
        self.assertIn("Second Recipe", self.store.prompt_snapshot("easy")[0])


if __name__ == "__main__":
    unittest.main()
