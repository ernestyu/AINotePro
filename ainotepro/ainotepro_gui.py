"""Main tabbed dialog (Text / Audio / Resource)."""

from aqt.qt import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTabWidget, QPushButton
from aqt.utils import openLink

from .ui.resource_tab import ResourceTab
from .ui.text_tab import TextTab
from .ui.tts_tab import TTSTab
from .version import addon_version


class AiNoteProConfigDialog(QDialog):
    def __init__(self, parent=None, browser=None, note_ids=None, editor=None):
        super().__init__(parent)
        self.browser = browser
        self.note_ids = list(note_ids or [])
        self.editor = editor
        self.setWindowTitle(f"AINotePro — v{addon_version()}")
        # Four compact voices fit at the original dialog height; spare
        # space is shared between groups, keeping fields and footer visible.
        self.resize(1000, 700)
        self.setMinimumSize(870, 700)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 6, 10, 6)
        main_layout.setSpacing(5)

        # Tabs
        self.tab_widget = QTabWidget()
        main_layout.addWidget(self.tab_widget)

        text_tab = TextTab(parent=self, browser=browser, note_ids=self.note_ids, editor=editor)
        audio_tab = TTSTab(parent=self, browser=browser, note_ids=self.note_ids, editor=editor)
        resource_tab = ResourceTab(parent=self, text_tab=text_tab)
        self.tabs = {
            "Text": text_tab,
            "Audio": audio_tab,
            "Resource": resource_tab,
        }
        for name, tab in self.tabs.items():
            self.tab_widget.addTab(tab, name)

        # Bottom info + buttons
        bottom_layout = QHBoxLayout()
        bottom_label = QLabel(
            '<p style="font-size:12px; margin:0;">'
            'Enjoying AINotePro? '
            '<a href="https://github.com/ernestyu/AINotePro">Star it on GitHub</a> '
            '</p>'
        )
        bottom_label.linkActivated.connect(openLink)
        bottom_layout.addWidget(bottom_label)

        self.generate_button = QPushButton("Generate")
        self.close_button = QPushButton("Close")
        self.help_button = QPushButton("Help")
        self.restore_llm_button = QPushButton("Restore Default LLM Parameters")

        self.generate_button.clicked.connect(self.on_generate)
        self.close_button.clicked.connect(self._on_close)
        self.help_button.clicked.connect(self.on_help)
        self.restore_llm_button.clicked.connect(self._restore_default_llm)

        bottom_layout.addWidget(self.restore_llm_button)
        bottom_layout.addWidget(self.help_button)
        bottom_layout.addStretch()
        bottom_layout.addWidget(self.close_button)
        bottom_layout.addWidget(self.generate_button)
        main_layout.addLayout(bottom_layout)
        self.tab_widget.currentChanged.connect(self._on_tab_changed)

    def _on_tab_changed(self, *_):
        current = self.tab_widget.currentWidget()
        if current is self.tabs["Audio"]:
            self.generate_button.setVisible(True)
            self.generate_button.setEnabled(True)
            self.tabs["Audio"]._refresh_availability()
            self.restore_llm_button.setVisible(False)
        elif current is self.tabs.get("Resource"):
            self.generate_button.setEnabled(False)
            self.generate_button.setVisible(False)
            self.restore_llm_button.setVisible(False)
        else:
            self.generate_button.setVisible(True)
            self.generate_button.setEnabled(True)
            self.restore_llm_button.setVisible(True)
            apply_caps = getattr(self.tabs["Text"], "_apply_provider_capabilities", None)
            if callable(apply_caps):
                apply_caps()

    def _restore_default_llm(self):
        if self.tab_widget.currentWidget() is self.tabs["Text"]:
            self.tabs["Text"].restore_current_provider_defaults()

    def on_generate(self):
        current_tab = self.tab_widget.currentWidget()
        fn = None
        for handler_name in ("on_generate_text", "on_generate_tts"):
            candidate = getattr(current_tab, handler_name, None)
            if callable(candidate):
                fn = candidate
                break
        if fn:
            fn()

    def _on_close(self):
        if self._prepare_dialog_close():
            self.accept()

    def reject(self):
        if self._prepare_dialog_close():
            super().reject()

    def closeEvent(self, event):
        # macOS title-bar close must persist the same Text settings as Close/Esc.
        if self._prepare_dialog_close():
            event.accept()
        else:
            event.ignore()

    def _prepare_dialog_close(self):
        """Use one close gate for Close, Esc and title-bar destruction.

        Prompt confirmation and Audio's own draft guard happen before a Text
        task is marked closing. Settings are saved synchronously next; only
        after all three checks pass do we cancel callbacks and allow Qt to
        destroy the tab.
        """
        text = self.tabs["Text"]
        if not text.can_close():
            return False
        if not self.tabs["Audio"].can_close():
            return False
        if not text.save_settings():
            return False
        if not text.prepare_close(confirmed=True):
            return False
        resource = self.tabs.get("Resource")
        if resource is not None:
            resource.prepare_close()
        return True

    def on_help(self):
        openLink("https://github.com/ernestyu/AINotePro/blob/main/README.md")


def show_ainotepro_dialog(browser=None, note_ids=None, editor=None):
    dlg = AiNoteProConfigDialog(parent=None, browser=browser, note_ids=note_ids, editor=editor)
    dlg.exec()
