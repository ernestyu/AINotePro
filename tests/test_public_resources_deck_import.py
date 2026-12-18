"""Tests for retained native demo-deck import coordinator and Anki capability gating (R08, R09)."""
from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from ainotepro.core.public_resources import AssetSpec, DeckLocale, DemoDeckEntry
from ainotepro.ui.public_deck_import import (
    PublicDeckImportCoordinator,
    _ACTIVE_DECK_IMPORTS,
    check_deck_import_eligibility,
)


def _deck_entry(min_anki="23.10") -> DemoDeckEntry:
    return DemoDeckEntry(
        id="active-english",
        kind="demo-deck",
        status="published",
        category="language-learning",
        order=1,
        min_anki_version=min_anki,
        en=DeckLocale(title="Active English", summary="Summary", description="Desc"),
        zh=DeckLocale(title="主动英语", summary="摘要", description="描述"),
        package=AssetSpec(path="decks/active-english/deck.apkg", bytes=128, sha256="a" * 64),
        previews=(),
        related_recipe_ids=(),
    )


def _fake_anki_modules(*, version="24.06", auto_run=True, fail_exc=None, fail_submit=False, has_api=True):
    aqt = types.ModuleType("aqt")
    operations = types.ModuleType("aqt.operations")
    anki = types.ModuleType("anki")
    collection = types.ModuleType("anki.collection")
    buildinfo = types.ModuleType("anki.buildinfo")
    buildinfo.version = version

    class FakeImportAnkiPackageOptions:
        def __init__(self, *, merge_notetypes, with_scheduling, with_deck_configs):
            self.merge_notetypes = merge_notetypes
            self.with_scheduling = with_scheduling
            self.with_deck_configs = with_deck_configs

    class FakeImportAnkiPackageRequest:
        def __init__(self, *, package_path, options):
            self.package_path = package_path
            self.options = options

    if has_api:
        collection.ImportAnkiPackageOptions = FakeImportAnkiPackageOptions
        collection.ImportAnkiPackageRequest = FakeImportAnkiPackageRequest

    class FakeCollection:
        def __init__(self):
            self.db = object()
            self.requests = []

        if has_api:
            def import_anki_package(self, request):
                self.requests.append(request)
                if fail_exc is not None:
                    raise fail_exc
                return {"imported": True}

    col = FakeCollection()

    class FakeMainWindow:
        def __init__(self):
            self.col = col
            self.resets = 0

        def reset(self):
            self.resets += 1

    mw = FakeMainWindow()
    aqt.mw = mw

    pending_ops = []

    class FakeCollectionOp:
        def __init__(self, *, parent, op):
            self.parent = parent
            self.op = op
            self.success_cb = None
            self.failure_cb = None
            self.initiator = None
            pending_ops.append(self)

        def success(self, cb):
            self.success_cb = cb
            return self

        def failure(self, cb):
            self.failure_cb = cb
            return self

        def run_in_background(self, initiator):
            self.initiator = initiator
            if fail_submit:
                raise RuntimeError("queue failure")
            if auto_run:
                self.complete()

        def complete(self):
            try:
                res = self.op(mw.col)
            except Exception as exc:
                self.failure_cb(exc)
            else:
                self.success_cb(res)

    operations.CollectionOp = FakeCollectionOp
    aqt.operations = operations
    anki.collection = collection
    anki.buildinfo = buildinfo

    modules = {
        "aqt": aqt,
        "aqt.operations": operations,
        "anki": anki,
        "anki.collection": collection,
        "anki.buildinfo": buildinfo,
    }
    return modules, mw, pending_ops


class PublicDeckImportTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(len(_ACTIVE_DECK_IMPORTS), 0)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def _make_temp_apkg(self) -> str:
        path = os.path.join(self.temp.name, "demo.apkg")
        with open(path, "wb") as stream:
            stream.write(b"PK\x03\x04demo")
        return path

    def test_coordinator_uses_exact_import_options_and_retains_temp_until_settled(self):
        pkg_path = self._make_temp_apkg()
        modules, mw, pending_ops = _fake_anki_modules(auto_run=False)
        settled = []
        with patch.dict(sys.modules, modules):
            coord = PublicDeckImportCoordinator(
                pkg_path,
                "Active English",
                on_settled=lambda ok, msg, res: settled.append((ok, msg, res)),
            )
            started = coord.start()
            self.assertTrue(started)
            self.assertIn(coord, _ACTIVE_DECK_IMPORTS)
            self.assertTrue(os.path.exists(pkg_path))
            self.assertEqual(len(pending_ops), 1)
            self.assertIs(pending_ops[0].parent, mw)
            self.assertIs(pending_ops[0].initiator, mw)

            # Now complete the background CollectionOp
            pending_ops[0].complete()

        self.assertEqual(len(_ACTIVE_DECK_IMPORTS), 0)
        self.assertFalse(os.path.exists(pkg_path))
        self.assertEqual(mw.resets, 1)
        self.assertEqual(len(mw.col.requests), 1)
        req = mw.col.requests[0]
        self.assertEqual(req.package_path, pkg_path)
        self.assertIs(req.options.merge_notetypes, True)
        self.assertIs(req.options.with_scheduling, False)
        self.assertIs(req.options.with_deck_configs, False)
        self.assertEqual(settled[0][0], True)

    def test_detach_callbacks_does_not_cancel_started_import_and_cleans_up_after_settle(self):
        pkg_path = self._make_temp_apkg()
        modules, mw, pending_ops = _fake_anki_modules(auto_run=False)
        callback_hits = []
        with patch.dict(sys.modules, modules):
            coord = PublicDeckImportCoordinator(
                pkg_path,
                "Active English",
                on_settled=lambda *args: callback_hits.append(args),
            )
            self.assertTrue(coord.start())
            # Simulate dialog close before CollectionOp completes
            coord.detach_callbacks()
            self.assertTrue(os.path.exists(pkg_path))
            self.assertIn(coord, _ACTIVE_DECK_IMPORTS)
            pending_ops[0].complete()

        self.assertEqual(callback_hits, [])
        self.assertEqual(mw.resets, 1)
        self.assertEqual(len(mw.col.requests), 1)
        self.assertFalse(os.path.exists(pkg_path))
        self.assertEqual(len(_ACTIVE_DECK_IMPORTS), 0)

    def test_import_failure_does_not_claim_rollback_and_cleans_temp_file(self):
        pkg_path = self._make_temp_apkg()
        modules, mw, _pending = _fake_anki_modules(
            auto_run=True, fail_exc=RuntimeError("corrupt apkg")
        )
        settled = []
        with patch.dict(sys.modules, modules):
            coord = PublicDeckImportCoordinator(
                pkg_path,
                "Active English",
                on_settled=lambda ok, msg, res: settled.append((ok, msg, res)),
            )
            coord.start()

        self.assertEqual(mw.resets, 0)
        self.assertFalse(os.path.exists(pkg_path))
        self.assertEqual(len(_ACTIVE_DECK_IMPORTS), 0)
        ok, msg, _res = settled[0]
        self.assertFalse(ok)
        self.assertIn("partial changes", msg.lower())
        self.assertNotIn("rolled back", msg.lower())

        # Submission exception also settles conservatively
        pkg_path2 = self._make_temp_apkg()
        modules2, mw2, _pending2 = _fake_anki_modules(fail_submit=True)
        settled2 = []
        with patch.dict(sys.modules, modules2):
            coord2 = PublicDeckImportCoordinator(
                pkg_path2,
                "Active English",
                on_settled=lambda ok, msg, res: settled2.append((ok, msg, res)),
            )
            self.assertFalse(coord2.start())
        self.assertFalse(os.path.exists(pkg_path2))
        self.assertEqual(settled2[0][0], False)
        self.assertIn("partial changes", settled2[0][1].lower())

    def test_anki_version_and_api_eligibility_gating(self):
        entry_2310 = _deck_entry("23.10")
        entry_2411 = _deck_entry("24.11")

        # Supported Anki 24.06 with native API
        modules, _mw, _ops = _fake_anki_modules(version="24.06", has_api=True)
        with patch.dict(sys.modules, modules):
            self.assertEqual(check_deck_import_eligibility(entry_2310), (True, ""))
            ok_2411, reason_2411 = check_deck_import_eligibility(entry_2411)
            self.assertFalse(ok_2411)
            self.assertIn("24.11+", reason_2411)

        # Older Anki 23.09 rejected
        modules_old, _mw_old, _ops_old = _fake_anki_modules(version="23.09", has_api=True)
        with patch.dict(sys.modules, modules_old):
            ok_old, reason_old = check_deck_import_eligibility(entry_2310)
            self.assertFalse(ok_old)
            self.assertIn("23.10+", reason_old)

        # Missing native API rejected
        modules_no_api, _mw_na, _ops_na = _fake_anki_modules(version="24.06", has_api=False)
        with patch.dict(sys.modules, modules_no_api):
            ok_na, reason_na = check_deck_import_eligibility(entry_2310)
            self.assertFalse(ok_na)
            self.assertIn("23.10+", reason_na)


if __name__ == "__main__":
    unittest.main()
