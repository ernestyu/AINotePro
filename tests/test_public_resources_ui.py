"""Headless UI & lifecycle tests for ResourceTab and AiNoteProConfigDialog (R04, R05, R07, R09)."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from ainotepro.config import manager
from ainotepro.core.public_resources import CATALOG_FORMAT, CATALOG_SCHEMA_VERSION
from ainotepro.services.public_resources import COMMIT_RESOLVE_URL, PublicResourceService

COMMIT_1 = "1111111111111111111111111111111111111111"
COMMIT_2 = "2222222222222222222222222222222222222222"


def _make_fake_qt_modules():
    aqt = types.ModuleType("aqt")

    class _QtModule(types.ModuleType):
        def __getattr__(self, name):
            if name in ("QObject", "QWidget", "QDialog", "QFrame"):
                return _BaseWidget
            return _BaseWidget

    qt = _QtModule("aqt.qt")
    utils = types.ModuleType("aqt.utils")

    class Signal:
        def __init__(self):
            self._slots = []

        def connect(self, fn):
            self._slots.append(fn)

        def emit(self, *args):
            for fn in list(self._slots):
                fn(*args)

    class _BaseWidget:
        def __init__(self, parent=None, *args, **kwargs):
            self._parent = parent
            self._visible = True
            self._enabled = True
            self._blocked = False
            self._tooltip = ""

        def parent(self):
            return self._parent

        def setVisible(self, v):
            self._visible = bool(v)

        def isVisible(self):
            return self._visible

        def setEnabled(self, v):
            self._enabled = bool(v)

        def isEnabled(self):
            return self._enabled

        def blockSignals(self, b):
            self._blocked = bool(b)

        def signalsBlocked(self):
            return self._blocked

        def setContentsMargins(self, *args):
            pass

        def setSpacing(self, *args):
            pass

        def setToolTip(self, text):
            self._tooltip = text

        def setFont(self, *args):
            pass

        def palette(self):
            class _Color:
                def lightness(self):
                    return 255

            class _Pal:
                def color(self, _role):
                    return _Color()

            return _Pal()

        def deleteLater(self):
            pass

    class _Layout:
        def __init__(self, *args):
            self.items = []

        def setContentsMargins(self, *args):
            pass

        def setSpacing(self, *args):
            pass

        def addWidget(self, w, *args):
            self.items.append(w)

        def removeWidget(self, w):
            if w in self.items:
                self.items.remove(w)

        def addLayout(self, l, *args):
            self.items.append(l)

        def addStretch(self, *args):
            pass

        def addSpacing(self, *args):
            pass

    class QLabel(_BaseWidget):
        def __init__(self, text="", parent=None):
            super().__init__(parent)
            self._text = text
            self.linkActivated = Signal()

        def setText(self, text):
            self._text = text

        def text(self):
            return self._text

        def setWordWrap(self, _b):
            pass

        def setTextFormat(self, _fmt):
            pass

        def setTextInteractionFlags(self, _f):
            pass

        def setOpenExternalLinks(self, _b):
            pass

        def setAlignment(self, _a):
            pass

        def setPixmap(self, _pm):
            self._pixmap_set = True

    class QPlainTextEdit(_BaseWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._text = ""

        def setReadOnly(self, _b):
            pass

        def setPlainText(self, text):
            self._text = text

        def toPlainText(self):
            return self._text

    class QPushButton(_BaseWidget):
        def __init__(self, text="", parent=None):
            super().__init__(parent)
            self._text = text
            self._checkable = False
            self._checked = False
            self.clicked = Signal()

        def text(self):
            return self._text

        def setCheckable(self, b):
            self._checkable = bool(b)

        def setChecked(self, b):
            self._checked = bool(b)

        def isChecked(self):
            return self._checked

        def click(self):
            if self._enabled:
                self.clicked.emit()

    class QComboBox(_BaseWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._items = []
            self._index = -1
            self.currentIndexChanged = Signal()

        def clear(self):
            self._items = []
            self._index = -1

        def addItem(self, text, data=None):
            self._items.append((text, data))
            if self._index == -1:
                self._index = 0

        def findData(self, data):
            for idx, (_txt, item_data) in enumerate(self._items):
                if item_data == data:
                    return idx
            return -1

        def setCurrentIndex(self, index):
            self._index = index
            if not self._blocked:
                self.currentIndexChanged.emit(index)

        def currentIndex(self):
            return self._index

        def currentData(self):
            if 0 <= self._index < len(self._items):
                return self._items[self._index][1]
            return None

    class QListWidgetItem:
        def __init__(self, text=""):
            self._text = text
            self._data = {}

        def text(self):
            return self._text

        def setData(self, role, value):
            self._data[role] = value

        def data(self, role):
            return self._data.get(role)

    class QListWidget(_BaseWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._items = []
            self._row = -1
            self.currentRowChanged = Signal()

        def clear(self):
            self._items = []
            self._row = -1

        def addItem(self, item):
            self._items.append(item)

        def count(self):
            return len(self._items)

        def item(self, row):
            if 0 <= row < len(self._items):
                return self._items[row]
            return None

        def setCurrentRow(self, row):
            self._row = row
            if not self._blocked:
                self.currentRowChanged.emit(row)

        def currentRow(self):
            return self._row

    class QStackedWidget(_BaseWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._widgets = []
            self._index = 0

        def addWidget(self, w):
            self._widgets.append(w)

        def setCurrentIndex(self, idx):
            self._index = idx

        def currentIndex(self):
            return self._index

    class QSplitter(_BaseWidget):
        def __init__(self, *_args):
            super().__init__()
            self._widgets = []

        def addWidget(self, w):
            self._widgets.append(w)

        def setStretchFactor(self, *_args):
            pass

    class QTabWidget(_BaseWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._tabs = []
            self._index = 0
            self.currentChanged = Signal()

        def addTab(self, widget, title):
            self._tabs.append((title, widget))

        def count(self):
            return len(self._tabs)

        def tabText(self, idx):
            return self._tabs[idx][0]

        def currentWidget(self):
            if 0 <= self._index < len(self._tabs):
                return self._tabs[self._index][1]
            return None

        def setCurrentIndex(self, idx):
            self._index = idx
            self.currentChanged.emit(idx)

    class QDialog(_BaseWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.accepted = False
            self.rejected = False

        def setWindowTitle(self, _t):
            pass

        def resize(self, *_args):
            pass

        def setMinimumSize(self, *_args):
            pass

        def accept(self):
            self.accepted = True

        def reject(self):
            self.rejected = True

    class QPixmap:
        def loadFromData(self, _data):
            return True

        def scaled(self, *_args):
            return self

    class QApplication:
        @staticmethod
        def font(_name):
            return None

    class QThread:
        def __init__(self):
            pass

    class QMessageBox:
        class StandardButton:
            Yes = 1
            No = 2

        @staticmethod
        def question(*_args, **_kwargs):
            return QMessageBox.StandardButton.No

    qt.QWidget = _BaseWidget
    qt.QDialog = QDialog
    qt.QVBoxLayout = _Layout
    qt.QHBoxLayout = _Layout
    qt.QLabel = QLabel
    qt.QPlainTextEdit = QPlainTextEdit
    qt.QPushButton = QPushButton
    qt.QComboBox = QComboBox
    qt.QListWidget = QListWidget
    qt.QListWidgetItem = QListWidgetItem
    qt.QStackedWidget = QStackedWidget
    qt.QSplitter = QSplitter
    qt.QTabWidget = QTabWidget
    qt.QPixmap = QPixmap
    qt.QApplication = QApplication
    qt.QMessageBox = QMessageBox
    qt.QThread = QThread
    qt.pyqtSignal = lambda *_args: Signal()
    qt.QPalette = types.SimpleNamespace(ColorRole=types.SimpleNamespace(Window=1))
    qt.Qt = types.SimpleNamespace(
        Orientation=types.SimpleNamespace(Horizontal=1),
        AlignmentFlag=types.SimpleNamespace(AlignCenter=1, AlignVCenter=2),
        ItemDataRole=types.SimpleNamespace(UserRole=256),
        TextInteractionFlag=types.SimpleNamespace(TextBrowserInteraction=1),
        TextFormat=types.SimpleNamespace(PlainText=0),
        AspectRatioMode=types.SimpleNamespace(KeepAspectRatio=1),
        TransformationMode=types.SimpleNamespace(SmoothTransformation=1),
    )

    utils.openLink = lambda _url: None
    utils.showInfo = lambda _msg: None
    utils.showWarning = lambda _msg: None
    aqt.qt = qt
    aqt.utils = utils
    aqt.mw = types.SimpleNamespace(col=None)
    return {"aqt": aqt, "aqt.qt": qt, "aqt.utils": utils}


class FakeResponse:
    def __init__(self, body: bytes, *, url: str):
        self._body = body
        self._pos = 0
        self._url = url
        self.status = 200

    def getcode(self):
        return 200

    def geturl(self):
        return self._url

    def read(self, n=-1):
        if n < 0:
            chunk = self._body[self._pos :]
            self._pos = len(self._body)
            return chunk
        chunk = self._body[self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk

    def close(self):
        pass


class FakeOpener:
    def __init__(self, routes_by_url):
        self.routes = routes_by_url
        self.calls = []

    def open(self, req, timeout=None):
        self.calls.append(req.full_url)
        res = self.routes.get(req.full_url)
        if res is None:
            raise RuntimeError(f"404 for {req.full_url}")
        if isinstance(res, Exception):
            raise res
        return FakeResponse(res, url=req.full_url)


def _build_fixture_routes(commit_sha=COMMIT_1):
    prompt_easy_en = b"```\nEasy EN {Text}\n```\n"
    prompt_easy_zh = b"```\nEasy ZH {Text}\n```\n"
    prompt_audio_en = b"```\nAudio prompt\n```\n"
    preview_bytes = b"\x89PNG\r\n\x1a\nfront"
    pkg_bytes = b"PK\x03\x04deck-data"

    catalog = {
        "format": CATALOG_FORMAT,
        "schema_version": CATALOG_SCHEMA_VERSION,
        "resources": [
            {
                "id": "easy-vocab",
                "kind": "recipe",
                "status": "published",
                "category": "language-learning",
                "order": 1,
                "mode": "easy",
                "inputs": [{"name": "Text"}],
                "outputs": [{"name": "Out"}],
                "en": {
                    "title": "Easy Vocab <tag> & \"x\"",
                    "summary": "Easy summary",
                    "prompt": {
                        "path": "recipes/language-learning/easy-vocab/en.md",
                        "bytes": len(prompt_easy_en),
                        "sha256": hashlib.sha256(prompt_easy_en).hexdigest(),
                    },
                },
                "zh": {
                    "title": "基础词汇",
                    "summary": "中文摘要",
                    "prompt": {
                        "path": "recipes/language-learning/easy-vocab/zh.md",
                        "bytes": len(prompt_easy_zh),
                        "sha256": hashlib.sha256(prompt_easy_zh).hexdigest(),
                    },
                },
            },
            {
                "id": "audio-only",
                "kind": "recipe",
                "status": "published",
                "category": "language-learning",
                "order": 2,
                "mode": "audio",
                "inputs": [{"name": "Text"}],
                "outputs": [{"name": "Audio"}],
                "en": {
                    "title": "Audio Recipe",
                    "summary": "Audio summary",
                    "prompt": {
                        "path": "recipes/language-learning/audio-only/en.md",
                        "bytes": len(prompt_audio_en),
                        "sha256": hashlib.sha256(prompt_audio_en).hexdigest(),
                    },
                },
                "zh": {
                    "title": "音频配方",
                    "summary": "音频摘要",
                    "prompt": {
                        "path": "recipes/language-learning/audio-only/zh.md",
                        "bytes": len(prompt_audio_en),
                        "sha256": hashlib.sha256(prompt_audio_en).hexdigest(),
                    },
                },
            },
            {
                "id": "active-english",
                "kind": "demo-deck",
                "status": "published",
                "category": "language-learning",
                "order": 3,
                "min_anki_version": "23.10",
                "en": {
                    "title": "Active English",
                    "summary": "Deck summary",
                    "description": "Deck description",
                },
                "zh": {
                    "title": "主动英语",
                    "summary": "牌组摘要",
                    "description": "牌组说明",
                },
                "package": {
                    "path": "decks/language-learning/active-english/deck.apkg",
                    "bytes": len(pkg_bytes),
                    "sha256": hashlib.sha256(pkg_bytes).hexdigest(),
                },
                "previews": [
                    {
                        "slot": "front",
                        "path": "decks/language-learning/active-english/front.png",
                        "bytes": len(preview_bytes),
                        "sha256": hashlib.sha256(preview_bytes).hexdigest(),
                        "mime": "image/png",
                    }
                ],
                "related_recipe_ids": ["easy-vocab"],
                "use_case_url": "https://ainotepro.org/cases/active-english",
            },
        ],
    }
    base = f"https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/{commit_sha}/"
    return {
        COMMIT_RESOLVE_URL: json.dumps({"sha": commit_sha}).encode("utf-8"),
        base + "resources.json": json.dumps(catalog).encode("utf-8"),
        base + "recipes/language-learning/easy-vocab/en.md": prompt_easy_en,
        base + "recipes/language-learning/easy-vocab/zh.md": prompt_easy_zh,
        base + "recipes/language-learning/audio-only/en.md": prompt_audio_en,
        base + "recipes/language-learning/audio-only/zh.md": prompt_audio_en,
        base + "decks/language-learning/active-english/front.png": preview_bytes,
        base + "decks/language-learning/active-english/deck.apkg": pkg_bytes,
    }


class ResourceUITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.user_files = os.path.join(self.temp.name, "user_files")
        os.makedirs(self.user_files, exist_ok=True)
        patchers = [
            patch.object(manager, "USER_FILES_DIR", self.user_files),
            patch.object(
                manager, "CONFIG_FILE", os.path.join(self.user_files, "user_config.json")
            ),
            patch.object(
                manager,
                "LEGACY_USER_DATA_DIR",
                os.path.join(self.user_files, "missing-legacy"),
            ),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        self.store = manager.ConfigManager()

        fake_mods = _make_fake_qt_modules()
        self.mod_patcher = patch.dict(sys.modules, fake_mods)
        self.mod_patcher.start()
        self.addCleanup(self.mod_patcher.stop)

        import ainotepro.ui.website_link as website_link_mod
        import ainotepro.ui.resource_tab as resource_tab_mod

        importlib.reload(website_link_mod)
        importlib.reload(resource_tab_mod)
        self.ResourceTab = resource_tab_mod.ResourceTab

    def test_first_open_no_network_single_flight_refresh_and_cache_reload(self):
        opener = FakeOpener(_build_fixture_routes(COMMIT_1))
        service = PublicResourceService(user_files_dir=self.user_files, opener=opener)

        pending = []

        def queued_launcher(fn, on_ok, on_err):
            pending.append((fn, on_ok, on_err))

        tab = self.ResourceTab(
            service=service,
            task_launcher=queued_launcher,
            config_factory=lambda: self.store,
            eligibility_checker=lambda _e: (True, ""),
        )
        # 1. First open: zero network, instructional empty state
        self.assertEqual(opener.calls, [])
        self.assertEqual(pending, [])
        self.assertEqual(tab.empty_state_label.text(), "Click Refresh to load public resources.")
        self.assertEqual(tab.list_stack.currentIndex(), 0)

        # 2. Single-flight Refresh: second click while in-flight is ignored
        tab.on_refresh()
        tab.on_refresh()
        self.assertEqual(len(pending), 1)
        self.assertFalse(tab.refresh_button.isEnabled())

        fn, on_ok, _on_err = pending.pop(0)
        on_ok(fn())
        self.assertTrue(tab.refresh_button.isEnabled())
        self.assertEqual(tab.list_stack.currentIndex(), 1)
        self.assertEqual(tab.resource_list.count(), 2)
        # Refresh fetched ONLY commit + resources.json (no prompts/previews/packages!)
        self.assertEqual(
            opener.calls,
            [
                COMMIT_RESOLVE_URL,
                f"https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/{COMMIT_1}/resources.json",
            ],
        )

        # 3. Fresh tab instance renders cache immediately with zero network
        opener2 = FakeOpener({})
        service2 = PublicResourceService(user_files_dir=self.user_files, opener=opener2)
        tab2 = self.ResourceTab(
            service=service2,
            task_launcher=queued_launcher,
            config_factory=lambda: self.store,
            eligibility_checker=lambda _e: (True, ""),
        )
        self.assertEqual(opener2.calls, [])
        self.assertEqual(tab2.list_stack.currentIndex(), 1)
        self.assertEqual(tab2.resource_list.count(), 2)
        self.assertIn("Last refreshed:", tab2.status_banner.text())

        # 4. Failed refresh retains valid cached catalogue
        tab2.on_refresh()
        fn2, _ok2, on_err2 = pending.pop(0)
        try:
            fn2()
        except Exception as exc:
            on_err2(str(exc))
        self.assertEqual(tab2.list_stack.currentIndex(), 1)
        self.assertEqual(tab2.resource_list.count(), 2)
        self.assertIn("Refresh failed:", tab2.status_banner.text())
        self.assertIn("Last refreshed:", tab2.status_banner.text())

    def test_recipe_on_demand_load_stale_race_mode_gate_and_import(self):
        opener = FakeOpener(_build_fixture_routes(COMMIT_1))
        service = PublicResourceService(user_files_dir=self.user_files, opener=opener)
        service.refresh_catalog()
        opener.calls.clear()

        pending = []
        infos = []
        bridge_calls = []

        class FakeTextBridge:
            def confirm_public_recipe_import(self):
                bridge_calls.append("confirm")
                return True

            def refresh_after_public_recipe_import(self, result):
                bridge_calls.append(("refresh", result.final_name))
                return []

        tab = self.ResourceTab(
            text_tab=FakeTextBridge(),
            service=service,
            task_launcher=lambda fn, ok, err: pending.append((fn, ok, err)),
            config_factory=lambda: self.store,
            eligibility_checker=lambda _e: (True, ""),
            show_info_fn=infos.append,
        )
        self.assertEqual(opener.calls, [])

        # Select Easy recipe (row 0) -> queues ONLY en.md
        tab.resource_list.setCurrentRow(0)
        self.assertEqual(len(pending), 1)
        self.assertFalse(tab.import_recipe_button.isEnabled())

        # Before row 0 completes, user switches to row 1 (audio mode)
        tab.resource_list.setCurrentRow(1)
        self.assertEqual(len(pending), 2)

        # Late completion of row 0 must be discarded (and cancel_event was set)!
        fn0, ok0, _err0 = pending[0]
        from ainotepro.services.public_resources import PublicResourceCancelledError
        with self.assertRaises(PublicResourceCancelledError):
            fn0()
        ok0("Easy EN {Text}")
        self.assertEqual(tab._selected_id, "audio-only")
        self.assertFalse(tab.import_recipe_button.isEnabled())

        # Complete row 1 (audio recipe) -> prompt shows, Import stays DISABLED
        fn1, ok1, _err1 = pending[1]
        ok1(fn1())
        self.assertEqual(tab.prompt_preview_edit.toPlainText(), "Audio prompt")
        self.assertFalse(tab.import_recipe_button.isEnabled())
        self.assertIn("audio", tab.recipe_status_label.text().lower())

        # Now select row 0 again and complete it -> Import enabled
        pending.clear()
        tab.resource_list.setCurrentRow(0)
        fn_easy, ok_easy, _ = pending.pop(0)
        ok_easy(fn_easy())
        self.assertEqual(tab.recipe_title_label.text(), "<b>Easy Vocab &lt;tag&gt; &amp; &quot;x&quot;</b>")
        self.assertEqual(tab.prompt_preview_edit.toPlainText(), "Easy EN {Text}")
        self.assertTrue(tab.import_recipe_button.isEnabled())

        # Import Recipe -> uses TextTab bridge & narrow ConfigManager
        tab.import_recipe_button.click()
        self.assertEqual(bridge_calls, ["confirm", ("refresh", "Easy Vocab <tag> & \"x\"")])
        self.assertIn("Easy Vocab <tag> & \"x\"", self.store.prompt_snapshot("easy")[0])
        self.assertEqual(len(infos), 1)

        # Verify no demo deck .apkg was ever requested
        self.assertFalse(any(u.endswith(".apkg") for u in opener.calls))

        # Language switch to zh loads ONLY zh.md on demand and ignores stale en callback
        lang_idx = tab.language_combo.findData("zh")
        tab.language_combo.setCurrentIndex(lang_idx)
        self.assertEqual(len(pending), 1)
        fn_zh, ok_zh, _ = pending.pop(0)
        ok_zh(fn_zh())
        self.assertEqual(tab.prompt_preview_edit.toPlainText(), "Easy ZH {Text}")

        # Dirty Text editor Cancel blocks recipe import with zero config change
        class CancellingBridge:
            def confirm_public_recipe_import(self):
                return False

            def refresh_after_public_recipe_import(self, _result):
                raise AssertionError("Should not refresh when cancelled")

        tab.text_tab = CancellingBridge()
        tab.import_recipe_button.click()
        self.assertNotIn("基础词汇", self.store.prompt_snapshot("easy")[0])

    def test_stale_refresh_and_preview_callbacks_after_close_and_related_recipe_nav(self):
        opener = FakeOpener(_build_fixture_routes(COMMIT_1))
        service = PublicResourceService(user_files_dir=self.user_files, opener=opener)
        pending = []
        tab = self.ResourceTab(
            service=service,
            task_launcher=lambda fn, ok, err: pending.append((fn, ok, err)),
            config_factory=lambda: self.store,
            eligibility_checker=lambda _e: (True, ""),
        )
        # Start Refresh then close before callback fires
        tab.on_refresh()
        fn_ref, ok_ref, _ = pending.pop(0)
        snap = fn_ref()
        tab.prepare_close()
        ok_ref(snap)
        self.assertIsNone(tab._snapshot)

        # Fresh tab with cached snapshot: test related-recipe navigation & stale preview callback
        tab2 = self.ResourceTab(
            service=service,
            task_launcher=lambda fn, ok, err: pending.append((fn, ok, err)),
            config_factory=lambda: self.store,
            eligibility_checker=lambda _e: (True, ""),
        )
        tab2._set_view_kind("demo-deck")
        tab2.resource_list.setCurrentRow(0)
        fn_prev, ok_prev, _ = pending.pop(0)
        # Click related recipe button -> navigates to Recipes & queues prompt fetch
        self.assertEqual(len(tab2._related_buttons), 1)
        tab2._related_buttons[0].click()
        self.assertEqual(tab2._view_kind, "recipe")
        self.assertEqual(tab2._selected_id, "easy-vocab")
        # Stale preview callback from demo deck must not crash or overwrite
        ok_prev(b"fake-preview")
        # Complete prompt load for navigated recipe
        fn_p, ok_p, _ = pending.pop(0)
        ok_p(fn_p())
        self.assertEqual(tab2.prompt_preview_edit.toPlainText(), "Easy EN {Text}")
        tab2.prepare_close()

    def test_deck_selection_confirmation_gate_close_before_queue_and_after_start(self):
        opener = FakeOpener(_build_fixture_routes(COMMIT_1))
        service = PublicResourceService(user_files_dir=self.user_files, opener=opener)
        service.refresh_catalog()
        opener.calls.clear()

        pending = []
        confirms = []
        opened_links = []
        infos = []
        warnings = []

        class FakeCoordinator:
            created = []

            def __init__(self, package_path, deck_title, *, on_settled=None):
                self.package_path = package_path
                self.deck_title = deck_title
                self.on_settled = on_settled
                self.detached = False
                self.started = False
                FakeCoordinator.created.append(self)

            def start(self):
                self.started = True
                return True

            def detach_callbacks(self):
                self.detached = True
                self.on_settled = None

        tab = self.ResourceTab(
            service=service,
            task_launcher=lambda fn, ok, err: pending.append((fn, ok, err)),
            config_factory=lambda: self.store,
            coordinator_factory=FakeCoordinator,
            eligibility_checker=lambda _e: (True, ""),
            confirm_callback=lambda t, m: confirms.append((t, m)) or False,
            open_link_fn=opened_links.append,
            show_info_fn=infos.append,
            show_warning_fn=warnings.append,
        )

        # Switch to Demo Decks view and select row 0 -> loads preview ONLY, never .apkg
        tab._set_view_kind("demo-deck")
        tab.resource_list.setCurrentRow(0)
        self.assertEqual(len(pending), 1)
        fn_prev, ok_prev, _ = pending.pop(0)
        ok_prev(fn_prev())
        self.assertFalse(any(u.endswith(".apkg") for u in opener.calls))

        # Use Case link opens validated official URL
        self.assertTrue(tab.view_use_case_button.isEnabled())
        tab.view_use_case_button.click()
        self.assertEqual(opened_links, ["https://ainotepro.org/cases/active-english"])

        # Cancel confirmation -> zero .apkg requests
        tab.import_deck_button.click()
        self.assertEqual(len(confirms), 1)
        self.assertIn("scheduling", confirms[0][1].lower())
        self.assertIn("13 bytes", confirms[0][1])
        self.assertEqual(pending, [])
        self.assertFalse(any(u.endswith(".apkg") for u in opener.calls))

        # Confirm download, then close BEFORE download callback arrives -> deletes temp file, no CollectionOp
        tab._confirm_callback = lambda _t, _m: True
        tab.import_deck_button.click()
        self.assertEqual(len(pending), 1)
        fn_dl, ok_dl, _ = pending.pop(0)
        temp_path = fn_dl()
        self.assertTrue(os.path.exists(temp_path))
        tab.prepare_close()
        ok_dl(temp_path)
        self.assertFalse(os.path.exists(temp_path))
        self.assertEqual(FakeCoordinator.created, [])

        # Second tab: download completes -> starts coordinator -> close detaches callbacks without cancelling
        tab2 = self.ResourceTab(
            service=service,
            task_launcher=lambda fn, ok, err: pending.append((fn, ok, err)),
            config_factory=lambda: self.store,
            coordinator_factory=FakeCoordinator,
            eligibility_checker=lambda _e: (True, ""),
            confirm_callback=lambda _t, _m: True,
        )
        tab2._set_view_kind("demo-deck")
        tab2.resource_list.setCurrentRow(0)
        pending.pop(0)  # preview
        tab2.import_deck_button.click()
        fn_dl2, ok_dl2, _ = pending.pop(0)
        temp_path2 = fn_dl2()
        try:
            ok_dl2(temp_path2)
            self.assertEqual(len(FakeCoordinator.created), 1)
            coord = FakeCoordinator.created[0]
            self.assertTrue(coord.started)
            tab2.prepare_close()
            self.assertTrue(coord.detached)
        finally:
            if os.path.exists(temp_path2):
                os.unlink(temp_path2)

    def test_ineligible_anki_disables_only_demo_deck_import(self):
        opener = FakeOpener(_build_fixture_routes(COMMIT_1))
        service = PublicResourceService(user_files_dir=self.user_files, opener=opener)
        service.refresh_catalog()

        pending = []
        tab = self.ResourceTab(
            service=service,
            task_launcher=lambda fn, ok, err: pending.append((fn, ok, err)),
            config_factory=lambda: self.store,
            eligibility_checker=lambda _e: (False, "Requires Anki 23.10+"),
        )
        # Refresh & Recipe import still work
        self.assertTrue(tab.refresh_button.isEnabled())
        tab._set_view_kind("demo-deck")
        tab.resource_list.setCurrentRow(0)
        self.assertFalse(tab.import_deck_button.isEnabled())
        self.assertIn("23.10+", tab.deck_status_label.text())

    def test_main_dialog_tab_order_button_visibility_and_close_order(self):
        calls = []

        class FakeTextTab:
            def __init__(self, **_kwargs):
                pass

            def can_close(self):
                calls.append("text.can_close")
                return True

            def save_settings(self):
                calls.append("text.save_settings")
                return True

            def prepare_close(self, *, confirmed=False):
                calls.append(("text.prepare_close", confirmed))
                return True

        class FakeAudioTab:
            def __init__(self, parent=None, **_kwargs):
                self._parent = parent
                self.ready = True

            def _refresh_availability(self):
                calls.append("audio.refresh")
                if not self.ready and self._parent is not None:
                    self._parent.generate_button.setEnabled(False)

            def can_close(self):
                calls.append("audio.can_close")
                return True

        class FakeResourceTab:
            def __init__(self, **_kwargs):
                pass

            def prepare_close(self):
                calls.append("resource.prepare_close")
                return True

        import ainotepro.ainotepro_gui as gui_mod

        with (
            patch.object(gui_mod, "TextTab", FakeTextTab),
            patch.object(gui_mod, "TTSTab", FakeAudioTab),
            patch.object(gui_mod, "ResourceTab", FakeResourceTab),
        ):
            dlg = gui_mod.AiNoteProConfigDialog()
            self.assertEqual(
                [dlg.tab_widget.tabText(i) for i in range(dlg.tab_widget.count())],
                ["Text", "Audio", "Resource"],
            )

            # Switch to Resource -> Generate & Restore Default hidden/disabled
            dlg.tab_widget.setCurrentIndex(2)
            self.assertFalse(dlg.generate_button.isVisible())
            self.assertFalse(dlg.generate_button.isEnabled())
            self.assertFalse(dlg.restore_llm_button.isVisible())

            # Switch back to Text -> restored
            dlg.tab_widget.setCurrentIndex(0)
            self.assertTrue(dlg.generate_button.isVisible())
            self.assertTrue(dlg.generate_button.isEnabled())
            self.assertTrue(dlg.restore_llm_button.isVisible())

            # Text -> Resource -> Audio: Generate is visible & enabled, Restore LLM hidden
            dlg.tab_widget.setCurrentIndex(2)
            self.assertFalse(dlg.generate_button.isVisible())
            self.assertFalse(dlg.generate_button.isEnabled())
            dlg.tab_widget.setCurrentIndex(1)
            self.assertTrue(dlg.generate_button.isVisible())
            self.assertTrue(dlg.generate_button.isEnabled())
            self.assertFalse(dlg.restore_llm_button.isVisible())

            # When Audio is unavailable/running, _refresh_availability() keeps Generate disabled
            dlg.tabs["Audio"].ready = False
            dlg.tab_widget.setCurrentIndex(2)
            dlg.tab_widget.setCurrentIndex(1)
            self.assertTrue(dlg.generate_button.isVisible())
            self.assertFalse(dlg.generate_button.isEnabled())
            self.assertFalse(dlg.restore_llm_button.isVisible())

            # Failed Audio guard must NOT invoke Resource.prepare_close()
            dlg.tabs["Audio"].can_close = lambda: calls.append("audio.can_close_fail") or False
            self.assertFalse(dlg._prepare_dialog_close())
            self.assertNotIn("resource.prepare_close", calls)

            # All guards pass -> Resource.prepare_close() called AFTER Text & Audio guards + save
            calls.clear()
            dlg.tabs["Audio"].can_close = lambda: calls.append("audio.can_close") or True
            self.assertTrue(dlg._prepare_dialog_close())
            self.assertEqual(
                calls,
                [
                    "text.can_close",
                    "audio.can_close",
                    "text.save_settings",
                    ("text.prepare_close", True),
                    "resource.prepare_close",
                ],
            )


if __name__ == "__main__":
    unittest.main()
