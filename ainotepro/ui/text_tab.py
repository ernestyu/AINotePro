from __future__ import annotations

import json
import os
import re
import time
from html import unescape
from typing import Any, Dict, Optional
import threading
import uuid
import weakref
from urllib.parse import unquote, urlparse

from aqt import mw
from aqt.qt import (
    QWidget, QVBoxLayout, QLabel, QHBoxLayout, QGridLayout, QComboBox, QLineEdit, QToolButton, QListWidget, QListWidgetItem, QObject, pyqtSignal, QThread,
    QPushButton, QFrame, QTextEdit, QSizePolicy, Qt, QProgressDialog, QFileDialog, QMessageBox, QInputDialog, QCheckBox,
    QIcon, QPalette, QStyle, QStyleFactory, QStyleOptionComboBox, QEvent, QMenu, QDialog, QIntValidator, QPoint, QPainter, QSize
)
from aqt.utils import showInfo, showWarning

from ..config.manager import (
    ConfigManager,
    CONFIG_FILE,
    MANAGE_CUSTOM_ENDPOINTS_KEY,
    USER_FILES_DIR,
    migrate_legacy_user_data,
)
from ..services.provider_factory import create_provider
from ..services.text._diagnostics import ProviderRequestError, diagnostic_call
from ..services.base import clean_html_output, remove_think_tags
from ..provider_presets import PROVIDER_PRESETS, NO_MODELS_ENDPOINT_PROVIDERS
from ..core.endpoint_urls import (
    ANTHROPIC_COMPATIBLE_FORMAT,
    custom_endpoint_id_from_provider,
    custom_endpoint_provider_key,
    is_custom_endpoint_provider,
    legacy_chat_endpoint,
    local_chat_endpoint,
    models_endpoint_from_chat,
    normalize_local_server_address,
    validate_custom_base_url,
)
from ..core.utils import update_field_content
from ..core.batch_note_types import validate_batch_note_types
from ..core.async_task import AsyncTask
from ..core.prompt_bundle import parse_bundle, serialize_bundle
from ..services.github_prompts import load_from_github, save_to_github
from ..services.github_credentials import (
    CredentialStoreError, get_token, set_token, delete_token,
)
from ..services.github_settings_transaction import (
    apply_github_settings, GitHubSettingsTransactionError,
)
from .github_prompt_dialog import GitHubPromptSettingsDialog
from .custom_endpoints_dialog import CustomEndpointsDialog
from .website_link import website_link
from ..core.advanced_text import (
    AdvancedRequest, compile_prompt, default_prompt, parse_response,
    preflight_requests, reconcile_field_selection,
)
from ..core.advanced_commit import AdvancedCommitResult, commit_validated_results
from ..core.advanced_ledger import AdvancedBatchLedger
from ..core.advanced_batch import BatchRequestGate, BatchRunResult, generate_batches
from .advanced_coordinator import AdvancedCommitCoordinator

# Keep a prompt.json for import/export style sharing, but also mirror prompts into
# user_config.json so they survive the normal add-on settings flow.
ADDON_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PROMPT_DIR = os.path.join(USER_FILES_DIR, "gen_text")
PROMPT_FILE = os.path.join(PROMPT_DIR, "prompt.json")
_GITHUB_SYNC_WORKERS = set()  # Keep QThreads alive until finished.
_SCHEMA_CHECK_WORKERS = set()
_PROVIDER_ACTION_WORKERS = set()
_ADVANCED_THREADS = set()  # Worker/thread survive destruction of TextTab.
USER_CONFIG_FILE = CONFIG_FILE
DEFAULT_PROMPTS = {
    "Default": "Translate the following text to English: {Source Field}",
}


def _easy_schema_content(raw: str) -> str:
    """Strictly extract the schema-mode content before normal HTML cleaning."""
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 1024 * 1024:
        raise ValueError("schema response too large")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError("duplicate key")
            result[key] = value
        return result
    value = json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _v: (_ for _ in ()).throw(ValueError("constant")))
    if not isinstance(value, dict) or set(value) != {"content"} or not isinstance(value["content"], str):
        raise ValueError("invalid schema response")
    if any(0xD800 <= ord(c) <= 0xDFFF for c in value["content"]): raise ValueError("invalid Unicode")
    return clean_html_output(remove_think_tags(value["content"]))
TEXT_PROVIDER_OPTIONS = [(label, key) for key, (label, _group, *_rest) in PROVIDER_PRESETS.items()]
TEXT_PROVIDER_LABEL_TO_KEY = dict(TEXT_PROVIDER_OPTIONS)
TEXT_PROVIDER_KEY_TO_LABEL = {key: label for label, key in TEXT_PROVIDER_OPTIONS}
TEXT_PROVIDER_LABEL_ALIASES = {
    "Open AI": "openai",
}


class CheckableFieldCombo(QWidget):
    """Compact field picker backed by Qt's native checkable list items."""
    selectionChanged = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._summary = ""
        self._line_edit = QLineEdit(self)
        self._line_edit.setReadOnly(True)
        self._line_edit.setFrame(False)
        self._line_edit.setPlaceholderText("Select fields…")
        self._line_edit.setAccessibleName("Selected fields")
        self._line_edit.hide()
        self._summary_label = QLabel(self)
        self._summary_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._summary_label.setContentsMargins(4, 0, 2, 0)
        self.setAccessibleName("Selected fields")
        self.setToolTip("Select one or more fields")

        self._popup = QWidget(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._popup_anchor_window = None
        self._popup.installEventFilter(self)
        self._list = QListWidget(self._popup)
        self._list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._list.setAccessibleName("Field choices")
        # Use Qt's own cross-platform Fusion delegate for consistently visible
        # unchecked indicators in a standalone checkable list.
        self._list_style = QStyleFactory.create("fusion")
        self._list.setStyle(self._list_style)
        popup_layout = QVBoxLayout(self._popup)
        popup_layout.setContentsMargins(1, 1, 1, 1)
        popup_layout.addWidget(self._list)
        self._list.installEventFilter(self)
        self._list.itemChanged.connect(self._on_item_changed)

    def _combo_style_option(self) -> QStyleOptionComboBox:
        option = QStyleOptionComboBox()
        option.initFrom(self)
        return option

    def sizeHint(self):
        option = self._combo_style_option()
        frame_width = self.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth)
        contents = QSize(
            self._line_edit.sizeHint().width(),
            self.fontMetrics().height() + 2 * frame_width)
        return self.style().sizeFromContents(
            QStyle.ContentsType.CT_ComboBox, option, contents, self)

    def minimumSizeHint(self):
        option = self._combo_style_option()
        frame_width = self.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth)
        contents = QSize(
            self._line_edit.minimumSizeHint().width(),
            self.fontMetrics().height() + 2 * frame_width)
        return self.style().sizeFromContents(
            QStyle.ContentsType.CT_ComboBox, option, contents, self)

    def resizeEvent(self, event) -> None:
        option = self._combo_style_option()
        edit_rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option,
            QStyle.SubControl.SC_ComboBoxEditField, self)
        self._summary_label.setGeometry(edit_rect)
        self._update_summary_label()
        super().resizeEvent(event)
        if self._popup.isVisible():
            self._prepare_popup()
            self._position_popup()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._popup.isVisible():
            self._position_popup()

    def hideEvent(self, event) -> None:
        self.hidePopup()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        option = self._combo_style_option()
        painter = QPainter(self)
        self.style().drawComplexControl(
            QStyle.ComplexControl.CC_ComboBox, option, painter, self)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle_popup()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def set_fields(self, names: list[str], selected: Optional[list[str]] = None,
                   disabled: Optional[set[str]] = None) -> None:
        selected_set = set(selected or [])
        disabled = disabled or set()
        self._list.blockSignals(True)
        self._list.clear()
        for name in names:
            item = QListWidgetItem(name, self._list)
            flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
            if name not in disabled or name in selected_set:
                flags |= Qt.ItemFlag.ItemIsEnabled
            item.setFlags(flags)
            item.setCheckState(Qt.CheckState.Checked if name in selected_set else Qt.CheckState.Unchecked)
            item.setToolTip(name)
            if name in disabled and name not in selected_set:
                item.setToolTip(f"{name} (selected in the other field set)")
        self._list.blockSignals(False)
        self._update_label()

    def set_disabled_fields(self, disabled: set[str]) -> None:
        """Refresh conflict availability without recreating the open popup."""
        was_blocked = self._list.blockSignals(True)
        for index in range(self.count()):
            item = self._list.item(index)
            name = self.itemText(index)
            is_disabled = name in disabled and name not in self.selected_fields()
            self.set_item_enabled(index, not is_disabled)
            item.setToolTip(f"{name} (selected in the other field set)" if is_disabled else name)
        self._list.blockSignals(was_blocked)

    def set_item_enabled(self, index: int, enabled: bool) -> None:
        item = self._list.item(index)
        flags = item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable
        if enabled:
            flags |= Qt.ItemFlag.ItemIsEnabled
        else:
            flags &= ~Qt.ItemFlag.ItemIsEnabled
        was_blocked = self._list.blockSignals(True)
        item.setFlags(flags)
        self._list.blockSignals(was_blocked)

    def set_item_tooltip(self, index: int, tooltip: str) -> None:
        was_blocked = self._list.blockSignals(True)
        self._list.item(index).setToolTip(tooltip)
        self._list.blockSignals(was_blocked)

    def count(self) -> int:
        return self._list.count()

    def itemText(self, index: int) -> str:
        item = self._list.item(index)
        return item.text() if item else ""

    def item(self, index: int) -> Optional[QListWidgetItem]:
        return self._list.item(index)

    def lineEdit(self) -> QLineEdit:
        return self._line_edit

    def currentText(self) -> str:
        return self._line_edit.text()

    def listWidget(self) -> QListWidget:
        return self._list

    def selected_fields(self) -> list[str]:
        return [self.itemText(index) for index in range(self.count())
                if self._list.item(index).checkState() == Qt.CheckState.Checked]

    def showPopup(self) -> None:
        self._prepare_popup()
        self._install_popup_anchor()
        self._position_popup()
        self._popup.show()
        self._list.setFocus()

    def _prepare_popup(self) -> None:
        row_height = max(self._list.sizeHintForRow(0), self._line_edit.sizeHint().height())
        available = self.screen().availableGeometry()
        height = max(row_height + 2, min(self.count(), 12) * row_height + 2)
        height = min(height, max(1, available.height() - 2))
        width = max(self.width(), self._line_edit.minimumSizeHint().width())
        width = min(width, max(1, available.width() - 2))
        self._list.setFixedSize(width, height)
        self._popup.setFixedSize(width + 2, height + 2)

    def _position_popup(self) -> None:
        available = self.screen().availableGeometry()
        below = self.mapToGlobal(QPoint(0, self.height()))
        top = self.mapToGlobal(QPoint(0, 0))
        popup_width = self._popup.width()
        popup_height = self._popup.height()
        x = max(available.left(), min(below.x(), available.right() - popup_width + 1))
        below_y = below.y()
        above_y = top.y() - popup_height
        if below_y + popup_height <= available.bottom() + 1 or above_y < available.top():
            y = min(below_y, available.bottom() - popup_height + 1)
        else:
            y = above_y
        self._popup.move(QPoint(x, max(available.top(), y)))

    def _install_popup_anchor(self) -> None:
        anchor_window = self.window()
        if anchor_window is self._popup_anchor_window:
            return
        self._remove_popup_anchor()
        self._popup_anchor_window = anchor_window
        anchor_window.installEventFilter(self)

    def _remove_popup_anchor(self) -> None:
        if self._popup_anchor_window is not None:
            self._popup_anchor_window.removeEventFilter(self)
            self._popup_anchor_window = None

    def eventFilter(self, watched, event):
        if (watched is getattr(self, "_list", None) and event.type() == QEvent.Type.KeyPress
                and event.key() == Qt.Key.Key_Escape):
            self.hidePopup()
            return True
        if watched is getattr(self, "_popup", None) and event.type() == QEvent.Type.Hide:
            self._remove_popup_anchor()
        elif watched is getattr(self, "_popup_anchor_window", None):
            if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.hidePopup()
                return True
            if event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show):
                if self._popup.isVisible():
                    self._prepare_popup()
                    self._position_popup()
                    self._list.setFocus()
            elif event.type() in (QEvent.Type.Hide, QEvent.Type.Close):
                self.hidePopup()
        return super().eventFilter(watched, event)

    def hidePopup(self) -> None:
        self._popup.hide()
        self._remove_popup_anchor()

    def _toggle_popup(self) -> None:
        if self._popup.isVisible():
            self.hidePopup()
        else:
            self.showPopup()

    def _on_item_changed(self, _item: QListWidgetItem) -> None:
        self._update_label()
        self.selectionChanged.emit()

    def _update_label(self) -> None:
        values = self.selected_fields()
        self._summary = ', '.join(values)
        self._line_edit.setText(self._summary)
        self._line_edit.setPlaceholderText('Select fields…')
        self._line_edit.setToolTip(self._summary or 'Select one or more fields')
        self._update_summary_label()
        self.setToolTip(self._summary or 'Select one or more fields')

    def _update_summary_label(self) -> None:
        text = self._summary or 'Select fields…'
        palette = self._summary_label.palette()
        color = (QPalette.ColorRole.WindowText if self._summary
                 else QPalette.ColorRole.PlaceholderText)
        palette.setColor(QPalette.ColorRole.WindowText, palette.color(color))
        self._summary_label.setPalette(palette)
        self._summary_label.setText(self.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, self._summary_label.contentsRect().width()))


class AdvancedGenerationWorker(QObject):
    """Provider-only worker. All Anki snapshots and settings are immutable."""
    progressUpdated = pyqtSignal(object)
    finished = pyqtSignal(object)

    def __init__(self, run_id: int, requests: list[AdvancedRequest],
                 parsed, provider, config, cancel_event, batch_size: int):
        super().__init__()
        self.run_id = run_id
        self.requests = requests
        self.parsed = parsed
        self.provider = provider
        self.config = config
        self.cancel_event = cancel_event
        self.batch_size = batch_size

    def run(self):
        def progress(accepted_count, request_count):
            self.progressUpdated.emit((self.run_id, accepted_count, request_count))
        try:
            result = generate_batches(
                self.requests, self.parsed, self.batch_size, self.provider,
                self.config, self.cancel_event, progress=progress,
            )
        except Exception:
            # Never strand the QThread after an unexpected scheduler fault.
            result = BatchRunResult(
                accepted=(), current_batch_ids=(), current_batch_pending=(),
                current_batch_requested_ids=(),
                not_started=tuple(r.snapshot.note_id for r in self.requests),
                stop_reason="worker-failed",
                safe_error="Advanced scheduler failed; no model results were submitted.",
                request_count=0, retry_count=0,
            )
        self.finished.emit((self.run_id, result))


def _read_json_file(path: str) -> Dict[str, Any]:
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception as e:
        print(f"[AINotePro] Failed to read JSON from {path}: {e}")
    return {}


def _write_json_file(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _extract_prompts(data: Dict[str, Any]) -> Dict[str, str]:
    text_cfg = data.get("text", {})
    prompts = text_cfg.get("prompts", {}) if isinstance(text_cfg, dict) else {}
    if not isinstance(prompts, dict):
        return {}
    return {str(k): str(v) for k, v in prompts.items()}


def _load_prompts(mode: str = "easy") -> Dict[str, str]:
    """Load the authoritative per-mode prompt mapping.

    ``prompt.json`` is intentionally not read here: ConfigManager performs its
    single migration before this function sees a snapshot, so deleted prompts
    cannot be resurrected by a stale compatibility mirror.
    """
    prompts, _digest = ConfigManager().prompt_snapshot(mode)
    if mode == "easy":
        prompts.setdefault("Default", DEFAULT_PROMPTS["Default"])
    return prompts


def _save_prompts(data: Dict[str, str], mode: str = "easy", expected_digest: Optional[str] = None) -> str:
    data = {str(k): str(v) for k, v in data.items()}
    current, current_digest = ConfigManager().prompt_snapshot(mode)
    if mode == "easy" and data.get("Default") != current.get("Default", DEFAULT_PROMPTS["Default"]):
        raise ValueError("Default prompt is protected. Use Save As to make a copy.")
    digest = ConfigManager().replace_prompts(mode, data, expected_digest or current_digest)
    if mode == "easy":
        try:
            _write_json_file(PROMPT_FILE, data)
        except OSError as exc:
            print(f"[AINotePro] Prompt saved in config; prompt.json mirror failed: {exc}")
    return digest


def _get_last_used_prompt(mode: str = "easy") -> str:
    user_cfg = _read_json_file(USER_CONFIG_FILE)
    text_cfg = user_cfg.get("text", {})
    if isinstance(text_cfg, dict):
        return str(text_cfg.get("advanced_last_used_prompt" if mode == "advanced" else "last_used_prompt", "Default"))
    return "Default"


def _set_last_used_prompt(name: str, mode: str = "easy") -> None:
    ConfigManager().update_text_fields({"advanced_last_used_prompt" if mode == "advanced" else "last_used_prompt": name})

class GenerationWorker(QObject):
    """
    Runs the generation task in a separate thread to avoid blocking the UI.
    """
    progressUpdated = pyqtSignal(int)
    resultReady = pyqtSignal(object)
    finished = pyqtSignal(str)

    def __init__(self, params: Dict):
        super().__init__()
        self.params = params
        self.gate = params["gate"]

    def _load_local_image(self, spec):
        """Read and Base64-encode one local media image on demand inside the worker."""
        import base64
        import errno
        import mimetypes
        import os
        import stat

        raw_root = spec.get("media_root") or ""
        candidate_path = spec.get("candidate_path") or ""
        if (
            not raw_root
            or not candidate_path
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_root)
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate_path)
        ):
            return None, "Refusing to read an invalid image path"

        media_root = os.path.realpath(raw_root)
        real_path = os.path.realpath(candidate_path)
        try:
            in_media_root = os.path.commonpath([media_root, real_path]) == media_root and real_path != media_root
        except ValueError:
            in_media_root = False
        if not in_media_root:
            return None, "Refusing to read an image outside the Anki media folder"

        # Reject symlinks/reparse points on the target or relative path inside media_root.
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        try:
            abs_candidate = os.path.abspath(candidate_path)
            if os.path.commonpath([media_root, abs_candidate]) == media_root:
                cur = media_root
                rel = os.path.relpath(abs_candidate, media_root)
                for part in rel.split(os.sep):
                    if not part or part == ".":
                        continue
                    cur = os.path.join(cur, part)
                    st = os.lstat(cur)
                    if stat.S_ISLNK(st.st_mode) or (
                        reparse_flag and (getattr(st, "st_file_attributes", 0) & reparse_flag)
                    ):
                        return None, "Refusing to read an image through an unsafe symbolic link or reparse point"
            st_leaf = os.lstat(candidate_path)
            if stat.S_ISLNK(st_leaf.st_mode) or (
                reparse_flag and (getattr(st_leaf, "st_file_attributes", 0) & reparse_flag)
            ):
                return None, "Refusing to read an image through an unsafe symbolic link or reparse point"
            if not stat.S_ISREG(st_leaf.st_mode):
                return None, "Refusing to read a non-regular image file"
        except FileNotFoundError:
            return None, "Image file not found"
        except PermissionError:
            return None, "Permission denied while inspecting image path"
        except OSError:
            return None, "Failed to verify image path"

        target_path = real_path
        try:
            if os.name == "posix":
                flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
                fd = os.open(target_path, flags)
                stream = None
                try:
                    stream = os.fdopen(fd, "rb")
                except Exception:
                    os.close(fd)
                    raise
                with stream:
                    fst = os.fstat(stream.fileno())
                    if not stat.S_ISREG(fst.st_mode):
                        return None, "Refusing to read a non-regular image file"
                    raw_bytes = stream.read()
            else:
                lst = os.lstat(target_path)
                if stat.S_ISLNK(lst.st_mode) or (
                    reparse_flag and (getattr(lst, "st_file_attributes", 0) & reparse_flag)
                ):
                    return None, "Refusing to read an image through an unsafe symbolic link or reparse point"
                if not stat.S_ISREG(lst.st_mode):
                    return None, "Refusing to read a non-regular image file"
                with open(target_path, "rb") as stream:
                    fst = os.fstat(stream.fileno())
                    if not stat.S_ISREG(fst.st_mode):
                        return None, "Refusing to read a non-regular image file"
                    raw_bytes = stream.read()
        except FileNotFoundError:
            return None, "Image file not found"
        except PermissionError:
            return None, "Permission denied while reading image file"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return None, "Refusing to read an image through an unsafe symbolic link or reparse point"
            return None, "Failed to read local image file"

        try:
            base64_image = base64.b64encode(raw_bytes).decode("utf-8")
            raw_bytes = None
            mime_type, _ = mimetypes.guess_type(target_path)
            if not mime_type:
                mime_type = "image/png"
            return f"data:{mime_type};base64,{base64_image}", None
        except Exception:
            return None, "Failed to encode image as Base64"

    def run(self):
        """The main workhorse method that runs in the background."""
        try:
            # Unpack parameters
            items = self.params["items"]
            provider = self.params["provider"]
            prompt_tpl = self.params["prompt_tpl"]
            dst = self.params["dst"]
            base_cfg = self.params["base_cfg"]

            completed = 0
            terminal_error = False
            ocr = self.params.get("mode") == "ocr"
            for nid, payload in items:
                # The provider owns the final try_start immediately beside
                # requests.post. This outer check avoids unnecessary prompt work.
                if self.gate.is_set():
                    break
                cfg = {k: v for k, v in base_cfg.items() if k != "instruction"}
                cfg["_request_gate"] = self.gate
                started = {"value": False}
                cfg["_request_register"] = lambda: started.__setitem__("value", True)
                fatal_request_error = False
                image_data = None
                try:
                    if ocr:
                        image_ref, prompt = payload
                        if isinstance(image_ref, dict) and image_ref.get("kind") == "local_media_image":
                            image_data, load_error = self._load_local_image(image_ref)
                            if load_error or not image_data:
                                result = f"[Error] {load_error or 'Failed to read local image file'}"
                                response = None
                            elif self.gate.is_set():
                                break
                            else:
                                response = provider.generate_image_response(image_data, prompt, cfg)
                                result = (_easy_schema_content(response.content) if cfg.get("json_schema_enabled")
                                          else clean_html_output(remove_think_tags(response.content)))
                        else:
                            response = provider.generate_image_response(image_ref, prompt, cfg)
                            result = (_easy_schema_content(response.content) if cfg.get("json_schema_enabled")
                                      else clean_html_output(remove_think_tags(response.content)))
                    else:
                        prompt = prompt_tpl.replace("{Source Field}", payload).replace("{Source}", payload)
                        response = provider.generate_response(prompt, cfg)
                        result = (_easy_schema_content(response.content) if cfg.get("json_schema_enabled")
                                  else clean_html_output(remove_think_tags(response.content)))
                    if response is not None and (not response.protocol_complete or response.finish not in {"normal", "unknown"}):
                        raise ValueError("incomplete structured response")
                except Exception as exc:
                    # A gate rejection represents an unstarted note, not a
                    # failed generation and must not consume progress.
                    if getattr(exc, "category", "") == "cancelled" and not started["value"]:
                        break
                    fatal_request_error = getattr(exc, "category", "") in {"vision-unsupported", "schema-unsupported", "auth", "invalid-model-or-endpoint", "request-limit", "invalid-request"}
                    detail = getattr(exc, "safe_summary", None)
                    if isinstance(detail, str):
                        result = f"[Error] {detail}"
                    else:
                        result = "[Error] Generation failed; see terminal diagnostics."
                finally:
                    image_data = None
                # A cancel after this request started may not discard it.
                completed += 1
                self.resultReady.emit((nid, dst, result))
                self.progressUpdated.emit(completed)
                if fatal_request_error:
                    terminal_error = True
                    break
                if self.gate.is_set():
                    break
            self.finished.emit("Generation cancelled." if self.gate.is_set() else
                               "Generation stopped after a non-retryable request error." if terminal_error else
                               "Generation complete.")

        except Exception:
            diagnostic_call(print, "[AINotePro] Unhandled error in text generation worker.")
            self.finished.emit("An error occurred in the generation worker.")



class TextTab(QWidget):
    def __init__(self, parent=None, browser=None, note_ids=None, editor=None):
        super().__init__(parent)
        self.browser = browser
        self.note_ids = list(note_ids or [])
        self.editor = editor
        self.cfg = ConfigManager()
        self._active_provider: Optional[str] = None
        self._active_model = ""
        self._reasoning_by_model: Dict[str, str] = {}
        self._schema_check_serial = 0
        self._schema_probe_active = False
        self._provider_action_active = False
        self._provider_action_serial = 0
        self._provider_action_gate = None
        self._frozen_ocr_media_root: Optional[str] = None
        self._loading_provider = False
        self._provider_switching = False
        self._shown_chat_endpoint = ""
        self._stored_chat_endpoint = ""
        self._legacy_base_url = ""
        self.all_prompts: Dict[str, str] = {}
        self._active_prompt_name: Optional[str] = None
        self._new_prompt_name: Optional[str] = None
        self._saved_prompt_text = ""
        self._prompt_digest = ""
        self._is_updating_prompt_combo = False
        self._generation_update_count = 0
        self._generation_run_id = 0
        self._generation_active = False
        self._generation_success_count = 0
        self._generation_failure_count = 0
        self._generation_failures: list[str] = []
        self._field_mode = str(self.cfg.get_text_setting("field_mode", "easy"))
        if self._field_mode not in ("easy", "advanced"):
            self._field_mode = "easy"
        self._easy_field_selection: tuple[str, str] = ("", "")
        self._advanced_field_selection: tuple[list[str], list[str]] = ([], [])
        self._last_advanced_fields: tuple[list[str], list[str]] = ([], [])
        self._advanced_note_type_id: Optional[int] = None
        self._advanced_field_names: tuple[str, ...] = ()
        # These are unresolved semantic selections, not merely fields absent
        # from the currently rendered combo.  A user action on one visible
        # field must never clear a different invalid selection.
        self._advanced_invalid_source_fields: set[str] = set()
        self._advanced_invalid_destination_fields: set[str] = set()
        self._advanced_results: list[tuple[Any, Optional[dict[str, str]], Optional[str], Optional[str]]] = []
        self._advanced_cancel = BatchRequestGate()
        self._advanced_write_safety = threading.Event()
        self._advanced_active = False
        self._advanced_closing = False
        self._advanced_run_id = 0
        self._advanced_ui_finished = False
        self._advanced_ledger = AdvancedBatchLedger.for_notes([])
        self._advanced_phase = "SETTLED"
        self._advanced_coordinator = None
        self._github_busy = False
        self._github_worker = None
        self._discarded_dynamic_default = False
        self.destroyed.connect(self._abandon_advanced_task)
        if parent is not None:
            parent.destroyed.connect(self._abandon_advanced_task)

        # Anki can close or temporarily replace the collection independently
        # of this dialog. The hooks hold only a weak reference to the tab.
        self._collection_hooks_available = False
        try:
            from aqt import gui_hooks
            tab_ref = weakref.ref(self)
            def stop_for_collection(*_args):
                tab = tab_ref()
                if tab is not None:
                    tab._abandon_advanced_task()
            self._collection_lifecycle_hooks = []
            for name in ("profile_will_close", "collection_will_temporarily_close"):
                hook = getattr(gui_hooks, name, None)
                if hook is not None:
                    hook.append(stop_for_collection)
                    self._collection_lifecycle_hooks.append((hook, stop_for_collection))
                else:
                    print(f"[AINotePro] Collection lifecycle hook unavailable: {name}.")
            hooks = self._collection_lifecycle_hooks
            self._collection_hooks_available = len(hooks) == 2
            def remove_hooks(*_args):
                for hook, callback in hooks:
                    try:
                        hook.remove(callback)
                    except (ValueError, RuntimeError):
                        pass
            self.destroyed.connect(remove_hooks)
        except (ImportError, AttributeError):
            print("[AINotePro] Collection lifecycle hooks unavailable; identity checks remain active.")

        self._build_ui()
        self._load_note_fields()
        self._load_prompt_list()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(5)

        # Title
        title = QLabel('<div style="font-size:14px; font-weight:900;">Insert AI-generated content into the selected note</div>')
        title_row = QHBoxLayout()
        title_row.addWidget(title)
        title_row.addStretch(1)
        title_row.addWidget(website_link(self), 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(title_row)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 0)
        grid.setColumnStretch(2, 0)
        grid.setColumnStretch(3, 1)
        grid.setColumnStretch(4, 0)
        grid.setColumnStretch(5, 0)

        # Row 0: Provider + complete chat endpoint (or Ollama server address).
        grid.addWidget(QLabel("<b>Provider:</b>"), 0, 0)
        self.service_combo = QComboBox()
        saved_provider = str(self.cfg.get_text_setting("provider", "openai") or "openai")
        self._populate_service_combo(preferred_provider=saved_provider)
        self.service_combo.currentIndexChanged.connect(self._populate_provider_cfg)
        grid.addWidget(self.service_combo, 0, 1)
        self.endpoint_label = QLabel("<b>Chat Endpoint:</b>")
        grid.addWidget(self.endpoint_label, 0, 2)
        self.base_url_edit = QLineEdit(); self.base_url_edit.setPlaceholderText("https://api.example.com/v1/chat/completions")
        self.base_url_edit.editingFinished.connect(self._endpoint_edited)
        grid.addWidget(self.base_url_edit, 0, 3, 1, 3)

        # Row 1: API Key + Temperature
        grid.addWidget(QLabel("<b>API Key:</b>"), 1, 0)
        self.api_key_edit = QLineEdit()
        try:
            self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        except Exception:
            self.api_key_edit.setEchoMode(QLineEdit.Password)
        api_row = QHBoxLayout(); api_row.setContentsMargins(0, 0, 0, 0); api_row.setSpacing(2)
        api_row.addWidget(self.api_key_edit, 1)
        self.toggle_password_button = QToolButton(); self.toggle_password_button.setText("🔒")
        self.toggle_password_button.setFixedWidth(24)
        self.toggle_password_button.clicked.connect(self._toggle_pw)
        api_row.addWidget(self.toggle_password_button, 0)
        api_wrap = QWidget(); api_wrap.setLayout(api_row)
        grid.addWidget(api_wrap, 1, 1, 1, 3)
        grid.addWidget(QLabel("<b>Temperature:</b>"), 1, 4)
        self.temperature_edit = QLineEdit()
        self.temperature_edit.setText("0.50")
        self.temperature_edit.setFixedWidth(48)
        self.temperature_edit.setToolTip("Sampling temperature. Default: 0.50")
        grid.addWidget(self.temperature_edit, 1, 5)

        # Row 2: Model + actions
        grid.addWidget(QLabel("<b>Model:</b>"), 2, 0)
        self.model_combo = QComboBox(); self.model_combo.setEditable(True)
        self.model_combo.setSizePolicy(QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed))
        model_row = QHBoxLayout()
        model_row.setContentsMargins(0, 0, 0, 0)
        model_row.setSpacing(6)
        model_row.addWidget(self.model_combo, 1)
        model_row.addWidget(QLabel("<b>Reasoning:</b>"))
        self.reasoning_combo = QComboBox()
        for label, mode in (
            ("Off", "off"), ("Low", "low"), ("Medium", "medium"),
            ("High", "high"), ("Model Default", "default")
        ):
            self.reasoning_combo.addItem(label, mode)
        self.reasoning_combo.setToolTip(
            "Per-model reasoning preference. Model Default sends no override. "
            "Unsupported server parameters are reported as request failures."
        )
        self.reasoning_combo.setCurrentIndex(self.reasoning_combo.findData("default"))
        model_row.addWidget(self.reasoning_combo)
        self.json_schema_checkbox = QCheckBox("JSON Schema")
        self.json_schema_checkbox.setToolTip("Require structured JSON after a live capability check.")
        self.json_schema_checkbox.toggled.connect(self._json_schema_toggled)
        model_row.addWidget(self.json_schema_checkbox)
        grid.addLayout(model_row, 2, 1, 1, 3)
        # User selection and completed manual entry both persist the chosen model.
        # Avoid currentTextChanged: it fires on every typed character and during Refresh.
        self.model_combo.activated.connect(self._model_selection_changed)
        self.model_combo.lineEdit().editingFinished.connect(self._model_selection_changed)
        self.reasoning_combo.currentIndexChanged.connect(self._reasoning_selection_changed)
        self.refresh_button = QPushButton("Refresh"); self.refresh_button.setMinimumWidth(100)
        self.test_button = QPushButton("Check"); self.test_button.setMinimumWidth(90)
        self.refresh_button.clicked.connect(self._refresh_models)
        self.test_button.clicked.connect(self._test_model)
        grid.addWidget(self.refresh_button, 2, 4)
        grid.addWidget(self.test_button, 2, 5)

        layout.addLayout(grid)

        # Separator
        sep = QFrame(); sep.setFrameShape(getattr(QFrame, "HLine", QFrame.Shape.HLine)); sep.setFrameShadow(getattr(QFrame, "Sunken", QFrame.Shadow.Sunken))
        layout.addWidget(sep)

        # Prompt preview
        layout.addWidget(QLabel("<b>Prompt Preview</b>"))
        self.prompt_edit = QTextEdit()
        # Let Prompt Preview consume the height freed by removing the
        # decorative header; keep the other controls at their natural size.
        self.prompt_edit.setSizePolicy(QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding))
        self.prompt_edit.setMinimumHeight(120)
        self.prompt_edit.setPlaceholderText('Prompt must contain "{Source Field}" so the selected source field can be inserted.')
        layout.addWidget(self.prompt_edit, 1)

        # Prompt list + buttons
        # Split the entire row equally (including labels), rather than
        # allowing Search to squeeze the editable Prompt Name selector.
        pr_row = QHBoxLayout()
        pr_row.setContentsMargins(0, 0, 0, 0)
        pr_row.setSpacing(10)
        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(6)
        name_row.addWidget(QLabel("<b>Prompt Name:</b>"))
        self.prompt_list_combo = QComboBox()
        self.prompt_list_combo.setEditable(True)
        # Names are selected here, but created only by New / Save As. Keep
        # editable mode for showing an unsaved new name or filtered selection.
        self.prompt_list_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.prompt_list_combo.setCompleter(None)
        self.prompt_list_combo.lineEdit().setReadOnly(True)
        self.prompt_list_combo.setSizePolicy(QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed))
        self.prompt_list_combo.setToolTip("Select a saved prompt. Use New or Save As to create a new one.")
        name_row.addWidget(self.prompt_list_combo, 1)
        search_row = QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.setSpacing(6)
        search_row.addWidget(QLabel("<b>Search:</b>"))
        self.prompt_search_edit = QLineEdit()
        self.prompt_search_edit.setPlaceholderText("输入关键词过滤...")
        self.prompt_search_edit.textChanged.connect(lambda _text: self._filter_prompts())
        search_row.addWidget(self.prompt_search_edit, 1)
        pr_row.addLayout(name_row, 1)
        pr_row.addLayout(search_row, 1)
        layout.addLayout(pr_row)

        # Get standard icons
        style = self.style()
        save_icon = style.standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton)
        delete_icon = style.standardIcon(QStyle.StandardPixmap.SP_TrashIcon)
        import_icon = style.standardIcon(QStyle.StandardPixmap.SP_ArrowDown)
        export_icon = style.standardIcon(QStyle.StandardPixmap.SP_ArrowUp)
        btn_row = QHBoxLayout()
        self.import_button = QPushButton(" Import"); self.import_button.setIcon(import_icon)
        self.export_button = QPushButton(" Export"); self.export_button.setIcon(export_icon)
        self.import_button.clicked.connect(self._on_import_prompt)
        self.export_button.clicked.connect(self._on_export_prompt)
        btn_row.addWidget(self.import_button); btn_row.addWidget(self.export_button)
        self.github_save_button = QPushButton("Save to GitHub")
        self.github_load_button = QPushButton("Load from GitHub")
        self.github_settings_button = QPushButton("Settings")
        self.github_settings_button.setToolTip("GitHub AINotePro Library Settings")
        self.github_save_button.clicked.connect(self._on_save_to_github)
        self.github_load_button.clicked.connect(self._on_load_from_github)
        self.github_settings_button.clicked.connect(self._on_github_settings)
        for button in (self.github_save_button, self.github_load_button,
                       self.github_settings_button):
            btn_row.addWidget(button)
        btn_row.addStretch(1)
        self.new_button = QPushButton("New")
        self.save_button = QPushButton(" Save"); self.save_button.setIcon(save_icon)
        self.save_as_button = QPushButton("Save As")
        self.delete_button = QPushButton(" Delete"); self.delete_button.setIcon(delete_icon)
        self.new_button.setToolTip("Start a blank, unsaved prompt with a new name.")
        self.save_button.setToolTip("Save the selected prompt. Default is read-only.")
        self.save_as_button.setToolTip("Save the current text under a new name.")
        self.new_button.clicked.connect(self._on_new_prompt)
        self.save_button.clicked.connect(self._on_save_prompt)
        self.save_as_button.clicked.connect(self._on_save_as_prompt)
        self.delete_button.clicked.connect(self._on_delete_prompt)
        self.prompt_list_combo.currentIndexChanged.connect(self._on_prompt_selection_changed)
        for button in (self.new_button, self.save_button, self.save_as_button, self.delete_button):
            btn_row.addWidget(button)
        layout.addLayout(btn_row)

        # Separator
        sep2 = QFrame(); sep2.setFrameShape(getattr(QFrame, "HLine", QFrame.Shape.HLine)); sep2.setFrameShadow(getattr(QFrame, "Sunken", QFrame.Shadow.Sunken))
        layout.addWidget(sep2)

        # Fields row
        fields_row = QHBoxLayout()
        fields_row.setContentsMargins(0, 0, 0, 0)
        fields_row.setSpacing(6)
        fields_row.addWidget(QLabel("<b>Mode:</b>"))
        self.field_mode_combo = QComboBox()
        self.field_mode_combo.addItem("Easy", "easy")
        self.field_mode_combo.addItem("Advanced", "advanced")
        self.field_mode_combo.setCurrentIndex(self.field_mode_combo.findData(self._field_mode))
        self.field_mode_combo.currentIndexChanged.connect(self._on_field_mode_changed)
        fields_row.addWidget(self.field_mode_combo, 0)
        self.easy_source_label = QLabel("<b>Source Field:</b>")
        fields_row.addWidget(self.easy_source_label)
        self.source_field_combo = QComboBox(); fields_row.addWidget(self.source_field_combo, 1)
        self.easy_destination_label = QLabel("<b>Destination Field:</b>")
        fields_row.addWidget(self.easy_destination_label)
        self.destination_field_combo = QComboBox(); fields_row.addWidget(self.destination_field_combo, 1)
        self.advanced_source_label = QLabel("<b>Source Fields:</b>")
        self.advanced_source_fields = CheckableFieldCombo()
        self.advanced_destination_label = QLabel("<b>Destination Fields:</b>")
        self.advanced_destination_fields = CheckableFieldCombo()
        self.advanced_source_fields.selectionChanged.connect(self._on_advanced_field_selection_changed)
        self.advanced_destination_fields.selectionChanged.connect(self._on_advanced_field_selection_changed)
        fields_row.addWidget(self.advanced_source_label)
        fields_row.addWidget(self.advanced_source_fields, 1)
        fields_row.addWidget(self.advanced_destination_label)
        fields_row.addWidget(self.advanced_destination_fields, 1)
        self.image_checkbox = QCheckBox("Image Recognition")
        self.image_checkbox.setToolTip(
            "Read images from the source field and send them to a vision-capable model. "
            "Remote image URLs are not supported."
        )
        fields_row.addWidget(self.image_checkbox, 0)
        self.batch_size_label = QLabel("<b>Batch Size:</b>")
        self.batch_size_combo = QComboBox()
        self.batch_size_combo.setEditable(True)
        self.batch_size_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for size in range(1, 11):
            self.batch_size_combo.addItem(str(size), size)
        raw_size = self.cfg.get_text_setting("advanced_batch_size", 1)
        self._saved_batch_size = raw_size if type(raw_size) is int and 1 <= raw_size <= 99 else 1
        self.batch_size_combo.setCurrentText(str(self._saved_batch_size))
        # Do not truncate pasted 100 to valid 10; QIntValidator rejects it.
        self.batch_size_combo.lineEdit().setValidator(QIntValidator(1, 99, self.batch_size_combo))
        self.batch_size_combo.setFixedWidth(65)
        self.batch_size_combo.activated.connect(self._on_batch_size_activated)
        self.batch_size_combo.lineEdit().editingFinished.connect(self._commit_batch_size)
        # QLineEdit suppresses editingFinished for Intermediate validator input.
        # Catch Return/Enter and focus loss directly so invalid text is restored.
        self.batch_size_combo.lineEdit().installEventFilter(self)
        fields_row.addWidget(self.batch_size_label, 0)
        fields_row.addWidget(self.batch_size_combo, 0)
        layout.addLayout(fields_row)

        self.setLayout(layout)
        self._update_field_mode_widgets()
        self._populate_provider_cfg()

    def _toggle_pw(self):
        mode = self.api_key_edit.echoMode()
        try:
            from aqt.qt import QLineEdit as _QLE
            self.api_key_edit.setEchoMode(_QLE.EchoMode.Normal if mode != _QLE.EchoMode.Normal else _QLE.EchoMode.Password)
        except Exception:
            self.api_key_edit.setEchoMode(QLineEdit.Normal if mode != QLineEdit.Normal else QLineEdit.Password)

    def _load_prompt_list(self):
        mode = self._field_mode
        prompts, self._prompt_digest = self.cfg.prompt_snapshot(mode)
        self.all_prompts = dict(prompts)
        if mode == "easy":
            self.all_prompts.setdefault("Default", DEFAULT_PROMPTS["Default"])
        else:
            self.all_prompts["Default"] = default_prompt(
                self.advanced_source_fields.selected_fields(),
                self.advanced_destination_fields.selected_fields(),
            )
        name = _get_last_used_prompt(mode)
        self._filter_prompts(preferred_name=name if name in self.all_prompts else "Default",
                             load_selected=True)

    def _on_field_mode_changed(self, _index: int) -> None:
        requested = self.field_mode_combo.currentData() or "easy"
        if requested == self._field_mode:
            return
        if not self._confirm_leave_prompt():
            self.field_mode_combo.blockSignals(True)
            self.field_mode_combo.setCurrentIndex(self.field_mode_combo.findData(self._field_mode))
            self.field_mode_combo.blockSignals(False)
            return
        self._easy_field_selection = (self.source_field_combo.currentText(),
                                      self.destination_field_combo.currentText())
        # Advanced semantic selections may contain unavailable fields. They
        # are maintained by the Advanced field handlers and must survive a
        # mode switch until the user explicitly resolves them.
        self._field_mode = requested
        self._update_field_mode_widgets()
        try:
            self.cfg.update_text_fields({"field_mode": requested})
        except Exception as exc:
            showWarning(f"Could not save Text mode: {exc}")
        self._load_prompt_list()

    def eventFilter(self, watched, event):
        combo = getattr(self, "batch_size_combo", None)
        if combo is not None and watched is combo.lineEdit():
            if event.type() == QEvent.Type.FocusOut:
                self._commit_batch_size()
            elif (event.type() == QEvent.Type.KeyPress and
                  event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
                self._commit_batch_size()
                # Consuming Return prevents an extra editingFinished callback.
                return True
        return super().eventFilter(watched, event)

    def _on_batch_size_activated(self, _index: int) -> None:
        self._commit_batch_size()

    def _restore_batch_size(self) -> None:
        self.batch_size_combo.blockSignals(True)
        self.batch_size_combo.lineEdit().blockSignals(True)
        self.batch_size_combo.setCurrentText(str(self._saved_batch_size))
        self.batch_size_combo.lineEdit().blockSignals(False)
        self.batch_size_combo.blockSignals(False)

    def _commit_batch_size(self) -> bool:
        """Persist a committed integer; reject unfinished or out-of-range edits."""
        text = self.batch_size_combo.currentText().strip()
        if not (1 <= len(text) <= 2 and text.isascii() and text.isdecimal() and 1 <= int(text) <= 99):
            self._restore_batch_size()
            showWarning("Batch Size must be an integer from 1 to 99.")
            return False
        size = int(text)
        if size != self._saved_batch_size:
            try:
                self.cfg.update_text_fields({"advanced_batch_size": size})
            except Exception:
                self._restore_batch_size()
                showWarning("Could not save Advanced Batch Size.")
                return False
            self._saved_batch_size = size
        self._restore_batch_size()
        return True

    def _update_field_mode_widgets(self) -> None:
        advanced = self._field_mode == "advanced"
        for widget in (self.easy_source_label, self.source_field_combo,
                       self.easy_destination_label, self.destination_field_combo):
            widget.setVisible(not advanced)
        for widget in (self.advanced_source_label, self.advanced_source_fields,
                       self.advanced_destination_label, self.advanced_destination_fields):
            widget.setVisible(advanced)
        self.image_checkbox.setVisible(not advanced)
        # Mode owns visibility; provider capabilities own OCR availability.
        self.image_checkbox.setEnabled(not advanced)
        self.batch_size_label.setVisible(advanced)
        self.batch_size_combo.setVisible(advanced)
        if advanced:
            self.prompt_edit.setPlaceholderText(
                'Use {Field} for inputs and {OUT:Field} for output declarations. '
                'Escape literal braces as {{ and }}.')
        else:
            self.prompt_edit.setPlaceholderText(
                'Prompt must contain "{Source Field}" so the selected source field can be inserted.')
        self._update_invalid_field_resolver()

    def _on_advanced_field_selection_changed(self) -> None:
        if self._field_mode != "advanced":
            return
        source = self.advanced_source_fields.selected_fields()
        destination = self.advanced_destination_fields.selected_fields()
        discarded = False
        if self._active_prompt_name == "Default" and self._prompt_is_dirty():
            if not self._confirm_dynamic_default_regeneration():
                old_source, old_destination = self._last_advanced_fields
                source_names = [self.advanced_source_fields.itemText(i)
                                for i in range(self.advanced_source_fields.count())]
                destination_names = [self.advanced_destination_fields.itemText(i)
                                     for i in range(self.advanced_destination_fields.count())]
                self.advanced_source_fields.set_fields(source_names, old_source, set(old_destination))
                self.advanced_destination_fields.set_fields(destination_names, old_destination, set(old_source))
                return
            discarded = self._discarded_dynamic_default
        # An item that is selected on the other side is disabled before it can
        # be selected. Existing selections are never silently removed.
        # Do not recreate either model here: doing so closes the popup after
        # every click and makes continuous selection and keyboard use brittle.
        self.advanced_source_fields.set_disabled_fields(set(destination))
        self.advanced_destination_fields.set_disabled_fields(set(source))
        old_source, old_destination = self._last_advanced_fields
        source_names = [self.advanced_source_fields.itemText(i)
                        for i in range(self.advanced_source_fields.count())]
        destination_names = [self.advanced_destination_fields.itemText(i)
                             for i in range(self.advanced_destination_fields.count())]
        source_changed = set(source).symmetric_difference(old_source)
        destination_changed = set(destination).symmetric_difference(old_destination)
        saved_source, saved_destination = self._advanced_field_selection
        # Keep selections absent from this Note Type in the semantic state.
        # The only way to resolve a previously-invalid field that is visible
        # again is to explicitly toggle that field; changing another visible
        # field must leave its invalid status intact.
        merged_source = ([name for name in source_names if name in source] +
                         [name for name in saved_source if name not in source_names])
        merged_destination = ([name for name in destination_names if name in destination] +
                              [name for name in saved_destination if name not in destination_names])
        self._advanced_invalid_source_fields.intersection_update(merged_source)
        self._advanced_invalid_destination_fields.intersection_update(merged_destination)
        self._advanced_invalid_source_fields.difference_update(source_changed)
        self._advanced_invalid_destination_fields.difference_update(destination_changed)
        self._last_advanced_fields = (list(source), list(destination))
        self._advanced_field_selection = (merged_source, merged_destination)
        self._update_invalid_field_resolver()
        if self._active_prompt_name == "Default" and (discarded or not self._prompt_is_dirty()):
            self._discarded_dynamic_default = False
            self._load_prompt_list()

    def _invalid_advanced_field_entries(self):
        return ([('source', name) for name in sorted(self._advanced_invalid_source_fields)] +
                [('destination', name) for name in sorted(self._advanced_invalid_destination_fields)])

    def _update_invalid_field_resolver(self) -> None:
        """Allow users to uncheck missing names within the two existing combos.

        No dedicated Resolve widget is displayed; unavailable unchecked names
        cannot be selected until they exist in the actual Note Type again.
        """
        valid = set(self._advanced_field_names)
        for combo in (self.advanced_source_fields, self.advanced_destination_fields):
            selected = set(combo.selected_fields())
            for index in range(combo.count()):
                name = combo.itemText(index)
                if name not in valid:
                    if hasattr(combo, "set_item_enabled"):
                        combo.set_item_enabled(index, name in selected)
                        combo.set_item_tooltip(
                            index,
                            f"{name} (unavailable in this Note Type; uncheck to remove)")
                    else:  # Test doubles retain the former model-shaped API.
                        item = combo.model().item(index)
                        item.setEnabled(name in selected)
                        item.setToolTip(
                            f"{name} (unavailable in this Note Type; uncheck to remove)")

    def _resolve_invalid_field(self, role: str, name: str) -> None:
        """Explicitly remove one unavailable selection without touching peers."""
        if role not in ('source', 'destination'):
            return
        invalid = (self._advanced_invalid_source_fields if role == 'source'
                   else self._advanced_invalid_destination_fields)
        if name not in invalid:
            return
        discarded = False
        if self._active_prompt_name == "Default" and self._prompt_is_dirty():
            if not self._confirm_dynamic_default_regeneration():
                return
            discarded = self._discarded_dynamic_default
        saved_source, saved_destination = self._advanced_field_selection
        if role == 'source':
            saved_source = [field for field in saved_source if field != name]
        else:
            saved_destination = [field for field in saved_destination if field != name]
        invalid.discard(name)
        names = [self.advanced_source_fields.itemText(i)
                 for i in range(self.advanced_source_fields.count())]
        visible_source = [field for field in self.advanced_source_fields.selected_fields()
                          if field != name or role != 'source']
        visible_destination = [field for field in self.advanced_destination_fields.selected_fields()
                               if field != name or role != 'destination']
        self.advanced_source_fields.set_fields(names, visible_source, set(visible_destination))
        self.advanced_destination_fields.set_fields(names, visible_destination, set(visible_source))
        self._last_advanced_fields = (visible_source, visible_destination)
        self._advanced_field_selection = (saved_source, saved_destination)
        self._update_invalid_field_resolver()
        if self._active_prompt_name == "Default" and (discarded or not self._prompt_is_dirty()):
            self._discarded_dynamic_default = False
            self._load_prompt_list()

    def _confirm_dynamic_default_regeneration(self) -> bool:
        """Offer Save As before a dynamic Default is regenerated."""
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved Advanced Default")
        box.setText("Field changes will regenerate Advanced Default. Keep this draft?")
        save_as = box.addButton("Save As", QMessageBox.ButtonRole.ActionRole)
        discard = box.addButton(QMessageBox.StandardButton.Discard)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked == save_as:
            self._discarded_dynamic_default = False
            self._on_save_as_prompt()
            return self._active_prompt_name != "Default" and not self._prompt_is_dirty()
        if clicked == discard:
            self._discarded_dynamic_default = True
            return True
        return False

    def _filter_prompts(self, preferred_name: Optional[str] = None, load_selected: bool = False):
        search_text = self.prompt_search_edit.text().lower()
        keywords = [k for k in search_text.split() if k]
        current_selection = preferred_name or self.prompt_list_combo.currentText()
        self._is_updating_prompt_combo = True
        self.prompt_list_combo.clear()

        for name, content in self.all_prompts.items():
            # If no keywords, show all prompts
            if not keywords:
                self.prompt_list_combo.addItem(name)
                continue
            # All keywords must be present in either name or content
            full_text_to_search = (name.lower() + " " + content.lower())
            if all(keyword in full_text_to_search for keyword in keywords):
                self.prompt_list_combo.addItem(name)
        
        idx = self.prompt_list_combo.findText(current_selection)
        if idx != -1:
            self.prompt_list_combo.setCurrentIndex(idx)
        elif current_selection:
            # An editable combo can display text while retaining an old index.
            # Reset it so choosing the first visible row still emits a change.
            self.prompt_list_combo.setCurrentIndex(-1)
            self.prompt_list_combo.setEditText(current_selection)
        self._is_updating_prompt_combo = False
        if load_selected:
            self._load_prompt_by_name(self.prompt_list_combo.currentText().strip(), show_missing=False)

    def _refresh_prompt_combo_after_save(self, name: str) -> None:
        self._is_updating_prompt_combo = True
        try:
            if self.prompt_search_edit.text():
                self.prompt_search_edit.blockSignals(True)
                self.prompt_search_edit.clear()
                self.prompt_search_edit.blockSignals(False)
            self.prompt_list_combo.clear()
            for prompt_name in self.all_prompts:
                self.prompt_list_combo.addItem(prompt_name)
            idx = self.prompt_list_combo.findText(name)
            if idx < 0:
                self.prompt_list_combo.addItem(name)
                idx = self.prompt_list_combo.findText(name)
            if idx >= 0:
                self.prompt_list_combo.setCurrentIndex(idx)
            else:
                self.prompt_list_combo.setEditText(name)
        finally:
            try:
                self.prompt_search_edit.blockSignals(False)
            except Exception:
                pass
            self._is_updating_prompt_combo = False

    def _prompt_name_text(self) -> str:
        try:
            editor = self.prompt_list_combo.lineEdit()
            if editor:
                return editor.text().strip()
        except Exception:
            pass
        return self.prompt_list_combo.currentText().strip()

    def _restore_prompt_selector(self) -> None:
        # A rejected switch must restore the name that owns the editor text.
        name = self._new_prompt_name or self._active_prompt_name or ""
        self._is_updating_prompt_combo = True
        try:
            index = self.prompt_list_combo.findText(name)
            if index >= 0:
                self.prompt_list_combo.setCurrentIndex(index)
            else:
                self.prompt_list_combo.setCurrentIndex(-1)
                self.prompt_list_combo.setEditText(name)
        finally:
            self._is_updating_prompt_combo = False

    def _update_prompt_actions(self) -> None:
        editable = self._active_prompt_name not in (None, "Default")
        self.save_button.setEnabled(editable or self._new_prompt_name is not None)
        self.delete_button.setEnabled(editable)

    def _prompt_is_dirty(self) -> bool:
        return (self._new_prompt_name is not None or
                (self._active_prompt_name is not None and
                 self.prompt_edit.toPlainText() != self._saved_prompt_text))

    def _confirm_leave_prompt(self) -> bool:
        if not self._prompt_is_dirty():
            return True
        if self._active_prompt_name == "Default":
            if self._field_mode == "advanced":
                return self._confirm_dynamic_default_regeneration()
            message = ("Default is protected. Use Save As to keep your changes. "
                       "Discard the edits and switch?")
            buttons = (QMessageBox.StandardButton.Discard |
                       QMessageBox.StandardButton.Cancel)
        else:
            message = "Save changes to the current prompt before switching?"
            buttons = (QMessageBox.StandardButton.Save |
                       QMessageBox.StandardButton.Discard |
                       QMessageBox.StandardButton.Cancel)
        choice = QMessageBox.question(self, "Unsaved Prompt", message, buttons,
                                      QMessageBox.StandardButton.Cancel)
        if choice == QMessageBox.StandardButton.Discard:
            return True
        if choice == QMessageBox.StandardButton.Save and self._active_prompt_name != "Default":
            name = self._new_prompt_name or self._active_prompt_name
            return self._save_prompt_to_name(name, overwrite=self._new_prompt_name is None)
        return False

    def _on_prompt_selection_changed(self, index: int) -> None:
        if self._is_updating_prompt_combo or index < 0:
            return
        target = self.prompt_list_combo.itemText(index).strip()
        if not target or target == self._active_prompt_name:
            return
        if not self._confirm_leave_prompt():
            self._restore_prompt_selector()
            return
        if not self._load_prompt_by_name(target, show_missing=False):
            self._restore_prompt_selector()

    def _load_prompt_by_name(self, name: str, show_missing: bool = True) -> bool:
        if not name:
            if show_missing:
                showWarning("Prompt name cannot be empty.")
            return False
        data = self.all_prompts
        if name not in data:
            if show_missing:
                showWarning("Prompt not found.")
            return False
        self.prompt_edit.setPlainText(data[name])
        self.all_prompts = data
        self._active_prompt_name = name
        self._new_prompt_name = None
        self._saved_prompt_text = data[name]
        self._restore_prompt_selector()
        self._update_prompt_actions()
        _set_last_used_prompt(name, self._field_mode)
        return True

    def _valid_new_prompt_name(self, name: str) -> bool:
        if not name or len(name) > 100:
            showWarning("Prompt name must contain 1 to 100 characters.")
            return False
        if any(existing.casefold() == name.casefold() for existing in self.all_prompts):
            showWarning("A prompt with this name already exists. Choose another name.")
            return False
        return True

    def _set_new_prompt_draft(self, name: str) -> None:
        self._active_prompt_name = None
        self._new_prompt_name = name
        self._saved_prompt_text = ""
        self.prompt_edit.clear()
        self._restore_prompt_selector()
        self._update_prompt_actions()
        self.prompt_edit.setFocus()

    def _on_new_prompt(self) -> None:
        name, ok = QInputDialog.getText(self, "New Prompt", "Name for the new prompt:")
        if not ok:
            return
        name = name.strip()
        if not self._valid_new_prompt_name(name):
            return
        if not self._confirm_leave_prompt():
            self._restore_prompt_selector()
            return
        self._set_new_prompt_draft(name)

    def _load_note_fields(self):
        try:
            note_ids = self._selected_note_ids()
            if not note_ids:
                return False
            n = mw.col.get_note(note_ids[0])
            note_type = n.note_type()
            note_type_id = int(note_type["id"])
            names = [f["name"] for f in note_type["flds"]]
            old_source = self.advanced_source_fields.selected_fields()
            old_destination = self.advanced_destination_fields.selected_fields()
            saved_source, saved_destination = self._advanced_field_selection
            new_source, new_destination, _invalid_fields = reconcile_field_selection(
                saved_source, saved_destination, names,
            )
            if (self._field_mode == "advanced" and self._active_prompt_name == "Default"
                    and self._prompt_is_dirty()
                    and (self._advanced_note_type_id is not None
                         and (self._advanced_note_type_id != note_type_id
                              or old_source != new_source or old_destination != new_destination))):
                # A Note Type refresh can invalidate selections just as a click
                # can; never replace an edited dynamic Default without consent.
                if not self._confirm_dynamic_default_regeneration():
                    return False
            discarded = self._discarded_dynamic_default
            self.source_field_combo.clear(); self.destination_field_combo.clear()
            self.source_field_combo.addItems(names); self.destination_field_combo.addItems(names)
            source, destination = self._easy_field_selection
            if source in names:
                self.source_field_combo.setCurrentIndex(self.source_field_combo.findText(source))
            if destination in names:
                self.destination_field_combo.setCurrentIndex(self.destination_field_combo.findText(destination))
            # Keep unavailable selections checked in their existing field
            # dropdowns so that the user can uncheck each directly. There is
            # no independent Resolve control taking space in the Fields row.
            missing_source = [name for name in saved_source if name not in names]
            missing_destination = [name for name in saved_destination if name not in names]
            source = list(new_source) + missing_source
            destination = list(new_destination) + missing_destination
            self.advanced_source_fields.set_fields(
                names + missing_source, source, set(destination))
            self.advanced_destination_fields.set_fields(
                names + missing_destination, destination, set(source))
            self._last_advanced_fields = (list(source), list(destination))
            self._advanced_invalid_source_fields.update(missing_source)
            self._advanced_invalid_destination_fields.update(missing_destination)
            self._advanced_invalid_source_fields.intersection_update(saved_source)
            self._advanced_invalid_destination_fields.intersection_update(saved_destination)
            self._advanced_note_type_id = note_type_id
            self._advanced_field_names = tuple(names)
            self._update_invalid_field_resolver()
            if (self._field_mode == "advanced" and self._active_prompt_name == "Default"
                    and (discarded or not self._prompt_is_dirty())):
                self._discarded_dynamic_default = False
                self._load_prompt_list()
            return True
        except Exception:
            return False

    def _advanced_field_definition_is_current(self, note_ids: list[int]) -> bool:
        """Detect Browser/Editor selection changes before any Advanced preflight."""
        try:
            note = mw.col.get_note(note_ids[0])
            note_type = note.note_type()
            names = tuple(field['name'] for field in note_type['flds'])
            return (int(note_type['id']) == self._advanced_note_type_id and
                    names == self._advanced_field_names)
        except Exception:
            return False

    def _selected_note_ids(self) -> list[int]:
        if self.browser:
            try:
                return list(self.browser.selectedNotes())
            except Exception:
                return []
        return list(self.note_ids)

    # Prompt ops
    def _save_prompt_to_name(self, name: Optional[str], *, overwrite: bool) -> bool:
        name = (name or "").strip()
        if not name or len(name) > 100:
            showWarning("Prompt name must contain 1 to 100 characters.")
            return False
        if name.casefold() == "default":
            showWarning("Default is protected. Use Save As to create a new prompt.")
            return False
        content = self.prompt_edit.toPlainText()
        if not content.strip():
            showWarning("Prompt Preview is empty.")
            return False
        try:
            data = dict(self.all_prompts)
            if self._field_mode == "advanced":
                data.pop("Default", None)
            if overwrite and name not in data:
                showWarning("The selected prompt no longer exists. Use Save As.")
                return False
            if not overwrite and any(key.casefold() == name.casefold() for key in data):
                showWarning("That prompt name already exists. Choose a different name.")
                return False
            data[name] = content
            self._prompt_digest = _save_prompts(data, self._field_mode, self._prompt_digest)
            saved = dict(data)
            if self._field_mode == "advanced":
                saved["Default"] = default_prompt(
                    self.advanced_source_fields.selected_fields(),
                    self.advanced_destination_fields.selected_fields(),
                )
            if saved.get(name) != content:
                raise RuntimeError("Saved prompt could not be verified on disk")
        except Exception as exc:
            print(f"[AINotePro] Prompt save failed name={name!r}: {exc}")
            showWarning(f"Could not save prompt '{name}': {exc}")
            return False
        self.all_prompts = saved
        self._active_prompt_name = name
        self._new_prompt_name = None
        self._saved_prompt_text = content
        self._refresh_prompt_combo_after_save(name)
        self._update_prompt_actions()
        try:
            _set_last_used_prompt(name, self._field_mode)
            # Preserve existing behavior: Prompt Save also saves model settings.
            self._save_current_provider_config()
        except Exception as exc:
            showWarning(f"Prompt saved, but settings could not be updated: {exc}")
        showInfo(f"Prompt saved: {name}")
        return True

    def _on_save_prompt(self) -> None:
        if self._new_prompt_name is not None:
            self._save_prompt_to_name(self._new_prompt_name, overwrite=False)
            return
        name = self._active_prompt_name
        if not name:
            showWarning("Use New to create a prompt or select a saved prompt.")
            return
        if name == "Default":
            showWarning("Default is protected. Use Save As to keep your changes.")
            return
        if QMessageBox.question(
                self, "Confirm Save", f'Update saved prompt "{name}"?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._save_prompt_to_name(name, overwrite=True)

    def _on_save_as_prompt(self) -> None:
        if not self.prompt_edit.toPlainText().strip():
            showWarning("Prompt Preview is empty.")
            return
        source = self._new_prompt_name or self._active_prompt_name or "New Prompt"
        name, ok = QInputDialog.getText(
            self, "Save Prompt As", "New prompt name:", text=f"{source} Copy")
        if not ok:
            return
        self._save_prompt_to_name(name, overwrite=False)

    def _on_delete_prompt(self) -> None:
        name = self._active_prompt_name
        if not name:
            showWarning("Select a saved prompt to delete.")
            return
        if name == "Default":
            showWarning("Default is protected and cannot be deleted.")
            return
        if QMessageBox.question(
                self, "Confirm Delete",
                f'Delete saved prompt "{name}"? Unsaved edits will be lost.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            data = dict(self.all_prompts)
            if self._field_mode == "advanced":
                data.pop("Default", None)
            if name not in data:
                showWarning("The selected prompt no longer exists.")
                return
            del data[name]
            self._prompt_digest = _save_prompts(data, self._field_mode, self._prompt_digest)
            self.all_prompts = dict(data)
            if self._field_mode == "advanced":
                self.all_prompts["Default"] = default_prompt(
                    self.advanced_source_fields.selected_fields(),
                    self.advanced_destination_fields.selected_fields(),
                )
            self._active_prompt_name = None
            self._new_prompt_name = None
            self._saved_prompt_text = ""
            self._refresh_prompt_combo_after_save("Default")
            self._load_prompt_by_name("Default")
            showInfo(f"Prompt deleted: {name}")
        except Exception as exc:
            showWarning(f"Could not delete prompt '{name}': {exc}")

    def _audio_library_tab(self):
        """Return the paired Audio tab, when shown inside the main dialog."""
        parent = self.parent()
        tabs = getattr(parent, "tabs", None)
        return tabs.get("Audio") if isinstance(tabs, dict) else None

    def _audio_ready_for_library_transfer(self):
        audio = self._audio_library_tab()
        if audio is None:
            return True
        if audio._running:
            showWarning("Audio generation is running. Finish or cancel it before transferring the AINotePro library.")
            return False
        if getattr(audio, "_preview_pending", None) is not None:
            showWarning("An Audio preview is in progress. Wait for it to finish before transferring the AINotePro library.")
            return False
        if audio._is_dirty():
            showWarning("The Audio tab has unsaved Profile changes. Save or discard "
                        "those changes before transferring the AINotePro library.")
            return False
        return True

    def _library_changed(self, stats):
        """Refresh Text and Audio editors after a single atomic library import."""
        self._load_prompt_list()
        if stats["audio_profiles"]["added"]:
            audio = self._audio_library_tab()
            if audio is not None and not audio.refresh_after_library_import():
                showWarning("Library imported, but the Audio tab could not refresh. "
                            "Reopen AINotePro to load imported Profiles.")

    @staticmethod
    def _prompt_merge_summary(stats):
        prompts = {key: sum(stats[m][key] for m in ("easy", "advanced"))
                   for key in ("added", "renamed", "unchanged")}
        audio = stats["audio_profiles"]
        return (f"Prompts: {prompts['added']} added, {prompts['renamed']} renamed, "
                f"{prompts['unchanged']} unchanged. "
                f"Audio Profiles: {audio['added']} added, {audio['renamed']} renamed, "
                f"{audio['unchanged']} unchanged.")

    def _finish_library_import(self, merged, stats, source):
        """Report the committed import independently of optional UI/mirror work.

        ConfigManager.merge_library() has already validated and atomically
        committed all three domains. A legacy mirror failure or an open-window
        refresh failure cannot roll that transaction back and must not be
        reported as a failed import.
        """
        followup_errors = []
        try:
            _write_json_file(PROMPT_FILE, merged["prompts"]["easy"])
        except Exception as exc:
            followup_errors.append(
                f"Legacy prompt.json mirror was not updated: {exc}"
            )
        try:
            self._library_changed(stats)
        except Exception as exc:
            followup_errors.append(
                f"Open editor could not refresh: {exc}. Reopen AINotePro."
            )
        result = f"{source} imported successfully. {self._prompt_merge_summary(stats)}"
        if followup_errors:
            showWarning(result + "\nThe main configuration is already saved.\n"
                        + "\n".join(followup_errors))
        else:
            showInfo(result)

    def _on_import_prompt(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Import AINotePro Library", "", "JSON Files (*.json)")
        if not file_path:
            return
        try:
            if os.path.getsize(file_path) > 10_000_000:
                raise ValueError("AINotePro library file is larger than 10 MB")
            with open(file_path, "r", encoding="utf-8-sig") as stream:
                imported = parse_bundle(json.load(stream))
            if not self._audio_ready_for_library_transfer():
                return
            if not self._confirm_leave_prompt():
                return
            merged, stats = ConfigManager().merge_library(imported)
        except Exception as exc:
            showWarning(f"Failed to import AINotePro library: {exc}")
            return
        self._finish_library_import(merged, stats, "AINotePro library")

    def _on_export_prompt(self):
        if self._prompt_is_dirty():
            showWarning("Save or discard the current prompt draft before exporting.")
            return
        if not self._audio_ready_for_library_transfer():
            return
        default_name = "AINotePro-library.json"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export AINotePro Library (Text + Audio)", default_name,
            "JSON Files (*.json)", options=QFileDialog.Option.DontConfirmOverwrite)
        if not file_path:
            return
        try:
            data = serialize_bundle(ConfigManager().library_snapshot())
            if not file_path.lower().endswith(".json"):
                file_path += ".json"
            base, ext = os.path.splitext(file_path)
            target = file_path
            suffix = 1
            while os.path.exists(target):
                target = f"{base} ({suffix}){ext}"
                suffix += 1
            with open(target, "xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            showInfo(
                f"All saved Text prompts and Audio Profiles exported (Library v2) to:\n{target}\n\n"
                "Note: Library v2 files cannot be read by older AINotePro versions."
            )
        except Exception as exc:
            showWarning(f"Failed to export AINotePro library: {exc}")

    def _on_github_settings(self):
        manager = ConfigManager()
        saved_settings = manager.github_prompt_settings()
        has_saved_token = False
        if saved_settings["repository"]:
            try:
                has_saved_token = bool(get_token(saved_settings["repository"]))
            except CredentialStoreError as exc:
                showWarning(f"Could not read the operating system credential store: {exc}")
                return False
        dialog = GitHubPromptSettingsDialog(
            saved_settings, has_saved_token, self, credential_lookup=get_token,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        try:
            result = apply_github_settings(
                dialog.value,
                new_token=dialog.new_token,
                remove_token=dialog.remove_saved_token,
                read_settings=manager.github_prompt_settings,
                save_settings=manager.set_github_prompt_settings,
                restore_settings=manager.restore_github_prompt_settings,
                get_token=get_token,
                set_token=set_token,
                delete_token=delete_token,
            )
        except GitHubSettingsTransactionError as exc:
            showWarning(str(exc))
            return False
        except Exception as exc:
            showWarning(f"Could not update GitHub settings: {type(exc).__name__}")
            return False
        if result == "saved":
            showInfo("GitHub token saved and verified in the system credential store "
                     f"for {dialog.value['repository']}.")
        elif result == "removed":
            showInfo("Saved GitHub token removed from the system credential store "
                     f"for {dialog.value['repository']}.")
        return True

    def _github_configuration(self, *, require_token=False):
        settings = ConfigManager().github_prompt_settings()
        if not settings["repository"]:
            if not self._on_github_settings():
                return None
            settings = ConfigManager().github_prompt_settings()
        try:
            token = get_token(settings["repository"])
        except CredentialStoreError as exc:
            if require_token:
                showWarning(f"Could not access the system credential store: {exc}")
                return None
            # Public repository downloads need no token; allow anonymous Load
            # when the operating system has no credential service available.
            token = ""
        if require_token and not token:
            if self._on_github_settings():
                settings = ConfigManager().github_prompt_settings()
                try:
                    token = get_token(settings["repository"])
                except CredentialStoreError as exc:
                    showWarning(f"Could not access the system credential store: {exc}")
                    return None
            if not token:
                showWarning("GitHub Save needs a token. Open GitHub Settings and "
                            "enter a fine-grained token with Contents read/write access.")
                return None
        return settings, token

    def _start_github_sync(self, work, on_success):
        if self._github_busy:
            return
        self._github_busy = True
        for button in (self.github_save_button, self.github_load_button,
                       self.github_settings_button):
            button.setEnabled(False)
        task = AsyncTask(work)
        self._github_worker = task
        _GITHUB_SYNC_WORKERS.add(task)
        task.finished_ok.connect(on_success)
        task.failed.connect(self._on_github_sync_error)
        task.finished.connect(self._on_github_sync_finished)
        task.finished.connect(lambda t=task: _GITHUB_SYNC_WORKERS.discard(t))
        task.start()

    def _on_github_sync_finished(self):
        self._github_busy = False
        self._github_worker = None
        if self._advanced_closing:
            return
        for button in (self.github_save_button, self.github_load_button,
                       self.github_settings_button):
            button.setEnabled(not self._advanced_active)

    def _on_github_sync_error(self, message):
        if not self._advanced_closing:
            showWarning(f"GitHub library synchronization failed: {message}")

    def _on_save_to_github(self):
        if self._github_busy:
            return
        if self._prompt_is_dirty():
            showWarning("Save or discard the current prompt draft before GitHub Save.")
            return
        if not self._audio_ready_for_library_transfer():
            return
        configured = self._github_configuration(require_token=True)
        if not configured:
            return
        settings, token = configured
        try:
            library = ConfigManager().library_snapshot()
        except Exception as exc:
            showWarning(f"Could not read the saved AINotePro library: {exc}")
            return
        self._start_github_sync(
            lambda: save_to_github(settings, token, library),
            self._github_saved)

    def _github_saved(self, result):
        if self._advanced_closing:
            return
        if not result["changed"]:
            showInfo("GitHub AINotePro library snapshot is already up to date.")
        else:
            note = (
                "\n\nThe remote GitHub library was upgraded to Library v2; "
                "older AINotePro clients must be updated before reading it."
                if result.get("upgraded_version") else ""
            )
            showInfo("AINotePro library snapshot saved to GitHub." + note)

    def _on_load_from_github(self):
        if self._github_busy:
            return
        if self._prompt_is_dirty():
            showWarning("Save or discard the current prompt draft before GitHub Load.")
            return
        if not self._audio_ready_for_library_transfer():
            return
        configured = self._github_configuration()
        if not configured:
            return
        settings, token = configured
        self._start_github_sync(
            lambda: load_from_github(settings, token),
            self._github_loaded)

    def _confirm_github_library_replace(self):
        message = (
            "Replace local AINotePro Library?\n\n"
            "This will replace all saved Easy and Advanced Text prompts and Audio Profiles\n"
            "with the GitHub Library snapshot.\n\n"
            "Local Library items that are not in GitHub will be removed.\n"
            "Save to GitHub first if you want to keep the current local Library.\n\n"
            "Continue?"
        )
        choice = QMessageBox.question(
            self,
            "Replace Local Library",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return choice == QMessageBox.StandardButton.Yes

    def _finish_github_library_replace(self, replaced):
        """Report the committed snapshot replacement independently of follow-up UI/mirror work."""
        followup_errors = []
        try:
            _write_json_file(PROMPT_FILE, replaced["prompts"]["easy"])
        except Exception as exc:
            followup_errors.append(
                f"Legacy prompt.json mirror was not updated: {exc}"
            )
        try:
            self._load_prompt_list()
            audio = self._audio_library_tab()
            if audio is not None and not audio.refresh_after_library_import():
                followup_errors.append(
                    "Audio tab could not refresh. Reopen AINotePro to load replaced Profiles."
                )
        except Exception as exc:
            followup_errors.append(
                f"Open editor could not refresh: {exc}. Reopen AINotePro."
            )
        result = "Local AINotePro Library was replaced with the GitHub snapshot."
        if followup_errors:
            showWarning(result + "\nThe main configuration is already saved.\n"
                        + "\n".join(followup_errors))
        else:
            showInfo(result)

    def _github_loaded(self, library):
        if self._advanced_closing:
            return
        try:
            snapshot = parse_bundle(library)
            if not snapshot["audio_profiles"]:
                raise ValueError("AINotePro library snapshot must contain at least one Audio Profile")
        except Exception as exc:
            showWarning(f"Could not replace the local AINotePro Library: {exc}")
            return
        if self._prompt_is_dirty():
            showWarning("The prompt editor has unsaved edits; GitHub Load was not applied.")
            return
        if not self._audio_ready_for_library_transfer():
            return
        if not self._confirm_github_library_replace():
            return
        if self._advanced_closing:
            return
        if self._prompt_is_dirty():
            showWarning("The prompt editor has unsaved edits; GitHub Load was not applied.")
            return
        if not self._audio_ready_for_library_transfer():
            return
        try:
            replaced = ConfigManager().replace_library_snapshot(snapshot)
        except Exception as exc:
            showWarning(f"Could not replace the local AINotePro Library: {exc}")
            return
        self._finish_github_library_replace(replaced)

    def _populate_service_combo(self, preferred_provider: Optional[str] = None) -> None:
        self._provider_switching = True
        try:
            self.service_combo.clear()
            for group, group_label in (("cloud", "Cloud"), ("local", "Local")):
                if self.service_combo.count():
                    self.service_combo.insertSeparator(self.service_combo.count())
                header_index = self.service_combo.count()
                self.service_combo.addItem(group_label, "")
                header = self.service_combo.model().item(header_index)
                if header is not None:
                    header.setEnabled(False)
                for key, (label, preset_group, *_rest) in sorted(
                    PROVIDER_PRESETS.items(), key=lambda item: item[1][0].casefold()
                ):
                    if preset_group == group:
                        self.service_combo.addItem(label, key)

            self.service_combo.insertSeparator(self.service_combo.count())
            custom_header_idx = self.service_combo.count()
            self.service_combo.addItem("Custom", "")
            custom_header = self.service_combo.model().item(custom_header_idx)
            if custom_header is not None:
                custom_header.setEnabled(False)

            try:
                endpoints = self.cfg.list_custom_endpoints(latest=True)
            except Exception:
                endpoints = self.cfg.list_custom_endpoints(latest=False)
            for eid, entry in sorted(
                endpoints.items(),
                key=lambda item: (str(item[1].get("name", "")).casefold(), item[0]),
            ):
                label = f"Custom · {entry.get('name', '')}"
                self.service_combo.addItem(label, custom_endpoint_provider_key(eid))
            self.service_combo.addItem("Custom Endpoint…", MANAGE_CUSTOM_ENDPOINTS_KEY)

            target = str(preferred_provider or "openai")
            if target == MANAGE_CUSTOM_ENDPOINTS_KEY:
                target = "openai"
            idx = self.service_combo.findData(target)
            if idx < 0:
                idx = self.service_combo.findData("openai")
            if idx >= 0:
                self.service_combo.setCurrentIndex(idx)
        finally:
            self._provider_switching = False

    # Provider config
    def _service_map(self) -> str:
        value = self.service_combo.currentData()
        return str(value) if value else ""

    @staticmethod
    def _valid_endpoint(value: str, *, required: bool) -> bool:
        if not value.strip(): return not required
        parsed = urlparse(value.strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)

    def _form_provider_config(self, provider_key: Optional[str] = None) -> Dict[str, Any]:
        model = self.model_combo.currentText().strip()
        key = provider_key if provider_key is not None else self._service_map()
        if isinstance(key, str) and key.startswith("custom_endpoint:"):
            saved = self.cfg.get_provider_config("text", key)
            api_format = str(saved.get("api_format", ""))
            if model and api_format != "anthropic_compatible":
                self._reasoning_by_model[model] = self.reasoning_combo.currentData() or "default"
            endpoint_id = key[len("custom_endpoint:"):] or None
            return {
                "name": str(saved.get("name", "")),
                "api_format": api_format,
                "base_url": str(saved.get("base_url", "")),
                "api_key": str(saved.get("api_key", "")),
                "model": model or str(saved.get("model", "")),
                "temperature": self._temperature_value(),
                "reasoning_by_model": dict(self._reasoning_by_model),
                "provider_key": key,
                "endpoint_id": endpoint_id,
                "is_custom_endpoint": True,
            }
        if model:
            self._reasoning_by_model[model] = self.reasoning_combo.currentData() or "default"
        # During a combo change the widget already exposes the new ID while
        # its editors still hold the previous provider's values.  Callers that
        # save or compare that previous form must pass its stable ID.
        displayed_chat = self.base_url_edit.text().strip()
        config = {
            # Keep historical routing unless the user actually changed the
            # displayed complete endpoint.
            "base_url": self._legacy_base_url or displayed_chat,
            "api_key": self.api_key_edit.text().strip(),
            "model": model,
            "temperature": self._temperature_value(),
            "reasoning_by_model": dict(self._reasoning_by_model),
            "provider_key": key,
        }
        if key in {"llama_cpp", "vllm"}:
            server = self._local_server_address(displayed_chat)
            config.update({"base_url": server, "chat_endpoint": local_chat_endpoint(server)})
        elif key == "ollama":
            config["base_url"] = self._local_server_address(displayed_chat)
        elif self._stored_chat_endpoint or displayed_chat != self._shown_chat_endpoint:
            config["chat_endpoint"] = displayed_chat
        return config

    def _current_provider_config(self, provider_key: Optional[str] = None) -> Dict[str, Any]:
        config = self._form_provider_config(provider_key=provider_key)
        state, _state_key = self.cfg.schema_model_state(config["provider_key"], config, config["model"])
        self._schema_config_unavailable = False
        config["json_schema_enabled"] = bool(state.get("enabled") and state.get("verified"))
        return config

    def _temperature_value(self) -> float:
        try:
            value = float(self.temperature_edit.text().strip())
        except Exception:
            value = 0.5
        return max(0.0, min(value, 2.0))

    def _save_current_provider_config(self, provider_key: Optional[str] = None) -> bool:
        pv = provider_key or self._active_provider or self._service_map()
        if not pv or pv == "__manage_custom_endpoints__":
            return True
        try:
            if isinstance(pv, str) and pv.startswith("custom_endpoint:"):
                if not self.cfg.get_provider_config("text", pv):
                    return True
                form_cfg = self._form_provider_config(provider_key=pv)
                config = {
                    "model": form_cfg.get("model", ""),
                    "temperature": form_cfg.get("temperature", 0.5),
                    "reasoning_by_model": form_cfg.get("reasoning_by_model", {}),
                }
            else:
                config = self._form_provider_config(provider_key=pv)
                config.pop("provider_key", None)
            if self.cfg.set_provider_config("text", pv, config):
                diagnostic_call(print, f"[AINotePro] Saved settings for Text/{pv}")
            return True
        except Exception:
            showWarning("Could not save Text provider settings.")
            return False

    def _model_selection_changed(self, *_, _out_config: Optional[Dict[str, Any]] = None):
        if self._loading_provider:
            return False if _out_config is not None else True
        new_model = self.model_combo.currentText().strip()
        if self._active_model != new_model:
            self._stop_schema_probe()
            was_schema_active = self._schema_probe_active
            self._schema_check_serial += 1
            self._schema_probe_active = False
            if was_schema_active:
                self._set_provider_controls_busy(False)
            self._invalidate_provider_action()
        if self._active_model and self._active_model != new_model:
            self._reasoning_by_model[self._active_model] = self.reasoning_combo.currentData() or "default"
        self._active_model = new_model
        self._loading_provider = True
        try:
            mode = self._reasoning_by_model.get(new_model, "default")
            index = self.reasoning_combo.findData(mode)
            self.reasoning_combo.setCurrentIndex(index if index >= 0 else self.reasoning_combo.findData("default"))
        finally:
            self._loading_provider = False
        form_cfg = self._form_provider_config()
        if not self._save_current_provider_config():
            return False
        try:
            state, _key = self.cfg.schema_model_state(self._service_map(), form_cfg, new_model)
        except Exception:
            self._schema_config_unavailable = True
            self.json_schema_checkbox.blockSignals(True)
            self.json_schema_checkbox.setChecked(False)
            self.json_schema_checkbox.blockSignals(False)
            showWarning("Could not read the saved JSON Schema setting.")
            return False
        self._schema_config_unavailable = False
        enabled = bool(state.get("enabled") and state.get("verified"))
        self.json_schema_checkbox.blockSignals(True)
        self.json_schema_checkbox.setChecked(enabled)
        self.json_schema_checkbox.blockSignals(False)
        if _out_config is not None:
            _out_config.update(form_cfg)
            _out_config["json_schema_enabled"] = enabled
        return True

    def _reasoning_selection_changed(self, *_):
        if not self._loading_provider:
            self._save_current_provider_config()

    def _json_schema_toggled(self, enabled: bool) -> None:
        if self._loading_provider:
            return
        if self._provider_action_active:
            self.json_schema_checkbox.blockSignals(True)
            self.json_schema_checkbox.setChecked(not enabled)
            self.json_schema_checkbox.blockSignals(False)
            showWarning("Wait for the current provider request to finish.")
            return
        try:
            cfg = self._form_provider_config()
            provider_key = self._service_map(); model = cfg.get("model", "")
        except Exception:
            self._schema_config_unavailable = True
            self.json_schema_checkbox.blockSignals(True)
            self.json_schema_checkbox.setChecked(False)
            self.json_schema_checkbox.blockSignals(False)
            showWarning("Could not read the saved JSON Schema setting.")
            return
        if not enabled:
            try:
                self.cfg.set_schema_model_state(provider_key, cfg, model, enabled=False, verified=False)
            except Exception:
                try:
                    state, _ = self.cfg.schema_model_state(provider_key, cfg, model)
                    checked = bool(state.get("enabled") and state.get("verified"))
                except Exception:
                    self._schema_config_unavailable = True
                    checked = False
                self.json_schema_checkbox.blockSignals(True)
                self.json_schema_checkbox.setChecked(checked)
                self.json_schema_checkbox.blockSignals(False)
                showWarning("Could not save JSON Schema setting.")
            return
        self.json_schema_checkbox.blockSignals(True); self.json_schema_checkbox.setChecked(False); self.json_schema_checkbox.blockSignals(False)
        self.json_schema_checkbox.setEnabled(False); self._schema_check_serial += 1; serial = self._schema_check_serial
        try:
            identity = self.cfg._schema_endpoint_identity(provider_key, cfg)
            generation = self.cfg.schema_generation()
        except Exception:
            self._schema_config_unavailable = True
            self.json_schema_checkbox.setEnabled(True)
            showWarning("Could not read the saved JSON Schema setting.")
            return
        self._schema_probe_gate = BatchRequestGate()
        probe_gate = self._schema_probe_gate
        self._schema_probe_active = True
        self._set_provider_controls_busy(True)
        cfg = {**cfg, "_debug_logging": bool(self.cfg.read_debug_logging())}
        token = "schema_test_" + uuid.uuid4().hex
        schema = {"type": "object", "properties": {"value": {"type": "string", "enum": [token]}}, "required": ["value"], "additionalProperties": False}
        def check():
            try:
                response = create_provider("text", provider_key, dict(cfg)).generate_response('Return {"value":"hello"}.', {**cfg, "json_schema": schema, "_request_gate": probe_gate})
            except ProviderRequestError as exc:
                return exc.category
            except Exception:
                return "probe-start-failed"
            def unique_pairs(items):
                result = {}
                for name, item in items:
                    if name in result:
                        raise ValueError("duplicate key")
                    result[name] = item
                return result
            try:
                value = json.loads(response.content, object_pairs_hook=unique_pairs,
                                   parse_constant=lambda _v: (_ for _ in ()).throw(ValueError("constant")))
                if not response.protocol_complete or response.finish not in {"normal", "unknown"}:
                    return "protocol-error"
                if not isinstance(value, dict) or set(value) != {"value"} or value["value"] != token:
                    return "constraint-validation"
            except (ValueError, TypeError, RecursionError):
                return "constraint-validation"
            return "ok"
        task = AsyncTask(check); self._schema_check_task = task
        _SCHEMA_CHECK_WORKERS.add(task)
        task.finished.connect(lambda t=task: _SCHEMA_CHECK_WORKERS.discard(t))
        def okay(value):
            if serial != self._schema_check_serial or self._advanced_closing: return
            try:
                if value != "ok":
                    messages = {"schema-unsupported": "The endpoint does not support JSON Schema.",
                                "auth": "Authentication or permission failed.",
                                "cancelled": "The check was cancelled before a request started.",
                                "protocol-error": "The streaming response was incomplete or invalid.",
                                "constraint-validation": "The model response did not satisfy the Schema constraint.",
                                "connect-timeout": "The connection timed out.", "read-timeout": "The response timed out.",
                                "network-error": "The network request failed.", "probe-start-failed": "The capability check could not start."}
                    showWarning(messages.get(value, "The model request failed.") + " JSON Schema remains Off.")
                    return
                latest = self._form_provider_config()
                if self._service_map() != provider_key or latest.get("model") != model: return
                self.cfg.confirm_schema_model_state(provider_key, latest, model, identity, generation)
                self.json_schema_checkbox.blockSignals(True); self.json_schema_checkbox.setChecked(True); self.json_schema_checkbox.blockSignals(False)
            except Exception:
                try:
                    err_cfg = self._form_provider_config()
                    state, _ = self.cfg.schema_model_state(provider_key, err_cfg, model)
                    self.json_schema_checkbox.blockSignals(True)
                    self.json_schema_checkbox.setChecked(bool(state.get("enabled") and state.get("verified")))
                    self.json_schema_checkbox.blockSignals(False)
                except Exception:
                    self._schema_config_unavailable = True
                showWarning("JSON Schema passed but could not be saved.")
            finally:
                self._schema_probe_active = False
                self._set_provider_controls_busy(False)
        def failed(_message):
            if serial == self._schema_check_serial and not self._advanced_closing:
                self._schema_probe_active = False
                self._set_provider_controls_busy(False); showWarning("The JSON Schema check could not start; it remains Off.")
        task.finished_ok.connect(okay); task.failed.connect(failed)
        try:
            task.start()
        except Exception:
            _SCHEMA_CHECK_WORKERS.discard(task)
            self._schema_probe_active = False
            self._set_provider_controls_busy(False)
            showWarning("The JSON Schema check could not start; it remains Off.")

    def _open_custom_endpoints_dialog(self, previous_provider: Optional[str]) -> None:
        if previous_provider and previous_provider != MANAGE_CUSTOM_ENDPOINTS_KEY:
            if not is_custom_endpoint_provider(previous_provider) or self.cfg.get_provider_config("text", previous_provider):
                self._save_current_provider_config(provider_key=previous_provider)
        active_eid = custom_endpoint_id_from_provider(previous_provider)
        dialog = CustomEndpointsDialog(self.cfg, active_endpoint_id=active_eid, parent=self)
        dialog.exec()

        target = "openai"
        if dialog.saved_endpoint_id and self.cfg.get_custom_endpoint(dialog.saved_endpoint_id, latest=True):
            target = custom_endpoint_provider_key(dialog.saved_endpoint_id)
        elif previous_provider and previous_provider != MANAGE_CUSTOM_ENDPOINTS_KEY:
            if not is_custom_endpoint_provider(previous_provider):
                target = previous_provider
            else:
                prev_eid = custom_endpoint_id_from_provider(previous_provider)
                if prev_eid and self.cfg.get_custom_endpoint(prev_eid, latest=True):
                    target = previous_provider

        self._active_provider = None
        self._populate_service_combo(preferred_provider=target)
        self._populate_provider_cfg()

    def _populate_provider_cfg(self, *_):
        if self._provider_switching:
            return
        pv = self._service_map()
        previous = self._active_provider
        if previous is not None and previous != pv:
            self._stop_schema_probe()
            was_schema_active = self._schema_probe_active
            self._schema_check_serial += 1
            self._schema_probe_active = False
            if was_schema_active:
                self._set_provider_controls_busy(False)
            self._invalidate_provider_action()
        if pv == MANAGE_CUSTOM_ENDPOINTS_KEY:
            self._open_custom_endpoints_dialog(previous)
            return
        if not pv:
            showWarning("The selected provider no longer exists.")
            return
        if previous is not None and previous != pv:
            if not self._save_current_provider_config(provider_key=previous):
                self._restore_provider_selection(previous)
                return
        self._loading_provider = True
        try:
            if is_custom_endpoint_provider(pv):
                cfg = self.cfg.get_provider_config("text", pv, latest=True)
                if not cfg:
                    self._loading_provider = False
                    self._active_provider = None
                    self._populate_service_combo(preferred_provider="openai")
                    self._populate_provider_cfg()
                    return
                self._legacy_base_url = str(cfg.get("base_url", ""))
                self._stored_chat_endpoint = ""
                self._shown_chat_endpoint = self._legacy_base_url
                self.endpoint_label.setText("<b>Base URL:</b>")
                self.base_url_edit.setText(self._legacy_base_url)
                self.base_url_edit.setPlaceholderText("https://api.example.com")
                self.base_url_edit.setReadOnly(True)
                self.api_key_edit.setText(cfg.get("api_key", ""))
                self.api_key_edit.setReadOnly(True)
                self.model_combo.setEditable(False)
                self.model_combo.clear()
                saved_model = str(cfg.get("model", ""))
                if saved_model:
                    self.model_combo.addItem(saved_model)
                    self.model_combo.setCurrentIndex(0)
                temp = cfg.get("temperature", 0.5)
                try:
                    temp = float(temp)
                except Exception:
                    temp = 0.5
                self.temperature_edit.setText(f"{temp:.2f}")
                stored = cfg.get("reasoning_by_model", {})
                self._reasoning_by_model = dict(stored) if isinstance(stored, dict) else {}
                self._active_model = saved_model.strip()
                if cfg.get("api_format") == ANTHROPIC_COMPATIBLE_FORMAT:
                    self.reasoning_combo.setCurrentIndex(self.reasoning_combo.findData("default"))
                else:
                    mode = self._reasoning_by_model.get(self._active_model, "default")
                    index = self.reasoning_combo.findData(mode)
                    self.reasoning_combo.setCurrentIndex(index if index >= 0 else self.reasoning_combo.findData("default"))
                schema_cfg = self._form_provider_config(pv)
                state, _key = self.cfg.schema_model_state(pv, schema_cfg, self._active_model)
                self.json_schema_checkbox.blockSignals(True)
                self.json_schema_checkbox.setChecked(bool(state.get("enabled") and state.get("verified")))
                self.json_schema_checkbox.blockSignals(False)
                self._apply_provider_capabilities(pv)
                self._active_provider = pv
            else:
                cfg = self.cfg.get_provider_config("text", pv)
                self._legacy_base_url = str(cfg.get("base_url", ""))
                self._stored_chat_endpoint = str(cfg.get("chat_endpoint", ""))
                if pv in {"llama_cpp", "vllm", "ollama"}:
                    shown_chat = self._local_server_address(self._stored_chat_endpoint or self._legacy_base_url)
                else:
                    shown_chat = self._stored_chat_endpoint or self._legacy_chat_endpoint(self._legacy_base_url)
                self._shown_chat_endpoint = shown_chat
                self.base_url_edit.setReadOnly(False)
                self.base_url_edit.setText(shown_chat)
                local = pv in {"llama_cpp", "vllm", "ollama"}
                self.endpoint_label.setText("<b>Server Address:</b>" if local else "<b>Chat Endpoint:</b>")
                self.base_url_edit.setPlaceholderText("http://server:port" if local else "https://api.example.com/v1/chat/completions")
                self.api_key_edit.setReadOnly(False)
                self.api_key_edit.setText(cfg.get("api_key", ""))
                if not self.model_combo.isEditable():
                    self.model_combo.setEditable(True)
                    line_edit = self.model_combo.lineEdit()
                    if line_edit is not None:
                        line_edit.editingFinished.connect(self._model_selection_changed)
                self.model_combo.setEditText(cfg.get("model", ""))
                temp = cfg.get("temperature", 0.5)
                try:
                    temp = float(temp)
                except Exception:
                    temp = 0.5
                self.temperature_edit.setText(f"{temp:.2f}")
                stored = cfg.get("reasoning_by_model", {})
                self._reasoning_by_model = dict(stored) if isinstance(stored, dict) else {}
                self._active_model = self.model_combo.currentText().strip()
                mode = self._reasoning_by_model.get(self._active_model, "default")
                index = self.reasoning_combo.findData(mode)
                self.reasoning_combo.setCurrentIndex(index if index >= 0 else self.reasoning_combo.findData("default"))
                schema_cfg = self._form_provider_config(pv)
                state, _key = self.cfg.schema_model_state(pv, schema_cfg, self._active_model)
                self.json_schema_checkbox.blockSignals(True)
                self.json_schema_checkbox.setChecked(bool(state.get("enabled") and state.get("verified")))
                self.json_schema_checkbox.blockSignals(False)
                self._apply_provider_capabilities(pv)
                self._active_provider = pv
        finally:
            self._loading_provider = False
        if previous is not None and previous != pv:
            if not self._save_current_provider_config(provider_key=pv):
                self._restore_provider_selection(previous)
                self._active_provider = None
                self._populate_provider_cfg()
                return
        try:
            self.cfg.set_active_provider("text", pv)
        except Exception as exc:
            showWarning(f"Could not select Text provider: {exc}")
            self._restore_provider_selection(previous or "")
            self._active_provider = None
            if previous:
                self._populate_provider_cfg()

    @staticmethod
    def _legacy_chat_endpoint(base: str) -> str:
        return legacy_chat_endpoint(base)

    def _restore_provider_selection(self, provider: str) -> None:
        self._provider_switching = True
        try:
            index = self.service_combo.findData(provider)
            if index >= 0:
                self.service_combo.setCurrentIndex(index)
        finally:
            self._provider_switching = False

    @staticmethod
    def _local_server_address(value: str) -> str:
        return normalize_local_server_address(value)

    def restore_current_provider_defaults(self) -> bool:
        pv = self._service_map()
        if pv not in PROVIDER_PRESETS:
            return False
        try:
            self.cfg.restore_provider_defaults(pv)
        except Exception:
            showWarning("Could not restore Default LLM settings. Existing values remain available.")
            return False
        self._populate_provider_cfg()
        return True

    def _endpoint_edited(self) -> None:
        pv = self._service_map()
        if is_custom_endpoint_provider(pv) or pv == MANAGE_CUSTOM_ENDPOINTS_KEY:
            return
        if not self._loading_provider:
            self._stop_schema_probe()
            was_schema_active = self._schema_probe_active
            self._schema_check_serial += 1
            self._schema_probe_active = False
            if was_schema_active:
                self._set_provider_controls_busy(False)
            self._invalidate_provider_action()
            saved = self._save_current_provider_config()
            pv = self._service_map()
            try:
                cfg = self.cfg.get_provider_config("text", pv, latest=True)
                state, _ = self.cfg.schema_model_state(pv, cfg, self.model_combo.currentText().strip())
            except Exception:
                self._schema_config_unavailable = True
                self.json_schema_checkbox.blockSignals(True)
                self.json_schema_checkbox.setChecked(False)
                self.json_schema_checkbox.blockSignals(False)
                showWarning("Could not read the saved Text provider settings; JSON Schema remains Off.")
                return
            self._schema_config_unavailable = False
            if not saved:
                endpoint = (cfg.get("base_url") if pv == "ollama" else cfg.get("chat_endpoint") or cfg.get("base_url")) or ""
                if pv in {"llama_cpp", "vllm", "ollama"}:
                    endpoint = self._local_server_address(endpoint)
                self.base_url_edit.setText(endpoint)
            self.json_schema_checkbox.blockSignals(True)
            self.json_schema_checkbox.setChecked(bool(state.get("enabled") and state.get("verified")))
            self.json_schema_checkbox.blockSignals(False)
        self._apply_provider_capabilities()

    def _apply_provider_capabilities(self, provider_key: Optional[str] = None) -> None:
        """Restore per-provider UI restrictions after load or a batch finishes."""
        pv = provider_key or self._active_provider or self._service_map()
        provider_cfg = self.cfg.get_provider_config("text", pv) if pv else {}
        is_custom = isinstance(pv, str) and pv.startswith("custom_endpoint:")
        is_anthropic_custom = is_custom and provider_cfg.get("api_format") == "anthropic_compatible"
        endpoint = provider_cfg.get("chat_endpoint") or provider_cfg.get("base_url") or ""
        if is_custom:
            models_ready = bool(str(provider_cfg.get("base_url", "")).strip())
        elif pv == "ollama":
            models_ready = bool(endpoint.strip())
        elif pv in NO_MODELS_ENDPOINT_PROVIDERS:
            models_ready = False
        else:
            if pv in {"llama_cpp", "vllm"}:
                chat = local_chat_endpoint(endpoint)
            elif "chat_endpoint" in provider_cfg:
                chat = provider_cfg["chat_endpoint"]
            else:
                chat = legacy_chat_endpoint(provider_cfg.get("base_url", ""))
            models_ready = bool(models_endpoint_from_chat(chat))
        controls_busy = (
            self._advanced_closing
            or self._generation_active
            or self._advanced_active
            or self._schema_probe_active
            or self._provider_action_active
        )
        if is_anthropic_custom:
            self.reasoning_combo.setToolTip(
                "Anthropic-compatible endpoints do not provide an AINotePro Reasoning override in this release."
            )
        else:
            self.reasoning_combo.setToolTip(
                "Per-model reasoning preference. Model Default sends no override. "
                "Unsupported server parameters are reported as request failures."
            )
        if not controls_busy:
            self.reasoning_combo.setEnabled(not is_anthropic_custom)
            self.refresh_button.setEnabled(models_ready)
        win = self.window() if hasattr(self, "window") else None
        restore = getattr(win, "restore_llm_button", None)
        if restore is not None:
            restore.setEnabled((not controls_busy) and (not is_custom) and bool(pv) and pv != "__manage_custom_endpoints__")
        self.refresh_button.setToolTip(
            "Model list is unavailable or its URL is ambiguous; enter a model manually."
            if not models_ready else ""
        )
        # Provider presets do not prove vision capability; let Easy users select
        # image input for their configured model and report explicit API errors.
        # Advanced hides OCR without discarding the Easy checkbox selection.
        self.image_checkbox.setEnabled(getattr(self, "_field_mode", "easy") == "easy")

    def _invalidate_provider_action(self) -> None:
        self._provider_action_serial += 1
        gate = self._provider_action_gate
        if gate is not None:
            gate.set()
        self._provider_action_gate = None
        if self._provider_action_active:
            self._provider_action_active = False
            self._set_provider_controls_busy(False)

    def _refresh_models(self) -> None:
        if self._advanced_closing:
            showWarning("This window is no longer connected to an active collection.")
            return
        if (self._generation_active
                or self._advanced_active
                or self._schema_probe_active
                or self._provider_action_active):
            showWarning("Wait for the current request to finish before refreshing models.")
            return
        # Commit a manually entered model before replacing the combo's items.
        if not self._model_selection_changed():
            return
        st = "text"; pv = self._service_map()
        cfg = dict(self._form_provider_config())
        if not pv or pv == "__manage_custom_endpoints__":
            showWarning("Select a provider before refreshing models."); return
        diagnostic_call(print, f"[AINotePro] Refresh models clicked. service={pv}")
        if pv in NO_MODELS_ENDPOINT_PROVIDERS:
            showWarning("This provider does not expose a compatible model list; enter the model manually.")
            return
        if not (cfg.get("chat_endpoint") or cfg.get("base_url")):
            showWarning("Configure a Chat Endpoint or server address before refreshing models.")
            return

        self._provider_action_serial += 1
        serial = self._provider_action_serial
        self._provider_action_gate = None
        self._provider_action_active = True
        self._set_provider_controls_busy(True)

        def work():
            return create_provider(st, pv, dict(cfg)).list_models(dict(cfg)) or []

        task = AsyncTask(work)
        _PROVIDER_ACTION_WORKERS.add(task)
        task.finished.connect(lambda t=task: _PROVIDER_ACTION_WORKERS.discard(t))

        def okay(models):
            if serial != self._provider_action_serial or self._advanced_closing:
                return
            self._provider_action_active = False
            self._provider_action_gate = None
            self._set_provider_controls_busy(False)
            models = models or []
            diagnostic_call(print, f"[AINotePro] Refresh fetched {len(models)} models.")
            if models:
                cur = self.model_combo.currentText()
                prev_loading = self._loading_provider
                self._loading_provider = True
                try:
                    self.model_combo.clear()
                    self.model_combo.addItems(models)
                    if cur:
                        i = self.model_combo.findText(cur)
                        if i >= 0:
                            self.model_combo.setCurrentIndex(i)
                        elif isinstance(pv, str) and pv.startswith("custom_endpoint:"):
                            self.model_combo.setCurrentIndex(0)
                        else:
                            self.model_combo.setEditText(cur)
                finally:
                    self._loading_provider = prev_loading
            if not models:
                showWarning("The Models Endpoint returned no models. Your manual Model was kept.")
            self._save_current_provider_config()

        def failed(err_text):
            if serial != self._provider_action_serial or self._advanced_closing:
                return
            self._provider_action_active = False
            self._provider_action_gate = None
            self._set_provider_controls_busy(False)
            msg = str(err_text or "")
            if "Cannot safely derive Models" in msg or "enter the model manually" in msg:
                diagnostic_call(print, "[AINotePro] Refresh models URL is ambiguous; use manual model ID.")
                showWarning("Cannot safely derive Models from this Chat Endpoint; enter the model manually.")
            else:
                diagnostic_call(print, "[AINotePro] Refresh models failed; see terminal diagnostics.")
                showWarning("Failed to fetch models; see terminal diagnostics.")

        task.finished_ok.connect(okay)
        task.failed.connect(failed)
        try:
            task.start()
        except Exception:
            _PROVIDER_ACTION_WORKERS.discard(task)
            self._provider_action_serial += 1
            self._provider_action_active = False
            self._provider_action_gate = None
            self._set_provider_controls_busy(False)
            showWarning("Failed to fetch models; see terminal diagnostics.")

    def _test_model(self) -> None:
        if self._advanced_closing:
            showWarning("This window is no longer connected to an active collection.")
            return
        if (self._generation_active
                or self._advanced_active
                or self._schema_probe_active
                or self._provider_action_active):
            showWarning("Wait for the current request to finish before checking the model.")
            return
        # Test the exact request settings, including the reasoning override.
        if not self._model_selection_changed():
            return
        cfg = dict(self._form_provider_config())
        if not self._service_map() or self._service_map() == "__manage_custom_endpoints__":
            showWarning("Select a provider before checking."); return
        model = cfg["model"]
        st = "text"; pv = self._service_map()
        cfg["_debug_logging"] = bool(self.cfg.read_debug_logging())
        gate = BatchRequestGate()
        cfg["_request_gate"] = gate

        self._provider_action_serial += 1
        serial = self._provider_action_serial
        self._provider_action_gate = gate
        self._provider_action_active = True
        self._set_provider_controls_busy(True)

        diagnostic_call(print, f"[AINotePro] Check clicked. service={pv}, model={model}")

        def work():
            return create_provider(st, pv, dict(cfg)).generate("hello", dict(cfg))

        task = AsyncTask(work)
        _PROVIDER_ACTION_WORKERS.add(task)
        task.finished.connect(lambda t=task: _PROVIDER_ACTION_WORKERS.discard(t))

        def okay(content):
            if serial != self._provider_action_serial or self._advanced_closing:
                return
            self._provider_action_active = False
            self._provider_action_gate = None
            self._set_provider_controls_busy(False)
            text = content or ""
            diagnostic_call(print, "[AINotePro] Check OK. Got response length:", len(text))
            self._save_current_provider_config()
            showInfo(f"Test result:\n{text[:200]}")

        def failed(_message):
            if serial != self._provider_action_serial or self._advanced_closing:
                return
            self._provider_action_active = False
            self._provider_action_gate = None
            self._set_provider_controls_busy(False)
            diagnostic_call(print, "[AINotePro] Check failed; see terminal diagnostics.")
            showWarning("Test failed; see terminal diagnostics.")

        task.finished_ok.connect(okay)
        task.failed.connect(failed)
        try:
            task.start()
        except Exception:
            _PROVIDER_ACTION_WORKERS.discard(task)
            self._provider_action_serial += 1
            gate.set()
            self._provider_action_gate = None
            self._provider_action_active = False
            self._set_provider_controls_busy(False)
            showWarning("Test failed; see terminal diagnostics.")

    # Public slot called by parent dialog
    def on_generate_text(self) -> None:
        if self._advanced_closing:
            showWarning("This window is no longer connected to an active collection.")
            return
        if getattr(self, "_schema_config_unavailable", False):
            try:
                recovered = self._current_provider_config()
                self._schema_config_unavailable = False
                self.json_schema_checkbox.blockSignals(True)
                self.json_schema_checkbox.setChecked(bool(recovered.get("json_schema_enabled")))
                self.json_schema_checkbox.blockSignals(False)
            except Exception:
                showWarning("Saved provider settings are unavailable; restore the configuration before generating.")
                return
        if not self._collection_hooks_available:
            showWarning("Collection lifecycle protection is unavailable; text generation cannot safely write results.")
            return
        if self._generation_active:
            showWarning("Text generation is already running; wait for its current request to finish.")
            return
        if self._schema_probe_active:
            showWarning("Wait for the JSON Schema capability check to finish.")
            return
        if self._provider_action_active:
            showWarning("Wait for the current provider request to finish.")
            return
        if self._advanced_active:
            showWarning("Advanced generation is already running.")
            return
        if self._field_mode == "advanced":
            self._start_advanced_generation()
            return
        note_ids = self._selected_note_ids()
        if not note_ids:
            showWarning("No notes selected."); return

        model = self.model_combo.currentText().strip(); temp = self._temperature_value()
        prompt_tpl = self.prompt_edit.toPlainText().strip()
        src = self.source_field_combo.currentText(); dst = self.destination_field_combo.currentText()
        if not prompt_tpl:
            showWarning("Prompt Preview is empty."); return
        if not src or not dst:
            showWarning("Source/Destination field is not set."); return
        try:
            validate_batch_note_types(note_ids, mw.col.get_note, (src, dst))
        except ValueError as exc:
            showWarning(str(exc)); return
        if not self._confirm_write_risk(note_ids, src, dst):
            return

        # Save the chosen model and form settings first, then read authoritative Schema state once.
        request_cfg: Dict[str, Any] = {}
        if not self._model_selection_changed(_out_config=request_cfg):
            return
        self.json_schema_checkbox.blockSignals(True)
        self.json_schema_checkbox.setChecked(bool(request_cfg.get("json_schema_enabled")))
        self.json_schema_checkbox.blockSignals(False)
        if request_cfg.get("json_schema_enabled"):
            request_cfg["json_schema"] = {"type": "object", "properties": {"content": {"type": "string"}}, "required": ["content"], "additionalProperties": False}
            prompt_tpl += "\nReturn only a JSON object with exactly one string field named content."
        request_cfg["_debug_logging"] = bool(self.cfg.read_debug_logging())
        pv = self._service_map()
        endpoint_val = request_cfg.get("chat_endpoint") or request_cfg.get("base_url", "")
        if not pv or pv == MANAGE_CUSTOM_ENDPOINTS_KEY or not model:
            showWarning("Provider Chat Endpoint and Model are required."); return
        if is_custom_endpoint_provider(pv):
            try:
                validate_custom_base_url(endpoint_val)
            except ValueError:
                showWarning("Provider Chat Endpoint and Model are required."); return
        elif not self._valid_endpoint(endpoint_val, required=True):
            showWarning("Provider Chat Endpoint and Model are required."); return
        st = "text"; provider = create_provider(st, pv, dict(request_cfg))
        batch_started = time.perf_counter()
        preparation_failures = []
        generation_mode = "text"
        # Prepare OCR inputs on the main thread, then use the same background
        # sequential worker and request gate as normal Easy generation.
        if self.image_checkbox and self.image_checkbox.isChecked():
            import os
            items = []
            media_obj = getattr(mw.col, "media", None)
            media_dir_fn = getattr(media_obj, "dir", None)
            self._frozen_ocr_media_root = os.path.realpath(media_dir_fn()) if callable(media_dir_fn) else None
            try:
                for nid in note_ids:
                    note = mw.col.get_note(nid)
                    if src not in note:
                        preparation_failures.append(f"Note {nid}: source field is missing")
                        continue
                    src_text = (note[src] or "").strip()
                    image_ref, image_error = self._extract_image_reference(src_text)
                    if image_ref:
                        prompt_text = self._html_to_prompt_text(src_text)
                        prompt = prompt_tpl.replace("{Source Field}", prompt_text).replace("{Source}", prompt_text)
                        items.append((nid, (image_ref, prompt)))
                    else:
                        preparation_failures.append(f"Note {nid}: {image_error or 'No image found in source field'}")
            finally:
                self._frozen_ocr_media_root = None
            generation_mode = "ocr"
        else:
            items: list[tuple[int, str]] = []
            for nid in note_ids:
                note = mw.col.get_note(nid)
                if src not in note:
                    preparation_failures.append(f"Note {nid}: source field is missing")
                    continue
                user_text = (note[src] or "").strip()
                if user_text:
                    items.append((nid, user_text))
                else:
                    preparation_failures.append(f"Note {nid}: source field is empty")

        if not items:
            detail = "\n".join(preparation_failures[:8])
            showWarning(f"No valid source text or image to process. Skipped/failed: {len(preparation_failures)}." + ("\n\n" + detail if detail else ""))
            return

        # Run generation in a background thread with a progress dialog for all providers
        progress = QProgressDialog("Generating content...", "Cancel", 0, len(items), self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0) # Show immediately
        progress.setValue(0)

        # Setup worker and thread for all providers
        self._generation_run_id += 1
        run_id = self._generation_run_id
        settled = False
        self.thread = QThread()
        params = {
            "items": items,
            "provider": provider,
            "prompt_tpl": prompt_tpl,
            "dst": dst,
            "provider_name": pv,
            "base_cfg": dict(request_cfg),
            "mode": generation_mode,
            "gate": BatchRequestGate(),
            "collection": mw.col,
        }
        self.worker = GenerationWorker(params)
        self.worker.moveToThread(self.thread)
        pair = (self.thread, self.worker)
        _ADVANCED_THREADS.add(pair)
        self.thread.finished.connect(lambda _pair=pair: _ADVANCED_THREADS.discard(_pair))

        # Connect signals
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.worker.progressUpdated.connect(progress.setValue)
        def apply_result(payload):
            if run_id == self._generation_run_id and not settled and not self._advanced_closing:
                self._apply_generated_text_result(payload)
        self.worker.resultReady.connect(apply_result)
        self._generation_gate = params["gate"]
        def cancel_easy():
            params["gate"].set()
            progress.setLabelText("Cancelling: waiting for the current request to finish…")
            progress.show()
        progress.canceled.connect(cancel_easy)

        def on_finish(message):
            nonlocal settled
            if settled or run_id != self._generation_run_id:
                return
            settled = True
            if self._advanced_closing:
                self._generation_active = False
                return
            progress.setValue(len(items))
            try:
                mw.reset()
            except Exception:
                pass
            summary = f"{message} Selected {len(note_ids)} notes; updated {self._generation_update_count}."
            if self._generation_failure_count:
                summary += f"\n\nSkipped/failed: {self._generation_failure_count}"
                if self._generation_failures:
                    summary += "\n" + "\n".join(self._generation_failures[:5])
            unsent = max(0, len(items) - self._generation_result_count)
            if unsent:
                summary += f"\nNot sent: {unsent}."
            diagnostic_call(print, f"[AINotePro] Text batch complete provider={pv} successful_writes={self._generation_update_count} "
                  f"failed={self._generation_failure_count} not_sent={unsent} "
                  f"total_ms={(time.perf_counter() - batch_started) * 1000:.1f}")
            self._generation_active = False
            self._set_provider_controls_busy(False)
            showInfo(summary)

        self.worker.finished.connect(on_finish)
        self._set_provider_controls_busy(True)

        # Start the thread
        self._generation_update_count = 0
        self._generation_success_count = 0
        self._generation_result_count = 0
        self._generation_failure_count = len(preparation_failures)
        self._generation_failures = preparation_failures
        self._generation_collection = params["collection"]
        self._generation_active = True
        self.thread.start()

    def _start_advanced_generation(self) -> None:
        """Complete all local checks before constructing a provider request."""
        if self._advanced_active:
            showWarning("Advanced generation is already running.")
            return
        if self._provider_action_active:
            showWarning("Wait for the current provider request to finish.")
            return
        note_ids = list(dict.fromkeys(self._selected_note_ids()))
        if not note_ids:
            showWarning("No notes selected.")
            return
        if not self._advanced_field_definition_is_current(note_ids):
            if self._load_note_fields():
                showWarning("Selected Note Type fields changed. Field choices were refreshed; "
                            "review selections and Prompt before generating.")
            else:
                showWarning("Field refresh was cancelled or failed; the existing draft and selections were kept.")
            return
        sources = self.advanced_source_fields.selected_fields()
        destinations = self.advanced_destination_fields.selected_fields()
        prompt = self.prompt_edit.toPlainText()
        invalid_fields = (
            [f"Source: {name}" for name in sorted(self._advanced_invalid_source_fields)] +
            [f"Destination: {name}" for name in sorted(self._advanced_invalid_destination_fields)]
        )
        if invalid_fields:
            showWarning("Selected Advanced fields remain unresolved: "
                        + ", ".join(invalid_fields)
                        + ". Uncheck unavailable items in Source/Destination Fields before generating.")
            return
        if not self._commit_batch_size():
            return
        batch_size = self._saved_batch_size
        if not prompt.strip():
            showWarning("Prompt Preview is empty.")
            return
        records = []
        try:
            for note_id in note_ids:
                note = mw.col.get_note(note_id)
                note_type = note.note_type()
                field_names = [field["name"] for field in note_type["flds"]]
                records.append({
                    "note_id": int(note_id),
                    "note_type_id": int(note_type["id"]),
                    "field_names": field_names,
                    "raw_values": {name: note[name] for name in field_names if name in note},
                })
            parsed, snapshots = preflight_requests(records, sources, destinations, prompt,
                                                   records[0]["field_names"])
        except Exception as exc:
            # Zero provider calls, writes, or config saves.
            showWarning(str(exc))
            return
        overwrites = [f"Note {snapshot.note_id}: {name}" for snapshot in snapshots
                      for name in destinations if snapshot.raw_values[name].strip()]
        if overwrites:
            preview = "\n".join(overwrites[:12])
            if len(overwrites) > 12:
                preview += f"\n…and {len(overwrites) - 12} more"
            answer = QMessageBox.question(
                self, "Confirm Advanced overwrite",
                "The following target fields contain existing content and will be replaced:\n\n"
                + preview + "\n\nContinue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            request_cfg = self._current_provider_config()
        except Exception:
            self._schema_config_unavailable = True
            showWarning("Could not read the saved JSON Schema setting.")
            return
        self.json_schema_checkbox.blockSignals(True)
        self.json_schema_checkbox.setChecked(bool(request_cfg.get("json_schema_enabled")))
        self.json_schema_checkbox.blockSignals(False)
        pv = self._service_map()
        endpoint_val = request_cfg.get("chat_endpoint") or request_cfg.get("base_url", "")
        if not pv or pv == MANAGE_CUSTOM_ENDPOINTS_KEY or not request_cfg["model"]:
            showWarning("Provider Chat Endpoint and Model are required.")
            return
        if is_custom_endpoint_provider(pv):
            try:
                validate_custom_base_url(endpoint_val)
            except ValueError:
                showWarning("Provider Chat Endpoint and Model are required.")
                return
        elif not self._valid_endpoint(endpoint_val, required=True):
            showWarning("Provider Chat Endpoint and Model are required.")
            return
        request_cfg["preserve_output"] = True
        request_cfg["json_schema_enabled"] = bool(request_cfg.get("json_schema_enabled", False))
        request_cfg["_debug_logging"] = bool(self.cfg.read_debug_logging())
        self._advanced_provider_key = self._service_map()
        self._advanced_provider_config = dict(request_cfg)
        self._advanced_cancel = BatchRequestGate()
        self._advanced_write_safety = threading.Event()
        self._advanced_run_id += 1
        run_id = self._advanced_run_id
        self._advanced_active = True
        self._advanced_ui_finished = False
        self._advanced_sources = tuple(sources)
        self._advanced_destinations = tuple(destinations)
        self._advanced_results = []
        self._advanced_phase = "GENERATING"
        self._advanced_ledger = AdvancedBatchLedger.for_notes(snapshot.note_id for snapshot in snapshots)
        self._advanced_collection = mw.col
        self._advanced_started_at = time.perf_counter()
        self._set_advanced_ui_busy(True)
        self._advanced_progress = QProgressDialog("Generating structured responses…", "Cancel", 0,
                                                  len(snapshots), self)
        self._advanced_progress.setWindowModality(Qt.WindowModality.WindowModal)
        self._advanced_progress.setMinimumDuration(0)
        self._advanced_progress.setAutoClose(False)
        self._advanced_progress.setAutoReset(False)
        self._advanced_progress.canceled.connect(self._cancel_advanced)
        self._advanced_thread = QThread()
        self._advanced_worker = AdvancedGenerationWorker(
            run_id, [AdvancedRequest(snapshot, prompt) for snapshot in snapshots], parsed,
            create_provider("text", self._service_map(), dict(request_cfg)), dict(request_cfg), self._advanced_cancel,
            batch_size)
        self._advanced_worker.moveToThread(self._advanced_thread)
        self._advanced_thread.started.connect(self._advanced_worker.run)
        self._advanced_worker.progressUpdated.connect(self._update_advanced_progress)
        thread = self._advanced_thread
        worker = self._advanced_worker
        pair = (thread, worker)
        _ADVANCED_THREADS.add(pair)
        thread.finished.connect(lambda _pair=pair: _ADVANCED_THREADS.discard(_pair))
        self._advanced_worker.finished.connect(lambda _payload, worker_thread=thread: worker_thread.quit())
        self._advanced_worker.finished.connect(self._advanced_worker.deleteLater)
        self._advanced_thread.finished.connect(self._advanced_thread.deleteLater)
        self._advanced_worker.finished.connect(self._finish_advanced_requests)
        self._advanced_thread.start()

    def _cancel_advanced(self) -> None:
        self._advanced_cancel.set()
        progress = getattr(self, "_advanced_progress", None)
        if progress is not None and not self._advanced_closing:
            if self._advanced_phase == "GENERATING":
                progress.setLabelText("Stopping subsequent requests; waiting for the current request to finish…")
            else:
                progress.setLabelText("Requests stopped; safely committing validated results…")
            progress.show()

    def _stop_schema_probe(self) -> None:
        gate = getattr(self, "_schema_probe_gate", None)
        if gate is not None:
            gate.set()

    def _abandon_advanced_task(self, *_args) -> None:
        """Detach callbacks before Qt can destroy this tab or its parent."""
        self._advanced_closing = True
        self._advanced_cancel.set()
        self._advanced_write_safety.set()
        self._stop_schema_probe()
        self._invalidate_provider_action()
        gate = getattr(self, "_generation_gate", None)
        if gate is not None:
            gate.set()

    def _update_advanced_progress(self, payload) -> None:
        run_id, accepted_count, _request_count = payload
        if (run_id != self._advanced_run_id or self._advanced_closing
                or self._advanced_cancel.is_set() or self._advanced_phase != "GENERATING"):
            return
        progress = getattr(self, "_advanced_progress", None)
        if progress is not None:
            progress.setValue(accepted_count)

    def _finish_advanced_requests(self, payload) -> None:
        run_id, batch_result = payload
        if run_id != self._advanced_run_id or self._advanced_phase != "GENERATING":
            return
        self._advanced_phase = "FINALIZING"
        if self._advanced_closing or not self.isVisible():
            self._advanced_write_safety.set()
        if not self._advanced_closing:
            self._advanced_progress.setLabelText("Committing validated results…")
        coordinator = AdvancedCommitCoordinator(
            run_id, batch_result, self._advanced_ledger,
            self._advanced_sources, self._advanced_destinations,
            self._advanced_cancel, write_safety_stop=self._advanced_write_safety, tab=self,
            expected_collection=getattr(self, "_advanced_collection", None),
        )
        self._advanced_coordinator = coordinator
        coordinator.start()
        if coordinator.phase == "COMMITTING":
            self._advanced_phase = "COMMITTING"

    def _advanced_coordinator_settled(self, coordinator, message: str) -> None:
        if (self._advanced_coordinator is not coordinator or
                coordinator.run_id != self._advanced_run_id):
            return
        self._advanced_phase = "SETTLED"
        self._finish_advanced_ui(message)

    def _finish_advanced_ui(self, message: str) -> None:
        if self._advanced_ui_finished:
            return
        self._advanced_ui_finished = True
        self._advanced_active = False
        ledger = getattr(self, "_advanced_ledger", None)
        if ledger is not None:
            cancelled = ledger.count("cancelled")
            unexecuted = ledger.count("not-started") + ledger.count("not-submitted")
            failed = sum(count for status, count in
                         ((status, ledger.count(status)) for status in set(ledger.states.values()))
                         if status not in {"updated", "cancelled", "not-started", "not-submitted"})
            diagnostic_call(print, f"[AINotePro] Advanced batch complete provider={getattr(self, '_advanced_provider_key', '')} "
                  f"successful_writes={ledger.count('updated')} failed={failed} cancelled={cancelled} "
                  f"unexecuted={unexecuted} total_ms={(time.perf_counter() - getattr(self, '_advanced_started_at', time.perf_counter())) * 1000:.1f}")
        if self._advanced_closing:
            return
        try:
            if getattr(self, "_advanced_progress", None) is not None:
                self._advanced_progress.close()
            self._set_advanced_ui_busy(False)
        except RuntimeError:
            return
        if not self._advanced_closing and self.isVisible():
            showInfo(message)

    def _set_advanced_ui_busy(self, busy: bool) -> None:
        widgets = (self.field_mode_combo, self.advanced_source_fields,
                   self.advanced_destination_fields, self.batch_size_combo, self.prompt_edit, self.prompt_list_combo,
                   self.prompt_search_edit, self.new_button, self.save_button,
                   self.save_as_button, self.delete_button, self.import_button,
                   self.export_button, self.github_save_button, self.github_load_button,
                   self.github_settings_button)
        for widget in widgets:
            widget.setEnabled(not busy)
        self._set_provider_controls_busy(busy)
        if not busy:
            self._update_invalid_field_resolver()
            self._update_prompt_actions()
            for button in (self.github_save_button, self.github_load_button,
                           self.github_settings_button):
                button.setEnabled(not self._github_busy)

    def _set_provider_controls_busy(self, busy: bool) -> None:
        if not busy and (
            self._advanced_closing
            or self._generation_active
            or self._advanced_active
            or self._schema_probe_active
            or self._provider_action_active
        ):
            return
        widgets = (self.service_combo, self.base_url_edit, self.api_key_edit,
                   self.model_combo, self.temperature_edit, self.reasoning_combo,
                   self.refresh_button, self.test_button)
        schema_control = getattr(self, "json_schema_checkbox", None)
        if schema_control is not None:
            widgets = widgets + (schema_control,)
        for widget in widgets:
            widget.setEnabled(not busy)
        generate = getattr(self.window(), "generate_button", None)
        if generate is not None:
            generate.setEnabled(not busy)
        restore = getattr(self.window(), "restore_llm_button", None)
        if restore is not None:
            restore.setEnabled(not busy)
        if not busy:
            self._apply_provider_capabilities()

    def closeEvent(self, event) -> None:
        if not self._advanced_closing and not self.prepare_close():
            event.ignore()
            return
        super().closeEvent(event)

    def can_close(self) -> bool:
        """Resolve an unsaved Prompt draft before closing."""
        return self._confirm_leave_prompt()

    def confirm_public_recipe_import(self) -> bool:
        """Resolve an unsaved Text prompt draft before importing a public recipe."""
        if not self._prompt_is_dirty():
            return True
        if not self._confirm_leave_prompt():
            return False
        if self._prompt_is_dirty():
            # User chose Discard: clear dirty draft state without switching tabs.
            self._new_prompt_name = None
            if self._active_prompt_name is not None:
                self.prompt_edit.setPlainText(self._saved_prompt_text)
            self._restore_prompt_selector()
            self._update_prompt_actions()
        return True

    def refresh_after_public_recipe_import(self, result) -> list[str]:
        """Refresh Text prompt selector after a committed public recipe import."""
        warnings: list[str] = []
        if getattr(result, "mode", None) == "easy" and getattr(result, "changed", False):
            try:
                _write_json_file(PROMPT_FILE, result.prompts)
            except Exception as exc:
                warnings.append(f"Legacy prompt.json mirror was not updated: {exc}")
        if getattr(result, "mode", None) == self._field_mode and getattr(result, "changed", False):
            try:
                prompts, self._prompt_digest = self.cfg.prompt_snapshot(self._field_mode)
                self.all_prompts = dict(prompts)
                if self._field_mode == "easy":
                    self.all_prompts.setdefault("Default", DEFAULT_PROMPTS["Default"])
                else:
                    self.all_prompts["Default"] = default_prompt(
                        self.advanced_source_fields.selected_fields(),
                        self.advanced_destination_fields.selected_fields(),
                    )
                self._filter_prompts(
                    preferred_name=self._active_prompt_name,
                    load_selected=False,
                )
            except Exception as exc:
                warnings.append(
                    f"Open Text prompt selector could not refresh: {exc}. Reopen AINotePro."
                )
        return warnings

    def prepare_close(self, *, confirmed: bool = False) -> bool:
        """Cancel Advanced callbacks immediately before this tab is destroyed."""
        if not confirmed and not self.can_close():
            return False
        self._abandon_advanced_task()
        return True

    # Helpers
    def _confirm_write_risk(self, note_ids: list[int], src: str, dst: str) -> bool:
        risky = []
        if src == dst:
            risky.append("The source and destination fields are the same.")
        if len(note_ids) > 1:
            risky.append(f"This will update {len(note_ids)} selected notes.")
        if not risky:
            return True
        message = "\n".join(risky) + "\n\nContinue?"
        return QMessageBox.question(
            self,
            "Confirm AINotePro generation",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def _is_generation_failure(self, result: Any) -> bool:
        result_text = str(result or "").strip()
        return not result_text or result_text.startswith("[Error]") or result_text == "[Cancelled]"

    def _apply_generated_text_result(self, payload) -> None:
        nid, dst, result = payload
        self._generation_result_count = getattr(self, "_generation_result_count", 0) + 1
        try:
            if (self._advanced_closing or mw.col is None
                    or (hasattr(mw.col, "db") and mw.col.db is None)
                    or mw.col is not getattr(self, "_generation_collection", mw.col)):
                self._generation_failure_count += 1
                self._generation_failures.append(f"Note {nid}: collection changed; result was not written")
                return
            if self._is_generation_failure(result):
                self._generation_failure_count += 1
                result_text = str(result or "").strip() or "empty response"
                self._generation_failures.append(f"Note {nid}: {result_text}")
                diagnostic_call(print, f"[AINotePro] Skipped note {nid}; generation returned no usable content.")
                return
            editor_note = self._editor_note_for_id(nid)
            note = editor_note or mw.col.get_note(nid)
            update_field_content(note, dst, result)
            self._generation_update_count += 1
            self._generation_success_count += 1
            diagnostic_call(print, f"[AINotePro] Updated note {nid} field '{dst}' on main thread.")
            diagnostic_call(self._refresh_editor_note, nid)
        except Exception as e:
            self._generation_failure_count += 1
            self._generation_failures.append(f"Note {nid}: write failed")
            diagnostic_call(print, f"[AINotePro] Failed to update note {nid} field '{dst}'.")

    def _editor_note_for_id(self, nid: int):
        editor = self.editor
        if editor is None and self.browser is not None:
            editor = getattr(self.browser, "editor", None)
        note = getattr(editor, "note", None) if editor is not None else None
        if note is None:
            return None
        note_id = getattr(note, "id", None)
        if callable(note_id):
            note_id = note_id()
        return note if int(note_id or 0) == int(nid) else None

    def _refresh_editor_note(self, nid: int) -> None:
        editor = self.editor
        if editor is None and self.browser is not None:
            editor = getattr(self.browser, "editor", None)
        if editor is None or self._editor_note_for_id(nid) is None:
            return
        for method_name in ("loadNoteKeepingFocus", "loadNote"):
            method = getattr(editor, method_name, None)
            if callable(method):
                try:
                    method()
                except TypeError:
                    try:
                        method(focusTo=None)
                    except Exception:
                        pass
                except Exception:
                    pass
                return

    def _html_to_prompt_text(self, html_content: str) -> str:
        text = re.sub(r"<img\b[^>]*>", "", html_content or "", flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
        text = unescape(text)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    def _extract_image_reference(self, html_content: str) -> tuple[Any, Optional[str]]:
        """Statically validate and return an image descriptor or inline data URI."""
        m = re.search(r"<img\b[^>]*\bsrc\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", html_content or "", re.IGNORECASE)
        if not m:
            return None, "No <img src=...> tag found in source field"

        raw_match = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
        raw_src = unescape((raw_match or "").strip())
        if not raw_src:
            return None, "Image tag has an empty src attribute"
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_src):
            return None, "Refusing to read an invalid image path"

        if raw_src.startswith("data:image/"):
            return raw_src, None

        if raw_src.startswith("\\\\") or raw_src.startswith("//") or raw_src.startswith("/\\\\"):
            return None, "Refusing to read an unsafe image path"

        parsed = urlparse(raw_src)
        if parsed.scheme in ("http", "https"):
            return None, (
                "Remote image URLs are not supported for privacy and security. "
                "Please download the image and add it to Anki media first."
            )
        if parsed.scheme and parsed.scheme != "file" and not (
            os.name == "nt" and len(parsed.scheme) == 1 and parsed.scheme.isalpha()
        ):
            return None, "Unsupported image URL scheme"

        media_dir = self._frozen_ocr_media_root or os.path.realpath(mw.col.media.dir())
        if parsed.scheme == "file":
            if parsed.netloc and parsed.netloc.lower() != "localhost":
                return None, "Refusing to read an image outside the Anki media folder"
            path = unquote(parsed.path)
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
                return None, "Refusing to read an invalid image path"
            if path.startswith("\\\\") or path.startswith("//") or path.startswith("/\\\\"):
                return None, "Refusing to read an unsafe image path"
            if os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
                path = path[1:]
            if path.startswith("\\\\?\\") or path.startswith("\\\\.\\"):
                return None, "Refusing to read an unsafe image path"
        else:
            src = unquote(raw_src.split("?", 1)[0].split("#", 1)[0])
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in src):
                return None, "Refusing to read an invalid image path"
            if src.startswith("\\\\") or src.startswith("//") or src.startswith("\\"):
                return None, "Refusing to read an unsafe image path"
            src = src.lstrip("/")
            if src.startswith("\\\\") or src.startswith("\\"):
                return None, "Refusing to read an unsafe image path"
            if os.name == "nt" and (len(src) >= 2 and src[1] == ":" or os.path.splitdrive(src)[0]):
                return None, "Refusing to read an image outside the Anki media folder"
            path = os.path.join(media_dir, src)

        if any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
            return None, "Refusing to read an invalid image path"
        real_path = os.path.realpath(path)
        try:
            is_media_file = os.path.commonpath([media_dir, real_path]) == media_dir and real_path != media_dir
        except ValueError:
            is_media_file = False
        if not is_media_file:
            return None, "Refusing to read an image outside the Anki media folder"

        return {
            "kind": "local_media_image",
            "media_root": media_dir,
            "raw_src": raw_src,
            "candidate_path": path,
        }, None

    def save_settings(self) -> bool:
        """Persist Text settings on dialog close, including model and reasoning."""
        try:
            return bool(self._model_selection_changed())
        except Exception as exc:
            showWarning(f"Could not save Text provider settings: {exc}")
            return False
