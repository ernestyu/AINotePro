"""Comprehensive verification tests for Issue #7 (V01-V10)."""
from __future__ import annotations

import ast
import contextlib
import importlib
import importlib.util
import json
import os
import socketserver
import stat
import sys
import tempfile
import threading
import time
import types
import unittest
import http.server
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import PyQt6  # noqa: F401
    import requests  # noqa: F401
    import anki  # noqa: F401
    from PyQt6.QtCore import QTimer  # noqa: F401
    from PyQt6.QtWidgets import QApplication, QComboBox, QCheckBox, QLineEdit, QLabel, QPushButton, QWidget  # noqa: F401
    _HAS_ANKI_AND_QT = True
except ImportError:
    _HAS_ANKI_AND_QT = False

from ainotepro.config import manager  # noqa: E402
from ainotepro.config.audio_profiles import default_profile  # noqa: E402
from ainotepro.core import advanced_batch  # noqa: E402
from ainotepro.core.advanced_batch import BatchRequestGate  # noqa: E402
from ainotepro.core.advanced_text import AdvancedRequest, build_snapshot, validate_prompt  # noqa: E402
from ainotepro.services.base import TextResponse  # noqa: E402
from ainotepro.services.text import _diagnostics, _protocol  # noqa: E402
from ainotepro.services.text._diagnostics import ProviderRequestError  # noqa: E402

try:
    import requests  # noqa: F401
    from ainotepro.services.audio.kokoro_gradio import (  # noqa: E402
        KokoroGradioProvider,
        KokoroValidationError,
    )
    from ainotepro.services.text.ollama_text import OllamaTextProvider  # noqa: E402
    from ainotepro.services.text.openai_text import OpenAITextProvider  # noqa: E402
    _HAS_REQUESTS = True
except ImportError:
    _HAS_REQUESTS = False


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _start_server(handler_cls):
    server = _ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def _valid_mp3(extra_bytes=0):
    hdr = bytes([0xFF, 0xFB, 0x90, 0x04])
    frame = hdr + b"\x00" * (417 - 4)
    return frame + hdr + b"\x00" * (max(128, 417 - 4) + extra_bytes)


@contextlib.contextmanager
def _real_anki_and_qt_env():
    """Temporarily restore real requests/aqt/Qt modules if earlier stub tests shadowed them."""
    keys_to_restore = {}
    saved_provider_requests = []
    openai_mod = sys.modules.get("ainotepro.services.text.openai_text")
    ollama_mod = sys.modules.get("ainotepro.services.text.ollama_text")
    need_restore = (
        not hasattr(sys.modules.get("requests"), "Response")
        or not hasattr(sys.modules.get("aqt.qt"), "QGridLayout")
        or (openai_mod is not None and not hasattr(openai_mod.requests, "Response"))
        or (ollama_mod is not None and not hasattr(ollama_mod.requests, "Response"))
    )
    if not need_restore:
        yield
        return

    for k in list(sys.modules):
        if k in {"requests", "aqt", "aqt.qt", "aqt.utils", "ainotepro.core.async_task", "ainotepro.ui.text_tab", "ainotepro.ui.tts_tab"} or k.startswith("requests.") or k.startswith("anki"):
            keys_to_restore[k] = sys.modules[k]
    try:
        if not hasattr(sys.modules.get("requests"), "Response"):
            for k in list(sys.modules):
                if k == "requests" or k.startswith("requests."):
                    sys.modules.pop(k, None)
        real_requests = importlib.import_module("requests")
        for mod in (openai_mod, ollama_mod):
            if mod is not None and not hasattr(mod.requests, "Response"):
                saved_provider_requests.append((mod, mod.requests))
                mod.requests = real_requests
        if not hasattr(sys.modules.get("aqt.qt"), "QGridLayout"):
            import PyQt6.QtCore as _qt_core
            import PyQt6.QtGui as _qt_gui
            import PyQt6.QtWidgets as _qt_widgets

            qt_mod = types.ModuleType("aqt.qt")
            for mod in (_qt_core, _qt_gui, _qt_widgets):
                for attr in dir(mod):
                    if not attr.startswith("__"):
                        setattr(qt_mod, attr, getattr(mod, attr))
            aqt_mod = types.ModuleType("aqt")
            aqt_mod.qt = qt_mod
            aqt_mod.mw = None
            utils_mod = types.ModuleType("aqt.utils")
            utils_mod.showInfo = lambda *_a, **_kw: None
            utils_mod.showWarning = lambda *_a, **_kw: None
            sys.modules["aqt"] = aqt_mod
            sys.modules["aqt.qt"] = qt_mod
            sys.modules["aqt.utils"] = utils_mod
            for mod_name in ("ainotepro.core.async_task", "ainotepro.ui.text_tab", "ainotepro.ui.tts_tab"):
                if mod_name in sys.modules:
                    importlib.reload(sys.modules[mod_name])
        yield
    finally:
        for mod, prev_req in saved_provider_requests:
            mod.requests = prev_req
        for k in list(sys.modules):
            if (k in {"requests", "aqt", "aqt.qt", "aqt.utils", "ainotepro.core.async_task", "ainotepro.ui.text_tab", "ainotepro.ui.tts_tab"} or k.startswith("requests.") or k.startswith("anki")) and k not in keys_to_restore:
                sys.modules.pop(k, None)
        sys.modules.update(keys_to_restore)


class V01AudioProvenanceRemovalTests(unittest.TestCase):
    def test_audio_provenance_module_and_references_removed(self):
        self.assertIsNone(importlib.util.find_spec("ainotepro.core.audio_provenance"))
        self.assertFalse((ROOT / "ainotepro/core/audio_provenance.py").exists())
        forbidden = ("audio_provenance", "owned_tag", "generated_unmanaged")
        for py_file in (ROOT / "ainotepro").rglob("*.py"):
            source = py_file.read_text(encoding="utf-8-sig")
            for needle in forbidden:
                self.assertNotIn(needle, source, f"{needle} unexpectedly present in {py_file}")

    def test_legacy_provenance_file_untouched_and_d01_replace_and_confirm(self):
        from tests import test_audio_studio_ui_and_batch as audio_suite

        if not audio_suite._STUBBED:
            self.skipTest("Runs against headless stub tts_tab")
        tts_tab = audio_suite.tts_tab
        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "media")
            os.makedirs(media_dir, exist_ok=True)
            Path(media_dir, "human.mp3").write_bytes(b"HUMAN-VOICE")
            legacy_prov = Path(tmp, "audio_provenance_v1.json")
            legacy_bytes = b'{"legacy": "keep-untouched"}\n'
            legacy_prov.write_bytes(legacy_bytes)

            col = audio_suite._FakeCollection(
                media_dir,
                {
                    1: {"Front": "A", "Audio": "[sound:a.mp3]"},
                    2: {"Front": "B", "Audio": "  [sound:a.mp3]"},
                    3: {"Front": "C", "Audio": "\n[sound:a.mp3] "},
                    4: {"Front": "D", "Audio": "  hello  [sound:a.mp3]"},
                    5: {"Front": "E", "Audio": "hello[sound:a.mp3]"},
                    6: {"Front": "F", "Audio": "<div>hi</div>[sound:human.mp3][sound:other.mp3]"},
                    7: {"Front": "G", "Audio": "  hello  "},
                },
            )
            questions = []

            def record_question(_parent, title, text, *_args, **_kwargs):
                questions.append((title, text))
                return tts_tab.QMessageBox.StandardButton.Yes

            tasks = []

            def spawn(target, ok, fail):
                t = audio_suite._ManualTask(target)
                t.finished_ok.connect(ok)
                t.failed.connect(fail)
                t.start()
                tasks.append(t)
                return t

            now_mono = [1000.0]

            def advance_shot(ms, fn):
                if ms > 0:
                    now_mono[0] += ms / 1000.0
                fn()

            with (
                patch.object(manager, "USER_FILES_DIR", tmp),
                patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                patch.object(tts_tab, "mw", types.SimpleNamespace(col=col, reset=lambda: None)),
                patch.object(tts_tab.time, "monotonic", side_effect=lambda: now_mono[0]),
                patch.object(tts_tab.QTimer, "singleShot", side_effect=advance_shot),
                patch.object(tts_tab, "_task", side_effect=spawn),
                patch.object(tts_tab, "showInfo"),
                patch.object(tts_tab, "showWarning"),
                patch.object(tts_tab.QMessageBox, "question", side_effect=record_question),
                patch.object(tts_tab, "create_provider") as cp,
            ):
                cp.return_value.generate.return_value = b"NEW-MP3"
                cfg = manager.ConfigManager()
                audio, rev = cfg.get_audio_snapshot()
                pid = next(iter(audio["profiles"]))
                prof = audio["profiles"][pid]
                prof["provider"] = "breeze_gradio"
                prof["source_field"] = "Front"
                prof["destination_field"] = "Audio"
                prof["provider_configs"]["breeze_gradio"]["voices"][0].update(
                    enabled=True, voice="registered:us_female__Emma", name="Warm — Emma"
                )
                cfg.replace_audio(audio, expected_revision=rev)

                parent = tts_tab.QWidget()
                parent.generate_button = tts_tab.QPushButton("Gen")
                tab = tts_tab.TTSTab(parent=parent, note_ids=[1])
                parent.tab_widget = types.SimpleNamespace(currentWidget=lambda: tab)
                tasks.pop(0).resolve_ok(audio_suite._make_studio_voices())

                self.assertEqual(tab.replace_check._text, "Replace existing audio")

                # Single note, Replace OFF, src != dst -> NO confirmation dialog
                tab.replace_check.setChecked(False)
                tab.on_generate_tts()
                self.assertEqual(questions, [])

                # Single note, Replace ON, src != dst -> MUST show Confirm Audio warning all sources
                tab.replace_check.setChecked(True)
                tab.on_generate_tts()
                self.assertEqual(len(questions), 1)
                self.assertEqual(questions[0][0], "Confirm Audio")
                self.assertIn("human recordings", questions[0][1])
                tasks.pop(0).resolve_ok(b"NEW-MP3")

                warnings = []
                # Batch D01 exact whitespace/HTML preservation across all 3 TTS providers
                for provider_name in ("breeze_gradio", "kokoro_gradio", "edge_tts"):
                    tab._draft["provider"] = provider_name
                    if provider_name == "kokoro_gradio":
                        tab._probe_state = "ready"
                        tab._available = ["af_heart"]
                        tab._draft["provider_configs"]["kokoro_gradio"]["voices"][0].update(enabled=True, voice="af_heart")
                        for slot in tab._draft["provider_configs"]["kokoro_gradio"]["voices"][1:]:
                            slot["enabled"] = False
                    elif provider_name == "edge_tts":
                        tab._edge_state = "ready"
                        tab._edge_cache = {("en", "Female"): ["en-US-AriaNeural"]}
                        tab._draft["provider_configs"]["edge_tts"]["language_code"] = "en"
                        tab._draft["provider_configs"]["edge_tts"]["voices"][0].update(
                            enabled=True, gender="Female", voice="en-US-AriaNeural"
                        )
                        for slot in tab._draft["provider_configs"]["edge_tts"]["voices"][1:]:
                            slot["enabled"] = False
                    tab._apply_draft()
                    tasks.clear()  # discard any probe task triggered by _apply_draft
                    if provider_name == "kokoro_gradio":
                        tab._probe_state = "ready"
                        tab._available = ["af_heart"]
                    elif provider_name == "edge_tts":
                        tab._edge_state = "ready"
                        tab._edge_cache = {("en", "Female"): ["en-US-AriaNeural"]}
                    col.notes = {
                        1: {"Front": "A", "Audio": "[sound:a.mp3]"},
                        2: {"Front": "B", "Audio": "  [sound:a.mp3]"},
                        3: {"Front": "C", "Audio": "\n[sound:a.mp3] "},
                        4: {"Front": "D", "Audio": "  hello  [sound:a.mp3]"},
                        5: {"Front": "E", "Audio": "hello[sound:a.mp3]"},
                        6: {"Front": "F", "Audio": "<div>hi</div>[sound:human.mp3][sound:other.mp3]"},
                        7: {"Front": "G", "Audio": "  hello  "},
                    }
                    tab.note_ids = [1, 2, 3, 4, 5, 6, 7]
                    tab.on_generate_tts()
                    while tab._running and tasks:
                        tasks.pop(0).resolve_ok(b"NEW-MP3")

                    idx_base = len(col.media.writes) - 7
                    tags = [f"[sound:{name}]" for name in col.media.writes[idx_base:]]
                    self.assertEqual(col.notes[1]["Audio"], tags[0])
                    self.assertEqual(col.notes[2]["Audio"], "  " + tags[1])
                    self.assertEqual(col.notes[3]["Audio"], "\n " + tags[2])
                    self.assertEqual(col.notes[4]["Audio"], "  hello  " + tags[3])
                    self.assertEqual(col.notes[5]["Audio"], "hello " + tags[4])
                    self.assertEqual(col.notes[6]["Audio"], "<div>hi</div> " + tags[5])
                    # Note 7 had no old audio -> keeps (original + " " + tag).strip()
                    self.assertEqual(col.notes[7]["Audio"], "hello   " + tags[6])

            # Legacy provenance file untouched and human.mp3 kept on disk
            self.assertEqual(legacy_prov.read_bytes(), legacy_bytes)
            self.assertTrue(Path(media_dir, "human.mp3").exists())

    @unittest.skipUnless(_HAS_ANKI_AND_QT, "Requires real Anki Collection + PyQt6")
    def test_v01_real_anki_collection_replace_all_sources_and_single_step_undo(self):
        with _real_anki_and_qt_env():
            from anki.collection import Collection
            from ainotepro.ui import tts_tab
            return self._run_v01_real_anki(Collection, tts_tab)

    def _run_v01_real_anki(self, Collection, tts_tab):

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            col_path = os.path.join(tmp, "collection.anki2")
            col = Collection(col_path)
            try:
                model = col.models.by_name("Basic")
                n1 = col.new_note(model)
                n1["Front"] = "Card One"
                n1["Back"] = "Keep <b>HTML</b> [sound:human.mp3]"
                col.add_note(n1, 1)

                fake_mw = types.SimpleNamespace(col=col, reset=lambda: None)
                prompts = []

                def accept_prompt(_parent, title, text, *_a, **_kw):
                    prompts.append((title, text))
                    return tts_tab.QMessageBox.StandardButton.Yes

                tasks = []

                def spawn(target, ok, fail):
                    t = types.SimpleNamespace(
                        target=target,
                        _ok=ok,
                        _fail=fail,
                    )
                    tasks.append(t)
                    return t

                with (
                    patch.object(tts_tab, "mw", fake_mw),
                    patch("ainotepro.core.utils.mw", fake_mw),
                    patch.object(manager, "USER_FILES_DIR", tmp),
                    patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                    patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                    patch.object(tts_tab, "showInfo"),
                    patch.object(tts_tab, "showWarning"),
                    patch.object(tts_tab.QMessageBox, "question", side_effect=accept_prompt),
                    patch.object(tts_tab, "_task", side_effect=spawn),
                    patch.object(tts_tab, "create_provider") as cp,
                ):
                    cp.return_value.generate.return_value = _valid_mp3()
                    cfg = manager.ConfigManager()
                    audio, rev = cfg.get_audio_snapshot()
                    pid = next(iter(audio["profiles"]))
                    prof = audio["profiles"][pid]
                    prof["provider"] = "kokoro_gradio"
                    prof["source_field"] = "Front"
                    prof["destination_field"] = "Back"
                    prof["provider_configs"]["kokoro_gradio"]["voices"][0].update(enabled=True, voice="af_heart")
                    cfg.replace_audio(audio, expected_revision=rev)

                    parent = QWidget()
                    parent.generate_button = QPushButton("Generate")
                    tab = tts_tab.TTSTab(parent=parent, note_ids=[n1.id])
                    parent.tab_widget = types.SimpleNamespace(currentWidget=lambda: tab)
                    # Resolve initial Kokoro probe
                    tasks.pop(0)._ok(["af_heart"])

                    self.assertEqual(tab.replace_check.text(), "Replace existing audio")
                    tab.replace_check.setChecked(True)
                    tab.on_generate_tts()
                    self.assertEqual(len(prompts), 1)
                    self.assertIn("human recordings", prompts[0][1])

                    while tab._running:
                        app.processEvents()
                        if tasks:
                            cur = tasks.pop(0)
                            cur._ok(cur.target())
                    app.processEvents()

                    updated = col.get_note(n1.id)["Back"]
                    self.assertNotIn("human.mp3", updated)
                    self.assertRegex(updated, r"^Keep <b>HTML</b> \[sound:.*\.mp3\]$")
                    self.assertEqual(tab._results, {"success": 1})
                    col.undo()
                    self.assertEqual(col.get_note(n1.id)["Back"], "Keep <b>HTML</b> [sound:human.mp3]")
                    tab.close()
                    app.processEvents()
            finally:
                col.close()


@unittest.skipUnless(_HAS_REQUESTS, "Requires requests")
class V02KokoroSingleOutputTests(unittest.TestCase):
    def test_kokoro_shape_validation_and_single_download_only(self):
        mp3_a = _valid_mp3(extra_bytes=200)
        with self.assertRaisesRegex(KokoroValidationError, "three outputs"):
            KokoroGradioProvider._read_outputs("http://127.0.0.1:7860", [{"url": "/gradio_api/file=/tmp/a.mp3"}, "Done"], time.monotonic() + 5)
        with self.assertRaisesRegex(KokoroValidationError, "status output"):
            KokoroGradioProvider._read_outputs("http://127.0.0.1:7860", [{"url": "/gradio_api/file=/tmp/a.mp3"}, None, 404], time.monotonic() + 5)

        hits = []
        second_variants = [
            None,
            "",
            {"url": "http://192.0.2.99/evil.mp3"},
            {"url": "/gradio_api/file=/tmp/different.mp3"},
            {"unexpected": [1, 2, 3]},
        ]
        state = {"idx": 0, "mode": "ok"}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.dumps({"event_id": "k1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                hits.append(self.path)
                if self.path.startswith("/gradio_api/call/synthesize/k1"):
                    first = {"url": "/gradio_api/file=/tmp/good.mp3"} if state["mode"] == "ok" else {"url": "https://evil.example/a.mp3"}
                    second = second_variants[state["idx"]] if state["mode"] == "ok" else {"url": "/gradio_api/file=/tmp/good.mp3"}
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(f"event: complete\ndata: {json.dumps([first, second, 'ok'])}\n\n".encode())
                elif self.path.endswith("good.mp3"):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(mp3_a)))
                    self.end_headers()
                    self.wfile.write(mp3_a)
                else:
                    raise AssertionError(f"Second output requested unexpectedly: {self.path}")

        server, base = _start_server(Handler)
        try:
            for idx in range(len(second_variants)):
                state.update(idx=idx, mode="ok")
                hits.clear()
                data = KokoroGradioProvider().generate("Hello", {"base_url": base, "voice": "af_heart", "speed": 1.0})
                self.assertEqual(data, mp3_a)
                self.assertEqual([h for h in hits if h.startswith("/gradio_api/file=")], ["/gradio_api/file=/tmp/good.mp3"])

            state["mode"] = "bad_first"
            hits.clear()
            with self.assertRaises(KokoroValidationError):
                KokoroGradioProvider().generate("Hello", {"base_url": base, "voice": "af_heart", "speed": 1.0})
            self.assertEqual([h for h in hits if h.startswith("/gradio_api/file=")], [])
        finally:
            server.shutdown()
            server.server_close()


class V03EdgeCooldownTests(unittest.TestCase):
    def _make_stub_edge_tab(self, tmp, notes, replace=False):
        from tests import test_audio_studio_ui_and_batch as audio_suite

        if not audio_suite._STUBBED:
            self.skipTest("Edge cooldown clock/timer injection test uses headless stub tts_tab")
        tts_tab = audio_suite.tts_tab
        media_dir = os.path.join(tmp, "media")
        os.makedirs(media_dir, exist_ok=True)
        col = audio_suite._FakeCollection(media_dir, notes)
        return tts_tab, col, audio_suite

    def test_edge_100_percent_skip_zero_cooldown_non_recursive(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes = {}
            for i in range(1, 201):
                if i % 3 == 0:
                    notes[i] = {"Front": "", "Audio": ""}
                elif i % 3 == 1:
                    notes[i] = {"Front": "Hello", "Audio": "[sound:old.mp3]"}
                else:
                    notes[i] = {"Front": "OnlyFront"}  # missing Audio dst -> skipped_invalid_fields
            tts_tab, col, audio_suite = self._make_stub_edge_tab(tmp, notes)
            delays = []
            scheduled = []

            def record_shot(ms, fn):
                delays.append(ms)
                scheduled.append(fn)

            tasks = []

            def spawn(target, ok, fail):
                t = audio_suite._ManualTask(target)
                t.finished_ok.connect(ok)
                t.failed.connect(fail)
                t.start()
                tasks.append(t)
                return t

            with (
                patch.object(manager, "USER_FILES_DIR", tmp),
                patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                patch.object(tts_tab, "mw", types.SimpleNamespace(col=col, reset=lambda: None)),
                patch.object(tts_tab, "_task", side_effect=spawn),
                patch.object(tts_tab, "showInfo"),
                patch.object(tts_tab, "showWarning"),
                patch.object(tts_tab.QMessageBox, "question", return_value=tts_tab.QMessageBox.StandardButton.Yes),
                patch.object(tts_tab.QTimer, "singleShot", side_effect=record_shot),
                patch.object(tts_tab, "create_provider") as cp,
            ):
                cfg = manager.ConfigManager()
                audio, rev = cfg.get_audio_snapshot()
                pid = next(iter(audio["profiles"]))
                prof = audio["profiles"][pid]
                prof["provider"] = "edge_tts"
                prof["source_field"] = "Front"
                prof["destination_field"] = "Audio"
                prof["provider_configs"]["edge_tts"]["language_code"] = "en"
                prof["provider_configs"]["edge_tts"]["voices"][0].update(
                    enabled=True, gender="Female", voice="en-US-AriaNeural"
                )
                cfg.replace_audio(audio, expected_revision=rev)

                parent = tts_tab.QWidget()
                parent.generate_button = tts_tab.QPushButton("Gen")
                tab = tts_tab.TTSTab(parent=parent, note_ids=list(range(1, 201)))
                parent.tab_widget = types.SimpleNamespace(currentWidget=lambda: tab)
                tab._edge_state = "ready"
                tab._edge_cache = {("en", "Female"): ["en-US-AriaNeural"]}
                tab.replace_check.setChecked(False)
                # Keep note 2 valid for note-type preflight by putting Audio field empty? Wait: note-type preflight checks fields exist!
                # So put empty Audio on every note 2 and test empty source / existing audio only (all valid Edge skip reasons).
                for i in range(2, 201, 3):
                    col.notes[i] = {"Front": "   [sound:tag_only.mp3]", "Audio": ""}
                tab.on_generate_tts()
                while scheduled:
                    fn = scheduled.pop(0)
                    fn()
                self.assertEqual(cp.call_count, 0)
                self.assertTrue(all(d == 0 for d in delays))
                self.assertFalse(tab._running)
                self.assertEqual(
                    tab._results.get("skipped_empty", 0) + tab._results.get("skipped_existing_audio", 0),
                    200,
                )

    def test_edge_monotonic_cooldown_early_wakeup_and_cooldown_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes = {
                1: {"Front": "One", "Audio": ""},
                2: {"Front": "", "Audio": ""},  # skip
                3: {"Front": "Three", "Audio": ""},
                4: {"Front": "Four", "Audio": ""},
            }
            tts_tab, col, audio_suite = self._make_stub_edge_tab(tmp, notes)
            now = [100.0]
            timer_queue = []
            tasks = []

            def fake_shot(ms, fn):
                timer_queue.append((ms, fn))

            def spawn(target, ok, fail):
                t = audio_suite._ManualTask(target)
                t.finished_ok.connect(ok)
                t.failed.connect(fail)
                t.start()
                tasks.append(t)
                return t

            with (
                patch.object(manager, "USER_FILES_DIR", tmp),
                patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                patch.object(tts_tab, "mw", types.SimpleNamespace(col=col, reset=lambda: None)),
                patch.object(tts_tab.time, "monotonic", side_effect=lambda: now[0]),
                patch.object(tts_tab.QTimer, "singleShot", side_effect=fake_shot),
                patch.object(tts_tab, "_task", side_effect=spawn),
                patch.object(tts_tab, "showInfo"),
                patch.object(tts_tab, "showWarning"),
                patch.object(tts_tab.QMessageBox, "question", return_value=tts_tab.QMessageBox.StandardButton.Yes),
            ):
                cfg = manager.ConfigManager()
                audio, rev = cfg.get_audio_snapshot()
                pid = next(iter(audio["profiles"]))
                prof = audio["profiles"][pid]
                prof["provider"] = "edge_tts"
                prof["source_field"] = "Front"
                prof["destination_field"] = "Audio"
                prof["provider_configs"]["edge_tts"]["language_code"] = "en"
                prof["provider_configs"]["edge_tts"]["voices"][0].update(
                    enabled=True, gender="Female", voice="en-US-AriaNeural"
                )
                cfg.replace_audio(audio, expected_revision=rev)

                parent = tts_tab.QWidget()
                parent.generate_button = tts_tab.QPushButton("Gen")
                tab = tts_tab.TTSTab(parent=parent, note_ids=[1, 2, 3, 4])
                parent.tab_widget = types.SimpleNamespace(currentWidget=lambda: tab)
                tasks.clear()  # discard initial Edge voice list task
                tab._edge_state = "ready"
                tab._edge_cache = {("en", "Female"): ["en-US-AriaNeural"]}

                # Run 1: Mixed batch [req1, skip2, req3, req4], with early timer wakeup on req3
                tab.note_ids = [1, 2, 3]
                tab.on_generate_tts()
                self.assertEqual(len(tasks), 1)
                dispatch_times = [now[0]]
                now[0] = 100.05  # Edge req 1 finishes at 100.05 -> next_allowed = 100.55
                tasks.pop(0).resolve_ok(b"EDGE1")

                # _advance scheduled 0ms for note 2 (skip)
                ms, fn = timer_queue.pop(0)
                self.assertEqual(ms, 0)
                fn()
                # Note 2 skipped -> _advance scheduled 0ms for note 3
                ms, fn = timer_queue.pop(0)
                self.assertEqual(ms, 0)
                fn()
                # Note 3 needs cooldown (~500ms)! Still no second worker started yet
                self.assertEqual(len(tasks), 0)
                ms, fn_req3 = timer_queue.pop(0)
                self.assertGreaterEqual(ms, 499)

                # Simulate early OS timer wakeup after only 300ms (now=100.35 < 100.55)
                now[0] = 100.35
                fn_req3()
                self.assertEqual(len(tasks), 0)  # MUST NOT dispatch early!
                ms2, fn_req3_retry = timer_queue.pop(0)
                self.assertGreaterEqual(ms2, 199)

                # Remaining cooldown elapses (now=100.55) -> dispatches req3!
                now[0] = 100.55
                fn_req3_retry()
                self.assertEqual(len(tasks), 1)
                dispatch_times.append(now[0])
                self.assertGreaterEqual(dispatch_times[1] - dispatch_times[0], 0.5)

                # Finish last item -> 0ms tail wait!
                tasks.pop(0).resolve_ok(b"EDGE3")
                ms_end, fn_end = timer_queue.pop(0)
                self.assertEqual(ms_end, 0)
                fn_end()
                self.assertFalse(tab._running)
                self.assertEqual(tab._results, {"success": 2, "skipped_empty": 1})

                # Run 2: Cancel DURING cooldown wait settles immediately; late timer is no-op!
                timer_queue.clear()
                tasks.clear()
                col.notes = {1: {"Front": "One", "Audio": ""}, 2: {"Front": "Two", "Audio": ""}}
                tab.note_ids = [1, 2]
                now[0] = 200.0
                tab.on_generate_tts()
                self.assertEqual(len(tasks), 1)
                tasks.pop(0).resolve_ok(b"EDGE1")
                ms, fn = timer_queue.pop(0)
                self.assertEqual(ms, 0)
                fn()
                # Now note 2 is pending in cooldown
                self.assertEqual(len(tasks), 0)
                ms, late_timer_fn = timer_queue.pop(0)
                self.assertEqual(ms, 500)
                tab.request_cancel()
                self.assertFalse(tab._running)
                self.assertEqual(tab._results, {"success": 1, "cancelled": 1})
                # Late timer fires afterwards -> strict no-op
                now[0] = 201.0
                late_timer_fn()
                self.assertEqual(len(tasks), 0)
                self.assertEqual(tab._results, {"success": 1, "cancelled": 1})


class V04DebugFreezeAndConfigTrimTests(unittest.TestCase):
    def test_debug_enabled_frozen_bool_and_ignores_stale_debug_logging(self):
        with patch.object(manager.ConfigManager, "read_debug_logging", return_value=False) as rd:
            self.assertFalse(_diagnostics.debug_enabled({"debug_logging": True}))
            self.assertEqual(rd.call_count, 1)
            self.assertFalse(_diagnostics.debug_enabled({"_debug_logging": "true", "debug_logging": True}))
            self.assertEqual(rd.call_count, 2)
            self.assertTrue(_diagnostics.debug_enabled({"_debug_logging": True, "debug_logging": False}))
            self.assertEqual(rd.call_count, 2)  # Frozen key does NOT re-read disk

    @unittest.skipUnless(_HAS_ANKI_AND_QT, "Requires real PyQt6 for TextTab UI")
    def test_p06_batch_freeze_and_p13_config_read_counts(self):
        with _real_anki_and_qt_env():
            import io
            from contextlib import redirect_stdout
            from ainotepro.ui import text_tab
            return self._run_p06_p13_real_qt(io, redirect_stdout, text_tab)

    def _run_p06_p13_real_qt(self, io, redirect_stdout, text_tab):

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(manager, "USER_FILES_DIR", tmp),
                patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                patch.object(text_tab, "USER_CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                patch.object(text_tab, "PROMPT_DIR", os.path.join(tmp, "gen_text")),
                patch.object(text_tab, "PROMPT_FILE", os.path.join(tmp, "gen_text", "prompt.json")),
            ):
                cfg = manager.ConfigManager()
                cfg.set_provider_config("text", "openai", {
                    "chat_endpoint": "https://example.test/v1/chat/completions",
                    "api_key": "k",
                    "model": "gpt-4o-mini",
                    "temperature": 0.5,
                })

                fake_col = types.SimpleNamespace(
                    db=object(),
                    get_note=lambda nid: types.SimpleNamespace(
                        __getitem__=lambda _s, k: f"text-{nid}" if k == "Front" else "",
                        __setitem__=lambda *_a: None,
                        __contains__=lambda _s, k: k in {"Front", "Back"},
                        note_type=lambda: {"id": 1, "flds": [{"name": "Front"}, {"name": "Back"}]},
                    ),
                )
                fake_mw = types.SimpleNamespace(col=fake_col, reset=lambda: None)
                with (
                    patch.object(text_tab, "mw", fake_mw),
                    patch.object(manager.ConfigManager, "get_all", wraps=cfg.get_all) as get_all_spy,
                    patch.object(manager.ConfigManager, "schema_model_state", wraps=cfg.schema_model_state) as schema_spy,
                ):
                    tab = text_tab.TextTab(note_ids=[1, 2, 3])
                    self.assertEqual(get_all_spy.call_count, 0)
                    # __init__ calls _populate_provider_cfg once -> <= 1 schema_model_state
                    self.assertLessEqual(schema_spy.call_count, 1)

                    get_all_spy.reset_mock()
                    schema_spy.reset_mock()
                    self.assertTrue(tab._save_current_provider_config())
                    self.assertEqual(get_all_spy.call_count, 0)
                    self.assertEqual(schema_spy.call_count, 0)

                    schema_spy.reset_mock()
                    self.assertTrue(tab._model_selection_changed())
                    self.assertEqual(schema_spy.call_count, 1)
                    self.assertEqual(get_all_spy.call_count, 0)

                    tab.close()
                    tab.deleteLater()
                    app.processEvents()

                # Verify mid-batch debug_logging freeze (1 read at batch start, changes take effect next batch)
                class _FakeResp:
                    def __init__(self, use_schema=False):
                        self.status_code = 200
                        self._use_schema = use_schema
                    def raise_for_status(self): pass
                    def iter_content(self, chunk_size=1):
                        content = '{"content":"ans"}' if self._use_schema else "ans"
                        yield ("data: " + json.dumps({"choices": [{"delta": {"content": content}, "finish_reason": "stop"}]}) + "\n\ndata: [DONE]\n\n").encode("utf-8")
                    def close(self): pass

                notes_data = {i: {"Front": f"src-{i}", "Back": ""} for i in (1, 2)}

                class _Col:
                    db = object()
                    def get_note(self, nid):
                        d = notes_data[nid]
                        class N(dict):
                            id = nid
                            def note_type(self): return {"id": 1, "flds": [{"name": "Front"}, {"name": "Back"}]}
                        return N(d)

                fake_col2 = _Col()
                fake_mw2 = types.SimpleNamespace(col=fake_col2, reset=lambda: None)
                cfg.set_debug_logging(False)
                other_cfg = manager.ConfigManager()
                buf = io.StringIO()
                post_count = [0]
                captured_requests = []

                def post_side(*_a, **_kw):
                    post_count[0] += 1
                    payload = dict(_kw.get("json") or {})
                    captured_requests.append((_a[0] if _a else _kw.get("url", ""), payload))
                    if post_count[0] == 1:
                        other_cfg.set_debug_logging(True)  # Modified mid-batch!
                    return _FakeResp(use_schema=("response_format" in payload))

                with (
                    patch.object(text_tab, "mw", fake_mw2),
                    patch.object(text_tab, "showInfo"),
                    patch.object(text_tab, "showWarning"),
                    patch.object(text_tab.QMessageBox, "question", return_value=text_tab.QMessageBox.StandardButton.Yes),
                    patch.object(text_tab, "update_field_content", side_effect=lambda n, f, v: notes_data[n.id].__setitem__(f, v)),
                    patch.object(manager.ConfigManager, "read_debug_logging", wraps=manager.ConfigManager.read_debug_logging) as dbg_spy,
                    patch("ainotepro.services.text.openai_text.requests.post", side_effect=post_side),
                    redirect_stdout(buf),
                ):
                    tab2 = text_tab.TextTab(note_ids=[1, 2])
                    tab2._collection_hooks_available = True
                    tab2.prompt_edit.setPlainText("{Source}")
                    tab2.source_field_combo.clear(); tab2.source_field_combo.addItem("Front")
                    tab2.destination_field_combo.clear(); tab2.destination_field_combo.addItem("Back")
                    tab2.on_generate_text()
                    while tab2._generation_active:
                        app.processEvents()
                        time.sleep(0.005)
                    app.processEvents()
                    self.assertEqual(dbg_spy.call_count, 1)
                    # Batch 1 stayed Debug=False even after note 1 set True on disk
                    self.assertNotIn("request-body", buf.getvalue())

                    # Batch 2 reads disk again and sees True
                    dbg_spy.reset_mock()
                    tab2.on_generate_text()
                    while tab2._generation_active:
                        app.processEvents()
                        time.sleep(0.005)
                    app.processEvents()
                    self.assertEqual(dbg_spy.call_count, 1)
                    self.assertIn("request-body", buf.getvalue())

                    # F05-R1 / F05-R2: Real on_generate_text saves first, then reads authoritative
                    # schema_model_state ONCE (preventing stale Schema requests after endpoint/external writes).
                    ep_a = "https://example.test/v1/chat/completions"
                    ep_b = "https://other-window.example.test/v1/chat/completions"
                    ep_alt = "https://alt.example.test/v1/chat/completions"
                    cfg.set_schema_model_state("openai", {"chat_endpoint": ep_a}, "gpt-4o-mini", enabled=True, verified=True)
                    tab2.json_schema_checkbox.blockSignals(True)
                    tab2.json_schema_checkbox.setChecked(True)
                    tab2.json_schema_checkbox.blockSignals(False)

                    captured_requests.clear()
                    with patch.object(manager.ConfigManager, "schema_model_state", wraps=cfg.schema_model_state) as schema_gen_spy:
                        # 1) Verified Schema On + unchanged Model/Endpoint -> 1 read, response_format sent
                        tab2.on_generate_text()
                        while tab2._generation_active:
                            app.processEvents()
                            time.sleep(0.005)
                        app.processEvents()
                        self.assertEqual(schema_gen_spy.call_count, 1)
                        self.assertEqual(len(captured_requests), 2)
                        self.assertIn("response_format", captured_requests[-1][1])
                        self.assertEqual(captured_requests[-1][1]["response_format"]["type"], "json_schema")

                        # 2) Other ConfigManager writes Endpoint B to disk while tab2 still shows Endpoint A & checked box.
                        # Save in tab2 overwrites disk endpoint back to A and invalidates schema BEFORE schema_model_state read!
                        other_cfg.set_provider_config("text", "openai", {
                            "chat_endpoint": ep_b,
                            "api_key": "k",
                            "model": "gpt-4o-mini",
                            "temperature": 0.5,
                        })
                        schema_gen_spy.reset_mock()
                        captured_requests.clear()
                        tab2.on_generate_text()
                        while tab2._generation_active:
                            app.processEvents()
                            time.sleep(0.005)
                        app.processEvents()
                        self.assertEqual(schema_gen_spy.call_count, 1)
                        self.assertFalse(tab2.json_schema_checkbox.isChecked())
                        self.assertEqual(len(captured_requests), 2)
                        self.assertTrue(all("response_format" not in req_body for _url, req_body in captured_requests))

                        # 3) Local unsaved Endpoint edit before Generate invalidates Schema on save -> 1 read, NO response_format
                        cfg.set_schema_model_state("openai", {"chat_endpoint": ep_a}, "gpt-4o-mini", enabled=True, verified=True)
                        tab2.json_schema_checkbox.blockSignals(True)
                        tab2.json_schema_checkbox.setChecked(True)
                        tab2.json_schema_checkbox.blockSignals(False)
                        tab2.base_url_edit.setText(ep_alt)
                        schema_gen_spy.reset_mock()
                        captured_requests.clear()
                        tab2.on_generate_text()
                        while tab2._generation_active:
                            app.processEvents()
                            time.sleep(0.005)
                        app.processEvents()
                        self.assertEqual(schema_gen_spy.call_count, 1)
                        self.assertFalse(tab2.json_schema_checkbox.isChecked())
                        self.assertEqual(len(captured_requests), 2)
                        self.assertEqual(captured_requests[-1][0], ep_alt)
                        self.assertTrue(all("response_format" not in req_body for _url, req_body in captured_requests))

                        # 4) Switch model cleanly -> 1 read for newly selected model, NO response_format
                        schema_gen_spy.reset_mock()
                        captured_requests.clear()
                        tab2.model_combo.setEditText("gpt-4.1-mini")
                        tab2.on_generate_text()
                        while tab2._generation_active:
                            app.processEvents()
                            time.sleep(0.005)
                        app.processEvents()
                        self.assertEqual(schema_gen_spy.call_count, 1)
                        self.assertEqual(schema_gen_spy.call_args[0][2], "gpt-4.1-mini")
                        self.assertTrue(all("response_format" not in req_body for _url, req_body in captured_requests))

                    # 5) Config read or save failure -> zero Provider requests
                    prev_post = post_count[0]
                    with patch.object(manager.ConfigManager, "schema_model_state", side_effect=OSError("disk err")):
                        tab2.on_generate_text()
                    self.assertEqual(post_count[0], prev_post)
                    self.assertFalse(tab2._generation_active)

                    with patch.object(tab2.cfg, "set_provider_config", side_effect=OSError("save err")):
                        tab2.on_generate_text()
                    self.assertEqual(post_count[0], prev_post)
                    self.assertFalse(tab2._generation_active)

                    tab2.close()
                    tab2.deleteLater()
                    app.processEvents()


class V05OcrOnDemandTests(unittest.TestCase):
    @unittest.skipUnless(_HAS_ANKI_AND_QT, "Requires PyQt6 for TextTab/GenerationWorker")
    def test_extract_image_reference_unquoted_regex_and_security(self):
        with _real_anki_and_qt_env():
            from ainotepro.ui import text_tab
            return self._run_extract_image_ref(text_tab)

    def _run_extract_image_ref(self, text_tab):

        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "media")
            os.makedirs(media_dir, exist_ok=True)
            real_media = os.path.realpath(media_dir)
            owner = types.SimpleNamespace(_frozen_ocr_media_root=real_media)

            ref, err = text_tab.TextTab._extract_image_reference(owner, '<img src=sample.png> <b>text</b>')
            self.assertIsNone(err)
            self.assertIsInstance(ref, dict)
            self.assertEqual(ref["kind"], "local_media_image")
            self.assertEqual(ref["media_root"], real_media)

            data_ref, err = text_tab.TextTab._extract_image_reference(owner, '<IMG SRC="a.png">')
            self.assertIsNone(err)
            self.assertEqual(data_ref["raw_src"], "a.png")

            uri, err = text_tab.TextTab._extract_image_reference(owner, '<img src="data:image/png;base64,AAAA">')
            self.assertIsNone(err)
            self.assertEqual(uri, "data:image/png;base64,AAAA")

            for bad_html in (
                '<img src="https://example.com/pic.png">',
                '<img src="http://example.com/pic.png">',
                '<img src="../outside.png">',
                '<img src="file://attacker.example/secret.png">',
                '<img src="\\\\server\\share\\x.png">',
                '<img src="bad%0A.png">',
                '<img src="bad%0D.png">',
                '<img src="bad%09.png">',
                '<img src="bad%7F.png">',
                '<img src="bad%00.png">',
                '<img src="%5C%5Cserver%5Cshare%5Ca.png">',
                '<img src="%2F%2Fserver%2Fshare%2Fa.png">',
                '<img src="file://localhost/%5C%5C%3F%5CC%3A%5Cx.png">',
                '<img src="">',
                'no image tag',
            ):
                ref, err = text_tab.TextTab._extract_image_reference(owner, bad_html)
                self.assertIsNone(ref, f"Should reject: {bad_html}")
                self.assertIsInstance(err, str)
                self.assertNotIn(real_media, err)

    @unittest.skipUnless(_HAS_ANKI_AND_QT, "Requires PyQt6 for TextTab/GenerationWorker")
    def test_worker_on_demand_read_missing_fifo_symlink_and_cancel(self):
        with _real_anki_and_qt_env():
            from ainotepro.ui import text_tab
            return self._run_worker_on_demand(text_tab)

    def _run_worker_on_demand(self, text_tab):

        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "media")
            os.makedirs(media_dir, exist_ok=True)
            real_media = os.path.realpath(media_dir)

            img_ok = os.path.join(media_dir, "ok.png")
            img_del = os.path.join(media_dir, "deleted.png")
            outside = os.path.join(tmp, "secret.png")
            Path(img_ok).write_bytes(b"\x89PNG\r\n\x1a\nOLD")
            Path(img_del).write_bytes(b"\x89PNG\r\n\x1a\nTEMP")
            Path(outside).write_bytes(b"SECRET")

            # Static prep BEFORE delete/modify succeeds without reading files
            owner = types.SimpleNamespace(_frozen_ocr_media_root=real_media)
            ref_ok, _ = text_tab.TextTab._extract_image_reference(owner, '<img src=sample_ok.png>')
            # Use exact file names:
            ref_ok, _ = text_tab.TextTab._extract_image_reference(owner, '<img src=ok.png>')
            ref_del, _ = text_tab.TextTab._extract_image_reference(owner, '<img src="deleted.png">')

            # Modify ok.png on disk and delete deleted.png after prep (D04)
            Path(img_ok).write_bytes(b"\x89PNG\r\n\x1a\nUPDATED")
            os.unlink(img_del)

            seen_images = []
            gate = BatchRequestGate()

            class VisionProvider:
                def generate_image_response(self, image_ref, prompt, cfg):
                    if not cfg["_request_gate"].try_start(cfg["_request_register"]):
                        raise ProviderRequestError("cancelled", None, "", "cancelled")
                    seen_images.append((prompt, image_ref))
                    return TextResponse("ocr-ok", True, "normal")

            items = [(1, (ref_del, "p1")), (2, (ref_ok, "p2"))]

            # Also add POSIX mkfifo and symlink escape if supported
            if os.name == "posix":
                fifo_path = os.path.join(media_dir, "pipe.png")
                os.mkfifo(fifo_path)
                ref_fifo, _ = text_tab.TextTab._extract_image_reference(owner, '<img src="pipe.png">')
                items.append((3, (ref_fifo, "p3")))

                link_path = os.path.join(media_dir, "link.png")
                os.symlink(outside, link_path)
                # Static prep catches realpath escape outside media_root; test worker direct link inside too
                inside_target = os.path.join(media_dir, "target.png")
                Path(inside_target).write_bytes(b"PNG")
                inside_link = os.path.join(media_dir, "inside_link.png")
                os.symlink(inside_target, inside_link)
                ref_inlink, _ = text_tab.TextTab._extract_image_reference(owner, '<img src="inside_link.png">')
                items.append((4, (ref_inlink, "p4")))

            # Add trailing item that should NOT be read when cancelled
            img_after_cancel = os.path.join(media_dir, "after_cancel.png")
            Path(img_after_cancel).write_bytes(b"AFTER")
            ref_cancel, _ = text_tab.TextTab._extract_image_reference(owner, '<img src="after_cancel.png">')
            items.append((5, (ref_cancel, "p5")))

            worker = text_tab.GenerationWorker({
                "items": items[:-1],
                "provider": VisionProvider(),
                "prompt_tpl": "{Source}",
                "dst": "Back",
                "base_cfg": {"preserve_output": True},
                "mode": "ocr",
                "gate": gate,
            })
            results = []
            worker.resultReady.connect(results.append)
            t0 = time.monotonic()
            worker.run()
            self.assertLess(time.monotonic() - t0, 2.0)  # POSIX FIFO did not block!

            by_id = {nid: val for nid, _dst, val in results}
            self.assertTrue(by_id[1].startswith("[Error] Image file not found"))
            self.assertNotIn(real_media, by_id[1])
            self.assertEqual(by_id[2], "ocr-ok")
            self.assertEqual(len(seen_images), 1)
            import base64
            expected_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nUPDATED").decode("ascii")
            self.assertEqual(seen_images[0][1], f"data:image/png;base64,{expected_b64}")
            if os.name == "posix":
                self.assertTrue(by_id[3].startswith("[Error] Refusing to read a non-regular image file"))
                self.assertTrue(by_id[4].startswith("[Error] Refusing to read"))

            # Pre-cancelled gate never opens item 5 image
            gate_cancelled = BatchRequestGate()
            gate_cancelled.set()
            worker2 = text_tab.GenerationWorker({
                "items": [(5, (ref_cancel, "p5"))],
                "provider": VisionProvider(),
                "prompt_tpl": "{Source}",
                "dst": "Back",
                "base_cfg": {},
                "mode": "ocr",
                "gate": gate_cancelled,
            })
            with patch("builtins.open") as open_mock:
                worker2.run()
                open_mock.assert_not_called()

    @unittest.skipUnless(_HAS_ANKI_AND_QT, "Requires PyQt6 for TextTab/GenerationWorker")
    def test_ocr_uncategorized_provider_exception_sanitized_and_nonregular_rejected_before_open(self):
        with _real_anki_and_qt_env():
            from ainotepro.ui import text_tab
            return self._run_ocr_exception_and_preopen(text_tab)

    def _run_ocr_exception_and_preopen(self, text_tab):
        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "media")
            os.makedirs(media_dir, exist_ok=True)
            real_media = os.path.realpath(media_dir)
            subdir = os.path.join(media_dir, "subdir")
            os.makedirs(subdir, exist_ok=True)
            img_ok = os.path.join(media_dir, "ok.png")
            Path(img_ok).write_bytes(b"\x89PNG\r\n\x1a\nOK")

            owner = types.SimpleNamespace(_frozen_ocr_media_root=real_media)
            ref_ok, err_ok = text_tab.TextTab._extract_image_reference(owner, '<img src="ok.png">')
            ref_missing, _ = text_tab.TextTab._extract_image_reference(owner, '<img src="missing.png">')
            ref_dir, _ = text_tab.TextTab._extract_image_reference(owner, '<img src="subdir">')
            self.assertIsNone(err_ok)

            # F02b: Directory (and POSIX FIFO) must be rejected via lstat BEFORE os.open is called
            real_os_open = os.open
            opened_targets = []

            def spy_open(path, *args, **kwargs):
                opened_targets.append(os.fspath(path))
                return real_os_open(path, *args, **kwargs)

            with patch.object(os, "open", side_effect=spy_open):
                data_dir, err_dir = text_tab.GenerationWorker._load_local_image(types.SimpleNamespace(), ref_dir)
                self.assertIsNone(data_dir)
                self.assertIn("non-regular", err_dir)
                self.assertEqual(opened_targets, [])
                if os.name == "posix":
                    fifo_path = os.path.join(media_dir, "fifo.png")
                    os.mkfifo(fifo_path)
                    ref_fifo, _ = text_tab.TextTab._extract_image_reference(owner, '<img src="fifo.png">')
                    data_fifo, err_fifo = text_tab.GenerationWorker._load_local_image(types.SimpleNamespace(), ref_fifo)
                    self.assertIsNone(data_fifo)
                    self.assertIn("non-regular", err_fifo)
                    self.assertEqual(opened_targets, [])

            # F01: Uncategorized OCR exception from Provider must NOT leak str(exc); local image error remains safe & specific
            call_num = [0]

            class SecretLeakingProvider:
                def generate_image_response(self, _image_ref, _prompt, cfg):
                    if not cfg["_request_gate"].try_start(cfg["_request_register"]):
                        raise ProviderRequestError("cancelled", None, "", "cancelled")
                    call_num[0] += 1
                    if call_num[0] == 1:
                        raise RuntimeError("/Users/secret/private_dir sk-live-secret-token-999")
                    return TextResponse("ocr-ok", True, "normal")

            worker = text_tab.GenerationWorker({
                "items": [(1, (ref_ok, "p1")), (2, (ref_missing, "p2")), (3, (ref_ok, "p3"))],
                "provider": SecretLeakingProvider(),
                "prompt_tpl": "{Source}",
                "dst": "Back",
                "base_cfg": {},
                "mode": "ocr",
                "gate": BatchRequestGate(),
            })
            results = []
            worker.resultReady.connect(results.append)
            worker.run()
            by_id = {nid: val for nid, _dst, val in results}
            self.assertEqual(by_id[1], "[Error] Generation failed; see terminal diagnostics.")
            self.assertNotIn("/Users/secret", by_id[1])
            self.assertNotIn("sk-live-secret", by_id[1])
            self.assertTrue(by_id[2].startswith("[Error] Image file not found"))
            self.assertEqual(by_id[3], "ocr-ok")

    @unittest.skipUnless(_HAS_ANKI_AND_QT, "Requires PyQt6 for real on_generate_text")
    def test_main_thread_prep_zero_image_opens_and_single_html_to_prompt_text(self):
        with _real_anki_and_qt_env():
            from ainotepro.ui import text_tab
            return self._run_main_thread_prep(text_tab)

    def _run_main_thread_prep(self, text_tab):

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            media_dir = os.path.join(tmp, "media")
            os.makedirs(media_dir, exist_ok=True)
            for i in range(100):
                Path(media_dir, f"sample_{i}.png").write_bytes(b"\x89PNG\r\n\x1a\n" + os.urandom(64))

            class FakeCol:
                db = object()
                media = types.SimpleNamespace(dir=lambda: media_dir)
                def get_note(self, nid):
                    class N(dict):
                        id = nid
                        def note_type(self): return {"id": 1, "flds": [{"name": "Front"}, {"name": "Back"}]}
                    return N({"Front": f"<img src=sample_{nid}.png> caption {nid}", "Back": ""})

            fake_mw = types.SimpleNamespace(col=FakeCol(), reset=lambda: None)
            html_calls = [0]

            class FakeThread:
                started = types.SimpleNamespace(connect=lambda *_a: None)
                finished = types.SimpleNamespace(connect=lambda *_a: None, deleteLater=None)
                def start(self): pass
                def quit(self): pass
                def deleteLater(self): pass

            with (
                patch.object(manager, "USER_FILES_DIR", tmp),
                patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                patch.object(text_tab, "USER_CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                patch.object(text_tab, "PROMPT_DIR", os.path.join(tmp, "gen_text")),
                patch.object(text_tab, "PROMPT_FILE", os.path.join(tmp, "gen_text", "prompt.json")),
                patch.object(text_tab, "mw", fake_mw),
                patch.object(text_tab, "showWarning"),
                patch.object(text_tab, "showInfo"),
                patch.object(text_tab.QMessageBox, "question", return_value=text_tab.QMessageBox.StandardButton.Yes),
                patch.object(text_tab, "QThread", return_value=FakeThread()),
                patch.object(text_tab.GenerationWorker, "moveToThread", lambda *_a: None),
            ):
                manager.ConfigManager().set_provider_config("text", "openai", {
                    "chat_endpoint": "https://example.test/v1/chat/completions",
                    "api_key": "k",
                    "model": "gpt-4o-mini",
                    "temperature": 0.5,
                })
                tab = text_tab.TextTab(note_ids=list(range(100)))
                tab._collection_hooks_available = True
                tab.prompt_edit.setPlainText("{Source Field} / {Source}")
                tab.source_field_combo.clear(); tab.source_field_combo.addItem("Front")
                tab.destination_field_combo.clear(); tab.destination_field_combo.addItem("Back")
                tab.image_checkbox.setChecked(True)
                html_calls[0] = 0
                orig_html = tab._html_to_prompt_text
                tab._html_to_prompt_text = lambda v: (html_calls.__setitem__(0, html_calls[0] + 1) or orig_html(v))
                builtin_open = open
                opened_images = []

                def tracked_open(file, *args, **kwargs):
                    if isinstance(file, (str, os.PathLike)) and os.path.realpath(str(file)).endswith(".png"):
                        opened_images.append(str(file))
                    return builtin_open(file, *args, **kwargs)

                with patch("builtins.open", side_effect=tracked_open):
                    tab.on_generate_text()
                self.assertEqual(opened_images, [])
                self.assertEqual(html_calls[0], 100)
                tab.close()
                tab.deleteLater()
                app.processEvents()


class V06ProtocolOptimizationTests(unittest.TestCase):
    def test_sse_and_ndjson_split_utf8_crlf_early_stop_and_trailing_errors(self):
        # Split multi-byte UTF-8 and CRLF across 1-byte chunks
        text = "你好世界🚀"
        sse_raw = (
            b": comment line\r\n"
            b"event: message\r\n"
            + ("data: " + json.dumps({"choices": [{"delta": {"reasoning_content": text}}]}) + "\r\n\r\n").encode("utf-8")
            + b'data: {"choices":[{"delta":{"content":"A"}' + b"\r\n"
            + b'data: }]}\r\n\r\n'
            + b'data: {"choices":[{"delta":{"content":"B"},"finish_reason":"stop"}]}\r\n\r\n'
            + b"data: [DONE]\r\n\r\n"
        )
        res = _protocol.parse_sse(bytes([b]) for b in sse_raw)
        self.assertEqual(res.reasoning, text)
        self.assertEqual(res.content, "AB")
        self.assertEqual(res.finish, "normal")
        self.assertTrue(res.protocol_complete)

        # Must stop immediately after [DONE] without reading trailing garbage chunks
        called = [0]

        def gen_stop():
            yield b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
            yield b"data: [DONE]\n\n"
            called[0] += 1
            raise AssertionError("Should not consume past [DONE]")

        res2 = _protocol.parse_sse(gen_stop())
        self.assertEqual(res2.content, "ok")
        self.assertEqual(called[0], 0)

        # Trailing non-empty buffer in SSE fails; trailing whitespace in NDJSON passes when done=True
        with self.assertRaisesRegex(ValueError, "Incomplete SSE event"):
            _protocol.parse_sse([b"   "])

        ndjson_raw = (
            json.dumps({"message": {"thinking": text, "content": "hi"}}).encode("utf-8") + b"\n"
            + json.dumps({"message": {"content": "!"}, "done": True, "done_reason": "stop"}).encode("utf-8") + b"\n   "
        )
        res_nd = _protocol.parse_ndjson(bytes([b]) for b in ndjson_raw)
        self.assertEqual(res_nd.reasoning, text)
        self.assertEqual(res_nd.content, "hi!")
        self.assertTrue(res_nd.protocol_complete)

    def test_500kb_long_line_1byte_chunks_fast(self):
        payload = {"choices": [{"delta": {"reasoning_content": "X" * (500 * 1024), "content": "ok"}, "finish_reason": "stop"}]}
        raw = f"data: {json.dumps(payload)}\n\ndata: [DONE]\n\n".encode("utf-8")
        # Pass 1-byte slices with memoryview slicing efficiency
        mv = memoryview(raw)
        t0 = time.perf_counter()
        res = _protocol.parse_sse(bytes(mv[i : i + 1]) for i in range(len(raw)))
        elapsed = time.perf_counter() - t0
        self.assertEqual(len(res.reasoning), 500 * 1024)
        self.assertEqual(res.content, "ok")
        self.assertLess(elapsed, 1.5)


class V07DuplicateCompileEliminationTests(unittest.TestCase):
    def test_schema_multi_item_calls_schema_compile_once_and_skips_plain_compile(self):
        parsed = validate_prompt("{Front} {OUT:Back} Translate this.", ["Front"], ["Back"], ["Front", "Back"])
        requests = [
            AdvancedRequest(
                build_snapshot(i, 9, ["Front", "Back"], {"Front": f"w{i}", "Back": ""}, ["Front"], ["Back"]),
                "{Front} {OUT:Back} Translate this.",
            )
            for i in (1, 2, 3)
        ]

        class FlakyThenOkProvider:
            calls = 0

            def generate_response(self, prompt, cfg):
                cfg["_request_register"]()
                self.calls += 1
                self.last_prompt = prompt
                if self.calls == 1:
                    # Partial validation triggers 1 retry
                    return TextResponse(json.dumps({"records": [{"note_id": "1", "fields": {"Back": "b1"}}]}), True, "normal")
                return TextResponse(
                    json.dumps({"records": [{"note_id": str(i), "fields": {"Back": f"b{i}"}} for i in (2, 3)]}),
                    True,
                    "normal",
                )

        provider = FlakyThenOkProvider()
        with (
            patch.object(advanced_batch, "compile_prompt", wraps=advanced_batch.compile_prompt) as p_single,
            patch.object(advanced_batch, "compile_batch_prompt", wraps=advanced_batch.compile_batch_prompt) as p_plain,
            patch.object(advanced_batch, "compile_schema_batch_prompt", wraps=advanced_batch.compile_schema_batch_prompt) as p_schema,
        ):
            res = advanced_batch.generate_batches(
                requests, parsed, 3, provider, {"json_schema_enabled": True}, BatchRequestGate()
            )
            self.assertEqual(res.accepted_count, 3)
            self.assertEqual(p_plain.call_count, 0)
            self.assertEqual(p_schema.call_count, 2)  # Initial + 1 retry
            self.assertEqual(p_single.call_count, 0)

        # Schema Off keeps plain compile (single batch prompt compile)
        class PlainProvider:
            def generate_response(self, prompt, cfg):
                cfg["_request_register"]()
                lines = [
                    json.dumps({"note_id": str(i), "fields": {"Back": f"b{i}"}})
                    for i in (2, 3)
                ]
                return TextResponse("\n".join(lines), True, "normal")

        with (
            patch.object(advanced_batch, "compile_batch_prompt", wraps=advanced_batch.compile_batch_prompt) as p_plain,
            patch.object(advanced_batch, "compile_schema_batch_prompt", wraps=advanced_batch.compile_schema_batch_prompt) as p_schema,
        ):
            res2 = advanced_batch.generate_batches(
                requests[1:], parsed, 2, PlainProvider(), {"json_schema_enabled": False}, BatchRequestGate()
            )
            self.assertEqual(res2.accepted_count, 2)
            self.assertEqual(p_plain.call_count, 1)
            self.assertEqual(p_schema.call_count, 0)

        # batch_size == 1 uses compile_prompt
        class SingleProvider:
            def generate_response(self, prompt, cfg):
                cfg["_request_register"]()
                return TextResponse(json.dumps({"Back": "b1"}), True, "normal")

        with (
            patch.object(advanced_batch, "compile_prompt", wraps=advanced_batch.compile_prompt) as p_single,
            patch.object(advanced_batch, "compile_batch_prompt", wraps=advanced_batch.compile_batch_prompt) as p_plain,
            patch.object(advanced_batch, "compile_schema_batch_prompt", wraps=advanced_batch.compile_schema_batch_prompt) as p_schema,
        ):
            res3 = advanced_batch.generate_batches(
                requests[:1], parsed, 1, SingleProvider(), {"json_schema_enabled": True}, BatchRequestGate()
            )
            self.assertEqual(res3.accepted_count, 1)
            self.assertEqual(p_single.call_count, 1)
            self.assertEqual(p_plain.call_count, 0)
            self.assertEqual(p_schema.call_count, 0)


@unittest.skipUnless(_HAS_REQUESTS, "Requires requests")
class V08StreamCompatMemoryTests(unittest.TestCase):
    def test_openai_10_logical_requests_issue_11_physical_and_isolation(self):
        posted = []

        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self._payload = payload

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self):
                return self._payload

            def close(self):
                pass

        def fake_post(url, json=None, stream=True, **_kw):
            posted.append((url, json["model"], stream, bool(json.get("response_format"))))
            if json.get("stream"):
                return Resp(400, {"error": {"code": "stream_unsupported", "message": "stream unsupported"}})
            return Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

        provider = OpenAITextProvider()
        cfg_base = {"chat_endpoint": "https://a.test/v1/chat/completions", "model": "m1"}
        with patch("ainotepro.services.text.openai_text.requests.post", side_effect=fake_post):
            for _ in range(10):
                res = provider.generate_response("hello", dict(cfg_base))
                self.assertEqual(res.content, "ok")
            self.assertEqual(len(posted), 11)
            self.assertTrue(posted[0][2])  # First attempt tried stream=True
            self.assertTrue(all(not entry[2] for entry in posted[1:]))  # Subsequent 10 physical calls all stream=False

            # Different model/schema/endpoint do not reuse prior key
            provider.generate_response("hello", {**cfg_base, "model": "m2"})
            provider.generate_response("hello", {**cfg_base, "json_schema": {"type": "object"}})
            self.assertEqual(len(posted), 15)  # +2 +2 (each tried stream=True first)

        # Fresh provider instance (new batch) starts clean
        posted.clear()
        with patch("ainotepro.services.text.openai_text.requests.post", side_effect=fake_post):
            OpenAITextProvider().generate_response("hello", dict(cfg_base))
            self.assertEqual(len(posted), 2)

        # Negative cases MUST NOT populate _non_stream_keys
        for status, err_payload in (
            (400, {"error": {"code": "invalid_request_error", "message": "bad"}}),
            (401, {"error": {"code": "invalid_api_key", "message": "auth"}}),
            (400, {"error": {"code": "schema_unsupported", "message": "no schema"}}),
        ):
            p = OpenAITextProvider()
            with patch(
                "ainotepro.services.text.openai_text.requests.post",
                return_value=Resp(status, err_payload),
            ):
                with self.assertRaises(ProviderRequestError):
                    p.generate_response("hello", dict(cfg_base))
                self.assertEqual(p._non_stream_keys, set())

        # Failed non-stream fallback must NOT populate _non_stream_keys
        p_fail_fb = OpenAITextProvider()

        def fail_fallback(_url, json=None, **_kw):
            if json.get("stream"):
                return Resp(400, {"error": {"code": "stream_unsupported", "message": "no"}})
            return Resp(500, {"error": {"message": "server down"}})

        with patch("ainotepro.services.text.openai_text.requests.post", side_effect=fail_fallback):
            with self.assertRaises(ProviderRequestError):
                p_fail_fb.generate_response("hello", dict(cfg_base))
            self.assertEqual(p_fail_fb._non_stream_keys, set())

    def test_ollama_stream_compat_memory_native_and_vision_isolated(self):
        posted = []

        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self._payload = payload

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self):
                return self._payload

            def close(self):
                pass

        def fake_post(url, json=None, **_kw):
            stream = bool(json.get("stream"))
            posted.append((url, stream))
            if stream:
                return Resp(400, {"error": {"code": "stream_unsupported"}})
            if url.endswith("/api/chat"):
                return Resp(200, {"message": {"content": "ok"}, "done": True, "done_reason": "stop"})
            return Resp(200, {"choices": [{"message": {"content": "vision-ok"}, "finish_reason": "stop"}]})

        provider = OllamaTextProvider()
        cfg = {"base_url": "http://127.0.0.1:11434", "model": "llama3"}
        with patch("ainotepro.services.text.ollama_text.requests.post", side_effect=fake_post):
            for _ in range(4):
                self.assertEqual(provider.generate_response("hi", dict(cfg)).content, "ok")
            # 1 stream + 1 fallback + 3 direct non-stream = 5
            self.assertEqual(len(posted), 5)
            # Native vision vs URL vision are isolated keys
            self.assertEqual(provider.generate_image_response("data:image/png;base64,AA==", "hi", dict(cfg)).content, "ok")
            self.assertEqual(len(posted), 7)
            self.assertEqual(provider.generate_image_response("https://img.example/a.png", "hi", dict(cfg)).content, "vision-ok")
            self.assertEqual(len(posted), 9)


@unittest.skipUnless(_HAS_ANKI_AND_QT, "Requires real PyQt6 for P12 async tests")
class V09AsyncRefreshAndCheckTests(unittest.TestCase):
    def test_async_refresh_and_check_all_4_paths_and_centralized_guard(self):
        with _real_anki_and_qt_env():
            from ainotepro.ui import text_tab
            return self._run_v09_async(text_tab)

    def _run_v09_async(self, text_tab):

        app = QApplication.instance() or QApplication([])
        slow_delay = [0.15]
        mode = ["ok"]
        hits = []

        class SlowProviderHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                hits.append(("GET", self.path))
                time.sleep(slow_delay[0])
                if mode[0] == "fail":
                    self.send_response(500)
                    self.end_headers()
                    return
                if mode[0] == "empty":
                    body = json.dumps({"data": []}).encode()
                else:
                    body = json.dumps({"data": [{"id": "srv-model-a"}, {"id": "srv-model-b"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length:
                    self.rfile.read(length)
                hits.append(("POST", self.path))
                time.sleep(slow_delay[0])
                if mode[0] == "fail":
                    self.send_response(500)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(
                    b'data: {"choices":[{"delta":{"content":"pong-from-server"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
                )

        server, base = _start_server(SlowProviderHandler)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with (
                    patch.object(manager, "USER_FILES_DIR", tmp),
                    patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                    patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                    patch.object(text_tab, "USER_CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                    patch.object(text_tab, "PROMPT_DIR", os.path.join(tmp, "gen_text")),
                    patch.object(text_tab, "PROMPT_FILE", os.path.join(tmp, "gen_text", "prompt.json")),
                ):
                    cfg = manager.ConfigManager()
                    cfg.set_provider_config("text", "openai", {
                        "chat_endpoint": f"{base}/v1/chat/completions",
                        "api_key": "k",
                        "model": "manual-custom-id",
                        "temperature": 0.5,
                    })
                    infos, warnings = [], []
                    with (
                        patch.object(text_tab, "mw", types.SimpleNamespace(col=None, reset=lambda: None)),
                        patch.object(text_tab, "showInfo", side_effect=infos.append),
                        patch.object(text_tab, "showWarning", side_effect=warnings.append),
                    ):
                        tab = text_tab.TextTab(note_ids=[])
                        self.assertFalse(hasattr(tab, "_provider_action_task"))

                        def spin_done(cond, timeout_s=3.0):
                            deadline = time.monotonic() + timeout_s
                            while not cond() and time.monotonic() < deadline:
                                app.processEvents()
                                time.sleep(0.01)
                            app.processEvents()

                        # Path A (Success): Refresh returns immediately (< 50ms), keeps manual ID
                        t0 = time.perf_counter()
                        tab._refresh_models()
                        self.assertLess(time.perf_counter() - t0, 0.08)
                        self.assertTrue(tab._provider_action_active)
                        self.assertGreaterEqual(len(text_tab._PROVIDER_ACTION_WORKERS), 1)
                        self.assertFalse(hasattr(tab, "_provider_action_task"))
                        self.assertFalse(tab.refresh_button.isEnabled())
                        spin_done(lambda: not tab._provider_action_active and not text_tab._PROVIDER_ACTION_WORKERS)
                        self.assertEqual(len(text_tab._PROVIDER_ACTION_WORKERS), 0)
                        self.assertEqual(tab.model_combo.currentText(), "manual-custom-id")
                        self.assertGreaterEqual(tab.model_combo.findText("srv-model-a"), 0)
                        self.assertTrue(tab.refresh_button.isEnabled())

                        # Path A (Success): Check returns immediately and shows result
                        t1 = time.perf_counter()
                        tab._test_model()
                        self.assertLess(time.perf_counter() - t1, 0.08)
                        self.assertTrue(tab._provider_action_active)
                        spin_done(lambda: not tab._provider_action_active)
                        self.assertEqual(infos[-1], "Test result:\npong-from-server")
                        self.assertTrue(tab.test_button.isEnabled())

                        # Path B (Failure): HTTP 500 restores controls cleanly
                        mode[0] = "fail"
                        tab._test_model()
                        spin_done(lambda: not tab._provider_action_active)
                        self.assertIn("Test failed; see terminal diagnostics.", warnings[-1])
                        self.assertTrue(tab.test_button.isEnabled())

                        # Path C (task.start() raises): cleans state, releases controls, no worker leak
                        mode[0] = "ok"
                        with patch.object(text_tab.AsyncTask, "start", side_effect=RuntimeError("no threads")):
                            tab._refresh_models()
                        self.assertFalse(tab._provider_action_active)
                        self.assertTrue(tab.refresh_button.isEnabled())
                        self.assertEqual(len(text_tab._PROVIDER_ACTION_WORKERS), 0)

                        # Path D (Active invalidation): Edit endpoint during slow Check unlocks open window & drops late result
                        slow_delay[0] = 0.25
                        prev_info_len = len(infos)
                        tab._test_model()
                        self.assertTrue(tab._provider_action_active)
                        old_serial = tab._provider_action_serial
                        tab.base_url_edit.setText(f"{base}/v2/chat/completions")
                        tab._endpoint_edited()
                        self.assertGreater(tab._provider_action_serial, old_serial)
                        self.assertFalse(tab._provider_action_active)
                        self.assertTrue(tab.test_button.isEnabled())  # Open window not stuck busy!
                        # Wait past slow server completion and verify late callback is silently discarded
                        time.sleep(0.32)
                        app.processEvents()
                        self.assertEqual(len(infos), prev_info_len)

                        # F06-R1: Centralized ownership guard in _set_provider_controls_busy(False)
                        # Scenario 1: Schema probe finishes while generation_active=True -> controls MUST stay disabled
                        tab._set_provider_controls_busy(True)
                        tab._generation_active = True
                        tab._schema_probe_active = False
                        tab._set_provider_controls_busy(False)
                        self.assertFalse(tab.test_button.isEnabled())
                        tab._generation_active = False
                        tab._set_provider_controls_busy(False)
                        self.assertTrue(tab.test_button.isEnabled())

                        # Scenario 2: Window closing prevents re-enable
                        tab._set_provider_controls_busy(True)
                        tab._abandon_advanced_task()
                        tab._set_provider_controls_busy(False)
                        self.assertFalse(tab.test_button.isEnabled())

                        # F03: Config change methods must NOT bypass centralized control ownership
                        tab._advanced_closing = False
                        tab._generation_active = True
                        tab._set_provider_controls_busy(True)
                        tab.model_combo.setEditText("other-model-x")
                        tab._model_selection_changed()
                        self.assertFalse(tab.json_schema_checkbox.isEnabled())
                        tab.base_url_edit.setText(f"{base}/v3/chat/completions")
                        tab._endpoint_edited()
                        self.assertFalse(tab.json_schema_checkbox.isEnabled())
                        self.assertFalse(tab.reasoning_combo.isEnabled())
                        self.assertFalse(tab.refresh_button.isEnabled())
                        tab._populate_provider_cfg()
                        self.assertFalse(tab.json_schema_checkbox.isEnabled())
                        self.assertFalse(tab.reasoning_combo.isEnabled())
                        self.assertFalse(tab.refresh_button.isEnabled())
                        tab._generation_active = False
                        tab._set_provider_controls_busy(False)
                        self.assertTrue(tab.json_schema_checkbox.isEnabled())
                        self.assertTrue(tab.reasoning_combo.isEnabled())
                        self.assertTrue(tab.refresh_button.isEnabled())

                        # F04: Refresh empty-list warning & save failure must NOT hold controls busy
                        tab.base_url_edit.setText(f"{base}/v1/chat/completions")
                        tab._endpoint_edited()
                        slow_delay[0] = 0.02
                        mode[0] = "empty"
                        refresh_unlocked_before_warn = []
                        with patch.object(
                            text_tab,
                            "showWarning",
                            side_effect=lambda msg: (
                                warnings.append(msg),
                                refresh_unlocked_before_warn.append(tab.refresh_button.isEnabled()),
                            ),
                        ):
                            tab._refresh_models()
                            spin_done(lambda: not tab._provider_action_active)
                        self.assertEqual(refresh_unlocked_before_warn, [True])

                        mode[0] = "ok"
                        save_calls = [0]

                        def fail_on_callback_save(*_a, **_kw):
                            save_calls[0] += 1
                            if save_calls[0] >= 2:
                                raise RuntimeError("save boom")
                            return True

                        with patch.object(tab, "_save_current_provider_config", side_effect=fail_on_callback_save):
                            old_excepthook = sys.excepthook
                            caught_slot_excs = []
                            sys.excepthook = lambda et, ev, _tb: caught_slot_excs.append(ev)
                            try:
                                tab._refresh_models()
                                spin_done(lambda: not tab._provider_action_active and len(caught_slot_excs) >= 1)
                            finally:
                                sys.excepthook = old_excepthook
                            self.assertFalse(tab._provider_action_active)
                            self.assertTrue(tab.refresh_button.isEnabled())

                            save_calls[0] = 0
                            old_excepthook = sys.excepthook
                            caught_slot_excs2 = []
                            sys.excepthook = lambda et, ev, _tb: caught_slot_excs2.append(ev)
                            try:
                                tab._test_model()
                                spin_done(lambda: not tab._provider_action_active and len(caught_slot_excs2) >= 1)
                            finally:
                                sys.excepthook = old_excepthook
                            self.assertFalse(tab._provider_action_active)
                            self.assertTrue(tab.test_button.isEnabled())

                        # Scenario 2 cleanup & Wait for any lingering QThreads in _PROVIDER_ACTION_WORKERS
                        tab._set_provider_controls_busy(True)
                        tab._abandon_advanced_task()
                        tab._set_provider_controls_busy(False)
                        self.assertFalse(tab.test_button.isEnabled())

                        # Wait for any lingering QThreads in _PROVIDER_ACTION_WORKERS
                        deadline = time.monotonic() + 2.0
                        while text_tab._PROVIDER_ACTION_WORKERS and time.monotonic() < deadline:
                            app.processEvents()
                            time.sleep(0.01)
                        self.assertEqual(len(text_tab._PROVIDER_ACTION_WORKERS), 0)
                        self.assertFalse(hasattr(tab, "_provider_action_task"))
                        tab.close()
                        tab.deleteLater()
                        app.processEvents()
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
