"""Cache-first Resource browser tab for official public recipes and demo decks."""
from __future__ import annotations

import html
import threading
from typing import Any, Callable, Dict, Optional

from aqt.qt import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPixmap,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    Qt,
    QVBoxLayout,
    QWidget,
)
from aqt.utils import openLink, showInfo, showWarning

from ..config.manager import ConfigManager
from ..core.async_task import AsyncTask
from ..core.public_resources import (
    CATEGORIES,
    CATEGORY_LABELS,
    CatalogSnapshot,
    DemoDeckEntry,
    IMPORTABLE_RECIPE_MODES,
    RecipeEntry,
    filter_resources,
    format_byte_size,
    validate_use_case_url,
)
from ..services.public_resources import PublicResourceService, safe_unlink
from .public_deck_import import PublicDeckImportCoordinator, check_deck_import_eligibility
from .website_link import website_link

EMPTY_CACHE_MESSAGE = "Click Refresh to load public resources."
DEFAULT_PROMPT_PLACEHOLDER = "Select a recipe to load its prompt."
_RESOURCE_WORKERS: set[Any] = set()  # Keep QThreads alive until finished.


class ResourceTab(QWidget):
    """Read-only browser and selective importer for official public resources."""

    def __init__(
        self,
        parent=None,
        *,
        text_tab=None,
        service: Optional[PublicResourceService] = None,
        task_launcher: Optional[Callable[[Callable[[], Any], Callable[[Any], None], Callable[[str], None]], Any]] = None,
        config_factory: Optional[Callable[[], ConfigManager]] = None,
        coordinator_factory: Optional[Callable[..., PublicDeckImportCoordinator]] = None,
        eligibility_checker: Optional[Callable[[DemoDeckEntry], tuple[bool, str]]] = None,
        confirm_callback: Optional[Callable[[str, str], bool]] = None,
        open_link_fn: Optional[Callable[[str], None]] = None,
        show_info_fn: Optional[Callable[[str], None]] = None,
        show_warning_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.text_tab = text_tab
        self.service = service or PublicResourceService()
        self._task_launcher = task_launcher or self._default_task_launcher
        self._config_factory = config_factory or ConfigManager
        self._coordinator_factory = coordinator_factory or PublicDeckImportCoordinator
        self._eligibility_checker = eligibility_checker or check_deck_import_eligibility
        self._confirm_callback = confirm_callback or self._default_confirm
        self._open_link_fn = open_link_fn or openLink
        self._show_info_fn = show_info_fn or showInfo
        self._show_warning_fn = show_warning_fn or showWarning

        self._closing = False
        self._snapshot: Optional[CatalogSnapshot] = None
        self._view_kind = "recipe"
        self._locale = "en"
        self._category_filter: Optional[str] = None
        self._selected_id: Optional[str] = None

        self._loaded_prompts: Dict[tuple[str, str, str], str] = {}
        self._loaded_previews: Dict[tuple[str, str, str], bytes] = {}

        self._refresh_in_flight = False
        self._refresh_generation = 0
        self._refresh_cancel: Optional[threading.Event] = None

        self._selection_generation = 0
        self._asset_cancel: Optional[threading.Event] = None

        self._download_in_flight = False
        self._download_generation = 0
        self._download_cancel: Optional[threading.Event] = None
        self._active_deck_coordinator: Optional[PublicDeckImportCoordinator] = None
        self._related_buttons: list[QPushButton] = []

        self._build_ui()
        self._load_initial_cache()

    def _default_task_launcher(
        self,
        fn: Callable[[], Any],
        on_ok: Callable[[Any], None],
        on_err: Callable[[str], None],
    ) -> AsyncTask:
        task = AsyncTask(fn)
        _RESOURCE_WORKERS.add(task)

        def handle_ok(result):
            _RESOURCE_WORKERS.discard(task)
            on_ok(result)

        def handle_err(message):
            _RESOURCE_WORKERS.discard(task)
            on_err(message)

        task.finished_ok.connect(handle_ok)
        task.failed.connect(handle_err)
        task.start()
        return task

    def _default_confirm(self, title: str, message: str) -> bool:
        return (
            QMessageBox.question(
                self,
                title,
                message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        header_row = QHBoxLayout()
        header_label = QLabel(
            '<div style="font-size:14px; font-weight:900;">Explore public learning resources</div>'
        )
        header_row.addWidget(header_label)
        header_row.addStretch(1)
        header_row.addWidget(website_link(self), 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header_row)

        controls_row = QHBoxLayout()
        controls_row.setSpacing(8)

        self.recipes_tab_button = QPushButton("Recipes")
        self.recipes_tab_button.setCheckable(True)
        self.recipes_tab_button.setChecked(True)
        self.recipes_tab_button.clicked.connect(lambda: self._set_view_kind("recipe"))

        self.decks_tab_button = QPushButton("Demo Decks")
        self.decks_tab_button.setCheckable(True)
        self.decks_tab_button.setChecked(False)
        self.decks_tab_button.clicked.connect(lambda: self._set_view_kind("demo-deck"))

        controls_row.addWidget(self.recipes_tab_button)
        controls_row.addWidget(self.decks_tab_button)
        controls_row.addSpacing(12)

        controls_row.addWidget(QLabel("Language:"))
        self.language_combo = QComboBox()
        self.language_combo.addItem("English", "en")
        self.language_combo.addItem("中文", "zh")
        self.language_combo.currentIndexChanged.connect(self._on_language_changed)
        controls_row.addWidget(self.language_combo)

        controls_row.addWidget(QLabel("Category:"))
        self.category_combo = QComboBox()
        self._populate_category_combo()
        self.category_combo.currentIndexChanged.connect(self._on_category_changed)
        controls_row.addWidget(self.category_combo)
        controls_row.addStretch(1)
        root.addLayout(controls_row)

        self.status_banner = QLabel(EMPTY_CACHE_MESSAGE)
        self.status_banner.setWordWrap(True)
        root.addWidget(self.status_banner)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane: empty state or resource list
        self.list_stack = QStackedWidget()
        self.empty_state_label = QLabel(EMPTY_CACHE_MESSAGE)
        self.empty_state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_state_label.setWordWrap(True)
        self.list_stack.addWidget(self.empty_state_label)

        self.resource_list = QListWidget()
        self.resource_list.currentRowChanged.connect(self._on_list_row_changed)
        self.list_stack.addWidget(self.resource_list)
        splitter.addWidget(self.list_stack)

        # Right pane: placeholder / recipe detail / demo deck detail
        self.detail_stack = QStackedWidget()
        self.detail_placeholder = QLabel("Select a resource to view details.")
        self.detail_placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_placeholder.setWordWrap(True)
        self.detail_stack.addWidget(self.detail_placeholder)

        self.detail_stack.addWidget(self._build_recipe_detail_page())
        self.detail_stack.addWidget(self._build_deck_detail_page())
        splitter.addWidget(self.detail_stack)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        root.addWidget(splitter, 1)

        footer_row = QHBoxLayout()
        self.count_label = QLabel("0 resources")
        footer_row.addWidget(self.count_label)
        footer_row.addStretch(1)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.on_refresh)
        footer_row.addWidget(self.refresh_button)
        root.addLayout(footer_row)

    def _build_recipe_detail_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)

        self.recipe_title_label = QLabel("")
        self.recipe_title_label.setWordWrap(True)
        layout.addWidget(self.recipe_title_label)

        self.recipe_meta_label = QLabel("")
        self.recipe_meta_label.setWordWrap(True)
        self.recipe_meta_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.recipe_meta_label)

        self.recipe_summary_label = QLabel("")
        self.recipe_summary_label.setWordWrap(True)
        self.recipe_summary_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.recipe_summary_label)

        self.recipe_fields_label = QLabel("")
        self.recipe_fields_label.setWordWrap(True)
        self.recipe_fields_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.recipe_fields_label)

        layout.addWidget(QLabel("Prompt Preview:"))
        self.prompt_preview_edit = QPlainTextEdit()
        self.prompt_preview_edit.setReadOnly(True)
        self.prompt_preview_edit.setPlainText(DEFAULT_PROMPT_PLACEHOLDER)
        layout.addWidget(self.prompt_preview_edit, 1)

        self.recipe_status_label = QLabel("")
        self.recipe_status_label.setWordWrap(True)
        layout.addWidget(self.recipe_status_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.import_recipe_button = QPushButton("Import Recipe")
        self.import_recipe_button.setEnabled(False)
        self.import_recipe_button.clicked.connect(self._on_import_recipe_clicked)
        btn_row.addWidget(self.import_recipe_button)
        layout.addLayout(btn_row)
        return page

    def _build_deck_detail_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)

        self.deck_title_label = QLabel("")
        self.deck_title_label.setWordWrap(True)
        layout.addWidget(self.deck_title_label)

        self.deck_meta_label = QLabel("")
        self.deck_meta_label.setWordWrap(True)
        self.deck_meta_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.deck_meta_label)

        self.deck_summary_label = QLabel("")
        self.deck_summary_label.setWordWrap(True)
        self.deck_summary_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.deck_summary_label)

        self.deck_description_label = QLabel("")
        self.deck_description_label.setWordWrap(True)
        self.deck_description_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.deck_description_label)

        self.deck_package_label = QLabel("")
        self.deck_package_label.setWordWrap(True)
        self.deck_package_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.deck_package_label)

        preview_row = QHBoxLayout()
        self.deck_preview_labels: Dict[str, QLabel] = {}
        for slot in ("front", "back"):
            lbl = QLabel("")
            lbl.setWordWrap(True)
            lbl.setVisible(False)
            self.deck_preview_labels[slot] = lbl
            preview_row.addWidget(lbl)
        layout.addLayout(preview_row)

        self.deck_related_label = QLabel("Related Recipes:")
        self.deck_related_label.setVisible(False)
        layout.addWidget(self.deck_related_label)

        self.deck_related_layout = QHBoxLayout()
        layout.addLayout(self.deck_related_layout)

        self.deck_status_label = QLabel("")
        self.deck_status_label.setWordWrap(True)
        layout.addWidget(self.deck_status_label)

        layout.addStretch(1)

        btn_row = QHBoxLayout()
        self.view_use_case_button = QPushButton("View Use Case")
        self.view_use_case_button.setEnabled(False)
        self.view_use_case_button.clicked.connect(self._on_view_use_case_clicked)
        btn_row.addWidget(self.view_use_case_button)
        btn_row.addStretch(1)
        self.import_deck_button = QPushButton("Import Demo Deck")
        self.import_deck_button.setEnabled(False)
        self.import_deck_button.clicked.connect(self._on_import_deck_clicked)
        btn_row.addWidget(self.import_deck_button)
        layout.addLayout(btn_row)
        return page

    def _populate_category_combo(self) -> None:
        current = self._category_filter
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItem(
            "全部分类" if self._locale == "zh" else "All Categories", None
        )
        labels = CATEGORY_LABELS[self._locale]
        for category in CATEGORIES:
            self.category_combo.addItem(labels[category], category)
        idx = self.category_combo.findData(current)
        self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.category_combo.blockSignals(False)

    def _category_label(self, category: str) -> str:
        return CATEGORY_LABELS[self._locale].get(category, category)

    def _load_initial_cache(self) -> None:
        """Render cached catalogue immediately on open without any network request."""
        snapshot = self.service.load_cached_snapshot()
        if snapshot is None:
            self._snapshot = None
            self.status_banner.setText(EMPTY_CACHE_MESSAGE)
            self.empty_state_label.setText(EMPTY_CACHE_MESSAGE)
            self.list_stack.setCurrentIndex(0)
            self.detail_stack.setCurrentIndex(0)
            self.count_label.setText("0 resources")
            return
        self._snapshot = snapshot
        self.status_banner.setText(
            f"Last refreshed: {snapshot.refreshed_at} "
            "(Click Refresh to check for newer public content.)"
        )
        self._render_resource_list()

    def _filtered_entries(self):
        if self._snapshot is None:
            return ()
        return filter_resources(
            self._snapshot.catalog,
            kind=self._view_kind,
            category=self._category_filter,
        )

    def _entry_by_id(self, entry_id: Optional[str]):
        if self._snapshot is None or not entry_id:
            return None
        for entry in self._snapshot.catalog.resources:
            if entry.id == entry_id:
                return entry
        return None

    def _render_resource_list(self, *, preferred_id: Optional[str] = None) -> None:
        entries = self._filtered_entries()
        self.resource_list.blockSignals(True)
        self.resource_list.clear()
        target_row = -1
        wanted = preferred_id if preferred_id is not None else self._selected_id
        for idx, entry in enumerate(entries):
            title = entry.locale_data(self._locale).title
            cat_label = self._category_label(entry.category)
            item = QListWidgetItem(f"{title}  [{cat_label}]")
            item.setData(Qt.ItemDataRole.UserRole, entry.id)
            self.resource_list.addItem(item)
            if entry.id == wanted:
                target_row = idx
        self.resource_list.blockSignals(False)

        noun = "resource" if len(entries) == 1 else "resources"
        self.count_label.setText(f"{len(entries)} {noun}")

        if self._snapshot is None:
            self.list_stack.setCurrentIndex(0)
            self.detail_stack.setCurrentIndex(0)
            self._selected_id = None
            return

        if not entries:
            self.empty_state_label.setText("No public resources match the current filter.")
            self.list_stack.setCurrentIndex(0)
            self.detail_stack.setCurrentIndex(0)
            self._selected_id = None
            return

        self.list_stack.setCurrentIndex(1)
        if target_row >= 0:
            self.resource_list.blockSignals(True)
            self.resource_list.setCurrentRow(target_row)
            self.resource_list.blockSignals(False)
            self._on_list_row_changed(target_row)
        else:
            self._selected_id = None
            self.detail_stack.setCurrentIndex(0)
            self.prompt_preview_edit.setPlainText(DEFAULT_PROMPT_PLACEHOLDER)
            self.import_recipe_button.setEnabled(False)

    def _set_view_kind(self, kind: str) -> None:
        if kind not in ("recipe", "demo-deck"):
            return
        self._view_kind = kind
        self.recipes_tab_button.setChecked(kind == "recipe")
        self.decks_tab_button.setChecked(kind == "demo-deck")
        self._selected_id = None
        self._cancel_pending_asset_fetch()
        self._render_resource_list()

    def _on_language_changed(self, _index: int) -> None:
        locale = self.language_combo.currentData()
        if locale not in ("en", "zh") or locale == self._locale:
            return
        self._locale = locale
        self._populate_category_combo()
        self._render_resource_list(preferred_id=self._selected_id)

    def _on_category_changed(self, _index: int) -> None:
        self._category_filter = self.category_combo.currentData()
        self._render_resource_list(preferred_id=self._selected_id)

    def _cancel_pending_asset_fetch(self) -> None:
        self._selection_generation += 1
        if self._asset_cancel is not None:
            self._asset_cancel.set()
            self._asset_cancel = None

    def _on_list_row_changed(self, row: int) -> None:
        if self._closing:
            return
        if row < 0:
            self._selected_id = None
            self._cancel_pending_asset_fetch()
            self.detail_stack.setCurrentIndex(0)
            return
        item = self.resource_list.item(row)
        if item is None:
            return
        entry_id = item.data(Qt.ItemDataRole.UserRole)
        entry = self._entry_by_id(entry_id)
        if entry is None:
            return
        self._selected_id = entry.id
        if isinstance(entry, RecipeEntry):
            self._select_recipe(entry)
        elif isinstance(entry, DemoDeckEntry):
            self._select_demo_deck(entry)

    def _select_recipe(self, entry: RecipeEntry) -> None:
        self._cancel_pending_asset_fetch()
        self.detail_stack.setCurrentIndex(1)
        loc = entry.locale_data(self._locale)
        self.recipe_title_label.setText(f"<b>{html.escape(loc.title)}</b>")
        self.recipe_meta_label.setText(
            f"Category: {self._category_label(entry.category)} | Mode: {entry.mode}"
        )
        self.recipe_summary_label.setText(loc.summary)

        inputs_text = ", ".join(f.label_for(self._locale) for f in entry.inputs) or "None"
        outputs_text = ", ".join(f.label_for(self._locale) for f in entry.outputs) or "None"
        self.recipe_fields_label.setText(
            f"Inputs: {inputs_text} | Outputs: {outputs_text}"
        )

        if self._snapshot is None:
            self.prompt_preview_edit.setPlainText(DEFAULT_PROMPT_PLACEHOLDER)
            self.import_recipe_button.setEnabled(False)
            return

        commit_sha = self._snapshot.source_commit
        cache_key = (commit_sha, entry.id, self._locale)
        cached_prompt = self._loaded_prompts.get(cache_key)
        if cached_prompt is not None:
            self._apply_loaded_prompt(entry, cached_prompt)
            return

        self.prompt_preview_edit.setPlainText("Loading prompt...")
        self.import_recipe_button.setEnabled(False)
        self.recipe_status_label.setText("Fetching selected recipe prompt...")

        gen = self._selection_generation
        cancel = threading.Event()
        self._asset_cancel = cancel
        locale = self._locale

        def worker():
            return self.service.fetch_prompt(
                commit_sha, entry, locale, cancel_event=cancel
            )

        def on_ok(prompt_text: str):
            if (
                self._closing
                or gen != self._selection_generation
                or self._snapshot is None
                or self._snapshot.source_commit != commit_sha
                or self._selected_id != entry.id
                or self._locale != locale
            ):
                return
            self._loaded_prompts[(commit_sha, entry.id, locale)] = prompt_text
            self._apply_loaded_prompt(entry, prompt_text)

        def on_err(message: str):
            if (
                self._closing
                or gen != self._selection_generation
                or self._snapshot is None
                or self._snapshot.source_commit != commit_sha
                or self._selected_id != entry.id
                or self._locale != locale
            ):
                return
            self.import_recipe_button.setEnabled(False)
            self.prompt_preview_edit.setPlainText(
                f"Failed to load prompt: {message}"
            )
            self.recipe_status_label.setText(
                f"Prompt unavailable: {message}"
            )

        self._task_launcher(worker, on_ok, on_err)

    def _apply_loaded_prompt(self, entry: RecipeEntry, prompt_text: str) -> None:
        self.prompt_preview_edit.setPlainText(prompt_text)
        if entry.mode in IMPORTABLE_RECIPE_MODES:
            self.import_recipe_button.setEnabled(True)
            self.recipe_status_label.setText(
                f"Prompt validated. Ready to import into {entry.mode.capitalize()} Text prompts."
            )
        else:
            self.import_recipe_button.setEnabled(False)
            self.recipe_status_label.setText(
                f"Import unavailable: '{entry.mode}' recipes are browse-only in this release "
                "(only Easy and Advanced Text recipes can be imported)."
            )

    def _clear_related_buttons(self) -> None:
        for btn in self._related_buttons:
            try:
                self.deck_related_layout.removeWidget(btn)
                btn.deleteLater()
            except Exception:
                pass
        self._related_buttons = []

    def _select_demo_deck(self, entry: DemoDeckEntry) -> None:
        self._cancel_pending_asset_fetch()
        self.detail_stack.setCurrentIndex(2)
        loc = entry.locale_data(self._locale)
        self.deck_title_label.setText(f"<b>{html.escape(loc.title)}</b>")
        self.deck_meta_label.setText(
            f"Category: {self._category_label(entry.category)} | Type: Demo Deck"
        )
        self.deck_summary_label.setText(loc.summary)
        self.deck_description_label.setText(loc.description)

        parts = [
            f"Package size: {format_byte_size(entry.package.bytes)}",
            f"Minimum Anki: {entry.min_anki_version}",
        ]
        if entry.note_count is not None:
            parts.append(f"Notes: {entry.note_count}")
        if entry.card_count is not None:
            parts.append(f"Cards: {entry.card_count}")
        parts.append("Imports note types and cards without scheduling or deck configs.")
        self.deck_package_label.setText(" | ".join(parts))

        # Related recipe navigation links
        self._clear_related_buttons()
        if entry.related_recipe_ids:
            self.deck_related_label.setVisible(True)
            for rel_id in entry.related_recipe_ids:
                rel_entry = self._entry_by_id(rel_id)
                label = (
                    rel_entry.locale_data(self._locale).title
                    if isinstance(rel_entry, RecipeEntry)
                    else rel_id
                )
                btn = QPushButton(label)
                btn.clicked.connect(
                    lambda _checked=False, target_id=rel_id: self._navigate_to_recipe(target_id)
                )
                self.deck_related_layout.addWidget(btn)
                self._related_buttons.append(btn)
        else:
            self.deck_related_label.setVisible(False)

        # Official Use Case URL
        has_valid_url = False
        if entry.use_case_url:
            try:
                validate_use_case_url(entry.use_case_url)
                has_valid_url = True
            except ValueError:
                has_valid_url = False
        self.view_use_case_button.setEnabled(has_valid_url)

        # Previews (fetched on demand when declared, never .apkg)
        for lbl in self.deck_preview_labels.values():
            lbl.setVisible(False)
            lbl.setText("")
        if self._snapshot is not None and entry.previews:
            commit_sha = self._snapshot.source_commit
            gen = self._selection_generation
            cancel = threading.Event()
            self._asset_cancel = cancel
            for preview in entry.previews:
                lbl = self.deck_preview_labels.get(preview.slot)
                if lbl is None:
                    continue
                lbl.setVisible(True)
                cached_img = self._loaded_previews.get((commit_sha, entry.id, preview.slot))
                if cached_img is not None:
                    self._render_preview_bytes(lbl, preview.slot, cached_img)
                    continue
                lbl.setText(f"Loading {preview.slot} preview...")

                def fetch_one(p=preview):
                    return self.service.fetch_preview(commit_sha, p, cancel_event=cancel)

                def on_preview_ok(raw_bytes: bytes, slot=preview.slot, target_lbl=lbl):
                    if (
                        self._closing
                        or gen != self._selection_generation
                        or self._snapshot is None
                        or self._snapshot.source_commit != commit_sha
                        or self._selected_id != entry.id
                    ):
                        return
                    self._loaded_previews[(commit_sha, entry.id, slot)] = raw_bytes
                    self._render_preview_bytes(target_lbl, slot, raw_bytes)

                def on_preview_err(message: str, slot=preview.slot, target_lbl=lbl):
                    if (
                        self._closing
                        or gen != self._selection_generation
                        or self._snapshot is None
                        or self._snapshot.source_commit != commit_sha
                        or self._selected_id != entry.id
                    ):
                        return
                    target_lbl.setText(f"{slot.capitalize()} preview unavailable: {message}")

                self._task_launcher(fetch_one, on_preview_ok, on_preview_err)

        self._update_deck_import_button(entry)

    def _render_preview_bytes(self, label: QLabel, slot: str, raw_bytes: bytes) -> None:
        try:
            pixmap = QPixmap()
            if pixmap.loadFromData(raw_bytes):
                label.setPixmap(
                    pixmap.scaled(
                        240,
                        160,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                return
        except Exception:
            pass
        label.setText(f"{slot.capitalize()} preview loaded ({len(raw_bytes)} bytes)")

    def _update_deck_import_button(self, entry: DemoDeckEntry) -> None:
        eligible, reason = self._eligibility_checker(entry)
        if not eligible:
            self.import_deck_button.setEnabled(False)
            self.deck_status_label.setText(reason)
            return
        if self._download_in_flight:
            self.import_deck_button.setEnabled(False)
            self.deck_status_label.setText("Downloading demo deck package...")
            return
        if self._active_deck_coordinator is not None:
            self.import_deck_button.setEnabled(False)
            self.deck_status_label.setText("Importing demo deck into Anki...")
            return
        self.import_deck_button.setEnabled(True)
        self.deck_status_label.setText("")

    def _navigate_to_recipe(self, recipe_id: str) -> None:
        entry = self._entry_by_id(recipe_id)
        if not isinstance(entry, RecipeEntry):
            return
        self._view_kind = "recipe"
        self.recipes_tab_button.setChecked(True)
        self.decks_tab_button.setChecked(False)
        if self._category_filter is not None and entry.category != self._category_filter:
            self._category_filter = None
            self._populate_category_combo()
        self._render_resource_list(preferred_id=entry.id)

    def on_refresh(self) -> None:
        """Explicit user-initiated single-flight catalogue refresh."""
        if self._closing or self._refresh_in_flight:
            return
        self._refresh_in_flight = True
        self._refresh_generation += 1
        gen = self._refresh_generation
        cancel = threading.Event()
        self._refresh_cancel = cancel
        self.refresh_button.setEnabled(False)
        self.status_banner.setText("Refreshing public resource catalogue...")

        def worker():
            return self.service.refresh_catalog(cancel_event=cancel)

        def on_ok(snapshot: CatalogSnapshot):
            if self._closing or gen != self._refresh_generation:
                return
            self._refresh_in_flight = False
            self._refresh_cancel = None
            self.refresh_button.setEnabled(True)
            self._snapshot = snapshot
            self._loaded_prompts.clear()
            self._loaded_previews.clear()
            self.status_banner.setText(
                f"Last refreshed: {snapshot.refreshed_at} "
                "(Click Refresh to check for newer public content.)"
            )
            self._render_resource_list(preferred_id=self._selected_id)

        def on_err(message: str):
            if self._closing or gen != self._refresh_generation:
                return
            self._refresh_in_flight = False
            self._refresh_cancel = None
            self.refresh_button.setEnabled(True)
            if self._snapshot is not None:
                self.status_banner.setText(
                    f"Refresh failed: {message}. Showing cached catalogue "
                    f"(Last refreshed: {self._snapshot.refreshed_at})."
                )
            else:
                self.status_banner.setText(f"Refresh failed: {message}.")
                self.empty_state_label.setText(
                    f"Could not load public resources: {message}.\n"
                    "Click Refresh to try again."
                )
                self.list_stack.setCurrentIndex(0)
                self.detail_stack.setCurrentIndex(0)

        self._task_launcher(worker, on_ok, on_err)

    def _on_import_recipe_clicked(self) -> None:
        if self._closing or self._snapshot is None:
            return
        entry = self._entry_by_id(self._selected_id)
        if not isinstance(entry, RecipeEntry) or entry.mode not in IMPORTABLE_RECIPE_MODES:
            return
        key = (self._snapshot.source_commit, entry.id, self._locale)
        prompt_text = self._loaded_prompts.get(key)
        if prompt_text is None:
            return

        if self.text_tab is not None and not self.text_tab.confirm_public_recipe_import():
            return

        suggested_name = entry.locale_data(self._locale).title
        try:
            result = self._config_factory().add_public_recipe_prompt(
                entry.mode, suggested_name, prompt_text
            )
        except Exception as exc:
            self._show_warning_fn(f"Failed to import recipe: {exc}")
            return

        followup_warnings: list[str] = []
        if self.text_tab is not None:
            try:
                followup_warnings = list(
                    self.text_tab.refresh_after_public_recipe_import(result)
                )
            except Exception as exc:
                followup_warnings.append(
                    f"Open Text prompt selector could not refresh: {exc}. Reopen AINotePro."
                )

        mode_label = entry.mode.capitalize()
        if result.status == "added":
            message = f"Added recipe '{result.final_name}' to {mode_label} Text prompts."
        elif result.status == "renamed":
            message = (
                f"Imported recipe as '{result.final_name}' (renamed due to a local name "
                f"collision) in {mode_label} Text prompts."
            )
        else:
            message = (
                f"Recipe '{result.final_name}' is already present in {mode_label} "
                "Text prompts (unchanged)."
            )

        self.recipe_status_label.setText(message)
        if followup_warnings:
            self._show_warning_fn(
                message
                + "\nThe main configuration is already saved.\n"
                + "\n".join(followup_warnings)
            )
        else:
            self._show_info_fn(message)

    def _on_view_use_case_clicked(self) -> None:
        entry = self._entry_by_id(self._selected_id)
        if not isinstance(entry, DemoDeckEntry) or not entry.use_case_url:
            return
        try:
            valid_url = validate_use_case_url(entry.use_case_url)
        except ValueError:
            self.view_use_case_button.setEnabled(False)
            return
        self._open_link_fn(valid_url)

    def _on_import_deck_clicked(self) -> None:
        if (
            self._closing
            or self._snapshot is None
            or self._download_in_flight
            or self._active_deck_coordinator is not None
        ):
            return
        entry = self._entry_by_id(self._selected_id)
        if not isinstance(entry, DemoDeckEntry):
            return
        eligible, reason = self._eligibility_checker(entry)
        if not eligible:
            self.import_deck_button.setEnabled(False)
            self.deck_status_label.setText(reason)
            return

        deck_title = entry.locale_data(self._locale).title
        size_text = format_byte_size(entry.package.bytes)
        confirm_msg = (
            f"Download and import demo deck '{deck_title}' ({size_text})?\n\n"
            "This will add the deck's notes and note types to your current Anki collection.\n"
            "Scheduling information and deck configurations will NOT be imported."
        )
        if not self._confirm_callback("Import Demo Deck", confirm_msg):
            return

        self._download_in_flight = True
        self._download_generation += 1
        gen = self._download_generation
        commit_sha = self._snapshot.source_commit
        cancel = threading.Event()
        self._download_cancel = cancel
        self.import_deck_button.setEnabled(False)
        self.deck_status_label.setText("Downloading demo deck package...")

        def worker():
            return self.service.download_package(
                commit_sha, entry, cancel_event=cancel
            )

        def on_ok(temp_path: str):
            if self._closing or gen != self._download_generation:
                safe_unlink(temp_path)
                return
            self._download_in_flight = False
            self._download_cancel = None
            coordinator = self._coordinator_factory(
                temp_path,
                deck_title,
                on_settled=self._on_deck_import_settled,
            )
            self._active_deck_coordinator = coordinator
            self.deck_status_label.setText("Importing demo deck into Anki...")
            coordinator.start()

        def on_err(message: str):
            if self._closing or gen != self._download_generation:
                return
            self._download_in_flight = False
            self._download_cancel = None
            current = self._entry_by_id(self._selected_id)
            if isinstance(current, DemoDeckEntry):
                self._update_deck_import_button(current)
            self.deck_status_label.setText(f"Demo deck download failed: {message}")
            self._show_warning_fn(f"Demo deck download failed: {message}")

        self._task_launcher(worker, on_ok, on_err)

    def _on_deck_import_settled(self, ok: bool, message: str, _result: Any) -> None:
        self._active_deck_coordinator = None
        if self._closing:
            return
        current = self._entry_by_id(self._selected_id)
        if isinstance(current, DemoDeckEntry):
            self._update_deck_import_button(current)
        self.deck_status_label.setText(message)
        if ok:
            self._show_info_fn(message)
        else:
            self._show_warning_fn(message)

    def prepare_close(self) -> bool:
        """Idempotently invalidate callbacks and clean up pre-CollectionOp state."""
        if self._closing:
            return True
        self._closing = True
        self._refresh_generation += 1
        self._selection_generation += 1
        self._download_generation += 1
        self._refresh_in_flight = False
        self._download_in_flight = False
        for cancel_attr in ("_refresh_cancel", "_asset_cancel", "_download_cancel"):
            ev = getattr(self, cancel_attr, None)
            if ev is not None:
                ev.set()
                setattr(self, cancel_attr, None)
        if self._active_deck_coordinator is not None:
            self._active_deck_coordinator.detach_callbacks()
        self._loaded_prompts.clear()
        self._loaded_previews.clear()
        return True
