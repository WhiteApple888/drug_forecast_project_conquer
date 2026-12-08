"""Alerts table and focused, multi-panel forecast detail overlay."""
from calendar import month_abbr
import json
from pathlib import Path

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QSortFilterProxyModel, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDoubleSpinBox,
    QCheckBox, QFrame, QGridLayout, QHeaderView, QHBoxLayout, QLineEdit, QPushButton, QScrollArea,
    QStyledItemDelegate, QStyle, QStyleOptionViewItem, QTableView, QVBoxLayout, QWidget, QSizePolicy)

from ..alerts import best_model, calculate, demand_state, sample_medications, valid, months_for
from ..widgets.chart import ForecastChart, HISTORY_COLOR, FORECAST_COLOR, _smooth
from ..widgets.resize_handle import ChartResizeHandle
from ..widgets.common import card, card_layout, label

MONTHS = tuple(month_abbr[i] for i in range(1, 13))


def qty(value):
    return 'Unavailable' if value is None else f'{value:,.0f}' if value == int(value) else f'{value:,.1f}'


def coverage(indices):
    return ', '.join(MONTHS[i] for i in indices) if indices else 'No months recorded'


def discrepancy(result):
    value = result['difference']
    if value is None:
        return 'Unavailable'
    direction = 'above' if value > 0 else 'below' if value < 0 else 'on forecast'
    percentage = result['percentage']
    return f'{qty(abs(value))} {direction} · ' + (f'{abs(percentage):.1f}%' if percentage is not None else 'percentage unavailable')


class AlertsModel(QAbstractTableModel):
    HEADERS = ('Item Code', 'Medication Name', 'Existing Contract Qty', 'Forecasted Qty',
               'Consumption Qty', 'Balance Qty', 'Discrepancy', 'State')
    def __init__(self, parent=None):
        super().__init__(parent); self.rows = []

    def set_rows(self, rows):
        self.beginResetModel(); self.rows = rows; self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid(): return None
        medication, model, result = self.rows[index.row()]
        values = (medication.code, medication.name, medication.contract_qty, result['annual'],
                  result['consumed'], result['balance'], result['percentage'], result['state'])
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return discrepancy(result) if col == 6 else qty(values[col]) if 2 <= col <= 5 else values[col]
        if role == Qt.ItemDataRole.UserRole:
            return values[col]
        if role == Qt.ItemDataRole.ToolTipRole:
            return (f'{medication.name} · {medication.code}\n' + (f'{model.name} · RMSE {qty(model.rmse)}' if model else 'No forecast model available') +
                    f'\nActual months: {coverage(result["available"])}'
                    f'\nCompared months: {coverage(result["matched"])}\nThreshold: {result["threshold"]:g}%')
        if role == Qt.ItemDataRole.TextAlignmentRole and 2 <= col <= 5:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class AlertsTable(QTableView):
    def __init__(self, parent=None):
        super().__init__(parent); self.hover_row = -1
        self.setMouseTracking(True); self.viewport().setMouseTracking(True); self.viewport().installEventFilter(self)

    def mouseMoveEvent(self, event):
        row = self.indexAt(event.position().toPoint()).row()
        if row != self.hover_row:
            self.hover_row = row; self.viewport().update()
        super().mouseMoveEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.viewport() and event.type() == QEvent.Type.Leave:
            self.hover_row = -1; self.viewport().update()
        return super().eventFilter(watched, event)

    def leaveEvent(self, event):
        self.hover_row = -1; self.viewport().update(); super().leaveEvent(event)


class AlertCellDelegate(QStyledItemDelegate):
    def prepared(self, painter, option, index):
        opt = QStyleOptionViewItem(option); self.initStyleOption(opt, index)
        table = self.parent()
        dark = table.palette().color(QPalette.ColorRole.Base).lightness() < 128
        if opt.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(opt.rect, QColor('#354043' if dark else '#e9eeee'))
        elif index.row() == table.hover_row:
            painter.fillRect(opt.rect, QColor('#303a3c' if dark else '#f1f4f4'))
        opt.state &= ~(QStyle.StateFlag.State_HasFocus | QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Selected)
        return opt

    def paint(self, painter, option, index):
        from PySide6.QtWidgets import QApplication
        opt = self.prepared(painter, option, index)
        (opt.widget.style() if opt.widget else QApplication.style()).drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)


class StateBadgeDelegate(AlertCellDelegate):
    COLORS = {'High Demand': ('#fce9e9', '#a52632'),
              'Low Demand': ('#fff2cd', '#795300'),
              'Normal': ('#e2f5e8', '#126b3d'),
              'Unavailable': ('#ebefed', '#4e605b')}

    def paint(self, painter, option, index):
        # Let Qt draw selection and focus, then draw the readable status badge.
        from PySide6.QtWidgets import QStyle, QStyleOptionViewItem, QApplication
        from PySide6.QtCore import QRectF
        opt = self.prepared(painter, option, index)
        text = opt.text; opt.text = ''
        (opt.widget.style() if opt.widget else QApplication.style()).drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        background, foreground = self.COLORS.get(text, self.COLORS['Unavailable'])
        painter.save(); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = min(option.rect.width() - 12, painter.fontMetrics().horizontalAdvance(text) + 20)
        rect = QRectF(option.rect.left() + 7, option.rect.center().y() - 12, max(0, width), 24)
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor(background)); painter.drawRoundedRect(rect, 10, 10)
        painter.setPen(QColor(foreground)); painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text); painter.restore()


class AlertsProxy(QSortFilterProxyModel):
    def filterAcceptsRow(self, row, parent):
        query = getattr(self, 'query', '').casefold()
        medication = self.sourceModel().rows[row][0]
        return query in f'{medication.code} {medication.name}'.casefold()

    def lessThan(self, left, right):
        a = left.data(Qt.ItemDataRole.UserRole); b = right.data(Qt.ItemDataRole.UserRole)
        if a is None: return b is not None
        if b is None: return False
        return a.casefold() < b.casefold() if isinstance(a, str) else a < b


class AlertChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.figure = Figure(figsize=(5, 2.4), layout='tight')
        self.canvas = FigureCanvasQTAgg(self.figure); self.canvas.setMinimumHeight(150)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toolbar = NavigationToolbar2QT(self.canvas, self); self.toolbar.setToolTip('Pan, zoom, or save the example chart')
        box = QVBoxLayout(self); box.setContentsMargins(0, 0, 0, 0); box.addWidget(self.canvas, 1); box.addWidget(self.toolbar)
        self.points = []; self._hover_index = None
        self.canvas.mpl_connect('motion_notify_event', self._on_hover)
        self.canvas.mpl_connect('figure_leave_event', self._clear_hover)

    def set_data(self, medication, year, result, dark):
        self.dark = dark
        bg, text = ('#1b1b1b', '#a5b7b1') if dark else ('#ffffff', '#667587')
        self.figure.clear(); self.figure.set_facecolor(bg); ax = self.figure.add_subplot(111); ax.set_facecolor(bg)
        year = year or 0
        history = months_for(medication.history, year - 1) if year else (None,) * 12
        series = (history, result['forecast'], result['actual'])
        self.points = []; self._hover_index = None
        finite_values = [v for values in series for v in values if valid(v)]
        low, high = (min(finite_values), max(finite_values)) if finite_values else (0, 1)
        spread = max(high - low, high * .08, 1); baseline = max(0, low - spread * .22)
        # Separate runs prevent interpolating across missing observations.
        def draw(values, offset, color, name, smooth=True):
            xs = [offset + i for i, value in enumerate(values) if valid(value)]
            ys = [values[i - offset] for i in xs]
            self.points.extend((x, y, name, color, year - 1 if offset == 0 else year) for x, y in zip(xs, ys))
            ax.plot([], [], color=color, marker='o', markersize=3, linewidth=2, label=name)
            if not xs: return
            runs = []; run = []
            for x, y in zip(xs, ys):
                if run and x != run[-1][0] + 1: runs.append(run); run = []
                run.append((x, y))
            if run: runs.append(run)
            for run in runs:
                rx, ry = zip(*run)
                if smooth and len(run) > 1:
                    curve_x, curve_y = _smooth(ry, rx[0])
                    ForecastChart._gradient(ax, curve_x, curve_y, baseline, color)
                    ax.plot(curve_x, curve_y, color=color, linewidth=2, zorder=3)
                else:
                    if len(run) > 1: ForecastChart._gradient(ax, rx, ry, baseline, color)
                    ax.plot(rx, ry, color=color, linewidth=2, zorder=3)
                ax.scatter(rx, ry, color=color, s=14, zorder=4)
        draw(history, 0, HISTORY_COLOR, 'Historical consumption')
        draw(result['forecast'], 12, FORECAST_COLOR, 'Forecast')
        draw(result['actual'], 12, '#d2a000', 'Actual consumption', False)
        ax.set_xlim(-.5, 23.5); ax.set_ylim(baseline, high + spread * .22)
        ticks = (0, 6, 12, 18)
        ax.set_xticks(ticks, [f'{MONTHS[i % 12]} {str(year - 1 if i < 12 else year)[-2:]}' for i in ticks])
        ax.tick_params(colors=text, labelsize=8, length=0, pad=8)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=3)); ax.grid(False)
        for spine in ax.spines.values(): spine.set_visible(False)
        legend = ax.legend(frameon=False, loc='lower left', bbox_to_anchor=(0, 1.01), fontsize=8, ncol=3)
        for item in legend.get_texts(): item.set_color(text)
        description = f'{medication.name}, historical consumption {year - 1}, forecast and actual consumption {year}, units. ' + '; '.join(
            f'{MONTHS[i]} {year - 1} historical {qty(history[i])}; {MONTHS[i]} {year} forecast {qty(result["forecast"][i])}, actual {qty(result["actual"][i])}' for i in range(12))
        self.ax = ax
        self._guide = ax.axvline(0, color='#52605e' if dark else '#d2dada', linewidth=.9, visible=False, zorder=5)
        self._highlight, = ax.plot([], [], marker='o', markersize=6, markeredgecolor=bg, markeredgewidth=1.5, linestyle='none', visible=False, zorder=6)
        self._annotation = ax.annotate('', xy=(0, 0), xytext=(12, 12), textcoords='offset points', fontsize=9,
            color='#e8efec' if dark else '#293a3c', bbox={'boxstyle': 'round,pad=0.6', 'fc': '#263230' if dark else '#ffffff', 'ec': '#44514e' if dark else '#dce4e2', 'lw': .8}, zorder=7, visible=False, annotation_clip=False)
        self.canvas.setAccessibleName(f'{medication.name} historical, forecast and actual consumption chart')
        self.canvas.setAccessibleDescription(description)
        self.toolbar.update(); self.canvas.draw_idle()

    def _on_hover(self, event):
        if event.inaxes != getattr(self, 'ax', None) or event.x is None or event.y is None or not self.points or self.toolbar.mode:
            self._clear_hover(); return
        candidates = [(self.ax.transData.transform((x, y)), i) for i, (x, y, _, _, _) in enumerate(self.points)]
        pos, index = min(candidates, key=lambda item: (item[0][0] - event.x) ** 2 + (item[0][1] - event.y) ** 2)
        if (pos[0] - event.x) ** 2 + (pos[1] - event.y) ** 2 > 20 ** 2:
            self._clear_hover(); return
        if self._hover_index == index: return
        self._hover_index = index
        x, y, name, color, year = self.points[index]
        self._guide.set_xdata([x, x]); self._guide.set_visible(True)
        self._highlight.set_data([x], [y]); self._highlight.set_color(color); self._highlight.set_visible(True)
        self._annotation.xy = (x, y)
        right = x > 16; top = y > self.ax.get_ylim()[0] + .7 * (self.ax.get_ylim()[1] - self.ax.get_ylim()[0])
        self._annotation.set_horizontalalignment('right' if right else 'left'); self._annotation.set_verticalalignment('top' if top else 'bottom')
        self._annotation.set_position((-12 if right else 12, -12 if top else 12))
        colors = {
            'Historical consumption': ('#0066b2', '#70bdff'),
            'Forecast': ('#006b42', '#72dfac'),
            'Actual consumption': ('#805d00', '#f5d15a'),
        }
        self._annotation.set_color(colors[name][1 if self.dark else 0])
        self._annotation.set_text(f'{MONTHS[x % 12]} {year}\n{name}: {qty(y)} units'); self._annotation.set_visible(True)
        self.canvas.draw_idle()

    def _clear_hover(self, event=None):
        if self._hover_index is None: return
        self._hover_index = None
        for artist in (self._guide, self._highlight, self._annotation): artist.set_visible(False)
        self.canvas.draw_idle()


class AlertPanel(QFrame):
    remove_requested = Signal(object)
    model_selected = Signal(str, str)
    def __init__(self, page, medication, dark):
        super().__init__(); self.page = page; self.dark = dark
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.setObjectName('card'); self.manual_height = False; self.chart_height = 230; box = card_layout(self, 14, 8)
        heading = QHBoxLayout(); heading.addWidget(label('MEDICATION FORECAST', 'eyebrow')); heading.addStretch()
        remove = QPushButton('×'); self.remove = remove; remove.setObjectName('alertsRemove'); remove.setAccessibleName('Remove forecast panel'); remove.setToolTip('Remove forecast panel')
        remove.clicked.connect(lambda: self.remove_requested.emit(self)); heading.addWidget(remove); box.addLayout(heading)
        self.picker = QComboBox(); self.picker.setAccessibleName('Medication for forecast panel')
        for item in page.medications: self.picker.addItem(f'{item.name} · {item.code}', item.code)
        self.picker.setCurrentIndex(self.picker.findData(medication.code)); box.addWidget(self.picker)
        self.model = QComboBox(); self.model.setAccessibleName('Forecast model for medication'); box.addWidget(self.model)
        self.status = label('', 'muted', True); box.addWidget(self.status)
        self.result = QWidget(); self.result.setObjectName('panelResult'); result_layout = QHBoxLayout(self.result)
        result_layout.setContentsMargins(0, 0, 0, 0); result_layout.setSpacing(12)
        self.chart = AlertChart(); self.chart.setMinimumHeight(self.chart_height); self.chart.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored); result_layout.addWidget(self.chart, 1)
        summary = QWidget(); summary.setObjectName('panelSummary'); summary.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        summary_layout = QVBoxLayout(summary); summary_layout.setContentsMargins(0, 8, 0, 0); summary_layout.setSpacing(5)
        summary_layout.addWidget(label('FORECAST TOTAL', 'eyebrow'))
        self.total = label('—', 'panelTotal'); self.total.setAccessibleName('Full year forecast total'); summary_layout.addWidget(self.total)
        self.total_period = label('', 'muted'); summary_layout.addWidget(self.total_period); summary_layout.addStretch()
        result_layout.addWidget(summary, 0, Qt.AlignmentFlag.AlignTop); box.addWidget(self.result, 1)
        box.addWidget(label('MONTHLY DISCREPANCY · ACTUAL VS FORECAST · — UNAVAILABLE', 'eyebrow'))
        self.month_grid = QGridLayout(); self.month_grid.setHorizontalSpacing(12); self.month_grid.setVerticalSpacing(5)
        self.month_labels = []
        for i, month in enumerate(MONTHS):
            field = label('', 'muted'); field.setAccessibleName(f'{month} discrepancy'); self.month_labels.append(field)
            self.month_grid.addWidget(field, i // 6, i % 6)
        box.addLayout(self.month_grid)
        resize_row = QHBoxLayout(); resize_row.addStretch()
        self.resize_handle = ChartResizeHandle(); self.resize_handle.dragged.connect(self.resize_chart); self.resize_handle.reset_requested.connect(self.fit_chart_to_window)
        resize_row.addWidget(self.resize_handle); box.addLayout(resize_row)
        self.picker.currentIndexChanged.connect(self.select_medication)
        self.model.currentIndexChanged.connect(self.select_model)
        self.select_medication()

    def resize_chart(self, delta):
        current = self.chart_height if self.manual_height else self.chart.height()
        self.manual_height = True; self.chart_height = max(230, min(4096, current + delta))
        self.chart.setMinimumHeight(self.chart_height); self.chart.setMaximumHeight(self.chart_height)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        if self.parentWidget() and self.parentWidget().layout(): self.parentWidget().layout().setAlignment(self, Qt.AlignmentFlag.AlignTop)
        self.chart.updateGeometry()

    def fit_chart_to_window(self):
        self.manual_height = False; self.chart.setMinimumHeight(230); self.chart.setMaximumHeight(16777215)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        if self.parentWidget() and self.parentWidget().layout(): self.parentWidget().layout().setAlignment(self, Qt.AlignmentFlag(0))
        self.chart.updateGeometry()

    def select_medication(self, *_):
        self.medication = self.page.by_code[self.picker.currentData()]
        self.model.blockSignals(True); self.model.clear()
        for model in self.medication.models:
            self.model.addItem(f'{model.name} · RMSE {qty(model.rmse)}', model.name)
        selected = self.page.selected_model(self.medication)
        if selected: self.model.setCurrentIndex(self.model.findData(selected.name))
        else: self.model.setCurrentIndex(-1); self.model.setPlaceholderText('Select an available model')
        self.model.setEnabled(bool(self.medication.models)); self.model.blockSignals(False); self.refresh()

    def select_model(self, *_):
        name = self.model.currentData()
        if name: self.model_selected.emit(self.medication.code, name)
        self.refresh()

    def refresh(self):
        model = self.page.selected_model(self.medication)
        result = calculate(self.medication, model, self.page.year.currentData())
        self.status.setText((f'{model.name} · RMSE {qty(model.rmse)}' if model else 'No forecast model available') +
                            f' · Actual: {coverage(result["available"])} · Compared: {coverage(result["matched"])}')
        self.total.setText(qty(result['annual']) if result['annual'] is not None else '—')
        self.total.setToolTip('Full-year forecast unavailable' if result['annual'] is None else 'Full-year forecast quantity')
        self.total_period.setText(f"units · {self.page.year.currentData() or '—'}")
        self.chart.set_data(self.medication, self.page.year.currentData(), result, self.dark)
        for i, field in enumerate(self.month_labels):
            value = result['monthly'][i]
            field.setText(f'{MONTHS[i]}  {value:+.1f}%' if value is not None else f'{MONTHS[i]}  —')
            field.setToolTip('Percentage unavailable: actual or forecast missing, or forecast is zero' if value is None else 'Actual compared with forecast')
            field.setAccessibleDescription(field.toolTip())


class AlertsOverlay(QDialog):
    def __init__(self, page, medication, dark, parent):
        super().__init__(parent); self.page = page; self.dark = dark; self.panels = []
        self.setParent(parent, Qt.WindowType.Widget); self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModality.WindowModal); self.setObjectName('comparisonOverlay')
        self.setGeometry(parent.rect()); parent.installEventFilter(self)
        outer = QVBoxLayout(self); self.outer = outer; self.maximized = False; outer.setContentsMargins(24, 24, 24, 24)
        self.surface = QFrame(); self.surface.setObjectName('alertsSurface'); box = QVBoxLayout(self.surface)
        box.setContentsMargins(22, 20, 22, 20); box.setSpacing(12)
        heading = QHBoxLayout(); heading.addWidget(label('Forecast detail', 'pageTitle'), 1)
        self.maximize_button = QPushButton(); self.maximize_button.setObjectName('comparisonMaximize'); self.maximize_button.clicked.connect(self.toggle_maximize); self.set_maximized(False); heading.addWidget(self.maximize_button)
        close = QPushButton('Close'); close.setObjectName('comparisonClose'); close.clicked.connect(self.reject); heading.addWidget(close); box.addLayout(heading)
        box.addWidget(label(f'{page.year.currentData()} · Example data · Monthly percentages compare matching months only.', 'muted', True))
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        content = QWidget(); self.grid = QGridLayout(content); self.grid.setContentsMargins(0,0,0,0); self.grid.setSpacing(12)
        self.grid.setColumnStretch(0, 1); self.grid.setColumnStretch(1, 1); self.scroll.setWidget(content); box.addWidget(self.scroll, 1)
        actions = QHBoxLayout(); add = QPushButton('+  Add panel'); add.clicked.connect(lambda: self.add_panel(page.medications[0]))
        actions.addWidget(add); actions.addStretch(); box.addLayout(actions)
        outer.addWidget(self.surface); self.add_panel(medication)

    def set_maximized(self, maximized):
        self.maximized = maximized
        self.outer.setContentsMargins(*(0, 0, 0, 0) if maximized else (24, 24, 24, 24))
        name = 'Restore forecast detail' if maximized else 'Maximize forecast detail'
        self.maximize_button.setAccessibleName(name); self.maximize_button.setToolTip(name)
        icon = 'restore.svg' if maximized else 'maximize.svg'
        self.maximize_button.setIcon(QIcon(str(Path(__file__).resolve().parents[1] / 'assets' / icon)))

    def toggle_maximize(self):
        self.set_maximized(not self.maximized)

    def save_state(self):
        return {'maximized': self.maximized, 'scroll': self.scroll.verticalScrollBar().value(),
                'panels': [{'code': p.medication.code, 'height': p.chart_height if p.manual_height else None} for p in self.panels]}

    def restore_state(self, state, selected):
        for panel in list(self.panels): self.remove_panel(panel)
        for saved in state['panels']:
            medication = self.page.by_code.get(saved['code'])
            if medication is None: continue
            self.add_panel(medication)
            if saved['height'] is not None:
                panel = self.panels[-1]; panel.resize_chart(saved['height'] - panel.chart.height())
        if not any(p.medication.code == selected.code for p in self.panels): self.add_panel(selected)
        self.set_maximized(state['maximized'])
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(state['scroll']))

    def add_panel(self, medication):
        panel = AlertPanel(self.page, medication, self.dark); panel.remove_requested.connect(self.remove_panel)
        panel.model_selected.connect(self.model_changed); self.panels.append(panel); self.reflow()

    def remove_panel(self, panel):
        self.panels.remove(panel); self.grid.removeWidget(panel); panel.deleteLater(); self.reflow()

    def reflow(self):
        for panel in self.panels: self.grid.removeWidget(panel)
        for i, panel in enumerate(self.panels): self.grid.addWidget(panel, i // 2, i % 2, Qt.AlignmentFlag.AlignTop if panel.manual_height else Qt.AlignmentFlag(0))

    def model_changed(self, code, name):
        self.page.set_model(code, name)
        for panel in self.panels:
            if panel.medication.code == code:
                panel.model.blockSignals(True); panel.model.setCurrentIndex(panel.model.findData(name)); panel.model.blockSignals(False); panel.refresh()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QEvent.Type.Resize: self.setGeometry(self.parent().rect())
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QPainter(self); painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

    def showEvent(self, event):
        super().showEvent(event); self.setGeometry(self.parent().rect()); self.raise_()


class ThresholdDialog(QDialog):
    def __init__(self, page):
        super().__init__(page); self.page = page; self.setWindowTitle('Medication thresholds'); self.resize(680, 520)
        box = QVBoxLayout(self); box.addWidget(label('Medication thresholds', 'pageTitle'))
        box.addWidget(label('Set an absolute percentage for a medication, or use the default threshold. Changes apply to both high and low demand.', 'muted', True))
        scroll = QScrollArea(); scroll.setWidgetResizable(True); content = QWidget(); rows = QVBoxLayout(content)
        self.fields = {}
        for medication in page.medications:
            line = QHBoxLayout(); line.addWidget(label(f'{medication.name} · {medication.code}', 'muted'), 1)
            custom = QCheckBox('Custom'); custom.setAccessibleName(f'Custom threshold for {medication.name}')
            spin = QDoubleSpinBox(); spin.setRange(0, 10000); spin.setSuffix('%'); spin.setAccessibleName(f'Threshold for {medication.name}')
            spin.setValue(page.thresholds.get(medication.code, page.threshold.value()))
            custom.setChecked(medication.code in page.thresholds); spin.setEnabled(custom.isChecked())
            custom.toggled.connect(spin.setEnabled); line.addWidget(custom); line.addWidget(spin); rows.addLayout(line)
            self.fields[medication.code] = (custom, spin)
        rows.addStretch(); scroll.setWidget(content); box.addWidget(scroll, 1)
        actions = QHBoxLayout(); actions.addStretch(); cancel = QPushButton('Cancel'); cancel.clicked.connect(self.reject); actions.addWidget(cancel)
        save = QPushButton('Save thresholds'); save.setObjectName('primaryButton'); save.clicked.connect(self.accept); actions.addWidget(save); box.addLayout(actions)

    def overrides(self):
        return {code: spin.value() for code, (custom, spin) in self.fields.items() if custom.isChecked()}


class AlertsPage(QWidget):
    def __init__(self, parent=None, medications=None, settings=None):
        super().__init__(parent); self.settings = settings or QSettings('Project Conquer', 'Alerts'); self.medications = tuple(sample_medications() if medications is None else medications)
        self.by_code = {m.code: m for m in self.medications}; self.selections = {}; self.overlay = None; self.overlay_state = None; self.dark = False
        self.thresholds = {}
        try:
            saved = json.loads(self.settings.value('medication_thresholds', '{}'))
            self.thresholds = {code: float(value) for code, value in saved.items() if valid(float(value)) and float(value) <= 10000}
        except (ValueError, TypeError, AttributeError):
            self.thresholds = {}
        layout = QVBoxLayout(self); layout.setContentsMargins(24, 24, 24, 24); layout.setSpacing(14)
        layout.addWidget(label('WORKSPACE / MONITORING', 'eyebrow'))
        layout.addWidget(label('Alerts', 'pageTitle'))
        layout.addWidget(label('Review medications with consumption significantly above or below forecast.', 'muted', True))
        layout.addWidget(label('EXAMPLE DATA · Forecasts, actual consumption, contract quantities and RMSE are illustrative. No warehouse data is connected.', 'notice', True))
        controls = QHBoxLayout(); controls.setSpacing(12)
        self.search = QLineEdit(); self.search.setObjectName('warehouseSearch'); self.search.setPlaceholderText('Search item code or medication…'); self.search.setAccessibleName('Search alerts'); self.search.setMaximumWidth(340); controls.addWidget(self.search)
        controls.addStretch()
        self.configure = QPushButton('Medication thresholds'); self.configure.setAccessibleName('Configure medication thresholds'); self.configure.clicked.connect(self.configure_thresholds); controls.addWidget(self.configure)
        layout.addLayout(controls)
        filters = QHBoxLayout(); filters.setSpacing(12); filters.addWidget(label('Reporting year', 'muted'))
        self.year = QComboBox(); self.year.setAccessibleName('Reporting year')
        years = sorted({y for m in self.medications for y in m.actuals} | {y for m in self.medications for model in m.models for y in model.years})
        for year in years: self.year.addItem(str(year), year)
        filters.addWidget(self.year); filters.addWidget(label('Default threshold', 'muted'))
        self.threshold = QDoubleSpinBox(); self.threshold.setRange(0, 10000); self.threshold.setValue(20); self.threshold.setSuffix('%'); self.threshold.setAccessibleName('Alert threshold percentage'); self.threshold.setToolTip('Default assumption: 20% absolute deviation over matching months'); filters.addWidget(self.threshold); filters.addStretch()
        self.scope = QComboBox(); self.scope.setAccessibleName('Medication state filter'); self.scope.addItem('Alerts only', False); self.scope.addItem('All medications', True); filters.addWidget(self.scope)
        layout.addLayout(filters)
        self.message = label('Loading example alerts…', 'muted', True); layout.addWidget(self.message)
        frame = card(); fl = card_layout(frame, 0, 0); self.table = AlertsTable(); self.table.setObjectName('alertsTable'); self.table.setShowGrid(False); self.table.setItemDelegate(AlertCellDelegate(self.table)); self.model = AlertsModel(self.table); self.proxy = AlertsProxy(self.table); self.proxy.setSourceModel(self.model); self.table.setModel(self.proxy)
        self.table.setItemDelegateForColumn(7, StateBadgeDelegate(self.table)); self.table.setAccessibleName('Medication alerts table'); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.table.verticalHeader().hide(); self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive); self.table.horizontalHeader().setStretchLastSection(True)
        for i, width in enumerate((95, 190, 140, 115, 130, 110, 190, 135)): self.table.setColumnWidth(i, width)
        self.table.setSortingEnabled(True); self.table.sortByColumn(1, Qt.SortOrder.AscendingOrder); fl.addWidget(self.table); layout.addWidget(frame, 1)
        self.search.textChanged.connect(self.filter_changed); self.threshold.valueChanged.connect(self.refresh); self.year.currentIndexChanged.connect(self.refresh); self.scope.currentIndexChanged.connect(self.refresh)
        self.table.clicked.connect(self.open_row); self.table.activated.connect(self.open_row)
        QTimer.singleShot(0, self.refresh)

    def configure_thresholds(self):
        dialog = ThresholdDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.thresholds = dialog.overrides()
            self.settings.setValue('medication_thresholds', json.dumps(self.thresholds)); self.settings.sync()
            self.refresh()
            if self.settings.status() != QSettings.Status.NoError:
                self.message.setText('Thresholds applied for this session but could not be saved.'); self.message.show()
        dialog.deleteLater()

    def selected_model(self, medication):
        name = self.selections.get(medication.code)
        return next((m for m in medication.models if m.name == name), None) or best_model(medication)

    def set_model(self, code, name):
        self.selections[code] = name; self.refresh()

    def filter_changed(self, value):
        self.proxy.query = value; self.proxy.setFilterFixedString(value); self.update_message()

    def refresh(self, *_):
        try:
            year = self.year.currentData(); rows = []
            for medication in self.medications:
                model = self.selected_model(medication)
                result = calculate(medication, model, year)
                threshold = self.thresholds.get(medication.code, self.threshold.value())
                result['threshold'] = threshold; result['state'] = demand_state(result, threshold)
                if self.scope.currentData() or result['state'] in ('High Demand', 'Low Demand'): rows.append((medication, model, result))
            self.model.set_rows(rows)
            coverages = {tuple(calculate(m, self.selected_model(m), year)['available']) for m, _, _ in rows}
            actual_period = coverage(next(iter(coverages))) if len(coverages) == 1 else 'Varies by medication; see row details'
            self.year.setToolTip(f'{year or "No reporting year"} · Actual months: {actual_period} · Default threshold: {self.threshold.value():g}% (initial assumption: 20%); medication overrides apply. Balance uses the full-year forecast minus recorded actuals. Discrepancy compares matching months.')
            self.update_message()
        except Exception as exc:
            self.model.set_rows([]); self.message.setText(f'Unable to load alerts: {exc}'); self.message.show()

    def update_message(self):
        count = self.proxy.rowCount()
        self.message.setText(f'{count} medication(s) · Select a row to view forecast detail.' if count else 'No alerts match the selected year, threshold and search. Missing forecasts or actuals cannot be compared.')
        self.message.show()

    def open_row(self, index):
        if self.overlay is not None or not index.isValid(): return
        medication = self.model.rows[self.proxy.mapToSource(index).row()][0]
        window = self.window(); self.overlay = AlertsOverlay(self, medication, self.dark, window)
        if self.overlay_state is not None: self.overlay.restore_state(self.overlay_state, medication)
        self.overlay.finished.connect(self.close_overlay); self.overlay.open()

    def close_overlay(self, *_):
        overlay = self.overlay; self.overlay_state = overlay.save_state(); self.overlay = None; overlay.parent().removeEventFilter(overlay); overlay.deleteLater(); self.table.setFocus()
