"""Alerts table and focused, multi-panel forecast detail overlay."""
from calendar import month_abbr
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
from PySide6.QtCore import QAbstractTableModel, QDate, QEasingCurve, QEvent, QModelIndex, QObject, QPropertyAnimation, QRunnable, QRectF, QSortFilterProxyModel, QSettings, QThreadPool, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QTextCharFormat
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QBoxLayout, QCalendarWidget, QComboBox, QDialog, QDoubleSpinBox,
    QCheckBox, QDateEdit, QFileDialog, QFrame, QGraphicsOpacityEffect, QGridLayout, QHeaderView, QHBoxLayout, QLineEdit, QListView, QPushButton, QScrollArea, QLayout,
    QStyledItemDelegate, QStyle, QStyleOptionViewItem, QTableView, QTableWidget, QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout, QWidget, QSizePolicy, QMessageBox)

from ..alerts import Medication, best_model, calculate, calculate_period, demand_state, sample_medications, valid, valid_consumption, months_for
from ..alert_config import make_config, read_config, validate_config
from ..alert_inputs import load_consumption, build_medications
from ..projection_dates import display_projection_date, effective_projection, parse_projection_date
from ..renewal_consumption import STOCK_KEYS as STOCK_PROJECTION_KEYS, load_report, net_soh, stock_projection_values, summarize, project_stockout, forecast_period
from ..widgets.chart import ForecastChart, HISTORY_COLOR, FORECAST_COLOR, _smooth
from ..widgets.resize_handle import ChartResizeHandle
from ..widgets.common import card, card_layout, label, GroupedNumberEdit, group_number, ungroup_number
from .fitting import FittingToast
from .request_form import RequestForm

MONTHS = tuple(month_abbr[i] for i in range(1, 13))


class LoadSignals(QObject):
    finished = Signal(str, str, object, str)


class InputLoader(QRunnable):
    def __init__(self, kind, path):
        super().__init__(); self.kind = kind; self.path = path; self.signals = LoadSignals()

    def run(self):
        try:
            result = {'consumption': load_consumption, 'validated': load_validated, 'past_12_months': load_report}[self.kind](self.path)
            self.signals.finished.emit(self.kind, self.path, result, '')
        except Exception as exc:
            self.signals.finished.emit(self.kind, self.path, None, str(exc))



RENEWAL_HEADERS = ('SP Int No.', 'Description', 'Final_Code', 'Validation_Action',
                   'Approx. Contract Duration (Month)', 'Approx. Contract Period', 'Qty Required',
                   'Approx. Contract Duration (Month)_1', 'Approx. Contract Period_1', 'Qty Required_1')


def load_validated(path):
    """Read only the validation sheet, retaining its source order and row identity."""
    frame = pd.read_excel(path, sheet_name='gpo_validated', dtype=object)
    columns = {}
    for column in frame.columns:
        normalized = ' '.join(str(column).split())
        if normalized in columns:
            raise ValueError(f'Duplicate column: {normalized}')
        columns[normalized] = column
    if not any(name in columns for name in ('SP Int No.', 'Description')):
        raise ValueError('gpo_validated needs an SP Int No. or Description column.')
    def clean(value):
        if pd.isna(value): return ''
        if isinstance(value, float) and value.is_integer(): return str(int(value))
        return str(value).strip()
    # Excel may store a code as a number with a zero-padded display format.
    # Read those cells with their formats so matching retains the displayed code.
    final_codes = []
    if 'Final_Code' in columns:
        from openpyxl import load_workbook
        from ..renewal_sources import cell_text
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            column_index = list(frame.columns).index(columns['Final_Code']) + 1
            final_codes = [cell_text(row[0]) for row in book['gpo_validated'].iter_rows(
                min_row=2, min_col=column_index, max_col=column_index)]
        finally:
            book.close()
    return [(tuple((final_codes[index] if index < len(final_codes) else clean(row[columns[name]]))
                   if name == 'Final_Code' and name in columns else
                   (clean(row[columns[name]]) if name in columns else '') for name in RENEWAL_HEADERS),
             clean(row[columns['S/N']]) if 'S/N' in columns else '') for index, row in frame.iterrows()]


class RenewalModel(QAbstractTableModel):
    HEADERS = RENEWAL_HEADERS

    def __init__(self, parent=None):
        super().__init__(parent); self.rows = []

    def set_rows(self, rows):
        self.beginResetModel(); self.rows = rows; self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid(): return None
        value = self.rows[index.row()][3][index.column()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole): return value or '-'
        if role == Qt.ItemDataRole.UserRole: return value
        return None


class RenewalProxy(QSortFilterProxyModel):
    def filterAcceptsRow(self, row, parent):
        values = self.sourceModel().rows[row][3]
        return getattr(self, 'query', '').casefold() in ' '.join(values).casefold()


def qty(value):
    return 'Unavailable' if value is None else f'{value:,.0f}' if value == int(value) else f'{value:,.1f}'


def coverage(indices):
    return ', '.join(MONTHS[i] for i in indices) if indices else 'No months recorded'


def period(values, year, is_valid):
    indices = [i for i, value in enumerate(values) if is_valid(value)]
    if not indices or not year:
        return 'Unavailable'
    def month(index):
        return f'{MONTHS[index]} {year % 100:02d}'
    return f'{month(indices[0])} - {month(indices[-1])}'


def discrepancy(result):
    value = result['difference']
    if value is None:
        return 'Unavailable'
    percentage = result['percentage']
    if percentage is None:
        return '—'
    if percentage == 0:
        return '0.00%'
    if abs(percentage) < .005:
        return '+<0.01%' if percentage > 0 else '−<0.01%'
    return f'{percentage:+,.2f}%'.replace('-', '−')


class AlertsModel(QAbstractTableModel):
    HEADERS = ('Medication Name', 'Contract Qty', 'Forecast Total',
               'Recorded Consumption', 'Forecast Remaining', 'Discrepancy', 'State')
    HEADER_HELP = (
        'Medication name from the forecast or consumption key.',
        'Contract quantity. Unavailable while contract quantities are not mapped.',
        'Forecast total over the full forecast period; unavailable if any month is missing.',
        'Sum of available consumption within the forecast period. Missing months are excluded.',
        'Annual forecast minus recorded consumption. This is not remaining contract quantity.',
        'Consumption minus forecast for matching months only, expressed in units and as a percentage of the matched forecast.',
        'Demand state using the selected symmetric threshold: High Demand, Low Demand, Normal, or Unavailable.',
    )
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
        if role == Qt.ItemDataRole.TextAlignmentRole and orientation == Qt.Orientation.Horizontal and 1 <= section <= 4:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADER_HELP[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid(): return None
        medication, model, result = self.rows[index.row()]
        values = (medication.name, medication.contract_qty, result['annual'],
                  result['consumed'], result['balance'], result['percentage'], result['state'])
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 5:
                value = result['percentage']
                arrow = '↗ ' if value is not None and value > 0 else '↘ ' if value is not None and value < 0 else '→ ' if value == 0 else ''
                return arrow + discrepancy(result)
            return qty(values[col]) if 1 <= col <= 4 else values[col]
        if role == Qt.ItemDataRole.ForegroundRole and col == 5 and result['percentage'] is not None:
            dark = self.parent().palette().color(QPalette.ColorRole.Base).lightness() < 128
            colors = {'High Demand': ('#a52632', '#ff858c'), 'Low Demand': ('#795300', '#f5d15a'),
                      'Normal': ('#126b3d', '#72dfac'), 'Unavailable': ('#4e605b', '#a5b7b1')}
            return QColor(colors.get(result['state'], colors['Unavailable'])[int(dark)])
        if role == Qt.ItemDataRole.UserRole:
            return values[col]
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == 5:
                difference = result['difference']
                return (f'{difference:+,.2f} units · Compared: ' + ', '.join(f'{MONTHS[result["months"][i][1]]} {result["months"][i][0]}' for i in result['matched'])) if difference is not None else 'Unavailable · No matched months'
            details = (f'{medication.name} · {medication.code}\n' + result.get('model_description', 'Model unavailable') +
                    f'\nActual months: {', '.join(f'{MONTHS[result["months"][i][1]]} {result["months"][i][0]}' for i in result['available']) or 'None'}'
                    f'\nCompared months: {', '.join(f'{MONTHS[result["months"][i][1]]} {result["months"][i][0]}' for i in result['matched']) or 'None'}\nThreshold: {result["threshold"]:g}%')
            return details
        if role == Qt.ItemDataRole.TextAlignmentRole and 1 <= col <= 4:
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


class DiscrepancyDelegate(AlertCellDelegate):
    def paint(self, painter, option, index):
        from PySide6.QtWidgets import QApplication
        opt = self.prepared(painter, option, index)
        value = index.data(Qt.ItemDataRole.UserRole)
        if value is None or value == 0:
            (opt.widget.style() if opt.widget else QApplication.style()).drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
            return

        opt.text = opt.text[2:]
        opt.rect.adjust(19, 0, 0, 0)
        (opt.widget.style() if opt.widget else QApplication.style()).drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        x, y = option.rect.left() + 7, option.rect.center().y()
        direction = -1 if value > 0 else 1
        path = QPainterPath()
        path.moveTo(x, y + direction * -3)
        path.lineTo(x + 4, y + direction)
        path.lineTo(x + 7, y + direction * -2)
        path.lineTo(x + 12, y + direction * 3)
        path.moveTo(x + 8, y + direction * 3)
        path.lineTo(x + 12, y + direction * 3)
        path.lineTo(x + 12, y - direction)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(index.data(Qt.ItemDataRole.ForegroundRole), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap); pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen); painter.drawPath(path); painter.restore()


class StateBadgeDelegate(AlertCellDelegate):
    COLORS = {'High Demand': ('#fce9e9', '#a52632'),
              'Low Demand': ('#fff2cd', '#795300'),
              'Normal': ('#e2f5e8', '#126b3d'),
              'Unavailable': ('#ebefed', '#4e605b')}
    DARK_COLORS = {'High Demand': ('#492b30', '#f2b4b8'),
                   'Low Demand': ('#483b24', '#e5cb8d'),
                   'Normal': ('#263e33', '#a3d8b8'),
                   'Unavailable': ('#303b39', '#b5c5c0')}

    def paint(self, painter, option, index):
        # Let Qt draw selection and focus, then draw the readable status badge.
        from PySide6.QtWidgets import QStyle, QStyleOptionViewItem, QApplication
        from PySide6.QtCore import QRectF
        opt = self.prepared(painter, option, index)
        text = opt.text; opt.text = ''
        (opt.widget.style() if opt.widget else QApplication.style()).drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        dark = self.parent().palette().color(QPalette.ColorRole.Base).lightness() < 128
        colors = self.DARK_COLORS if dark else self.COLORS
        background, foreground = colors.get(text, colors['Unavailable'])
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
        def key(index):
            medication, _, result = self.sourceModel().rows[index.row()]
            percentage = result['percentage']
            magnitude = abs(percentage) if percentage is not None else (float('inf') if result['difference'] not in (None, 0) else -1)
            return ({'High Demand': 0, 'Low Demand': 1, 'Normal': 2}.get(result['state'], 3),
                    -magnitude, medication.name.casefold(), medication.code.casefold())
        return key(left) < key(right)


class AlertChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.figure = Figure(figsize=(5, 2.4), layout='tight')
        self.canvas = FigureCanvasQTAgg(self.figure); self.canvas.setMinimumHeight(150)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toolbar = NavigationToolbar2QT(self.canvas, self); self.toolbar.setToolTip('Pan, zoom, or save the chart')
        box = QVBoxLayout(self); box.setContentsMargins(0, 0, 0, 0); box.addWidget(self.canvas, 1); box.addWidget(self.toolbar)
        self.points = []; self._hover_index = None
        self.canvas.mpl_connect('motion_notify_event', self._on_hover)
        self.canvas.mpl_connect('figure_leave_event', self._clear_hover)

    def set_data(self, medication, year, result, dark):
        self.dark = dark
        bg, text = ('#1b1b1b', '#a5b7b1') if dark else ('#ffffff', '#667587')
        self.figure.clear(); self.figure.set_facecolor(bg); ax = self.figure.add_subplot(111); ax.set_facecolor(bg)
        months = result.get('display_months', [])
        history = result.get('display_history', ())
        forecast = result.get('display_forecast', ())
        actual = result.get('display_actual', ())
        series = (history, forecast, actual)
        self.points = []; self._hover_index = None
        finite_values = [v for values in series for v in values if valid_consumption(v)]
        low, high = (min(finite_values), max(finite_values)) if finite_values else (0, 1)
        spread = max(high - low, abs(high) * .08, 1); baseline = low - spread * .22 if low < 0 else max(0, low - spread * .22)
        for values, color, name in ((history, HISTORY_COLOR, 'Historical consumption'), (forecast, FORECAST_COLOR, 'Forecast'), (actual, '#d2a000', 'Actual consumption')):
            ax.plot([], [], color=color, marker='o', markersize=3, linewidth=2, label=name)
            run = []
            for i in range(len(months) + 1):
                value = values[i] if i < len(months) else None
                if valid_consumption(value):
                    run.append((i, value)); self.points.append((i, value, name, color, months[i][0]))
                else:
                    if run:
                        xs, ys = zip(*run); ax.plot(xs, ys, color=color, linewidth=2); ax.scatter(xs, ys, color=color, s=14); run = []
        ax.set_xlim(-.5, max(.5, len(months)-.5)); ax.set_ylim(baseline, high + spread * .22)
        ticks = list(range(0, len(months), max(1, (len(months) + 5) // 6)))
        ax.set_xticks(ticks, [f'{MONTHS[months[i][1]]} {months[i][0]}' for i in ticks], rotation=0)
        ax.tick_params(colors=text, labelsize=8, length=0, pad=8)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=3)); ax.grid(False)
        for spine in ax.spines.values(): spine.set_visible(False)
        legend = ax.legend(frameon=False, loc='lower left', bbox_to_anchor=(0, 1.01), fontsize=7, ncol=2)
        for item in legend.get_texts(): item.set_color(text)
        if not finite_values: ax.text(.5, .5, 'No data in selected range', transform=ax.transAxes, ha='center', color=text)
        description = '; '.join(f'{MONTHS[m]} {y}: historical {qty(history[i])}, forecast {qty(forecast[i])}, actual {qty(actual[i])}' for i, (y, m) in enumerate(months))
        self.display_months = months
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
        self._annotation.set_text(f'{MONTHS[self.display_months[x][1]]} {year}\n{name}: {y:,.2f} units'); self._annotation.set_visible(True)
        self.canvas.draw_idle()

    def _clear_hover(self, event=None):
        if self._hover_index is None: return
        self._hover_index = None
        for artist in (self._guide, self._highlight, self._annotation): artist.set_visible(False)
        self.canvas.draw_idle()


class StockDateEdit(QDateEdit):
    """A compact calendar editor with immediate keyboard interaction."""
    def __init__(self, parent=None, *, dark=False):
        super().__init__(parent)
        self.setObjectName('stockStartDate')
        self.setCalendarPopup(True)
        self.setDisplayFormat('dd-MM-yyyy')
        self.setKeyboardTracking(True)
        self.setAccessibleName('Start Date')
        calendar = self.calendarWidget()
        calendar.setObjectName('customStartCalendar')
        calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        calendar.setHorizontalHeaderFormat(QCalendarWidget.HorizontalHeaderFormat.ShortDayNames)
        calendar.setMinimumSize(320, 270)
        weekend = QTextCharFormat(); weekend.setForeground(QColor('#a8c7bb' if dark else '#68877b'))
        calendar.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, weekend)
        calendar.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, weekend)
        assets = Path(__file__).resolve().parents[1] / 'assets'
        for name, icon in (('qt_calendar_prevmonth', 'calendar-left.svg'), ('qt_calendar_nextmonth', 'calendar-right.svg')):
            button = calendar.findChild(QToolButton, name)
            if button:
                button.setArrowType(Qt.ArrowType.NoArrow); button.setIcon(QIcon(str(assets / icon)))
        self._pointer_open = False
        self._calendar_opacity = QGraphicsOpacityEffect(calendar)
        self._calendar_opacity.setOpacity(1.0)
        calendar.setGraphicsEffect(self._calendar_opacity)
        self._calendar_animation = QPropertyAnimation(self._calendar_opacity, b'opacity', self)
        self._calendar_animation.setDuration(150)
        self._calendar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        calendar.installEventFilter(self)

    def mousePressEvent(self, event):
        self._pointer_open = True
        try: super().mousePressEvent(event)
        finally: self._pointer_open = False

    def eventFilter(self, watched, event):
        if watched is self.calendarWidget() and event.type() == QEvent.Type.Show:
            self._calendar_animation.stop()
            # Qt disables this effect when desktop animation is disabled.
            if self._pointer_open and QApplication.isEffectEnabled(Qt.UIEffect.UI_AnimateCombo):
                self._calendar_opacity.setOpacity(0.85)
                self._calendar_animation.setStartValue(0.85)
                self._calendar_animation.setEndValue(1.0)
                self._calendar_animation.start()
            else:
                self._calendar_opacity.setOpacity(1.0)
        return super().eventFilter(watched, event)


class StockBadgeDelegate(QStyledItemDelegate):
    """Draw values as compact badges while retaining native table editing."""
    def __init__(self, panel):
        super().__init__(panel); self.panel = panel

    def paint(self, painter, option, index):
        dark = self.panel.dark; editing = self.panel.stock_editing and bool(index.flags() & Qt.ItemFlag.ItemIsEditable)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ('Enter value' if editing else '-')
        background = ('#273f37' if dark else '#e7f5ef') if editing else ('#303b38' if dark else '#edf2f0')
        foreground = ('#b4ead7' if dark else '#146e56') if editing else ('#c1d0ca' if dark else '#526b62')
        border = ('#64c9a4' if dark else '#158b69') if editing and option.state & QStyle.StateFlag.State_HasFocus else ('#416b5b' if dark else '#b5ddcc') if editing else background
        stockout = parse_projection_date(index.siblingAtColumn(6).data())
        until = parse_projection_date(index.siblingAtColumn(7).data())
        warning = stockout is not None and until is not None and until <= stockout
        if warning and index.column() == 7:
            background = '#512c30' if dark else '#fff0f0'
            border = '#f08484' if dark else '#d64a4a'
            foreground = '#ffb3b3' if dark else '#b42318'
        rect = option.rect.adjusted(9, 7, -9, -7)
        width = min(rect.width(), max(52, option.fontMetrics.horizontalAdvance(text) + 36))
        badge = QRectF(rect.x(), rect.y(), max(0, width), rect.height())
        painter.save(); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(border), 1)); painter.setBrush(QColor(background)); painter.drawRoundedRect(badge.adjusted(.5, .5, -.5, -.5), 10, 10)
        font = option.font
        if index.column() == 6 and index.data(Qt.ItemDataRole.DisplayRole) not in ('-', '—', ''):
            font.setBold(True); foreground = '#a8e9ce' if dark else '#075e46'
            if warning: foreground = '#ffb3b3' if dark else '#b42318'
        painter.setFont(font); painter.setPen(QColor(foreground))
        painter.drawText(badge.adjusted(12, 0, -12, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), option.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, int(width - 24))))
        painter.restore()

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect.adjusted(9, 6, -9, -6))

    def setEditorData(self, editor, index):
        if isinstance(editor, QDateEdit): return
        super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QDateEdit):
            model.setData(index, editor.date().toString('dd-MM-yyyy')); return
        super().setModelData(editor, model, index)

    def createEditor(self, parent, option, index):
        if index.column() in (5, 7):
            editor = StockDateEdit(parent, dark=self.panel.dark)
            editor.setAccessibleName({5: 'Start Date', 6: 'Out of Stock By', 7: 'Projection Until'}[index.column()])
            period = forecast_period(self.panel.page.selected_model(self.panel.medication))
            existing_date = parse_projection_date(index.data(Qt.ItemDataRole.EditRole))
            existing = QDate(existing_date.year, existing_date.month, existing_date.day) if existing_date else QDate()
            initial = existing if existing.isValid() else QDate.currentDate()
            if period and index.column() == 5:
                editor.setAccessibleDescription(f'Valid forecast range: {period[0]:%d-%m-%Y} to {period[1]:%d-%m-%Y}. Enter a date or open the calendar.')
            editor.setDate(initial)
            if index.column() == 5:
                editor.dateChanged.connect(lambda value: self.panel.update_projection(value.toString('yyyy-MM-dd')))
            else:
                def update_warning(value):
                    stockout = parse_projection_date(index.siblingAtColumn(6).data())
                    warning = stockout is not None and value.toPython() <= stockout
                    editor.setStyleSheet(('QDateEdit { color: #ffb3b3; background: #512c30; border: 1px solid #f08484; }' if self.panel.dark else 'QDateEdit { color: #b42318; background: #fff0f0; border: 1px solid #d64a4a; }') if warning else '')
                editor.dateChanged.connect(update_warning)
                update_warning(editor.date())
            return editor
        editor = GroupedNumberEdit(parent) if index.column() in (1, 3) else super().createEditor(parent, option, index)
        if editor is not None and index.column() < 4:
            editor.textChanged.connect(lambda text: self.panel.update_net_soh(index.column(), editor.text()))
        return editor


class AlertPanel(QFrame):
    remove_requested = Signal(object)
    model_selected = Signal(str, str)
    stock_saved = Signal()
    stock_editing_changed = Signal()
    STOCK_KEYS = STOCK_PROJECTION_KEYS
    READ_ONLY_STOCK_KEYS = frozenset(('stock_balance', 'outstanding_po_sa', 'net_soh', 'out_stock'))
    def __init__(self, page, medication, dark, *, comparison=True):
        super().__init__(); self.page = page; self.dark = dark
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.setObjectName('card'); self.manual_height = False; self.chart_height = 230; box = card_layout(self, 14, 8)
        heading = QHBoxLayout(); heading.addWidget(label('MEDICATION FORECAST', 'eyebrow')); heading.addStretch()
        remove = QPushButton('×'); self.remove = remove; remove.setObjectName('alertsRemove'); remove.setAccessibleName('Remove forecast panel'); remove.setToolTip('Remove forecast panel')
        remove.clicked.connect(lambda: self.remove_requested.emit(self)); remove.setVisible(comparison); heading.addWidget(remove); box.addLayout(heading)
        self.title = label(medication.name, 'sectionTitle', True); self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred); self.title.setVisible(not comparison); box.addWidget(self.title)
        self.picker = QComboBox(); self.picker.setAccessibleName('Medication for forecast panel')
        self.picker.setEditable(True); self.picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.picker.completer().setFilterMode(Qt.MatchFlag.MatchContains); self.picker.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.picker.setView(QListView()); self.picker.setMaxVisibleItems(10); self.picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon); self.picker.setMinimumContentsLength(12); self.picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        for item in (page.medications if comparison else (medication,)): self.picker.addItem(item.name if item.name == item.code else f'{item.name} · {item.code}', item.code)
        self.picker.setCurrentIndex(self.picker.findData(medication.code)); self.picker.setVisible(comparison); box.addWidget(self.picker)
        self.model = QComboBox(); self.model.setAccessibleName('Forecast model for medication'); box.addWidget(self.model)
        ranges = QHBoxLayout(); ranges.addWidget(label('From', 'muted')); self.range_from = QComboBox(); self.range_from.setAccessibleName('From month'); ranges.addWidget(self.range_from); ranges.addWidget(label('To', 'muted')); self.range_to = QComboBox(); self.range_to.setAccessibleName('To month'); ranges.addWidget(self.range_to); self.range_reset = QPushButton('Reset range'); ranges.addWidget(self.range_reset); ranges.addStretch(); box.addLayout(ranges)
        self.range_message = label('', 'muted', True); box.addWidget(self.range_message)
        self.range_from.currentIndexChanged.connect(self.refresh_chart); self.range_to.currentIndexChanged.connect(self.refresh_chart); self.range_reset.clicked.connect(self.reset_range)
        self.status = label('', 'muted', True); self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred); box.addWidget(self.status)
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
        stock_heading = QHBoxLayout(); stock_heading.addWidget(label('STOCK & PROJECTION', 'eyebrow')); stock_heading.addStretch()
        self.stock_edit = QPushButton('Edit'); self.stock_edit.setObjectName('stockEdit'); self.stock_edit.setAccessibleName('Edit stock and projection'); self.stock_edit.clicked.connect(self.begin_stock_edit); stock_heading.addWidget(self.stock_edit)
        self.stock_save = QPushButton('Save'); self.stock_save.setObjectName('stockSave'); self.stock_save.setAccessibleName('Save stock and projection'); self.stock_save.clicked.connect(self.save_stock); self.stock_save.hide(); stock_heading.addWidget(self.stock_save)
        self.stock_cancel = QPushButton('Cancel'); self.stock_cancel.setAccessibleName('Cancel stock and projection edits'); self.stock_cancel.clicked.connect(self.cancel_stock_edit); self.stock_cancel.hide(); stock_heading.addWidget(self.stock_cancel)
        self.projection_reset = QPushButton('Reset'); self.projection_reset.setAccessibleName('Reset manual stock and projection edits'); self.projection_reset.setToolTip('Restore the default stock adjustments and dates. Save to apply.'); self.projection_reset.clicked.connect(self.reset_stock_edits); self.projection_reset.hide(); stock_heading.addWidget(self.projection_reset)
        box.addLayout(stock_heading); self.stock_editing = False
        self.stock_table = QTableWidget(1, len(self.STOCK_KEYS)); self.stock_table.setObjectName('stockTable'); self.stock_table.setAccessibleName('Stock and projection details')
        self.stock_table.setHorizontalHeaderLabels(('Current Stock on Hand (SOH)', 'Qty (minus from SOH)', 'Outstanding PO&SA', 'Ad-hoc Qty Adjustment (+/-)', 'Net SOH', 'Start Date', 'Out of Stock By', 'Projection Until'))
        self.stock_table.verticalHeader().hide(); self.stock_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.stock_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.stock_table.setShowGrid(False); delegate = StockBadgeDelegate(self); self.stock_table.setItemDelegate(delegate)
        self.stock_table.itemChanged.connect(lambda item: self.update_net_soh() if item.column() < 4 else self.update_projection() if item.column() == 5 else self.update_projection_status() if item.column() == 7 else None)
        delegate.closeEditor.connect(lambda *_: self.update_net_soh())
        self.stock_table.verticalHeader().setDefaultSectionSize(48)
        self.stock_table.horizontalHeader().setMinimumSectionSize(145)
        self.stock_table.horizontalHeader().setObjectName('stockProjectionHeader')
        self.stock_table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.stock_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.stock_table.horizontalHeader().setStretchLastSection(True)
        self.stock_table.setFixedHeight(116)
        stock_row = QHBoxLayout(); stock_row.setSpacing(12); stock_row.addWidget(self.stock_table, 1)
        average_column = QVBoxLayout(); average_column.setSpacing(4)
        self.average_table = QTableWidget(2, 2); self.average_table.setObjectName('stockTable')
        self.average_table.setAccessibleName('Average monthly consumption')
        self.average_table.setHorizontalHeaderLabels(('Consumption', 'Monthly average'))
        self.average_table.verticalHeader().hide(); self.average_table.setShowGrid(False)
        self.average_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.average_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.average_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.average_table.verticalHeader().setDefaultSectionSize(32)
        self.average_table.setFixedHeight(116); self.average_table.setMinimumWidth(240); self.average_table.setMaximumWidth(320)
        for row, count in enumerate((6, 12)):
            self.average_table.setItem(row, 0, QTableWidgetItem(f'Latest {count} months'))
            self.average_table.setItem(row, 1, QTableWidgetItem('-'))
        self.average_status = label('', 'muted', True)
        self.average_status.setMaximumWidth(320); self.average_status.setTextFormat(Qt.TextFormat.PlainText)
        average_column.addWidget(self.average_table); average_column.addWidget(self.average_status)
        stock_row.addLayout(average_column); box.addLayout(stock_row)
        self.projection_message = label('', 'muted', True); self.projection_message.setMinimumHeight(30)
        self.projection_message.setAccessibleName('Stock projection status'); box.addWidget(self.projection_message)
        self.stock_table.setToolTip('Forecast consumption is spread evenly across each calendar month. Net SOH includes outstanding PO&SA, assumed available from Start Date. Stock reaching zero at the end of a day is reported on that day. The Request Form prorates monthly forecasts by inclusive calendar days from stockout through Projection Until.')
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
        medication = self.page.by_code.get(self.picker.currentData())
        if medication is None: return
        if getattr(self, 'medication', None) != medication:
            self.range_from.clear(); self.range_to.clear()
        self.medication = medication
        self.model.blockSignals(True); self.model.clear()
        self.model.addItem('Default', '')
        saved = self.page.selections.get(self.medication.code, '')
        if saved and not any(m.name == saved for m in self.medication.models):
            self.model.addItem(f'{saved} · unavailable', saved)
        for model in self.medication.models:
            self.model.addItem(f'{model.name} · RMSE {qty(model.rmse)}', model.name)
        self.model.setCurrentIndex(self.model.findData(saved))
        self.model.setEnabled(bool(self.medication.models)); self.model.blockSignals(False); self.refresh(); self.refresh_stock_table()

    def refresh_stock_table(self):
        form = getattr(self, 'request_form', None)
        if form is None or self.stock_editing: return
        if form.code == self.medication.code:
            data = {**form.stored_values, **form.saved_values}
            data['projection_until'] = form.stored_values.get('projection_until', '')
        else:
            try:
                data = json.loads(self.page.settings.value(form.storage_key(self.medication.code), '{}'))
                if not isinstance(data, dict): data = {}
            except (ValueError, TypeError):
                data = {}
        matches = [values[2] for values, serial in self.page.validated_rows if f'{serial}-{values[1]}' == self.medication.code]
        report = summarize(getattr(self.page, 'past_12_months_report', None), matches[0] if len(matches) == 1 else '')
        issues = []
        for row, count in enumerate((6, 12)):
            value, _, reason = report['averages'].get(count, (None, '', report['reason']))
            item = self.average_table.item(row, 1)
            item.setText(f'{Decimal(value):,.2f}' if value is not None else '-')
            item.setToolTip(reason)
            if reason and reason not in issues: issues.append(reason)
        self.average_status.setText(' '.join(issues))
        self._default_start_date = not str(data.get('start_date') or '').strip()
        stock_values = stock_projection_values(data, getattr(self.page, 'past_12_months_report', None),
                                               getattr(self.page, 'past_12_months_path', ''),
                                               matches[0] if len(matches) == 1 else '')
        self._projection_award = data.get('latest_award', '')
        self._projection_legal = data.get('legal_status', '')
        self._projection_override = stock_values['projection_until']
        effective, reason = effective_projection(self._projection_award, self._projection_legal, '')
        self._projection_effective = effective.isoformat() if effective else ''
        for col, key in enumerate(self.STOCK_KEYS):
            value = '' if key == 'net_soh' else (self._projection_override or self._projection_effective if key == 'projection_until' else stock_values[key])
            item = QTableWidgetItem((group_number(value) if col < 5 else display_projection_date(value)) if value.strip() else '-')
            item.setData(Qt.ItemDataRole.UserRole, value)
            item.setToolTip((display_projection_date(value) if col >= 5 else value) if value.strip() else 'No value entered')
            if key in self.READ_ONLY_STOCK_KEYS: item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.stock_table.setItem(0, col, item)
        self.update_net_soh()
        self.update_projection_status()

    def update_projection_status(self):
        item = self.stock_table.item(0, 7)
        if not item: return
        override = item.text().strip() if self.stock_editing and item.text() != display_projection_date(self._projection_effective) else self._projection_override
        _, reason = effective_projection(self._projection_award, self._projection_legal, override)
        text = reason if reason in ('Automatic', 'Manual override') else ('Manual override · ' if override else 'Automatic unavailable · ') + reason
        item.setToolTip(text); item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
        self.projection_reset.setVisible(self.stock_editing)
        self.stock_table.viewport().update()

    def reset_stock_edits(self):
        if not self.stock_editing: return
        self.stock_table.clearFocus()
        self.stock_table.item(0, 1).setText('0')
        self.stock_table.item(0, 3).setText('0')
        self.stock_table.item(0, 5).setText(QDate.currentDate().toString('dd-MM-yyyy'))
        self.reset_projection_date()
        self.update_net_soh()

    def reset_projection_date(self):
        if not self.stock_editing: return
        self._projection_override = ''
        item = self.stock_table.item(0, 7)
        item.setText(display_projection_date(self._projection_effective))
        self.update_projection_status()

    def update_net_soh(self, edited_column=None, edited_text=None):
        items = [self.stock_table.item(0, col) for col in range(5)]
        if any(item is None for item in items): return
        values = [item.text() if self.stock_editing else item.data(Qt.ItemDataRole.UserRole) for item in items[:4]]
        if edited_column is not None: values[edited_column] = edited_text
        result = net_soh(values) if items[0].data(Qt.ItemDataRole.UserRole) else None
        items[4].setText(group_number(result) if result is not None else '-')
        items[4].setToolTip('Sum of the first four signed quantities; blank values count as zero.' if result is not None else 'Enter valid numbers in the first four columns.')
        self.update_projection(stock=result)

    def update_projection(self, start=None, stock=None):
        if not hasattr(self, 'projection_message') or not self.stock_table.item(0, 6): return
        start_item = self.stock_table.item(0, 5)
        if start_item is None: return
        if start is None: start = start_item.text() if self.stock_editing else start_item.data(Qt.ItemDataRole.UserRole)
        if stock is None: stock = ungroup_number(self.stock_table.item(0, 4).text())
        model = self.page.selected_model(self.medication)
        projected, message = project_stockout(model, start, stock)
        item = self.stock_table.item(0, 6)
        item.setText(projected.strftime('%d-%m-%Y') if projected else '-')
        item.setToolTip('Read-only projected stockout date. ' + (message or 'Stock reaches zero on this date.'))
        item.setData(Qt.ItemDataRole.AccessibleTextRole, 'Projected stockout: ' + (projected.strftime('%d-%m-%Y') if projected else message))
        self.stock_table.viewport().update()
        period = forecast_period(model)
        hint = f'Valid Start Date: {period[0]:%d-%m-%Y} to {period[1]:%d-%m-%Y}.' if period else 'Forecast period unavailable.'
        start_item.setToolTip(hint + ' Enter a date or use the calendar picker.')
        self.projection_message.setText(hint + ('  ' + message if message else '  Projected stockout date shown above.'))
        self.projection_message.setAccessibleDescription(self.projection_message.text())

    def set_stock_editing(self, editing):
        self.stock_editing = editing; self.picker.setEnabled(not editing)
        self.stock_edit.setVisible(not editing); self.stock_save.setVisible(editing); self.stock_cancel.setVisible(editing)
        self.stock_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.stock_table.setEditTriggers((QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed | QAbstractItemView.EditTrigger.AnyKeyPressed) if editing else QAbstractItemView.EditTrigger.NoEditTriggers)
        self.projection_reset.setVisible(editing)
        self.stock_table.viewport().update()
        self.stock_editing_changed.emit()

    def begin_stock_edit(self):
        self._saved_projection_override = self._projection_override
        self.set_stock_editing(True)
        for col in range(len(self.STOCK_KEYS)):
            if self.STOCK_KEYS[col] not in self.READ_ONLY_STOCK_KEYS:
                item = self.stock_table.item(0, col); item.setText(group_number(item.data(Qt.ItemDataRole.UserRole)) if col < 5 else display_projection_date(item.data(Qt.ItemDataRole.UserRole)))
        self.update_net_soh()
        self.stock_table.setFocus(); self.stock_table.setCurrentCell(0, 1)

    def cancel_stock_edit(self):
        self.set_stock_editing(False); self.refresh_stock_table(); self.stock_edit.setFocus()

    def stock_changes(self):
        changes = {}
        for col, key in enumerate(self.STOCK_KEYS):
            if key in self.READ_ONLY_STOCK_KEYS: continue
            item = self.stock_table.item(0, col)
            value = ungroup_number(item.text()) if col < 5 else item.text()
            original = ungroup_number(item.data(Qt.ItemDataRole.UserRole)) if col < 5 else item.data(Qt.ItemDataRole.UserRole)
            if col >= 5:
                parsed_value, parsed_original = parse_projection_date(value), parse_projection_date(original)
                if parsed_value: value = parsed_value.isoformat()
                if parsed_original: original = parsed_original.isoformat()
            if key == 'projection_until':
                value = '' if value == self._projection_effective and not self._projection_override else value
                original = getattr(self, '_saved_projection_override', self._projection_override)
                parsed_original = parse_projection_date(original)
                if parsed_original: original = parsed_original.isoformat()
            if value != original: changes[key] = value
        return changes

    def save_stock(self):
        self.stock_table.clearFocus()
        changes = self.stock_changes(); form = self.request_form
        start = self.stock_table.item(0, 5).text().strip()
        _, issue = project_stockout(self.page.selected_model(self.medication), start, ungroup_number(self.stock_table.item(0, 4).text()))
        invalid_date = start and (issue.startswith('Enter a valid') or issue.startswith('Start Date must') or issue == 'Projection unavailable: forecast period is unavailable.')
        if invalid_date and ('start_date' in changes or not self._default_start_date):
            self.projection_message.setText(issue); self.stock_table.setFocus(); self.stock_table.setCurrentCell(0, 5); return False
        if net_soh([self.stock_table.item(0, i).text() for i in range(4)]) is None or (start and self.stock_table.item(0, 4).text() == '-' and not self._default_start_date):
            self.projection_message.setText('Enter valid stock quantities before saving.'); return False
        if self._default_start_date and not invalid_date:
            parsed_start = parse_projection_date(start)
            changes['start_date'] = parsed_start.isoformat() if parsed_start else start
        if changes:
            try:
                data = json.loads(self.page.settings.value(form.storage_key(self.medication.code), '{}'))
                if not isinstance(data, dict): raise ValueError('Invalid saved form')
            except (ValueError, TypeError):
                QMessageBox.warning(self, 'Could not save', 'The saved request form could not be read.'); return False
            data.update(changes)
            self.page.settings.setValue(form.storage_key(self.medication.code), json.dumps(data, ensure_ascii=False)); self.page.settings.sync()
            if self.page.settings.status() != QSettings.Status.NoError:
                QMessageBox.warning(self, 'Could not save', 'Stock and projection changes could not be saved.'); return False
            if form.code == self.medication.code:
                form.stored_values.update(changes)
                if 'projection_until' in changes:
                    form.projection_override = changes['projection_until']
                    form.saved_projection_override = form.projection_override
                    form.saved_stored_values['projection_until'] = form.projection_override
                    form.projection_draft_empty = False
                    if form.editing and form.edit_snapshot:
                        form.edit_snapshot['projection_override'] = form.projection_override
                        form.edit_snapshot['values']['projection_until'] = self.stock_table.item(0, 7).text()
                form.recalculate(); form.changed()
        self.set_stock_editing(False); self.refresh_stock_table(); self.stock_saved.emit(); self.stock_edit.setFocus(); return True

    def confirm_stock_leave(self):
        if self.stock_editing: self.stock_table.clearFocus()
        if not self.stock_editing or not self.stock_changes(): return True
        result = QMessageBox.question(self, 'Unsaved stock and projection', 'Save changes to stock and projection?',
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        if result == QMessageBox.StandardButton.Save: return self.save_stock()
        return result == QMessageBox.StandardButton.Discard

    def select_model(self, *_):
        name = self.model.currentData()
        if name is not None: self.model_selected.emit(self.medication.code, name)
        self.refresh()

    def reset_range(self):
        if self.range_from.count():
            self.range_from.blockSignals(True); self.range_to.blockSignals(True)
            self.range_from.setCurrentIndex(max(0, self.range_from.count()-48)); self.range_to.setCurrentIndex(self.range_to.count()-1)
            self.range_from.blockSignals(False); self.range_to.blockSignals(False); self.refresh_chart()

    def refresh_chart(self, *_):
        if not hasattr(self, '_result'): return
        start, end = self.range_from.currentData(), self.range_to.currentData()
        if start is None or end is None:
            self.range_message.setText('No dates available for this medication.')
            self.chart.set_data(self.medication, None, dict(self._result, display_months=[], display_history=(), display_actual=(), display_forecast=()), self.dark); return
        if start > end:
            self.range_message.setText('From must be earlier than or equal to To.'); return
        self.range_message.setText(f'Showing {self.range_from.currentText()} – {self.range_to.currentText()}')
        months = [(n//12, n%12) for n in range(start, end+1)]
        model = self.page.selected_model(self.medication)
        forecast_months = set(self._result['months'])
        history = tuple(months_for(self.medication.history, y)[m] if (y,m) not in forecast_months else None for y,m in months)
        actual = tuple(months_for(self.medication.actuals, y)[m] if (y,m) in forecast_months else None for y,m in months)
        forecast = tuple(months_for(model.years, y)[m] if model else None for y,m in months)
        data = dict(self._result, display_months=months, display_history=history, display_actual=actual, display_forecast=forecast)
        self.chart.set_data(self.medication, None, data, self.dark)

    def refresh(self):
        model = self.page.selected_model(self.medication)
        result = self.page.result_for(self.medication, model); self._result = result
        self.update_projection()
        matched = ', '.join(f'{MONTHS[result["months"][i][1]]} {result["months"][i][0]}' for i in result['matched']) or 'None'
        self.status.setText(self.page.model_description(self.medication) + f'\nCompared months: {matched} · Threshold: ±{result["threshold"]:g}% · {result["state"]}')
        self.total.setText(qty(result['annual']) if result['annual'] is not None else '—')
        self.total.setToolTip('Forecast total unavailable when months are missing')
        dates = result['months']
        self.total_period.setText(f'{MONTHS[dates[0][1]]} {dates[0][0]} – {MONTHS[dates[-1][1]]} {dates[-1][0]}' if dates else 'Unavailable')
        all_dates = dates + [(y, i) for y in self.medication.history for i, v in enumerate(months_for(self.medication.history, y)) if valid_consumption(v)]
        old = (self.range_from.currentData(), self.range_to.currentData())
        for combo in (self.range_from, self.range_to):
            combo.blockSignals(True); combo.clear()
            if all_dates:
                first = min(y*12+i for y,i in all_dates); last = max(y*12+i for y,i in all_dates)
                for n in range(first, last+1): combo.addItem(f'{MONTHS[n%12]} {n//12}', n)
            combo.blockSignals(False)
        if old[0] is not None and self.range_from.findData(old[0]) >= 0 and self.range_to.findData(old[1]) >= 0:
            self.range_from.blockSignals(True); self.range_to.blockSignals(True); self.range_from.setCurrentIndex(self.range_from.findData(old[0])); self.range_to.setCurrentIndex(self.range_to.findData(old[1])); self.range_from.blockSignals(False); self.range_to.blockSignals(False); self.refresh_chart()
        else:
            self.reset_range()
            if not all_dates: self.refresh_chart()
        while len(self.month_labels) < len(dates):
            field = label('', 'muted'); i = len(self.month_labels); self.month_labels.append(field); self.month_grid.addWidget(field, i // 6, i % 6)
        for i, field in enumerate(self.month_labels):
            if i < len(dates):
                y, m = dates[i]; value = result['monthly'][i]; field.setText(f'{MONTHS[m]} {y}  {value:+.1f}%' if value is not None else f'{MONTHS[m]} {y}  —')
            else: field.setText('')


class AlertsOverlay(QDialog):
    compare_requested = Signal(str)
    def __init__(self, page, medication, dark, parent, *, comparison=False):
        super().__init__(parent); self.page = page; self.dark = dark; self.panels = []; self.comparison = comparison
        self.setParent(parent, Qt.WindowType.Widget); self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModality.WindowModal); self.setObjectName('comparisonOverlay')
        self.setGeometry(parent.rect()); parent.installEventFilter(self)
        outer = QVBoxLayout(self); self.outer = outer; self.maximized = False; outer.setContentsMargins(24, 24, 24, 24); outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.surface = QFrame(); self.surface.setObjectName('alertsSurface'); box = QVBoxLayout(self.surface)
        box.setContentsMargins(22, 20, 22, 20); box.setSpacing(12)
        heading = QHBoxLayout(); heading.addWidget(label('Compare forecasts' if comparison else 'Forecast detail', 'pageTitle'), 1)
        self.load_request_button = QPushButton('Load request'); self.load_request_button.setObjectName('historyButton'); self.load_request_button.clicked.connect(self.load_request)
        heading.addWidget(self.load_request_button)
        self.maximize_button = QPushButton(); self.maximize_button.setObjectName('comparisonMaximize'); self.maximize_button.clicked.connect(self.toggle_maximize); self.set_maximized(False); heading.addWidget(self.maximize_button)
        close = QPushButton('Close'); close.setObjectName('comparisonClose'); close.clicked.connect(self.reject); heading.addWidget(close); box.addLayout(heading)
        self.tabs = QTabWidget(); self.tabs.setObjectName('renewalTabs'); box.addWidget(self.tabs, 1)
        graph = QWidget(); graph_layout = QVBoxLayout(graph); graph_layout.setContentsMargins(0, 12, 0, 0); graph_layout.setSpacing(12)
        graph_layout.addWidget(label('Monthly percentages compare matching months only; gaps indicate unavailable data.', 'muted', True))
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        content = QWidget(); self.grid = QGridLayout(content); self.grid.setContentsMargins(0,0,0,0); self.grid.setSpacing(12)
        self.grid.setColumnStretch(0, 1); self.grid.setColumnStretch(1, 1); self.scroll.setWidget(content); graph_layout.addWidget(self.scroll, 1)
        actions = QHBoxLayout()
        if comparison:
            add = QPushButton('+  Add panel'); add.clicked.connect(lambda: self.add_panel(page.medications[0])); actions.addWidget(add)
        else:
            self.compare_button = QPushButton('Compare panels'); self.compare_button.clicked.connect(lambda: self.compare_requested.emit(self.panels[0].medication.code)); actions.addWidget(self.compare_button)
        actions.addStretch(); graph_layout.addLayout(actions)
        self.request_toast = None
        self.request_form = RequestForm(page, medication, comparison)
        self.request_form.document_completed.connect(self.show_request_toast)
        self.request_form.document_completed.connect(self.refresh_stock_tables)
        self.request_form.sources_updated.connect(self.refresh_stock_tables)
        self.request_form.model_selected.connect(self.request_model_changed)
        self.request_form.picker.currentIndexChanged.connect(self.refresh_stock_tables)
        self.tabs.addTab(graph, 'Graph'); self.tabs.addTab(self.request_form, 'Request Form')
        self.tabs.currentChanged.connect(self.guard_request_tab)
        outer.addStretch(); outer.addWidget(self.surface, 0, Qt.AlignmentFlag.AlignHCenter); outer.addStretch(); self.add_panel(medication); self._resize_surface()

    def load_request(self):
        if any(panel.stock_editing for panel in self.panels): return
        if all(panel.confirm_stock_leave() for panel in self.panels) and self.request_form.load_request():
            self.refresh_stock_tables(); self.tabs.setCurrentWidget(self.request_form)

    def update_request_access(self):
        editing = any(panel.stock_editing for panel in self.panels)
        message = 'Save or cancel Stock & Projection edits before opening the request form.' if editing else ''
        self.tabs.setTabEnabled(self.tabs.indexOf(self.request_form), not editing)
        self.tabs.setTabToolTip(self.tabs.indexOf(self.request_form), message)
        self.load_request_button.setEnabled(not editing)
        self.load_request_button.setToolTip(message)

    def guard_request_tab(self, index):
        if self.tabs.widget(index) is self.request_form and any(panel.stock_editing for panel in self.panels):
            self.tabs.setCurrentIndex(0)

    def show_request_toast(self, title, filename):
        if self.request_toast is not None:
            self.request_toast.hide(); self.request_toast.deleteLater()
        toast = FittingToast(self.surface, '', 1); self.request_toast = toast
        toast.destroyed.connect(lambda: setattr(self, 'request_toast', None) if self.request_toast is toast else None)
        toast.setFixedWidth(min(360, max(1, self.surface.width() - 36)))
        toast.title.setText(title); toast.message.setTextFormat(Qt.TextFormat.PlainText); toast.message.setText(filename)
        toast.detail.setText('Request form'); toast.stop.hide(); toast.progress.hide()
        toast.setAccessibleName(f'{title}: {filename}')
        toast.adjustSize(); self._position_request_toast(); toast.show(); toast.raise_()
        effect = QGraphicsOpacityEffect(toast); toast.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b'opacity', toast); toast.entrance_animation = animation
        animation.setDuration(180); animation.setStartValue(0.0); animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic); animation.start()
        toast.timer.start(4500)

    def _position_request_toast(self):
        if self.request_toast is not None:
            toast = self.request_toast
            toast.move(max(0, self.surface.width() - toast.width() - 18), max(0, self.surface.height() - toast.height() - 18))

    def _resize_surface(self):
        self.surface.setFixedSize(max(1, self.width() if self.maximized else min(1100, self.width() - 48)), max(1, self.height() if self.maximized else min(800, self.height() - 48)))
        if hasattr(self, 'request_toast') and self.request_toast is not None:
            self.request_toast.setFixedWidth(min(360, max(1, self.surface.width() - 36)))
            self.request_toast.adjustSize(); self._position_request_toast()

    def set_maximized(self, maximized):
        self.maximized = maximized
        self.outer.setContentsMargins(*(0, 0, 0, 0) if maximized else (24, 24, 24, 24))
        name = 'Restore forecast detail' if maximized else 'Maximize forecast detail'
        self.maximize_button.setAccessibleName(name); self.maximize_button.setToolTip(name)
        icon = 'restore.svg' if maximized else 'maximize.svg'
        self.maximize_button.setIcon(QIcon(str(Path(__file__).resolve().parents[1] / 'assets' / icon)))
        if hasattr(self, 'surface'): self._resize_surface()

    def toggle_maximize(self):
        self.set_maximized(not self.maximized)

    def reject(self):
        if all(panel.confirm_stock_leave() for panel in self.panels) and self.request_form.confirm_leave():
            super().reject()

    def save_state(self):
        return {'maximized': self.maximized, 'scroll': self.scroll.verticalScrollBar().value(),
                'panels': [{'code': p.medication.code, 'model': p.model.currentData(), 'height': p.chart_height if p.manual_height else None} for p in self.panels]}

    def restore_state(self, state, selected=None):
        for panel in list(self.panels): self.remove_panel(panel)
        for saved in state.get('panels', []):
            if not isinstance(saved, dict): continue
            medication = self.page.by_code.get(saved.get('code'))
            if medication is None: continue
            self.add_panel(medication)
            model = saved.get('model')
            # Model choice is owned by the page, not the saved panel layout.
            height = saved.get('height')
            if isinstance(height, (int, float)) and 230 <= height <= 4096:
                panel = self.panels[-1]; panel.resize_chart(height - panel.chart.height())
        if selected is not None and not any(p.medication.code == selected.code for p in self.panels): self.add_panel(selected)
        self.set_maximized(bool(state.get('maximized', False)))
        scroll = state.get('scroll', 0)
        if isinstance(scroll, int): QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(scroll))

    def add_panel(self, medication):
        panel = AlertPanel(self.page, medication, self.dark, comparison=self.comparison); panel.remove_requested.connect(self.remove_panel)
        panel.request_form = self.request_form
        panel.model_selected.connect(self.model_changed); panel.stock_saved.connect(self.refresh_stock_tables)
        panel.stock_editing_changed.connect(self.update_request_access)
        self.panels.append(panel); self.update_request_access(); self.reflow(); self.refresh_stock_tables()

    def refresh_stock_tables(self, *_):
        for panel in self.panels: panel.refresh_stock_table()
        self.request_form.recalculate()

    def remove_panel(self, panel):
        if not panel.confirm_stock_leave(): return
        self.panels.remove(panel); self.update_request_access(); self.grid.removeWidget(panel); panel.hide(); panel.setParent(None); panel.deleteLater(); self.reflow()

    def reflow(self):
        for panel in self.panels: self.grid.removeWidget(panel)
        for i, panel in enumerate(self.panels):
            self.grid.addWidget(panel, i // 2, i % 2, 1, 2 if len(self.panels) == 1 else 1, Qt.AlignmentFlag.AlignTop if panel.manual_height else Qt.AlignmentFlag(0))

    def model_changed(self, code, name):
        self.page.set_model(code, name)
        if self.request_form.code == code:
            self.request_form.populate_models(); self.request_form.recalculate()
        for panel in self.panels:
            if panel.medication.code == code:
                panel.model.blockSignals(True); panel.model.setCurrentIndex(panel.model.findData(self.page.selections.get(code, ''))); panel.model.blockSignals(False); panel.refresh()

    def request_model_changed(self, code, name):
        for panel in self.panels:
            if panel.medication.code == code:
                panel.model.blockSignals(True); panel.model.setCurrentIndex(panel.model.findData(self.page.selections.get(code, ''))); panel.model.blockSignals(False); panel.refresh()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QEvent.Type.Resize: self.setGeometry(self.parent().rect()); self._resize_surface()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QPainter(self); painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

    def showEvent(self, event):
        super().showEvent(event); self.setGeometry(self.parent().rect()); self._resize_surface(); self.raise_()


class FileSelectionOverlay(QDialog):
    def __init__(self, page, parent):
        super().__init__(parent); self.page = page; self.setParent(parent, Qt.WindowType.Widget)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground); self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setObjectName('comparisonOverlay'); self.setGeometry(parent.rect()); parent.installEventFilter(self)
        outer = QVBoxLayout(self); outer.setContentsMargins(24, 24, 24, 24)
        surface = QFrame(); surface.setObjectName('alertsSurface'); surface.setMaximumWidth(620)
        box = QVBoxLayout(surface); box.setContentsMargins(24, 22, 24, 22); box.setSpacing(14)
        heading = QHBoxLayout(); heading.addWidget(label('Reselect files', 'pageTitle'), 1)
        close = QPushButton('Close'); close.clicked.connect(self.reject); heading.addWidget(close); box.addLayout(heading)
        box.addWidget(label('Choose a replacement file. Your current file stays in use if validation fails.', 'muted', True))
        self.labels = {}; self.buttons = []
        for kind, title in (('consumption', 'Latest consumption history'), ('validated', 'Validated source data'), ('past_12_months', 'Past 12 mths Consumption report')):
            card_frame = QFrame(); card_frame.setObjectName('alertsFileCard'); content = QVBoxLayout(card_frame)
            content.setContentsMargins(16, 14, 16, 14); content.setSpacing(8)
            content.addWidget(label(title, 'sectionTitle'))
            field = label('', 'alertsFileName', True); self.labels[kind] = field; content.addWidget(field)
            button = QPushButton('Choose replacement…'); button.setAccessibleName(f'Replace {title} file')
            button.clicked.connect(lambda checked=False, k=kind: page.choose_file(k, self)); self.buttons.append(button)
            content.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
            if kind == 'validated': content.addWidget(label('preparation.xlsx', 'muted'))
            box.addWidget(card_frame)
        self.status = label('', 'muted', True); box.addWidget(self.status)
        outer.addWidget(surface, 0, Qt.AlignmentFlag.AlignCenter); self.update_files()

    def update_files(self):
        for kind, field in self.labels.items():
            path = {'consumption': self.page.consumption_path, 'validated': self.page.validated_path, 'past_12_months': self.page.past_12_months_path}[kind]
            field.setText(Path(path).name if path else 'No file selected'); field.setToolTip(path)

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QEvent.Type.Resize: self.setGeometry(self.parent().rect())
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QPainter(self); painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

    def showEvent(self, event):
        super().showEvent(event); self.setGeometry(self.parent().rect()); self.raise_()


class ThresholdDialog(QDialog):
    def __init__(self, page):
        super().__init__(page); self.page = page; self.setWindowTitle('Thresholds'); self.setObjectName('thresholdDialog'); self.resize(780, 640)
        box = QVBoxLayout(self); box.setContentsMargins(24, 22, 24, 20); box.setSpacing(12)
        box.addWidget(label('Thresholds', 'pageTitle'))
        default_card = QFrame(); default_card.setObjectName('thresholdDefaultCard'); default_box = QVBoxLayout(default_card); default_box.setContentsMargins(14, 12, 14, 12); default_box.setSpacing(8)
        default_row = QHBoxLayout(); default_row.addWidget(label('Default threshold', 'sectionTitle'))
        self.default = QDoubleSpinBox(); self.default.setObjectName('alertsThreshold'); self.default.setRange(0, 10000); self.default.setSuffix('%'); self.default.setValue(page.default_threshold); self.default.setAccessibleName('Default threshold percentage'); default_row.addWidget(self.default)
        default_row.addStretch(); self.reset_all = QPushButton('Apply to all'); default_row.addWidget(self.reset_all); default_box.addLayout(default_row)
        self.reset_info = label('', 'muted', True); default_box.addWidget(self.reset_info); box.addWidget(default_card)
        box.addWidget(label('MEDICATIONS', 'eyebrow'))
        self.search = QLineEdit(); self.search.setObjectName('warehouseSearch'); self.search.setPlaceholderText('Search medication name or identifier…'); self.search.setAccessibleName('Search medication thresholds'); box.addWidget(self.search)
        self.empty = label('No medications match your search.', 'muted', True); self.empty.hide(); box.addWidget(self.empty)
        scroll = QScrollArea(); scroll.setObjectName('thresholdScroll'); scroll.setWidgetResizable(True); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff); content = QWidget(); content.setObjectName('thresholdList'); rows = QVBoxLayout(content); rows.setContentsMargins(0, 0, 0, 0); rows.setSpacing(6)
        self.fields = {}; self.row_widgets = {}
        for medication in page.medications:
            row_widget = QFrame(); row_widget.setObjectName('thresholdRow'); line = QHBoxLayout(row_widget); line.setContentsMargins(12, 10, 12, 10); line.setSpacing(12)
            name = medication.name if medication.name == medication.code else f'{medication.name} · {medication.code}'
            name_label = label(name, 'thresholdName', True); name_label.setToolTip(name); name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred); name_label.setMinimumWidth(0); line.addWidget(name_label, 1)
            custom = QCheckBox('Use custom'); custom.setAccessibleName(f'Custom threshold for {medication.name}'); custom.setToolTip('Select to edit a custom threshold; clear to use the default.')
            spin = QDoubleSpinBox(); spin.setObjectName('alertsThreshold'); spin.setRange(0, 10000); spin.setSuffix('%'); spin.setAccessibleName(f'Threshold for {medication.name}')
            spin.setValue(page.thresholds.get(medication.code, page.default_threshold))
            custom.setChecked(medication.code in page.thresholds)
            custom.toggled.connect(lambda checked, field=spin: self.reset_field(field) if not checked else None)
            spin.valueChanged.connect(lambda value, toggle=custom: toggle.setChecked(True))
            line.addWidget(custom); line.addWidget(spin); rows.addWidget(row_widget)
            self.fields[medication.code] = (custom, spin)
            self.row_widgets[medication.code] = (row_widget, f'{medication.name} {medication.code}'.casefold())
            custom.toggled.connect(self.update_reset_info)
        rows.addStretch(); scroll.setWidget(content); box.addWidget(scroll, 1)
        self.search.textChanged.connect(self.filter_rows); self.reset_all.clicked.connect(self.clear_overrides)
        self.default.valueChanged.connect(self.update_default_fields); self.update_reset_info()
        self.baseline = label(page.baseline_text(), 'muted', True); box.addWidget(self.baseline)
        actions = QHBoxLayout(); export = QPushButton('Export…'); export.clicked.connect(self.export_config); actions.addWidget(export)
        imp = QPushButton('Import…'); imp.clicked.connect(self.import_config); actions.addWidget(imp)
        actions.addStretch(); cancel = QPushButton('Cancel'); cancel.clicked.connect(self.reject); actions.addWidget(cancel)
        save = QPushButton('Save thresholds'); save.setObjectName('primaryButton'); save.clicked.connect(self.accept); actions.addWidget(save); box.addLayout(actions)

    def overrides(self):
        result = {code: value for code, value in self.page.thresholds.items() if code not in self.fields}
        result.update({code: spin.value() for code, (custom, spin) in self.fields.items() if custom.isChecked()})
        return result

    def export_config(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Export alert configuration', 'alerts.json', 'JSON files (*.json)')
        if not path: return
        try:
            config = make_config(self.default.value(), self.overrides(), self.page.selections)
            from PySide6.QtCore import QSaveFile, QIODevice
            output = QSaveFile(path)
            if not output.open(QIODevice.OpenModeFlag.WriteOnly): raise OSError(output.errorString())
            data = (json.dumps(config, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
            if output.write(data) != len(data) or not output.commit(): raise OSError(output.errorString())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Export failed', str(exc)); return
        self.page.show_toast('Configuration exported', path)

    def import_config(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import alert configuration', '', 'JSON files (*.json)')
        if not path: return
        try: config = read_config(path)
        except (OSError, ValueError, UnicodeError) as exc:
            QMessageBox.warning(self, 'Invalid configuration', str(exc)); return
        lines = [f"Default threshold: {self.default.value():g}% → {config['default_threshold']:g}%"]
        for title, old, new in [('Threshold overrides', self.overrides(), config['threshold_overrides']), ('Model overrides', self.page.selections, config['model_overrides'])]:
            lines.append('\n' + title + ':')
            for code in sorted(set(old) | set(new)):
                suffix = ' · unknown medication' if code not in self.page.by_code else ''
                if title == 'Model overrides' and code in new and code in self.page.by_code and not any(m.name == new[code] for m in self.page.by_code[code].models): suffix += ' · model unavailable; the default model will be used if available'
                lines.append(f"{code}: {old.get(code, 'Default')} → {new.get(code, 'Default')}{suffix}")
            if not old and not new: lines.append('None')
        lines.append('\nApplying replaces all local overrides. Local changes are not synchronized to other devices.')
        if QMessageBox.question(self, 'Preview and import configuration', '\n'.join(lines), QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes: return
        if not self.page.apply_configuration(config, path):
            QMessageBox.warning(self, 'Import failed', 'The configuration could not be saved. Local settings were not changed.'); return
        self.accepted_import = True
        self.accept()

    def filter_rows(self, text):
        for row, terms in self.row_widgets.values(): row.setVisible(text.casefold().strip() in terms)
        self.empty.setVisible(not any(text.casefold().strip() in terms for _, terms in self.row_widgets.values()))

    def update_reset_info(self, *_):
        count = sum(custom.isChecked() for custom, _ in self.fields.values())
        self.reset_info.setText(f'{count} custom override(s).')
        self.reset_all.setEnabled(count > 0)

    def clear_overrides(self):
        for custom, _ in self.fields.values(): custom.setChecked(False)

    def update_default_fields(self, value):
        for custom, spin in self.fields.values():
            if not custom.isChecked(): self.set_field_value(spin, value)

    @staticmethod
    def set_field_value(field, value):
        blocked = field.blockSignals(True); field.setValue(value); field.blockSignals(blocked)

    def reset_field(self, field):
        self.set_field_value(field, self.default.value())


class ContractRenewalPage(QWidget):
    files_ready = Signal()

    def __init__(self, parent=None, medications=None, settings=None):
        super().__init__(parent); self.settings = settings or QSettings('Project Conquer', 'Contract Renewal'); self.medications = tuple(() if medications is None else medications)
        self.settings_warning = ''
        try:
            self.default_threshold = float(self.settings.value('default_threshold', 20, type=float))
            if not valid(self.default_threshold) or self.default_threshold > 10000: raise ValueError()
        except (ValueError, TypeError):
            self.default_threshold = 20
            self.settings_warning = 'Saved default threshold is invalid; using 20%.'
        self.validated_path = ''; self.validated_rows = []; self.consumption_path = ''; self.consumption = None; self.past_12_months_path = ''; self.past_12_months_report = None; self.forecast_results = {}; self.workers = set(); self.toast = None
        self.by_code = {m.code: m for m in self.medications}; self.selections = {}; self.overlay = None; self.files_overlay = None; self.dark = False
        try:
            saved_comparison = json.loads(self.settings.value('comparison_panels', '{}'))
            self.overlay_state = saved_comparison if isinstance(saved_comparison, dict) and isinstance(saved_comparison.get('panels'), list) else None
        except (ValueError, TypeError): self.overlay_state = None
        self.thresholds = {}
        self.import_baseline = None
        try:
            saved = json.loads(self.settings.value('medication_thresholds', '{}'))
            self.thresholds = {code: float(value) for code, value in saved.items() if valid(float(value)) and float(value) <= 10000}
        except (ValueError, TypeError, AttributeError):
            self.thresholds = {}
            self.settings_warning = 'Saved threshold overrides are invalid; using defaults.'
        try:
            state = json.loads(self.settings.value('alert_configuration', '{}'))
            if state:
                config = validate_config(state['configuration'])
                self.default_threshold = config['default_threshold']; self.thresholds = config['threshold_overrides']; self.selections = config['model_overrides']
                self.import_baseline = state.get('baseline')
        except (ValueError, TypeError, KeyError):
            self.settings_warning = 'Saved alert configuration is invalid; previous threshold settings are in use.'
        layout = QVBoxLayout(self); layout.setContentsMargins(24, 20, 24, 20); layout.setSpacing(8)
        layout.addWidget(label('WORKSPACE / MONITORING', 'eyebrow'))
        layout.addWidget(label('Contract Renewal / Extension', 'pageTitle'))
        layout.addWidget(label('Review medications with consumption significantly above or below forecast.', 'muted', True))
        if self.settings_warning: layout.addWidget(label(self.settings_warning, 'muted', True))
        self.files = QFrame(); self.files.setObjectName('card'); files_layout = card_layout(self.files, 16, 10)
        files_layout.addWidget(label('Select your files', 'sectionTitle'))
        files_layout.addWidget(label('Choose files to review validated medications and compare consumption with forecasts.', 'muted', True))
        self.file_labels = {}; self.file_buttons = []; self.file_cards = {}
        self.file_cards_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight); self.file_cards_layout.setSpacing(12)
        for kind, title, description in (('consumption', 'Latest consumption history', 'Monthly consumption to compare with the forecast.'),
                                         ('validated', 'Validated source data', 'Workbook containing the validated medication list.'),
                                         ('past_12_months', 'Past 12 mths Consumption report', 'Workbook containing current stock on hand and remaining contract balance.')):
            panel = QFrame(); panel.setObjectName('alertsFileCard'); self.file_cards[kind] = panel
            panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            content = QVBoxLayout(panel); content.setContentsMargins(18, 16, 18, 16); content.setSpacing(8)
            heading = QHBoxLayout(); icon = label('↥', 'alertsFileIcon'); heading.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
            titles = QVBoxLayout(); titles.setSpacing(3); titles.addWidget(label(title, 'sectionTitle')); titles.addWidget(label(description, 'muted', True)); heading.addLayout(titles, 1); content.addLayout(heading)
            field = label('No file selected', 'alertsFileName', True); self.file_labels[kind] = field; content.addWidget(field)
            button = QPushButton('Choose file…'); button.setObjectName('alertsFileButton'); self.file_buttons.append(button); button.setAccessibleName(f'Choose {title} file'); button.clicked.connect(lambda checked=False, k=kind: self.choose_file(k)); content.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
            if kind == 'validated': content.addWidget(label('preparation.xlsx', 'muted'))
            self.file_cards_layout.addWidget(panel, 1)
        files_layout.addLayout(self.file_cards_layout)
        layout.addWidget(self.files)
        controls = QHBoxLayout(); controls.setContentsMargins(0, 0, 0, 0); controls.setSpacing(8)
        self.compare = QPushButton('Compare panels'); self.compare.clicked.connect(self.open_comparison); controls.addWidget(self.compare)
        self.reset_models = QPushButton('Reset Models'); self.reset_models.setToolTip('Reset all medication model selections to Default'); self.reset_models.clicked.connect(self.reset_model_selections); controls.addWidget(self.reset_models)
        self.reselect = QPushButton('Reselect files'); self.reselect.clicked.connect(self.open_files); controls.addWidget(self.reselect)
        self.configure = QPushButton('Thresholds'); self.configure.setAccessibleName('Configure thresholds'); self.configure.clicked.connect(self.configure_thresholds); controls.addWidget(self.configure)
        self.controls_widget = QWidget(); self.controls_widget.setLayout(controls)
        filters = QHBoxLayout(); filters.setContentsMargins(0, 0, 0, 0); filters.setSpacing(8)
        self.search = QLineEdit(); self.search.setObjectName('warehouseSearch'); self.search.setPlaceholderText('Search item code or medication…'); self.search.setAccessibleName('Search contract renewal'); self.search.setMaximumWidth(340); filters.addWidget(self.search, 1)

        self.year = QComboBox(); self.year.setAccessibleName('Reporting year')
        years = sorted({y for m in self.medications for y in m.actuals} | {y for m in self.medications for model in m.models for y in model.years})
        for year in years: self.year.addItem(str(year), year)
        self.year.hide()
        self.scope = QComboBox(); self.scope.setAccessibleName('Medication state filter')
        for state in ('All', 'High Demand', 'Low Demand', 'Normal'): self.scope.addItem(state, state)
        filters.addWidget(self.scope)
        self.filters_widget = QWidget(); self.filters_widget.setLayout(filters)
        self.toolbar_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight); self.toolbar_layout.setContentsMargins(0, 0, 0, 0); self.toolbar_layout.setSpacing(8)
        self.toolbar_layout.addWidget(self.filters_widget); self.toolbar_layout.addStretch(); self.toolbar_layout.addWidget(self.controls_widget)
        layout.addLayout(self.toolbar_layout)
        self.message = label('Select all three files to continue.', 'muted', True); self.message.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum); layout.addWidget(self.message)
        frame = card(); self.table_frame = frame; fl = card_layout(frame, 0, 0); self.table = AlertsTable(); self.table.setObjectName('alertsTable'); self.table.setShowGrid(False); self.table.setItemDelegate(AlertCellDelegate(self.table)); self.model = RenewalModel(self.table); self.proxy = RenewalProxy(self.table); self.proxy.setSourceModel(self.model); self.table.setModel(self.proxy)
        self.table.setAccessibleName('Contract renewal medication table'); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.table.verticalHeader().hide(); self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive); self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setMinimumSectionSize(160)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i, width in enumerate((160, 300, 160, 220, 230, 200, 160, 230, 200, 160)): self.table.setColumnWidth(i, width)
        self.table.horizontalHeader().moveSection(2, 0)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        fl.addWidget(self.table); layout.addWidget(frame, 1); layout.addStretch(0)
        self.search.textChanged.connect(self.filter_changed); self.year.currentIndexChanged.connect(self.refresh); self.scope.currentIndexChanged.connect(self.refresh)
        self.table.clicked.connect(self.open_row); self.table.activated.connect(self.open_row)
        QTimer.singleShot(0, self.refresh)

    def open_files(self):
        if self.files_overlay is not None: return
        overlay = FileSelectionOverlay(self, self.window()); self.files_overlay = overlay
        overlay.finished.connect(self.close_files); overlay.open()

    def close_files(self, *_):
        overlay = self.files_overlay; self.files_overlay = None
        if overlay is not None:
            overlay.parent().removeEventFilter(overlay); overlay.deleteLater()
        self.reselect.setFocus()

    def choose_file(self, kind, parent=None):
        path, _ = QFileDialog.getOpenFileName(parent or self, 'Select file', '', 'Excel workbook (*.xlsx)' if kind in ('validated', 'past_12_months') else 'Data files (*.csv *.xlsx *.xls)')
        if not path: return
        worker = InputLoader(kind, path); self.workers.add(worker)
        for button in self.file_buttons: button.setEnabled(False)
        if self.files_overlay:
            for button in self.files_overlay.buttons: button.setEnabled(False)
            self.files_overlay.status.setText(f'Validating {Path(path).name}…')
        self.show_toast('Loading file', f'Validating {Path(path).name}…', busy=True)
        worker.signals.finished.connect(lambda k, p, result, error, w=worker: self.file_loaded(w, k, p, result, error))
        self.message.setText(f'Loading {Path(path).name}…'); QThreadPool.globalInstance().start(worker)

    def file_loaded(self, worker, kind, path, result, error):
        self.workers.discard(worker)
        for button in self.file_buttons: button.setEnabled(True)
        if self.files_overlay:
            for button in self.files_overlay.buttons: button.setEnabled(True)
        if error:
            self.message.setText(f'Could not load {Path(path).name}: {error}. Previous valid selection retained.')
            if self.files_overlay: self.files_overlay.status.setText(f'Could not load {Path(path).name}: {error}. Previous file retained.')
            self.show_toast('File could not be loaded', error); return
        if kind == 'validated': self.validated_path = path; self.validated_rows = result
        elif kind == 'consumption': self.consumption_path = path; self.consumption = result
        elif kind == 'past_12_months': self.past_12_months_path = path; self.past_12_months_report = result
        else: raise ValueError(f'Unknown input kind: {kind}')
        self.file_labels[kind].setText(Path(path).name)
        self.file_labels[kind].setToolTip(path)
        if kind == 'past_12_months':
            if self.overlay:
                self.overlay.refresh_stock_tables()
            self.refresh()
        else: self.rebuild_data()
        if self.files_overlay:
            self.files_overlay.update_files(); self.files_overlay.status.setText(f'{Path(path).name} is ready.')
        self.show_toast('File ready', f'{Path(path).name} validated.')
        if self.validated_path and self.consumption_path and self.past_12_months_path:
            self.files_ready.emit()

    def show_toast(self, title, message, busy=False):
        if self.toast is not None: self.toast.deleteLater()
        toast = FittingToast(self, '', 1); self.toast = toast
        toast.destroyed.connect(lambda: setattr(self, 'toast', None) if self.toast is toast else None)
        toast.title.setText(title); toast.message.setText(message); toast.detail.setText('Contract Renewal / Extension'); toast.stop.hide()
        if busy: toast.progress.setRange(0, 0)
        else: toast.progress.hide(); toast.timer.start(4500)
        toast.adjustSize(); toast.move(max(0, self.width() - toast.width() - 18), max(0, self.height() - toast.height() - 18)); toast.show(); toast.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'file_cards_layout'):
            direction = QBoxLayout.Direction.TopToBottom if self.width() < 900 else QBoxLayout.Direction.LeftToRight
            if self.file_cards_layout.direction() != direction: self.file_cards_layout.setDirection(direction)
        if hasattr(self, 'toolbar_layout'):
            direction = QBoxLayout.Direction.TopToBottom if self.width() < 1100 else QBoxLayout.Direction.LeftToRight
            if self.toolbar_layout.direction() != direction: self.toolbar_layout.setDirection(direction)
        if self.toast is not None:
            self.toast.move(max(0, self.width() - self.toast.width() - 18), max(0, self.height() - self.toast.height() - 18))

    def set_forecasts(self, forecasts):
        self.forecast_results = forecasts
        if self.consumption is not None: self.rebuild_data()

    def rebuild_data(self):
        if self.consumption is None: self.refresh(); return
        try:
            medications = build_medications(self.consumption, self.forecast_results)
        except (ValueError, KeyError, TypeError) as exc:
            self.message.setText(f'Unable to use active forecasts: {exc}'); return
        self.medications = medications; self.by_code = {m.code: m for m in medications}
        years = sorted({y for m in medications for y in m.actuals} | {y for m in medications for model in m.models for y in model.years})
        selected = self.year.currentData(); self.year.blockSignals(True); self.year.clear()
        for year in years: self.year.addItem(str(year), year)
        if selected in years: self.year.setCurrentIndex(self.year.findData(selected))
        elif years:
            # Prefer the year with the most usable month/medication comparisons.
            # The newest forecast year may have no actual observations yet.
            def comparison_count(year):
                return sum(len(calculate(m, self.selected_model(m), year)['matched']) for m in medications)
            best_year = max(years, key=lambda y: (comparison_count(y), y))
            self.year.setCurrentIndex(self.year.findData(best_year))
        self.year.blockSignals(False); self.refresh()
        if self.overlay:
            for panel in self.overlay.panels:
                if panel.picker.currentData() in self.by_code:
                    panel.select_medication()
            self.overlay.request_form.populate_models()
            self.overlay.request_form.recalculate()

    def baseline_text(self):
        baseline = self.import_baseline
        if isinstance(baseline, dict):
            return f"Last imported: {baseline.get('name', 'Unknown')} · {baseline.get('imported_at', 'time unavailable')}. Local changes are not automatically synchronized to other devices."
        return 'No configuration imported. Local changes are not automatically synchronized to other devices.'

    def save_configuration(self, default, thresholds, selections, baseline):
        config = make_config(default, thresholds, selections)
        state = json.dumps({'configuration': config, 'baseline': baseline})
        old = self.settings.value('alert_configuration')
        self.settings.setValue('alert_configuration', state); self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            if old is None: self.settings.remove('alert_configuration')
            else: self.settings.setValue('alert_configuration', old)
            self.settings.sync()
            return False
        self.default_threshold = default; self.thresholds = dict(thresholds); self.selections = dict(selections); self.import_baseline = baseline
        self.refresh()
        return True

    def apply_configuration(self, config, path):
        config = validate_config(config)
        baseline = {'name': Path(path).name, 'imported_at': datetime.now(timezone.utc).isoformat(), 'exported_at': config['exported_at']}
        return self.save_configuration(config['default_threshold'], config['threshold_overrides'], config['model_overrides'], baseline)

    def configure_thresholds(self):
        dialog = ThresholdDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted and not getattr(dialog, 'accepted_import', False):
            if self.save_configuration(dialog.default.value(), dialog.overrides(), self.selections, self.import_baseline):
                self.show_toast('Thresholds saved', 'Default and custom thresholds have been updated.')
            else:
                QMessageBox.warning(self, 'Save failed', 'Thresholds could not be saved. Local settings were not changed.')
        elif getattr(dialog, 'accepted_import', False):
            self.show_toast('Configuration imported', 'Local settings were replaced.')
        dialog.deleteLater()

    def selected_model(self, medication):
        name = self.selections.get(medication.code)
        return next((m for m in medication.models if m.name == name), None) or best_model(medication)

    def model_description(self, medication):
        saved = self.selections.get(medication.code)
        model = self.selected_model(medication)
        if saved and not any(m.name == saved for m in medication.models):
            prefix = f'Manual model {saved} is unavailable. '
            return prefix + (f'Default fallback: {model.name} · validation RMSE {qty(model.rmse)}' if model else 'Default recommendation unavailable; choose an available model.')
        if model:
            return f"{'Manual' if saved else 'Default'}: {model.name} · validation RMSE {qty(model.rmse)}"
        return 'Default recommendation unavailable: validation scores, periods or horizons cannot be compared. Choose an available model.'

    def result_for(self, medication, model):
        result = calculate_period(medication, model)
        result['model_description'] = self.model_description(medication)
        result['threshold'] = self.thresholds.get(medication.code, self.default_threshold)
        result['state'] = demand_state(result, result['threshold'])
        return result

    def default_threshold_changed(self, value):
        if not self.save_configuration(value, self.thresholds, self.selections, self.import_baseline):
            self.message.setText('Threshold could not be saved.'); self.message.show()

    def reset_model_selections(self):
        if self.save_configuration(self.default_threshold, self.thresholds, {}, self.import_baseline):
            self.show_toast('Models reset', 'All medications now use Default model selection.')
        else:
            self.message.setText('Model selections could not be reset and saved.'); self.message.show()

    def set_model(self, code, name):
        selections = dict(self.selections)
        if name: selections[code] = name
        else: selections.pop(code, None)
        if self.save_configuration(self.default_threshold, self.thresholds, selections, self.import_baseline):
            self.show_toast('Model selection saved', self.model_description(self.by_code[code]))
        else:
            self.message.setText('Model selection could not be saved.'); self.message.show()

    def filter_changed(self, value):
        self.proxy.query = value; self.proxy.setFilterFixedString(value); self.update_message()

    def refresh(self, *_):
        ready = bool(self.validated_path and self.consumption_path and self.past_12_months_path)
        self.files.setVisible(not ready)
        for widget in (self.controls_widget, self.filters_widget, self.table_frame): widget.setVisible(ready)
        if not ready:
            self.model.set_rows([]); self.message.setText('Select all three files to view medications.'); return
        rows = []
        for index, (values, serial) in enumerate(self.validated_rows):
            key = f'{serial}-{values[1]}'
            medication = self.by_code.get(key)
            if medication is None:
                medication = Medication(key or f'row-{index}', values[1] or values[0] or 'Unavailable', None, {}, ())
                self.by_code[medication.code] = medication
            model = self.selected_model(medication)
            result = self.result_for(medication, model)
            if self.scope.currentData() == 'All' or result['state'] == self.scope.currentData():
                rows.append((medication, model, result, values))
        self.model.set_rows(rows); self.update_message()

    def update_message(self):
        if not (self.validated_path and self.consumption_path and self.past_12_months_path): return
        count = self.proxy.rowCount()
        self.message.setText(f'{count} medication(s) shown · Select a row for details.' if count else 'No medications match the current filters.')
        self.message.show()

    def open_row(self, index):
        if self.overlay is not None or not index.isValid(): return
        medication = self.model.rows[self.proxy.mapToSource(index).row()][0]
        window = self.window(); self.overlay = AlertsOverlay(self, medication, self.dark, window, comparison=False)
        self.overlay.compare_requested.connect(self.promote_to_comparison)
        self.overlay.set_maximized(True)
        self.overlay.finished.connect(self.close_overlay); self.overlay.open()

    def promote_to_comparison(self, code):
        medication = self.by_code.get(code)
        if medication is None: return
        if self.overlay is not None: self.overlay.reject()
        self.open_comparison(medication=medication)

    def open_comparison(self, checked=False, medication=None):
        if self.overlay is not None or not self.medications: return
        selected = medication or self.medications[0]
        selected_model = self.selected_model(medication) if medication is not None else None
        self.overlay = AlertsOverlay(self, selected, self.dark, self.window(), comparison=True)
        if self.overlay_state is not None: self.overlay.restore_state(self.overlay_state, medication)
        self.overlay.finished.connect(self.close_overlay); self.overlay.open()

    def save_comparison_state(self):
        if self.overlay is not None and self.overlay.comparison:
            self.overlay_state = self.overlay.save_state(); self.settings.setValue('comparison_panels', json.dumps(self.overlay_state)); self.settings.sync()

    def close_overlay(self, *_):
        overlay = self.overlay
        self.save_comparison_state()
        self.overlay = None; overlay.parent().removeEventFilter(overlay); overlay.deleteLater(); self.table.setFocus()
