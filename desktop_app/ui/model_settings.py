"""Model settings overlay with validated durable edits."""
import json
from pathlib import Path
from PySide6.QtCore import Qt, QEvent, QDate
from PySide6.QtGui import QColor, QIcon, QPainter, QTextCharFormat
from PySide6.QtWidgets import QBoxLayout, QCalendarWidget, QCheckBox, QComboBox, QDialog, QFrame, QFormLayout, QHBoxLayout, QLineEdit, QMenu, QPushButton, QWidgetAction, QRadioButton, QScrollArea, QSpinBox, QToolButton, QVBoxLayout, QWidget
from forecast_core.training.config import defaults
from ..widgets.common import label

FIELD_LABELS = {'training_months': 'Training length (months)', 'validation_months': 'Validation length (months)',
                'arima_p': 'ARIMA p range', 'arima_d': 'ARIMA d range', 'arima_q': 'ARIMA q range',
                'trends': 'ES trend options', 'seasonalities': 'ES seasonality options', 'damping': 'ES damping options',
                'seasonal_period': 'ES seasonal period (months)', 'weight_increment': 'Ensemble weight increment',
                'alphas': 'Alpha values', 'betas': 'Beta values', 'bootstrap_counts': 'Bootstrap counts',
                'jitters': 'Jitter values', 'seed': 'Random seed', 'inner_training_months': 'Inner training length (months)',
                'inner_validation_months': 'Inner validation length (months)', 'trials': 'Search trials',
                'cv_splits': 'Chronological CV splits'}


class ModelSettingsDialog(QDialog):
    def __init__(self, parent, model_id, model_label, store, tuning=True):
        super().__init__(parent)
        self.model_id, self.store, self.tuning = model_id, store, tuning
        self.setParent(parent, Qt.WindowType.Widget)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowTitle(f'{model_label} settings')
        self.setGeometry(parent.rect()); parent.installEventFilter(self)
        outer = QVBoxLayout(self); outer.setContentsMargins(16, 16, 16, 16)
        self.panel = QFrame(); self.panel.setObjectName('modelSettingsPanel')
        body = QVBoxLayout(self.panel); body.setContentsMargins(24, 22, 24, 22); body.setSpacing(12)
        head = QHBoxLayout(); head.setSpacing(12)
        heading = QVBoxLayout(); heading.setSpacing(3)
        heading.addWidget(label('HYPERPARAMETERS' if tuning else 'MODEL FITTING', 'eyebrow'))
        heading.addWidget(label(model_label, 'sectionTitle', True))
        head.addLayout(heading, 1)
        close = QPushButton('×'); close.setObjectName('modelSettingsClose')
        close.setAccessibleName('Close and save settings'); close.setToolTip('Close and save settings')
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.reject); head.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        body.addLayout(head)
        self.status = label('Saved settings loaded', 'muted', True); body.addWidget(self.status)

        area = QScrollArea(); area.setObjectName('modelSettingsScroll')
        area.setWidgetResizable(True); area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setMinimumHeight(60)
        content = QWidget(); content.setObjectName('modelSettingsContent')
        controls = QVBoxLayout(content); controls.setContentsMargins(0, 0, 4, 0); controls.setSpacing(12)
        self.fields = {}
        if tuning:
            controls.addWidget(label('Tuning starts at the earliest available month for each medication unless a custom start date is selected. The default window is 36 training months followed by 12 validation months. Fitting months are configured separately. Check that the tuning windows do not include the period you intend to forecast.', 'muted', True))
            if model_id in ('random_forest', 'xgboost', 'lightgbm'):
                controls.addWidget(label('Chronological cross-validation scores select tree parameters; the following validation window is evaluated separately using recursive forecasts.', 'muted', True))
            else:
                controls.addWidget(label('Validation scores select parameters and are not an unbiased test.', 'muted', True))
            form = QFormLayout(); form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setHorizontalSpacing(16); form.setVerticalSpacing(9)
            config = store.load(model_id)
            self.custom_start = QCheckBox('Custom start date'); self.custom_start.setObjectName('customStartCheck')
            self.custom_start.setCursor(Qt.CursorShape.PointingHandCursor)
            self.start_date = QLineEdit(config['custom_start_date']); self.start_date.setPlaceholderText('YYYY-MM-DD')
            self.start_date.setObjectName('customStartDate')
            self.start_date.setAccessibleName('Custom start date (YYYY-MM-DD)')
            self.calendar_button = QPushButton('Calendar'); self.calendar_button.setObjectName('customStartCalendarButton')
            self.calendar_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.calendar_button.setAccessibleName('Choose custom start date')
            self.calendar = QCalendarWidget(); self.calendar.setObjectName('customStartCalendar')
            self.calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
            self.calendar.setHorizontalHeaderFormat(QCalendarWidget.HorizontalHeaderFormat.ShortDayNames)
            self.calendar.setMinimumSize(320, 270)
            self.calendar.setDateRange(QDate(1678, 1, 1), QDate(2261, 12, 31))
            assets = Path(__file__).resolve().parents[1] / 'assets'
            for name, icon in (('qt_calendar_prevmonth', 'calendar-left.svg'), ('qt_calendar_nextmonth', 'calendar-right.svg')):
                button = self.calendar.findChild(QToolButton, name)
                button.setArrowType(Qt.ArrowType.NoArrow); button.setIcon(QIcon(str(assets / icon)))
            weekend = QTextCharFormat(); weekend.setForeground(QColor('#819f96'))
            self.calendar.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, weekend)
            self.calendar.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, weekend)
            menu = QMenu(self.calendar_button); menu.setObjectName('customStartCalendarMenu')
            action = QWidgetAction(menu); action.setDefaultWidget(self.calendar); menu.addAction(action)
            def sync_calendar():
                selected = QDate.fromString(self.start_date.text().strip(), 'yyyy-MM-dd')
                if selected.isValid(): self.calendar.setSelectedDate(selected)
            menu.aboutToShow.connect(sync_calendar)
            self.calendar_button.setMenu(menu)
            def select_date(day):
                self.start_date.setText(day.toString('yyyy-MM-dd')); menu.close()
            self.calendar.clicked.connect(select_date)
            self.calendar.activated.connect(select_date)
            self.custom_start.toggled.connect(self.start_date.setEnabled)
            self.custom_start.toggled.connect(self.calendar_button.setEnabled)
            self.custom_start.toggled.connect(lambda: self.status.setText('Unsaved edits'))
            self.start_date.textChanged.connect(lambda: self.status.setText('Unsaved edits'))
            self.custom_start.setChecked(config['custom_start_enabled'])
            self.start_date.setEnabled(self.custom_start.isChecked()); self.calendar_button.setEnabled(self.custom_start.isChecked())
            controls.addWidget(self.custom_start)
            date_row = QHBoxLayout(); date_row.setSpacing(8); date_row.addWidget(self.start_date, 1); date_row.addWidget(self.calendar_button)
            form.addRow('Start date', date_row)
            for key, value in config.items():
                if key in ('custom_start_enabled', 'custom_start_date'): continue
                caption = FIELD_LABELS.get(key, key.replace('_', ' ').capitalize())
                field = QLineEdit(json.dumps(value)); field.setObjectName('modelSettingsField'); field.setAccessibleName(caption)
                field.textChanged.connect(lambda: self.status.setText('Unsaved edits'))
                field.setToolTip('Enter JSON: lists use brackets, strings use double quotes, and null means no option.')
                form.addRow(caption, field); self.fields[key] = field
            controls.addLayout(form)
            controls.addWidget(label('Numeric ranges are inclusive [minimum, maximum]. Other lists are the values to try, for example [0.1, 0.2]. Use null for no trend, seasonality, or depth; use true/false for damping and bootstrap.', 'muted', True))
        else:
            config = store.load_fitting(model_id)
            controls.addWidget(label('Choose the months to use for fitting. All available months can include contract-period observations; select a custom range if forecasting an earlier period.', 'muted', True))
            self.all_months = QRadioButton('All available months')
            self.custom = QRadioButton('Custom range')
            controls.addWidget(self.all_months); controls.addWidget(self.custom)
            form = QFormLayout(); form.setHorizontalSpacing(16); form.setVerticalSpacing(9)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            self.month_fields = {}
            for key, caption in (('start', 'Start month'), ('end', 'End month')):
                row = QHBoxLayout(); row.setSpacing(8); month = QComboBox(); year = QSpinBox()
                month.setObjectName('modelSettingsMonth'); year.setObjectName('modelSettingsYear')
                year.setMinimumHeight(38)
                month.addItems(['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'])
                month.setAccessibleName(caption); year.setAccessibleName(caption + ' year')
                year.setRange(1678, 2261)
                raw = config.get(key, f'{QDate.currentDate().year():04d}-{QDate.currentDate().month():02d}')
                year.setValue(int(raw[:4])); month.setCurrentIndex(int(raw[5:]) - 1)
                row.addWidget(month, 1); row.addWidget(year, 1); form.addRow(caption, row)
                self.month_fields[key] = (month, year)
            controls.addLayout(form)
            self.custom.toggled.connect(lambda enabled: [widget.setEnabled(enabled) for pair in self.month_fields.values() for widget in pair])
            self.custom.setChecked(config['mode'] == 'custom'); self.all_months.setChecked(config['mode'] == 'all')
            for pair in self.month_fields.values():
                for widget in pair: widget.setEnabled(self.custom.isChecked())
        controls.addStretch(); area.setWidget(content); body.addWidget(area, 1)
        self.actions = QBoxLayout(QBoxLayout.Direction.LeftToRight); self.actions.setSpacing(10)
        reset = QPushButton('Restore defaults'); reset.clicked.connect(self.restore_defaults); self.actions.addWidget(reset)
        self.actions.addStretch()
        choose = QPushButton('Select medications'); choose.setObjectName('primaryButton'); choose.clicked.connect(self.accept); self.actions.addWidget(choose)
        body.addLayout(self.actions)
        outer.addWidget(self.panel, 0, Qt.AlignmentFlag.AlignCenter)
        self._resize_panel()

    def _save(self):
        try:
            if not self.tuning:
                values = {'mode': 'all'}
                if self.custom.isChecked():
                    values = {'mode': 'custom', **{key: f'{year.value():04d}-{month.currentIndex()+1:02d}' for key, (month, year) in self.month_fields.items()}}
                self.store.save_fitting(self.model_id, values)
                self.status.setText('Settings saved')
                return True
            values = {}
            for key, field in self.fields.items():
                try: values[key] = json.loads(field.text())
                except json.JSONDecodeError as exc:
                    raise ValueError(f'{FIELD_LABELS.get(key, key)}: enter valid JSON ({exc.msg})') from exc
            values.update(custom_start_enabled=self.custom_start.isChecked(), custom_start_date=self.start_date.text().strip())
            self.store.save(self.model_id, values)
        except (ValueError, OSError) as exc:
            self.status.setText(f'Not saved: {exc}. Correct the settings before closing.')
            return False
        self.status.setText('Settings saved')
        return True

    def restore_defaults(self):
        values = defaults(self.model_id) if self.tuning else {'mode': 'all'}
        try:
            if self.tuning: self.store.save(self.model_id, values)
            else: self.store.save_fitting(self.model_id, values)
        except (ValueError, OSError) as exc:
            self.status.setText(f'Could not restore defaults: {exc}'); return
        if not self.tuning: self.all_months.setChecked(True)
        else:
            self.custom_start.setChecked(False); self.start_date.clear()
        for key, field in self.fields.items(): field.setText(json.dumps(values[key]))
        self.status.setText('Defaults restored and saved')

    def accept(self):
        if self._save(): super().accept()

    def reject(self):
        if self._save(): super().reject()

    def closeEvent(self, event):
        if self._save(): super().closeEvent(event)
        else: event.ignore()

    def paintEvent(self, event):
        painter = QPainter(self); painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

    def _resize_panel(self):
        width = max(1, min(620 if self.tuning else 500, self.parent().width() - 32))
        height = max(1, min(840 if self.tuning else 390, self.parent().height() - 32))
        self.actions.setDirection(QBoxLayout.Direction.TopToBottom if width < 390 else QBoxLayout.Direction.LeftToRight)
        self.panel.setFixedSize(width, height)

    def showEvent(self, event):
        super().showEvent(event); self.setGeometry(self.parent().rect()); self._resize_panel(); self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self.setGeometry(self.parent().rect()); self._resize_panel()
        return super().eventFilter(watched, event)
