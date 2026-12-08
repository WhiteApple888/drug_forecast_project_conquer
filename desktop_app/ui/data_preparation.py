"""The data preparation workspace and its file-selection wizard."""
from pathlib import Path

from PySide6.QtCore import Qt, QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..widgets.common import card, label, scroll_page


class PreparationWorker(QObject):
    progress = Signal(str)
    finished = Signal(object, str)

    def __init__(self, files, destination):
        super().__init__()
        self.files = files
        self.destination = destination

    @Slot()
    def run(self):
        import os
        import tempfile
        temporary = None
        try:
            from forecast_core.preparation import prepare_data
            import pandas as pd
            tables, summary = prepare_data(*self.files, progress=self.progress.emit)
            self.progress.emit("Saving workbook")
            with tempfile.NamedTemporaryFile(suffix=".xlsx", dir=str(Path(self.destination).parent), delete=False) as handle:
                temporary = handle.name
            with pd.ExcelWriter(temporary) as writer:
                for name, frame in tables.items():
                    frame.to_excel(writer, sheet_name=name, index=False)
            os.replace(temporary, self.destination)
            temporary = None
            self.finished.emit(summary, "")
        except Exception as exc:
            self.finished.emit(None, str(exc) or type(exc).__name__)
        finally:
            if temporary:
                Path(temporary).unlink(missing_ok=True)


STEPS = (
    ("GSM Data Processing", "Upload & Combine GSM Data", "Upload multiple text files to combine into a single dataset.", "Choose text files", "Text files (*.txt)"),
    ("Drug Master Processing", "Drug Master Processing", "Process and verify drug master files with code extraction and strength analysis.", "Upload Drug Master File", "Excel files (*.xlsx *.xls)"),
    ("GPO File Processing", "GPO File Processing", "Upload and process GPO requirement forms to extract structured data with enhanced features.", "Upload GPO File", "Excel files (*.xlsx *.xls)"),
    ("Code Validation", "Code Validation", "Validate drug codes between GPO and Drug Master files, then extract historical consumption data.", None, None),
    ("Consumption Processing", "Consumption Processing", "Extract historical consumption data for validated GPO items across daily, weekly, and monthly pivots.", None, None),
)


class DataPreparationPage(QWidget):
    def __init__(self):
        super().__init__()
        self.files = [[], [], []]
        self.step = 0
        self.thread = None
        self.worker = None
        self.destination = None
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget(); layout = QVBoxLayout(content)
        layout.setContentsMargins(32, 30, 32, 32); layout.setSpacing(20)
        title = label("Data Preparation", "pageTitle")
        layout.addWidget(title)
        layout.addWidget(label("Prepare your source files in five steps.", "muted"))

        progress = card(); progress_layout = QHBoxLayout(progress)
        progress_layout.setContentsMargins(18, 24, 18, 24); progress_layout.setSpacing(0)
        self.step_buttons = []
        for index, (name, *_rest) in enumerate(STEPS):
            column = QVBoxLayout(); column.setSpacing(8)
            button = QPushButton(str(index + 1)); button.setObjectName("wizardStep")
            button.setAccessibleName(f"Step {index + 1}: {name}")
            button.setToolTip(name); button.clicked.connect(lambda checked=False, i=index: self.set_step(i))
            column.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)
            caption = label(name, "wizardCaption", True); caption.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            column.addWidget(caption); column.addStretch()
            progress_layout.addLayout(column, 1); self.step_buttons.append(button)
            if index < len(STEPS) - 1:
                line = QFrame(); line.setObjectName("wizardLine"); line.setFixedHeight(1)
                line_layout = QVBoxLayout(); line_layout.setContentsMargins(0, 19, 0, 0)
                line_layout.addWidget(line); line_layout.addStretch()
                progress_layout.addLayout(line_layout, 1)
        layout.addWidget(progress)

        panel = card(); panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(24, 24, 24, 24); panel_layout.setSpacing(12)
        self.stack = QStackedWidget(); self.file_labels = []
        for index, (_name, heading, description, upload, file_filter) in enumerate(STEPS):
            page = QWidget(); page.setObjectName("wizardPage"); page_layout = QVBoxLayout(page); page_layout.setContentsMargins(0, 0, 0, 0); page_layout.setSpacing(12)
            page_layout.addWidget(label(heading, "sectionTitle", True))
            page_layout.addWidget(label(description, "muted", True))
            page_layout.addSpacing(12)
            if upload:
                page_layout.addWidget(label(upload, "wizardField"))
                box = QFrame(); box.setObjectName("wizardUpload")
                box_layout = QVBoxLayout(box); box_layout.setContentsMargins(20, 20, 20, 20); box_layout.setSpacing(10)
                hint = "Select one or more .txt files" if index == 0 else "Select an Excel file (.xlsx or .xls)"
                box_layout.addWidget(label(hint, "muted", True))
                choose = QPushButton(upload); choose.setCursor(Qt.CursorShape.PointingHandCursor)
                choose.clicked.connect(lambda checked=False, i=index: self.choose_files(i))
                box_layout.addWidget(choose, 0, Qt.AlignmentFlag.AlignLeft)
                selected = label("No files selected", "muted", True); selected.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                box_layout.addWidget(selected); self.file_labels.append(selected)
                page_layout.addWidget(box)
            else:
                notice = label("Select all source files, then run preparation to validate codes and export consumption tables.", "notice", True)
                page_layout.addWidget(notice)
            page_layout.addStretch(); self.stack.addWidget(page)
        panel_layout.addWidget(self.stack)
        actions = QHBoxLayout(); self.back = QPushButton("←  Back"); self.back.clicked.connect(lambda: self.set_step(self.step - 1))
        self.next = QPushButton("Next  →"); self.next.setObjectName("primaryButton"); self.next.clicked.connect(lambda: self.set_step(self.step + 1))
        self.run_button = QPushButton("Prepare and export")
        self.run_button.clicked.connect(self.start_preparation)
        self.status = label("Select source files to begin.", "muted", True)
        actions.addWidget(self.back); actions.addStretch(); actions.addWidget(self.run_button); actions.addWidget(self.next); panel_layout.addLayout(actions)
        panel_layout.addWidget(self.status)
        layout.addWidget(panel); layout.addStretch()
        outer.addWidget(scroll_page(content)); self.set_step(0)

    def choose_files(self, index):
        if index == 0:
            paths, _ = QFileDialog.getOpenFileNames(self, STEPS[index][3], "", STEPS[index][4])
        else:
            path, _ = QFileDialog.getOpenFileName(self, STEPS[index][3], "", STEPS[index][4])
            paths = [path] if path else []
        if paths:
            self.files[index] = paths
            names = [Path(path).name for path in paths]
            self.file_labels[index].setText("Selected: " + ", ".join(names))
            self.file_labels[index].setToolTip("\n".join(paths))

    def set_step(self, index):
        if not 0 <= index < len(STEPS):
            return
        self.step = index; self.stack.setCurrentIndex(index)
        self.back.setVisible(index > 0); self.next.setVisible(index < len(STEPS) - 1)
        for i, button in enumerate(self.step_buttons):
            button.setProperty("current", i == index)
            button.style().unpolish(button); button.style().polish(button)

    def start_preparation(self):
        if self.thread is not None:
            return
        if not all(self.files):
            self.status.setText("Select GSM, drug master and GPO files before running preparation.")
            return
        destination, _ = QFileDialog.getSaveFileName(self, "Save preparation results", "preparation.xlsx", "Excel workbook (*.xlsx)")
        if not destination:
            return
        if not destination.lower().endswith(".xlsx"):
            destination += ".xlsx"
        if Path(destination).resolve() in {Path(path).resolve() for group in self.files for path in group}:
            self.status.setText("Choose an output file that is different from the source files.")
            return
        self.destination = destination
        self.run_button.setEnabled(False)
        self.status.setText("Starting preparation…")
        self.thread = QThread(self)
        self.worker = PreparationWorker((tuple(self.files[0]), self.files[1][0], self.files[2][0]), destination)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.status.setText)
        self.worker.finished.connect(self.preparation_finished)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread_finished)
        self.thread.start()

    @Slot(object, str)
    def preparation_finished(self, summary, error):
        if error:
            self.status.setText(f"Preparation failed: {error}")
        else:
            self.status.setText(f"Saved {self.destination}. Validated {summary['validated_rows']} of {summary['total_rows']} GPO rows; {summary['update_master_needed']} need master updates and {summary['update_gpo_form_needed']} need GPO updates.")

    @Slot()
    def thread_finished(self):
        thread = self.thread
        self.thread = None
        self.worker = None
        thread.deleteLater()
        self.run_button.setEnabled(True)
