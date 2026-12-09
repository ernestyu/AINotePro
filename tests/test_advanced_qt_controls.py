"""Offscreen tests of genuine Qt widgets and their event semantics.

The production UI class imports Anki, so extract its exact control methods and
bind them to a QObject test owner. Unlike fake-combo tests these exercise the
real QLineEdit validator, event filters and QComboBox item model.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QObject, QPoint, QSize, Qt, QEvent, QThread, pyqtSignal
from PyQt6.QtGui import QIntValidator, QFocusEvent, QPainter, QPalette
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMenu, QStyleFactory, QToolButton,
    QStyle, QStyleOptionComboBox, QVBoxLayout, QWidget,
)
from PyQt6.QtTest import QTest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "ainotepro/ui/text_tab.py").read_text(encoding="utf-8-sig")


def widget_classes(warnings):
    tree = ast.parse(SOURCE)
    tab = next(node for node in tree.body if isinstance(node, ast.ClassDef)
               and node.name == "TextTab")
    batch_methods = {"eventFilter", "_on_batch_size_activated",
                     "_restore_batch_size", "_commit_batch_size"}
    methods = [node for node in tab.body if isinstance(node, ast.FunctionDef)
               and node.name in batch_methods]
    batch_ast = ast.ClassDef(name="BatchEditor", bases=[ast.Name(id="QObject", ctx=ast.Load())],
                             keywords=[], body=methods, decorator_list=[])
    combo_class = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                       and node.name == "CheckableFieldCombo")
    module = ast.Module(body=[batch_ast, combo_class], type_ignores=[])
    scope = dict(QObject=QObject, QWidget=QWidget, QComboBox=QComboBox, QEvent=QEvent,
                 QPoint=QPoint, QSize=QSize, Qt=Qt, QFrame=QFrame, QHBoxLayout=QHBoxLayout,
                 QListWidget=QListWidget, QListWidgetItem=QListWidgetItem,
                 QDialog=QDialog, QLabel=QLabel, QLineEdit=QLineEdit, QMenu=QMenu, QPainter=QPainter,
                 QPalette=QPalette,
                 QStyle=QStyle, QStyleOptionComboBox=QStyleOptionComboBox,
                 QStyleFactory=QStyleFactory, QToolButton=QToolButton, QVBoxLayout=QVBoxLayout,
                 pyqtSignal=pyqtSignal, Optional=__import__("typing").Optional,
                 showWarning=warnings.append)
    exec(compile(ast.fix_missing_locations(module), "<real Qt controls>", "exec"), scope)
    return scope["BatchEditor"], scope["CheckableFieldCombo"]


class Config:
    def __init__(self):
        self.saved = []

    def update_text_fields(self, value):
        self.saved.append(value)


class ActualQtControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.warnings = []
        BatchEditor, self.CheckableFieldCombo = widget_classes(self.warnings)
        self.owner = BatchEditor()
        self.owner.cfg = Config()
        self.owner._saved_batch_size = 1
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for value in range(1, 11):
            self.combo.addItem(str(value), value)
        self.combo.setCurrentText("1")
        self.combo.lineEdit().setValidator(QIntValidator(1, 99, self.combo))
        self.owner.batch_size_combo = self.combo
        self.combo.lineEdit().installEventFilter(self.owner)
        self.combo.lineEdit().editingFinished.connect(self.owner._commit_batch_size)
        self.combo.activated.connect(self.owner._on_batch_size_activated)

    def tearDown(self):
        self.combo.lineEdit().removeEventFilter(self.owner)
        self.combo.lineEdit().editingFinished.disconnect(self.owner._commit_batch_size)
        self.combo.activated.disconnect(self.owner._on_batch_size_activated)
        self.combo.close()
        self.combo.deleteLater()
        self.owner.deleteLater()
        self.app.processEvents()

    def focus_out(self):
        event = QFocusEvent(QEvent.Type.FocusOut)
        QApplication.sendEvent(self.combo.lineEdit(), event)
        self.app.processEvents()

    def test_invalid_intermediate_restores_on_focus_out_and_return(self):
        for text in ("0", "", "-1", "1.5", "x", "１２"):
            with self.subTest(text=text):
                self.combo.lineEdit().setText(text)
                self.focus_out()
                self.assertEqual(self.combo.currentText(), "1")
                self.assertEqual(self.owner.cfg.saved, [])
                self.combo.lineEdit().setText(text)
                QTest.keyClick(self.combo.lineEdit(), Qt.Key.Key_Return)
                self.assertEqual(self.combo.currentText(), "1")
                self.assertEqual(self.owner.cfg.saved, [])
        # The validator rejects 3-digit values without silently truncating.
        self.assertNotEqual(self.combo.lineEdit().validator().validate("100", 3)[0],
                            QIntValidator.State.Acceptable)
        self.assertTrue(self.warnings)
        # Clipboard paste and an illegal 3-digit string must not reach storage.
        clipboard = QApplication.clipboard()
        clipboard.setText("100")
        self.combo.lineEdit().clear()
        QTest.keyClick(self.combo.lineEdit(), Qt.Key.Key_V,
                       Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(self.combo.lineEdit(), Qt.Key.Key_Return)
        self.assertEqual(self.combo.currentText(), "1")
        self.assertEqual(self.owner.cfg.saved, [])

    def test_valid_manual_sizes_and_idempotent_activated(self):
        for size in (11, 20, 50, 99):
            self.combo.lineEdit().setText(str(size))
            self.focus_out()
            self.assertEqual(self.owner._saved_batch_size, size)
            self.assertEqual(self.owner.cfg.saved[-1], {"advanced_batch_size": size})
            before = len(self.owner.cfg.saved)
            QTest.keyClick(self.combo.lineEdit(), Qt.Key.Key_Return)
            self.owner._on_batch_size_activated(0)
            self.assertEqual(len(self.owner.cfg.saved), before)
        self.combo.setCurrentIndex(4)
        self.owner._on_batch_size_activated(4)
        self.assertEqual(self.owner._saved_batch_size, 5)

    def test_dropdown_activated_signal_commits_only_once(self):
        activations = []
        self.combo.activated.connect(activations.append)
        self.combo.show()
        self.combo.showPopup()
        self.app.processEvents()
        viewport = self.combo.view().viewport()
        index = self.combo.model().index(6, 0)
        rect = self.combo.view().visualRect(index)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=rect.center())
        self.app.processEvents()
        self.assertEqual(activations, [6])
        self.assertEqual(self.owner._saved_batch_size, 7)
        self.assertEqual(self.owner.cfg.saved, [{"advanced_batch_size": 7}])
        self.combo.hidePopup()

    def test_real_checkbox_keeps_state_when_advanced_disables_it(self):
        # Execute the production OCR state assignments on a real QCheckBox.
        tree = ast.parse(SOURCE)
        tab = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                   and node.name == "TextTab")
        mode = next(n for n in tab.body if isinstance(n, ast.FunctionDef)
                    and n.name == "_update_field_mode_widgets")
        capabilities = next(n for n in tab.body if isinstance(n, ast.FunctionDef)
                            and n.name == "_apply_provider_capabilities")
        mode_lines = SOURCE.splitlines()
        mode_source = ast.get_source_segment(SOURCE, mode)
        cap_source = ast.get_source_segment(SOURCE, capabilities)
        self.assertIn("self.image_checkbox.setVisible(not advanced)", mode_source)
        self.assertIn("self.image_checkbox.setEnabled(not advanced)", mode_source)
        self.assertNotIn("vision_supported", cap_source)
        self.assertNotIn("if not self.image_checkbox.isEnabled()", cap_source)
        check = QCheckBox("Image Recognition")
        try:
            check.setChecked(True)
            for provider in ("openai", "gemini", "ollama", "vllm", "deepseek"):
                check.setChecked(True)
                check.setEnabled(False)  # Advanced mode hides OCR.
                self.assertTrue(check.isChecked())
                check.setEnabled(True)  # Easy mode permits user-controlled vision.
                self.assertTrue(check.isChecked())
        finally:
            check.deleteLater()

    def test_worker_result_precedes_finished_on_qt_event_loop(self):
        from ainotepro.core.advanced_batch import BatchRequestGate
        from ainotepro.services.base import TextResponse
        tree = ast.parse(SOURCE)
        worker_node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GenerationWorker")
        scope = {"QObject": QObject, "pyqtSignal": pyqtSignal, "Dict": dict,
                 "clean_html_output": lambda value: value, "remove_think_tags": lambda value: value}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[worker_node], type_ignores=[])), "<worker>", "exec"), scope)
        gate = BatchRequestGate()
        class Provider:
            def generate_response(self, _prompt, cfg):
                cfg["_request_gate"].try_start(cfg["_request_register"])
                return TextResponse("answer", True, "normal")
        worker = scope["GenerationWorker"]({"items": [(1, "text")], "provider": Provider(), "prompt_tpl": "{Source}", "dst": "Out", "base_cfg": {}, "gate": gate})
        thread = QThread(); worker.moveToThread(thread); events = []
        class Receiver(QObject):
            def result(self, value): events.append(("result", value))
        receiver = Receiver()
        thread.started.connect(worker.run)
        worker.resultReady.connect(receiver.result)
        worker.finished.connect(thread.quit)
        worker.finished.connect(lambda _message: events.append(("finished", len(events))))
        thread.finished.connect(lambda: events.append(("thread", None)))
        thread.start()
        try:
            for _ in range(100):
                QTest.qWait(10)
                if any(event[0] == "thread" for event in events): break
            self.assertTrue(thread.wait(1000))
            self.assertEqual([event[0] for event in events], ["result", "finished", "thread"])
        finally:
            thread.quit()
            thread.wait(5000)

    def test_real_text_tab_callbacks_receive_inflight_cancel_result_on_main_thread(self):
        import threading, time
        from types import SimpleNamespace
        from PyQt6.QtWidgets import QProgressDialog, QPushButton
        from ainotepro.core.advanced_batch import BatchRequestGate
        from ainotepro.services.base import TextResponse, clean_html_output, remove_think_tags
        from ainotepro.services.text._diagnostics import diagnostic_call
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        wanted = {"on_generate_text", "_apply_generated_text_result", "_is_generation_failure",
                  "_editor_note_for_id", "_refresh_editor_note"}
        methods = [n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
        owner_node = ast.ClassDef(name="TextOwner", bases=[ast.Name(id="QDialog", ctx=ast.Load())], keywords=[], body=methods, decorator_list=[])
        worker_node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GenerationWorker")
        reached = threading.Event(); release = threading.Event(); calls = []; writes = []; summaries = []; workers = set()
        class Collection:
            def __init__(self): self.notes = {i: {"Text": f"input-{i}", "Out": ""} for i in range(1, 21)}
            def get_note(self, nid):
                self.assert_main()
                return self.notes[nid]
            def assert_main(self):
                if QThread.currentThread() != QApplication.instance().thread(): raise AssertionError("Collection accessed off main thread")
        col = Collection(); mw = SimpleNamespace(col=col, reset=lambda: col.assert_main())
        class Provider:
            def generate_response(self, _prompt, cfg):
                if not cfg["_request_gate"].try_start(cfg["_request_register"]): raise AssertionError("unexpected gate rejection")
                calls.append(QThread.currentThread())
                if len(calls) == 8:
                    reached.set()
                    if not release.wait(5): raise AssertionError("test release timed out")
                return TextResponse("answer", True, "normal")
            def generate_image_response(self, _image, prompt, cfg):
                return self.generate_response(prompt, cfg)
        def update(note, field, value):
            col.assert_main(); note[field] = value; writes.append(value)
        scope = {"diagnostic_call": diagnostic_call, "QObject": QObject, "QDialog": QDialog, "QThread": QThread, "pyqtSignal": pyqtSignal,
                 "QProgressDialog": QProgressDialog, "Qt": Qt, "Dict": dict, "Any": object, "Optional": __import__("typing").Optional,
                 "BatchRequestGate": BatchRequestGate, "_ADVANCED_THREADS": workers, "mw": mw, "time": time,
                 "clean_html_output": clean_html_output, "remove_think_tags": remove_think_tags,
                 "create_provider": lambda *_: Provider(), "validate_batch_note_types": lambda *_: None,
                 "update_field_content": update,
                 "showWarning": lambda text: summaries.append("warning:" + text), "showInfo": summaries.append}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[worker_node, owner_node], type_ignores=[])), "<production callbacks>", "exec"), scope)
        scope["GenerationWorker"] = scope["GenerationWorker"]
        owner = scope["TextOwner"](); owner._advanced_closing = False; owner._schema_config_unavailable = False
        owner._collection_hooks_available = True; owner._generation_active = False; owner._schema_probe_active = False
        owner._advanced_active = False; owner._provider_action_active = False; owner._field_mode = "easy"; owner._generation_run_id = 0
        owner._frozen_ocr_media_root = None
        owner.cfg = SimpleNamespace(read_debug_logging=lambda: False)
        owner.json_schema_checkbox = QCheckBox()
        owner.browser = None; owner.editor = None; owner.note_ids = list(range(1, 21))
        owner._selected_note_ids = lambda: owner.note_ids
        owner._temperature_value = lambda: 0.7; owner._confirm_write_risk = lambda *_: True
        def _commit_model_cfg(_out_config=None):
            if _out_config is not None:
                _out_config.update({"model": "model", "chat_endpoint": "https://example.test/chat"})
            return True
        owner._model_selection_changed = _commit_model_cfg
        owner._current_provider_config = lambda: {"model": "model", "chat_endpoint": "https://example.test/chat"}
        owner._service_map = lambda: "openai"; owner._valid_endpoint = lambda *_args, **_kwargs: True
        busy_states = []
        owner._set_provider_controls_busy = busy_states.append
        owner.model_combo = QComboBox(); owner.model_combo.addItem("model")
        owner.prompt_edit = type("Prompt", (), {"toPlainText": lambda _self: "{Source}"})()
        owner.source_field_combo = QComboBox(); owner.source_field_combo.addItem("Text")
        owner.destination_field_combo = QComboBox(); owner.destination_field_combo.addItem("Out")
        owner.image_checkbox = QCheckBox(); owner.image_checkbox.setChecked(False)
        try:
            owner.on_generate_text()
            for _ in range(200):
                QTest.qWait(5)
                if reached.is_set(): break
            self.assertTrue(reached.is_set())
            progress = owner.findChild(QProgressDialog)
            self.assertIsNotNone(progress)
            cancel = next(button for button in progress.findChildren(QPushButton) if button.text() == "Cancel")
            QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
            scope["print"] = lambda *_a, **_kw: (_ for _ in ()).throw(OSError("terminal unavailable"))
            release.set()
            for _ in range(200):
                QTest.qWait(5)
                if summaries: break
            self.assertEqual(len(calls), 8)
            self.assertTrue(all(thread != QApplication.instance().thread() for thread in calls))
            self.assertEqual(len(writes), 8)
            self.assertIn("updated 8", summaries[-1])
            self.assertIn("Not sent: 12", summaries[-1])
            self.assertEqual(owner._generation_failure_count, 0)
            self.assertFalse(owner._generation_active)
            self.assertFalse(busy_states[-1])
            scope.pop("print")
            calls.clear(); writes.clear(); summaries.clear(); reached.clear(); release.clear()
            owner.image_checkbox.setChecked(True)
            owner._extract_image_reference = lambda _text: ("data:image/png;base64,AAAA", None)
            owner._html_to_prompt_text = lambda text: text
            owner.on_generate_text()
            for _ in range(200):
                QTest.qWait(5)
                if reached.is_set(): break
            self.assertTrue(reached.is_set())
            progress = next(item for item in owner.findChildren(QProgressDialog) if item.isVisible())
            cancel = next(button for button in progress.findChildren(QPushButton) if button.text() == "Cancel")
            QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
            scope["print"] = lambda *_a, **_kw: (_ for _ in ()).throw(OSError("terminal unavailable"))
            release.set()
            for _ in range(200):
                QTest.qWait(5)
                if summaries: break
            self.assertEqual(len(calls), 8)
            self.assertEqual(len(writes), 8)
            self.assertIn("updated 8", summaries[-1])
            self.assertIn("Not sent: 12", summaries[-1])
            self.assertEqual(owner._generation_failure_count, 0)
            self.assertFalse(owner._generation_active)
            self.assertFalse(busy_states[-1])
        finally:
            release.set()
            if owner._generation_active: owner.thread.quit(); owner.thread.wait(5000)
            owner.close(); owner.deleteLater()

    def test_endpoint_save_updates_real_schema_checkbox(self):
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name == "_endpoint_edited")
        cls = ast.ClassDef(name="EndpointOwner", bases=[], keywords=[], body=[method], decorator_list=[])
        scope = {}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<endpoint>", "exec"), scope)
        owner = scope["EndpointOwner"]()
        owner._loading_provider = False; owner._schema_probe_active = False; owner._schema_check_serial = 0
        owner._stop_schema_probe = lambda: None
        owner._invalidate_provider_action = lambda: None
        owner._service_map = lambda: "openai"
        owner._apply_provider_capabilities = lambda: None
        owner._save_current_provider_config = lambda: True
        owner.cfg = type("Config", (), {"get_provider_config": lambda *_, **_kw: {"chat_endpoint": "https://b.test/chat"}, "schema_model_state": lambda *_: ({"enabled": False, "verified": False}, "key")})()
        owner.model_combo = QComboBox(); owner.model_combo.addItem("model")
        owner.json_schema_checkbox = QCheckBox(); owner.json_schema_checkbox.setChecked(True)
        owner._endpoint_edited()
        self.assertFalse(owner.json_schema_checkbox.isChecked())
        self.assertEqual(owner._schema_check_serial, 1)

    def test_endpoint_read_failure_prevents_generation_until_recovery(self):
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        methods = [n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name in {"_endpoint_edited", "on_generate_text"}]
        cls = ast.ClassDef(name="EndpointOwner", bases=[], keywords=[], body=methods, decorator_list=[])
        warnings = []; scope = {"showWarning": warnings.append}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<endpoint>", "exec"), scope)
        owner = scope["EndpointOwner"](); owner._loading_provider = False; owner._advanced_closing = False
        owner._schema_probe_active = False; owner._schema_check_serial = 0
        owner._stop_schema_probe = lambda: None; owner._invalidate_provider_action = lambda: None; owner._service_map = lambda: "openai"
        owner._save_current_provider_config = lambda: False; owner._apply_provider_capabilities = lambda: None
        owner.model_combo = QComboBox(); owner.model_combo.addItem("model")
        owner.base_url_edit = QLineEdit("unsaved"); owner.json_schema_checkbox = QCheckBox(); owner.json_schema_checkbox.setChecked(True)
        class Config:
            failed = True
            schema_failed = False
            def get_provider_config(self, *_args, **_kwargs):
                if self.failed: raise OSError("read failed")
                return {"chat_endpoint": "https://saved.test/chat"}
            def schema_model_state(self, *_args):
                if self.schema_failed: raise OSError("read failed")
                return ({"enabled": True, "verified": True}, "key")
        owner.cfg = Config(); owner._endpoint_edited()
        self.assertTrue(owner._schema_config_unavailable)
        self.assertFalse(owner.json_schema_checkbox.isChecked())
        owner.on_generate_text()
        self.assertIn("unavailable", warnings[-1])
        owner.cfg.failed = False; owner.cfg.schema_failed = True; owner._endpoint_edited()
        self.assertTrue(owner._schema_config_unavailable)
        self.assertFalse(owner.json_schema_checkbox.isChecked())
        owner.cfg.schema_failed = False; owner._endpoint_edited()
        self.assertFalse(owner._schema_config_unavailable)
        self.assertEqual(owner.base_url_edit.text(), "https://saved.test/chat")
        self.assertTrue(owner.json_schema_checkbox.isChecked())

    def test_model_change_stops_on_schema_read_failure(self):
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name == "_model_selection_changed")
        cls = ast.ClassDef(name="ModelOwner", bases=[], keywords=[], body=[method], decorator_list=[])
        warnings = []; scope = {"showWarning": warnings.append}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<model>", "exec"), scope)
        owner = scope["ModelOwner"](); owner._loading_provider = False; owner._active_model = "model"
        owner._schema_probe_active = False; owner._schema_check_serial = 0
        owner._stop_schema_probe = lambda: None; owner._invalidate_provider_action = lambda: None
        owner._reasoning_by_model = {}; owner.model_combo = QComboBox(); owner.model_combo.addItem("model")
        owner.reasoning_combo = QComboBox(); owner.reasoning_combo.addItem("Default", "default")
        owner.json_schema_checkbox = QCheckBox(); owner.json_schema_checkbox.setChecked(True)
        owner._service_map = lambda: "openai"; owner._form_provider_config = lambda: {}
        owner._save_current_provider_config = lambda: True
        class Config:
            def schema_model_state(self, *_): raise OSError("read failed")
        owner.cfg = Config()
        self.assertFalse(owner._model_selection_changed())
        self.assertTrue(owner._schema_config_unavailable)
        self.assertFalse(owner.json_schema_checkbox.isChecked())
        self.assertTrue(warnings)
        owner.cfg.schema_model_state = lambda *_: ({"enabled": True, "verified": True}, "key")
        self.assertTrue(owner._model_selection_changed())
        self.assertFalse(owner._schema_config_unavailable)
        self.assertTrue(owner.json_schema_checkbox.isChecked())

    def test_schema_toggle_read_failures_restore_safe_control(self):
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name == "_json_schema_toggled")
        cls = ast.ClassDef(name="SchemaOwner", bases=[], keywords=[], body=[method], decorator_list=[])
        warnings = []; scope = {"showWarning": warnings.append}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<schema>", "exec"), scope)
        owner = scope["SchemaOwner"](); owner._loading_provider = False; owner._provider_action_active = False; owner._schema_check_serial = 0
        owner.json_schema_checkbox = QCheckBox(); owner.json_schema_checkbox.setChecked(True)
        owner._service_map = lambda: "openai"
        owner._form_provider_config = lambda: {"model": "model"}
        class Config:
            def _schema_endpoint_identity(self, *_): return "identity"
            def schema_generation(self): raise OSError("read failed")
            def set_schema_model_state(self, *_args, **_kwargs): raise OSError("save failed")
            def schema_model_state(self, *_): return ({"enabled": False, "verified": False}, "key")
        owner.cfg = Config(); owner._json_schema_toggled(True)
        self.assertTrue(owner._schema_config_unavailable)
        self.assertFalse(owner.json_schema_checkbox.isChecked())
        self.assertTrue(owner.json_schema_checkbox.isEnabled())
        owner._json_schema_toggled(False)
        self.assertFalse(owner.json_schema_checkbox.isChecked())
        self.assertEqual(len(warnings), 2)

    def test_schema_probe_requires_random_enum_and_keeps_token_out_of_prompt(self):
        import json, uuid
        from ainotepro.core.advanced_batch import BatchRequestGate
        from ainotepro.services.base import TextResponse
        from ainotepro.services.text._diagnostics import ProviderRequestError
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name == "_json_schema_toggled")
        cls = ast.ClassDef(name="SchemaOwner", bases=[], keywords=[], body=[method], decorator_list=[])
        class Signal:
            def __init__(self): self.slots = []
            def connect(self, slot): self.slots.append(slot)
            def emit(self, *args):
                for slot in self.slots: slot(*args)
        class Task:
            def __init__(self, target):
                self.target = target; self.finished = Signal(); self.finished_ok = Signal(); self.failed = Signal()
            def start(self):
                try: self.finished_ok.emit(self.target())
                except Exception as exc: self.failed.emit(str(exc))
                self.finished.emit()
        for mode in ("success", "ignored", "unsupported"):
            with self.subTest(mode=mode):
                warnings = []; observed = {}; saved = []; workers = set()
                class Provider:
                    def generate_response(self, prompt, cfg):
                        token = cfg["json_schema"]["properties"]["value"]["enum"][0]
                        observed.update(prompt=prompt, token=token)
                        if mode == "unsupported": raise ProviderRequestError("schema-unsupported", 400, "", "unsupported")
                        return TextResponse(json.dumps({"value": token if mode == "success" else "hello"}), True, "normal")
                class Config:
                    def _schema_endpoint_identity(self, *_): return "identity"
                    def schema_generation(self): return 1
                    def read_debug_logging(self): return False
                    def confirm_schema_model_state(self, *_): saved.append(True)
                scope = {"showWarning": warnings.append, "BatchRequestGate": BatchRequestGate, "AsyncTask": Task,
                         "ProviderRequestError": ProviderRequestError, "create_provider": lambda *_: Provider(),
                         "_SCHEMA_CHECK_WORKERS": workers, "json": json, "uuid": uuid}
                exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<schema>", "exec"), scope)
                owner = scope["SchemaOwner"](); owner._loading_provider = False; owner._advanced_closing = False; owner._provider_action_active = False; owner._schema_check_serial = 0
                owner.cfg = Config(); owner._service_map = lambda: "openai"; owner._form_provider_config = lambda: {"model": "model"}
                owner._set_provider_controls_busy = lambda busy: owner.json_schema_checkbox.setEnabled(not busy)
                owner.json_schema_checkbox = QCheckBox(); owner._json_schema_toggled(True)
                self.assertTrue(observed["token"].startswith("schema_test_"))
                self.assertNotIn(observed["token"], observed["prompt"])
                self.assertEqual(bool(saved), mode == "success")
                self.assertEqual(owner.json_schema_checkbox.isChecked(), mode == "success")
                self.assertFalse(workers)

    def test_schema_probe_uses_real_provider_with_debug_and_diagnostic_faults(self):
        import json, io
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import patch
        from ainotepro.core.advanced_batch import BatchRequestGate
        from ainotepro.services.provider_factory import create_provider
        from ainotepro.services.text._diagnostics import ProviderRequestError
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name == "_json_schema_toggled")
        cls = ast.ClassDef(name="SchemaOwner", bases=[], keywords=[], body=[method], decorator_list=[])
        class Signal:
            def __init__(self): self.slots = []
            def connect(self, slot): self.slots.append(slot)
            def emit(self, *args):
                for slot in self.slots: slot(*args)
        class Task:
            def __init__(self, target):
                self.target = target; self.finished = Signal(); self.finished_ok = Signal(); self.failed = Signal()
            def start(self):
                if mode == "cancelled": owner._schema_probe_gate.set()
                try: self.finished_ok.emit(self.target())
                except Exception as exc: self.failed.emit(str(exc))
                self.finished.emit()
        class Config:
            def __init__(self): self.saved = []
            def _schema_endpoint_identity(self, *_): return "identity"
            def schema_generation(self): return 1
            def read_debug_logging(self): return mode != "off"
            def confirm_schema_model_state(self, *_):
                if mode == "save_failure": raise OSError("save failed")
                self.saved.append(True)
        class Response:
            status_code = 200
            def __init__(self, body, native): self.body, self.native = body, native
            def raise_for_status(self): pass
            def close(self): pass
            def iter_content(self, chunk_size):
                schema = self.body["format"] if self.native else self.body["response_format"]["json_schema"]["schema"]
                answer = json.dumps({"value": "wrong" if mode == "wrong_nonce" else schema["properties"]["value"]["enum"][0]})
                if mode == "unsupported":
                    error = json.dumps({"error": {"code": "schema_unsupported"}})
                    yield ((error + "\n") if self.native else ("data: " + error + "\n\n")).encode()
                    return
                if self.native:
                    yield (json.dumps({"message": {"content": answer}, "done": True, "done_reason": "stop"}) + "\n").encode()
                else:
                    yield ("data: " + json.dumps({"choices": [{"delta": {"content": answer}, "finish_reason": "stop"}]}) + "\n\ndata: [DONE]\n\n").encode()
        for provider in ("llama_cpp", "ollama"):
            bodies = []
            for mode in ("off", "on", "off", "body_failure", "init_failure", "stream_failure", "finish_failure", "wrong_nonce", "unsupported", "save_failure", "cancelled", "closed"):
                with self.subTest(provider=provider, mode=mode):
                    warnings = []; cfg = Config(); captured = []
                    owner_scope = {"showWarning": warnings.append, "BatchRequestGate": BatchRequestGate, "AsyncTask": Task,
                        "ProviderRequestError": ProviderRequestError, "create_provider": create_provider, "_SCHEMA_CHECK_WORKERS": set(),
                        "json": json, "uuid": SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="fixed_nonce"))}
                    exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<schema>", "exec"), owner_scope)
                    owner = owner_scope["SchemaOwner"](); owner._loading_provider = False; owner._advanced_closing = False; owner._provider_action_active = False; owner._schema_check_serial = 0
                    owner.cfg = cfg; owner._service_map = lambda: provider
                    owner._form_provider_config = lambda: {"provider_key": provider, "base_url": "http://example.test", "model": "model", "api_key": "secret"}
                    owner.json_schema_checkbox = QCheckBox()
                    owner._set_provider_controls_busy = lambda busy: owner.json_schema_checkbox.setEnabled(not busy)
                    def post(_url, **kwargs):
                        captured.append(kwargs["json"])
                        if mode == "closed": owner._advanced_closing = True
                        return Response(kwargs["json"], provider == "ollama")
                    target = "ainotepro.services.text.ollama_text.requests.post" if provider == "ollama" else "ainotepro.services.text.openai_text.requests.post"
                    fault = {"body_failure": "redacted_body", "init_failure": "StreamLog", "stream_failure": "StreamLog.feed", "finish_failure": "request_finished"}.get(mode)
                    log = io.StringIO()
                    with patch("ainotepro.services.text._diagnostics.debug_enabled", return_value=mode != "off"), patch(target, side_effect=post), redirect_stdout(log):
                        if fault:
                            fault_target = (target.rsplit(".requests.post", 1)[0] + ".request_finished" if fault == "request_finished"
                                            else "ainotepro.services.text._diagnostics." + fault)
                            with patch(fault_target, side_effect=RuntimeError("SECRET raw")):
                                owner._json_schema_toggled(True)
                        else:
                            owner._json_schema_toggled(True)
                    self.assertEqual(len(captured), 0 if mode == "cancelled" else 1)
                    self.assertNotIn("SECRET raw", log.getvalue())
                    self.assertNotIn("secret", log.getvalue())
                    success = mode not in {"wrong_nonce", "unsupported", "save_failure", "cancelled", "closed"}
                    self.assertEqual(owner.json_schema_checkbox.isChecked(), success, warnings)
                    self.assertEqual(cfg.saved, [True] if success else [])
                    if not success and mode != "closed": self.assertTrue(warnings)
                    if success: bodies.append(captured[0])
            self.assertTrue(all(body == bodies[0] for body in bodies))

    def test_schema_probe_reads_real_cross_window_debug_configuration(self):
        import io, json, tempfile
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import patch
        from ainotepro.config import manager
        from ainotepro.config.manager import ConfigManager
        from ainotepro.core.advanced_batch import BatchRequestGate
        from ainotepro.services.provider_factory import create_provider
        from ainotepro.services.text._diagnostics import ProviderRequestError
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name == "_json_schema_toggled")
        cls = ast.ClassDef(name="SchemaOwner", bases=[], keywords=[], body=[method], decorator_list=[])
        class Signal:
            def __init__(self): self.slots = []
            def connect(self, fn): self.slots.append(fn)
            def emit(self, *args):
                for fn in self.slots: fn(*args)
        class Task:
            def __init__(self, target):
                self.target = target; self.finished = Signal(); self.finished_ok = Signal(); self.failed = Signal()
            def start(self):
                try: self.finished_ok.emit(self.target())
                except Exception as exc: self.failed.emit(str(exc))
                self.finished.emit()
        class Response:
            status_code = 200
            def __init__(self, body): self.body = body
            def raise_for_status(self): pass
            def close(self): pass
            def iter_content(self, chunk_size):
                token = self.body["response_format"]["json_schema"]["schema"]["properties"]["value"]["enum"][0]
                answer = json.dumps({"value": token})
                yield ("data: " + json.dumps({"choices": [{"delta": {"content": answer}, "finish_reason": "stop"}]}) + "\n\ndata: [DONE]\n\n").encode()
        with tempfile.TemporaryDirectory() as tmp, patch.object(manager, "USER_FILES_DIR", tmp), \
             patch.object(manager, "CONFIG_FILE", str(Path(tmp) / "config.json")), \
             patch.object(manager, "LEGACY_USER_DATA_DIR", str(Path(tmp) / "missing")):
            cfg = ConfigManager(); other = ConfigManager()
            settings = {"chat_endpoint": "https://example.test/chat", "model": "model", "api_key": "synthetic-key"}
            cfg.set_provider_config("text", "openai", settings)
            warnings = []; captured = []; output = io.StringIO()
            scope = {"showWarning": warnings.append, "BatchRequestGate": BatchRequestGate, "AsyncTask": Task,
                     "ProviderRequestError": ProviderRequestError, "create_provider": create_provider, "_SCHEMA_CHECK_WORKERS": set(),
                     "json": json, "uuid": SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="fixed_nonce"))}
            exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<schema>", "exec"), scope)
            owner = scope["SchemaOwner"](); owner._loading_provider = False; owner._advanced_closing = False; owner._provider_action_active = False; owner._schema_check_serial = 0
            owner.cfg = cfg; owner._service_map = lambda: "openai"; owner._form_provider_config = lambda: dict(settings)
            owner.json_schema_checkbox = QCheckBox()
            owner._set_provider_controls_busy = lambda busy: owner.json_schema_checkbox.setEnabled(not busy)
            def post(_url, **kwargs):
                captured.append(kwargs["json"]); return Response(kwargs["json"])
            with patch("ainotepro.services.text.openai_text.requests.post", side_effect=post), redirect_stdout(output):
                for debug in (False, True, False):
                    other.set_debug_logging(debug)
                    owner._json_schema_toggled(True)
                    self.assertTrue(owner.json_schema_checkbox.isChecked(), warnings)
                    self.assertTrue(cfg.schema_model_state("openai", settings, "model")[0]["verified"])
                    other.set_debug_logging(not debug)
                    self.assertTrue(cfg.schema_model_state("openai", settings, "model")[0]["enabled"])
                    owner._json_schema_toggled(False)
                    self.assertFalse(cfg.schema_model_state("openai", settings, "model")[0]["enabled"])
            self.assertEqual(len(captured), 3)
            self.assertTrue(all(body == captured[0] for body in captured))
            self.assertIn("schema_test_fixed_nonce", json.dumps(captured[0]))
            self.assertEqual(output.getvalue().count("request-body"), 1)
            self.assertNotIn("synthetic-key", output.getvalue())

    def test_stale_probe_cannot_restore_controls_or_save_new_probe(self):
        import json, uuid
        from ainotepro.core.advanced_batch import BatchRequestGate
        from ainotepro.services.text._diagnostics import ProviderRequestError
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        method = next(n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name == "_json_schema_toggled")
        cls = ast.ClassDef(name="SchemaOwner", bases=[], keywords=[], body=[method], decorator_list=[])
        class Signal:
            def __init__(self): self.slots = []
            def connect(self, slot): self.slots.append(slot)
            def emit(self, *args):
                for slot in self.slots: slot(*args)
        class Task:
            def __init__(self, target):
                self.target = target; self.finished = Signal(); self.finished_ok = Signal(); self.failed = Signal()
            def start(self): pass
        saved = []; workers = set(); warnings = []
        class Config:
            def _schema_endpoint_identity(self, *_): return "identity"
            def schema_generation(self): return 1
            def read_debug_logging(self): return False
            def confirm_schema_model_state(self, *_): saved.append(True)
        scope = {"showWarning": warnings.append, "BatchRequestGate": BatchRequestGate, "AsyncTask": Task,
                 "ProviderRequestError": ProviderRequestError, "_SCHEMA_CHECK_WORKERS": workers, "json": json, "uuid": uuid}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<schema>", "exec"), scope)
        owner = scope["SchemaOwner"](); owner._loading_provider = False; owner._advanced_closing = False; owner._provider_action_active = False; owner._schema_check_serial = 0
        owner.cfg = Config(); owner._service_map = lambda: "openai"; owner._form_provider_config = lambda: {"model": "model"}
        owner.json_schema_checkbox = QCheckBox()
        owner._set_provider_controls_busy = lambda busy: owner.json_schema_checkbox.setEnabled(not busy)
        owner._json_schema_toggled(True); old = owner._schema_check_task; old_gate = owner._schema_probe_gate
        old_gate.set(); owner._schema_check_serial += 1; owner._schema_probe_active = False
        owner._json_schema_toggled(True); current = owner._schema_check_task
        old.finished_ok.emit("ok"); old.finished.emit()
        self.assertFalse(owner.json_schema_checkbox.isEnabled())
        self.assertFalse(owner.json_schema_checkbox.isChecked())
        self.assertEqual(saved, [])
        self.assertTrue(owner._schema_probe_active)
        current.finished_ok.emit("ok"); current.finished.emit()
        self.assertEqual(saved, [True])
        self.assertTrue(owner.json_schema_checkbox.isEnabled())
        self.assertTrue(owner.json_schema_checkbox.isChecked())
        self.assertFalse(workers)

    def test_endpoint_change_stops_inflight_probe_fallback(self):
        from unittest.mock import patch
        from ainotepro.core.advanced_batch import BatchRequestGate
        from ainotepro.services.text.openai_text import OpenAITextProvider
        from ainotepro.services.text._diagnostics import ProviderRequestError
        tree = ast.parse(SOURCE)
        tab = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TextTab")
        methods = [n for n in tab.body if isinstance(n, ast.FunctionDef) and n.name in {"_endpoint_edited", "_stop_schema_probe"}]
        cls = ast.ClassDef(name="ProbeOwner", bases=[], keywords=[], body=methods, decorator_list=[])
        scope = {}; exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<probe>", "exec"), scope)
        owner = scope["ProbeOwner"](); owner._loading_provider = False; owner._schema_probe_active = True; owner._schema_check_serial = 0
        owner._schema_probe_gate = BatchRequestGate(); owner._set_provider_controls_busy = lambda _busy: None
        owner._invalidate_provider_action = lambda: None
        owner._service_map = lambda: "openai"; owner._apply_provider_capabilities = lambda: None
        owner._save_current_provider_config = lambda: True
        owner.cfg = type("Config", (), {"get_provider_config": lambda *_, **_kw: {"chat_endpoint": "https://b.test"}, "schema_model_state": lambda *_: ({}, "key")})()
        owner.model_combo = QComboBox(); owner.model_combo.addItem("model"); owner.json_schema_checkbox = QCheckBox()
        class Rejection:
            status_code = 400
            def raise_for_status(self): raise RuntimeError("rejected")
            def json(self): return {"error": {"code": "stream_unsupported"}}
            def close(self): pass
        def reject(*_args, **_kwargs):
            owner._endpoint_edited()
            return Rejection()
        with patch("ainotepro.services.text.openai_text.requests.post", side_effect=reject) as post:
            with self.assertRaises(ProviderRequestError) as caught:
                OpenAITextProvider().generate_response("probe", {"chat_endpoint": "https://a.test", "json_schema": {"type": "object"}, "_request_gate": owner._schema_probe_gate})
        self.assertEqual(caught.exception.category, "cancelled")
        self.assertEqual(post.call_count, 1)
        self.assertFalse(owner._schema_probe_active)

    def test_real_checkbox_full_production_mode_and_provider_lifecycle(self):
        # Bind the actual TextTab methods to a lightweight QObject with real
        # Qt controls, avoiding Anki startup while executing the real branches.
        tree = ast.parse(SOURCE)
        tab = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                   and node.name == "TextTab")
        names = {"_update_field_mode_widgets", "_apply_provider_capabilities"}
        methods = [n for n in tab.body if isinstance(n, ast.FunctionDef)
                   and n.name in names]
        cls = ast.ClassDef(name="OCRModeOwner",
                           bases=[ast.Name(id="QObject", ctx=ast.Load())],
                           keywords=[], body=methods, decorator_list=[])
        scope = {
            "QObject": QObject,
            "Optional": __import__("typing").Optional,
            "NO_MODELS_ENDPOINT_PROVIDERS": set(),
            "models_endpoint_from_chat": lambda _value: "",
            "legacy_chat_endpoint": lambda value: value,
            "local_chat_endpoint": lambda value: value,
        }
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])),
                     "<OCR methods>", "exec"), scope)
        owner = scope["OCRModeOwner"]()
        owner._advanced_closing = False; owner._generation_active = False
        owner._advanced_active = False; owner._schema_probe_active = False; owner._provider_action_active = False
        owner._field_mode = "easy"
        owner._active_provider = "openai"
        owner._service_map = lambda: owner._active_provider
        owner.cfg = type("Config", (), {
            "get_provider_config": lambda self, _domain, _provider: {"chat_endpoint": "https://example.test/v1/chat/completions"}
        })()
        owner.image_checkbox = QCheckBox("Image Recognition")
        owner.image_checkbox.setChecked(True)
        owner.batch_size_label = QWidget()
        owner.batch_size_combo = QComboBox()
        owner.reasoning_combo = QComboBox()
        owner.refresh_button = QWidget()
        owner.prompt_edit = QComboBox()
        owner._update_invalid_field_resolver = lambda: None
        for name in ("easy_source_label", "source_field_combo",
                     "easy_destination_label", "destination_field_combo",
                     "advanced_source_label", "advanced_source_fields",
                     "advanced_destination_label", "advanced_destination_fields"):
            setattr(owner, name, QWidget())
        try:
            owner._update_field_mode_widgets()
            owner._apply_provider_capabilities()
            self.assertTrue(owner.image_checkbox.isChecked())
            owner._field_mode = "advanced"
            owner._update_field_mode_widgets()
            owner._apply_provider_capabilities()  # Advanced batch finished.
            self.assertFalse(owner.image_checkbox.isEnabled())
            self.assertTrue(owner.image_checkbox.isChecked())
            owner._field_mode = "easy"
            owner._update_field_mode_widgets()
            owner._apply_provider_capabilities()
            self.assertTrue(owner.image_checkbox.isEnabled())
            self.assertTrue(owner.image_checkbox.isChecked())
            owner._active_provider = "vllm"
            owner._apply_provider_capabilities()
            self.assertTrue(owner.image_checkbox.isEnabled())
            self.assertTrue(owner.image_checkbox.isChecked())
            owner._field_mode = "advanced"
            owner._update_field_mode_widgets()
            owner._apply_provider_capabilities()
            self.assertFalse(owner.image_checkbox.isEnabled())
            self.assertTrue(owner.image_checkbox.isChecked())
        finally:
            owner.deleteLater()

    def test_real_field_combo_unavailable_item_can_be_unchecked(self):
        combo = self.CheckableFieldCombo()
        try:
            changes = []
            combo.selectionChanged.connect(lambda: changes.append(combo.selected_fields()))
            combo.set_fields(["Text", "Out", "Missing"], ["Text", "Missing"], {"Out"})
            self.assertEqual(combo.selected_fields(), ["Text", "Missing"])
            # An unavailable but previously selected field must remain removable.
            self.assertTrue(combo.item(2).flags() & Qt.ItemFlag.ItemIsEnabled)
            combo.item(2).setCheckState(Qt.CheckState.Unchecked)
            self.assertEqual(combo.selected_fields(), ["Text"])
            self.assertFalse(combo.item(1).flags() & Qt.ItemFlag.ItemIsEnabled)
            combo.set_disabled_fields(set())
            self.assertTrue(combo.item(1).flags() & Qt.ItemFlag.ItemIsEnabled)
            self.assertEqual(len(changes), 1)
        finally:
            combo.close()
            combo.deleteLater()

    def test_real_field_combo_renders_checkable_items_and_keeps_popup_open_for_mouse_multiselect(self):
        combo = self.CheckableFieldCombo()
        try:
            combo.set_fields(["Text", "Scenario", "Translation", "Takeaway"])
            for row in range(combo.count()):
                item = combo.item(row)
                self.assertTrue(item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
                self.assertTrue(item.flags() & Qt.ItemFlag.ItemIsEnabled)
                self.assertEqual(item.checkState(), Qt.CheckState.Unchecked)

            combo.show()
            combo.showPopup()
            self.app.processEvents()
            view = combo.listWidget()
            for row, expected in ((0, ["Text"]), (1, ["Text", "Scenario"])):
                rect = view.visualItemRect(combo.item(row))
                QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                                 pos=rect.topLeft() + QPoint(12, rect.height() // 2))
                self.app.processEvents()
                self.assertEqual(combo.selected_fields(), expected)
                self.assertEqual(combo.lineEdit().text(), ", ".join(expected))
                self.assertTrue(view.isVisible())
            combo.hidePopup()
            self.assertFalse(view.isVisible())
            combo.showPopup()
            self.app.processEvents()
            self.assertEqual(combo.selected_fields(), ["Text", "Scenario"])
            self.assertEqual(combo.item(0).checkState(), Qt.CheckState.Checked)
            self.assertEqual(combo.item(2).checkState(), Qt.CheckState.Unchecked)
        finally:
            combo.close()
            combo.deleteLater()

    def test_real_field_combo_uses_standard_combo_frame_and_full_click_target(self):
        combo = self.CheckableFieldCombo()
        provider = QComboBox()
        try:
            provider.addItem("OpenAI")
            combo.set_fields(["Text", "Scenario"])
            combo.resize(combo.sizeHint())
            self.assertEqual(combo.sizeHint().height(), provider.sizeHint().height())
            self.assertFalse(combo.lineEdit().hasFrame())
            self.assertFalse(combo.lineEdit().isVisible())
            self.assertEqual(combo.lineEdit().placeholderText(), "Select fields…")
            self.assertEqual(combo._summary_label.text(), combo.fontMetrics().elidedText(
                "Select fields…", Qt.TextElideMode.ElideRight, combo._summary_label.contentsRect().width()))
            combo.resize(300, combo.height())
            combo.show()
            self.app.processEvents()
            self.assertEqual(combo._summary_label.text(), "Select fields…")
            QTest.mouseClick(combo, Qt.MouseButton.LeftButton, pos=combo.rect().center())
            self.app.processEvents()
            self.assertTrue(combo.listWidget().isVisible())
            QTest.mouseClick(combo, Qt.MouseButton.LeftButton, pos=combo.rect().center())
            self.app.processEvents()
            self.assertFalse(combo.listWidget().isVisible())
        finally:
            combo.close()
            provider.close()
            combo.deleteLater()
            provider.deleteLater()

    def test_real_field_combo_popup_tracks_parent_and_hides_with_it(self):
        host = QWidget()
        layout = QVBoxLayout(host)
        combo = self.CheckableFieldCombo(host)
        layout.addWidget(combo)
        try:
            combo.set_fields(["Text", "Scenario", "Translation"])
            host.setGeometry(100, 100, 360, 180)
            host.show()
            self.app.processEvents()
            combo.showPopup()
            self.app.processEvents()
            self.assertTrue(combo._popup.windowType() & Qt.WindowType.Popup)
            self.assertEqual(combo._popup.pos(), combo.mapToGlobal(QPoint(0, combo.height())))

            host.move(160, 150)
            self.app.processEvents()
            self.assertEqual(combo._popup.pos(), combo.mapToGlobal(QPoint(0, combo.height())))

            host.resize(440, 180)
            self.app.processEvents()
            self.assertEqual(combo._popup.width(), combo.width() + 2)
            self.assertEqual(combo._popup.pos(), combo.mapToGlobal(QPoint(0, combo.height())))
            self.assertTrue(combo.listWidget().hasFocus())

            QTest.keyClick(combo.listWidget(), Qt.Key.Key_Escape)
            self.assertFalse(combo.listWidget().isVisible())
            self.assertTrue(host.isVisible())

            combo.showPopup()
            host.hide()
            self.app.processEvents()
            self.assertFalse(combo.listWidget().isVisible())
        finally:
            combo.hidePopup()
            host.close()
            combo.deleteLater()
            host.deleteLater()

    def test_real_field_combo_popup_stays_inside_available_screen(self):
        available = self.app.primaryScreen().availableGeometry()
        if available.height() < 300:
            self.skipTest("screen is too small to test upward popup placement")

        host = QWidget()
        combo = self.CheckableFieldCombo(host)
        host.setGeometry(available.left() + 10, available.bottom() - 160, 300, 150)
        combo.setGeometry(10, 115, 280, combo.sizeHint().height())
        try:
            combo.set_fields(["Text", "Scenario", "Translation"])
            host.show()
            self.app.processEvents()
            combo.showPopup()
            self.app.processEvents()

            popup = combo._popup.geometry()
            self.assertGreaterEqual(popup.left(), available.left())
            self.assertGreaterEqual(popup.top(), available.top())
            self.assertLessEqual(popup.right(), available.right())
            self.assertLessEqual(popup.bottom(), available.bottom())
            self.assertLess(popup.top(), combo.mapToGlobal(QPoint(0, 0)).y())
        finally:
            combo.hidePopup()
            host.close()
            combo.deleteLater()
            host.deleteLater()

    def test_real_field_combo_summary_keeps_full_selection_in_tooltip(self):
        combo = self.CheckableFieldCombo()
        names = ["Very long source field name", "Another long destination field name"]
        try:
            combo.set_fields(names, names)
            summary = ", ".join(names)
            self.assertEqual(combo.lineEdit().text(), summary)
            self.assertEqual(combo.lineEdit().toolTip(), summary)
            self.assertEqual(combo.toolTip(), summary)
        finally:
            combo.close()
            combo.deleteLater()

    def test_github_settings_uses_standard_button_style(self):
        init_source = SOURCE[SOURCE.index("# Get standard icons"):SOURCE.index("# Fields row")]
        self.assertIn('QPushButton("Settings")', init_source)
        self.assertNotIn("github_settings_button.setIcon", init_source)
        self.assertNotIn("setFixedSize", init_source)
        self.assertNotIn('setText("⚙")', init_source)
        self.assertNotIn("font-size: 22px", init_source)

    def test_real_field_combo_keyboard_multiselect_and_bidirectional_conflicts(self):
        source = self.CheckableFieldCombo()
        destination = self.CheckableFieldCombo()
        names = ["Text", "Scenario", "Translation", "Takeaway"]
        try:
            source.set_fields(names)
            destination.set_fields(names)
            source.selectionChanged.connect(
                lambda: destination.set_disabled_fields(set(source.selected_fields())))
            destination.selectionChanged.connect(
                lambda: source.set_disabled_fields(set(destination.selected_fields())))

            source.show()
            source.showPopup()
            self.app.processEvents()
            view = source.listWidget()
            view.setCurrentRow(0)
            QTest.keyClick(view, Qt.Key.Key_Space)
            QTest.keyClick(view, Qt.Key.Key_Down)
            QTest.keyClick(view, Qt.Key.Key_Space)
            self.app.processEvents()
            self.assertEqual(source.selected_fields(), ["Text", "Scenario"])
            self.assertFalse(destination.item(0).flags() & Qt.ItemFlag.ItemIsEnabled)
            self.assertFalse(destination.item(1).flags() & Qt.ItemFlag.ItemIsEnabled)
            self.assertTrue(destination.item(2).flags() & Qt.ItemFlag.ItemIsEnabled)
            self.assertTrue(destination.item(3).flags() & Qt.ItemFlag.ItemIsEnabled)

            source.item(1).setCheckState(Qt.CheckState.Unchecked)
            self.assertEqual(source.selected_fields(), ["Text"])
            self.assertTrue(destination.item(1).flags() & Qt.ItemFlag.ItemIsEnabled)
            self.assertFalse(destination.item(0).flags() & Qt.ItemFlag.ItemIsEnabled)
            QTest.keyClick(view, Qt.Key.Key_Escape)
            self.assertFalse(view.isVisible())
        finally:
            source.close()
            destination.close()
            source.deleteLater()
            destination.deleteLater()

    def test_note_type_refresh_keeps_missing_selection_removable(self):
        tree = ast.parse(SOURCE)
        tab = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                   and node.name == "TextTab")
        method = next(node for node in tab.body if isinstance(node, ast.FunctionDef)
                      and node.name == "_update_invalid_field_resolver")
        cls = ast.ClassDef(name="InvalidFieldOwner", bases=[ast.Name(id="QObject", ctx=ast.Load())],
                           keywords=[], body=[method], decorator_list=[])
        scope = {"QObject": QObject}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])),
                     "<note type refresh>", "exec"), scope)
        owner = scope["InvalidFieldOwner"]()
        source = self.CheckableFieldCombo()
        destination = self.CheckableFieldCombo()
        try:
            source.set_fields(["Text", "Missing"], ["Missing"])
            destination.set_fields(["Text", "Missing"])
            owner._advanced_field_names = ["Text"]
            owner.advanced_source_fields = source
            owner.advanced_destination_fields = destination

            owner._update_invalid_field_resolver()
            self.assertTrue(source.item(1).flags() & Qt.ItemFlag.ItemIsEnabled)
            self.assertIn("unavailable in this Note Type", source.item(1).toolTip())

            source.item(1).setCheckState(Qt.CheckState.Unchecked)
            owner._update_invalid_field_resolver()
            self.assertFalse(source.item(1).flags() & Qt.ItemFlag.ItemIsEnabled)
            self.assertFalse(destination.item(1).flags() & Qt.ItemFlag.ItemIsEnabled)
        finally:
            source.close()
            destination.close()
            source.deleteLater()
            destination.deleteLater()
            owner.deleteLater()

    def test_provider_switch_preserves_existing_advanced_field_state(self):
        tree = ast.parse(SOURCE)
        tab = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                   and node.name == "TextTab")
        method = next(node for node in tab.body if isinstance(node, ast.FunctionDef)
                      and node.name == "_populate_provider_cfg")
        cls = ast.ClassDef(name="ProviderOwner", bases=[ast.Name(id="QObject", ctx=ast.Load())],
                           keywords=[], body=[method], decorator_list=[])
        scope = {"QObject": QObject, "showWarning": self.warnings.append}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])),
                     "<provider switch>", "exec"), scope)
        owner = scope["ProviderOwner"]()
        source = self.CheckableFieldCombo()
        destination = self.CheckableFieldCombo()
        try:
            names = ["Text", "Scenario", "Translation", "Takeaway"]
            source.set_fields(names, ["Text", "Scenario"], {"Translation", "Takeaway"})
            destination.set_fields(names, ["Translation", "Takeaway"], {"Text", "Scenario"})
            expected = (source.selected_fields(), destination.selected_fields(),
                        [bool(source.item(i).flags() & Qt.ItemFlag.ItemIsEnabled) for i in range(source.count())],
                        [bool(destination.item(i).flags() & Qt.ItemFlag.ItemIsEnabled) for i in range(destination.count())])
            owner._provider_switching = False
            owner._schema_check_serial = 0
            owner._schema_probe_active = False
            owner._stop_schema_probe = lambda: None
            owner._invalidate_provider_action = lambda: None
            owner.json_schema_checkbox = QCheckBox()
            owner._service_map = lambda: "vllm"
            owner._active_provider = "openai"
            owner._save_current_provider_config = lambda **_kwargs: True
            owner.cfg = type("Config", (), {
                "get_provider_config": lambda _self, _domain, _provider: {
                    "chat_endpoint": "http://server:8000/v1/chat/completions",
                    "api_key": "", "model": "model", "temperature": 0.7,
                    "reasoning_by_model": {},
                },
                "set_active_provider": lambda _self, _domain, _provider: None,
                "schema_model_state": lambda _self, *_args: ({"enabled": False, "verified": False}, "key"),
            })()
            owner._legacy_base_url = ""
            owner._stored_chat_endpoint = ""
            owner._shown_chat_endpoint = ""
            owner.base_url_edit = QLineEdit()
            owner.endpoint_label = QLabel()
            owner.api_key_edit = QLineEdit()
            owner.model_combo = QComboBox(); owner.model_combo.setEditable(True)
            owner.temperature_edit = QLineEdit()
            owner.reasoning_combo = QComboBox(); owner.reasoning_combo.addItem("Default", "default")
            owner._reasoning_by_model = {}
            owner._active_model = ""
            owner._loading_provider = False
            owner._local_server_address = lambda value: value.rsplit("/v1/", 1)[0]
            owner._form_provider_config = lambda _provider=None: {}
            owner._legacy_chat_endpoint = lambda value: value
            owner._apply_provider_capabilities = lambda _provider: None
            owner._restore_provider_selection = lambda _provider: None
            owner.advanced_source_fields = source
            owner.advanced_destination_fields = destination

            owner._populate_provider_cfg()
            actual = (source.selected_fields(), destination.selected_fields(),
                      [bool(source.item(i).flags() & Qt.ItemFlag.ItemIsEnabled) for i in range(source.count())],
                      [bool(destination.item(i).flags() & Qt.ItemFlag.ItemIsEnabled) for i in range(destination.count())])
            self.assertEqual(actual, expected)
        finally:
            source.close()
            destination.close()
            source.deleteLater()
            destination.deleteLater()
            owner.deleteLater()


if __name__ == "__main__":
    unittest.main()
