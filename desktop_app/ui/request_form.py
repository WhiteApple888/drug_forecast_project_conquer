"""Manual request form fields from the projection workbook (rows 9–28)."""
import json
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QObject, QPoint, QRunnable, QSettings, QThreadPool, Qt, Signal
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QSizePolicy)

from ..widgets.common import card_layout, label
from ..renewal_sources import SOURCE_KEYS, load_request_sources
from ..plant_parameters import FIELDS, PLANTS, PLANT_KEYS, load_plant_parameters
from ..request_calculations import calculate, choose_model
from ..forecast_models import MODEL_LABELS

CALCULATED_KEYS = ('additional_qty', 'lots', 'packs', 'sa_value')


def plant_cell_text(value):
    text = str(value).strip() if value is not None else ''
    if not text: return '–'
    try:
        if Decimal(text) == 0: return '0'
    except InvalidOperation:
        pass
    return text

# Each key corresponds to a distinct workbook value, including formula outputs.
SECTIONS = (
    ('Contract & vendor', (
        ('contract_number', 'Current Contract Number', False), ('original_qty', 'Original Contract Qty', False),
        ('previous_qty', 'Previous Ext/Nov/Tag along Qty', False), ('vendor', 'Vendor name', False),
        ('start_order', 'Start order by / New SA period', False), ('additional_qty', 'New Additional Qty', False),
        ('lots', 'Estimated No. of lot', False), ('uom', 'UOM (eg. tablet/vial)', False),
        ('excluded_soh', 'Qty to be excluded from SOH (B)', False), ('soh_check', 'SOH check', False),
        ('uom_check', 'UOM check', False), ('latest_award', 'Latest GPO Award', False),
        ('mpp_msp', 'MPP & MSP', False), ('pp2027', 'Submitted PP2027', False),
        ('pp2026', 'Submitted PP2026', False), ('pp2025', 'Submitted PP2025', False),
        ('jow', 'JOW Remarks', True))),
    ('Pricing & quantity', (
        ('price', 'Current Price per Pack / MOQ ($)', False), ('pack_size', 'Pack Size / MOQ', False),
        ('bonus', 'Current bonus scheme', False), ('packs', 'Qty in pack size (eg. Boxes)', False),
        ('sa_value', 'SA Value ($)', False), ('sourcing', 'Sourcing guidance', True))),
    ('Projection', (
        ('last_12', 'Contract can last till (Past 12mth)', False), ('last_6', 'Contract can last till (Past 6mth)', False),
        ('out_stock', 'Out of stock by', False), ('order_date', 'Order by (stock and delivery)', False),
        ('award_end', 'Latest GPO Award end date', False), ('projection_until', 'Projection until *1', False),
        ('projection_date', 'Projection date', False), ('legal_status', 'Legal status', False),
        ('usage_11', 'Past 11mth TTSH & NCID / 6mth ICH: average monthly qty', False),
        ('months_11', 'Past 11mth / 6mth: month(s)', False), ('required_11', 'Past 11mth / 6mth: required qty', False),
        ('usage_6', 'Past 6mth: average monthly qty', False), ('months_6', 'Past 6mth: month(s)', False),
        ('required_6', 'Past 6mth: required qty', False))),
    *tuple((f'{plant} · Plant & MRP', tuple((f'{plant.lower()}_{key}', title, False) for key, title in
        (('rop', 'ROP'), ('lot', 'Lot size'), ('mrp', 'MRP type'), ('gr', 'GR'), ('delivery', 'Plan delivery'))) +
        ((f'{plant.lower()}_remarks', 'Remarks', True),)) for plant in ('ICH', 'NCID', 'TPHD')),
    ('ATA value for additional quantity', tuple((f'ata_{key}_{suffix}', f'{title} · {caption}', False)
        for key, title, suffixes in (('original', 'Original contract', ('qty', 'value')),
          ('previous', 'Previous ext/ novation', ('qty', 'value', 'uv')),
          ('new', 'New ext/ novation', ('qty', 'value', 'uv')),
          ('total_ext', 'Total ext/ novation', ('qty', 'value', 'uv')),
          ('total', 'Total (included original qty)', ('qty', 'value')))
        for suffix in suffixes for caption in ({'qty': 'Qty', 'value': 'Value ($)', 'uv': '% of UV'}[suffix],)) +
        (('allowance', '25% Extension allowance · Qty', False), ('ata_amount', 'ATA amount', True),
         ('ata_letter', 'ATA amount and letter on Ariba', True))),
    ('Remarks & approvals', (('general_remarks', 'Remarks', True),
        ('buyer', "Buyer's Note", True), ('drug_master_remarks', 'Drug Master / iPharm remarks', True), ('purchaser', 'Projection and MRP changes by purchaser', True),
        ('pharmacist', 'Approval for projection & MRP changes by pharmacist', True),
        ('manager', 'Approval for EXT/Novation/ITQ/RFP with value >$20,000 by Procurement Manager', True))),
)


class FieldResizeHandle(QWidget):
    """Resize one text field without changing its contents or edit state."""
    MINIMUM_HEIGHT = 44

    def __init__(self, field, title):
        super().__init__(); self.field = field; self.drag_origin = None
        self.setObjectName('requestResizeHandle'); self.setFixedHeight(16)
        self.setCursor(Qt.CursorShape.SizeVerCursor); self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f'Resize {title}')
        self.setToolTip('Drag vertically to resize; use Up and Down arrow keys when focused.')

    def paintEvent(self, event):
        painter = QPainter(self); color = self.palette().color(QPalette.ColorRole.Highlight if self.hasFocus() else QPalette.ColorRole.Mid)
        painter.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        x = self.width() // 2
        for y in (6, 10): painter.drawLine(x - 11, y, x + 11, y)

    def resize_field(self, height):
        self.field.setFixedHeight(max(self.MINIMUM_HEIGHT, height))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = event.globalPosition().y(); self.start_height = self.field.height()
            event.accept()
        else: super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None:
            self.resize_field(self.start_height + round(event.globalPosition().y() - self.drag_origin))
            event.accept()
        else: super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.drag_origin is not None:
            self.resize_field(self.start_height + round(event.globalPosition().y() - self.drag_origin))
            self.drag_origin = None; event.accept()
        else: super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.resize_field(self.field.height() + (16 if event.key() == Qt.Key.Key_Down else -16)); event.accept()
        else: super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event); self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event); self.update()


class FormSection(QFrame):
    def __init__(self, title, fields, edits, resizable=False):
        super().__init__(); self.setObjectName('card')
        box = card_layout(self, 16, 10); box.addWidget(label(title, 'sectionTitle'))
        self.grid = QGridLayout(); self.grid.setHorizontalSpacing(16); self.grid.setVerticalSpacing(12); box.addLayout(self.grid)
        self.items = []; self.resizable = resizable; self.handles = {}
        for key, title, multiline in fields:
            widget = QWidget(); layout = QVBoxLayout(widget); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(5)
            caption = label(title, 'muted', True); layout.addWidget(caption)
            edit = QPlainTextEdit() if multiline or resizable else QLineEdit()
            edit.setObjectName('requestField'); edit.setAccessibleName(title); edit.setMinimumWidth(0)
            if resizable or multiline: edit.setFixedHeight(72 if multiline else 44)
            else: edit.setMinimumHeight(34)
            layout.addWidget(edit)
            if resizable:
                handle = FieldResizeHandle(edit, title); self.handles[key] = handle; layout.addWidget(handle)
            edits[key] = edit; self.items.append(widget)
        self.columns = 0; self.reflow(2)

    def reflow(self, columns):
        if self.columns == columns: return
        self.columns = columns
        for i, widget in enumerate(self.items):
            self.grid.addWidget(widget, i // columns, i % columns, Qt.AlignmentFlag.AlignTop if self.resizable else Qt.AlignmentFlag(0))
        self.grid.setColumnStretch(0, 1); self.grid.setColumnStretch(1, 1 if columns == 2 else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event); self.reflow(1 if event.size().width() < 620 else 2)


# Each field has a single owner and remains manually editable.
FIELD_DEFINITIONS = {key: (title, multiline) for _, fields in SECTIONS for key, title, multiline in fields}


def make_field(key, edits, caption=None):
    title, multiline = FIELD_DEFINITIONS[key]
    edit = QPlainTextEdit() if multiline else QLineEdit()
    edit.setObjectName('requestField'); edit.setAccessibleName(caption or title); edit.setMinimumWidth(0)
    edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    if multiline: edit.setFixedHeight(64)
    else: edit.setMinimumHeight(30)
    edits[key] = edit
    return edit


def add_heading(box, title, badge=None):
    heading = QHBoxLayout(); heading.setSpacing(8)
    heading.addWidget(label(title, 'sectionTitle', True), 1)
    if badge: heading.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
    box.addLayout(heading)


def make_card(title, badge=None):
    frame = QFrame(); frame.setObjectName('requestCard')
    box = card_layout(frame, 14, 9); add_heading(box, title, badge)
    return frame, box


class RequestPopover(QFrame):
    """A screen-bounded popup anchored to a heading badge."""
    def __init__(self, badge, title, preferred_width=420, minimum_body_width=0):
        super().__init__(badge, Qt.WindowType.Popup)
        self.badge = badge; self.setObjectName('requestPopover')
        self.preferred_width = preferred_width; self.minimum_body_width = minimum_body_width
        box = card_layout(self, 14, 9)
        heading = QHBoxLayout(); heading.addWidget(label(title, 'sectionTitle', True), 1)
        close = QPushButton('×'); close.setObjectName('requestBadge')
        close.setAccessibleName(f'Close {title}'); close.clicked.connect(self.close)
        heading.addWidget(close); box.addLayout(heading)
        self.scroll = QScrollArea(); self.scroll.setObjectName('requestPopoverScroll')
        self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QWidget(); self.body_box = QVBoxLayout(self.body)
        self.body_box.setContentsMargins(0, 0, 0, 0); self.body_box.setSpacing(10)
        self.scroll.setWidget(self.body); box.addWidget(self.scroll)
        badge.clicked.connect(self.open_at_badge)

    def open_at_badge(self):
        screen = QApplication.screenAt(self.badge.mapToGlobal(self.badge.rect().center())) or QApplication.primaryScreen()
        available = screen.availableGeometry()
        width = min(self.preferred_width, available.width() - 16)
        self.body.setFixedWidth(max(1, self.minimum_body_width, width - 38)); self.body.adjustSize()
        height = min(self.body.sizeHint().height() + 85, available.height() - 16)
        self.resize(width, max(1, height))
        anchor = self.badge.mapToGlobal(QPoint(0, self.badge.height()))
        x = max(available.left() + 8, min(anchor.x(), available.right() - width - 7))
        y = anchor.y() + 4
        if y + height > available.bottom() - 8:
            y = self.badge.mapToGlobal(QPoint(0, 0)).y() - height - 4
        y = max(available.top() + 8, min(y, available.bottom() - height - 7))
        self.move(x, y); self.show()


def make_badge(text, accessible_name):
    badge = QPushButton(text); badge.setObjectName('requestBadge')
    badge.setAccessibleName(accessible_name); badge.setToolTip(accessible_name)
    return badge


def add_compact_fields(box, keys, edits):
    grid = QGridLayout(); grid.setHorizontalSpacing(10); grid.setVerticalSpacing(8); box.addLayout(grid)
    for row, key in enumerate(keys):
        title, _ = FIELD_DEFINITIONS[key]
        caption = label(title, 'muted', True); caption.setMinimumWidth(0)
        caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        grid.addWidget(caption, row, 0)
        grid.addWidget(make_field(key, edits), row, 1)
    grid.setColumnStretch(0, 5); grid.setColumnStretch(1, 4)


class CompactCard(QFrame):
    """A compact labeled list with wrapping labels and editable values."""
    def __init__(self, title, keys, edits, badge=None):
        super().__init__(); self.setObjectName('requestCard')
        box = card_layout(self, 14, 9); add_heading(box, title, badge)
        add_compact_fields(box, keys, edits)


def grid_card(title, headers, rows, edits, badge=None, leading_keys=()):
    frame, box = make_card(title, badge)
    if leading_keys:
        add_compact_fields(box, leading_keys, edits)
        box.addWidget(label('ATA VALUE FOR ADDITIONAL QUANTITY', 'requestTableHeader', True))
    grid = QGridLayout(); grid.setHorizontalSpacing(4); grid.setVerticalSpacing(6); box.addLayout(grid)
    for col, heading in enumerate(headers):
        caption = label(heading, 'requestTableHeader', True); caption.setMinimumWidth(0)
        caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        grid.addWidget(caption, 0, col)
    for row, (name, keys) in enumerate(rows, 1):
        caption = label(name, 'muted', True); caption.setMinimumWidth(0)
        caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        grid.addWidget(caption, row, 0)
        for col, key in enumerate(keys, 1):
            if key: grid.addWidget(make_field(key, edits, f'{name} · {headers[col]}'), row, col)
    grid.setColumnStretch(0, 2)
    for col in range(1, len(headers)): grid.setColumnStretch(col, 1)
    return frame


class RequestLayout(QWidget):
    """Cards arranged in two or one responsive columns."""
    def __init__(self, edits):
        super().__init__(); self.edits = edits; self.columns = 0
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 4, 0); outer.setSpacing(12)
        self.columns_row = QHBoxLayout(); self.columns_row.setSpacing(12)
        self.column_widgets = []; self.column_layouts = []
        for _ in range(2):
            column = QWidget(); column.setMinimumWidth(0)
            column_layout = QVBoxLayout(column); column_layout.setContentsMargins(0, 0, 0, 0); column_layout.setSpacing(12)
            column_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            self.column_widgets.append(column); self.column_layouts.append(column_layout); self.columns_row.addWidget(column, 1)
        outer.addLayout(self.columns_row)
        plant_badge = make_badge('Plant', 'Open plant level parameters')
        self.plant_popover = RequestPopover(plant_badge, 'Plant level parameters', 700, 620)
        self.plant_code = label('', 'muted', True)
        self.plant_code.setTextFormat(Qt.TextFormat.PlainText)
        self.plant_code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.plant_popover.body_box.addWidget(self.plant_code)
        self.plant_table = QTableWidget(0, 6)
        self.plant_table.setAccessibleName('Plant level parameters')
        self.plant_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.plant_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.plant_table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.plant_table.verticalHeader().hide()
        self.plant_table.verticalHeader().setDefaultSectionSize(32)
        self.plant_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.plant_table.horizontalHeader().setStretchLastSection(True)
        self.plant_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.plant_table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.plant_popover.body_box.addWidget(self.plant_table)
        self.set_plant_rows(None)
        self.plant_status = label('', 'muted', True); self.plant_popover.body_box.addWidget(self.plant_status)
        self.plant_saved = label('', 'muted', True); self.plant_saved.setTextFormat(Qt.TextFormat.PlainText); self.plant_saved.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.plant_popover.body_box.addWidget(self.plant_saved)
        rules_badge = make_badge('UV rules', 'Open upward variation rules')
        self.rules_popover = RequestPopover(rules_badge, 'Upward variation (UV) rules')
        self.rules_popover.body_box.addWidget(label('Refer to the AA Matrix document on mynhg.nhg.com.sg.', 'muted', True))
        self.rules_popover.body_box.addWidget(label('UV ≤ 10%  ·  Approval amount is the upward variation amount(s).', 'muted', True))
        self.rules_popover.body_box.addWidget(label('UV > 10%  ·  Approval amount is the original approved purchase amount plus upward variation amount(s).', 'muted', True))
        ata_rows = [(title, [f'ata_{key}_qty', f'ata_{key}_value', f'ata_{key}_uv' if uv else None]) for key, title, uv in (
            ('original', 'Original contract', False), ('previous', 'Previous ext/ novation', True),
            ('new', 'New ext/ novation', True), ('total_ext', 'Total ext/ novation', True),
            ('total', 'Total (included original qty)', False))]
        remarks_keys = ('legal_status', 'latest_award', 'mpp_msp', 'buyer', 'jow', 'drug_master_remarks', 'general_remarks')
        remarks = FormSection('REMARKS & NOTES', tuple((key, *FIELD_DEFINITIONS[key]) for key in remarks_keys), edits, resizable=True)
        remarks.setObjectName('requestCard')
        self.cards = [
            CompactCard('VENDOR & CONTRACT', ('vendor', 'start_order', 'additional_qty', 'lots', 'uom'), edits, plant_badge),
            CompactCard('PRICING & PACK INFO', ('price', 'pack_size', 'bonus', 'packs', 'sa_value'), edits),
            remarks,
        ]
        for key in SOURCE_KEYS: edits[key].setPlaceholderText('-')
        self.uom_status = label('', 'muted', True)
        self.uom_status.setTextFormat(Qt.TextFormat.PlainText)
        self.cards[0].layout().addWidget(self.uom_status)
        ata = grid_card('ATA & APPROVALS', ('', 'Qty', 'Value ($)', '% of UV'), ata_rows, edits, rules_badge,
                        ('contract_number', 'original_qty', 'previous_qty'))
        ata.layout().addWidget(label('APPROVAL DETAILS', 'requestTableHeader'))
        add_compact_fields(ata.layout(), ('allowance', 'ata_amount', 'ata_letter', 'purchaser', 'pharmacist'), edits)
        self.cards.append(ata)
        outer.addWidget(remarks); outer.addStretch(); self.reflow(2)

    def set_plant_rows(self, values):
        table = self.plant_table
        codes = {code for rows in (values or {}).values() for code, _ in rows}
        multiple = len(codes) > 1
        self.plant_code.setText(f'Item code: {next(iter(codes))}' if len(codes) == 1 else '')
        self.plant_code.setVisible(len(codes) == 1)
        headers = ['Plant', 'ROP', 'Lot size', 'MRP type', 'GR', 'Plan delivery']
        if multiple: headers.append('Item code')
        table.clearSpans(); table.clear(); table.setColumnCount(len(headers)); table.setHorizontalHeaderLabels(headers)
        rows = []
        if values is not None:
            for plant in PLANTS:
                matches = values.get(plant, [])
                if not matches: rows.append((plant, None, None))
                else: rows.extend((plant, code, data) for code, data in matches)
        table.setRowCount(len(rows))
        for index, (plant, code, data) in enumerate(rows):
            table.setItem(index, 0, QTableWidgetItem(plant))
            if data is None:
                for column in range(1, len(headers)):
                    table.setItem(index, column, QTableWidgetItem('-'))
            else:
                for column, key in enumerate(FIELDS, 1):
                    table.setItem(index, column, QTableWidgetItem(plant_cell_text(data.get(key))))
                if multiple: table.setItem(index, 6, QTableWidgetItem(code))
        table.setFixedHeight(table.horizontalHeader().sizeHint().height() + 32 * max(3, min(len(rows), 8)) + 20)

    def reflow(self, columns):
        if columns == self.columns: return
        self.columns = columns
        groups = {2: ((0, 1), (3,)),
                  1: ((0, 1, 3),)}[columns]
        for i, column in enumerate(self.column_widgets): column.setVisible(i < columns)
        for col, indices in enumerate(groups):
            for index in indices: self.column_layouts[col].addWidget(self.cards[index])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        self.reflow(2 if width >= 700 else 1)


class SourceSignals(QObject):
    finished = Signal(int, object, object)


class SourceLoader(QRunnable):
    def __init__(self, token, path, code):
        super().__init__(); self.token = token; self.path = path; self.code = code; self.signals = SourceSignals()

    def run(self):
        try:
            values, issues = load_request_sources(self.path, self.code)
        except Exception as exc:
            values, issues = {}, [f'Could not load workbook values: {exc}']
        try:
            self.signals.finished.emit(self.token, values, issues)
        except RuntimeError:
            pass  # The form may have closed while the workbook was being read.


class PlantLoader(QRunnable):
    def __init__(self, token, code):
        super().__init__(); self.token = token; self.code = code; self.signals = SourceSignals()

    def run(self):
        try:
            values, issues = load_plant_parameters(self.code)
        except Exception as exc:
            values, issues = {}, [f'MRP workbook could not be read: {exc}']
        try:
            self.signals.finished.emit(self.token, values, issues)
        except RuntimeError:
            pass  # The form may have closed while the workbook was being read.


class RequestForm(QWidget):
    model_selected = Signal(str, str)
    def __init__(self, page, medication, comparison=False):
        super().__init__(); self.page = page; self.edits = {}; self.loading = False; self.dirty = False
        self.overrides = {}; self.saved_overrides = {}; self.plant_values = {}
        self.code = medication.code; self.source_token = 0; self.source_workers = {}; self.plant_workers = {}; self.source_values = {}; self.source_issues = []
        root = QVBoxLayout(self); root.setContentsMargins(0, 12, 0, 0); root.setSpacing(10)
        header = QHBoxLayout(); self.identity = label('', 'sectionTitle', True); header.addWidget(self.identity, 1)
        self.picker = QComboBox(); self.picker.setAccessibleName('Medication for request form')
        if comparison:
            for item in page.medications: self.picker.addItem(f'{item.name} · {item.code}', item.code)
            if self.picker.findData(medication.code) < 0: self.picker.addItem(f'{medication.name} · {medication.code}', medication.code)
            self.picker.setCurrentIndex(self.picker.findData(medication.code)); header.addWidget(self.picker)
        self.picker.setVisible(comparison); root.addLayout(header)
        model_row = QHBoxLayout(); model_row.addWidget(label('Forecast model', 'muted'))
        self.model_picker = QComboBox(); self.model_picker.setAccessibleName('Forecast model for request calculation')
        self.model_picker.currentIndexChanged.connect(self.select_model); model_row.addWidget(self.model_picker, 1); root.addLayout(model_row)
        self.calculation_detail = label('', 'muted', True); root.addWidget(self.calculation_detail)
        self.calculation_status = label('', 'muted', True); root.addWidget(self.calculation_status)
        reset_row = QHBoxLayout(); self.reset_buttons = {}
        for key, title in (('additional_qty', 'quantity'), ('lots', 'lots'), ('packs', 'packs'), ('sa_value', 'SA value')):
            button = QPushButton('Reset ' + title); button.setAccessibleName('Reset ' + title + ' to calculated')
            button.clicked.connect(lambda checked=False, k=key: self.reset_calculation(k)); reset_row.addWidget(button); self.reset_buttons[key] = button
        root.addLayout(reset_row)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = RequestLayout(self.edits); scroll.setWidget(self.content); root.addWidget(scroll, 1)
        actions = QHBoxLayout(); self.status = label('', 'muted', True); actions.addWidget(self.status, 1)
        self.edit_button = QPushButton('Edit'); self.edit_button.clicked.connect(lambda: self.set_editing(True)); actions.addWidget(self.edit_button)
        self.save_button = QPushButton('Save request form'); self.save_button.setObjectName('primaryButton'); self.save_button.clicked.connect(self.save); actions.addWidget(self.save_button); root.addLayout(actions)
        for key, edit in self.edits.items():
            edit.textChanged.connect(lambda *args, k=key: self.field_changed(k))
        self.picker.currentIndexChanged.connect(self.select_record); self.load(medication.code)

    def storage_key(self, code):
        # One document per source workbook and record, without treating arbitrary identifiers as QSettings paths.
        import hashlib
        identity = json.dumps([str(self.page.validated_path), code], ensure_ascii=False)
        return 'request_forms/' + hashlib.sha256(identity.encode('utf-8')).hexdigest()

    def values(self):
        return {key: edit.toPlainText() if isinstance(edit, QPlainTextEdit) else edit.text() for key, edit in self.edits.items() if key not in PLANT_KEYS}

    def field_changed(self, key):
        if self.loading: return
        if key in CALCULATED_KEYS: self.overrides[key] = self.edits[key].text()
        self.recalculate(); self.changed()

    def changed(self, *_):
        if not self.loading:
            self.dirty = any(value != self.saved_values.get(key) for key, value in self.values().items() if key not in CALCULATED_KEYS) or self.overrides != self.saved_overrides
            self.status.setText('Unsaved changes' if self.dirty else '')

    def set_editing(self, editing):
        self.editing = editing
        for key, edit in self.edits.items(): edit.setReadOnly(not editing or key in PLANT_KEYS)
        self.edit_button.setEnabled(not editing)
        self.save_button.setEnabled(editing)
        for key, button in self.reset_buttons.items(): button.setEnabled(editing and key in self.overrides)

    def load(self, code):
        self.source_token += 1; token = self.source_token
        self.code = code; medication = self.page.by_code.get(code)
        self.identity.setText(medication.name if medication else code)
        try:
            data = json.loads(self.page.settings.value(self.storage_key(code), '{}'))
            if not isinstance(data, dict): raise ValueError('Invalid request form')
        except (ValueError, TypeError):
            data = {}; self.status.setText('Saved form could not be read.')
        self.stored_values = data; self.source_values = {}; self.source_issues = []; self.plant_values = {}
        metadata = data.get('_calculation_overrides')
        self.overrides = {key: data[key] for key in CALCULATED_KEYS if isinstance(data.get(key), str) and ((key in metadata) if isinstance(metadata, list) else bool(data[key]))}
        self.saved_overrides = dict(self.overrides)
        self.loading = True
        for key, edit in self.edits.items():
            value = '' if key in PLANT_KEYS else data.get(key, ''); value = value if isinstance(value, str) else ''
            if key in PLANT_KEYS: edit.setPlaceholderText('-'); edit.setToolTip('')
            if isinstance(edit, QPlainTextEdit): edit.setPlainText(value)
            else: edit.setText(value)
        self.loading = False; self.populate_models(); self.recalculate(); self.saved_values = self.values(); self.dirty = False
        self.set_editing(False)
        self.content.plant_status.setText('Loading MRP workbook values…')
        self.content.uom_status.setText('Loading workbook UOM…')
        saved = [f'{plant} · {FIELD_DEFINITIONS[f"{plant.lower()}_{key}"][0]}: {data[f"{plant.lower()}_{key}"] or "(empty)"}'
                 for plant in PLANTS for key in FIELDS if f'{plant.lower()}_{key}' in data]
        self.content.plant_saved.setText('Previously saved values: ' + ' · '.join(saved) if saved else '')
        self.content.set_plant_rows(None)
        matches = [values[2] for values, serial in self.page.validated_rows if f'{serial}-{values[1]}' == code]
        final_code = matches[0] if len(matches) == 1 else ''
        self.final_codes = [part.strip() for part in final_code.split(';') if part.strip()]
        worker = SourceLoader(token, self.page.validated_path, final_code)
        self.source_workers[token] = worker
        worker.signals.finished.connect(self.sources_loaded)
        QThreadPool.globalInstance().start(worker)
        plant_worker = PlantLoader(token, final_code); self.plant_workers[token] = plant_worker
        plant_worker.signals.finished.connect(self.plants_loaded)
        QThreadPool.globalInstance().start(plant_worker)

    def plants_loaded(self, token, values, issues):
        self.plant_workers.pop(token, None)
        if token != self.source_token: return
        self.plant_values = values or {}; self.content.set_plant_rows(values)
        self.recalculate()
        if not self.dirty: self.saved_values = self.values()
        self.content.plant_status.setText('\n'.join(issues) if issues else 'Current values from MRP.xlsx.')

    def sources_loaded(self, token, values, issues):
        self.source_workers.pop(token, None)
        if token != self.source_token: return
        self.source_values = values; self.source_issues = issues
        uom = values.get('uom', '')
        relevant_issues = [issue for issue in issues if 'Final_Code' in issue or 'Preparation workbook' in issue
                           or 'Could not load workbook values' in issue]
        self.content.uom_status.setText('Workbook UOM: ' + (uom or '-') +
                                        (' · ' + ' '.join(relevant_issues) if relevant_issues else ''))
        self.loading = True
        for key, value in values.items():
            if key in self.stored_values or key not in self.edits: continue
            edit = self.edits[key]
            current = edit.toPlainText() if isinstance(edit, QPlainTextEdit) else edit.text()
            if current != self.saved_values.get(key, ''): continue
            if isinstance(edit, QPlainTextEdit): edit.setPlainText(value)
            else: edit.setText(value)
            self.saved_values[key] = value
        self.loading = False
        self.recalculate()
        self.changed()
        if self.dirty: self.status.setText('Unsaved changes')

    def populate_models(self):
        medication = self.page.by_code.get(self.code)
        selected = getattr(self.page, 'selections', {}).get(self.code, '')
        self.model_picker.blockSignals(True); self.model_picker.clear()
        self.model_picker.addItem('Default (lowest valid RMSE)', '')
        for model in getattr(medication, 'models', ()):
            self.model_picker.addItem(f"{MODEL_LABELS.get(model.name, model.name)} · RMSE {model.rmse if model.rmse is not None else 'unavailable'}", model.name)
        if selected and self.model_picker.findData(selected) < 0: self.model_picker.addItem(f'{selected} · unavailable', selected)
        self.model_picker.setCurrentIndex(max(0, self.model_picker.findData(selected))); self.model_picker.blockSignals(False)

    def select_model(self, *_):
        if self.loading or not hasattr(self, 'stored_values'): return
        selected = self.model_picker.currentData() or ''
        if hasattr(self.page, 'set_model'):
            self.page.set_model(self.code, selected)
            self.populate_models()
            selected = self.model_picker.currentData() or ''
        self.model_selected.emit(self.code, selected)
        self.recalculate(); self.changed()

    def reset_calculation(self, key):
        self.overrides.pop(key, None); self.recalculate(); self.changed()

    def recalculate(self):
        if self.loading or not hasattr(self, 'stored_values'): return
        medication = self.page.by_code.get(self.code)
        model = choose_model(medication, self.model_picker.currentData() or '')
        start = self.stored_values.get('out_stock', ''); end = self.stored_values.get('projection_until', '')
        rows = self.plant_values.get('TPHD', []) if len(getattr(self, 'final_codes', [])) <= 1 else []
        results, reasons = calculate(model, start, end, self.edits['pack_size'].text(), self.edits['price'].text(), [row[1] for row in rows], self.overrides, len(getattr(self, 'final_codes', [])) > 1)
        model_text = f"{MODEL_LABELS.get(model.name, model.name)} · RMSE {model.rmse}" if model else 'Model unavailable'
        self.calculation_detail.setText(f'{model_text} · Period: {start or "?"} to {end or "?"} (inclusive months). Forecast and pack size must use the same units; quantity rounds up to whole packs.')
        self.calculation_status.setText(' · '.join(f'{title}: {"Override" if key in self.overrides else "Calculated" if results[key] is not None else "Unavailable"} ({reasons[key]})' for key, title in (('additional_qty', 'Quantity'), ('lots', 'Lots'), ('packs', 'Packs'), ('sa_value', 'SA value'))))
        self.loading = True
        for key in CALCULATED_KEYS:
            edit = self.edits[key]; value = results[key]
            if key not in self.overrides:
                edit.setText(format(value, 'f') if value is not None else '')
                edit.setPlaceholderText('Unavailable' if value is None else '')
            edit.setToolTip(('Override · ' if key in self.overrides else 'Calculated · ') + reasons[key])
            self.reset_buttons[key].setEnabled(getattr(self, 'editing', False) and key in self.overrides)
        self.loading = False

    def save(self):
        current = self.values()
        data = dict(self.stored_values)
        data['_calculation_overrides'] = list(self.overrides)
        for key in CALCULATED_KEYS:
            if key not in self.overrides: data.pop(key, None)
        for key, value in current.items():
            if key in CALCULATED_KEYS and key not in self.overrides: continue
            if key not in SOURCE_KEYS or key in data or value != self.saved_values.get(key, ''):
                data[key] = value
        self.page.settings.setValue(self.storage_key(self.code), json.dumps(data, ensure_ascii=False))
        self.page.settings.sync()
        if self.page.settings.status() != QSettings.Status.NoError:
            self.status.setText('Could not save the request form.'); return False
        self.stored_values = data; self.saved_values = current; self.saved_overrides = dict(self.overrides); self.dirty = False; self.status.setText('Request form saved.')
        self.set_editing(False)
        return True

    def confirm_leave(self):
        if not self.dirty: return True
        result = QMessageBox.question(self, 'Unsaved request form', 'Save changes to this request form?',
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save)
        if result == QMessageBox.StandardButton.Save: return self.save()
        return result == QMessageBox.StandardButton.Discard

    def select_record(self):
        code = self.picker.currentData()
        if code is None or code == self.code: return
        if not self.confirm_leave():
            self.picker.blockSignals(True); self.picker.setCurrentIndex(self.picker.findData(self.code)); self.picker.blockSignals(False); return
        self.status.setText(''); self.load(code)
