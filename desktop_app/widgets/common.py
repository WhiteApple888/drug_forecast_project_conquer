from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget, QScrollArea

def label(text, name=None, wrap=False):
    widget = QLabel(text)
    if name: widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget

def card():
    frame = QFrame()
    frame.setObjectName("card")
    return frame

def card_layout(frame, margin=18, spacing=8):
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(spacing)
    return layout

def scroll_page(content):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(content)
    return scroll
