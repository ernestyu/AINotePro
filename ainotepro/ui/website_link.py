"""Shared official website link for the Text and Audio panel headers."""

from aqt.qt import QApplication, QLabel, Qt
from aqt.utils import openLink


def website_link(parent):
    label = QLabel(
        '<span style="color:gray;">Guides, Recipes &amp; Demo Decks &rarr; </span>'
        '<a href="https://ainotepro.org/">AINotePro.org</a>',
        parent,
    )
    label.setWordWrap(False)
    # Use the same platform-resolved font as the Text / Audio tabs.
    label.setFont(QApplication.font("QTabBar"))
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    label.setOpenExternalLinks(False)
    label.linkActivated.connect(openLink)
    label.setToolTip("Explore recipes, demo decks, use cases and learning guides")
    return label
