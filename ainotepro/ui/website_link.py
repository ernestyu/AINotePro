"""Shared official website link for the Text and Audio panel headers."""

from aqt.qt import QApplication, QLabel, QPalette, Qt
from aqt.utils import openLink


def website_link(parent):
    background = parent.palette().color(QPalette.ColorRole.Window)
    guidance_color = "#FDBA74" if background.lightness() < 128 else "#B45309"
    label = QLabel(
        f'<span style="color:{guidance_color}; font-weight:500;">'
        'Guides, Recipes &amp; Demo Decks &rarr; </span>'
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
