"""Tests for Compact Audio Output (Kokoro MLX & Breeze TTS) across transport, config, library sync, and UI."""
from __future__ import annotations

import ast
import base64
import copy
import http.server
import json
import os
import socketserver
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ainotepro.config import manager
from ainotepro.config.audio_profiles import (
    default_breeze_config,
    default_profile,
    validate_audio,
)
from ainotepro.core.prompt_bundle import (
    FORMAT,
    make_bundle,
    merge_audio_profiles,
    merge_bundles,
    parse_bundle,
    serialize_bundle,
)
from ainotepro.services import github_prompts as gh
from ainotepro.services.audio import _gradio_transport as gt
from ainotepro.services.audio.breeze_gradio import (
    BreezeGradioProvider,
    BreezeQueueError,
    BreezeValidationError,
)
from ainotepro.services.audio.kokoro_gradio import (
    KokoroGradioProvider,
    KokoroQueueError,
    KokoroValidationError,
)

EXPECTED_TOOLTIP = (
    "Generate smaller MP3 files at 48 kbps to reduce storage and sync usage. "
    "Uncheck to use standard audio quality."
)


def _valid_mp3_standard():
    # MPEG-1 Layer III 128 kbps @ 44100 Hz: 0xFFFB9004 -> frame_len = 417 bytes.
    hdr = bytes([0xFF, 0xFB, 0x90, 0x04])
    frame = hdr + b"\x00" * (417 - 4)
    return frame + hdr + b"\x00" * (417 - 4)


def _valid_mp3_compact_48kbps():
    # MPEG-2 Layer III 48 kbps @ 24000 Hz:
    # sync=0x7FF, version=2 (MPEG-2 -> bits 19..18 = 10), layer=1 (Layer III -> 01),
    # crc=1 -> bytes 0..1 = 0xFFF3.
    # bitrate_index=6 (48 kbps in MPEG-2 table) -> 0x60; sample_index=1 (24000 Hz) -> 0x04.
    # frame_len = 72 * 48000 // 24000 = 144 bytes.
    hdr = bytes([0xFF, 0xF3, 0x64, 0x00])
    frame = hdr + b"\x00" * (144 - 4)
    return frame + hdr + b"\x00" * (144 - 4)


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _start_server(handler_cls):
    server = _ThreadedHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


class FakeGitHubResponse:
    def __init__(self, body):
        self.body = body
        self.status = 200
        self.headers = {"X-GitHub-Request-Id": "req-compact"}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _limit):
        return json.dumps(self.body).encode("utf-8")


class CompactTransportTests(unittest.TestCase):
    def _run_gradio_roundtrip(self, provider_cls, config, mp3_bytes):
        seen_posts = []
        seen_sse = []
        seen_files = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                seen_posts.append((self.path, payload))
                body = json.dumps({"event_id": "evt-c1"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/gradio_api/call/") and self.path.endswith("/evt-c1"):
                    seen_sse.append(self.path)
                    payload = [
                        {"url": "/gradio_api/file=/tmp/out.mp3"},
                        {"url": "http://evil.example/second.mp3"},
                        "Done",
                    ]
                    body = f"event: complete\ndata: {json.dumps(payload)}\n\n".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/gradio_api/file="):
                    seen_files.append(self.path)
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/mpeg")
                    self.send_header("Content-Length", str(len(mp3_bytes)))
                    self.end_headers()
                    self.wfile.write(mp3_bytes)
                else:
                    self.send_response(404)
                    self.end_headers()

        server, base = _start_server(Handler)
        try:
            cfg = dict(config, base_url=base)
            out = provider_cls().generate("Hello compact", cfg)
            return out, seen_posts, seen_sse, seen_files
        finally:
            server.shutdown()
            server.server_close()

    def test_validate_mp3_accepts_48kbps_compact_fixture(self):
        mp3_48 = _valid_mp3_compact_48kbps()
        gt.validate_mp3(mp3_48)

    def test_kokoro_compact_true_and_false_endpoints_and_payloads(self):
        mp3_48 = _valid_mp3_compact_48kbps()
        mp3_std = _valid_mp3_standard()

        out_c, posts_c, sse_c, files_c = self._run_gradio_roundtrip(
            KokoroGradioProvider,
            {"voice": "af_heart", "speed": 1.15, "compact": True},
            mp3_48,
        )
        self.assertEqual(out_c, mp3_48)
        self.assertEqual(
            posts_c,
            [("/gradio_api/call/synthesize_compact", {"data": ["Hello compact", "af_heart", 1.15]})],
        )
        self.assertEqual(sse_c, ["/gradio_api/call/synthesize_compact/evt-c1"])
        self.assertEqual(files_c, ["/gradio_api/file=/tmp/out.mp3"])

        out_s, posts_s, sse_s, files_s = self._run_gradio_roundtrip(
            KokoroGradioProvider,
            {"voice": "af_heart", "speed": 1.15, "compact": False},
            mp3_std,
        )
        self.assertEqual(out_s, mp3_std)
        self.assertEqual(
            posts_s,
            [("/gradio_api/call/synthesize", {"data": ["Hello compact", "af_heart", 1.15]})],
        )
        self.assertEqual(sse_s, ["/gradio_api/call/synthesize/evt-c1"])
        self.assertEqual(files_s, ["/gradio_api/file=/tmp/out.mp3"])

    def test_breeze_compact_true_and_false_endpoints_and_payloads(self):
        mp3_48 = _valid_mp3_compact_48kbps()
        mp3_std = _valid_mp3_standard()

        out_c, posts_c, sse_c, files_c = self._run_gradio_roundtrip(
            BreezeGradioProvider,
            {"voice": "registered:us_female__Emma", "speed": 0.9, "compact": True},
            mp3_48,
        )
        self.assertEqual(out_c, mp3_48)
        self.assertEqual(
            posts_c,
            [("/gradio_api/call/synthesize_compact", {"data": ["Hello compact", "registered:us_female__Emma", 0.9, "", 42, 1]})],
        )
        self.assertEqual(sse_c, ["/gradio_api/call/synthesize_compact/evt-c1"])
        self.assertEqual(files_c, ["/gradio_api/file=/tmp/out.mp3"])

        out_s, posts_s, sse_s, files_s = self._run_gradio_roundtrip(
            BreezeGradioProvider,
            {"voice": "registered:us_female__Emma", "speed": 0.9, "compact": False},
            mp3_std,
        )
        self.assertEqual(out_s, mp3_std)
        self.assertEqual(
            posts_s,
            [("/gradio_api/call/synthesize", {"data": ["Hello compact", "registered:us_female__Emma", 0.9, "", 42, 1]})],
        )
        self.assertEqual(sse_s, ["/gradio_api/call/synthesize/evt-c1"])
        self.assertEqual(files_s, ["/gradio_api/file=/tmp/out.mp3"])

    def test_compact_http_404_does_not_fallback_and_makes_single_request(self):
        for provider_cls, err_cls, cfg in (
            (KokoroGradioProvider, KokoroQueueError, {"voice": "af_heart", "speed": 1.0, "compact": True}),
            (BreezeGradioProvider, BreezeQueueError, {"voice": "registered:us_female__Emma", "speed": 1.0, "compact": True}),
        ):
            hits = []

            class Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *_):
                    pass

                def do_POST(self):
                    hits.append(self.path)
                    self.send_response(404)
                    self.end_headers()

            server, base = _start_server(Handler)
            try:
                with self.assertRaises(err_cls):
                    provider_cls().generate("Hi", dict(cfg, base_url=base))
                self.assertEqual(hits, ["/gradio_api/call/synthesize_compact"])
            finally:
                server.shutdown()
                server.server_close()

    def test_invalid_non_bool_compact_rejected_before_network(self):
        for bad in ("false", 1, 0, None):
            with self.subTest(bad=bad):
                with self.assertRaises(KokoroValidationError):
                    KokoroGradioProvider().generate(
                        "Hi", {"base_url": "http://127.0.0.1:1", "voice": "af_heart", "speed": 1.0, "compact": bad}
                    )
                with self.assertRaises(BreezeValidationError):
                    BreezeGradioProvider().generate(
                        "Hi",
                        {"base_url": "http://127.0.0.1:1", "voice": "registered:us_female__Emma", "speed": 1.0, "compact": bad},
                    )


class CompactConfigAndLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.config_path = os.path.join(self.root, "user_config.json")
        for p in (
            patch.object(manager, "USER_FILES_DIR", self.root),
            patch.object(manager, "CONFIG_FILE", self.config_path),
            patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(self.root, "missing")),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_defaults_and_validation_rules(self):
        prof = default_profile("DefaultCheck")
        self.assertIs(prof["provider_configs"]["kokoro_gradio"]["compact"], True)
        self.assertIs(prof["provider_configs"]["breeze_gradio"]["compact"], True)
        self.assertIs(default_breeze_config()["compact"], True)
        self.assertNotIn("compact", prof["provider_configs"]["edge_tts"])

        validate_audio({
            "schema_version": 2,
            "profiles": {"legacy-edge-default": prof},
            "last_profile_id": "legacy-edge-default",
            "migration": {"legacy_edge_v1_done": True},
        })

        for provider in ("kokoro_gradio", "breeze_gradio"):
            for bad in ("true", 1, 0, None):
                bad_p = copy.deepcopy(prof)
                bad_p["provider_configs"][provider]["compact"] = bad
                with self.assertRaises(ValueError):
                    validate_audio({
                        "schema_version": 2,
                        "profiles": {"legacy-edge-default": bad_p},
                        "last_profile_id": "legacy-edge-default",
                        "migration": {"legacy_edge_v1_done": True},
                    })

        bad_edge = copy.deepcopy(prof)
        bad_edge["provider_configs"]["edge_tts"]["compact"] = True
        with self.assertRaisesRegex(ValueError, "Edge-TTS"):
            validate_audio({
                "schema_version": 2,
                "profiles": {"legacy-edge-default": bad_edge},
                "last_profile_id": "legacy-edge-default",
                "migration": {"legacy_edge_v1_done": True},
            })

    def test_legacy_config_missing_compact_loads_without_rewriting_disk(self):
        legacy_prof = default_profile("Legacy")
        del legacy_prof["provider_configs"]["kokoro_gradio"]["compact"]
        del legacy_prof["provider_configs"]["breeze_gradio"]["compact"]
        disk_payload = {
            "text": {"provider": "openai", "prompts": {"Default": "Hi"}},
            "audio": {
                "schema_version": 2,
                "last_profile_id": "legacy-edge-default",
                "migration": {"legacy_edge_v1_done": True},
                "profiles": {"legacy-edge-default": legacy_prof},
            },
        }
        orig_bytes = json.dumps(disk_payload).encode("utf-8")
        Path(self.config_path).write_bytes(orig_bytes)

        cfg = manager.ConfigManager()
        self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)
        loaded_prof = cfg.get_audio()["profiles"]["legacy-edge-default"]
        self.assertNotIn("compact", loaded_prof["provider_configs"]["kokoro_gradio"])
        self.assertNotIn("compact", loaded_prof["provider_configs"]["breeze_gradio"])

    def test_bundle_roundtrip_merge_github_sync_preserve_compact_and_edge_omission(self):
        p_false = default_profile("CompactOff")
        p_false["provider_configs"]["kokoro_gradio"]["compact"] = False
        p_false["provider_configs"]["breeze_gradio"]["compact"] = False

        p_omitted = default_profile("CompactOmitted")
        del p_omitted["provider_configs"]["kokoro_gradio"]["compact"]
        del p_omitted["provider_configs"]["breeze_gradio"]["compact"]

        p_true = default_profile("CompactOmitted")

        # Round-trip preserves False and never adds compact to edge_tts.
        bundle = make_bundle({}, {}, [p_false])
        raw_json = serialize_bundle(bundle).decode("utf-8")
        restored = parse_bundle(json.loads(raw_json))
        r_cfg = restored["audio_profiles"][0]["provider_configs"]
        self.assertIs(r_cfg["kokoro_gradio"]["compact"], False)
        self.assertIs(r_cfg["breeze_gradio"]["compact"], False)
        self.assertNotIn("compact", r_cfg["edge_tts"])

        # Omitted compact normalizes to True and merges idempotently with explicit True.
        merged_eq, stats_eq = merge_audio_profiles([p_omitted], [p_true])
        self.assertEqual(len(merged_eq), 1)
        self.assertEqual(stats_eq["unchanged"], 1)
        self.assertIs(merged_eq[0]["provider_configs"]["kokoro_gradio"]["compact"], True)

        # True vs False on same profile name creates numbered sibling preserving False.
        p_false_same_name = copy.deepcopy(p_true)
        p_false_same_name["provider_configs"]["kokoro_gradio"]["compact"] = False
        merged_diff, stats_diff = merge_audio_profiles([p_true], [p_false_same_name])
        self.assertEqual([p["name"] for p in merged_diff], ["CompactOmitted", "CompactOmitted (1)"])
        self.assertIs(merged_diff[0]["provider_configs"]["kokoro_gradio"]["compact"], True)
        self.assertIs(merged_diff[1]["provider_configs"]["kokoro_gradio"]["compact"], False)
        self.assertEqual(stats_diff["added"], 1)

        # ConfigManager library_snapshot + merge_library + GitHub sync preserve False.
        cfg = manager.ConfigManager()
        audio, rev = cfg.get_audio_snapshot()
        pid = next(iter(audio["profiles"]))
        audio["profiles"][pid]["provider_configs"]["kokoro_gradio"]["compact"] = False
        audio["profiles"][pid]["provider_configs"]["breeze_gradio"]["compact"] = True
        cfg.replace_audio(audio, expected_revision=rev)

        snap = cfg.library_snapshot()
        self.assertIs(snap["audio_profiles"][0]["provider_configs"]["kokoro_gradio"]["compact"], False)
        self.assertIs(snap["audio_profiles"][0]["provider_configs"]["breeze_gradio"]["compact"], True)
        self.assertNotIn("compact", snap["audio_profiles"][0]["provider_configs"]["edge_tts"])

        remote_prof = default_profile("RemoteCompactOff")
        remote_prof["provider_configs"]["kokoro_gradio"]["compact"] = True
        remote_prof["provider_configs"]["breeze_gradio"]["compact"] = False
        incoming = make_bundle({}, {}, [remote_prof])

        writes = []

        def open_(req, timeout):
            if req.get_method() == "GET" and "/contents/" in req.full_url:
                return FakeGitHubResponse({
                    "type": "file",
                    "encoding": "base64",
                    "sha": "sha-1",
                    "content": base64.b64encode(serialize_bundle(incoming)).decode(),
                })
            if req.get_method() == "GET":
                return FakeGitHubResponse({"ok": True})
            writes.append(json.loads(req.data))
            return FakeGitHubResponse({"commit": {"sha": "sha-2"}})

        with patch.object(gh._OPENER, "open", side_effect=open_):
            gh.save_to_github({"repository": "user/repo", "branch": "main", "path": "lib.json"}, "tok", snap)
        self.assertEqual(len(writes), 1)
        uploaded = parse_bundle(json.loads(base64.b64decode(writes[0]["content"])))
        by_name = {p["name"]: p for p in uploaded["audio_profiles"]}
        self.assertEqual(list(by_name.keys()), ["Imported Edge TTS"])
        self.assertIs(by_name["Imported Edge TTS"]["provider_configs"]["kokoro_gradio"]["compact"], False)
        self.assertIs(by_name["Imported Edge TTS"]["provider_configs"]["breeze_gradio"]["compact"], True)

        # Replacing or merging back into ConfigManager keeps compact=False.
        cfg.replace_library_snapshot(incoming)
        replaced_prof = next(
            p for p in cfg.get_audio()["profiles"].values()
            if p["name"] == "RemoteCompactOff"
        )
        self.assertIs(replaced_prof["provider_configs"]["breeze_gradio"]["compact"], False)
        self.assertNotIn("compact", replaced_prof["provider_configs"]["edge_tts"])

        cfg.merge_library(snap)
        merged_prof = next(
            p for p in cfg.get_audio()["profiles"].values()
            if p["name"] == "Imported Edge TTS"
        )
        self.assertIs(merged_prof["provider_configs"]["kokoro_gradio"]["compact"], False)


def _load_audio_suite():
    from tests import test_audio_studio_ui_and_batch as audio_suite
    return audio_suite


class CompactUILayoutContractTests(unittest.TestCase):
    def test_compact_checkbox_placed_after_language_combo_with_unchanged_dialog_size(self):
        tts_path = Path(__file__).resolve().parents[1] / "ainotepro" / "ui" / "tts_tab.py"
        source = tts_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TTSTab")
        build_ui = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_build_ui")
        body_src = ast.get_source_segment(source, build_ui)
        self.assertIn('QCheckBox("Compact")', body_src)
        tooltip_calls = [
            node.args[0].value
            for node in ast.walk(build_ui)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "setToolTip"
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "compact_check"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ]
        self.assertEqual(tooltip_calls, [EXPECTED_TOOLTIP])
        self.assertLess(body_src.index("h.addWidget(self.language_combo, 1)"), body_src.index("h.addWidget(self.compact_check)"))
        self.assertLess(body_src.index("h.addWidget(self.compact_check)"), body_src.index("root.addLayout(h)"))
        # Single top row, no extra rows added, dialog geometry unchanged.
        self.assertEqual(body_src.count("root.addLayout(h)"), 1)
        gui_src = (Path(__file__).resolve().parents[1] / "ainotepro" / "ainotepro_gui.py").read_text(encoding="utf-8")
        self.assertIn("self.resize(1000, 700)", gui_src)
        self.assertIn("self.setMinimumSize(870, 700)", gui_src)


class CompactUIAndBatchTests(unittest.TestCase):
    def setUp(self):
        self.suite = _load_audio_suite()
        if not self.suite._STUBBED:
            self.skipTest("Headless stub suite runs without system Qt")
        self.tts_tab = self.suite.tts_tab
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.media_dir = os.path.join(self.root, "media")
        os.makedirs(self.media_dir, exist_ok=True)
        self.col = self.suite._FakeCollection(
            self.media_dir,
            {
                1: {"Front": "Note one", "Audio": ""},
                2: {"Front": "Note two", "Audio": ""},
                3: {"Front": "Note three", "Audio": ""},
            },
        )
        self.tts_tab.mw.col = self.col
        self.infos = []
        self.warnings = []
        self.pending_tasks = []
        self.tts_tab.QMessageBox.next_response = self.tts_tab.QMessageBox.StandardButton.Yes

        def fake_task(target, success, failure):
            t = self.suite._ManualTask(target)
            t.finished_ok.connect(success)
            t.failed.connect(failure)
            t.start()
            self.pending_tasks.append(t)
            return t

        for p in (
            patch.object(manager, "USER_FILES_DIR", self.root),
            patch.object(manager, "CONFIG_FILE", os.path.join(self.root, "user_config.json")),
            patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(self.root, "missing")),
            patch.object(self.tts_tab, "_task", side_effect=fake_task),
            patch.object(self.tts_tab, "showInfo", side_effect=self.infos.append),
            patch.object(self.tts_tab, "showWarning", side_effect=self.warnings.append),
        ):
            p.start()
            self.addCleanup(p.stop)

        cfg = manager.ConfigManager()
        audio, rev = cfg.get_audio_snapshot()
        p1 = default_profile("ProfileOne", provider="kokoro_gradio")
        p1["source_field"] = "Front"
        p1["destination_field"] = "Audio"
        p1["provider_configs"]["edge_tts"]["voices"][0]["enabled"] = True
        p1["provider_configs"]["kokoro_gradio"]["voices"][0].update(enabled=True, voice="af_heart")
        p1["provider_configs"]["breeze_gradio"]["voices"][0].update(
            enabled=True, voice="registered:us_female__Emma", name="Emma"
        )
        p2 = default_profile("ProfileTwo", provider="breeze_gradio")
        p2["source_field"] = "Front"
        p2["destination_field"] = "Audio"
        p2["provider_configs"]["edge_tts"]["voices"][0]["enabled"] = True
        p2["provider_configs"]["breeze_gradio"]["compact"] = False
        p2["provider_configs"]["breeze_gradio"]["voices"][0].update(
            enabled=True, voice="registered:us_female__Emma", name="Emma"
        )
        p2["provider_configs"]["kokoro_gradio"]["voices"][0].update(enabled=True, voice="af_heart")
        audio["profiles"] = {
            "11111111-1111-1111-1111-111111111111": p1,
            "22222222-2222-2222-2222-222222222222": p2,
        }
        audio["last_profile_id"] = "11111111-1111-1111-1111-111111111111"
        cfg.replace_audio(audio, expected_revision=rev)

    def _new_tab(self, note_ids=None):
        tab = None
        parent = type("Parent", (), {
            "generate_button": self.tts_tab.QPushButton("Generate"),
            "tab_widget": type("Tabs", (), {"currentWidget": staticmethod(lambda: tab)})(),
        })()
        tab = self.tts_tab.TTSTab(parent=parent, note_ids=note_ids or [1, 2])
        return tab, parent

    def _resolve_probes(self):
        for t in list(self.pending_tasks):
            self.pending_tasks.remove(t)
            t.resolve_ok(["af_heart"])

    def _make_ready_studio(self, tab):
        for t in list(self.pending_tasks):
            self.pending_tasks.remove(t)
            t.resolve_ok(self.suite._make_studio_voices())

    def test_visibility_tooltip_per_provider_state_and_restart_persistence(self):
        tab, _ = self._new_tab()
        self._resolve_probes()

        # Kokoro: visible, default checked, exact label and tooltip.
        self.assertTrue(tab.compact_check.isVisible())
        self.assertEqual(tab.compact_check.text(), "Compact")
        self.assertEqual(tab.compact_check.toolTip(), EXPECTED_TOOLTIP)
        self.assertTrue(tab.compact_check.isChecked())

        # Uncheck Kokoro -> switch to Breeze (still True) -> switch to Edge (hidden) -> back to Kokoro (False).
        tab.compact_check.setChecked(False)
        tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("breeze_gradio"))
        self._make_ready_studio(tab)
        self.assertTrue(tab.compact_check.isVisible())
        self.assertTrue(tab.compact_check.isChecked())

        tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("edge_tts"))
        self.assertFalse(tab.compact_check.isVisible())
        for t in list(self.pending_tasks):
            self.pending_tasks.remove(t)
            t.resolve_ok({"Female": ["en-US-AriaNeural"], "Male": ["en-US-GuyNeural"]})

        tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("kokoro_gradio"))
        self.assertTrue(tab.compact_check.isVisible())
        self.assertFalse(tab.compact_check.isChecked())
        self.assertNotIn("compact", tab._draft["provider_configs"]["edge_tts"])

        # Save ProfileOne with Kokoro compact=False and Breeze compact=True, then switch to ProfileTwo.
        self.assertTrue(tab.save_profile())
        tab._on_profile_selection_changed(tab.profile_combo.findData("22222222-2222-2222-2222-222222222222"))
        self._make_ready_studio(tab)
        self.assertTrue(tab.compact_check.isVisible())
        self.assertFalse(tab.compact_check.isChecked())  # ProfileTwo Breeze compact=False

        # Copy ProfileTwo via Save As -> preserves compact=False independently.
        tab.profile_combo.setEditText("ProfileTwoCopy")
        self.assertTrue(tab.save_profile())
        tab.compact_check.setChecked(True)
        self.assertTrue(tab.save_profile())

        # Switch back to ProfileTwo -> still False; simulated Anki restart restores ProfileOne/ProfileTwo state.
        tab._on_profile_selection_changed(tab.profile_combo.findData("22222222-2222-2222-2222-222222222222"))
        self.assertFalse(tab.compact_check.isChecked())

        restarted, _ = self._new_tab()
        self.assertFalse(restarted.compact_check.isChecked())
        restarted._on_profile_selection_changed(restarted.profile_combo.findData("11111111-1111-1111-1111-111111111111"))
        self.assertFalse(restarted.compact_check.isChecked())
        restarted.generate_combo.setCurrentIndex(restarted.generate_combo.findData("breeze_gradio"))
        self.assertTrue(restarted.compact_check.isChecked())

    def test_legacy_profile_missing_compact_is_not_falsely_dirty(self):
        cfg = manager.ConfigManager()
        audio, rev = cfg.get_audio_snapshot()
        prof = audio["profiles"]["11111111-1111-1111-1111-111111111111"]
        del prof["provider_configs"]["kokoro_gradio"]["compact"]
        del prof["provider_configs"]["breeze_gradio"]["compact"]
        cfg.replace_audio(audio, expected_revision=rev)

        tab, _ = self._new_tab()
        self.assertTrue(tab.compact_check.isChecked())
        self.assertFalse(tab._is_dirty())
        self.assertTrue(tab.can_close())

    def test_preview_uses_compact_and_invalidates_inflight_preview_on_toggle(self):
        tab, _ = self._new_tab()
        self._resolve_probes()

        captured = []

        class FakeProvider:
            def __init__(self, name):
                self.name = name

            def generate(self, text, config):
                captured.append((self.name, text, copy.deepcopy(config)))
                return _valid_mp3_compact_48kbps()

        with (
            patch.object(self.tts_tab, "create_provider", side_effect=lambda _st, name, _c: FakeProvider(name)),
            patch.object(self.tts_tab, "play_preview") as play_mock,
        ):
            # 1. Start preview with compact=True, toggle compact to False before it finishes -> stale preview discarded!
            tab._preview(0)
            t1 = self.pending_tasks.pop()
            res1 = t1.target()
            tab.compact_check.setChecked(False)
            self.assertIsNone(tab._preview_pending)
            t1.resolve_ok(res1)
            play_mock.assert_not_called()
            self.assertIs(captured[-1][2]["compact"], True)

            # 2. Next preview uses compact=False and plays.
            tab._preview(0)
            t2 = self.pending_tasks.pop()
            res2 = t2.target()
            t2.resolve_ok(res2)
            self.assertEqual(play_mock.call_count, 1)
            self.assertIs(captured[-1][2]["compact"], False)

            # 3. Breeze preview passes compact=True/False properly; Edge preview omits compact.
            tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("breeze_gradio"))
            self._make_ready_studio(tab)
            tab.compact_check.setChecked(False)
            tab._preview(0)
            t3 = self.pending_tasks.pop()
            t3.resolve_ok(t3.target())
            self.assertEqual(captured[-1][0], "breeze_gradio")
            self.assertIs(captured[-1][2]["compact"], False)

            tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("edge_tts"))
            for t in list(self.pending_tasks):
                self.pending_tasks.remove(t)
                t.resolve_ok({"Female": ["en-US-AriaNeural"], "Male": ["en-US-GuyNeural"]})
            tab._preview(0)
            t4 = self.pending_tasks.pop()
            t4.resolve_ok(t4.target())
            self.assertEqual(captured[-1][0], "edge_tts")
            self.assertNotIn("compact", captured[-1][2])

    def test_single_and_batch_generation_freeze_compact_in_snapshot(self):
        tab, _ = self._new_tab(note_ids=[1, 2, 3])
        self._resolve_probes()
        tab.compact_check.setChecked(False)

        captured = []

        class FakeProvider:
            def __init__(self, name):
                self.name = name

            def generate(self, text, config):
                captured.append((self.name, text, copy.deepcopy(config)))
                return _valid_mp3_standard()

        with patch.object(self.tts_tab, "create_provider", side_effect=lambda _st, name, _c: FakeProvider(name)):
            tab.on_generate_tts()
            self.assertTrue(tab._running)
            # Toggle UI checkbox mid-batch -> must NOT mutate the running batch snapshot!
            t1 = self.pending_tasks.pop()
            tab.compact_check.setChecked(True)
            t1.resolve_ok(t1.target())
            t2 = self.pending_tasks.pop()
            t2.resolve_ok(t2.target())
            t3 = self.pending_tasks.pop()
            t3.resolve_ok(t3.target())

        self.assertFalse(tab._running)
        self.assertEqual(tab._results, {"success": 3})
        self.assertEqual(len(captured), 3)
        for name, _text, cfg in captured:
            self.assertEqual(name, "kokoro_gradio")
            self.assertIs(cfg["compact"], False)

        # Single-note Breeze generation with compact=True (after saving draft/UI state).
        captured.clear()
        tab2, _ = self._new_tab(note_ids=[1])
        tab2._on_profile_selection_changed(tab2.profile_combo.findData("22222222-2222-2222-2222-222222222222"))
        self._make_ready_studio(tab2)
        tab2.compact_check.setChecked(True)
        self.col.notes[1]["Audio"] = ""
        tab2.replace_check.setChecked(True)
        with patch.object(self.tts_tab, "create_provider", side_effect=lambda _st, name, _c: FakeProvider(name)):
            tab2.on_generate_tts()
            t = self.pending_tasks.pop()
            tab2.compact_check.setChecked(False)
            t.resolve_ok(t.target())
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0][0], "breeze_gradio")
        self.assertIs(captured[0][2]["compact"], True)

        # Edge-TTS batch never receives compact.
        captured.clear()
        tab3, _ = self._new_tab(note_ids=[2])
        self._make_ready_studio(tab3)
        tab3.generate_combo.setCurrentIndex(tab3.generate_combo.findData("edge_tts"))
        for t in list(self.pending_tasks):
            self.pending_tasks.remove(t)
            t.resolve_ok({"Female": ["en-US-AriaNeural"], "Male": ["en-US-GuyNeural"]})
        self.col.notes[2]["Audio"] = ""
        tab3.replace_check.setChecked(True)
        with patch.object(self.tts_tab, "create_provider", side_effect=lambda _st, name, _c: FakeProvider(name)):
            tab3.on_generate_tts()
            t = self.pending_tasks.pop()
            t.resolve_ok(t.target())
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0][0], "edge_tts")
        self.assertNotIn("compact", captured[0][2])


if __name__ == "__main__":
    unittest.main()
