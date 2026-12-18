"""Modal management dialog for Custom Text Endpoints."""
from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import urlunsplit

from aqt.qt import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    Qt,
)
from aqt.utils import showInfo, showWarning

from ..config.manager import ConfigManager
from ..core.async_task import AsyncTask
from ..core.endpoint_urls import (
    ANTHROPIC_COMPATIBLE_FORMAT,
    OPENAI_COMPATIBLE_FORMAT,
    custom_endpoint_provider_key,
    normalize_custom_base_url,
    validate_custom_base_url,
)
from ..services.provider_factory import create_provider

_CUSTOM_ENDPOINT_WORKERS = set()
_PREVIEW_PROVIDER_KEY = "custom_endpoint:00000000-0000-4000-8000-000000000000"


class CustomEndpointsDialog(QDialog):
    """Manage saved Custom Text Endpoints outside the main Text tab."""

    def __init__(
        self,
        cfg: ConfigManager,
        active_endpoint_id: Optional[str] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self._active_endpoint_id = active_endpoint_id
        self._endpoints: Dict[str, Dict[str, Any]] = {}
        self._mode = "idle"  # "idle" | "add" | "edit"
        self._editing_id: Optional[str] = None
        self._saved_base_url = ""
        self._saved_api_format = OPENAI_COMPATIBLE_FORMAT
        self._saved_model = ""
        self._models_valid = False
        self._busy = False
        self._closing = False
        self._loading_ui = False
        self._refresh_serial = 0
        self.saved_endpoint_id: Optional[str] = None
        self.deleted_active_endpoint = False

        self.setWindowTitle("Manage Custom Text Endpoints")
        self.setMinimumWidth(680)
        self._build_ui()
        self._load_endpoints(select_id=active_endpoint_id)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        main_row = QHBoxLayout()

        left_col = QVBoxLayout()
        left_col.addWidget(QLabel("<b>Saved Endpoints</b>"))
        self.endpoint_list = QListWidget()
        self.endpoint_list.setMinimumWidth(220)
        self.endpoint_list.currentItemChanged.connect(self._on_list_selection_changed)
        left_col.addWidget(self.endpoint_list, 1)

        list_btns = QHBoxLayout()
        self.add_button = QPushButton("Add")
        self.edit_button = QPushButton("Edit")
        self.delete_button = QPushButton("Delete")
        self.add_button.clicked.connect(self._on_add)
        self.edit_button.clicked.connect(self._on_edit)
        self.delete_button.clicked.connect(self._on_delete)
        list_btns.addWidget(self.add_button)
        list_btns.addWidget(self.edit_button)
        list_btns.addWidget(self.delete_button)
        left_col.addLayout(list_btns)
        main_row.addLayout(left_col, 2)

        right_col = QVBoxLayout()
        form = QFormLayout()

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Home Llama Server")

        self.format_combo = QComboBox()
        self.format_combo.addItem("OpenAI-compatible", OPENAI_COMPATIBLE_FORMAT)
        self.format_combo.addItem("Anthropic-compatible", ANTHROPIC_COMPATIBLE_FORMAT)
        self.format_combo.currentIndexChanged.connect(self._on_endpoint_target_changed)

        self.base_url_edit = QLineEdit()
        self.base_url_edit.setPlaceholderText("https://api.example.com or http://127.0.0.1:8080")
        self.base_url_edit.textChanged.connect(self._on_endpoint_target_changed)

        self.api_key_edit = QLineEdit()
        try:
            self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        except Exception:
            self.api_key_edit.setEchoMode(QLineEdit.Password)
        self.toggle_key_button = QToolButton()
        self.toggle_key_button.setText("🔒")
        self.toggle_key_button.setFixedWidth(24)
        self.toggle_key_button.clicked.connect(self._toggle_api_key_visibility)
        key_row = QHBoxLayout()
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.setSpacing(2)
        key_row.addWidget(self.api_key_edit, 1)
        key_row.addWidget(self.toggle_key_button, 0)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(False)
        self.model_combo.currentIndexChanged.connect(self._update_save_enabled)
        self.refresh_button = QPushButton("Refresh Models")
        self.refresh_button.clicked.connect(self._on_refresh_models)
        model_row = QHBoxLayout()
        model_row.setContentsMargins(0, 0, 0, 0)
        model_row.setSpacing(6)
        model_row.addWidget(self.model_combo, 1)
        model_row.addWidget(self.refresh_button, 0)

        form.addRow("Name:", self.name_edit)
        form.addRow("API format:", self.format_combo)
        form.addRow("Base URL:", self.base_url_edit)
        form.addRow("API Key:", key_row)
        form.addRow("Selected Model:", model_row)
        right_col.addLayout(form)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        right_col.addWidget(self.status_label)
        right_col.addStretch(1)

        action_row = QHBoxLayout()
        action_row.addStretch(1)
        self.save_button = QPushButton("Save")
        self.cancel_button = QPushButton("Cancel")
        self.save_button.clicked.connect(self._on_save)
        self.cancel_button.clicked.connect(self.reject)
        action_row.addWidget(self.save_button)
        action_row.addWidget(self.cancel_button)
        right_col.addLayout(action_row)

        main_row.addLayout(right_col, 3)
        root.addLayout(main_row)

    def _toggle_api_key_visibility(self) -> None:
        mode = self.api_key_edit.echoMode()
        try:
            self.api_key_edit.setEchoMode(
                QLineEdit.EchoMode.Normal
                if mode != QLineEdit.EchoMode.Normal
                else QLineEdit.EchoMode.Password
            )
        except Exception:
            self.api_key_edit.setEchoMode(
                QLineEdit.Normal if mode != QLineEdit.Normal else QLineEdit.Password
            )

    def _selected_endpoint_id(self) -> Optional[str]:
        item = self.endpoint_list.currentItem()
        if item is None:
            return None
        try:
            value = item.data(Qt.ItemDataRole.UserRole)
        except Exception:
            value = item.data(32)
        return str(value) if value else None

    def _load_endpoints(self, *, select_id: Optional[str] = None) -> None:
        self._set_busy(True, status="Loading endpoints...")
        try:
            endpoints = self.cfg.list_custom_endpoints(latest=True)
        except Exception as exc:
            self._set_busy(False, status="Failed to load endpoints.")
            showWarning(f"Could not read Custom Endpoints: {exc}")
            return
        finally:
            if self._busy:
                self._set_busy(False)

        self._endpoints = endpoints
        self._loading_ui = True
        try:
            self.endpoint_list.clear()
            ordered = sorted(
                self._endpoints.items(),
                key=lambda item: (str(item[1].get("name", "")).casefold(), item[0]),
            )
            target_item = None
            for eid, entry in ordered:
                fmt_label = (
                    "Anthropic"
                    if entry.get("api_format") == ANTHROPIC_COMPATIBLE_FORMAT
                    else "OpenAI"
                )
                item = QListWidgetItem(f"{entry.get('name', '')} ({fmt_label})")
                try:
                    item.setData(Qt.ItemDataRole.UserRole, eid)
                except Exception:
                    item.setData(32, eid)
                self.endpoint_list.addItem(item)
                if eid == select_id:
                    target_item = item
            if target_item is not None:
                self.endpoint_list.setCurrentItem(target_item)
            elif self.endpoint_list.count() > 0:
                self.endpoint_list.setCurrentRow(0)
        finally:
            self._loading_ui = False

        self._enter_idle_view(self._selected_endpoint_id())

    def _enter_idle_view(self, endpoint_id: Optional[str]) -> None:
        self._mode = "idle"
        self._editing_id = None
        entry = self._endpoints.get(endpoint_id or "")
        self._loading_ui = True
        try:
            if entry:
                self.name_edit.setText(str(entry.get("name", "")))
                idx = self.format_combo.findData(entry.get("api_format"))
                self.format_combo.setCurrentIndex(idx if idx >= 0 else 0)
                self.base_url_edit.setText(str(entry.get("base_url", "")))
                self.api_key_edit.setText(str(entry.get("api_key", "")))
                self.model_combo.clear()
                model = str(entry.get("model", ""))
                if model:
                    self.model_combo.addItem(model)
                    self.model_combo.setCurrentIndex(0)
                self._saved_base_url = str(entry.get("base_url", ""))
                self._saved_api_format = str(entry.get("api_format", OPENAI_COMPATIBLE_FORMAT))
                self._saved_model = model
            else:
                self.name_edit.clear()
                self.format_combo.setCurrentIndex(0)
                self.base_url_edit.clear()
                self.api_key_edit.clear()
                self.model_combo.clear()
                self._saved_base_url = ""
                self._saved_api_format = OPENAI_COMPATIBLE_FORMAT
                self._saved_model = ""
            self._models_valid = False
        finally:
            self._loading_ui = False
        self._update_control_states()

    def _on_list_selection_changed(self, current, _previous) -> None:
        if self._loading_ui or self._busy:
            return
        self._refresh_serial += 1
        eid = None
        if current is not None:
            try:
                eid = current.data(Qt.ItemDataRole.UserRole)
            except Exception:
                eid = current.data(32)
        self._enter_idle_view(str(eid) if eid else None)
        self.status_label.setText("")

    def _on_add(self) -> None:
        if self._busy:
            return
        self._refresh_serial += 1
        self._mode = "add"
        self._editing_id = None
        self._saved_base_url = ""
        self._saved_api_format = OPENAI_COMPATIBLE_FORMAT
        self._saved_model = ""
        self._models_valid = False
        self._loading_ui = True
        try:
            self.name_edit.clear()
            self.format_combo.setCurrentIndex(0)
            self.base_url_edit.clear()
            self.api_key_edit.clear()
            self.model_combo.clear()
        finally:
            self._loading_ui = False
        self.status_label.setText("Enter details and click Refresh Models before saving.")
        self._update_control_states()
        self.name_edit.setFocus()

    def _on_edit(self) -> None:
        if self._busy:
            return
        eid = self._selected_endpoint_id()
        entry = self._endpoints.get(eid or "")
        if not eid or not entry:
            showWarning("Select a saved endpoint to edit.")
            return
        self._refresh_serial += 1
        self._mode = "edit"
        self._editing_id = eid
        self._saved_base_url = str(entry.get("base_url", ""))
        self._saved_api_format = str(entry.get("api_format", OPENAI_COMPATIBLE_FORMAT))
        self._saved_model = str(entry.get("model", ""))
        self._models_valid = bool(self._saved_model)
        self._loading_ui = True
        try:
            self.name_edit.setText(str(entry.get("name", "")))
            idx = self.format_combo.findData(self._saved_api_format)
            self.format_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.base_url_edit.setText(self._saved_base_url)
            self.api_key_edit.setText(str(entry.get("api_key", "")))
            self.model_combo.clear()
            if self._saved_model:
                self.model_combo.addItem(self._saved_model)
                self.model_combo.setCurrentIndex(0)
        finally:
            self._loading_ui = False
        self.status_label.setText(
            "Editing endpoint. Changing Base URL or API format requires Refresh Models."
        )
        self._update_control_states()
        self.name_edit.setFocus()

    def _on_delete(self) -> None:
        if self._busy:
            return
        eid = self._selected_endpoint_id()
        entry = self._endpoints.get(eid or "")
        if not eid or not entry:
            showWarning("Select a saved endpoint to delete.")
            return
        is_active = eid == self._active_endpoint_id
        if not is_active:
            try:
                latest_provider = self.cfg.get_text_setting("provider", "openai")
                is_active = latest_provider == custom_endpoint_provider_key(eid)
            except Exception:
                pass
        name = str(entry.get("name", ""))
        if is_active:
            message = (
                f'Delete Custom Endpoint "{name}"?\n\n'
                "This endpoint is currently active. Text Provider will safely fall back to OpenAI.\n"
                "Text Prompts, Audio Profiles, private Library, GitHub settings, credentials, "
                "and generated notes will not be affected."
            )
        else:
            message = (
                f'Delete Custom Endpoint "{name}"?\n\n'
                "Text Prompts, Audio Profiles, private Library, GitHub settings, credentials, "
                "and generated notes will not be affected."
            )
        choice = QMessageBox.question(
            self,
            "Delete Custom Endpoint",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return

        self._refresh_serial += 1
        self._set_busy(True, status="Deleting endpoint...")
        try:
            fell_back = self.cfg.delete_custom_endpoint(eid)
        except Exception as exc:
            self._set_busy(False, status="Delete failed.")
            showWarning(f"Could not delete Custom Endpoint: {exc}")
            return
        self._set_busy(False)
        if fell_back or is_active:
            self.deleted_active_endpoint = True
            self._active_endpoint_id = None
            if self.saved_endpoint_id == eid:
                self.saved_endpoint_id = None
        self._load_endpoints()
        if fell_back or is_active:
            self.status_label.setText(
                f'Deleted "{name}". Active Text Provider fell back to OpenAI.'
            )
            showInfo(f'Deleted "{name}". Active Text Provider fell back to OpenAI.')
        else:
            self.status_label.setText(f'Deleted "{name}".')

    def _on_endpoint_target_changed(self, *_args) -> None:
        if self._loading_ui or self._mode == "idle":
            return
        self._refresh_serial += 1
        self.model_combo.clear()
        self._models_valid = False
        self.status_label.setText("Base URL or API format changed. Click Refresh Models before saving.")
        self._update_save_enabled()

    def _using_unchanged_edit_target(self) -> bool:
        return (
            self._mode == "edit"
            and self.format_combo.currentData() == self._saved_api_format
            and self.base_url_edit.text().strip() == self._saved_base_url
        )

    def _on_refresh_models(self) -> None:
        if self._busy or self._closing or self._mode == "idle":
            return
        api_format = str(self.format_combo.currentData() or OPENAI_COMPATIBLE_FORMAT)
        raw_url = self.base_url_edit.text()
        try:
            if self._using_unchanged_edit_target():
                scheme, authority, path = validate_custom_base_url(self._saved_base_url)
                target_url = urlunsplit((scheme, authority, path, "", ""))
            else:
                target_url = normalize_custom_base_url(raw_url, api_format)
        except ValueError as exc:
            showWarning(str(exc))
            return

        api_key = self.api_key_edit.text().strip()
        self._refresh_serial += 1
        serial = self._refresh_serial
        self._set_busy(True, status="Refreshing models...")

        req_cfg = {
            "provider_key": _PREVIEW_PROVIDER_KEY,
            "api_format": api_format,
            "base_url": target_url,
            "api_key": api_key,
        }

        def work():
            provider = create_provider("text", _PREVIEW_PROVIDER_KEY, dict(req_cfg))
            return provider.list_models(dict(req_cfg)) or []

        task = AsyncTask(work)
        _CUSTOM_ENDPOINT_WORKERS.add(task)
        task.finished.connect(lambda t=task: _CUSTOM_ENDPOINT_WORKERS.discard(t))

        def okay(models):
            if self._closing or serial != self._refresh_serial:
                return
            self._set_busy(False)
            cleaned = []
            seen = set()
            for item in models or []:
                if isinstance(item, str):
                    name = item.strip()
                    if name and name not in seen:
                        seen.add(name)
                        cleaned.append(name)
            self._loading_ui = True
            try:
                self.model_combo.clear()
                if cleaned:
                    self.model_combo.addItems(cleaned)
                    idx = self.model_combo.findText(self._saved_model)
                    self.model_combo.setCurrentIndex(idx if idx >= 0 else 0)
            finally:
                self._loading_ui = False

            if not cleaned:
                self._models_valid = False
                self.status_label.setText("No models returned; cannot save without a model.")
                self._update_save_enabled()
                showWarning("The Models Endpoint returned no models. Previous saved configuration is unchanged.")
                return

            self._models_valid = True
            self.status_label.setText(f"Fetched {len(cleaned)} models.")
            self._update_save_enabled()

        def failed(_err_text):
            if self._closing or serial != self._refresh_serial:
                return
            self._set_busy(False)
            self.status_label.setText("Failed to refresh models; saved configuration is unchanged.")
            showWarning("Failed to fetch models; see terminal diagnostics.")

        task.finished_ok.connect(okay)
        task.failed.connect(failed)
        try:
            task.start()
        except Exception:
            _CUSTOM_ENDPOINT_WORKERS.discard(task)
            self._refresh_serial += 1
            self._set_busy(False)
            self.status_label.setText("Failed to start model refresh.")
            showWarning("Failed to fetch models; see terminal diagnostics.")

    def _on_save(self) -> None:
        if self._busy or self._closing or self._mode == "idle":
            return
        model = self.model_combo.currentText().strip()
        if not self._models_valid or not model:
            showWarning("Refresh Models and select a model before saving.")
            return
        api_format = str(self.format_combo.currentData() or OPENAI_COMPATIBLE_FORMAT)
        unchanged_target = self._using_unchanged_edit_target()
        payload = {
            "name": self.name_edit.text(),
            "api_format": api_format,
            "base_url": self._saved_base_url if unchanged_target else self.base_url_edit.text(),
            "api_key": self.api_key_edit.text(),
            "model": model,
        }
        self._set_busy(True, status="Saving endpoint...")
        try:
            saved_id, saved_record = self.cfg.save_custom_endpoint(
                payload,
                endpoint_id=self._editing_id,
                normalize_url=not unchanged_target,
            )
        except Exception as exc:
            self._set_busy(False, status="Save failed.")
            showWarning(str(exc))
            return
        self._set_busy(False)
        self.saved_endpoint_id = saved_id
        self._load_endpoints(select_id=saved_id)
        self.status_label.setText(f'Saved "{saved_record["name"]}".')

    def _set_busy(self, busy: bool, *, status: Optional[str] = None) -> None:
        self._busy = busy
        if status is not None:
            self.status_label.setText(status)
        self._update_control_states()

    def _update_save_enabled(self, *_args) -> None:
        can_save = (
            not self._busy
            and self._mode in ("add", "edit")
            and self._models_valid
            and self.model_combo.count() > 0
            and bool(self.model_combo.currentText().strip())
        )
        self.save_button.setEnabled(can_save)

    def _update_control_states(self) -> None:
        editing = self._mode in ("add", "edit")
        has_selection = self._selected_endpoint_id() in self._endpoints
        busy = self._busy

        self.endpoint_list.setEnabled(not busy)
        self.add_button.setEnabled(not busy)
        self.edit_button.setEnabled(not busy and has_selection)
        self.delete_button.setEnabled(not busy and has_selection)

        self.name_edit.setEnabled(not busy and editing)
        self.format_combo.setEnabled(not busy and editing)
        self.base_url_edit.setEnabled(not busy and editing)
        self.api_key_edit.setEnabled(not busy and editing)
        self.toggle_key_button.setEnabled(not busy and (editing or has_selection))
        self.model_combo.setEnabled(not busy and editing)
        self.refresh_button.setEnabled(not busy and editing)
        self.cancel_button.setEnabled(True)
        self._update_save_enabled()

    def reject(self) -> None:
        self._closing = True
        self._refresh_serial += 1
        super().reject()

    def closeEvent(self, event) -> None:
        self._closing = True
        self._refresh_serial += 1
        super().closeEvent(event)
