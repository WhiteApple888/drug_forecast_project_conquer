"""Focused Qt dialogs and worker for warehouse transfers."""
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QPushButton, QVBoxLayout, QHBoxLayout)


class TransferSignals(QObject):
    progress = Signal(str)
    done = Signal(object)
    failed = Signal(str)


class TransferTask(QRunnable):
    def __init__(self, function):
        super().__init__()
        self.function = function
        self.cancelled = Event()
        self.signals = TransferSignals()

    def run(self):
        try:
            result = self.function(self.cancelled.is_set, self.signals.progress.emit)
            self.signals.done.emit(result)
        except Exception as exc:
            self.signals.failed.emit(str(exc) or type(exc).__name__)


class SelectWarehouseFiles(QDialog):
    def __init__(self, files, parent=None):
        super().__init__(parent)
        from forecast_core.storage.warehouse_transfer import REFERENCE_FILES
        self.setWindowTitle('Choose warehouse files')
        self.resize(620, 440)
        layout = QVBoxLayout(self)
        label = QLabel('Select the files to export. Reference files are included automatically even when unchecked; required dependencies are also included. '
                       'Hidden files, symbolic links, unsupported folders and non-portable names are excluded.')
        label.setWordWrap(True); layout.addWidget(label)
        self.search = QLineEdit(); self.search.setObjectName('warehouseSearch'); self.search.setPlaceholderText('Search warehouse files…')
        self.search.setAccessibleName('Search warehouse files to export'); self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.files = QListWidget(); self.files.setObjectName('warehouseExportFiles'); self.files.setAccessibleName('Warehouse files to export')
        for path in files:
            item = QListWidgetItem(path)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            if path in REFERENCE_FILES: item.setToolTip('Included automatically whenever available')
            self.files.addItem(item)
        layout.addWidget(self.files)
        self.count = QLabel(); layout.addWidget(self.count)
        row = QHBoxLayout()
        select_all = QPushButton('Select visible'); select_all.clicked.connect(lambda: self.set_all(Qt.CheckState.Checked))
        clear = QPushButton('Clear visible'); clear.clicked.connect(lambda: self.set_all(Qt.CheckState.Unchecked))
        row.addWidget(select_all); row.addWidget(clear); row.addStretch(); layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('Continue')
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)
        self.search.textChanged.connect(self.filter_files)
        self.files.itemChanged.connect(lambda _: self.update_count())
        self.update_count()

    def set_all(self, state):
        self.files.blockSignals(True)
        try:
            for i in range(self.files.count()):
                if not self.files.item(i).isHidden(): self.files.item(i).setCheckState(state)
        finally:
            self.files.blockSignals(False)
        self.update_count()

    def filter_files(self, text):
        query = text.casefold().strip()
        for i in range(self.files.count()):
            item = self.files.item(i); item.setHidden(query not in item.text().casefold())
        self.update_count()

    def update_count(self):
        visible = sum(not self.files.item(i).isHidden() for i in range(self.files.count()))
        selected = sum(self.files.item(i).checkState() == Qt.CheckState.Checked for i in range(self.files.count()))
        self.count.setText(f'{visible} shown · {selected} selected' if visible else f'No files match your search · {selected} selected')

    def selected(self):
        return [self.files.item(i).text() for i in range(self.files.count())
                if self.files.item(i).checkState() == Qt.CheckState.Checked]


class ReviewTransfer(QDialog):
    """Scrollable inventory and an explicit, default-cancel confirmation."""
    def __init__(self, title, summary, details, action, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title); self.resize(680, 480)
        layout = QVBoxLayout(self)
        self.summary = QLabel(summary); self.summary.setWordWrap(True); layout.addWidget(self.summary)
        self.contents = QPlainTextEdit(); self.contents.setReadOnly(True)
        self.contents.setAccessibleName('Transfer files and conflicts')
        self.contents.setPlainText(details); layout.addWidget(self.contents, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        proceed = buttons.addButton(action, QDialogButtonBox.ButtonRole.AcceptRole)
        proceed.setAutoDefault(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
