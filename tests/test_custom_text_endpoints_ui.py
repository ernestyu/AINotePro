"""Headless UI & lifecycle tests for CustomEndpointsDialog and TextTab (C02, C05, C06, C07)."""
from __future__ import annotations

import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

if "requests" not in sys.modules:
    requests_stub = types.ModuleType("requests")
    requests_stub.get = lambda *_args, **_kwargs: None
    requests_stub.post = lambda *_args, **_kwargs: None
    sys.modules["requests"] = requests_stub

from ainotepro.config import manager
from ainotepro.core.endpoint_urls import (
    ANTHROPIC_COMPATIBLE_FORMAT,
    OPENAI_COMPATIBLE_FORMAT,
    custom_endpoint_provider_key,
)


class _Signal:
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
        self._text = ""
        self._placeholder = ""
        self._readonly = False
        self.destroyed = _Signal()
        self.linkActivated = _Signal()

    def parent(self):
        return self._parent

    def window(self):
        return self._parent

    def setWindowTitle(self, _t):
        pass

    def setMinimumWidth(self, _w):
        pass

    def setFixedWidth(self, _w):
        pass

    def setMinimumHeight(self, _h):
        pass

    def setSizePolicy(self, *_a):
        pass

    def setVisible(self, v):
        self._visible = bool(v)

    def isVisible(self):
        return self._visible

    def setEnabled(self, v):
        self._enabled = bool(v)

    def isEnabled(self):
        return self._enabled

    def blockSignals(self, b):
        prev = self._blocked
        self._blocked = bool(b)
        return prev

    def setContentsMargins(self, *_a):
        pass

    def setSpacing(self, *_a):
        pass

    def setToolTip(self, text):
        self._tooltip = text

    def toolTip(self):
        return self._tooltip

    def setWordWrap(self, _v):
        pass

    def setText(self, text):
        self._text = str(text)

    def text(self):
        return self._text

    def setPlaceholderText(self, text):
        self._placeholder = text

    def setReadOnly(self, v):
        self._readonly = bool(v)

    def isReadOnly(self):
        return self._readonly

    def setFocus(self):
        pass

    def setAccessibleName(self, _n):
        pass

    def hide(self):
        self._visible = False

    def setFocusPolicy(self, _p):
        pass

    def setStyle(self, _s):
        pass

    def contentsRect(self):
        return types.SimpleNamespace(width=lambda: 100)

    def setFont(self, _f):
        pass

    def setTextInteractionFlags(self, _f):
        pass

    def setOpenExternalLinks(self, _v):
        pass

    def setAttribute(self, *_a):
        pass

    def setFrameShape(self, *_a):
        pass

    def setFrameShadow(self, *_a):
        pass

    def installEventFilter(self, _obj):
        pass

    def style(self):
        class _Style:
            def standardIcon(self, *_a):
                return None
            def pixelMetric(self, *_a):
                return 2
            def sizeFromContents(self, *_a):
                return None
            def subControlRect(self, *_a):
                return None
            def drawComplexControl(self, *_a):
                pass
        return _Style()

    def fontMetrics(self):
        class _FM:
            def height(self):
                return 14
            def elidedText(self, text, *_a):
                return text
        return _FM()

    def setLayout(self, _l):
        pass

    def palette(self):
        class _Color:
            def lightness(self):
                return 255

        class _Pal:
            def color(self, *_a):
                return _Color()

            def setColor(self, *_a):
                pass

        return _Pal()

    def setPalette(self, _p):
        pass


class _LineEdit(_BaseWidget):
    class EchoMode:
        Normal = 0
        Password = 2

    Normal = 0
    Password = 2

    def __init__(self, parent=None, text=""):
        super().__init__(parent)
        self._text = text
        self._echo = self.EchoMode.Normal
        self.textChanged = _Signal()
        self.editingFinished = _Signal()

    def setText(self, text):
        self._text = str(text)
        if not self._blocked:
            self.textChanged.emit(self._text)

    def clear(self):
        self.setText("")

    def setEchoMode(self, mode):
        self._echo = mode

    def echoMode(self):
        return self._echo

    def setValidator(self, _v):
        pass

    def setFrame(self, _f):
        pass

    def sizeHint(self):
        class _Sz:
            def width(self):
                return 80
        return _Sz()

    def minimumSizeHint(self):
        return self.sizeHint()


class _ComboModel:
    def __init__(self, items):
        self._items = items

    def item(self, idx):
        if 0 <= idx < len(self._items):
            return self._items[idx][2]
        return None


class _ModelItem:
    def __init__(self):
        self._enabled = True

    def setEnabled(self, v):
        self._enabled = bool(v)

    def isEnabled(self):
        return self._enabled


class _ComboBox(_BaseWidget):
    class InsertPolicy:
        NoInsert = 0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []
        self._index = -1
        self._editable = False
        self._line_edit = _LineEdit()
        self.currentIndexChanged = _Signal()
        self.activated = _Signal()

    def setEditable(self, editable):
        self._editable = bool(editable)
        if self._editable:
            self._line_edit = _LineEdit()
        else:
            self._line_edit = None

    def isEditable(self):
        return self._editable

    def lineEdit(self):
        return self._line_edit

    def setInsertPolicy(self, _p):
        pass

    def setCompleter(self, _c):
        pass

    def model(self):
        return _ComboModel(self._items)

    def clear(self):
        self._items = []
        self._index = -1
        if self._line_edit is not None:
            self._line_edit._text = ""

    def insertSeparator(self, _idx):
        self._items.append(("---", None, _ModelItem()))

    def addItem(self, text, data=None):
        self._items.append((str(text), data, _ModelItem()))
        if self._index == -1:
            self._index = 0
            if self._line_edit is not None:
                self._line_edit._text = str(text)

    def addItems(self, texts):
        for t in texts:
            self.addItem(t)

    def count(self):
        return len(self._items)

    def itemText(self, idx):
        if 0 <= idx < len(self._items):
            return self._items[idx][0]
        return ""

    def findData(self, data):
        for idx, (_txt, item_data, _m) in enumerate(self._items):
            if item_data == data:
                return idx
        return -1

    def findText(self, text):
        for idx, (txt, _data, _m) in enumerate(self._items):
            if txt == text:
                return idx
        return -1

    def setCurrentIndex(self, idx):
        self._index = idx
        if 0 <= idx < len(self._items) and self._line_edit is not None:
            self._line_edit._text = self._items[idx][0]
        if not self._blocked:
            self.currentIndexChanged.emit(idx)

    def currentIndex(self):
        return self._index

    def currentData(self):
        if 0 <= self._index < len(self._items):
            return self._items[self._index][1]
        return None

    def currentText(self):
        if self._editable and self._line_edit is not None:
            return self._line_edit.text()
        if 0 <= self._index < len(self._items):
            return self._items[self._index][0]
        return ""

    def setEditText(self, text):
        if self._line_edit is not None:
            self._line_edit._text = str(text)

    def setCurrentText(self, text):
        idx = self.findText(text)
        if idx >= 0:
            self.setCurrentIndex(idx)
        elif self._line_edit is not None:
            self._line_edit._text = str(text)


class _ListWidgetItem:
    def __init__(self, text=""):
        self._text = str(text)
        self._data = {}

    def text(self):
        return self._text

    def setData(self, role, value):
        self._data[role] = value

    def data(self, role):
        return self._data.get(role)


class _ListWidget(_BaseWidget):
    class SelectionMode:
        SingleSelection = 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []
        self._row = -1
        self.currentItemChanged = _Signal()
        self.itemChanged = _Signal()

    def clear(self):
        self._items = []
        self._row = -1

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def item(self, row):
        return self._items[row] if 0 <= row < len(self._items) else None

    def currentItem(self):
        return self.item(self._row)

    def setCurrentItem(self, target):
        for idx, item in enumerate(self._items):
            if item is target:
                self.setCurrentRow(idx)
                return

    def setCurrentRow(self, row):
        prev = self.currentItem()
        self._row = row
        cur = self.currentItem()
        if not self._blocked:
            self.currentItemChanged.emit(cur, prev)

    def setSelectionMode(self, _m):
        pass


class _Button(_BaseWidget):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._text = text
        self.clicked = _Signal()

    def setIcon(self, _i):
        pass

    def click(self):
        if self._enabled:
            self.clicked.emit()


class _CheckBox(_BaseWidget):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._text = text
        self._checked = False
        self.toggled = _Signal()

    def setChecked(self, v):
        self._checked = bool(v)
        if not self._blocked:
            self.toggled.emit(self._checked)

    def isChecked(self):
        return self._checked


class _TextEdit(_BaseWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

    def setPlainText(self, text):
        self._text = str(text)

    def toPlainText(self):
        return self._text

    def clear(self):
        self._text = ""


class _Layout:
    def __init__(self, *_a):
        pass

    def addWidget(self, *_a, **_kw):
        pass

    def addLayout(self, *_a, **_kw):
        pass

    def addRow(self, *_a, **_kw):
        pass

    def addStretch(self, *_a):
        pass

    def setContentsMargins(self, *_a):
        pass

    def setHorizontalSpacing(self, *_a):
        pass

    def setVerticalSpacing(self, *_a):
        pass

    def setSpacing(self, *_a):
        pass

    def setColumnStretch(self, *_a):
        pass


class _Dialog(_BaseWidget):
    class DialogCode:
        Accepted = 1
        Rejected = 0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._result = 0

    def exec(self):
        return self._result

    def accept(self):
        self._result = 1

    def reject(self):
        self._result = 0


class _QMessageBox:
    class StandardButton:
        Yes = 1
        No = 2
        Cancel = 4
        Save = 8
        Discard = 16

    next_choice = StandardButton.Yes
    calls = []

    @classmethod
    def question(cls, _parent, title, text, *_args):
        cls.calls.append((title, text))
        return cls.next_choice


class _FakeAsyncTask:
    mode = "sync"  # "sync" | "manual"
    pending = []

    def __init__(self, target, args=(), kwargs=None):
        self._target = target
        self._args = args
        self._kwargs = kwargs or {}
        self.finished_ok = _Signal()
        self.failed = _Signal()
        self.finished = _Signal()

    def start(self):
        if self.mode == "manual":
            self.pending.append(self)
            return
        self.run_now()

    def run_now(self):
        try:
            res = self._target(*self._args, **self._kwargs)
            self.finished_ok.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


def _install_fake_qt():
    aqt = types.ModuleType("aqt")
    aqt.mw = types.SimpleNamespace(col=None, reset=lambda: None)

    class _QtMod(types.ModuleType):
        def __getattr__(self, name):
            return _BaseWidget

    qt = _QtMod("aqt.qt")
    class _QFrame(_BaseWidget):
        class Shape:
            HLine = 0

        class Shadow:
            Sunken = 0

    qt.QWidget = _BaseWidget
    qt.QDialog = _Dialog
    qt.QFrame = _QFrame
    qt.QLabel = _BaseWidget
    qt.QLineEdit = _LineEdit
    qt.QComboBox = _ComboBox
    qt.QListWidget = _ListWidget
    qt.QListWidgetItem = _ListWidgetItem
    qt.QPushButton = _Button
    qt.QToolButton = _Button
    qt.QCheckBox = _CheckBox
    qt.QTextEdit = _TextEdit
    qt.QVBoxLayout = _Layout
    qt.QHBoxLayout = _Layout
    qt.QGridLayout = _Layout
    qt.QFormLayout = _Layout
    qt.QMessageBox = _QMessageBox
    qt.QThread = type("QThread", (), {})
    qt.QObject = object
    qt.pyqtSignal = lambda *_a: _Signal()
    class _QSizePolicy:
        class Policy:
            Expanding = 0
            Fixed = 0

        def __init__(self, *_a):
            pass

    qt.Qt = types.SimpleNamespace(
        ItemDataRole=types.SimpleNamespace(UserRole=32),
        AlignmentFlag=types.SimpleNamespace(AlignVCenter=0),
        FocusPolicy=types.SimpleNamespace(StrongFocus=0),
        TextInteractionFlag=types.SimpleNamespace(TextBrowserInteraction=0),
        TextElideMode=types.SimpleNamespace(ElideRight=0),
        WidgetAttribute=types.SimpleNamespace(WA_TransparentForMouseEvents=0),
        WindowType=types.SimpleNamespace(Popup=1, FramelessWindowHint=2),
    )
    qt.QApplication = types.SimpleNamespace(font=lambda *_a: None)
    qt.QSizePolicy = _QSizePolicy
    qt.QStyle = types.SimpleNamespace(StandardPixmap=types.SimpleNamespace(
        SP_DialogSaveButton=0, SP_TrashIcon=1, SP_ArrowDown=2, SP_ArrowUp=3
    ))
    qt.QStyleFactory = types.SimpleNamespace(create=lambda _n: None)
    qt.QStyleOptionComboBox = object
    qt.QIntValidator = lambda *_a: None
    qt.QPalette = types.SimpleNamespace(
        ColorRole=types.SimpleNamespace(Window=0, WindowText=1, PlaceholderText=2)
    )

    utils = types.ModuleType("aqt.utils")
    warnings = []
    infos = []
    utils.showWarning = lambda msg: warnings.append(str(msg))
    utils.showInfo = lambda msg: infos.append(str(msg))
    utils.openLink = lambda *_a: None

    aqt.qt = qt
    aqt.utils = utils
    return aqt, qt, utils, warnings, infos


class CustomTextEndpointsUITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_paths = (
            manager.USER_FILES_DIR,
            manager.LEGACY_USER_DATA_DIR,
            manager.CONFIG_FILE,
        )
        manager.USER_FILES_DIR = self.tmp.name
        manager.LEGACY_USER_DATA_DIR = str(Path(self.tmp.name) / "no-legacy")
        manager.CONFIG_FILE = str(Path(self.tmp.name) / "user_config.json")

        self.saved_modules = {
            name: sys.modules.get(name)
            for name in (
                "aqt",
                "aqt.qt",
                "aqt.utils",
                "ainotepro.core.async_task",
                "ainotepro.ui.custom_endpoints_dialog",
                "ainotepro.ui.text_tab",
            )
        }
        aqt, qt, utils, self.warnings, self.infos = _install_fake_qt()
        sys.modules["aqt"] = aqt
        sys.modules["aqt.qt"] = qt
        sys.modules["aqt.utils"] = utils

        async_mod = types.ModuleType("ainotepro.core.async_task")
        async_mod.AsyncTask = _FakeAsyncTask
        sys.modules["ainotepro.core.async_task"] = async_mod
        _FakeAsyncTask.mode = "sync"
        _FakeAsyncTask.pending = []
        _QMessageBox.next_choice = _QMessageBox.StandardButton.Yes
        _QMessageBox.calls = []

        sys.modules.pop("ainotepro.ui.custom_endpoints_dialog", None)
        sys.modules.pop("ainotepro.ui.text_tab", None)
        self.dialog_mod = importlib.import_module("ainotepro.ui.custom_endpoints_dialog")
        self.text_tab_mod = importlib.import_module("ainotepro.ui.text_tab")

    def tearDown(self):
        for name, mod in self.saved_modules.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod
        manager.USER_FILES_DIR, manager.LEGACY_USER_DATA_DIR, manager.CONFIG_FILE = self.old_paths
        self.tmp.cleanup()

    def test_c05_add_edit_model_retention_and_refresh_failure_safety(self):
        cfg = manager.ConfigManager()
        dlg = self.dialog_mod.CustomEndpointsDialog(cfg)

        # Add flow: Save disabled until Refresh Models succeeds with >=1 model
        dlg._on_add()
        self.assertFalse(dlg.save_button.isEnabled())
        dlg.name_edit.setText("DeepSeek Custom")
        dlg.base_url_edit.setText("https://api.deepseek.com/chat/completions")
        dlg.api_key_edit.setText("sk-ui-secret")

        # Empty model list blocks Save and preserves disk state
        with patch.object(
            self.dialog_mod,
            "create_provider",
            return_value=types.SimpleNamespace(list_models=lambda _c: []),
        ):
            dlg._on_refresh_models()
        self.assertFalse(dlg.save_button.isEnabled())
        self.assertEqual(dlg.model_combo.count(), 0)

        # Refresh failure leaves disk untouched and does not leak secret in warnings
        with patch.object(
            self.dialog_mod,
            "create_provider",
            return_value=types.SimpleNamespace(
                list_models=lambda _c: (_ for _ in ()).throw(RuntimeError("boom sk-ui-secret"))
            ),
        ):
            dlg._on_refresh_models()
        self.assertFalse(dlg.save_button.isEnabled())
        self.assertEqual(cfg.list_custom_endpoints(latest=True), {})
        self.assertFalse(any("sk-ui-secret" in w for w in self.warnings))

        # Successful Refresh enables Save
        with patch.object(
            self.dialog_mod,
            "create_provider",
            return_value=types.SimpleNamespace(list_models=lambda _c: ["deepseek-chat", "deepseek-reasoner"]),
        ):
            dlg._on_refresh_models()
        self.assertTrue(dlg.save_button.isEnabled())
        dlg._on_save()
        eid = dlg.saved_endpoint_id
        self.assertIsNotNone(eid)
        saved = cfg.get_custom_endpoint(eid, latest=True)
        self.assertEqual(saved["base_url"], "https://api.deepseek.com")
        self.assertEqual(saved["model"], "deepseek-chat")

        # Edit Name and API Key ONLY -> model is retained and Save allowed without Refresh
        dlg._on_edit()
        self.assertTrue(dlg.save_button.isEnabled())
        dlg.name_edit.setText("DeepSeek Renamed")
        dlg.api_key_edit.setText("sk-ui-secret-2")
        self.assertEqual(dlg.model_combo.currentText(), "deepseek-chat")
        self.assertTrue(dlg.save_button.isEnabled())
        dlg._on_save()
        after_rename = cfg.get_custom_endpoint(eid, latest=True)
        self.assertEqual(after_rename["name"], "DeepSeek Renamed")
        self.assertEqual(after_rename["base_url"], "https://api.deepseek.com")
        self.assertEqual(after_rename["model"], "deepseek-chat")

        # Edit Base URL -> clears model list and blocks Save until Refresh succeeds
        dlg._on_edit()
        dlg.base_url_edit.setText("https://other.example")
        self.assertEqual(dlg.model_combo.count(), 0)
        self.assertFalse(dlg.save_button.isEnabled())

        # Edit API format -> also clears model list and blocks Save
        dlg._on_edit()
        self.assertTrue(dlg.save_button.isEnabled())
        dlg.format_combo.setCurrentIndex(dlg.format_combo.findData(ANTHROPIC_COMPATIBLE_FORMAT))
        self.assertEqual(dlg.model_combo.count(), 0)
        self.assertFalse(dlg.save_button.isEnabled())

    def test_c06_busy_state_and_stale_refresh_callback_ignored(self):
        cfg = manager.ConfigManager()
        eid, _ = cfg.save_custom_endpoint(
            {
                "name": "Existing",
                "api_format": OPENAI_COMPATIBLE_FORMAT,
                "base_url": "http://127.0.0.1:8080",
                "api_key": "",
                "model": "llama-3",
            }
        )
        dlg = self.dialog_mod.CustomEndpointsDialog(cfg, active_endpoint_id=eid)
        _FakeAsyncTask.mode = "manual"

        dlg._on_edit()
        dlg.base_url_edit.setText("http://127.0.0.1:9090")
        with patch.object(
            self.dialog_mod,
            "create_provider",
            return_value=types.SimpleNamespace(list_models=lambda _c: ["new-model"]),
        ):
            dlg._on_refresh_models()
            # Busy state disables list, buttons, and form controls
            self.assertFalse(dlg.endpoint_list.isEnabled())
            self.assertFalse(dlg.save_button.isEnabled())
            self.assertFalse(dlg.refresh_button.isEnabled())
            self.assertTrue(dlg.cancel_button.isEnabled())

            # Close/cancel before callback returns -> late callback must not mutate UI
            dlg.reject()
            self.assertEqual(len(_FakeAsyncTask.pending), 1)
            _FakeAsyncTask.pending.pop().run_now()
        self.assertEqual(dlg.model_combo.count(), 0)
        self.assertEqual(cfg.get_custom_endpoint(eid, latest=True)["base_url"], "http://127.0.0.1:8080/v1")

        # Stale callback discarded when URL or API format changes before completion
        eid2, _ = cfg.save_custom_endpoint(
            {
                "name": "Second",
                "api_format": OPENAI_COMPATIBLE_FORMAT,
                "base_url": "http://127.0.0.1:8081",
                "api_key": "",
                "model": "m2",
            }
        )
        dlg2 = self.dialog_mod.CustomEndpointsDialog(cfg, active_endpoint_id=eid)
        with patch.object(
            self.dialog_mod,
            "create_provider",
            return_value=types.SimpleNamespace(list_models=lambda _c: ["stale-model"]),
        ):
            dlg2._on_edit()
            dlg2.base_url_edit.setText("http://127.0.0.1:9191")
            dlg2._on_refresh_models()
            dlg2._refresh_serial += 1
            _FakeAsyncTask.pending.pop().run_now()
            self.assertEqual(dlg2.model_combo.count(), 0)

            # Stale callback discarded when switching selected endpoint
            dlg2._set_busy(False)
            dlg2._on_edit()
            dlg2.base_url_edit.setText("http://127.0.0.1:9292")
            dlg2._on_refresh_models()
            dlg2._set_busy(False)
            dlg2.endpoint_list.setCurrentRow(1 if dlg2.endpoint_list.count() > 1 else 0)
            _FakeAsyncTask.pending.pop().run_now()
            self.assertNotEqual(dlg2.model_combo.currentText(), "stale-model")
            self.assertEqual(
                cfg.get_custom_endpoint(eid2, latest=True)["base_url"],
                "http://127.0.0.1:8081/v1",
            )

    def test_c05_c02_text_tab_reasoning_disabled_for_anthropic_and_delete_fallback(self):
        cfg = manager.ConfigManager()
        oai_id, _ = cfg.save_custom_endpoint(
            {
                "name": "Alpha OpenAI",
                "api_format": OPENAI_COMPATIBLE_FORMAT,
                "base_url": "http://127.0.0.1:8080",
                "api_key": "",
                "model": "qwen-2.5",
            }
        )
        anth_id, _ = cfg.save_custom_endpoint(
            {
                "name": "Beta Anthropic",
                "api_format": ANTHROPIC_COMPATIBLE_FORMAT,
                "base_url": "https://anth.example",
                "api_key": "sk-ant-999",
                "model": "claude-sonnet-4-5",
            }
        )
        anth_key = custom_endpoint_provider_key(anth_id)
        oai_key = custom_endpoint_provider_key(oai_id)
        cfg.set_active_provider("text", anth_key)

        parent = types.SimpleNamespace(
            restore_llm_button=_Button("Restore Default LLM Parameters"),
            generate_button=_Button("Generate"),
            destroyed=_Signal(),
        )
        tab = self.text_tab_mod.TextTab(parent=parent)

        # Provider selector shows Custom · <Name> entries and Custom Endpoint…
        labels = [tab.service_combo.itemText(i) for i in range(tab.service_combo.count())]
        self.assertIn("Custom · Alpha OpenAI", labels)
        self.assertIn("Custom · Beta Anthropic", labels)
        self.assertIn("Custom Endpoint…", labels)

        # Active Anthropic-compatible: saved model shown immediately, reasoning disabled & Model Default
        self.assertEqual(tab.model_combo.currentText(), "claude-sonnet-4-5")
        self.assertFalse(tab.model_combo.isEditable())
        self.assertTrue(tab.base_url_edit.isReadOnly())
        self.assertTrue(tab.api_key_edit.isReadOnly())
        self.assertFalse(tab.reasoning_combo.isEnabled())
        self.assertEqual(tab.reasoning_combo.currentData(), "default")
        self.assertIn("Anthropic-compatible", tab.reasoning_combo.toolTip())
        self.assertFalse(parent.restore_llm_button.isEnabled())

        # Switch to OpenAI-compatible Custom Endpoint: reasoning enabled
        tab.service_combo.setCurrentIndex(tab.service_combo.findData(oai_key))
        self.assertEqual(tab.model_combo.currentText(), "qwen-2.5")
        self.assertTrue(tab.reasoning_combo.isEnabled())
        self.assertFalse(parent.restore_llm_button.isEnabled())

        # Switch to built-in openai: editable model, enabled controls, restore button enabled
        tab.service_combo.setCurrentIndex(tab.service_combo.findData("openai"))
        self.assertTrue(tab.model_combo.isEditable())
        self.assertFalse(tab.base_url_edit.isReadOnly())
        self.assertFalse(tab.api_key_edit.isReadOnly())
        self.assertTrue(tab.reasoning_combo.isEnabled())
        self.assertTrue(parent.restore_llm_button.isEnabled())

        # Selecting Custom Endpoint… never persists sentinel and falls back if active endpoint deleted
        tab.service_combo.setCurrentIndex(tab.service_combo.findData(anth_key))
        self.assertEqual(cfg.get_text_setting("provider"), anth_key)

        class _FakeDeletingDialog:
            def __init__(self, dialog_cfg, active_endpoint_id=None, parent=None):
                self._cfg = dialog_cfg
                self._eid = active_endpoint_id
                self.saved_endpoint_id = None
                self.deleted_active_endpoint = False

            def exec(self):
                self.deleted_active_endpoint = self._cfg.delete_custom_endpoint(self._eid)
                return 1

        with patch.object(self.text_tab_mod, "CustomEndpointsDialog", _FakeDeletingDialog):
            manage_idx = tab.service_combo.findData(manager.MANAGE_CUSTOM_ENDPOINTS_KEY)
            tab.service_combo.setCurrentIndex(manage_idx)

        self.assertEqual(tab._service_map(), "openai")
        self.assertEqual(manager.ConfigManager().get_text_setting("provider"), "openai")
        self.assertTrue(parent.restore_llm_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
