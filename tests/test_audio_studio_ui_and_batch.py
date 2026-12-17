"""Tests for Audio Tab Studio/Kokoro UI, discovery (F07), clear (F08), preview (F09), and batch/commit (F10/F12)."""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


def _install_aqt_stubs_if_needed():
    try:
        import aqt  # noqa: F401
        import aqt.qt  # noqa: F401
        import PyQt6.QtWidgets  # noqa: F401
        import anki.collection  # noqa: F401
        return False
    except ImportError:
        pass

    class _Signal:
        def __init__(self):
            self._slots = []

        def connect(self, fn):
            self._slots.append(fn)

        def emit(self, *args):
            for fn in list(self._slots):
                fn(*args)

    class _Hook:
        def __init__(self):
            self._cbs = []

        def append(self, fn):
            self._cbs.append(fn)

        def remove(self, fn):
            self._cbs.remove(fn)

        def fire(self, *args):
            for fn in list(self._cbs):
                fn(*args)

    class _Widget:
        def __init__(self, parent=None):
            self._parent = parent
            self._visible = True
            self._enabled = True
            self._tooltip = ""
            self.destroyed = _Signal()

        def parent(self):
            return self._parent

        def window(self):
            return self._parent or self

        def setVisible(self, v):
            self._visible = bool(v)

        def isVisible(self):
            return self._visible

        def setEnabled(self, v):
            self._enabled = bool(v)

        def isEnabled(self):
            return self._enabled

        def setToolTip(self, t):
            self._tooltip = t

        def toolTip(self):
            return self._tooltip

        def setContentsMargins(self, *_):
            pass

        def setSpacing(self, *_):
            pass

        def setFixedWidth(self, *_):
            pass

        def setMinimumWidth(self, *_):
            pass

        def setMaximumWidth(self, *_):
            pass

        def style(self):
            return types.SimpleNamespace(standardIcon=lambda *_: None)

        def palette(self):
            return types.SimpleNamespace(color=lambda *_: types.SimpleNamespace(lightness=lambda: 255))

    class _Layout:
        def __init__(self, parent=None):
            pass

        def setContentsMargins(self, *_):
            pass

        def setSpacing(self, *_):
            pass

        def addWidget(self, *_):
            pass

        def addLayout(self, *_):
            pass

        def addStretch(self, *_):
            pass

    class _Label(_Widget):
        def __init__(self, text="", parent=None):
            super().__init__(parent)
            self._text = text
            self.linkActivated = _Signal()

        def setText(self, text):
            self._text = text

        def text(self):
            return self._text

        def setWordWrap(self, *_):
            pass

        def setFont(self, *_):
            pass

        def setTextInteractionFlags(self, *_):
            pass

        def setOpenExternalLinks(self, *_):
            pass

    class _PushButton(_Widget):
        def __init__(self, text="", parent=None):
            super().__init__(parent)
            self._text = text
            self.clicked = _Signal()

        def setIcon(self, *_):
            pass

    class _CheckBox(_Widget):
        def __init__(self, text="", parent=None):
            super().__init__(parent)
            self._text = text
            self._checked = False
            self.toggled = _Signal()

        def isChecked(self):
            return self._checked

        def text(self):
            return self._text

        def setChecked(self, v):
            v = bool(v)
            if v != self._checked:
                self._checked = v
                self.toggled.emit(v)
            else:
                self._checked = v

    class _LineEdit(_Widget):
        def __init__(self, text="", parent=None):
            super().__init__(parent)
            self._text = text
            self.editingFinished = _Signal()
            self.textChanged = _Signal()

        def text(self):
            return self._text

        def setText(self, t):
            self._text = t
            self.textChanged.emit(t)

        def setPlaceholderText(self, *_):
            pass

    class _Slider(_Widget):
        def __init__(self, _orient=None, parent=None):
            super().__init__(parent)
            self._min, self._max, self._val = 0, 100, 0
            self.valueChanged = _Signal()

        def setRange(self, lo, hi):
            self._min, self._max = lo, hi

        def minimum(self):
            return self._min

        def maximum(self):
            return self._max

        def value(self):
            return self._val

        def setValue(self, v):
            v = max(self._min, min(self._max, v))
            if v != self._val:
                self._val = v
                self.valueChanged.emit(v)

    class _ComboBox(_Widget):
        InsertPolicy = types.SimpleNamespace(NoInsert=0)

        def __init__(self, parent=None):
            super().__init__(parent)
            self._items = []
            self._index = -1
            self._blocked = False
            self._editable = False
            self._edit = _LineEdit()
            self.currentIndexChanged = _Signal()
            self.activated = _Signal()

        def blockSignals(self, b):
            self._blocked = bool(b)

        def setEditable(self, b):
            self._editable = bool(b)

        def setInsertPolicy(self, *_):
            pass

        def setMaxVisibleItems(self, *_):
            pass

        def lineEdit(self):
            return self._edit

        def setEditText(self, t):
            self._edit._text = t

        def clear(self):
            self._items.clear()
            self._index = -1

        def addItem(self, label, data=None):
            self._items.append((label, data))
            if not self._editable and self._index == -1:
                self._set_index(0)

        def addItems(self, labels):
            for label in labels:
                self.addItem(label, None)

        def count(self):
            return len(self._items)

        def itemData(self, idx):
            if 0 <= idx < len(self._items):
                return self._items[idx][1]
            return None

        def itemText(self, idx):
            if 0 <= idx < len(self._items):
                return self._items[idx][0]
            return ""

        def findData(self, value):
            for i, (_l, d) in enumerate(self._items):
                if d == value:
                    return i
            return -1

        def findText(self, text):
            for i, (l, _d) in enumerate(self._items):
                if l == text:
                    return i
            return -1

        def currentIndex(self):
            return self._index

        def currentData(self):
            return self.itemData(self._index)

        def currentText(self):
            if self._editable:
                return self._edit.text()
            return self.itemText(self._index)

        def _set_index(self, idx):
            self._index = idx
            if not self._blocked:
                self.currentIndexChanged.emit(idx)

        def setCurrentIndex(self, idx):
            self._set_index(idx)

        def setCurrentText(self, text):
            i = self.findText(text)
            if i >= 0:
                self._set_index(i)

        def simulate_activate(self, idx):
            self._set_index(idx)
            if not self._blocked:
                self.activated.emit(idx)

    class _GroupBox(_Widget):
        def __init__(self, _title="", parent=None):
            super().__init__(parent)

    class _Frame(_Widget):
        Shape = types.SimpleNamespace(HLine=1)
        Shadow = types.SimpleNamespace(Sunken=1)

        def setFrameShape(self, *_):
            pass

        def setFrameShadow(self, *_):
            pass

    class _ProgressDialog(_Widget):
        def __init__(self, *_args):
            super().__init__()
            self.canceled = _Signal()
            self.val = 0

        def setWindowTitle(self, *_):
            pass

        def setMinimumDuration(self, *_):
            pass

        def setValue(self, v):
            self.val = v

        def show(self):
            pass

        def close(self):
            pass

    class _MessageBox:
        StandardButton = types.SimpleNamespace(Yes=1, No=2, Save=4, Discard=8, Cancel=16)
        next_response = 1

        @classmethod
        def question(cls, *_args):
            return cls.next_response

    class _Timer:
        @staticmethod
        def singleShot(_delay, fn):
            fn()

    aqt_mod = types.ModuleType("aqt")
    aqt_mod.mw = types.SimpleNamespace(col=None, reset=lambda: None)
    aqt_mod.gui_hooks = types.SimpleNamespace(
        profile_will_close=_Hook(),
        collection_will_temporarily_close=_Hook(),
    )
    class _Thread:
        pass

    qt_mod = types.ModuleType("aqt.qt")
    for name, val in dict(
        QApplication=type("QApplication", (), {"font": staticmethod(lambda *_: None)}),
        QPalette=types.SimpleNamespace(ColorRole=types.SimpleNamespace(Window=0)),
        QWidget=_Widget, QVBoxLayout=_Layout, QLabel=_Label, QHBoxLayout=_Layout,
        QPushButton=_PushButton, QComboBox=_ComboBox, QCheckBox=_CheckBox,
        QLineEdit=_LineEdit, QSlider=_Slider, QGroupBox=_GroupBox, QFrame=_Frame,
        Qt=types.SimpleNamespace(
            Orientation=types.SimpleNamespace(Horizontal=1),
            AlignmentFlag=types.SimpleNamespace(AlignVCenter=0),
            TextInteractionFlag=types.SimpleNamespace(TextBrowserInteraction=0),
        ),
        QProgressDialog=_ProgressDialog, QMessageBox=_MessageBox, QTimer=_Timer,
        QStyle=types.SimpleNamespace(StandardPixmap=types.SimpleNamespace(SP_ArrowLeft=1, SP_ArrowRight=2)),
        QThread=_Thread, pyqtSignal=lambda *_a: _Signal(),
    ).items():
        setattr(qt_mod, name, val)
    utils_mod = types.ModuleType("aqt.utils")
    utils_mod.showInfo = lambda *_a: None
    utils_mod.showWarning = lambda *_a: None
    utils_mod.openLink = lambda *_a: None
    aqt_mod.qt = qt_mod
    aqt_mod.utils = utils_mod
    sys.modules["aqt"] = aqt_mod
    sys.modules["aqt.qt"] = qt_mod
    sys.modules["aqt.utils"] = utils_mod
    return True


_STUBBED = _install_aqt_stubs_if_needed()

from ainotepro.config import manager  # noqa: E402
from ainotepro.config.audio_profiles import default_profile  # noqa: E402
from ainotepro.core.manager import AIManager, GenerationRequest  # noqa: E402
from ainotepro.ui import tts_tab  # noqa: E402


class _FakeMedia:
    def __init__(self, directory, *, fail_write=False):
        self._dir = directory
        self.fail_write = fail_write
        self.writes = []

    def dir(self):
        return self._dir

    def write_data(self, hint, data):
        if self.fail_write:
            raise OSError("media write failed")
        name = f"media-{len(self.writes)}-{hint}"
        Path(self._dir, name).write_bytes(data)
        self.writes.append(name)
        return name


class _FakeNote(dict):
    def __init__(self, nid, col, **fields):
        super().__init__(fields)
        self.id = nid
        self.col = col

    def note_type(self):
        return {"id": 1, "flds": [{"name": k} for k in self.keys()]}


class _FakeCollection:
    def __init__(self, media_dir, notes=None):
        self.db = object()
        self.media = _FakeMedia(media_dir)
        self.notes = {nid: dict(fields) for nid, fields in (notes or {}).items()}
        self.undo_calls = []
        self.merged_undos = []
        self.update_calls = 0
        self.fail_add_undo = False
        self.fail_merge_undo = False
        self.fail_update_mode = None  # None | "raise_without_write" | "raise_after_write" | "drop_write"
        self.fail_reread = False

    def get_note(self, nid):
        if self.fail_reread and self.update_calls > 0:
            raise RuntimeError("re-read lost")
        return _FakeNote(nid, self, **self.notes[nid])

    def add_custom_undo_entry(self, label):
        if self.fail_add_undo:
            raise RuntimeError("undo add failed")
        uid = len(self.undo_calls) + 1
        self.undo_calls.append(label)
        return uid

    def merge_undo_entries(self, uid):
        if self.fail_merge_undo:
            raise RuntimeError("undo merge failed")
        self.merged_undos.append(uid)

    def update_note(self, note):
        self.update_calls += 1
        if self.fail_update_mode == "raise_without_write":
            raise RuntimeError("db error before write")
        if self.fail_update_mode == "drop_write":
            return
        self.notes[note.id] = dict(note)
        if self.fail_update_mode == "raise_after_write":
            raise RuntimeError("error after write")


class _ManualTask:
    """Deterministic task runner allowing tests to hold and fire async callbacks manually."""

    def __init__(self, target):
        self.target = target
        self.finished_ok = _CallbackList()
        self.failed = _CallbackList()
        self.finished = _CallbackList()
        self.started = False

    def start(self):
        self.started = True

    def resolve_ok(self, value):
        self.finished_ok.fire(value)
        self.finished.fire()

    def resolve_err(self, err):
        self.failed.fire(str(err))
        self.finished.fire()


class _CallbackList(list):
    def connect(self, fn):
        self.append(fn)

    def fire(self, *args):
        for fn in list(self):
            fn(*args)


def _make_studio_voices():
    return [
        {"id": "registered:us_female__Emma", "name": "Warm — Emma", "language": "en", "category": "us_female", "accent": "American", "gender": "Female"},
        {"id": "registered:us_male__Jack", "name": "Jack", "language": "en", "category": "us_male", "accent": "American", "gender": "Male"},
        {"id": "registered:zh_female__Ruolan", "name": "Ruolan", "language": "zh", "category": "zh_female", "accent": "Mandarin", "gender": "Female"},
        {"id": "registered:uk_female__Dup1", "name": "Shared Name", "language": "en", "category": "uk_female", "accent": "British", "gender": "Female"},
        {"id": "registered:uk_female__Dup2", "name": "Shared Name", "language": "en", "category": "uk_female", "accent": "British", "gender": "Female"},
        {"id": "registered:legacy_ref", "name": "legacy_ref", "language": None, "category": "registered", "accent": None, "gender": None},
    ]


@unittest.skipUnless(_STUBBED, "Headless stub suite runs without system Qt")
class StudioAudioUIAndBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.media_dir = os.path.join(self.root, "media")
        os.makedirs(self.media_dir, exist_ok=True)
        self.col = _FakeCollection(
            self.media_dir,
            {1: {"Front": "Hello world", "Audio": ""}, 2: {"Front": "Second note", "Audio": ""}},
        )
        tts_tab.mw.col = self.col
        self.infos = []
        self.warnings = []
        self.pending_tasks = []
        tts_tab.QMessageBox.next_response = tts_tab.QMessageBox.StandardButton.Yes

        def fake_task(target, success, failure):
            t = _ManualTask(target)
            t.finished_ok.connect(success)
            t.failed.connect(failure)
            t.start()
            self.pending_tasks.append(t)
            return t

        for p in (
            patch.object(manager, "USER_FILES_DIR", self.root),
            patch.object(manager, "CONFIG_FILE", os.path.join(self.root, "user_config.json")),
            patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(self.root, "missing")),
            patch.object(tts_tab, "_task", side_effect=fake_task),
            patch.object(tts_tab, "showInfo", side_effect=self.infos.append),
            patch.object(tts_tab, "showWarning", side_effect=self.warnings.append),
        ):
            p.start()
            self.addCleanup(p.stop)

        # Create initial config with two profiles sharing Studio URL and one Kokoro profile.
        cfg = manager.ConfigManager()
        audio, rev = cfg.get_audio_snapshot()
        p1 = default_profile("StudioA", provider="breeze_gradio")
        p1["source_field"] = "Front"
        p1["destination_field"] = "Audio"
        p1["provider_configs"]["breeze_gradio"]["voices"][0].update(
            enabled=True, voice="registered:us_female__Emma", name="Warm — Emma"
        )
        p2 = default_profile("StudioB", provider="breeze_gradio")
        p2["source_field"] = "Front"
        p2["destination_field"] = "Audio"
        p2["provider_configs"]["breeze_gradio"]["voices"][0].update(
            enabled=True, voice="registered:us_male__Jack", name="Jack", category="us_male"
        )
        audio["profiles"] = {
            "11111111-1111-1111-1111-111111111111": p1,
            "22222222-2222-2222-2222-222222222222": p2,
        }
        audio["last_profile_id"] = "11111111-1111-1111-1111-111111111111"
        cfg.replace_audio(audio, expected_revision=rev)

    def _new_tab(self):
        tab = None
        parent = types.SimpleNamespace(
            generate_button=tts_tab.QPushButton("Generate"),
            tab_widget=types.SimpleNamespace(currentWidget=lambda: tab),
        )
        tab = tts_tab.TTSTab(parent=parent, note_ids=[1, 2])
        return tab, parent

    def test_t03a_t03b_studio_session_discovery_dedup_and_url_invalidation(self):
        tab, parent = self._new_tab()
        # First activation of Studio starts exactly one probe task.
        self.assertEqual(len(self.pending_tasks), 1)
        first_task = self.pending_tasks[0]
        self.assertIn("Checking", tab.status_label.text())
        self.assertFalse(tab.retry_button.isEnabled())

        # Editing speed, preview text, category, switching to Edge and back, or switching
        # to another Profile sharing the same URL must NOT start a second probe!
        tab.voice_blocks[0]["speed"].setValue(10)
        tab.voice_blocks[0]["preview"].setText("edited preview")
        tab.voice_blocks[1]["gender"].setCurrentText("Female")
        tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("edge_tts"))
        # Pop edge task from pending_tasks tracking separately
        self.assertEqual(len(self.pending_tasks), 2)  # 1 studio + 1 edge
        tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("breeze_gradio"))
        self.assertEqual(len(self.pending_tasks), 2)  # still only 1 studio probe!

        # Complete first Studio probe; edits to draft are preserved and NOT overwritten!
        voices = _make_studio_voices()
        first_task.resolve_ok(voices)
        self.assertIn("Ready · 6 voices", tab.status_label.text())
        self.assertEqual(tab._draft["provider_configs"]["breeze_gradio"]["voices"][0]["speed"], 1.1)
        self.assertEqual(tab._draft["provider_configs"]["breeze_gradio"]["voices"][0]["preview_text"], "edited preview")
        self.assertTrue(parent.generate_button.isEnabled())
        self.assertFalse(tab.retry_button.isVisible())

        # Equivalent URL edit (whitespace / trailing slash) does NOT re-probe!
        tab.url_edit.setText("  http://127.0.0.1:7861/  ")
        tab.url_edit.editingFinished.emit()
        self.assertEqual(len(self.pending_tasks), 2)

        # Switching to StudioB (same URL) reuses session snapshot with ZERO new probe.
        tab._draft = copy.deepcopy(tab._saved)
        tab._apply_draft()
        tab._on_profile_selection_changed(tab.profile_combo.findData("22222222-2222-2222-2222-222222222222"))
        self.assertEqual(len(self.pending_tasks), 2)
        self.assertIn("Ready · 6 voices", tab.status_label.text())

        # Duplicate display names are disambiguated with ID.
        tab.voice_blocks[0]["accent"].setCurrentText("British")
        tab.voice_blocks[0]["gender"].setCurrentText("Female")
        labels = [tab.voice_blocks[0]["voice"].itemText(i) for i in range(tab.voice_blocks[0]["voice"].count())]
        self.assertIn("Shared Name (registered:uk_female__Dup1)", labels)
        self.assertIn("Shared Name (registered:uk_female__Dup2)", labels)

        # Actual URL change starts new probe; late result from old URL or closed tab is ignored.
        tab.url_edit.setText("http://127.0.0.1:7999")
        tab.url_edit.editingFinished.emit()
        self.assertEqual(len(self.pending_tasks), 3)
        old_url_task = self.pending_tasks[2]
        tab.url_edit.setText("http://127.0.0.1:7888")
        tab.url_edit.editingFinished.emit()
        self.assertEqual(len(self.pending_tasks), 4)
        new_url_task = self.pending_tasks[3]
        # Late failure from old URL must NOT overwrite checking state of 7888.
        old_url_task.resolve_err("failed_probe: old down")
        self.assertIn("Checking", tab.status_label.text())

        # Empty valid list succeeds cleanly (Ready · No saved voices), disables Generate/Preview.
        new_url_task.resolve_ok([])
        self.assertIn("Ready · No saved voices", tab.status_label.text())
        self.assertFalse(parent.generate_button.isEnabled())

        # Failure requires explicit Retry (never auto-retries on edits).
        tab.url_edit.setText("http://127.0.0.1:7777")
        tab.url_edit.editingFinished.emit()
        fail_task = self.pending_tasks[-1]
        fail_task.resolve_err("failed_probe: offline")
        self.assertIn("Unavailable", tab.status_label.text())
        self.assertTrue(tab.retry_button.isVisible())
        self.assertTrue(tab.retry_button.isEnabled())
        tab.voice_blocks[0]["speed"].setValue(5)
        self.assertEqual(len(self.pending_tasks), 5)  # no auto retry
        tab.retry_button.clicked.emit()
        self.assertEqual(len(self.pending_tasks), 6)  # explicit retry

        # Closing discards session discovery and ignores late probe completion.
        late_task = self.pending_tasks[-1]
        tts_tab.QMessageBox.next_response = tts_tab.QMessageBox.StandardButton.Discard
        self.assertTrue(tab.can_close())
        self.assertEqual(tab._studio_discovery, {})
        late_task.resolve_ok(voices)
        self.assertEqual(tab._studio_discovery, {})

    def test_t04_t04a_t04b_explicit_voice_clear_and_offline_mismatch_preservation(self):
        tab, _parent = self._new_tab()
        probe_task = self.pending_tasks[0]
        probe_task.resolve_err("failed_probe: offline")  # Studio offline!

        # Offline slot still retains saved voice & name and offers explicit No voice item.
        v_combo = tab.voice_blocks[0]["voice"]
        self.assertEqual(v_combo.itemData(0), "")
        self.assertEqual(v_combo.itemText(0), "No voice (clear selection)")
        self.assertEqual(v_combo.currentData(), "registered:us_female__Emma")

        # Switching Language to Chinese keeps old English ID without erasing it,
        # and blocks save/generate due to category/language mismatch.
        tab.language_combo.setCurrentIndex(tab.language_combo.findData("zh"))
        self.assertEqual(
            tab._draft["provider_configs"]["breeze_gradio"]["voices"][0]["voice"],
            "registered:us_female__Emma",
        )
        self.assertFalse(tab.save_profile())
        self.assertTrue(any("match" in w.lower() for w in self.warnings))
        self.warnings.clear()

        # Disabling alone does NOT erase the saved voice ID; explicit No voice clears ID and name.
        tab.voice_blocks[0]["enable"].setChecked(False)
        self.assertEqual(
            tab._draft["provider_configs"]["breeze_gradio"]["voices"][0]["voice"],
            "registered:us_female__Emma",
        )
        # Programmatic currentIndex=-1 does not erase either.
        v_combo.setCurrentIndex(-1)
        tab._capture()
        self.assertEqual(
            tab._draft["provider_configs"]["breeze_gradio"]["voices"][0]["voice"],
            "registered:us_female__Emma",
        )
        # Explicit activation of No voice (index 0) clears both voice and name even offline.
        v_combo.simulate_activate(0)
        slot0 = tab._draft["provider_configs"]["breeze_gradio"]["voices"][0]
        self.assertEqual(slot0["voice"], "")
        self.assertEqual(slot0["name"], "")
        self.assertTrue(tab.save_profile())

        # D02: no instruction/seed/cfg widgets or persisted fields.
        saved_json = json.dumps(tab._audio)
        for forbidden in ("instruction", "cfg_scale", "seed"):
            self.assertNotIn(forbidden, saved_json)

        # Cancelled Profile switch keeps current draft & explicit clear intact.
        tab.language_combo.setCurrentIndex(tab.language_combo.findData("en"))
        tab.voice_blocks[1]["enable"].setChecked(True)
        tts_tab.QMessageBox.next_response = tts_tab.QMessageBox.StandardButton.Cancel
        tab._on_profile_selection_changed(tab.profile_combo.findData("22222222-2222-2222-2222-222222222222"))
        self.assertEqual(tab._profile_id, "11111111-1111-1111-1111-111111111111")
        self.assertTrue(tab._draft["provider_configs"]["breeze_gradio"]["voices"][1]["enabled"])

    def test_t07a_t07b_preview_lifecycle_generation_and_non_invalidation(self):
        tab, _parent = self._new_tab()
        self.pending_tasks[0].resolve_ok(_make_studio_voices())
        tab.voice_blocks[0]["enable"].setChecked(True)
        tab.voice_blocks[1]["enable"].setChecked(True)
        tab.voice_blocks[1]["voice"].simulate_activate(1)

        with patch.object(tts_tab, "play_preview") as play_mock:
            # 1. Preview on slot 0 -> slot 0 disabled while slot 1 stays enabled; cancel switch does NOT invalidate.
            tab._preview(0)
            p_task1 = self.pending_tasks[-1]
            self.assertFalse(tab.voice_blocks[0]["button"].isEnabled())
            self.assertTrue(tab.voice_blocks[1]["button"].isEnabled())
            tts_tab.QMessageBox.next_response = tts_tab.QMessageBox.StandardButton.Cancel
            tab._on_profile_selection_changed(tab.profile_combo.findData("22222222-2222-2222-2222-222222222222"))
            # Equivalent URL edit also does NOT invalidate!
            tab.url_edit.setText("http://127.0.0.1:7861/")
            tab.url_edit.editingFinished.emit()
            # Unrelated slot 1 edit does NOT invalidate slot 0 preview!
            tab.voice_blocks[1]["preview"].setText("other slot")
            self.assertIsNotNone(tab._preview_pending)

            # Supersede with slot 1 preview -> slot 0 re-enabled, old task1 result ignored!
            tab._preview(1)
            p_task2 = self.pending_tasks[-1]
            self.assertTrue(tab.voice_blocks[0]["button"].isEnabled())
            self.assertFalse(tab.voice_blocks[1]["button"].isEnabled())
            p_task1.resolve_ok(b"OLD-MP3")
            p_task1.resolve_err("OLD-ERR")
            play_mock.assert_not_called()
            self.assertEqual(self.warnings, [])

            # Editing slot 1 invalidates p_task2 and restores button via _refresh_availability.
            tab.voice_blocks[1]["preview"].setText("changed slot 1")
            self.assertIsNone(tab._preview_pending)
            self.assertTrue(tab.voice_blocks[1]["button"].isEnabled())
            p_task2.resolve_ok(b"STALE-MP3")
            play_mock.assert_not_called()

            # Valid preview plays and re-enables button only when ready & not running.
            tab._preview(0)
            p_task3 = self.pending_tasks[-1]
            p_task3.resolve_ok(b"VALID-MP3")
            play_mock.assert_called_once_with(b"VALID-MP3")
            self.assertTrue(tab.voice_blocks[0]["button"].isEnabled())

    def test_t07c_t07d_t07e_t07f_collection_identity_and_commit_stage_classification(self):
        tab, _parent = self._new_tab()
        self.pending_tasks[0].resolve_ok(_make_studio_voices())

        # 1. Happy path multi-note batch with Studio + provenance + single-step Undo.
        with patch.object(tts_tab, "create_provider") as cp:
            cp.return_value.generate.return_value = b"MP3-BYTES"
            tab.on_generate_tts()
            while len(self.pending_tasks) > 1:
                task = self.pending_tasks.pop(1)
                task.resolve_ok(task.target())
        self.assertEqual(tab._results, {"success": 2})
        self.assertEqual(len(self.col.undo_calls), 1)
        self.assertEqual(len(self.col.merged_undos), 2)
        self.assertIn("[sound:", self.col.notes[1]["Audio"])

        # 2. T07c: Collection switched/reopened with same note IDs discards late audio (0 writes!).
        self.col.notes = {1: {"Front": "Fresh one", "Audio": ""}, 2: {"Front": "Fresh two", "Audio": ""}}
        col_new = _FakeCollection(
            self.media_dir,
            {1: {"Front": "Fresh one", "Audio": ""}, 2: {"Front": "Fresh two", "Audio": ""}},
        )
        tab2, _ = self._new_tab()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        tab2.on_generate_tts()
        in_flight = self.pending_tasks[-1]
        tts_tab.mw.col = col_new
        in_flight.resolve_ok(b"LATE-AUDIO")
        self.assertEqual(col_new.media.writes, [])
        self.assertEqual(col_new.update_calls, 0)
        self.assertEqual(col_new.undo_calls, [])

        # 3. T07f: update_note exception AFTER persistence still counts success/persisted and merges Undo!
        col3 = _FakeCollection(self.media_dir, {1: {"Front": "One", "Audio": ""}})
        col3.fail_update_mode = "raise_after_write"
        tts_tab.mw.col = col3
        tab3, _ = self._new_tab()
        tab3.note_ids = [1]
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        with patch.object(tts_tab, "create_provider") as cp:
            cp.return_value.generate.return_value = b"MP3-OK"
            tab3.on_generate_tts()
            self.pending_tasks[-1].resolve_ok(b"MP3-OK")
        self.assertEqual(tab3._results, {"success": 1})
        self.assertEqual(len(col3.merged_undos), 1)

        # 4. T07f: re-read fails after update_note -> commit_unverified (exact count 1) & stops batch!
        col4 = _FakeCollection(self.media_dir, {1: {"Front": "One", "Audio": ""}, 2: {"Front": "Two", "Audio": ""}})
        col4.fail_reread = True
        tts_tab.mw.col = col4
        tab4, _ = self._new_tab()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        tab4.on_generate_tts()
        self.pending_tasks[-1].resolve_ok(b"MP3-UNVERIFIED")
        self.assertEqual(tab4._results.get("commit_unverified"), 1)
        self.assertEqual(tab4._results.get("failed_commit", 0), 0)
        self.assertEqual(tab4._results.get("cancelled"), 1)

        # 5. T07f: Undo merge failure keeps committed note and provenance, stops batch!
        col5 = _FakeCollection(self.media_dir, {1: {"Front": "One", "Audio": ""}, 2: {"Front": "Two", "Audio": ""}})
        col5.fail_merge_undo = True
        tts_tab.mw.col = col5
        tab5, _ = self._new_tab()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        tab5.on_generate_tts()
        self.pending_tasks[-1].resolve_ok(b"MP3-UNDO-MERGE-FAIL")
        self.assertEqual(tab5._results.get("success"), 1)
        self.assertEqual(tab5._results.get("cancelled"), 1)
        self.assertIn("Undo grouping failed", tab5._halt_reason)

        # 6. P01/F12: Confirmed persistence followed by collection invalidation before undo merge
        # still counts success=1 and stops the batch with manual inspection guidance.
        col6 = _FakeCollection(self.media_dir, {1: {"Front": "One", "Audio": ""}, 2: {"Front": "Two", "Audio": ""}})
        tts_tab.mw.col = col6
        tab6, _ = self._new_tab()
        tab6.note_ids = [1, 2]
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        orig_get_note = col6.get_note

        def invalidate_after_confirm_reread(nid):
            note = orig_get_note(nid)
            if col6.update_calls > 0:
                col6.db = None
            return note
        col6.get_note = invalidate_after_confirm_reread
        tab6.on_generate_tts()
        self.pending_tasks[-1].resolve_ok(b"MP3-POST-COMMIT-INVALID")
        self.assertEqual(tab6._results, {"success": 1, "cancelled": 1})
        self.assertIn("inspect the note manually", tab6._halt_reason)

        # 7. Legacy AIManager.generate_audio_for_field remains blocked.
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            AIManager().generate_audio_for_field(
                GenerationRequest(note_ids=[1], source_field="Front", destination_field="Audio",
                                  service_type="audio", provider="breeze_gradio")
            )

    def test_kokoro_multilingual_ui_edge_skip_replace_and_cancel(self):
        tab, parent = self._new_tab()
        self.pending_tasks[0].resolve_ok(_make_studio_voices())

        # Switch to Kokoro multilingual
        tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("kokoro_gradio"))
        k_probe = self.pending_tasks[-1]
        k_probe.resolve_ok(["af_heart", "zf_xiaobei", "jf_alpha", "pf_dora"])
        lang_codes = [tab.language_combo.itemData(i) for i in range(tab.language_combo.count())]
        self.assertEqual(lang_codes, ["en", "zh", "ja", "pt"])

        # Switch to Japanese -> Accent=Japanese, Gender=Female, Unrated rating shown
        tab.language_combo.setCurrentIndex(tab.language_combo.findData("ja"))
        self.assertEqual(tab.voice_blocks[0]["accent"].currentText(), "Japanese")
        items = [tab.voice_blocks[0]["voice"].itemText(i) for i in range(tab.voice_blocks[0]["voice"].count())]
        self.assertTrue(any("Unrated (jf_alpha)" in item for item in items))
        tab.voice_blocks[0]["enable"].setChecked(True)
        tab.voice_blocks[0]["voice"].simulate_activate(1)
        # Slots 1 and 2 have default English IDs that mismatch Japanese; explicitly clear them (F08).
        tab.voice_blocks[1]["voice"].simulate_activate(0)
        tab.voice_blocks[2]["voice"].simulate_activate(0)
        self.assertEqual(tab._draft["provider_configs"]["kokoro_gradio"]["voices"][0]["voice"], "jf_alpha")
        self.assertEqual(tab._draft["provider_configs"]["kokoro_gradio"]["voices"][1]["voice"], "")

        # Cancel mid-batch stops remaining notes
        with patch.object(tts_tab, "create_provider") as cp:
            cp.return_value.generate.return_value = b"KOKORO-MP3"
            tab.on_generate_tts()
            t1 = self.pending_tasks[-1]
            t1.resolve_ok(b"KOKORO-MP3")
            tab.request_cancel()
            t2 = self.pending_tasks[-1]
            t2.resolve_ok(b"KOKORO-MP3")
        self.assertEqual(tab._results, {"success": 1, "cancelled": 1})

        # D01/D02 Replace replaces all existing audio regardless of source, leaving old media on disk
        manual_file = Path(self.media_dir, "manual.mp3")
        manual_file.write_bytes(b"MANUAL-AUDIO")
        self.col.notes[2]["Audio"] = "Keep text [sound:manual.mp3]"
        tab.replace_check.setChecked(True)
        with patch.object(tts_tab, "create_provider") as cp:
            cp.return_value.generate.return_value = b"KOKORO-REPLACE"
            tab.on_generate_tts()
            self.pending_tasks[-1].resolve_ok(b"KOKORO-REPLACE")
            self.pending_tasks[-1].resolve_ok(b"KOKORO-REPLACE")
        self.assertEqual(tab._results, {"success": 2})
        self.assertNotIn("manual.mp3", self.col.notes[2]["Audio"])
        self.assertTrue(self.col.notes[2]["Audio"].startswith("Keep text [sound:"))
        self.assertTrue(manual_file.exists())

        # Edge-TTS regression
        tab.generate_combo.setCurrentIndex(tab.generate_combo.findData("edge_tts"))
        edge_task = self.pending_tasks[-1]
        edge_task.resolve_ok({"Female": ["en-US-AriaNeural"], "Male": ["en-US-GuyNeural"]})
        self.assertTrue(parent.generate_button.isEnabled())

    def test_f16_studio_disconnect_recovery_and_ignore_ordinary_or_stale_errors(self):
        from ainotepro.services.audio._gradio_transport import CONNECTION_FAILURE_MARKER
        tab, parent = self._new_tab()
        self.pending_tasks[0].resolve_ok(_make_studio_voices())
        self.assertTrue(parent.generate_button.isEnabled())
        self.assertFalse(tab.retry_button.isVisible())

        # 1. Ordinary synthesis error does NOT mark Studio disconnected.
        tab._preview(0)
        p_ord = self.pending_tasks[-1]
        p_ord.resolve_err("failed_synthesis: Gradio server reported an error")
        self.assertIn("Ready · 6 voices", tab.status_label.text())
        self.assertFalse(tab.retry_button.isVisible())
        self.assertTrue(parent.generate_button.isEnabled())

        # 2. Stale preview connection error after URL change does NOT pollute current endpoint.
        tab._preview(0)
        p_stale = self.pending_tasks[-1]
        tab.url_edit.setText("http://127.0.0.1:7899")
        tab.url_edit.editingFinished.emit()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        p_stale.resolve_err(f"failed_synthesis: {CONNECTION_FAILURE_MARKER} (ConnectionRefusedError)")
        self.assertIn("Ready · 6 voices", tab.status_label.text())
        self.assertFalse(tab.retry_button.isVisible())

        # 3. Current active endpoint connection failure on Preview -> Unavailable + Retry visible/enabled.
        tab._preview(0)
        p_conn = self.pending_tasks[-1]
        p_conn.resolve_err(f"failed_synthesis: {CONNECTION_FAILURE_MARKER} (ConnectionRefusedError)")
        self.assertIn("Unavailable", tab.status_label.text())
        self.assertTrue(tab.retry_button.isVisible())
        self.assertTrue(tab.retry_button.isEnabled())
        self.assertFalse(parent.generate_button.isEnabled())

        # 4. Explicit Retry re-discovers and restores Ready.
        tab.retry_button.clicked.emit()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        self.assertIn("Ready · 6 voices", tab.status_label.text())
        self.assertFalse(tab.retry_button.isVisible())
        self.assertTrue(parent.generate_button.isEnabled())

        # 5. Connection failure during Generate batch also transitions to Unavailable + Retry.
        tab.on_generate_tts()
        b_task1 = self.pending_tasks[-1]
        b_task1.resolve_err(f"failed_synthesis: {CONNECTION_FAILURE_MARKER} (ConnectionResetError)")
        self.assertIn("Unavailable", tab.status_label.text())
        self.assertTrue(tab.retry_button.isVisible())
        # Finish note 2 so batch completes and Retry becomes enabled.
        b_task2 = self.pending_tasks[-1]
        b_task2.resolve_err(f"failed_synthesis: {CONNECTION_FAILURE_MARKER} (ConnectionRefusedError)")
        self.assertTrue(tab.retry_button.isVisible())
        self.assertTrue(tab.retry_button.isEnabled())
        self.assertEqual(tab._results, {"failed_synthesis": 2})

    def test_f17_preview_pending_cleared_on_profile_save_as_delete_and_library_import(self):
        tab, _parent = self._new_tab()
        self.pending_tasks[0].resolve_ok(_make_studio_voices())
        with patch.object(tts_tab, "play_preview") as play_mock:
            # 1. Save As new Profile name changes _profile_id -> clears pending & re-enables Preview.
            tab._preview(0)
            p1 = self.pending_tasks[-1]
            self.assertFalse(tab.voice_blocks[0]["button"].isEnabled())
            tab.profile_combo.setEditText("StudioCopied")
            self.assertTrue(tab.save_profile())
            self.assertIsNone(tab._preview_pending)
            self.assertTrue(tab.voice_blocks[0]["button"].isEnabled())
            p1.resolve_ok(b"OLD-MP3")
            p1.resolve_err("OLD-ERR")
            play_mock.assert_not_called()

            # 2. Failed Save does NOT invalidate valid pending preview.
            tab._preview(0)
            p2 = self.pending_tasks[-1]
            tab.profile_combo.setEditText("")  # invalid blank name
            self.assertFalse(tab.save_profile())
            self.assertIsNotNone(tab._preview_pending)
            self.assertFalse(tab.voice_blocks[0]["button"].isEnabled())

            # 3. Deleting the CURRENT active profile clears pending & re-enables Preview.
            tab.profile_combo.setEditText("StudioCopied")
            tts_tab.QMessageBox.next_response = tts_tab.QMessageBox.StandardButton.Yes
            self.assertTrue(tab.delete_profile())
            self.assertIsNone(tab._profile_id)
            self.assertIsNone(tab._preview_pending)
            self.assertTrue(tab.voice_blocks[0]["button"].isEnabled())
            p2.resolve_ok(b"DELETED-MP3")
            play_mock.assert_not_called()

            # 4. Deleting a DIFFERENT profile does NOT invalidate active preview.
            tab._preview(0)
            p3 = self.pending_tasks[-1]
            other_idx = tab.profile_combo.findData("22222222-2222-2222-2222-222222222222")
            tab.profile_combo.setEditText("StudioB")
            self.assertTrue(tab.delete_profile())
            self.assertIsNotNone(tab._preview_pending)
            p3.resolve_ok(b"STILL-VALID")
            play_mock.assert_called_once_with(b"STILL-VALID")
            self.assertEqual(other_idx >= 0, True)

            # 5. refresh_after_library_import clears pending preview cleanly.
            tab._draft = copy.deepcopy(tab._saved)
            tab._preview(0)
            p4 = self.pending_tasks[-1]
            self.assertTrue(tab.refresh_after_library_import())
            self.assertIsNone(tab._preview_pending)
            p4.resolve_ok(b"IMPORT-STALE")
            self.assertEqual(play_mock.call_count, 1)

    def test_f19_per_note_accounting_on_collection_invalidation_and_cancel(self):
        # 1. Collection invalidated during synthesis, late success callback -> in-flight note counted as cancelled.
        tab1, _ = self._new_tab()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        tab1.on_generate_tts()
        t1 = self.pending_tasks[-1]
        tts_tab.mw.col = _FakeCollection(self.media_dir, {1: {"Front": "A", "Audio": ""}, 2: {"Front": "B", "Audio": ""}})
        t1.resolve_ok(b"MP3")
        self.assertEqual(sum(tab1._results.values()), 2)
        self.assertEqual(tab1._results, {"cancelled": 2})

        # 2. Collection invalidated during synthesis, late failure callback -> in-flight note counted as cancelled.
        self.col = _FakeCollection(self.media_dir, {1: {"Front": "A", "Audio": ""}, 2: {"Front": "B", "Audio": ""}})
        tts_tab.mw.col = self.col
        tab2, _ = self._new_tab()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        tab2.on_generate_tts()
        t2 = self.pending_tasks[-1]
        tts_tab.mw.col = None
        t2.resolve_err("failed_synthesis: some error")
        self.assertEqual(sum(tab2._results.values()), 2)
        self.assertEqual(tab2._results, {"cancelled": 2})

        # 3. Same-instance col.db replaced (reopen) stops batch & accounts every note once.
        self.col = _FakeCollection(self.media_dir, {1: {"Front": "A", "Audio": ""}, 2: {"Front": "B", "Audio": ""}})
        tts_tab.mw.col = self.col
        tab3, _ = self._new_tab()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        tab3.on_generate_tts()
        t3 = self.pending_tasks[-1]
        self.col.db = object()  # Simulates same Collection instance closed & reopened!
        t3.resolve_ok(b"MP3-REOPENED")
        self.assertEqual(self.col.update_calls, 0)
        self.assertEqual(sum(tab3._results.values()), 2)
        self.assertEqual(tab3._results, {"cancelled": 2})

        # 4. Cancel mid-flight counts in-flight note + remaining notes once each.
        self.col = _FakeCollection(self.media_dir, {1: {"Front": "A", "Audio": ""}, 2: {"Front": "B", "Audio": ""}})
        tts_tab.mw.col = self.col
        tab4, _ = self._new_tab()
        self.pending_tasks[-1].resolve_ok(_make_studio_voices())
        tab4.on_generate_tts()
        t4 = self.pending_tasks[-1]
        tab4.request_cancel()
        t4.resolve_ok(b"MP3-CANCELLED")
        self.assertEqual(self.col.update_calls, 0)
        self.assertEqual(sum(tab4._results.values()), 2)
        self.assertEqual(tab4._results, {"cancelled": 2})

    def test_f15_ui_and_logs_do_not_leak_malformed_url_markers(self):
        import http.server
        import io
        import contextlib
        from unittest.mock import patch

        secret_base = "SENSITIVE-UI-BASE-7711"
        secret_dl = "SENSITIVE-UI-DL-6622"

        class BadDlHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.dumps({"event_id": "bad1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                malicious = f"http://[{secret_dl}/gradio_api/file=x.mp3"
                body = f"event: complete\ndata: {json.dumps([{'url': malicious}, {'url': malicious}, 'ok'])}\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), BadDlHandler)
        __import__("threading").Thread(target=srv.serve_forever, daemon=True).start()
        try:
            tab, _ = self._new_tab()
            self.pending_tasks[-1].resolve_ok(_make_studio_voices())
            # 1. Malformed base URL probe via Retry must not leak base secret into status_label or Retry UI.
            tab.url_edit.setText(f"http://[{secret_base}/")
            tab._url_changed()
            task = self.pending_tasks.pop()
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                try:
                    task.target()
                except Exception as exc:
                    task.resolve_err(str(exc))
                else:
                    self.fail("Expected malformed base URL probe to fail")
            self.assertNotIn(secret_base, tab.status_label.text())
            self.assertNotIn(secret_base, stdout.getvalue())

            # 2. Server-returned malformed download URL in Preview & Batch must not leak into warnings or logs.
            bad_dl_url = f"http://127.0.0.1:{srv.server_address[1]}"
            tab.url_edit.setText(bad_dl_url)
            tab._url_changed()
            self.pending_tasks.pop().resolve_ok(_make_studio_voices())
            self.warnings.clear()
            tab._preview(0)
            ptask = self.pending_tasks.pop()
            with contextlib.redirect_stdout(stdout):
                try:
                    ptask.target()
                except Exception as exc:
                    ptask.resolve_err(str(exc))
                else:
                    self.fail("Expected malformed download URL to fail")
            self.assertTrue(self.warnings)
            self.assertNotIn(secret_dl, "\n".join(self.warnings))
            self.assertNotIn(secret_dl, stdout.getvalue())

            tab.on_generate_tts()
            btask = self.pending_tasks.pop()
            with contextlib.redirect_stdout(stdout):
                try:
                    btask.target()
                except Exception as exc:
                    btask.resolve_err(str(exc))
                else:
                    self.fail("Expected malformed download URL in batch to fail")
            self.assertNotIn(secret_dl, stdout.getvalue())
            self.assertEqual(self.col.update_calls, 0)
        finally:
            srv.shutdown()
            srv.server_close()


try:
    import PyQt6  # noqa: F401
    import anki.collection  # noqa: F401
    _HAS_REAL_ANKI_QT = not _STUBBED
except ImportError:
    _HAS_REAL_ANKI_QT = False


@unittest.skipUnless(_HAS_REAL_ANKI_QT, "Requires Anki PyQt6 + anki runtime")
class RealQtAndAnkiCollectionTests(unittest.TestCase):
    """Exercise genuine QComboBox/QLineEdit/QCheckBox widgets and real anki.collection.Collection."""

    def test_real_qt_widgets_and_real_anki_collection_commit_undo_and_close_guard(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QPushButton
        from anki.collection import Collection

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            col_path = os.path.join(tmp, "collection.anki2")
            col = Collection(col_path)
            try:
                model = col.models.by_name("Basic")
                note1 = col.new_note(model)
                note1["Front"] = "Hello real Anki"
                note1["Back"] = ""
                col.add_note(note1, 1)
                note2 = col.new_note(model)
                note2["Front"] = "Second real Anki"
                note2["Back"] = ""
                col.add_note(note2, 1)

                fake_mw = types.SimpleNamespace(col=col, reset=lambda: None)
                with (
                    patch.object(tts_tab, "mw", fake_mw),
                    patch("ainotepro.core.utils.mw", fake_mw),
                    patch.object(manager, "USER_FILES_DIR", tmp),
                    patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                    patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                    patch.object(tts_tab, "showInfo"),
                    patch.object(tts_tab, "showWarning"),
                    patch.object(tts_tab.QMessageBox, "question", return_value=tts_tab.QMessageBox.StandardButton.Yes),
                    patch.object(tts_tab, "_task") as task_mock,
                ):
                    tasks = []
                    def spawn(target, success, failure):
                        t = _ManualTask(target)
                        t.finished_ok.connect(success)
                        t.failed.connect(failure)
                        tasks.append(t)
                        return t
                    task_mock.side_effect = spawn

                    cfg = manager.ConfigManager()
                    audio, rev = cfg.get_audio_snapshot()
                    pid = next(iter(audio["profiles"]))
                    prof = audio["profiles"][pid]
                    prof["provider"] = "breeze_gradio"
                    prof["source_field"] = "Front"
                    prof["destination_field"] = "Back"
                    prof["provider_configs"]["breeze_gradio"]["voices"][0].update(
                        enabled=True, voice="registered:us_female__Emma", name="Warm — Emma"
                    )
                    cfg.replace_audio(audio, expected_revision=rev)

                    tab = None
                    parent = tts_tab.QWidget()
                    parent.generate_button = QPushButton("Generate")
                    parent.tab_widget = types.SimpleNamespace(currentWidget=lambda: tab)
                    tab = tts_tab.TTSTab(parent=parent, note_ids=[note1.id, note2.id])
                    # Real QComboBox & probe completion
                    tasks.pop(0).resolve_ok(_make_studio_voices())
                    self.assertIn("Ready · 6 voices", tab.status_label.text())
                    self.assertEqual(tab.voice_blocks[0]["voice"].itemData(0), "")

                    # Real batch commit -> real media write -> real update_note -> real Undo -> provenance
                    with patch.object(tts_tab, "create_provider") as cp:
                        cp.return_value.generate.return_value = b"\xff\xfb\x90\x04" + b"\x00" * 512
                        tab.on_generate_tts()
                        while tab._running:
                            app.processEvents()
                            if tasks:
                                t = tasks.pop(0)
                                t.resolve_ok(t.target())
                        app.processEvents()

                    reloaded1 = col.get_note(note1.id)
                    reloaded2 = col.get_note(note2.id)
                    self.assertRegex(reloaded1["Back"], r"\[sound:.*\.mp3\]")
                    self.assertRegex(reloaded2["Back"], r"\[sound:.*\.mp3\]")

                    # Single-step Undo reverts both notes cleanly!
                    col.undo()
                    self.assertEqual(col.get_note(note1.id)["Back"], "")
                    self.assertEqual(col.get_note(note2.id)["Back"], "")

                    # Collection closed before late callback -> zero writes even if reopened!
                    tab.on_generate_tts()
                    in_flight = tasks.pop(0)
                    col.close()
                    col_reopened = Collection(col_path)
                    try:
                        fake_mw.col = col_reopened
                        in_flight.resolve_ok(b"LATE")
                        self.assertEqual(col_reopened.get_note(note1.id)["Back"], "")
                    finally:
                        col_reopened.close()
                    tab.close()
                    app.processEvents()
            finally:
                try:
                    col.close()
                except Exception:
                    pass

    def test_real_qthread_and_same_instance_collection_reopen_with_real_http_gradio(self):
        """Exercise real AsyncTask QThread + real BreezeGradioProvider + real Collection.reopen()."""
        import http.server
        import socketserver
        import time

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QPushButton
        from anki.collection import Collection

        app = QApplication.instance() or QApplication([])
        mp3 = (bytes([0xFF, 0xFB, 0x90, 0x04]) + b"\x00" * (417 - 4)) * 2
        voices_payload = {
            "schema_version": 1,
            "voices": [
                {
                    "id": "registered:us_female__Emma",
                    "name": "Warm — Emma",
                    "language": "en",
                    "category": "us_female",
                    "accent": "American",
                    "gender": "Female",
                }
            ],
        }

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/gradio_api/info":
                    info = {
                        "named_endpoints": {
                            "/synthesize": {
                                "parameters": [
                                    {"parameter_name": n}
                                    for n in ("text", "voice", "speed", "instruction", "seed", "cfg_scale")
                                ],
                                "returns": [{}, {}, {}],
                            },
                            "/list_voices": {"parameters": [], "returns": [{"component": "Json"}]},
                        }
                    }
                    body = json.dumps(info).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/gradio_api/call/list_voices/lv1"):
                    body = f"event: complete\ndata: {json.dumps([voices_payload])}\n\n".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith(("/gradio_api/call/synthesize/s1", "/gradio_api/call/synthesize_compact/s1")):
                    if server_state["delay"] > 0:
                        time.sleep(server_state["delay"])
                    payload = [{"url": "/gradio_api/file=/tmp/studio.mp3"}, {"url": "/gradio_api/file=/tmp/studio.mp3"}, "ok"]
                    body = f"event: complete\ndata: {json.dumps(payload)}\n\n".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/gradio_api/file="):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(mp3)))
                    self.end_headers()
                    self.wfile.write(mp3)

            def do_POST(self):
                eid = "lv1" if "list_voices" in self.path else "s1"
                body = json.dumps({"event_id": eid}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        server_state = {"delay": 0.0}
        srv = Server(("127.0.0.1", 0), Handler)
        srv_thread = __import__("threading").Thread(target=srv.serve_forever, daemon=True)
        srv_thread.start()
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"

        def spin_until(predicate, timeout_s=5.0):
            deadline = time.monotonic() + timeout_s
            while not predicate():
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for real QThread callback")
                app.processEvents()
                time.sleep(0.01)
            app.processEvents()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                col_path = os.path.join(tmp, "collection.anki2")
                col = Collection(col_path)
                try:
                    model = col.models.by_name("Basic")
                    note1 = col.new_note(model)
                    note1["Front"] = "Real QThread One"
                    note1["Back"] = ""
                    col.add_note(note1, 1)
                    note2 = col.new_note(model)
                    note2["Front"] = "Real QThread Two"
                    note2["Back"] = ""
                    col.add_note(note2, 1)

                    fake_mw = types.SimpleNamespace(col=col, reset=lambda: None)
                    warnings = []
                    with (
                        patch.object(tts_tab, "mw", fake_mw),
                        patch("ainotepro.core.utils.mw", fake_mw),
                        patch.object(manager, "USER_FILES_DIR", tmp),
                        patch.object(manager, "CONFIG_FILE", os.path.join(tmp, "user_config.json")),
                        patch.object(manager, "LEGACY_USER_DATA_DIR", os.path.join(tmp, "missing")),
                        patch.object(tts_tab, "showInfo"),
                        patch.object(tts_tab, "showWarning", side_effect=warnings.append),
                        patch.object(tts_tab.QMessageBox, "question", return_value=tts_tab.QMessageBox.StandardButton.Yes),
                        patch.object(tts_tab, "play_preview") as play_mock,
                    ):
                        cfg = manager.ConfigManager()
                        audio, rev = cfg.get_audio_snapshot()
                        pid = next(iter(audio["profiles"]))
                        prof = audio["profiles"][pid]
                        prof["provider"] = "breeze_gradio"
                        prof["source_field"] = "Front"
                        prof["destination_field"] = "Back"
                        prof["provider_configs"]["breeze_gradio"]["base_url"] = base_url
                        prof["provider_configs"]["breeze_gradio"]["voices"][0].update(
                            enabled=True, voice="registered:us_female__Emma", name="Warm — Emma"
                        )
                        cfg.replace_audio(audio, expected_revision=rev)

                        tab = None
                        parent = tts_tab.QWidget()
                        parent.generate_button = QPushButton("Generate")
                        parent.tab_widget = types.SimpleNamespace(currentWidget=lambda: tab)
                        tab = tts_tab.TTSTab(parent=parent, note_ids=[note1.id, note2.id])

                        # 1. Real QThread probe finishes against local HTTP server.
                        spin_until(lambda: (tab._studio_entry(base_url) or {}).get("state") == "ready")
                        self.assertIn("Ready · 1 voices", tab.status_label.text())

                        # 2. Real QThread Preview + F17 Save As new Profile clears pending cleanly.
                        server_state["delay"] = 0.2
                        tab._preview(0)
                        self.assertIsNotNone(tab._preview_pending)
                        tab.profile_combo.setEditText("RenamedProfile")
                        self.assertTrue(tab.save_profile())
                        self.assertIsNone(tab._preview_pending)
                        self.assertTrue(tab.voice_blocks[0]["button"].isEnabled())
                        spin_until(lambda: not tts_tab._WORKERS)
                        play_mock.assert_not_called()

                        # 3. Real QThread Preview plays real synthesized MP3 bytes.
                        server_state["delay"] = 0.0
                        tab._preview(0)
                        spin_until(lambda: play_mock.call_count == 1)
                        self.assertEqual(play_mock.call_args.args[0], mp3)

                        # 4. Real QThread batch commit -> media write + update_note + Undo + provenance.
                        tab.on_generate_tts()
                        spin_until(lambda: not tab._running)
                        self.assertEqual(tab._results, {"success": 2})
                        self.assertRegex(col.get_note(note1.id)["Back"], r"\[sound:.*\.mp3\]")
                        self.assertRegex(col.get_note(note2.id)["Back"], r"\[sound:.*\.mp3\]")
                        col.undo()
                        self.assertEqual(col.get_note(note1.id)["Back"], "")
                        self.assertEqual(col.get_note(note2.id)["Back"], "")

                        # 5. Same-instance col.close(downgrade=False) + col.reopen() during real QThread batch -> 0 writes!
                        server_state["delay"] = 0.25
                        tab.on_generate_tts()
                        col.close(downgrade=False)
                        col.reopen()
                        spin_until(lambda: not tab._running and not tts_tab._WORKERS)
                        self.assertEqual(col.get_note(note1.id)["Back"], "")
                        self.assertEqual(col.get_note(note2.id)["Back"], "")
                        self.assertEqual(sum(tab._results.values()), 2)
                        self.assertEqual(tab._results, {"cancelled": 2})

                        # 6. F16: Stop server -> real QThread Preview hits connection error -> Retry visible -> restart -> Retry recovers!
                        srv.shutdown()
                        srv.server_close()
                        tab._preview(0)
                        spin_until(lambda: not tab.retry_button.isHidden() and not tts_tab._WORKERS)
                        self.assertTrue(tab.retry_button.isEnabled())
                        self.assertFalse(parent.generate_button.isEnabled())

                        srv2 = Server(("127.0.0.1", srv.server_address[1]), Handler)
                        __import__("threading").Thread(target=srv2.serve_forever, daemon=True).start()
                        try:
                            tab.retry_button.clicked.emit()
                            spin_until(lambda: (tab._studio_entry(base_url) or {}).get("state") == "ready")
                            self.assertTrue(tab.retry_button.isHidden())
                            self.assertTrue(parent.generate_button.isEnabled())
                        finally:
                            srv2.shutdown()
                            srv2.server_close()
                        tab.close()
                        app.processEvents()
                finally:
                    try:
                        col.close()
                    except Exception:
                        pass
        finally:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
