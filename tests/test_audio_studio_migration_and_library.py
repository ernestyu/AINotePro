"""Tests for Studio Audio profile migration, pre-Studio backup, Library v1/v2, and B01/F02/F05/F06."""
from __future__ import annotations

import base64
import copy
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ainotepro.config import manager
from ainotepro.config.audio_profiles import (
    default_breeze_config,
    default_profile,
    migrate_audio,
    validate_audio,
)
from ainotepro.core.prompt_bundle import (
    FORMAT,
    VERSION,
    make_bundle,
    merge_audio_profiles,
    merge_bundles,
    parse_bundle,
    parse_bundle_with_version,
    serialize_bundle,
)
from ainotepro.services import github_prompts as gh
from ainotepro.services.audio._gradio_transport import (
    BREEZE_CATEGORY_MAP,
    breeze_accent_gender,
)


def _v1_profile(name="English", *, kokoro_voice="af_heart", kokoro_accent="American", kokoro_gender="Female"):
    return {
        "schema_version": 2,
        "name": name,
        "provider": "edge_tts",
        "source_field": "Front",
        "destination_field": "Audio",
        "random_strategy": "uniform_per_note",
        "provider_configs": {
            "edge_tts": {
                "language_code": "en",
                "voices": [
                    {"enabled": True, "voice": "en-US-AriaNeural", "gender": "Female", "speed": 0, "volume": 0, "pitch": 0, "preview_text": ""},
                    {"enabled": False, "voice": "", "gender": "Female", "speed": 0, "volume": 0, "pitch": 0, "preview_text": ""},
                    {"enabled": False, "voice": "", "gender": "Female", "speed": 0, "volume": 0, "pitch": 0, "preview_text": ""},
                    {"enabled": False, "voice": "", "gender": "Female", "speed": 0, "volume": 0, "pitch": 0, "preview_text": ""},
                ],
            },
            "kokoro_gradio": {
                "base_url": "http://127.0.0.1:7860",
                "language": "en",
                "voices": [
                    {"enabled": False, "voice": kokoro_voice, "accent": kokoro_accent, "gender": kokoro_gender, "speed": 1.0, "preview_text": ""},
                    {"enabled": False, "voice": "", "accent": "American", "gender": "Female", "speed": 1.0, "preview_text": ""},
                    {"enabled": False, "voice": "", "accent": "American", "gender": "Female", "speed": 1.0, "preview_text": ""},
                    {"enabled": False, "voice": "", "accent": "American", "gender": "Female", "speed": 1.0, "preview_text": ""},
                ],
            },
        },
    }


def _v1_bundle(profiles=None, easy=None, advanced=None):
    return {
        "format": FORMAT,
        "version": 1,
        "prompts": {"easy": easy or {}, "advanced": advanced or {}},
        "audio_profiles": profiles if profiles is not None else [_v1_profile()],
    }


class FakeGitHubResponse:
    def __init__(self, body):
        self.body = body
        self.status = 200
        self.headers = {"X-GitHub-Request-Id": "req-1"}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _limit):
        return json.dumps(self.body).encode("utf-8")


class AudioStudioMigrationAndLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.config_path = os.path.join(self.root, "user_config.json")
        self.backup_path = self.config_path + ".pre-studio-audio.bak"
        self.v2_backup_path = self.config_path + ".pre-audio-v2.bak"
        for p in (
            patch.object(manager, "USER_FILES_DIR", self.root),
            patch.object(manager, "CONFIG_FILE", self.config_path),
            patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(self.root, "missing-legacy")),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_t04c_breeze_single_category_persistence_and_derived_metadata(self):
        # All categories derive Accent/Gender without persisting duplicate fields (B01).
        for cat, (lang, accent, gender) in BREEZE_CATEGORY_MAP.items():
            self.assertEqual(breeze_accent_gender(cat), (accent, gender))
            p = default_profile("Studio")
            breeze = p["provider_configs"]["breeze_gradio"]
            breeze["language"] = lang
            for v in breeze["voices"]:
                v["category"] = cat
            if cat == "registered":
                v_id = "registered:legacy_custom"
            else:
                v_id = f"registered:{cat}__Emma"
            breeze["voices"][0]["enabled"] = True
            breeze["voices"][0]["voice"] = v_id
            breeze["voices"][0]["name"] = "Display Hint"
            bundle = make_bundle({}, {}, [p])
            self.assertEqual(bundle["version"], 2)
            encoded = serialize_bundle(bundle).decode("utf-8")
            parsed = parse_bundle(json.loads(encoded))
            saved_voices = parsed["audio_profiles"][0]["provider_configs"]["breeze_gradio"]["voices"]
            for sv in saved_voices:
                self.assertEqual(set(sv.keys()), {"enabled", "voice", "name", "category", "speed", "preview_text"})
                self.assertNotIn("accent", sv)
                self.assertNotIn("gender", sv)
            self.assertEqual(saved_voices[0]["voice"], v_id)
            self.assertEqual(saved_voices[0]["name"], "Display Hint")

            # Reject Breeze voice dict containing duplicate accent or gender keys.
            bad_p = copy.deepcopy(p)
            bad_p["provider_configs"]["breeze_gradio"]["voices"][0]["accent"] = "American"
            with self.assertRaisesRegex(ValueError, "accent/gender"):
                validate_audio({
                    "schema_version": 2,
                    "profiles": {"legacy-edge-default": bad_p},
                    "last_profile_id": "legacy-edge-default",
                    "migration": {"legacy_edge_v1_done": True},
                })
            with self.assertRaisesRegex(ValueError, "accent/gender"):
                parse_bundle({
                    "format": FORMAT, "version": 2,
                    "prompts": {"easy": {}, "advanced": {}},
                    "audio_profiles": [bad_p],
                })

            # Differing Breeze display hint name does NOT create numbered duplicate on merge.
            p2 = copy.deepcopy(p)
            p2["provider_configs"]["breeze_gradio"]["voices"][0]["name"] = "Different Hint"
            merged, stats = merge_audio_profiles([p], [p2])
            self.assertEqual(len(merged), 1)
            self.assertEqual(stats["unchanged"], 1)

        # Unsupported instruction/seed/cfg fields are never exported or persisted in defaults.
        for forbidden in ("instruction", "cfg_scale", "seed"):
            self.assertNotIn(forbidden, json.dumps(default_breeze_config()))

    def test_t05a_v1_and_equivalent_v2_normalize_idempotently_without_duplicates(self):
        v1 = _v1_bundle([_v1_profile("Shared")])
        v2_prof = default_profile("Shared")
        v2_prof["source_field"] = "Front"
        v2_prof["destination_field"] = "Audio"
        v2_prof["provider_configs"]["edge_tts"]["voices"][0]["enabled"] = True
        v2_prof["provider_configs"]["kokoro_gradio"]["voices"] = [
            {"enabled": False, "voice": "af_heart", "accent": "American", "locale": "en-US", "gender": "Female", "speed": 1.0, "preview_text": ""},
            {"enabled": False, "voice": "", "accent": "American", "locale": "en-US", "gender": "Female", "speed": 1.0, "preview_text": ""},
            {"enabled": False, "voice": "", "accent": "American", "locale": "en-US", "gender": "Female", "speed": 1.0, "preview_text": ""},
            {"enabled": False, "voice": "", "accent": "American", "locale": "en-US", "gender": "Female", "speed": 1.0, "preview_text": ""},
        ]
        v2 = make_bundle({}, {}, [v2_prof])

        merged_12, stats_12 = merge_bundles(v1, v2)
        self.assertEqual(stats_12["audio_profiles"]["added"], 0)
        self.assertEqual([p["name"] for p in merged_12["audio_profiles"]], ["Shared"])

        merged_21, stats_21 = merge_bundles(v2, v1)
        self.assertEqual(stats_21["audio_profiles"]["added"], 0)
        self.assertEqual(merged_12, merged_21)

        # Real Studio diff preserves numbered conflict behavior.
        v2_diff = copy.deepcopy(v2)
        v2_diff["audio_profiles"][0]["provider_configs"]["breeze_gradio"]["voices"][0]["enabled"] = True
        v2_diff["audio_profiles"][0]["provider_configs"]["breeze_gradio"]["voices"][0]["voice"] = "registered:us_female__Emma"
        merged_diff, stats_diff = merge_bundles(v1, v2_diff)
        self.assertEqual([p["name"] for p in merged_diff["audio_profiles"]], ["Shared", "Shared (1)"])
        self.assertEqual(stats_diff["audio_profiles"]["added"], 1)

    def test_t05b_v1_rejection_of_v2_semantics_and_github_v1_to_v2_upgrade_put(self):
        # v1 bundle smuggled with breeze_gradio or non-English Kokoro must fail.
        bad_v1_breeze = _v1_bundle([default_profile("Smuggled")])
        with self.assertRaises(ValueError):
            parse_bundle(bad_v1_breeze)

        bad_v1_kokoro = _v1_bundle([_v1_profile("ZH", kokoro_voice="zf_xiaobei", kokoro_accent="Mandarin")])
        bad_v1_kokoro["audio_profiles"][0]["provider_configs"]["kokoro_gradio"]["language"] = "zh"
        with self.assertRaises(ValueError):
            parse_bundle(bad_v1_kokoro)

        # Remote v1 with identical business content triggers an explicit v2 upgrade PUT on Save.
        v1 = _v1_bundle([_v1_profile("English")], easy={"A": "1"}, advanced={})
        local = parse_bundle(v1)
        writes = []

        def open_(req, timeout):
            if req.get_method() == "GET":
                return FakeGitHubResponse({
                    "type": "file", "encoding": "base64", "sha": "sha-v1",
                    "content": base64.b64encode(json.dumps(v1).encode()).decode(),
                })
            writes.append(json.loads(req.data))
            return FakeGitHubResponse({"commit": {"sha": "sha-v2"}})

        with patch.object(gh._OPENER, "open", side_effect=open_):
            res = gh.save_to_github({"repository": "user/repo", "branch": "main", "path": "lib.json"}, "tok", local)
        self.assertTrue(res["changed"])
        self.assertTrue(res["upgraded_version"])
        self.assertEqual(len(writes), 1)
        uploaded = json.loads(base64.b64decode(writes[0]["content"]))
        self.assertEqual(uploaded["version"], 2)

        # Remote v2 with equivalent business content does zero PUTs.
        writes.clear()
        with patch.object(gh._OPENER, "open", side_effect=lambda req, timeout: (
            FakeGitHubResponse({
                "type": "file", "encoding": "base64", "sha": "sha-v2",
                "content": base64.b64encode(serialize_bundle(local)).decode(),
            }) if req.get_method() == "GET" else writes.append("PUT")
        )):
            res2 = gh.save_to_github({"repository": "user/repo", "branch": "main", "path": "lib.json"}, "tok", local)
        self.assertFalse(res2["changed"])
        self.assertFalse(res2["upgraded_version"])
        self.assertEqual(writes, [])

        # Unknown remote version is rejected by Load, but overwritten by Save using its SHA.
        bad_remote = dict(local, version=99)
        with patch.object(gh._OPENER, "open", return_value=FakeGitHubResponse({
            "type": "file", "encoding": "base64", "sha": "sha-99",
            "content": base64.b64encode(json.dumps(bad_remote).encode()).decode(),
        })):
            with self.assertRaises(ValueError):
                gh.load_from_github({"repository": "user/repo", "branch": "main", "path": "lib.json"}, "tok")

        writes.clear()
        with patch.object(gh._OPENER, "open", side_effect=lambda req, timeout: (
            FakeGitHubResponse({
                "type": "file", "encoding": "base64", "sha": "sha-99",
                "content": base64.b64encode(json.dumps(bad_remote).encode()).decode(),
            }) if req.get_method() == "GET" else (
                writes.append(json.loads(req.data)) or FakeGitHubResponse({"commit": {"sha": "sha-new"}})
            )
        )):
            res3 = gh.save_to_github({"repository": "user/repo", "branch": "main", "path": "lib.json"}, "tok", local)
        self.assertTrue(res3["changed"])
        self.assertFalse(res3["upgraded_version"])
        self.assertEqual(writes[0]["sha"], "sha-99")
        self.assertEqual(json.loads(base64.b64decode(writes[0]["content"])), local)

    def test_t05c_github_409_conflict_refetches_sha_and_saves_local_snapshot(self):
        local_prof = default_profile("LocalStudio")
        local_prof["provider"] = "breeze_gradio"
        local_prof["provider_configs"]["breeze_gradio"]["voices"][0].update(enabled=True, voice="registered:us_female__Emma")
        local = make_bundle({"L": "1"}, {}, [local_prof])

        concurrent_prof = default_profile("ConcurrentStudio")
        concurrent_prof["provider"] = "breeze_gradio"
        concurrent_prof["provider_configs"]["breeze_gradio"]["voices"][0].update(enabled=True, voice="registered:zh_female__Ruolan")
        concurrent_prof["provider_configs"]["breeze_gradio"]["language"] = "zh"
        concurrent_prof["provider_configs"]["breeze_gradio"]["voices"][0]["category"] = "zh_female"
        for i in range(1, 4):
            concurrent_prof["provider_configs"]["breeze_gradio"]["voices"][i]["category"] = "zh_female"

        v1_initial = _v1_bundle([_v1_profile("Initial")], easy={"R": "1"})
        v2_concurrent = merge_bundles(v1_initial, make_bundle({"C": "2"}, {}, [concurrent_prof]))[0]

        get_count = 0
        puts = []

        def open_(req, timeout):
            nonlocal get_count
            if req.get_method() == "GET" and "/contents/" in req.full_url:
                get_count += 1
                if get_count == 1:
                    return FakeGitHubResponse({
                        "type": "file", "encoding": "base64", "sha": "sha-1",
                        "content": base64.b64encode(json.dumps(v1_initial).encode()).decode(),
                    })
                return FakeGitHubResponse({
                    "type": "file", "encoding": "base64", "sha": "sha-2",
                    "content": base64.b64encode(serialize_bundle(v2_concurrent)).decode(),
                })
            if req.get_method() == "GET":
                return FakeGitHubResponse({"ok": True})
            payload = json.loads(req.data)
            puts.append(payload)
            if len(puts) == 1:
                from urllib.error import HTTPError
                raise HTTPError(req.full_url, 409, "Conflict", {}, None)
            return FakeGitHubResponse({"commit": {"sha": "sha-3"}})

        with patch.object(gh._OPENER, "open", side_effect=open_):
            res = gh.save_to_github({"repository": "user/repo", "branch": "main", "path": "lib.json"}, "tok", local)
        self.assertTrue(res["changed"])
        self.assertEqual(len(puts), 2)
        self.assertEqual(puts[0]["sha"], "sha-1")
        self.assertEqual(puts[1]["sha"], "sha-2")
        final_uploaded = json.loads(base64.b64decode(puts[1]["content"]))
        self.assertEqual(final_uploaded["version"], 2)
        self.assertEqual([p["name"] for p in final_uploaded["audio_profiles"]],
                         ["LocalStudio"])
        self.assertEqual(final_uploaded, local)

    def test_t05d_fixed_historical_v1_parser_rejects_v2(self):
        # Verify the fixed pre-D04 v1 parser at SPEC commit 46d5e6a6 rejects v2 payloads.
        repo_root = Path(__file__).resolve().parents[1]
        git_bin = "/Library/Developer/CommandLineTools/usr/bin/git"
        if not os.path.exists(git_bin):
            git_bin = "git"
        old_src = subprocess.check_output(
            [git_bin, "show", "46d5e6a6c673ffae1df2d28dd3b4da7074831dc4:ainotepro/core/prompt_bundle.py"],
            cwd=repo_root,
            text=True,
        )
        old_audio = subprocess.check_output(
            [git_bin, "show", "46d5e6a6c673ffae1df2d28dd3b4da7074831dc4:ainotepro/config/audio_profiles.py"],
            cwd=repo_root,
            text=True,
        )
        with tempfile.TemporaryDirectory() as pkg_tmp:
            pkg = Path(pkg_tmp) / "old_pkg"
            (pkg / "config").mkdir(parents=True)
            (pkg / "core").mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "config" / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "core" / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "config" / "audio_profiles.py").write_text(old_audio, encoding="utf-8")
            (pkg / "core" / "prompt_bundle.py").write_text(old_src, encoding="utf-8")
            import importlib
            import sys
            sys.path.insert(0, pkg_tmp)
            try:
                old_bundle_mod = importlib.import_module("old_pkg.core.prompt_bundle")
                v2_payload = make_bundle({"A": "1"}, {}, [default_profile("English")])
                with self.assertRaises(ValueError):
                    old_bundle_mod.parse_bundle(v2_payload)
            finally:
                sys.path.remove(pkg_tmp)
                for mod in list(sys.modules):
                    if mod == "old_pkg" or mod.startswith("old_pkg."):
                        del sys.modules[mod]

    def test_t05e_pre_studio_backup_failure_isolation_and_entry_guards(self):
        # 1. Brand-new config does not create .pre-studio-audio.bak.
        cfg_fresh = manager.ConfigManager()
        self.assertFalse(os.path.exists(self.backup_path))
        self.assertIn("breeze_gradio", cfg_fresh.get_audio()["profiles"]["legacy-edge-default"]["provider_configs"])

        # 2. Existing pre-Studio V2 config (even with pre-existing .pre-audio-v2.bak) creates exact byte backup.
        os.unlink(self.config_path)
        Path(self.v2_backup_path).write_bytes(b"old-v2-backup")
        pre_studio = {
            "text": {"provider": "openai", "prompts": {"P": "keep"}, "secret_note": "keep-bytes"},
            "audio": {
                "schema_version": 2,
                "last_profile_id": "11111111-1111-1111-1111-111111111111",
                "migration": {"legacy_edge_v1_done": True},
                "profiles": {
                    "11111111-1111-1111-1111-111111111111": _v1_profile("UserVoice"),
                },
            },
        }
        orig_bytes = json.dumps(pre_studio).encode("utf-8")
        Path(self.config_path).write_bytes(orig_bytes)
        os.chmod(self.config_path, 0o644)

        cfg = manager.ConfigManager()
        self.assertEqual(Path(self.v2_backup_path).read_bytes(), b"old-v2-backup")
        self.assertTrue(os.path.exists(self.backup_path))
        self.assertEqual(Path(self.backup_path).read_bytes(), orig_bytes)
        self.assertEqual(stat.S_IMODE(os.stat(self.backup_path).st_mode) & 0o077, 0)
        self.assertIn("11111111-1111-1111-1111-111111111111", cfg.get_audio()["profiles"])

        # Second startup does not overwrite backup or rewrite config.
        disk_after = Path(self.config_path).read_bytes()
        manager.ConfigManager()
        self.assertEqual(Path(self.config_path).read_bytes(), disk_after)
        self.assertEqual(Path(self.backup_path).read_bytes(), orig_bytes)

        # 3. Backup creation failure prevents overwriting user_config.json.
        os.unlink(self.backup_path)
        Path(self.config_path).write_bytes(orig_bytes)
        with patch.object(manager.ConfigManager, "_ensure_studio_backup", side_effect=RuntimeError("disk full")):
            with self.assertRaisesRegex(RuntimeError, "disk full"):
                manager.ConfigManager()
        self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)

        # 4. Atomic write failure after backup succeeds; next startup reuses matching backup;
        #    mismatching existing backup blocks migration without overwriting backup or config.
        with patch.object(manager.ConfigManager, "_atomic_write", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                manager.ConfigManager()
        self.assertEqual(Path(self.backup_path).read_bytes(), orig_bytes)
        self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)
        # Retry succeeds when backup matches original bytes.
        cfg_retry = manager.ConfigManager()
        self.assertIn("breeze_gradio", cfg_retry.get_audio()["profiles"]["11111111-1111-1111-1111-111111111111"]["provider_configs"])

        # Mismatched backup blocks new migration without touching backup or config.
        Path(self.config_path).write_bytes(orig_bytes)
        Path(self.backup_path).write_bytes(b"different-backup")
        with self.assertRaisesRegex(RuntimeError, "differs"):
            manager.ConfigManager()
        self.assertEqual(Path(self.backup_path).read_bytes(), b"different-backup")
        self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)

        # F18: Identical-byte existing backup with overly permissive mode (0644) or symlink is rejected!
        Path(self.backup_path).write_bytes(orig_bytes)
        os.chmod(self.backup_path, 0o644)
        with self.assertRaisesRegex(RuntimeError, "permissive"):
            manager.ConfigManager()
        self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)
        self.assertEqual(stat.S_IMODE(os.stat(self.backup_path).st_mode), 0o644)

        os.unlink(self.backup_path)
        secret_target = os.path.join(self.root, "target.json")
        Path(secret_target).write_bytes(orig_bytes)
        os.chmod(secret_target, 0o600)
        os.symlink(secret_target, self.backup_path)
        with self.assertRaisesRegex(RuntimeError, "unsafe|unreadable|symlink"):
            manager.ConfigManager()
        self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)
        os.unlink(self.backup_path)

        # F18: Identical-byte existing backup with stricter/valid 0600 mode IS reused safely.
        Path(self.backup_path).write_bytes(orig_bytes)
        os.chmod(self.backup_path, 0o600)
        cfg_reused = manager.ConfigManager()
        self.assertIn("breeze_gradio", cfg_reused.get_audio()["profiles"]["11111111-1111-1111-1111-111111111111"]["provider_configs"])
        self.assertEqual(Path(self.backup_path).read_bytes(), orig_bytes)

        # 5. Malformed breeze_gradio is rejected (not silently repaired).
        os.unlink(self.backup_path)
        bad_studio = copy.deepcopy(pre_studio)
        bad_studio["audio"]["profiles"]["11111111-1111-1111-1111-111111111111"]["provider_configs"]["breeze_gradio"] = {"bad": True}
        bad_bytes = json.dumps(bad_studio).encode("utf-8")
        Path(self.config_path).write_bytes(bad_bytes)
        with self.assertRaises(ValueError):
            manager.ConfigManager()
        self.assertEqual(Path(self.config_path).read_bytes(), bad_bytes)
        self.assertFalse(os.path.exists(self.backup_path))

        # 6. Entry-point protection: unmigrated disk baseline cannot be bypassed via _replace_raw/snapshots/merge.
        Path(self.config_path).write_bytes(orig_bytes)
        for call in (
            lambda: cfg_retry.get_audio_snapshot(),
            lambda: cfg_retry.library_snapshot(),
            lambda: cfg_retry.replace_audio(cfg_retry.get_audio()),
            lambda: cfg_retry.update_text_fields({"advanced_batch_size": 2}),
            lambda: cfg_retry.merge_library(make_bundle({"New": "x"}, {}, [])),
        ):
            with self.assertRaises(ValueError):
                call()
        self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)

    def test_t05f_portable_library_identity_and_local_uuid_preservation(self):
        cfg = manager.ConfigManager()
        audio, _rev = cfg.get_audio_snapshot()
        orig_pid = next(iter(audio["profiles"]))
        audio["profiles"][orig_pid]["provider_configs"]["breeze_gradio"]["language"] = "en"
        cfg.replace_audio(audio)

        snap = cfg.library_snapshot()
        for prof in snap["audio_profiles"]:
            for forbidden in ("id", "profile_id", "last_profile_id"):
                self.assertNotIn(forbidden, prof)
        for bad_key in ("id", "profile_id", "last_profile_id"):
            bad = copy.deepcopy(snap)
            bad["audio_profiles"][0][bad_key] = "local-uuid"
            with self.assertRaises(ValueError):
                parse_bundle(bad)

        # Equivalent import keeps existing UUID and last_profile_id.
        cfg.merge_library(snap)
        after_eq = cfg.get_audio()
        self.assertEqual(list(after_eq["profiles"].keys()), [orig_pid])
        self.assertEqual(after_eq["last_profile_id"], orig_pid)

        # New profile gets one new UUID; repeating same import does not allocate extra UUIDs.
        new_p = default_profile("Studio New", provider="breeze_gradio")
        new_p["provider_configs"]["breeze_gradio"]["voices"][0].update(
            enabled=True, voice="registered:us_female__94bdf4a3e0e24dd59e19ae73bbfa4bb3", name="Emma"
        )
        incoming = make_bundle({}, {}, [new_p])
        cfg.merge_library(incoming)
        after_add = cfg.get_audio()
        self.assertEqual(len(after_add["profiles"]), 2)
        self.assertIn(orig_pid, after_add["profiles"])
        self.assertEqual(after_add["last_profile_id"], orig_pid)
        added_pid = next(k for k in after_add["profiles"] if k != orig_pid)
        self.assertEqual(
            after_add["profiles"][added_pid]["provider_configs"]["breeze_gradio"]["voices"][0]["voice"],
            "registered:us_female__94bdf4a3e0e24dd59e19ae73bbfa4bb3",
        )
        cfg.merge_library(incoming)
        self.assertEqual(set(cfg.get_audio()["profiles"].keys()), {orig_pid, added_pid})

    def test_f18_nonregular_fifo_and_directory_backup_rejected_without_blocking(self):
        import time

        v1 = {
            "provider": "edge_tts",
            "edge_tts": {"language_name": "English (United States)", "voices": [{"voice": "en-US-AriaNeural"}]},
            "kokoro_gradio": {"base_url": "http://127.0.0.1:7860", "voices": []},
        }
        orig_bytes = json.dumps({"audio": v1}).encode("utf-8")
        Path(self.config_path).write_bytes(orig_bytes)

        if hasattr(os, "mkfifo"):
            os.mkfifo(self.backup_path, 0o600)
            t0 = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, "regular file"):
                manager.ConfigManager()
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)
            self.assertTrue(stat.S_ISFIFO(os.lstat(self.backup_path).st_mode))
            os.unlink(self.backup_path)

        os.mkdir(self.backup_path, 0o700)
        try:
            with self.assertRaises(RuntimeError):
                manager.ConfigManager()
            self.assertEqual(Path(self.config_path).read_bytes(), orig_bytes)
            self.assertTrue(os.path.isdir(self.backup_path))
        finally:
            os.rmdir(self.backup_path)


if __name__ == "__main__":
    unittest.main()
