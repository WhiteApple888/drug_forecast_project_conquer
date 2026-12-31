"""Fixed warehouse collections and their file actions."""
import json
import os
import shutil
import sys
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QDir, QEvent, QObject, QRunnable, QSortFilterProxyModel, QStandardPaths, Qt, QRect, QSize, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFileSystemModel, QFrame, QGraphicsDropShadowEffect,
    QHBoxLayout, QInputDialog, QLineEdit, QListView, QMenu, QMessageBox, QPushButton,
    QStyledItemDelegate, QStyle, QVBoxLayout, QWidget, QWidgetAction, QDialog, QProgressDialog,
)
from ..widgets.common import label

ASSETS = Path(__file__).resolve().parents[1] / "assets"
FOLDERS = {"Consumption Data": "consumption_data", "Model Parameters": "model_parameters", "Existing Contracts": "existing_contract", "Forecast Results": "forecast_results"}
BROWSER_FOLDERS = {**FOLDERS, "Reference Files": "misc"}
CALENDAR_FILE = 'sg_school_holiday.csv'
KIND_FOLDERS = {'tuning': 'Tuning', 'fitting': 'Fitting'}
MODEL_FOLDERS = {"weighted_arima_es": "Weighted ARIMA_ES", "willemain_bootstrap": "Willemain Bootstrap", "tsb": "TSB", "random_forest": "Random Forest", "xgboost": "XGBoost", "lightgbm": "LightGBM"}


def default_warehouse_root():
    """Keep user files outside Nuitka's temporary or installed program files."""
    from ..workspace_paths import default_warehouse_root as root
    return root("__compiled__" in globals() or getattr(sys.modules.get("__main__"), "__compiled__", None) is not None)


def icon(name):
    return QIcon(str(ASSETS / f"{name}.svg"))


class WarehouseFilter(QSortFilterProxyModel):
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        source = self.sourceModel()
        source_index = self.mapToSource(index)
        if index.isValid() and source.isDir(source_index):
            if role == Qt.ItemDataRole.DecorationRole: return icon("folder")
            if role == Qt.ItemDataRole.DisplayRole: return MODEL_FOLDERS.get(source.fileName(source_index), KIND_FOLDERS.get(source.fileName(source_index), source.fileName(source_index)))
        if role == Qt.ItemDataRole.DecorationRole and index.isValid():
            return icon("file")
        return super().data(index, role)

    def filterAcceptsRow(self, row, parent):
        source = self.sourceModel()
        index = source.index(row, 0, parent)
        if source.filePath(parent) != getattr(self, "directory", ""):
            return True
        name = source.fileName(index)
        allowed_files = getattr(self, 'allowed_files', None)
        if allowed_files is not None and name not in allowed_files:
            return False
        allowed_dir = source.isDir(index) and name in getattr(self, 'allowed_folders', ())
        return (allowed_dir or not source.isDir(index)) and not source.fileInfo(index).isSymLink() and self.filterRegularExpression().match(MODEL_FOLDERS.get(name, KIND_FOLDERS.get(name, name))).hasMatch()


class FileDelegate(QStyledItemDelegate):
    def __init__(self, browser):
        super().__init__(browser.view)
        self.browser = browser

    def sizeHint(self, option, index):
        return QSize(190, 150) if self.browser.view.viewMode() == QListView.ViewMode.IconMode else QSize(240, 72)

    def paint(self, painter, option, index):
        grid = self.browser.view.viewMode() == QListView.ViewMode.IconMode
        dark = self.browser.dark
        rect = option.rect.adjusted(5, 5, -6, -8)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        focused = bool(option.state & QStyle.StateFlag.State_HasFocus)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 32 if not dark else 70))
            painter.drawRoundedRect(rect.translated(0, 3), 10, 10)
        painter.setBrush(QColor("#1b1b1b" if dark else "#ffffff"))
        painter.setPen(QPen(QColor("#70c6a9" if dark else "#409b7e") if selected or focused
                            else QColor("#42524b" if dark else "#dfe6e4"), 2 if focused else 1))
        painter.drawRoundedRect(rect, 10, 10)

        if grid:
            icon_box = QRect(rect.center().x() - 29, rect.top() + 18, 58, 58)
            text_rect = QRect(rect.left() + 12, icon_box.bottom() + 11, rect.width() - 24, 30)
        else:
            icon_box = QRect(rect.left() + 12, rect.center().y() - 24, 48, 48)
            text_rect = QRect(icon_box.right() + 14, rect.top() + 8, max(0, rect.width() - 115), rect.height() - 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#303b3a" if dark else "#edf1f2"))
        painter.drawRoundedRect(icon_box, 12, 12)
        item_icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(item_icon, QIcon):
            icon_size = 36 if grid else 30
            item_icon.paint(painter, QRect(icon_box.center().x() - icon_size // 2,
                                           icon_box.center().y() - icon_size // 2, icon_size, icon_size))
        painter.setPen(QColor("#edf5f3" if dark else "#182326"))
        font = painter.font(); font.setWeight(font.Weight.DemiBold); painter.setFont(font)
        text = painter.fontMetrics().elidedText(str(index.data() or ""), Qt.TextElideMode.ElideRight, text_rect.width())
        painter.drawText(text_rect, (Qt.AlignmentFlag.AlignHCenter if grid else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter, text)
        if self.browser.current_category and self.browser.path_for_index(index):
            painter.setPen(QColor("#d6e1df" if dark else "#33484a"))
            painter.drawText(rect.adjusted(0, 7, -12, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, "⋯")
            path = self.browser.path_for_index(index)
            if path and self.browser.is_tagged(path):
                painter.setPen(QColor("#ee9300"))
                painter.drawText(rect.adjusted(12, 7, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, "★")
        painter.restore()

    def editorEvent(self, event, model, option, index):
        if (self.browser.current_category and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
                and event.position().toPoint().x() >= option.rect.right() - 38
                and event.position().toPoint().y() <= option.rect.top() + 35):
            self.browser.view.setCurrentIndex(index)
            self.browser.show_menu(index, self.browser.view.viewport().mapToGlobal(event.position().toPoint()))
            return True
        return super().editorEvent(event, model, option, index)


class CopySignals(QObject):
    done = Signal(str)
    failed = Signal(str)


class CopyTask(QRunnable):
    def __init__(self, source, destination):
        super().__init__(); self.source = source; self.destination = destination; self.signals = CopySignals()

    def run(self):
        temp = self.destination.with_name(f".{self.destination.name}.{uuid4().hex}.tmp")
        try:
            shutil.copy2(self.source, temp)
            os.replace(temp, self.destination)
            self.signals.done.emit(str(self.destination))
        except OSError as exc:
            try: temp.unlink(missing_ok=True)
            except OSError: pass
            self.signals.failed.emit(str(exc))


class ArtifactTagSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class ArtifactTagTask(QRunnable):
    """Read or update the active model index without blocking the UI."""
    def __init__(self, root, path=None, scope='model_parameters'):
        super().__init__()
        self.root = root
        self.path = path
        self.scope = scope
        self.signals = ArtifactTagSignals()

    def run(self):
        try:
            if self.scope == 'forecast_results':
                if self.path:
                    from forecast_core.storage.forecast_results import toggle_forecast
                    result = toggle_forecast(self.root, self.path)
                else:
                    from forecast_core.storage.index import active_forecast_paths
                    result = {'paths': active_forecast_paths(self.root)}
            elif self.path:
                from forecast_core.storage.batch import toggle_active_artifact
                result = toggle_active_artifact(self.root, self.path)
            else:
                from forecast_core.storage.index import active_artifact_paths
                result = {'paths': active_artifact_paths(self.root)}
            result['scope'] = self.scope
            self.signals.done.emit(result)
        except Exception as exc:
            self.signals.failed.emit(str(exc) or type(exc).__name__)


class WarehouseBrowser(QWidget):
    tags_changed = Signal(object)
    artifact_changed = Signal(object)
    artifact_stopped = Signal()
    warehouse_imported = Signal()
    transfer_stopped = Signal()

    def __init__(self, root=None, parent=None):
        super().__init__(parent)
        self.root = Path(root if root is not None else default_warehouse_root()).resolve()
        self.current_category = None
        self.current_directory = None
        self.dark = False
        self.tag_file = self.root / ".warehouse_tags.json"
        self.tags = self.load_tags()
        self.copy_task = None
        self.transfer_task = None
        self.transfer_progress = None
        self.artifact_task = None
        self.active_model_paths = set()
        self.active_forecast_paths = set()
        self.model_tag_refresh_pending = False
        self.forecast_tag_refresh_pending = False
        self.model_updates_busy = False
        self._close_pending = False
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(12)
        layout.addWidget(label("Data warehouse", "pageTitle"))
        layout.addWidget(label("Organize and tag files for future forecasting.", "muted", True))
        surface = QFrame(); surface.setObjectName("warehouseSurface")
        body = QVBoxLayout(surface); body.setContentsMargins(16, 16, 16, 16); body.setSpacing(12)
        transfer_row = QHBoxLayout(); transfer_row.addStretch()
        self.import_button = QPushButton("Import…"); self.import_button.setAccessibleName("Import warehouse package")
        self.export_button = QPushButton("Export…"); self.export_button.setAccessibleName("Export warehouse files")
        self.import_button.clicked.connect(self.import_warehouse); self.export_button.clicked.connect(self.export_warehouse)
        transfer_row.addWidget(self.import_button); transfer_row.addWidget(self.export_button); body.addLayout(transfer_row)
        toolbar = QHBoxLayout()
        self.back = QPushButton("←  Back"); self.back.clicked.connect(self.go_up); toolbar.addWidget(self.back)
        self.search = QLineEdit(); self.search.setObjectName("warehouseSearch"); self.search.setPlaceholderText("Search files…")
        self.search.setAccessibleName("Search warehouse"); toolbar.addWidget(self.search, 1)
        self.grid_button = QPushButton("Grid"); self.grid_button.setObjectName("warehouseView"); self.grid_button.setCheckable(True)
        self.list_button = QPushButton("List"); self.list_button.setObjectName("warehouseView"); self.list_button.setCheckable(True)
        self.grid_button.clicked.connect(lambda: self.set_view(True)); self.list_button.clicked.connect(lambda: self.set_view(False))
        toolbar.addWidget(self.grid_button); toolbar.addWidget(self.list_button)
        self.open_folder_button = QPushButton("Open folder ↗"); self.open_folder_button.setEnabled(False)
        self.open_folder_button.setToolTip("Open this warehouse folder in your system file manager")
        self.open_folder_button.clicked.connect(self.open_folder); toolbar.addWidget(self.open_folder_button)
        self.actions_button = QPushButton("⋯  File actions"); self.actions_button.setEnabled(False)
        self.actions_button.clicked.connect(self.show_selected_menu); toolbar.addWidget(self.actions_button)
        body.addLayout(toolbar)
        self.path_label = label("Warehouse", "sectionTitle"); body.addWidget(self.path_label)
        self.location_label = label("", "muted", True)
        self.location_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.addWidget(self.location_label)
        self.model = QFileSystemModel(self); self.model.setReadOnly(True)
        self.model.setFilter(QDir.Filter.Files | QDir.Filter.Dirs | QDir.Filter.NoDotAndDotDot | QDir.Filter.NoSymLinks)
        self.proxy = WarehouseFilter(self); self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.root_model = QStandardItemModel(self)
        for name in BROWSER_FOLDERS:
            item = QStandardItem(icon("folder"), name); item.setEditable(False); self.root_model.appendRow(item)
        self.view = QListView(); self.view.setObjectName("warehouseFiles"); self.view.setMouseTracking(True)
        self.view.viewport().setMouseTracking(True); self.view.viewport().installEventFilter(self)
        self.view.setItemDelegate(FileDelegate(self)); self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setAccessibleName("Warehouse folders and files")
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.context_menu)
        self.view.activated.connect(self.activate); self.view.clicked.connect(self.selection_changed)
        body.addWidget(self.view, 1)
        self.count = label("", "muted"); body.addWidget(self.count)
        self.status = label("Tag files from their ⋯ menu to mark them for future forecasts.", "muted", True); body.addWidget(self.status)
        layout.addWidget(surface, 1)
        self.model.directoryLoaded.connect(lambda _: self.update_count())
        self.proxy.rowsInserted.connect(lambda *_: QTimer.singleShot(0, self.update_count))
        self.proxy.rowsRemoved.connect(lambda *_: QTimer.singleShot(0, self.update_count))
        self.search.textChanged.connect(self.filter_items)
        for button in (self.back, self.grid_button, self.list_button, self.open_folder_button, self.actions_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            shadow = QGraphicsDropShadowEffect(button); shadow.setBlurRadius(14); shadow.setOffset(0, 3)
            shadow.setColor(QColor(0, 0, 0, 45)); shadow.setEnabled(False)
            button.setGraphicsEffect(shadow); button.installEventFilter(self)
        self.set_view(True); self.go_up()

    def closeEvent(self, event):
        if self.transfer_task is not None:
            self._close_pending = True
            self.transfer_task.cancelled.set()
            event.ignore()
            return
        if self.artifact_task is not None:
            self._close_pending = True
            event.ignore()
            return
        super().closeEvent(event)

    def eventFilter(self, watched, event):
        if hasattr(self, "view") and watched is self.view.viewport():
            if event.type() == QEvent.Type.MouseMove:
                cursor = Qt.CursorShape.PointingHandCursor if self.view.indexAt(event.position().toPoint()).isValid() else Qt.CursorShape.ArrowCursor
                self.view.viewport().setCursor(cursor)
            elif event.type() == QEvent.Type.Leave:
                self.view.viewport().unsetCursor()
        if isinstance(watched, QPushButton) and watched.graphicsEffect():
            if event.type() == QEvent.Type.Enter and watched.isEnabled(): watched.graphicsEffect().setEnabled(True)
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.EnabledChange): watched.graphicsEffect().setEnabled(False)
        return super().eventFilter(watched, event)

    def load_tags(self):
        try:
            raw = json.loads(self.tag_file.read_text(encoding="utf-8"))
            if not isinstance(raw, list): return set()
            return {s for s in raw if isinstance(s, str) and (len(Path(s).parts) == 2 and Path(s).parts[0] in FOLDERS.values() or len(Path(s).parts) in (3, 4) and Path(s).parts[0] == 'model_parameters' and Path(s).parts[1] in MODEL_FOLDERS and (len(Path(s).parts) == 3 or Path(s).parts[2] in KIND_FOLDERS)) and all(part not in ('.', '..') for part in Path(s).parts)}
        except (OSError, ValueError):
            return set()

    def save_tags(self, tags):
        temp = self.tag_file.with_name(f".{self.tag_file.name}.{uuid4().hex}.tmp")
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(sorted(tags), indent=2) + "\n", encoding="utf-8")
            os.replace(temp, self.tag_file)
        except OSError as exc:
            try: temp.unlink(missing_ok=True)
            except OSError: pass
            self.status.setText(f"Could not save tags: {exc}"); return False
        self.tags = tags
        self.tags_changed.emit(self.tagged_paths()); self.view.viewport().update()
        return True

    def tagged_paths(self):
        result = {name: [] for name in FOLDERS.values()}
        for absolute in sorted(self.active_model_paths):
            path = Path(absolute)
            if self._is_model_artifact(path) and path.is_file() and not path.is_symlink():
                result['model_parameters'].append(str(path))
        for absolute in sorted(self.active_forecast_paths):
            path = Path(absolute)
            if path.parent == self.root / 'forecast_results' and path.is_file() and not path.is_symlink():
                result['forecast_results'].append(str(path))
        for relative in sorted(self.tags):
            path = self.root / relative
            if (path.is_file() and not path.is_symlink()
                    and not self._is_indexed_artifact(path)):
                result[Path(relative).parts[0]].append(str(path))
        return result

    def _is_model_artifact(self, path):
        return (path.parent == self.root / 'model_parameters' or
                (path.parent.parent == self.root / 'model_parameters' and path.parent.name in MODEL_FOLDERS) or
                (path.parent.name in KIND_FOLDERS and path.parent.parent.name in MODEL_FOLDERS and path.parent.parent.parent == self.root / 'model_parameters')) and path.suffix.lower() == '.json'

    def _is_forecast_artifact(self, path):
        return path.parent == self.root / 'forecast_results' and path.suffix.lower() == '.xlsx'

    def _is_indexed_artifact(self, path):
        return self._is_model_artifact(path) or self._is_forecast_artifact(path)

    def is_tagged(self, path):
        if self._is_forecast_artifact(path):
            return str(path.resolve()) in self.active_forecast_paths
        if self._is_model_artifact(path):
            return str(path.resolve()) in self.active_model_paths
        return str(path.relative_to(self.root)) in self.tags

    def refresh_model_tags(self):
        if self.artifact_task is not None:
            self.model_tag_refresh_pending = True
            return False
        self._start_artifact_task()
        return True

    def refresh_forecast_tags(self):
        if self.artifact_task is not None:
            self.forecast_tag_refresh_pending = True
            return False
        return self._start_artifact_task(scope='forecast_results')

    def _start_artifact_task(self, path=None, scope='model_parameters'):
        if path is not None and self.model_updates_busy:
            self.status.setText('Wait for the model workflow to finish before changing tags.'); return False
        if self.artifact_task is not None:
            self.status.setText('A model tag update is already in progress.'); return False
        if path is not None and self._is_forecast_artifact(path): scope = 'forecast_results'
        task = ArtifactTagTask(self.root, path, scope)
        self.artifact_task = task
        task.signals.done.connect(self._artifact_done)
        task.signals.failed.connect(self._artifact_failed)
        self.status.setText('Updating model tag…' if path else 'Loading active model tags…')
        QThreadPool.globalInstance().start(task)
        return True

    def _artifact_done(self, result):
        self.artifact_task = None
        attr = 'active_forecast_paths' if result['scope'] == 'forecast_results' else 'active_model_paths'
        changed = getattr(self, attr) != result['paths']
        setattr(self, attr, result['paths'])
        self.view.viewport().update()
        if 'action' in result:
            action = 'Activated' if result['action'] == 'tagged' else 'Untagged'
            message = f"{action} {result['run_type']} for {result['key']}."
            if result['warning']: message += ' ' + result['warning']
            self.status.setText(message)
            self.artifact_changed.emit(result)
        else:
            self.status.setText('Active model tags loaded.')
        if changed:
            self.tags_changed.emit(self.tagged_paths())
        self.artifact_stopped.emit()
        if self._close_pending: QTimer.singleShot(0, self.close)
        if self.model_tag_refresh_pending:
            self.model_tag_refresh_pending = False
            self.refresh_model_tags()
        elif self.forecast_tag_refresh_pending:
            self.forecast_tag_refresh_pending = False
            self.refresh_forecast_tags()

    def _artifact_failed(self, error):
        self.artifact_task = None
        self.status.setText(f'Could not update model tag: {error}')
        self.artifact_stopped.emit()
        if self._close_pending: QTimer.singleShot(0, self.close)
        if self.model_tag_refresh_pending:
            self.model_tag_refresh_pending = False
            self.refresh_model_tags()
        elif self.forecast_tag_refresh_pending:
            self.forecast_tag_refresh_pending = False
            self.refresh_forecast_tags()

    def toggle_tag(self, path):
        if self._is_indexed_artifact(path):
            return self._start_artifact_task(path)
        relative = str(path.relative_to(self.root)); updated = set(self.tags)
        if relative in updated: updated.remove(relative)
        else: updated.add(relative)
        if self.save_tags(updated): self.status.setText(f"{'Untagged' if relative not in updated else 'Tagged'}: {path.name}")

    def set_view(self, grid):
        self.grid_button.setChecked(grid); self.list_button.setChecked(not grid)
        self.view.setViewMode(QListView.ViewMode.IconMode if grid else QListView.ViewMode.ListMode)
        self.view.setFlow(QListView.Flow.LeftToRight if grid else QListView.Flow.TopToBottom)
        self.view.setWrapping(grid); self.view.setResizeMode(QListView.ResizeMode.Adjust)
        self.view.setIconSize(QSize(48, 48) if grid else QSize(24, 24))
        self.view.setGridSize(QSize(200, 160) if grid else QSize())
        self.view.setSpacing(4)

    def go_up(self):
        if self.current_category == 'Model Parameters' and self.current_directory != self.root / 'model_parameters':
            parent = self.current_directory.parent
            if parent == self.root / 'model_parameters': self.open_category('Model Parameters')
            else: self._open_directory(parent)
            return
        self.current_category = None; self.search.clear(); self.view.setModel(self.root_model)
        self.current_directory = None
        self.view.setRootIndex(self.root_model.index(-1, -1)); self.back.setEnabled(False)
        self.actions_button.setEnabled(False); self.open_folder_button.setEnabled(False); self.path_label.setText("Warehouse")
        self.location_label.setText(f"Warehouse location: {self.root}")
        self.filter_items(self.search.text()); self.update_count()

    def open_category(self, name):
        if name not in BROWSER_FOLDERS: return
        path = self.root / BROWSER_FOLDERS[name]
        if name == 'Reference Files' and path.is_symlink():
            self.status.setText('Cannot open a symbolic-link reference folder.'); return
        try: path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.status.setText(f"Could not open {name}: {exc}"); return
        if name == 'Model Parameters':
            try:
                for folder in MODEL_FOLDERS:
                    target = path / folder
                    if target.is_symlink(): raise OSError(f"Model folder is a symbolic link: {target}")
                    target.mkdir(exist_ok=True)
                    for kind in KIND_FOLDERS:
                        child = target / kind
                        if child.is_symlink(): raise OSError(f'Artifact folder is a symbolic link: {child}')
                        child.mkdir(exist_ok=True)
            except OSError as exc:
                self.status.setText(f"Could not create model folders: {exc}"); return
        self.current_category = name
        self._open_directory(path)
        if name == 'Model Parameters': self.refresh_model_tags()
        elif name == 'Forecast Results': self.refresh_forecast_tags()

    def _open_directory(self, path):
        self.current_directory = path; self.search.clear(); self.proxy.directory = str(path)
        self.proxy.allowed_files = {CALENDAR_FILE} if self.current_category == 'Reference Files' else None
        self.proxy.allowed_folders = MODEL_FOLDERS if path == self.root / 'model_parameters' else KIND_FOLDERS if path.parent == self.root / 'model_parameters' and path.name in MODEL_FOLDERS else ()
        self.proxy.invalidateFilter(); source = self.model.setRootPath(str(path))
        self.view.setModel(self.proxy); self.view.setRootIndex(self.proxy.mapFromSource(source))
        self.view.selectionModel().currentChanged.connect(lambda current, _: self.selection_changed(current))
        parts = path.relative_to(self.root / BROWSER_FOLDERS[self.current_category]).parts
        suffix = ''.join(f'  ›  {MODEL_FOLDERS.get(part, KIND_FOLDERS.get(part, part))}' for part in parts)
        self.path_label.setText(f"Warehouse  ›  {self.current_category}{suffix}"); self.location_label.setText(str(path))
        self.open_folder_button.setEnabled(True); self.back.setEnabled(True)
        self.actions_button.setEnabled(False); self.count.setText("Loading folder…")
        self.status.setText("The school holiday calendar is used by tree models; use File actions to download it." if self.current_category == 'Reference Files' else "Use ⋯ or File actions to tag, rename, download or delete a file.")
        QTimer.singleShot(0, self.update_count)

    def open_folder(self):
        if not self.current_category:
            return
        path = self.current_directory
        if not path.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.status.setText(f"Could not open folder: {path}")

    def filter_items(self, text):
        if self.current_category:
            self.proxy.setFilterFixedString(text)
        else:
            for row in range(self.root_model.rowCount()):
                self.view.setRowHidden(row, text.casefold() not in self.root_model.item(row).text().casefold())
        QTimer.singleShot(0, self.update_count)

    def update_count(self):
        if not self.current_category:
            count = sum(not self.view.isRowHidden(i) for i in range(self.root_model.rowCount()))
        else: count = self.proxy.rowCount(self.view.rootIndex())
        self.count.setText(f"{count} item{'s' if count != 1 else ''}" if count else
                           ("No files match your search." if self.search.text() else "This folder is empty."))

    def path_for_index(self, index):
        if not self.current_category or not index.isValid(): return None
        path = Path(self.model.filePath(self.proxy.mapToSource(index)))
        expected = self.current_directory
        if path.parent != expected or path.is_symlink() or not path.is_file(): return None
        return path

    def activate(self, index):
        if not self.current_category: self.open_category(index.data())
        else:
            path = Path(self.model.filePath(self.proxy.mapToSource(index)))
            if self.current_category == 'Model Parameters' and path.name in self.proxy.allowed_folders and path.is_dir() and not path.is_symlink():
                self._open_directory(path)
            else: self.selection_changed(index)

    def selection_changed(self, index):
        self.actions_button.setEnabled(bool(self.path_for_index(index)))

    def context_menu(self, point):
        index = self.view.indexAt(point)
        if self.path_for_index(index):
            self.view.setCurrentIndex(index); self.selection_changed(index)
            self.show_menu(index, self.view.viewport().mapToGlobal(point))

    def show_selected_menu(self):
        index = self.view.currentIndex()
        if self.path_for_index(index): self.show_menu(index, self.actions_button.mapToGlobal(self.actions_button.rect().bottomLeft()))

    def show_menu(self, index, position):
        path = self.path_for_index(index)
        if not path: return
        if self.current_category == 'Reference Files':
            menu = QMenu(self); menu.setObjectName('warehouseMenu')
            download = menu.addAction(icon('download'), 'Download')
            if menu.exec(position) == download: self.download_dialog(path)
            return
        if self._is_indexed_artifact(path) and self.artifact_task is not None:
            self.status.setText('Wait for the model tag update to finish.'); return
        menu = QMenu(self); menu.setObjectName("warehouseMenu"); menu.setCursor(Qt.CursorShape.PointingHandCursor)
        tag_text = "Untag" if self.is_tagged(path) else ("Tag as active" if self._is_indexed_artifact(path) else "Tag for forecast")
        tag = menu.addAction(icon("tag"), tag_text)
        rename = menu.addAction(icon("pencil"), "Rename")
        download = menu.addAction(icon("download"), "Download")
        menu.addSeparator()
        delete = menu.addAction(icon("trash"), "Delete")
        choice = menu.exec(position)
        if choice == tag: self.toggle_tag(path)
        elif choice == rename: self.rename_dialog(path)
        elif choice == download: self.download_dialog(path)
        elif choice == delete: self.confirm_delete(path)

    def rename_dialog(self, path):
        name, ok = QInputDialog.getText(self, "Rename file", "File name", text=path.name)
        if ok: self.rename_file(path, name)

    def _change_file(self, path, target=None):
        if self.artifact_task is not None or self.model_updates_busy or self.transfer_task is not None:
            self.status.setText('Wait for the current warehouse operation to finish.'); return False
        from forecast_core.storage.warehouse_files import change_file
        try:
            from forecast_core.storage.index import active_artifact_paths, read_index
            from forecast_core.storage.forecast_results import active_forecast_paths, _index as forecast_index
            affected = []
            if target is None:
                selected = str(path.resolve())
                for key, models in read_index(self.root).items():
                    if isinstance(models, dict):
                        for model_id, runs in models.items():
                            if isinstance(runs, dict):
                                affected.extend({'run_type': kind, 'model_id': model_id, 'key': key} for kind, value in runs.items() if kind in ('tuning', 'fitting') and value == selected)
                affected.extend({'run_type': 'forecast', 'key': model_id} for model_id, value in forecast_index(self.root).items() if value == selected)
            change_file(self.root, path, target)
            self.tags = self.load_tags()
            self.active_model_paths = active_artifact_paths(self.root)
            self.active_forecast_paths = active_forecast_paths(self.root)
        except (OSError, ValueError, TypeError) as exc:
            self.status.setText(f"Could not {'rename' if target else 'delete'} file: {exc}"); return False
        self.tags_changed.emit(self.tagged_paths())
        for item in affected: self.artifact_changed.emit(item)
        self.view.viewport().update(); self.actions_button.setEnabled(False)
        QTimer.singleShot(0, self.update_count)
        return True

    def rename_file(self, path, name):
        if not name or name in ('.', '..') or name.strip() != name or name.endswith('.') or any(c in name for c in '<>:"/\\|?*') or any(ord(c) < 32 for c in name):
            self.status.setText('Enter a valid file name without a folder path.'); return False
        target = path.with_name(name)
        if target == path: return True
        if self._change_file(path, target):
            self.status.setText(f'Renamed to {name}.'); return True
        return False

    def download_dialog(self, path):
        destination, _ = QFileDialog.getSaveFileName(self, "Download file", path.name)
        if destination: self.download_file(path, Path(destination))

    def download_file(self, path, destination):
        if self.copy_task:
            self.status.setText("A download is already in progress."); return
        if path.resolve() == destination.resolve():
            self.status.setText("Choose a different destination."); return
        task = CopyTask(path, destination); self.copy_task = task
        task.signals.done.connect(self.copy_done); task.signals.failed.connect(self.copy_failed)
        self.status.setText("Downloading file…"); QThreadPool.globalInstance().start(task)

    def copy_done(self, destination):
        self.copy_task = None; self.status.setText(f"Downloaded to {destination}")

    def copy_failed(self, error):
        self.copy_task = None; self.status.setText(f"Download failed: {error}")

    def confirm_delete(self, path):
        answer = QMessageBox.question(self, "Delete file", f"Delete {path.name}? This cannot be undone.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes: self.delete_file(path)

    def delete_file(self, path):
        if self._change_file(path):
            self.status.setText(f'Deleted {path.name}.'); return True
        return False

    def _transfer_start(self, title, function, finished):
        from .warehouse_transfer import TransferTask
        if self.transfer_task is not None or self.artifact_task is not None or self.model_updates_busy:
            self.status.setText('Wait for the current warehouse or model operation to finish.'); return
        task = TransferTask(function); self.transfer_task = task
        self.import_button.setEnabled(False); self.export_button.setEnabled(False)
        dialog = QProgressDialog(title, 'Cancel', 0, 0, self)
        dialog.setWindowTitle('Data warehouse'); dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0); dialog.setAutoClose(False); dialog.setAutoReset(False)
        dialog.canceled.connect(task.cancelled.set); self.transfer_progress = dialog
        def progress(message):
            if message.startswith('Installing '):
                dialog.setCancelButton(None)
                dialog.setLabelText('Finishing import (cannot cancel): ' + message[11:])
            else:
                dialog.setLabelText(message)
        task.signals.progress.connect(progress)
        task.signals.done.connect(lambda result: self._transfer_finish(task, finished, result, None))
        task.signals.failed.connect(lambda error: self._transfer_finish(task, finished, None, error))
        self.status.setText(title); dialog.show(); QThreadPool.globalInstance().start(task)

    def _transfer_finish(self, task, finished, result, error):
        if self.transfer_task is not task: return
        self.transfer_task = None
        self.transfer_progress.close(); self.transfer_progress.deleteLater(); self.transfer_progress = None
        self.import_button.setEnabled(True); self.export_button.setEnabled(True)
        if self._close_pending:
            self.transfer_stopped.emit()
            QTimer.singleShot(0, self.close); return
        if error:
            self.status.setText(error)
            if error != 'Transfer cancelled.': QMessageBox.warning(self, 'Warehouse transfer failed', error)
            self.transfer_stopped.emit()
            return
        finished(result)
        self.transfer_stopped.emit()

    def export_warehouse(self):
        from forecast_core.storage.warehouse_transfer import list_files
        self._transfer_start('Finding warehouse files…',
                             lambda cancel, progress: list_files(self.root, cancel), self._choose_export_files)

    def _choose_export_files(self, files):
        from .warehouse_transfer import SelectWarehouseFiles
        from forecast_core.storage.warehouse_transfer import plan_export, REFERENCE_FILES
        if not files:
            self.status.setText('There are no warehouse files to export.'); return
        dialog = SelectWarehouseFiles(files, self)
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        selected = dialog.selected()
        if not selected: selected = [path for path in files if path in REFERENCE_FILES]
        if not selected:
            self.status.setText('No files selected for export.'); return
        self._transfer_start('Checking dependencies…',
                             lambda cancel, progress: plan_export(self.root, selected, cancel, progress), self._export_plan_ready)

    def _export_plan_ready(self, plan):
        from forecast_core.storage.warehouse_transfer import export_package
        from .warehouse_transfer import ReviewTransfer
        files = '\n'.join(plan['files'])
        dependencies = '\n'.join(plan['dependencies']) or 'None'
        references = '\n'.join(plan['reference_files']) or 'None found'
        missing = '\n'.join(plan['missing_references']) or 'None'
        summary = ('Some reference files are missing or inaccessible and will not be included.'
                   if plan['missing_references'] else 'All three reference files are included.')
        review = ReviewTransfer('Review export', summary,
            f'Reference files missing or inaccessible (not included):\n{missing}\n\n'
            f'Reference files included:\n{references}\n\nFiles included:\n{files}\n\n'
            f'Automatically included dependencies:\n{dependencies}', 'Continue', self)
        if review.exec() != QDialog.DialogCode.Accepted: return
        path, _ = QFileDialog.getSaveFileName(self, 'Export warehouse package', 'warehouse.zip', 'Warehouse package (*.zip)')
        if not path: return
        self._transfer_start('Exporting warehouse files…',
            lambda cancel, progress: export_package(self.root, path, plan, cancel, progress),
            lambda _: self._transfer_success(f'Exported warehouse package to {path}'))

    def import_warehouse(self):
        from forecast_core.storage.warehouse_transfer import inspect_package
        if self.transfer_task is not None or self.artifact_task is not None or self.model_updates_busy:
            self.status.setText('Wait for the current warehouse or model operation to finish.'); return
        path, _ = QFileDialog.getOpenFileName(self, 'Import warehouse package', '', 'Warehouse package (*.zip)')
        if not path: return
        self._transfer_start('Validating warehouse package…',
            lambda cancel, progress: inspect_package(self.root, path, cancel, progress),
            lambda result: self._import_preview(path, result))

    def _import_preview(self, path, result):
        from forecast_core.storage.warehouse_transfer import import_package
        from .warehouse_transfer import ReviewTransfer
        conflicts = result['conflicts'] + result['selection_conflicts']
        detail = '\n'.join(result['files'])
        conflict_text = '\n'.join(conflicts) if conflicts else 'None'
        missing = '\n'.join(result['missing_references']) or 'None'
        messages = []
        if result['conflicts']: messages.append('The listed existing files will be replaced.')
        else: messages.append('No existing files will be replaced.')
        if result['selection_conflicts']: messages.append('The listed active selections will change.')
        action = ' '.join(messages)
        warning = ' Some reference files are absent from the package.' if result['missing_references'] else ''
        review = ReviewTransfer('Preview warehouse import', 'Validation passed. ' + action + warning,
                                f'Reference files absent from package:\n{missing}\n\nConflicts:\n{conflict_text}\n\nFiles:\n{detail}', 'Import files', self)
        if review.exec() != QDialog.DialogCode.Accepted: return
        self._transfer_start('Importing warehouse files…',
            lambda cancel, progress: import_package(self.root, path, conflicts, cancel, progress, result['token']), self._import_done)

    def _import_done(self, result):
        self.tags = self.load_tags()
        self.warehouse_imported.emit()
        self.refresh_model_tags(); self.refresh_forecast_tags()
        self.tags_changed.emit(self.tagged_paths())
        self.view.viewport().update(); QTimer.singleShot(0, self.update_count)
        self._transfer_success(f"Imported {len(result['files'])} warehouse file(s).")

    def _transfer_success(self, message):
        self.status.setText(message)
        QMessageBox.information(self, 'Data warehouse', message)
