"""Audio V2 UI: four-Voice layout with profiles, UtterFolio Studio/Lite, and safe batch commit.

No Anki collection or Qt widgets are accessed from background workers.
"""
from __future__ import annotations

import copy
import html
import math
import random
import re
import time
import weakref

from aqt import mw
from aqt.qt import (
    QWidget, QVBoxLayout, QLabel, QHBoxLayout, QPushButton, QComboBox, QCheckBox,
    QLineEdit, QSlider, QGroupBox, QFrame, Qt, QProgressDialog,
    QMessageBox, QTimer, QStyle
)
from aqt.utils import showInfo, showWarning

from ..config.manager import ConfigManager
from ..config.audio_profiles import VOICE_SLOTS, new_profile_id, validate_audio
from ..core.async_task import AsyncTask
from ..core.audio_preview import play_preview, stop_previews
from ..core.batch_note_types import validate_batch_note_types
from ..core.utils import add_audio_to_media_collection, get_field_content
from ..gen_audio.models.edge_tts.tts_handler import get_languages, get_voices
from ..services.audio._gradio_transport import (
    BREEZE_CATEGORY_MAP,
    BREEZE_LANGUAGE_NAMES,
    KOKORO_LANGUAGE_NAMES,
    MAX_TEXT,
    breeze_accent_gender,
    breeze_accents_for_language,
    breeze_category_for,
    canonical_loopback_url,
    is_local_connection_error_message,
    kokoro_accents_for_language,
    kokoro_locale_for,
    kokoro_metadata_for_voice,
    kokoro_prefix_for,
)
from ..services.provider_factory import create_provider
from .website_link import website_link

SOUND_RE = re.compile(r"\[sound:[^\]\r\n]+\]")
HTML_RE = re.compile(r"<[^>]*>")
RATINGS = {
    "af_heart": "A", "af_bella": "A-", "af_nicole": "B-", "af_aoede": "C+",
    "af_kore": "C+", "af_sarah": "C+", "af_alloy": "C", "af_nova": "C",
    "af_sky": "C-", "af_jessica": "D", "af_river": "D",
    "am_fenrir": "C+", "am_michael": "C+", "am_puck": "C+", "am_echo": "D",
    "am_eric": "D", "am_liam": "D", "am_onyx": "D", "am_santa": "D-",
    "am_adam": "F+", "bf_emma": "B-", "bf_isabella": "C", "bf_alice": "D",
    "bf_lily": "D", "bm_fable": "C", "bm_george": "C", "bm_lewis": "D+",
    "bm_daniel": "D",
}
_LOCAL_PROVIDERS = ("kokoro_gradio", "breeze_gradio")
_NO_DB = object()
# Keep a strong reference until each QThread has actually finished.
_WORKERS = set()


def _safe_error_text(err):
    text = " ".join(str(err or "Unknown error").splitlines()).strip()
    return text[:180] if text else "Unknown error"


def _task(target, success, failure):
    task = AsyncTask(target=target)
    _WORKERS.add(task)
    task.finished_ok.connect(success)
    task.failed.connect(failure)
    task.finished.connect(lambda t=task: _WORKERS.discard(t))
    task.start()
    return task


def _spoken_text(value):
    value = SOUND_RE.sub(" ", value or "")
    value = re.sub(r"(?i)<(br\s*/?|/p|/div)>", " ", value)
    value = HTML_RE.sub(" ", value)
    return " ".join(html.unescape(value).split())


def _select_voice(voices, chooser=None):
    """Select a complete block, not independently sampled parameters."""
    active = [copy.deepcopy(v) for v in voices if v.get("enabled") and v.get("voice")]
    if not active:
        raise ValueError("Enable at least one valid Voice block")
    return (chooser or random.choice)(active)


def _canonical_local_url(url):
    raw = (url or "").strip()
    try:
        return canonical_loopback_url(raw, error_class=ValueError)
    except ValueError:
        return raw.rstrip("/")


def _collection_is_open(col):
    return col is not None and (not hasattr(col, "db") or col.db is not None)


class TTSTab(QWidget):
    def __init__(self, parent=None, browser=None, note_ids=None, editor=None):
        super().__init__(parent)
        self.browser, self.editor = browser, editor
        self.note_ids = list(note_ids or [])
        self.cfg = ConfigManager()
        self._audio, self._revision = self.cfg.get_audio_snapshot()
        self._profile_id = self._audio.get("last_profile_id")
        if self._profile_id is None:
            # A deleted/cleared selection must not silently open an unrelated
            # unsaved default when saved Profiles still exist.
            self._profile_id = next(iter(sorted(
                self._audio["profiles"],
                key=lambda pid: (self._audio["profiles"][pid]["name"].casefold(), pid)
            )))
        self._draft = copy.deepcopy(self._audio["profiles"][self._profile_id])
        self._saved = copy.deepcopy(self._draft)
        self._loading = True
        self._probe_id = 0
        self._draft_revision = 0
        self._probe_state = "unprobed"
        self._probe_url = ""
        self._available = []
        # Session-scoped Studio discovery state keyed by normalized endpoint URL (F07).
        self._studio_discovery = {}
        self._studio_gen = 0
        # Session-scoped Preview generation guard (F09).
        self._preview_gen = 0
        self._preview_pending = None
        # Collection identity / batch lifetime guards (F10).
        self._collection_epoch = 0
        self._batch_id = 0
        self._batch_token = None
        self._collection_hooks = []
        self._install_collection_hooks()

        self._edge_cache = {}
        self._edge_request = 0
        self._next_edge_request_at = 0.0
        self._edge_dispatch_gen = 0
        self._edge_pending_dispatch = None
        self._running = False
        self._cancelled = False
        self._closing = False
        self._close_pending = False
        self._close_ready = False
        self._halt_reason = None
        self._committing = False
        self._edge_state = "unprobed"
        self._items = []
        self._cursor = 0
        self._results = {}
        self._undo_id = None
        self._build_ui()
        self._load_fields()
        self._load_languages()
        self._refresh_profiles(self._draft["name"] if self._profile_id else "")
        self._apply_draft()

    def _install_collection_hooks(self):
        try:
            from aqt import gui_hooks
            tab_ref = weakref.ref(self)

            def on_collection_closing(*_args):
                tab = tab_ref()
                if tab is not None:
                    tab._on_collection_lifecycle_invalidated()

            hooks = []
            for name in ("profile_will_close", "collection_will_temporarily_close"):
                hook = getattr(gui_hooks, name, None)
                if hook is not None:
                    hook.append(on_collection_closing)
                    hooks.append((hook, on_collection_closing))
            self._collection_hooks = hooks

            def remove_hooks(*_args):
                for hook, callback in hooks:
                    try:
                        hook.remove(callback)
                    except (ValueError, RuntimeError):
                        pass

            self.destroyed.connect(remove_hooks)
        except (ImportError, AttributeError):
            self._collection_hooks = []

    def _settle_pending_edge_dispatch(self):
        """Abort a pending cooldown timer and settle that note immediately without waiting."""
        pending = getattr(self, "_edge_pending_dispatch", None)
        self._edge_pending_dispatch = None
        self._edge_dispatch_gen = getattr(self, "_edge_dispatch_gen", 0) + 1
        if pending is not None and self._running:
            p_token, p_item_index = pending
            if p_token is self._batch_token:
                self._count_note(p_token, p_item_index, "cancelled")
                self._finish(p_token)

    def _on_collection_lifecycle_invalidated(self):
        self._collection_epoch += 1
        if self._batch_token is not None:
            self._batch_token["invalidated"] = True
        if self._running:
            self._stop_batch("Anki collection is closing; stopping further audio writes.")
            self._settle_pending_edge_dispatch()

    def _batch_collection_valid(self, token):
        if token is None or token is not self._batch_token or token.get("invalidated"):
            return False
        col = token.get("col")
        db_ref = token.get("db", _NO_DB)
        if (
            self._collection_epoch != token.get("epoch")
            or getattr(mw, "col", None) is not col
            or not _collection_is_open(col)
            or (db_ref is not _NO_DB and getattr(col, "db", None) is not db_ref)
        ):
            token["invalidated"] = True
            return False
        return True

    def _build_ui(self):
        # Audio fits on one page: no nested scroll area. Profile actions belong
        # below the voice/field controls, immediately above the dialog footer.
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 4, 8, 2)
        root.setSpacing(4)
        title = QLabel('<b>Generate audio from a note field</b>')
        title_row = QHBoxLayout()
        title_row.addWidget(title)
        title_row.addStretch(1)
        title_row.addWidget(website_link(self), 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(title_row)

        h = QHBoxLayout()
        h.setSpacing(6)
        h.addWidget(QLabel("Generate using"))
        self.generate_combo = QComboBox()
        self.generate_combo.addItem("Edge-TTS", "edge_tts")
        self.generate_combo.addItem("Kokoro MLX (UtterFolio Lite)", "kokoro_gradio")
        self.generate_combo.addItem("Breeze TTS (UtterFolio Studio)", "breeze_gradio")
        h.addWidget(self.generate_combo, 1)
        h.addWidget(QLabel("Language:"))
        self.language_combo = QComboBox()
        h.addWidget(self.language_combo, 1)
        self.compact_check = QCheckBox("Compact")
        self.compact_check.setChecked(True)
        self.compact_check.setToolTip(
            "Generate smaller MP3 files at 48 kbps to reduce storage and sync usage. "
            "Uncheck to use standard audio quality."
        )
        h.addWidget(self.compact_check)
        root.addLayout(h)

        state_row = QHBoxLayout()
        state_row.setSpacing(6)
        self.url_label = QLabel("Local URL:")
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("http://127.0.0.1:7860")
        self.url_edit.setMaximumWidth(190)
        self.url_edit.editingFinished.connect(self._url_changed)
        state_row.addWidget(self.url_label)
        state_row.addWidget(self.url_edit)
        self.status_label = QLabel("")
        state_row.addWidget(self.status_label, 1)
        self.retry_button = QPushButton("Retry")
        self.retry_button.clicked.connect(self._retry_probe)
        state_row.addWidget(self.retry_button)
        root.addLayout(state_row)

        self.voice_blocks = []
        for index in range(VOICE_SLOTS):
            box = QGroupBox(f"Voice {index + 1}")
            vb = QVBoxLayout(box)
            vb.setContentsMargins(7, 5, 7, 5)
            vb.setSpacing(3)
            row = QHBoxLayout()
            row.setSpacing(6)
            enable = QCheckBox(f"Enable Voice {index + 1}")
            voice = QComboBox()
            voice.setMinimumWidth(165)
            preview = QLineEdit()
            preview.setPlaceholderText("Type a phrase to test...")
            button = QPushButton("Preview")
            button.clicked.connect(lambda _, i=index: self._preview(i))
            row.addWidget(enable)
            row.addWidget(voice, 2)
            row.addWidget(preview, 3)
            row.addWidget(button)
            vb.addLayout(row)

            params = QHBoxLayout()
            params.setSpacing(5)
            accent_label = QLabel("Accent:")
            accent = QComboBox()
            accent.addItems(["American", "British"])
            params.addWidget(accent_label)
            params.addWidget(accent)
            gender_label = QLabel("Gender:")
            params.addWidget(gender_label)
            gender = QComboBox()
            gender.addItems(["Female", "Male"])
            params.addWidget(gender)
            params.addWidget(QLabel("Speed:"))
            speed_minus = QPushButton()
            speed_minus.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowLeft))
            speed_minus.setFixedWidth(24)
            speed_minus.setToolTip("Decrease Speed by 1%")
            params.addWidget(speed_minus)
            speed = QSlider(Qt.Orientation.Horizontal)
            params.addWidget(speed, 2)
            speed_label = QLabel("")
            params.addWidget(speed_label)
            speed_plus = QPushButton()
            speed_plus.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight))
            speed_plus.setFixedWidth(24)
            speed_plus.setToolTip("Increase Speed by 1%")
            params.addWidget(speed_plus)
            volume_label = QLabel("Volume:")
            params.addWidget(volume_label)
            volume_minus = QPushButton()
            volume_minus.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowLeft))
            volume_minus.setFixedWidth(24)
            volume_minus.setToolTip("Decrease Volume by 1%")
            params.addWidget(volume_minus)
            volume = QSlider(Qt.Orientation.Horizontal)
            volume.setRange(-50, 50)
            params.addWidget(volume, 2)
            volume_value_label = QLabel("")
            params.addWidget(volume_value_label)
            volume_plus = QPushButton()
            volume_plus.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight))
            volume_plus.setFixedWidth(24)
            volume_plus.setToolTip("Increase Volume by 1%")
            params.addWidget(volume_plus)
            vb.addLayout(params)
            root.addWidget(box)
            root.addStretch(1)

            block = dict(
                index=index, enable=enable, voice=voice, preview=preview, button=button,
                accent=accent, accent_label=accent_label, gender=gender, gender_label=gender_label,
                speed=speed, speed_label=speed_label, speed_minus=speed_minus, speed_plus=speed_plus,
                volume=volume, volume_label=volume_label, volume_minus=volume_minus,
                volume_plus=volume_plus, volume_value_label=volume_value_label,
                speed_dirty=False,
            )
            self.voice_blocks.append(block)
            accent.currentIndexChanged.connect(lambda _, b=block: self._voice_filter_changed(b))
            gender.currentIndexChanged.connect(lambda _, b=block: self._voice_filter_changed(b))
            voice.activated.connect(lambda idx, i=index: self._on_voice_activated(i, idx))
            speed_minus.clicked.connect(lambda _, b=block: self._adjust_slider(b, "speed", -1))
            speed_plus.clicked.connect(lambda _, b=block: self._adjust_slider(b, "speed", 1))
            volume_minus.clicked.connect(lambda _, b=block: self._adjust_slider(b, "volume", -1))
            volume_plus.clicked.connect(lambda _, b=block: self._adjust_slider(b, "volume", 1))
            for widget in (enable, voice, preview, speed, volume):
                if isinstance(widget, QCheckBox):
                    widget.toggled.connect(lambda _checked, i=index: self._slot_edited(i))
                elif isinstance(widget, QLineEdit):
                    widget.textChanged.connect(lambda _text, i=index: self._slot_edited(i))
                elif isinstance(widget, QSlider):
                    kind = "speed" if widget is speed else "volume"
                    widget.valueChanged.connect(lambda _, b=block, k=kind: self._slider_changed(b, k))
                else:
                    widget.currentIndexChanged.connect(self._mark_dirty)

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Sunken)
        root.addWidget(separator)

        fields = QHBoxLayout()
        fields.setSpacing(6)
        fields.addWidget(QLabel("Source Field:"))
        self.src_combo = QComboBox()
        fields.addWidget(self.src_combo, 1)
        fields.addWidget(QLabel("Destination Field:"))
        self.dst_combo = QComboBox()
        fields.addWidget(self.dst_combo, 1)
        self.replace_check = QCheckBox("Replace existing audio")
        fields.addWidget(self.replace_check)
        root.addLayout(fields)

        profile_row = QHBoxLayout()
        profile_row.setSpacing(6)
        profile_row.addWidget(QLabel("Profile:"))
        self.profile_combo = QComboBox()
        self.profile_combo.setEditable(True)
        self.profile_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.profile_combo.setMaxVisibleItems(12)
        self.profile_combo.lineEdit().setPlaceholderText("Enter a name or select a saved Profile")
        profile_row.addWidget(self.profile_combo, 1)
        for label, handler in (("Save", self.save_profile),
                               ("Delete", self.delete_profile)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            profile_row.addWidget(button)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_selection_changed)
        root.addLayout(profile_row)

        self.generate_combo.currentIndexChanged.connect(self._provider_changed)
        self.language_combo.currentIndexChanged.connect(self._language_changed)
        self.compact_check.toggled.connect(self._compact_changed)
        self.src_combo.currentIndexChanged.connect(self._mark_dirty)
        self.dst_combo.currentIndexChanged.connect(self._mark_dirty)

    def _selected_note_ids(self):
        if self.browser:
            try:
                return list(self.browser.selectedNotes())
            except Exception:
                return []
        return list(self.note_ids)

    def refresh_after_library_import(self):
        if self._running or self._is_dirty():
            return False
        audio, revision = ConfigManager().get_audio_snapshot()
        pid = self._profile_id
        if pid not in audio["profiles"]:
            pid = (audio.get("last_profile_id") if audio.get("last_profile_id")
                   in audio["profiles"] else next(iter(audio["profiles"])))
        profile = copy.deepcopy(audio["profiles"][pid])
        self._audio, self._revision = audio, revision
        self._profile_id = pid
        self._draft = profile
        self._saved = copy.deepcopy(profile)
        self._invalidate_preview()
        self._refresh_profiles(profile["name"])
        self._apply_draft()
        return True

    def _load_fields(self):
        try:
            ids = self._selected_note_ids()
            if not ids:
                return
            note = mw.col.get_note(ids[0])
            fields = [f["name"] for f in note.note_type()["flds"]]
            self.src_combo.addItems(fields)
            self.dst_combo.addItems(fields)
        except Exception:
            pass

    def _load_languages(self):
        self._languages = get_languages("Edge-TTS")
        self._set_languages("edge_tts")

    def _set_languages(self, provider):
        self.language_combo.blockSignals(True)
        try:
            self.language_combo.clear()
            if provider == "kokoro_gradio":
                saved_lang = self._draft["provider_configs"]["kokoro_gradio"].get("language", "en")
                if self._probe_state == "ready" and self._available:
                    langs = {
                        kokoro_metadata_for_voice(v)[0]
                        for v in self._available
                        if kokoro_metadata_for_voice(v) is not None
                    }
                    if saved_lang in KOKORO_LANGUAGE_NAMES:
                        langs.add(saved_lang)
                    ordered = [code for code in KOKORO_LANGUAGE_NAMES if code in langs]
                else:
                    ordered = list(KOKORO_LANGUAGE_NAMES.keys())
                for code in ordered:
                    self.language_combo.addItem(KOKORO_LANGUAGE_NAMES[code], code)
                self.language_combo.setEnabled(True)
            elif provider == "breeze_gradio":
                conf = self._draft["provider_configs"]["breeze_gradio"]
                saved_lang = conf.get("language", "en")
                entry = self._studio_entry(conf["base_url"])
                if entry and entry["state"] == "ready":
                    langs = set()
                    for item in entry["voices"]:
                        langs.add("registered" if item["language"] is None else item["language"])
                    if saved_lang in BREEZE_LANGUAGE_NAMES:
                        langs.add(saved_lang)
                    # Keep configured/discovered categories and allow switching back or clearing.
                    if not langs:
                        langs = set(BREEZE_LANGUAGE_NAMES.keys())
                    ordered = [code for code in ("en", "zh", "registered") if code in langs]
                else:
                    ordered = ["en", "zh", "registered"]
                for code in ordered:
                    self.language_combo.addItem(BREEZE_LANGUAGE_NAMES[code], code)
                self.language_combo.setEnabled(True)
            else:
                for code, name in sorted(self._languages.items(), key=lambda x: x[1]):
                    self.language_combo.addItem(name, code)
                self.language_combo.setEnabled(True)
        finally:
            self.language_combo.blockSignals(False)

    def _set_slot_filters(self, block, provider, language, *, accent=None, gender=None, category=None):
        block["accent"].blockSignals(True)
        block["gender"].blockSignals(True)
        try:
            if provider == "edge_tts":
                block["accent"].setVisible(False)
                block["accent_label"].setVisible(False)
                block["gender"].setVisible(True)
                block["gender_label"].setVisible(True)
                block["gender"].setCurrentText(gender if gender in ("Female", "Male") else "Female")
            elif provider == "kokoro_gradio":
                accents = kokoro_accents_for_language(language) or ["American"]
                block["accent"].clear()
                block["accent"].addItems(accents)
                block["accent"].setCurrentText(accent if accent in accents else accents[0])
                block["accent"].setVisible(True)
                block["accent_label"].setVisible(True)
                block["gender"].setVisible(True)
                block["gender_label"].setVisible(True)
                block["gender"].setCurrentText(gender if gender in ("Female", "Male") else "Female")
            else:
                if language == "registered":
                    block["accent"].setVisible(False)
                    block["accent_label"].setVisible(False)
                    block["gender"].setVisible(False)
                    block["gender_label"].setVisible(False)
                else:
                    d_accent, d_gender = breeze_accent_gender(category)
                    accents = breeze_accents_for_language(language) or ["American"]
                    block["accent"].clear()
                    block["accent"].addItems(accents)
                    block["accent"].setCurrentText(d_accent if d_accent in accents else accents[0])
                    block["accent"].setVisible(True)
                    block["accent_label"].setVisible(True)
                    block["gender"].setVisible(True)
                    block["gender_label"].setVisible(True)
                    block["gender"].setCurrentText(d_gender if d_gender in ("Female", "Male") else "Female")
        finally:
            block["accent"].blockSignals(False)
            block["gender"].blockSignals(False)

    def _refresh_profiles(self, display_name=None):
        name = (self.profile_combo.currentText() if display_name is None
                else display_name)
        self.profile_combo.blockSignals(True)
        try:
            self.profile_combo.clear()
            self.profile_combo.addItem("", None)
            for pid, profile in sorted(self._audio["profiles"].items(),
                                       key=lambda item: item[1]["name"].casefold()):
                self.profile_combo.addItem(profile["name"], pid)
            self.profile_combo.setCurrentIndex(0)
            self.profile_combo.setEditText(name)
        finally:
            self.profile_combo.blockSignals(False)

    def _profile_for_name(self, name):
        for pid, profile in self._audio["profiles"].items():
            if profile["name"].casefold() == name.casefold():
                return pid
        return None

    def _selected_profile_id(self):
        name = self.profile_combo.currentText().strip()
        return self._profile_for_name(name) if name else None

    @staticmethod
    def _profile_for_dirty_compare(profile):
        normalized = copy.deepcopy(profile)
        configs = normalized.get("provider_configs")
        if isinstance(configs, dict):
            for provider in _LOCAL_PROVIDERS:
                conf = configs.get(provider)
                if isinstance(conf, dict) and "compact" not in conf:
                    conf["compact"] = True
        return normalized

    def _is_dirty(self):
        self._capture()
        return self._profile_for_dirty_compare(self._draft) != self._profile_for_dirty_compare(self._saved)

    def _confirm_discard(self):
        if not self._is_dirty():
            return True
        return QMessageBox.question(
            self, "Unsaved Audio Settings",
            "The current Audio settings have unsaved changes. Discard them?\n"
            "Click Cancel to return and use Save first.",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel
        ) == QMessageBox.StandardButton.Discard

    def _restore_profile_selection(self):
        name = (self._audio["profiles"][self._profile_id]["name"]
                if self._profile_id in self._audio["profiles"] else "")
        self._refresh_profiles(name)

    def _confirm_profile_switch(self):
        if not self._is_dirty():
            return True
        choice = QMessageBox.question(
            self, "Unsaved Audio Settings",
            "Save changes to the current Audio Profile before switching?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel
        )
        if choice == QMessageBox.StandardButton.Discard:
            return True
        if choice != QMessageBox.StandardButton.Save:
            return False
        if self._profile_id not in self._audio["profiles"]:
            showWarning("The current draft is not a saved Profile. Cancel the "
                        "switch and save it under a new name first.")
            return False
        original = copy.deepcopy(self._draft)
        original["name"] = self._audio["profiles"][self._profile_id]["name"]
        try:
            self._save(self._profile_id, original)
            return True
        except Exception as exc:
            showWarning(f"Could not save current Audio Profile: {exc}")
            return False

    def _on_profile_selection_changed(self, index):
        if self._loading or index < 0:
            return
        pid = self.profile_combo.itemData(index)
        if pid is None or pid == self._profile_id:
            return
        if not self._confirm_profile_switch():
            self._restore_profile_selection()
            return
        if not self._activate_profile(pid):
            self._restore_profile_selection()

    def _studio_entry(self, url):
        return self._studio_discovery.get(_canonical_local_url(url))

    def _studio_voice_name_lookup(self, url, voice_id):
        entry = self._studio_entry(url)
        if entry and entry["state"] == "ready":
            for item in entry["voices"]:
                if item["id"] == voice_id:
                    return item["name"]
        return None

    def _invalidate_preview(self, slot=None):
        if self._preview_pending is None:
            return
        if slot is not None and self._preview_pending["slot"] != slot:
            return
        self._preview_pending = None
        self._preview_gen += 1
        self._refresh_availability()

    def _capture(self):
        if self._loading:
            return
        provider = self._draft["provider"]
        conf = self._draft["provider_configs"][provider]
        if provider in _LOCAL_PROVIDERS:
            conf["base_url"] = self.url_edit.text().strip()
            conf["compact"] = self.compact_check.isChecked()
        if provider == "edge_tts":
            conf["language_code"] = self.language_combo.currentData() or "en"
        elif provider in _LOCAL_PROVIDERS:
            lang = self.language_combo.currentData()
            if isinstance(lang, str) and lang:
                conf["language"] = lang

        for block, voice in zip(self.voice_blocks, conf["voices"]):
            voice["enabled"] = block["enable"].isChecked()
            selected_voice = block["voice"].currentData()
            if provider == "edge_tts":
                if isinstance(selected_voice, str):
                    voice["voice"] = selected_voice
                voice["gender"] = block["gender"].currentText()
                voice["speed"] = block["speed"].value()
                voice["volume"] = block["volume"].value()
            elif provider == "kokoro_gradio":
                # F08: programmatic unselected/offline states never erase a saved ID.
                if isinstance(selected_voice, str) and selected_voice:
                    voice["voice"] = selected_voice
                voice["gender"] = block["gender"].currentText()
                voice["accent"] = block["accent"].currentText()
                voice["locale"] = (
                    kokoro_locale_for(conf.get("language", "en"), voice["accent"])
                    or "en-US"
                )
                if block["speed_dirty"]:
                    voice["speed"] = 1 + block["speed"].value() / 100
            else:
                # breeze_gradio (B01 + F08): persist only category; never write accent/gender.
                if isinstance(selected_voice, str) and selected_voice:
                    if voice.get("voice") != selected_voice:
                        looked_up = self._studio_voice_name_lookup(conf["base_url"], selected_voice)
                        if looked_up is not None:
                            voice["name"] = looked_up
                    voice["voice"] = selected_voice
                lang = conf.get("language", "en")
                cat = breeze_category_for(lang, block["accent"].currentText(), block["gender"].currentText())
                if cat:
                    voice["category"] = cat
                if block["speed_dirty"]:
                    voice["speed"] = 1 + block["speed"].value() / 100
            voice["preview_text"] = block["preview"].text()
        if self.src_combo.currentIndex() >= 0:
            self._draft["source_field"] = self.src_combo.currentText()
        if self.dst_combo.currentIndex() >= 0:
            self._draft["destination_field"] = self.dst_combo.currentText()

    def _apply_draft(self):
        self._loading = True
        try:
            provider = self._draft["provider"]
            self.generate_combo.setCurrentIndex(self.generate_combo.findData(provider))
            self._set_languages(provider)
            conf = self._draft["provider_configs"][provider]
            is_local = provider in _LOCAL_PROVIDERS
            self.compact_check.setVisible(is_local)
            if is_local:
                self.compact_check.setChecked(bool(conf.get("compact", True)))
            self.url_edit.setPlaceholderText(
                "http://127.0.0.1:7861" if provider == "breeze_gradio" else "http://127.0.0.1:7860"
            )
            self.url_edit.setText(conf.get("base_url", "") if is_local else "")
            self.url_label.setVisible(is_local)
            self.url_edit.setVisible(is_local)
            if provider == "edge_tts":
                i = self.language_combo.findData(conf.get("language_code", "en"))
                if i >= 0:
                    self.language_combo.setCurrentIndex(i)
            elif is_local:
                i = self.language_combo.findData(conf.get("language", "en"))
                if i >= 0:
                    self.language_combo.setCurrentIndex(i)
            for block, voice in zip(self.voice_blocks, conf["voices"]):
                block["enable"].setChecked(voice["enabled"])
                if provider == "breeze_gradio":
                    self._set_slot_filters(
                        block, provider, conf.get("language", "en"),
                        category=voice.get("category", "us_female"),
                    )
                elif provider == "kokoro_gradio":
                    self._set_slot_filters(
                        block, provider, conf.get("language", "en"),
                        accent=voice.get("accent", "American"),
                        gender=voice.get("gender", "Female"),
                    )
                else:
                    self._set_slot_filters(
                        block, provider, conf.get("language_code", "en"),
                        gender=voice.get("gender", "Female"),
                    )
                block["preview"].setText(voice.get("preview_text", ""))
                block["speed"].setRange(-30, 30) if is_local else block["speed"].setRange(-50, 50)
                block["speed"].setValue(
                    round((voice["speed"] - 1) * 100) if is_local else voice["speed"]
                )
                block["speed_dirty"] = False
                block["volume"].setValue(voice.get("volume", 0))
                unsupported_tip = (
                    "Not supported by Breeze TTS" if provider == "breeze_gradio" else "Not supported by Kokoro"
                )
                for key in ("volume", "volume_minus", "volume_plus"):
                    block[key].setEnabled(provider == "edge_tts")
                    block[key].setToolTip("" if provider == "edge_tts" else unsupported_tip)
                block["volume_label"].setText("Volume:" if provider == "edge_tts" else "Volume: Not supported")
                self._populate_voice(block, voice.get("voice", ""), voice.get("name", ""))
                self._slider_changed(block, "speed")
                self._slider_changed(block, "volume")
            for combo, field in ((self.src_combo, self._draft["source_field"]),
                                 (self.dst_combo, self._draft["destination_field"])):
                i = combo.findText(field)
                combo.setCurrentIndex(i if i >= 0 else -1)
        finally:
            self._loading = False
        if provider == "kokoro_gradio":
            if self._probe_state != "ready" or _canonical_local_url(self._probe_url) != _canonical_local_url(conf["base_url"]):
                self._probe()
            else:
                self.status_label.setText(f"Kokoro: Ready · {len(self._available)} voices")
        elif provider == "breeze_gradio":
            self._ensure_studio_discovery(conf["base_url"])
        else:
            self._probe_id += 1
            self.status_label.setText("")
            self._request_edge_voices()
        self._refresh_availability()

    def _slot_edited(self, slot_index):
        if not self._loading:
            self._capture()
            self._draft_revision += 1
            self._invalidate_preview(slot=slot_index)

    def _mark_dirty(self, *_):
        if not self._loading:
            self._capture()
            self._draft_revision += 1

    def _url_changed(self):
        provider = self._draft["provider"]
        if self._loading or provider not in _LOCAL_PROVIDERS:
            return
        old = self._draft["provider_configs"][provider]["base_url"]
        self._capture()
        new = self._draft["provider_configs"][provider]["base_url"]
        if old != new:
            self._draft_revision += 1
        if _canonical_local_url(old) != _canonical_local_url(new):
            self._invalidate_preview()
            if provider == "breeze_gradio":
                self._studio_discovery.pop(_canonical_local_url(old), None)
                self._ensure_studio_discovery(new)
            else:
                self._probe()

    def _adjust_slider(self, block, key, delta):
        slider = block[key]
        slider.setValue(max(slider.minimum(), min(slider.maximum(), slider.value() + delta)))

    def _slider_changed(self, block, key="speed"):
        if key == "speed" and not self._loading and self._draft["provider"] in _LOCAL_PROVIDERS:
            block["speed_dirty"] = True
        if not self._loading:
            self._capture()
            self._draft_revision += 1
            self._invalidate_preview(slot=block["index"])
        if key == "speed":
            block["speed_label"].setText(f'{block["speed"].value():+d}%')
            block["speed_minus"].setEnabled(block["speed"].value() > block["speed"].minimum())
            block["speed_plus"].setEnabled(block["speed"].value() < block["speed"].maximum())
        else:
            block["volume_value_label"].setText(f'{block["volume"].value():+d}%' if self._draft["provider"] == "edge_tts" else "")
            if self._draft["provider"] == "edge_tts":
                block["volume_minus"].setEnabled(block["volume"].value() > block["volume"].minimum())
                block["volume_plus"].setEnabled(block["volume"].value() < block["volume"].maximum())

    def _provider_changed(self, *_):
        if self._loading:
            return
        self._capture()
        self._draft["provider"] = self.generate_combo.currentData()
        self._draft_revision += 1
        self._invalidate_preview()
        self._apply_draft()

    def _compact_changed(self, *_):
        if self._loading:
            return
        self._capture()
        self._draft_revision += 1
        self._invalidate_preview()

    def _language_changed(self, *_):
        if self._loading:
            return
        self._capture()
        provider = self._draft["provider"]
        self._invalidate_preview()
        if provider == "edge_tts":
            self._draft["provider_configs"]["edge_tts"]["language_code"] = self.language_combo.currentData() or "en"
            self._request_edge_voices()
            return
        conf = self._draft["provider_configs"][provider]
        lang = self.language_combo.currentData() or "en"
        conf["language"] = lang
        self._draft_revision += 1
        self._loading = True
        try:
            for block, voice in zip(self.voice_blocks, conf["voices"]):
                if provider == "breeze_gradio":
                    self._set_slot_filters(
                        block, provider, lang,
                        category=voice.get("category", "us_female"),
                    )
                    # Update slot category to match the newly chosen language without wiping voice ID (F08).
                    new_cat = breeze_category_for(lang, block["accent"].currentText(), block["gender"].currentText())
                    if new_cat:
                        voice["category"] = new_cat
                    self._populate_voice(block, voice.get("voice", ""), voice.get("name", ""))
                else:
                    self._set_slot_filters(
                        block, provider, lang,
                        accent=voice.get("accent", "American"),
                        gender=voice.get("gender", "Female"),
                    )
                    voice["accent"] = block["accent"].currentText()
                    voice["locale"] = kokoro_locale_for(lang, voice["accent"]) or "en-US"
                    self._populate_voice(block, voice.get("voice", ""))
        finally:
            self._loading = False
        self._refresh_availability()

    def _voice_filter_changed(self, block):
        if self._loading:
            return
        self._capture()
        provider = self._draft["provider"]
        slot_idx = block["index"]
        voice_cfg = self._draft["provider_configs"][provider]["voices"][slot_idx]
        self._invalidate_preview(slot=slot_idx)
        self._loading = True
        try:
            if provider in _LOCAL_PROVIDERS:
                # F08: preserve existing voice ID and hint name across filter changes.
                self._populate_voice(block, voice_cfg.get("voice", ""), voice_cfg.get("name", ""))
            else:
                self._populate_voice(block, "")
        finally:
            self._loading = False
        if provider == "edge_tts":
            self._capture()
        self._draft_revision += 1
        self._refresh_availability()

    def _on_voice_activated(self, slot_index, combo_index):
        if self._loading or combo_index < 0:
            return
        provider = self._draft["provider"]
        if provider not in _LOCAL_PROVIDERS:
            return
        data = self.voice_blocks[slot_index]["voice"].itemData(combo_index)
        voice_cfg = self._draft["provider_configs"][provider]["voices"][slot_index]
        if data == "":
            # F08: explicit user activation of "No voice (clear selection)".
            voice_cfg["voice"] = ""
            if provider == "breeze_gradio":
                voice_cfg["name"] = ""
            combo = self.voice_blocks[slot_index]["voice"]
            combo.blockSignals(True)
            combo.setCurrentIndex(-1)
            combo.blockSignals(False)
            self._draft_revision += 1
            self._invalidate_preview(slot=slot_index)
            self._refresh_availability()
        elif isinstance(data, str) and data:
            voice_cfg["voice"] = data
            if provider == "breeze_gradio":
                looked_up = self._studio_voice_name_lookup(
                    self._draft["provider_configs"]["breeze_gradio"]["base_url"], data
                )
                if looked_up is not None:
                    voice_cfg["name"] = looked_up
            self._draft_revision += 1
            self._invalidate_preview(slot=slot_index)
            self._refresh_availability()

    def _populate_voice(self, block, wanted, saved_name=""):
        provider = self._draft["provider"]
        combo = block["voice"]
        combo.blockSignals(True)
        try:
            combo.clear()
            if provider in _LOCAL_PROVIDERS:
                combo.addItem("No voice (clear selection)", "")
            if provider == "kokoro_gradio":
                lang = self.language_combo.currentData() or self._draft["provider_configs"]["kokoro_gradio"].get("language", "en")
                accent = block["accent"].currentText()
                gender = block["gender"].currentText()
                prefix = kokoro_prefix_for(lang, accent, gender)
                choices = [v for v in self._available if prefix and v.startswith(prefix + "_")]
                for v in choices:
                    rating = RATINGS.get(v, "Unrated")
                    combo.addItem(f"{v[3:].title()} · {accent} {gender} · {rating} ({v})", v)
            elif provider == "breeze_gradio":
                conf = self._draft["provider_configs"]["breeze_gradio"]
                lang = self.language_combo.currentData() or conf.get("language", "en")
                category = breeze_category_for(lang, block["accent"].currentText(), block["gender"].currentText())
                entry = self._studio_entry(conf["base_url"])
                voices = entry["voices"] if entry and entry["state"] == "ready" else []
                matching = [v for v in voices if v["category"] == category]
                counts = {}
                for v in matching:
                    counts[v["name"]] = counts.get(v["name"], 0) + 1
                for v in matching:
                    label = f"{v['name']} ({v['id']})" if counts[v["name"]] > 1 else v["name"]
                    combo.addItem(label, v["id"])
            else:
                lang = self.language_combo.currentData() or "en"
                choices = self._edge_cache.get((lang, block["gender"].currentText()), [])
                for v in choices:
                    combo.addItem("-".join(v.split("-")[-2:]), v)

            if wanted:
                # Search past index 0 for local providers so non-empty ID matches real items.
                i = combo.findData(wanted)
                if i < 0:
                    hint = f"{saved_name} ({wanted})" if (provider == "breeze_gradio" and saved_name) else wanted
                    combo.addItem(f"Unavailable / saved: {hint}", wanted)
                    i = combo.count() - 1
                combo.setCurrentIndex(i)
            else:
                combo.setCurrentIndex(-1)
        finally:
            combo.blockSignals(False)

    def _request_edge_voices(self):
        if self._draft["provider"] != "edge_tts":
            return
        lang = self.language_combo.currentData() or "en"
        self._edge_request += 1
        request = self._edge_request
        self._edge_state = "checking"
        self.status_label.setText("Edge: Loading voices...")
        self._refresh_availability()

        def fetch():
            return {gender: get_voices("Edge-TTS", lang, gender) for gender in ("Female", "Male")}

        def done(values):
            if self._closing or request != self._edge_request or self._draft["provider"] != "edge_tts":
                return
            for gender, voices in values.items():
                self._edge_cache[(lang, gender)] = voices
            self._edge_state = "ready" if any(values.values()) else "unavailable"
            self.status_label.setText("Edge: Ready" if self._edge_state == "ready" else "Edge: No voices returned")
            self._capture()
            self._loading = True
            try:
                for block, voice in zip(self.voice_blocks, self._draft["provider_configs"]["edge_tts"]["voices"]):
                    self._populate_voice(block, voice["voice"])
            finally:
                self._loading = False
            self._refresh_availability()

        def failed(err):
            if self._closing or request != self._edge_request or self._draft["provider"] != "edge_tts":
                return
            self._edge_state = "unavailable"
            self.status_label.setText(f"Edge: Voice list unavailable · {err[:120]}")
            self._refresh_availability()

        _task(fetch, done, failed)

    def _retry_probe(self, *_):
        provider = self._draft["provider"]
        if provider == "breeze_gradio":
            old = self._draft["provider_configs"]["breeze_gradio"]["base_url"]
            self._capture()
            new = self._draft["provider_configs"]["breeze_gradio"]["base_url"]
            if _canonical_local_url(old) != _canonical_local_url(new):
                self._studio_discovery.pop(_canonical_local_url(old), None)
                self._invalidate_preview()
            self._ensure_studio_discovery(new, force_retry=True)
        elif provider == "kokoro_gradio":
            self._probe()

    def _apply_studio_status_to_ui(self, entry):
        state = entry["state"]
        if state == "checking":
            self.status_label.setText("Breeze TTS: Checking...")
        elif state == "ready":
            count = len(entry["voices"])
            self.status_label.setText(
                f"Breeze TTS: Ready · {count} voices" if count else "Breeze TTS: Ready · No saved voices"
            )
        else:
            self.status_label.setText(f"Breeze TTS: Unavailable · {entry['error'][:150]}")

    def _repopulate_local_slots_from_draft(self, provider):
        conf = self._draft["provider_configs"][provider]
        self._loading = True
        try:
            current_lang = self.language_combo.currentData() or conf.get("language", "en")
            self._set_languages(provider)
            idx = self.language_combo.findData(current_lang)
            if idx >= 0:
                self.language_combo.blockSignals(True)
                self.language_combo.setCurrentIndex(idx)
                self.language_combo.blockSignals(False)
            for block, voice in zip(self.voice_blocks, conf["voices"]):
                self._populate_voice(block, voice.get("voice", ""), voice.get("name", ""))
        finally:
            self._loading = False

    def _ensure_studio_discovery(self, url, *, force_retry=False):
        canon = _canonical_local_url(url)
        entry = self._studio_discovery.get(canon)
        if entry is not None:
            if entry["state"] in ("checking", "ready") or (entry["state"] == "unavailable" and not force_retry):
                if self._draft["provider"] == "breeze_gradio":
                    self._apply_studio_status_to_ui(entry)
                    self._repopulate_local_slots_from_draft("breeze_gradio")
                    self._refresh_availability()
                return

        self._studio_gen += 1
        req_gen = self._studio_gen
        entry = {"gen": req_gen, "state": "checking", "voices": [], "error": ""}
        self._studio_discovery[canon] = entry
        if self._draft["provider"] == "breeze_gradio":
            self._apply_studio_status_to_ui(entry)
            self._repopulate_local_slots_from_draft("breeze_gradio")
            self._refresh_availability()

        def fetch():
            return create_provider("audio", "breeze_gradio", {}).probe({"base_url": url})

        def done(voices):
            if self._closing:
                return
            cur = self._studio_discovery.get(canon)
            if cur is None or cur["gen"] != req_gen:
                return
            cur["state"] = "ready"
            cur["voices"] = list(voices)
            cur["error"] = ""
            if (
                self._draft["provider"] == "breeze_gradio"
                and _canonical_local_url(self._draft["provider_configs"]["breeze_gradio"]["base_url"]) == canon
            ):
                self._apply_studio_status_to_ui(cur)
                self._repopulate_local_slots_from_draft("breeze_gradio")
                self._refresh_availability()

        def failed(err):
            if self._closing:
                return
            cur = self._studio_discovery.get(canon)
            if cur is None or cur["gen"] != req_gen:
                return
            cur["state"] = "unavailable"
            cur["voices"] = []
            cur["error"] = _safe_error_text(err)
            if (
                self._draft["provider"] == "breeze_gradio"
                and _canonical_local_url(self._draft["provider_configs"]["breeze_gradio"]["base_url"]) == canon
            ):
                self._apply_studio_status_to_ui(cur)
                self._repopulate_local_slots_from_draft("breeze_gradio")
                self._refresh_availability()

        _task(fetch, done, failed)

    def _mark_studio_disconnected(self, canonical_url, expected_gen, err_text):
        """F16: transition ready Studio endpoint to unavailable on explicit connection failure."""
        if self._closing or not canonical_url or expected_gen is None:
            return
        safe_err = _safe_error_text(err_text)
        if not is_local_connection_error_message(safe_err):
            return
        entry = self._studio_discovery.get(canonical_url)
        if entry is None or entry["state"] != "ready" or entry["gen"] != expected_gen:
            return
        entry["state"] = "unavailable"
        entry["voices"] = []
        entry["error"] = safe_err
        if (
            self._draft["provider"] == "breeze_gradio"
            and _canonical_local_url(self._draft["provider_configs"]["breeze_gradio"]["base_url"]) == canonical_url
        ):
            self._apply_studio_status_to_ui(entry)
            self._repopulate_local_slots_from_draft("breeze_gradio")
            self._refresh_availability()

    def _probe(self, *_):
        if self._draft["provider"] != "kokoro_gradio":
            return
        self._capture()
        self._probe_id += 1
        request = self._probe_id
        url = self._draft["provider_configs"]["kokoro_gradio"]["base_url"]
        canon = _canonical_local_url(url)
        self._probe_url = url
        self._probe_state = "checking"
        self.status_label.setText("Kokoro: Checking...")
        self._refresh_availability()

        def fetch():
            return create_provider("audio", "kokoro_gradio", {}).probe({"base_url": url})

        def done(voices):
            if self._closing or request != self._probe_id or self._draft["provider"] != "kokoro_gradio":
                return
            if _canonical_local_url(self._draft["provider_configs"]["kokoro_gradio"]["base_url"]) != canon:
                self._probe()
                return
            self._available = list(voices)
            self._probe_state = "ready"
            self.status_label.setText(f"Kokoro: Ready · {len(voices)} voices")
            self._repopulate_local_slots_from_draft("kokoro_gradio")
            self._refresh_availability()

        def failed(err):
            if self._closing or request != self._probe_id or self._draft["provider"] != "kokoro_gradio":
                return
            if _canonical_local_url(self._draft["provider_configs"]["kokoro_gradio"]["base_url"]) != canon:
                self._probe()
                return
            self._available = []
            self._probe_state = "unavailable"
            self.status_label.setText(f"Kokoro: Unavailable · {_safe_error_text(err)[:150]}")
            self._repopulate_local_slots_from_draft("kokoro_gradio")
            self._refresh_availability()

        _task(fetch, done, failed)

    def _refresh_availability(self):
        provider = self._draft["provider"]
        if provider == "edge_tts":
            ready = self._edge_state == "ready"
            show_retry = False
            enable_retry = False
        elif provider == "kokoro_gradio":
            ready = self._probe_state == "ready"
            show_retry = True
            enable_retry = not self._running
        else:
            entry = self._studio_entry(self._draft["provider_configs"]["breeze_gradio"]["base_url"])
            state = entry["state"] if entry else "unprobed"
            ready = state == "ready" and bool(entry["voices"])
            show_retry = state == "unavailable"
            enable_retry = (state == "unavailable") and not self._running
        self.retry_button.setVisible(show_retry)
        self.retry_button.setEnabled(enable_retry)
        pending_slot = self._preview_pending["slot"] if self._preview_pending else None
        for i, block in enumerate(self.voice_blocks):
            block["button"].setEnabled(ready and not self._running and pending_slot != i)
        parent = self.parent()
        if parent is not None and hasattr(parent, "generate_button") and getattr(parent, "tab_widget", None) is not None:
            if parent.tab_widget.currentWidget() is self:
                parent.generate_button.setEnabled(not self._running and ready)

    def _save(self, profile_id, profile):
        old_profile_id = self._profile_id
        new_audio = copy.deepcopy(self._audio)
        new_audio["profiles"][profile_id] = copy.deepcopy(profile)
        new_audio["last_profile_id"] = profile_id
        validate_audio(new_audio)
        self._revision = self.cfg.replace_audio(new_audio, expected_revision=self._revision)
        self._audio = new_audio
        self._profile_id = profile_id
        self._draft = copy.deepcopy(profile)
        self._saved = copy.deepcopy(profile)
        if profile_id != old_profile_id and hasattr(self, "_invalidate_preview"):
            self._invalidate_preview()
        self._refresh_profiles(profile["name"])
        return True

    def save_profile(self, *_):
        name = self.profile_combo.currentText().strip()
        if not name:
            showWarning("Enter a Profile name before saving.")
            return False
        if len(name) > 100:
            showWarning("Profile name must be 100 characters or fewer.")
            return False
        self._capture()
        existing_id = self._profile_for_name(name)
        if existing_id and existing_id != self._profile_id:
            answer = QMessageBox.question(
                self, "Overwrite Audio Profile",
                f'Profile "{name}" already exists. Replace its saved settings?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return False
        pid = existing_id or new_profile_id()
        profile = copy.deepcopy(self._draft)
        profile["name"] = name
        try:
            return self._save(pid, profile)
        except Exception as exc:
            showWarning(f"Could not save Audio Profile: {exc}")
            return False

    def _activate_profile(self, pid):
        profile = copy.deepcopy(self._audio["profiles"][pid])
        try:
            new_audio = copy.deepcopy(self._audio)
            new_audio["last_profile_id"] = pid
            self._revision = self.cfg.replace_audio(new_audio, expected_revision=self._revision)
            self._audio = new_audio
        except Exception as exc:
            showWarning(f"Could not select Audio Profile: {exc}")
            return False
        self._profile_id = pid
        self._draft = profile
        self._saved = copy.deepcopy(profile)
        if hasattr(self, "_invalidate_preview"):
            self._invalidate_preview()
        self._refresh_profiles(profile["name"])
        self._apply_draft()
        return True

    def delete_profile(self, *_):
        pid = self._selected_profile_id()
        if not pid:
            showWarning("Choose a saved Profile from the list before deleting.")
            return False
        if len(self._audio["profiles"]) <= 1:
            showWarning("The last Audio Profile cannot be deleted.")
            return False
        if pid == self._profile_id and not self._confirm_discard():
            return False
        name = self._audio["profiles"][pid]["name"]
        if QMessageBox.question(
                self, "Delete Audio Profile",
                f'Delete saved Profile "{name}"? This does not delete Anki audio.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return False
        new_audio = copy.deepcopy(self._audio)
        del new_audio["profiles"][pid]
        if new_audio["last_profile_id"] == pid:
            new_audio["last_profile_id"] = None
        try:
            self._revision = self.cfg.replace_audio(new_audio, expected_revision=self._revision)
            self._audio = new_audio
            if self._profile_id == pid:
                self._profile_id = None
                self._saved = copy.deepcopy(self._draft)
                self._invalidate_preview()
            self._refresh_profiles("")
            return True
        except Exception as exc:
            showWarning(f"Could not delete Profile: {exc}")
            return False

    def can_close(self):
        if self._close_ready:
            self._closing = True
            self._invalidate_preview()
            self._studio_discovery.clear()
            stop_previews()
            return True
        if not self._confirm_discard():
            return False
        if self._running:
            self._close_pending = True
            self.request_cancel()
            self.status_label.setText("Cancelling current audio; closing when the worker returns...")
            return False
        self._closing = True
        self._invalidate_preview()
        self._studio_discovery.clear()
        stop_previews()
        return True

    def request_cancel(self):
        self._cancelled = True
        self._settle_pending_edge_dispatch()

    def _validate_single_slot_for_preview(self, provider, conf, index):
        voice = conf["voices"][index]
        if not voice.get("enabled") or not voice.get("voice"):
            raise ValueError("Enable and configure this Voice first.")
        if provider == "kokoro_gradio":
            if self._probe_state != "ready":
                raise ValueError("Kokoro is unavailable. Retry first.")
            if voice["voice"] not in self._available:
                raise ValueError("This Kokoro voice is unavailable.")
            meta = kokoro_metadata_for_voice(voice["voice"])
            if meta is None or meta[0] != conf.get("language"):
                raise ValueError("This Kokoro voice does not match the selected Language.")
            if meta[2] != voice.get("accent") or meta[3] != voice.get("gender"):
                raise ValueError("This Kokoro voice does not match the selected Accent/Gender.")
        elif provider == "breeze_gradio":
            entry = self._studio_entry(conf["base_url"])
            if not entry or entry["state"] != "ready":
                raise ValueError("Breeze TTS is unavailable. Retry first.")
            if not entry["voices"]:
                raise ValueError("Breeze TTS has no saved voices.")
            matched = next((v for v in entry["voices"] if v["id"] == voice["voice"]), None)
            if matched is None:
                raise ValueError("This Breeze TTS voice is unavailable.")
            cat = voice.get("category")
            if cat not in BREEZE_CATEGORY_MAP or BREEZE_CATEGORY_MAP[cat][0] != conf.get("language"):
                raise ValueError("This Breeze TTS voice does not match the selected Language.")
            if matched["category"] != cat:
                raise ValueError("This Breeze TTS voice does not match the selected Category.")

    def _preview_context_matches(self, pending):
        if (
            self._closing
            or self._running
            or pending is None
            or self._preview_pending is not pending
        ):
            return False
        provider = self._draft["provider"]
        if provider != pending["provider"] or self._profile_id != pending["profile_id"]:
            return False
        if provider in _LOCAL_PROVIDERS:
            cur_url = _canonical_local_url(self._draft["provider_configs"][provider]["base_url"])
            if cur_url != pending["canonical_url"]:
                return False
            if bool(self._draft["provider_configs"][provider].get("compact", True)) != pending.get("compact"):
                return False
        return True

    def _preview(self, index):
        self._capture()
        provider = self._draft["provider"]
        conf = self._draft["provider_configs"][provider]
        try:
            self._validate_single_slot_for_preview(provider, conf, index)
        except ValueError as exc:
            showWarning(str(exc))
            return
        config = copy.deepcopy(conf["voices"][index])
        if provider in _LOCAL_PROVIDERS:
            config["base_url"] = conf["base_url"]
            config["compact"] = bool(conf.get("compact", True))
        else:
            config["pitch"] = 0
        text = self.voice_blocks[index]["preview"].text().strip() or "Hello from AINotePro!"
        if provider in _LOCAL_PROVIDERS and len(text) > MAX_TEXT:
            showWarning(f"Preview text must be {MAX_TEXT} characters or fewer.")
            return

        self._preview_gen += 1
        req_gen = self._preview_gen
        canon_url = _canonical_local_url(conf["base_url"]) if provider in _LOCAL_PROVIDERS else ""
        studio_gen = None
        if provider == "breeze_gradio":
            entry = self._studio_entry(conf["base_url"])
            studio_gen = entry["gen"] if entry else None
        pending = {
            "gen": req_gen,
            "slot": index,
            "provider": provider,
            "profile_id": self._profile_id,
            "canonical_url": canon_url,
            "studio_gen": studio_gen,
            "compact": config["compact"] if provider in _LOCAL_PROVIDERS else None,
            "text": text,
            "voice": copy.deepcopy(config),
        }
        self._preview_pending = pending
        self._refresh_availability()

        def work():
            return create_provider("audio", provider, {}).generate(text, config)

        def done(data):
            if not self._preview_context_matches(pending) or pending["gen"] != self._preview_gen:
                return
            self._preview_pending = None
            self._refresh_availability()
            try:
                play_preview(data)
            except Exception as exc:
                showWarning(f"Preview failed: {_safe_error_text(exc)}")

        def failed(err):
            if not self._preview_context_matches(pending) or pending["gen"] != self._preview_gen:
                return
            safe_err = _safe_error_text(err)
            self._preview_pending = None
            if pending["provider"] == "breeze_gradio":
                self._mark_studio_disconnected(
                    pending["canonical_url"], pending.get("studio_gen"), safe_err
                )
            self._refresh_availability()
            showWarning(f"Preview failed: {safe_err}")

        _task(work, done, failed)

    def _refresh_editor(self, nid):
        editor = self.editor or getattr(self.browser, "editor", None)
        note = getattr(editor, "note", None) if editor else None
        if note and getattr(note, "id", None) == nid:
            for method in ("loadNoteKeepingFocus", "loadNote"):
                fn = getattr(editor, method, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass
                    break

    def _confirm_write_risk(self, note_ids, src, dst):
        risks = []
        if src == dst:
            risks.append("Source and destination are the same field.")
        if len(note_ids) > 1:
            risks.append(f"This will process {len(note_ids)} notes.")
        if self.replace_check.isChecked():
            risks.append(
                "Replace is enabled: all existing audio references in the destination field "
                "(including human recordings and other sources) will be replaced."
            )
        if not risks:
            return True
        return QMessageBox.question(
            self, "Confirm Audio", "\n".join(risks) + "\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        ) == QMessageBox.StandardButton.Yes

    def on_generate_tts(self):
        if self._running:
            return
        self._capture()
        col = getattr(mw, "col", None)
        epoch = self._collection_epoch
        if not _collection_is_open(col):
            showWarning("No active Anki collection is open.")
            return
        db_ref = getattr(col, "db", _NO_DB)
        ids = self._selected_note_ids()
        src, dst = self._draft["source_field"], self._draft["destination_field"]
        if not ids or not src or not dst:
            showWarning("Select notes and valid Source/Destination fields.")
            return
        try:
            validate_batch_note_types(ids, col.get_note, (src, dst))
        except Exception as exc:
            showWarning(str(exc))
            return

        provider = self._draft["provider"]
        if provider == "kokoro_gradio" and self._probe_state != "ready":
            showWarning("Kokoro is offline; retry before generating.")
            return
        if provider == "breeze_gradio":
            entry = self._studio_entry(self._draft["provider_configs"]["breeze_gradio"]["base_url"])
            if not entry or entry["state"] != "ready":
                showWarning("Breeze TTS is offline; retry before generating.")
                return
            if not entry["voices"]:
                showWarning("Breeze TTS has no saved voices.")
                return

        config = copy.deepcopy(self._draft["provider_configs"][provider])
        if provider in _LOCAL_PROVIDERS:
            config["compact"] = bool(config.get("compact", True))
        if provider == "edge_tts":
            for voice in config["voices"]:
                voice["pitch"] = 0
        voices = config["voices"]
        try:
            validate_audio({
                "schema_version": 2,
                "profiles": {"legacy-edge-default": self._draft},
                "last_profile_id": "legacy-edge-default",
                "migration": {"legacy_edge_v1_done": True},
            })
            active = [(i + 1, v) for i, v in enumerate(voices) if v["enabled"]]
            if not active:
                raise ValueError("No enabled Voice")
            if provider == "kokoro_gradio":
                unavailable = [i for i, v in active if v["voice"] not in self._available]
            elif provider == "breeze_gradio":
                available_ids = {v["id"] for v in entry["voices"]}
                unavailable = [i for i, v in active if v["voice"] not in available_ids]
            else:
                if self._edge_state != "ready":
                    raise ValueError("Edge voice list is not ready")
                lang = config["language_code"]
                unavailable = [
                    i for i, v in active
                    if v["voice"] not in self._edge_cache.get((lang, v["gender"]), [])
                ]
            if unavailable:
                raise ValueError(
                    "Enabled Voice block(s) unavailable: "
                    + ", ".join(map(str, unavailable))
                    + ". Disable or reconfigure them; random weights were not changed."
                )
        except Exception as exc:
            showWarning(f"Audio settings are invalid: {exc}")
            return

        if not self._confirm_write_risk(ids, src, dst):
            return
        # Re-verify the exact open Collection instance after confirmation (F10).
        if (
            self._collection_epoch != epoch
            or getattr(mw, "col", None) is not col
            or not _collection_is_open(col)
            or (db_ref is not _NO_DB and getattr(col, "db", None) is not db_ref)
        ):
            showWarning("Anki collection closed or changed; audio batch was not started.")
            return

        self._invalidate_preview()
        self._batch_id += 1
        token = {
            "id": self._batch_id,
            "col": col,
            "db": db_ref,
            "epoch": epoch,
            "invalidated": False,
            "counted": set(),
        }
        self._batch_token = token
        studio_canon = _canonical_local_url(config["base_url"]) if provider == "breeze_gradio" else ""
        studio_gen = entry["gen"] if provider == "breeze_gradio" else None
        self._snapshot = dict(
            provider=provider, config=config, voices=copy.deepcopy(voices),
            source=src, destination=dst, replace=self.replace_check.isChecked(),
            collection=col, studio_canon=studio_canon, studio_gen=studio_gen,
        )
        self._items = ids
        self._cursor = 0
        self._results = {}
        self._cancelled = False
        self._running = True
        self._next_edge_request_at = 0.0
        self._edge_dispatch_gen += 1
        self._edge_pending_dispatch = None
        self._undo_id = None
        self._halt_reason = None
        self._close_pending = False
        self._close_ready = False
        self._progress = QProgressDialog("Generating audio...", "Cancel", 0, len(ids), self)
        self._progress.setWindowTitle("AINotePro Audio")
        self._progress.setMinimumDuration(0)
        self._progress.canceled.connect(self.request_cancel)
        self._progress.show()
        self._refresh_availability()
        self._next(token)

    def _count(self, category):
        self._results[category] = self._results.get(category, 0) + 1

    def _count_note(self, token, item_index, category):
        """Record at most one final outcome per batch note index (F19)."""
        if token is not None and item_index is not None:
            counted = token.setdefault("counted", set())
            if item_index in counted:
                return False
            counted.add(item_index)
        self._count(category)
        return True

    def _build_note_snapshot(self, col, nid, spec, token, item_index):
        note = col.get_note(nid)
        src, dst = spec["source"], spec["destination"]
        if src not in note or dst not in note:
            self._count_note(token, item_index, "skipped_invalid_fields")
            return None
        raw = get_field_content(note, src, "")
        text = _spoken_text(raw)
        if not text:
            self._count_note(token, item_index, "skipped_empty")
            return None
        if spec["provider"] in _LOCAL_PROVIDERS and len(text) > MAX_TEXT:
            self._count_note(token, item_index, "failed_validation")
            return None
        original = get_field_content(note, dst, "")
        had_sound = bool(SOUND_RE.search(original))
        if had_sound and not spec["replace"]:
            self._count_note(token, item_index, "skipped_existing_audio")
            return None
        voice = _select_voice(spec["voices"])
        if spec["provider"] in _LOCAL_PROVIDERS:
            voice["base_url"] = spec["config"]["base_url"]
            voice["compact"] = bool(spec["config"].get("compact", True))
        return (nid, raw, original, had_sound, text, voice)

    def _start_synthesis_task(self, token, item_index, nid, spec, snapshot):
        def work():
            return create_provider("audio", spec["provider"], {}).generate(snapshot[4], snapshot[5])

        def done(data):
            if self._closing or token is not self._batch_token:
                return
            if spec["provider"] == "edge_tts":
                self._next_edge_request_at = time.monotonic() + 0.5
            if not self._batch_collection_valid(token):
                self._count_note(token, item_index, "cancelled")
                self._stop_batch("Anki collection closed or changed; late audio was discarded.")
                self._finish(token)
                return
            if self._cancelled:
                self._count_note(token, item_index, "cancelled")
            else:
                self._commit(snapshot, data, token, item_index)
            self._advance(token)

        def failed(err):
            if self._closing or token is not self._batch_token:
                return
            if spec["provider"] == "edge_tts":
                self._next_edge_request_at = time.monotonic() + 0.5
            if not self._batch_collection_valid(token):
                self._count_note(token, item_index, "cancelled")
                self._stop_batch("Anki collection closed or changed; batch stopped.")
                self._finish(token)
                return
            if self._cancelled:
                self._count_note(token, item_index, "cancelled")
            else:
                safe_err = _safe_error_text(err)
                category = safe_err.split(":", 1)[0]
                if category not in ("failed_download", "failed_validation", "failed_probe", "failed_synthesis"):
                    category = "failed_synthesis"
                self._count_note(token, item_index, category)
                print(f"[AINotePro Audio] {category} note={nid}: {safe_err}")
                if spec["provider"] == "breeze_gradio":
                    self._mark_studio_disconnected(spec.get("studio_canon"), spec.get("studio_gen"), safe_err)
            self._advance(token)

        _task(work, done, failed)

    def _try_dispatch_edge(self, token, dispatch_gen, item_index, nid, spec, snapshot, *, initial=False):
        if (
            self._closing
            or not self._running
            or token is not self._batch_token
            or dispatch_gen != self._edge_dispatch_gen
        ):
            return
        if not initial and self._edge_pending_dispatch is None:
            return
        if not self._batch_collection_valid(token):
            self._edge_pending_dispatch = None
            self._count_note(token, item_index, "cancelled")
            self._stop_batch("Anki collection closed or changed; batch stopped.")
            self._finish(token)
            return
        if self._cancelled:
            self._edge_pending_dispatch = None
            self._count_note(token, item_index, "cancelled")
            self._finish(token)
            return

        remaining = self._next_edge_request_at - time.monotonic()
        if remaining > 0:
            self._edge_pending_dispatch = (token, item_index)
            delay_ms = max(1, int(math.ceil(remaining * 1000.0)))
            QTimer.singleShot(
                delay_ms,
                lambda t=token, g=dispatch_gen, idx=item_index, n=nid, s=spec, snap=snapshot:
                    self._try_dispatch_edge(t, g, idx, n, s, snap, initial=False),
            )
            return

        self._edge_pending_dispatch = None
        if not initial:
            try:
                snapshot = self._build_note_snapshot(token["col"], nid, spec, token, item_index)
            except Exception as exc:
                if not self._batch_collection_valid(token):
                    self._count_note(token, item_index, "cancelled")
                    self._stop_batch("Anki collection closed or changed; batch stopped.")
                    self._finish(token)
                    return
                self._count_note(token, item_index, "failed_validation")
                print(f"[AINotePro Audio] snapshot {nid}: {type(exc).__name__}")
                self._advance(token)
                return
            if snapshot is None:
                self._advance(token)
                return
        self._start_synthesis_task(token, item_index, nid, spec, snapshot)

    def _next(self, token=None):
        token = token or self._batch_token
        if self._closing or token is not self._batch_token:
            return
        if not self._batch_collection_valid(token):
            self._stop_batch("Anki collection closed or changed; batch stopped without further writes.")
            self._finish(token)
            return
        if self._cancelled or self._cursor >= len(self._items):
            self._finish(token)
            return

        col = token["col"]
        item_index = self._cursor
        nid = self._items[item_index]
        self._cursor += 1
        spec = self._snapshot
        try:
            snapshot = self._build_note_snapshot(col, nid, spec, token, item_index)
        except Exception as exc:
            if not self._batch_collection_valid(token):
                self._count_note(token, item_index, "cancelled")
                self._stop_batch("Anki collection closed or changed; batch stopped.")
                self._finish(token)
                return
            self._count_note(token, item_index, "failed_validation")
            print(f"[AINotePro Audio] snapshot {nid}: {type(exc).__name__}")
            self._advance(token)
            return
        if snapshot is None:
            self._advance(token)
            return

        if spec["provider"] == "edge_tts":
            self._edge_dispatch_gen += 1
            self._try_dispatch_edge(token, self._edge_dispatch_gen, item_index, nid, spec, snapshot, initial=True)
            return
        self._start_synthesis_task(token, item_index, nid, spec, snapshot)

    def _stop_batch(self, reason):
        """Stop dispatch without altering already committed notes."""
        if not self._halt_reason:
            self._halt_reason = reason
        self._cancelled = True
        print(f"[AINotePro Audio] BATCH STOPPED: {reason}")

    def _commit(self, snapshot, data, token=None, item_index=None):
        token = token or self._batch_token
        if self._closing or token is not self._batch_token:
            return
        col = token["col"]
        nid, raw, original, had_sound, _text, _voice = snapshot
        spec = self._snapshot

        counted = False

        def record_once(category):
            nonlocal counted
            if not counted:
                self._count_note(token, item_index, category)
                counted = True

        if not self._batch_collection_valid(token):
            record_once("cancelled")
            self._stop_batch("Anki collection closed or changed before commit; nothing written.")
            return
        if self._cancelled:
            record_once("cancelled")
            return

        attempted_note_update = False
        confirmed_persisted = False

        try:
            note = col.get_note(nid)
            src, dst = spec["source"], spec["destination"]
            if src not in note or dst not in note or note[src] != raw or note[dst] != original:
                record_once("conflict_skipped")
                return
            if not spec["replace"] and SOUND_RE.search(original):
                record_once("conflict_skipped")
                return

            add = getattr(col, "add_custom_undo_entry", None)
            merge = getattr(col, "merge_undo_entries", None)
            if not callable(add) or not callable(merge):
                record_once("failed_commit")
                self._stop_batch("Anki single-step undo API unavailable; no media was written")
                return

            # Final cancellation and Collection identity gate before any side effect.
            if not self._batch_collection_valid(token):
                record_once("cancelled")
                self._stop_batch("Anki collection closed or changed before commit; nothing written.")
                return
            if self._cancelled:
                record_once("cancelled")
                return

            self._committing = True
            try:
                if self._undo_id is None:
                    try:
                        self._undo_id = add("AINotePro audio generation")
                    except Exception as exc:
                        record_once("failed_commit")
                        self._stop_batch(f"Cannot create Anki undo group: {exc}")
                        return
                if not self._batch_collection_valid(token):
                    record_once("failed_commit")
                    self._stop_batch("Anki collection invalidated before media write; stopped")
                    return
                try:
                    filename = add_audio_to_media_collection(
                        data, f"ainotepro-{nid}.mp3", col=col
                    )
                except Exception as exc:
                    record_once("failed_commit")
                    print(f"[AINotePro Audio] media write failed note={nid}: {exc}")
                    if not self._batch_collection_valid(token):
                        self._stop_batch("Anki collection invalidated during media write; stopped")
                    return

                if not self._batch_collection_valid(token):
                    record_once("failed_commit")
                    self._stop_batch("Anki collection invalidated before note update; stopped")
                    return

                tag = f"[sound:{filename}]"
                if had_sound:
                    remainder = SOUND_RE.sub("", original)
                    if remainder == "":
                        content = tag
                    elif remainder[-1].isspace():
                        content = remainder + tag
                    else:
                        content = remainder + " " + tag
                else:
                    content = (original + " " + tag).strip()
                note[dst] = content
                update_error = None
                attempted_note_update = True
                try:
                    col.update_note(note)
                except Exception as exc:
                    update_error = exc

                # Re-read only from the frozen original Collection to verify persistence (F10/F12).
                if not self._batch_collection_valid(token):
                    record_once("commit_unverified")
                    self._stop_batch(
                        f"Anki collection became invalid after updating note {nid}; "
                        "cannot confirm persistence"
                    )
                    return
                try:
                    persisted = col.get_note(nid)[dst] == content
                except Exception as exc:
                    record_once("commit_unverified")
                    self._stop_batch(
                        f"Cannot determine whether note {nid} was committed: {exc}; "
                        "inspect the note and its media before retrying"
                    )
                    return

                if not persisted:
                    record_once("failed_commit")
                    if update_error:
                        print(f"[AINotePro Audio] note update failed note={nid}: {update_error}")
                    self._stop_batch(
                        f"Note {nid} did not retain its audio reference; "
                        "inspect collection and unreferenced media before retrying"
                    )
                    return

                confirmed_persisted = True
                record_once("success")
                undo_error = None
                if self._batch_collection_valid(token):
                    try:
                        merge(self._undo_id)
                    except Exception as exc:
                        undo_error = exc
                        self._stop_batch(
                            f"Undo grouping failed after note {nid} was written: {exc}; "
                            "inspect the note manually and no further notes will be submitted"
                        )
                else:
                    undo_error = RuntimeError("Collection invalidated before undo merge")
                    self._stop_batch(
                        f"Collection invalidated after note {nid} was written; "
                        "inspect the note manually and no further notes will be submitted"
                    )

                if update_error:
                    print(f"[AINotePro Audio] note={nid} persisted despite update exception: {update_error}")
                if undo_error:
                    print(f"[AINotePro Audio] note={nid} persisted; undo grouping requires manual review")
                if self._batch_collection_valid(token):
                    self._refresh_editor(nid)
            finally:
                self._committing = False
        except Exception as exc:
            if not counted:
                if confirmed_persisted:
                    record_once("success")
                elif attempted_note_update:
                    record_once("commit_unverified")
                else:
                    record_once("failed_commit")
            if not self._halt_reason:
                self._stop_batch(f"Unexpected commit error for note {nid}: {exc}")

    def _advance(self, token=None):
        token = token or self._batch_token
        if not self._running or self._closing or token is not self._batch_token:
            return
        self._progress.setValue(self._cursor)
        if not self._batch_collection_valid(token):
            self._stop_batch("Anki collection closed or changed; batch stopped.")
            self._finish(token)
            return
        QTimer.singleShot(0, lambda t=token: self._next(t))

    def _finish(self, token=None):
        if not self._running or self._closing:
            return
        if token is not None and token is not self._batch_token:
            return
        self._edge_pending_dispatch = None
        self._edge_dispatch_gen += 1
        if self._cancelled:
            if token is not None:
                for idx in range(self._cursor, len(self._items)):
                    self._count_note(token, idx, "cancelled")
            else:
                self._results["cancelled"] = self._results.get("cancelled", 0) + len(self._items) - self._cursor
        col_valid = self._batch_collection_valid(token)
        self._running = False
        self._batch_token = None
        self._progress.close()
        self._refresh_availability()
        if col_valid:
            try:
                mw.reset()
            except Exception:
                pass
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(self._results.items()))
        message = "Audio batch complete. " + (summary or "No notes changed.")
        if self._halt_reason:
            message += "\nSTOPPED: " + self._halt_reason
        print("[AINotePro Audio] " + message)
        showInfo(message)
        if self._close_pending:
            self._close_ready = True
            QTimer.singleShot(0, lambda: self.window().reject())

    def closeEvent(self, event):
        if not self.can_close():
            event.ignore()
            return
        super().closeEvent(event)
