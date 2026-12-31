"""Manual request form fields from the projection workbook (rows 9–28)."""
import json
import hashlib
import os
import re
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP

from PySide6.QtCore import QObject, QPoint, QRect, QRunnable, QSettings, QStandardPaths, QThreadPool, Qt, Signal
from PySide6.QtGui import QPainter, QPalette, QPen, QTextDocument
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QMessageBox, QFileDialog, QPlainTextEdit, QPushButton, QScrollArea,
                               QTableWidget, QTableWidgetItem, QTabBar, QVBoxLayout, QWidget, QSizePolicy, QLabel)

from ..widgets.common import card_layout, label, GroupedNumberEdit, ungroup_number
from ..renewal_sources import SOURCE_KEYS, load_request_sources
from ..renewal_consumption import STOCK_KEYS, stock_projection_values, project_stockout
from ..plant_parameters import FIELDS, PLANTS, PLANT_KEYS, load_plant_parameters
from ..projection_dates import display_projection_date, effective_projection, order_period
from ..request_calculations import calculate, calculate_ata, calculate_ata_letter, choose_model, sourcing_reminder
from ..forecast_models import MODEL_LABELS

CALCULATED_KEYS = ('additional_qty', 'lots', 'packs', 'sa_value')
OVERRIDEABLE_KEYS = ('additional_qty', 'lots')
READ_ONLY_CALCULATED_KEYS = frozenset(('packs', 'sa_value', 'start_order'))
GROUPED_NUMBER_KEYS = frozenset(('additional_qty', 'lots', 'price', 'pack_size', 'packs',
                                 'original_qty', 'previous_qty', 'allowance',
                                 'ata_original_qty', 'ata_previous_qty', 'ata_new_qty', 'ata_total_ext_qty', 'ata_total_qty'))
ATA_CALCULATED_KEYS = frozenset(
    f'ata_{row}_{suffix}' for row, suffixes in (
        ('original', ('qty', 'value')), ('previous', ('qty', 'value', 'uv')),
        ('new', ('qty', 'value', 'uv')), ('total_ext', ('qty', 'value', 'uv')),
        ('total', ('qty', 'value'))) for suffix in suffixes
) | {'allowance'}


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
        (('allowance', '25% Extension allowance · Qty', False),
         ('ata_letter', 'ATA amount and letter on Ariba', True))),
    ('Remarks & approvals', (('general_remarks', 'Remarks', True),
        ('buyer', "Buyer's Note", True), ('drug_master_remarks', 'Drug Master / iPharm remarks', True), ('purchaser', 'Projection and MRP changes by purchaser', True),
        ('pharmacist', 'Approval for projection & MRP changes by pharmacist', True),
        ('manager', 'Approval for EXT/Novation/ITQ/RFP with value >$20,000 by Procurement Manager', True))),
)


class FieldResizeHandle(QWidget):
    """Resize one text field without changing its contents or edit state."""
    MINIMUM_HEIGHT = 36

    def __init__(self, field, title):
        super().__init__(field); self.field = field; self.drag_origin = None
        self.setObjectName('requestResizeHandle'); self.setFixedSize(20, 20)
        self.setCursor(Qt.CursorShape.SizeVerCursor); self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f'Resize {title}')
        self.setToolTip('Drag vertically to resize; use Up and Down arrow keys when focused.')

    def paintEvent(self, event):
        painter = QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.palette().color(QPalette.ColorRole.Highlight if self.hasFocus() else QPalette.ColorRole.Mid)
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self.hasFocus(): painter.drawRoundedRect(self.rect().adjusted(1, 1, -2, -2), 3, 3)
        for length in (4, 8, 12): painter.drawLine(16 - length, 16, 16, 16 - length)

    def resize_field(self, height):
        minimum = self.field.content_height() if hasattr(self.field, 'content_height') else self.MINIMUM_HEIGHT
        self.field.setFixedHeight(max(self.MINIMUM_HEIGHT, minimum, height))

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


class PreviewTextEdit(QPlainTextEdit):
    def __init__(self, title):
        super().__init__()
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setViewportMargins(0, 0, 18, 0)
        self.handle = FieldResizeHandle(self, title)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.handle.move(self.width() - self.handle.width() - 2, self.height() - self.handle.height() - 2)
        self.handle.raise_()


class PriceEdit(GroupedNumberEdit):
    """A numeric editor with a persistent, non-editable currency prefix."""
    def __init__(self):
        super().__init__()
        self.currency_prefix = QLabel('$', self)
        self.currency_prefix.setObjectName('requestCurrencyPrefix')
        self.currency_prefix.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.currency_prefix.adjustSize()
        self.setTextMargins(self.currency_prefix.sizeHint().width() + 6, 0, 0, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.currency_prefix.adjustSize()
        self.currency_prefix.move(9, (self.height() - self.currency_prefix.height()) // 2)


class ReminderField(QLabel):
    """Selectable, wrapping reminder with a user-adjustable height."""
    def __init__(self):
        super().__init__('Unavailable')
        self.setObjectName('requestReminder'); self.setAccessibleName('Reminder')
        self.setWordWrap(True); self.setMinimumWidth(0); self.setFixedHeight(36)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.handle = FieldResizeHandle(self, 'Reminder')

    def content_height(self):
        margins = self.contentsMargins()
        width = max(1, self.width() - margins.left() - margins.right())
        metrics = self.fontMetrics()
        text_height = metrics.boundingRect(QRect(0, 0, width, 100000), Qt.TextFlag.TextWordWrap, self.text()).height()
        return max(36, text_height + margins.top() + margins.bottom() + metrics.lineSpacing())

    def fit_content(self):
        if self.width() > 50 and self.content_height() > self.height():
            self.setFixedHeight(self.content_height())

    def setText(self, text):
        super().setText(text)
        self.fit_content()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.handle.move(self.width() - self.handle.width() - 2, self.height() - self.handle.height() - 2)
        self.handle.raise_(); self.fit_content()


class AtaLetterEdit(PreviewTextEdit):
    """Read-only result that grows to show wrapped content and can be expanded."""
    def __init__(self, title):
        super().__init__(title)
        self.setFixedHeight(120)
        self.textChanged.connect(self.fit_content)

    def content_height(self):
        doc = QTextDocument()
        doc.setDefaultFont(self.font())
        doc.setPlainText(self.toPlainText() or self.placeholderText())
        doc.setTextWidth(max(1, self.viewport().width() - 8))
        return max(120, int(doc.size().height() + 25))

    def fit_content(self):
        height = self.content_height()
        if height > self.height(): self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_content()


class FormSection(QFrame):
    def __init__(self, title, fields, edits, resizable=False):
        super().__init__(); self.setObjectName('card')
        box = card_layout(self, 16, 10); box.addWidget(label(title, 'sectionTitle'))
        self.grid = QGridLayout(); self.grid.setHorizontalSpacing(16); self.grid.setVerticalSpacing(12); box.addLayout(self.grid)
        self.items = []; self.resizable = resizable; self.handles = {}
        for key, title, multiline in fields:
            widget = QWidget(); layout = QVBoxLayout(widget); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(5)
            caption = label(title + (' · source / editable' if resizable and key in SOURCE_KEYS else ''), 'muted', True); layout.addWidget(caption)
            edit = PreviewTextEdit(title) if resizable else (QPlainTextEdit() if multiline else QLineEdit())
            edit.setObjectName('requestField'); edit.setAccessibleName(title); edit.setMinimumWidth(0)
            if resizable or multiline: edit.setFixedHeight(64 if key == 'general_remarks' else (36 if resizable else 72))
            else: edit.setMinimumHeight(34)
            layout.addWidget(edit)
            if resizable: self.handles[key] = edit.handle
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


# Each field has a single owner.
FIELD_DEFINITIONS = {key: (title, multiline) for _, fields in SECTIONS for key, title, multiline in fields}


def make_field(key, edits, caption=None):
    title, multiline = FIELD_DEFINITIONS[key]
    edit = AtaLetterEdit(title) if key == 'ata_letter' else (QPlainTextEdit() if multiline else (PriceEdit() if key == 'price' else GroupedNumberEdit() if key in GROUPED_NUMBER_KEYS else QLineEdit()))
    edit.setObjectName('requestField'); edit.setAccessibleName(caption or title); edit.setMinimumWidth(0)
    edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    if multiline:
        if key != 'ata_letter': edit.setFixedHeight(64)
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
        self.preferred_width = preferred_width; self.minimum_body_width = minimum_body_width; self.compact_body = False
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
        self.body.setFixedWidth(max(1, self.minimum_body_width, width - (52 if self.compact_body else 38))); self.body.adjustSize()
        if self.compact_body:
            body_height = self.body_box.heightForWidth(self.body.width())
            margins = self.layout().contentsMargins()
            height = max(0, body_height) + self.layout().itemAt(0).sizeHint().height() + self.layout().spacing() + margins.top() + margins.bottom() + 8
        else:
            height = self.body.sizeHint().height() + 85
        height = min(height, available.height() - 16)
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
        if key in CALCULATED_KEYS:
            title += ' · calculated' + (' / override' if key in OVERRIDEABLE_KEYS else '')
        caption = label(title, 'muted', True); caption.setMinimumWidth(0)
        caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        grid.addWidget(caption, row, 0)
        grid.addWidget(make_field(key, edits), row, 1)
    grid.setColumnStretch(0, 5); grid.setColumnStretch(1, 4)
    return grid


class CompactCard(QFrame):
    """A compact labeled list with wrapping labels and editable values."""
    def __init__(self, title, keys, edits, badge=None):
        super().__init__(); self.setObjectName('requestCard')
        box = card_layout(self, 14, 9); add_heading(box, title, badge)
        self.grid = add_compact_fields(box, keys, edits)


def grid_card(title, headers, rows, edits, badge=None, leading_keys=()):
    frame, box = make_card(title, badge)
    if leading_keys:
        add_compact_fields(box, leading_keys, edits)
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
        self.rules_popover.compact_body = True
        self.rules_popover.body_box.setSpacing(4)
        self.rules_popover.body_box.setAlignment(Qt.AlignmentFlag.AlignTop)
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
        self.start_order_caption = self.cards[0].grid.itemAtPosition(1, 0).widget()
        self.start_order_status = label('', 'muted', True)
        self.start_order_status.setTextFormat(Qt.TextFormat.PlainText)
        self.cards[0].layout().addWidget(self.start_order_status)
        self.start_order_previous = label('', 'muted', True)
        self.start_order_previous.setTextFormat(Qt.TextFormat.PlainText)
        self.start_order_previous.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.cards[0].layout().addWidget(self.start_order_previous)
        add_compact_fields(self.cards[0].layout(), ('projection_until',), edits)
        self.projection_status = label('', 'muted', True); self.cards[0].layout().addWidget(self.projection_status)
        pricing_grid = self.cards[1].grid
        self.reminder_caption = label('Reminder', 'muted', True)
        self.reminder = ReminderField()
        pricing_grid.addWidget(self.reminder_caption, 5, 0, Qt.AlignmentFlag.AlignTop)
        pricing_grid.addWidget(self.reminder, 5, 1, Qt.AlignmentFlag.AlignTop)
        for key in SOURCE_KEYS: edits[key].setPlaceholderText('-')
        self.uom_status = label('', 'muted', True)
        self.uom_status.setTextFormat(Qt.TextFormat.PlainText)
        ata = grid_card('ATA VALUE FOR ADDITIONAL QUANTITY', ('', 'Qty', 'Value ($)', '% of UV'), ata_rows, edits, rules_badge,
                        ('contract_number', 'original_qty', 'previous_qty'))
        add_compact_fields(ata.layout(), ('allowance', 'ata_letter'), edits)
        self.cards.append(ata)
        self.cards.append(CompactCard('APPROVAL', ('purchaser', 'pharmacist'), edits))
        outer.addWidget(remarks); outer.addWidget(self.cards[4]); outer.addStretch(); self.mode = 'extension'; self.reflow(2)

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
        focus = QApplication.focusWidget()
        for layout in self.column_layouts:
            for index in (0, 1, 3): layout.removeWidget(self.cards[index])
        self.columns = columns
        groups = ({2: ((0,), (1,)), 1: ((0, 1),)} if self.mode == 'renewal' else
                  {2: ((0, 1), (3,)), 1: ((0, 1, 3),)})[columns]
        for i, column in enumerate(self.column_widgets): column.setVisible(i < columns)
        for col, indices in enumerate(groups):
            for index in indices: self.column_layouts[col].addWidget(self.cards[index])
        self.cards[3].setVisible(self.mode == 'extension')
        if focus and self.isAncestorOf(focus) and focus.isVisible(): focus.setFocus()

    def set_mode(self, mode):
        if mode == self.mode: return
        self.mode = mode; columns = self.columns; self.columns = 0; self.reflow(columns)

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


class ContractActionSwitch(QTabBar):
    """Two visible choices backed by the form's existing saved action."""
    def __init__(self):
        super().__init__()
        self.setObjectName('contractActionSwitch'); self.setAccessibleName('Contract action')
        self.setDrawBase(False); self.setExpanding(False)
        for text, value in (('Renewal', 'renewal'), ('Extension', 'extension')):
            index = self.addTab(text); self.setTabData(index, value)

    def currentData(self):
        return self.tabData(self.currentIndex())

    def findData(self, value):
        return next((index for index in range(self.count()) if self.tabData(index) == value), -1)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Home, Qt.Key.Key_End):
            self.setCurrentIndex(0 if event.key() == Qt.Key.Key_Home else self.count() - 1)
            event.accept()
        else: super().keyPressEvent(event)


class RequestForm(QWidget):
    model_selected = Signal(str, str)
    sources_updated = Signal()
    document_completed = Signal(str, str)
    def __init__(self, page, medication, comparison=False):
        super().__init__(); self.page = page; self.edits = {}; self.loading = False; self.dirty = False
        self.overrides = {}; self.saved_overrides = {}; self.plant_values = {}
        self.document_path = None; self.document_digest = None; self.document_history = []; self.document_extra = {}
        self.code = medication.code; self.source_token = 0; self.source_workers = {}; self.plant_workers = {}; self.source_values = {}; self.source_issues = []
        root = QVBoxLayout(self); root.setContentsMargins(0, 12, 0, 0); root.setSpacing(10)
        header = QHBoxLayout(); self.identity = label('', 'sectionTitle', True); header.addWidget(self.identity, 1)
        self.picker = QComboBox(); self.picker.setAccessibleName('Medication for request form')
        if comparison:
            for item in page.medications: self.picker.addItem(f'{item.name} · {item.code}', item.code)
            if self.picker.findData(medication.code) < 0: self.picker.addItem(f'{medication.name} · {medication.code}', medication.code)
            self.picker.setCurrentIndex(self.picker.findData(medication.code)); header.addWidget(self.picker)
        self.picker.setVisible(comparison); root.addLayout(header)
        action_row = QHBoxLayout(); action_row.addWidget(label('Contract action', 'muted'))
        self.action_picker = ContractActionSwitch()
        action_row.addWidget(self.action_picker)
        action_row.addWidget(label('ATA values are retained and saved in both modes.', 'muted', True), 1)
        root.addLayout(action_row)
        model_row = QHBoxLayout(); model_row.addWidget(label('Forecast model', 'muted'))
        self.model_picker = QComboBox(); self.model_picker.setAccessibleName('Forecast model for request calculation')
        self.model_picker.currentIndexChanged.connect(self.select_model); model_row.addWidget(self.model_picker, 1); root.addLayout(model_row)
        self.calculation_detail = label('', 'muted', True)
        self.calculation_status = label('', 'muted', True)
        self.calculation_error = label('', 'requestReminder', True)
        self.calculation_error.setProperty('reminderColour', 'red')
        self.calculation_error.setVisible(False)
        root.addWidget(self.calculation_error)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = RequestLayout(self.edits)
        scroll.setWidget(self.content); root.addWidget(scroll, 1)
        self.action_picker.currentChanged.connect(self.action_changed)
        actions = QHBoxLayout(); self.status = label('', 'muted', True); actions.addWidget(self.status, 1)
        self.edit_button = QPushButton('Edit'); self.edit_button.setObjectName('stockEdit'); self.edit_button.clicked.connect(lambda: self.set_editing(True)); actions.addWidget(self.edit_button)
        self.cancel_button = QPushButton('Cancel'); self.cancel_button.setObjectName('comparisonClose'); self.cancel_button.setAccessibleName('Cancel request form edits')
        self.cancel_button.clicked.connect(self.cancel_editing); actions.addWidget(self.cancel_button)
        self.reset_button = QPushButton('Reset'); self.reset_button.setAccessibleName('Reset request form fields and calculations')
        self.reset_button.setToolTip('Clear unmapped fields and restore calculated values. Mapped fields are retained.')
        self.reset_button.clicked.connect(self.reset_form); actions.addWidget(self.reset_button)
        self.filename = label('New request · choose a file when saving', 'muted', True); root.addWidget(self.filename)
        self.save_button = QPushButton('Save'); self.save_button.setObjectName('primaryButton'); self.save_button.clicked.connect(self.save); actions.addWidget(self.save_button)
        root.addLayout(actions)
        for key, edit in self.edits.items():
            edit.textChanged.connect(lambda *args, k=key: self.field_changed(k))
        self.picker.currentIndexChanged.connect(self.select_record); self.load(medication.code)

    def storage_key(self, code):
        # One document per source workbook and record, without treating arbitrary identifiers as QSettings paths.
        import hashlib
        identity = json.dumps([str(self.page.validated_path), code], ensure_ascii=False)
        return 'request_forms/' + hashlib.sha256(identity.encode('utf-8')).hexdigest()

    def values(self):
        return {key: edit.toPlainText() if isinstance(edit, QPlainTextEdit) else ungroup_number(edit.text()) if key in GROUPED_NUMBER_KEYS else edit.text() for key, edit in self.edits.items() if key not in PLANT_KEYS}

    def field_changed(self, key):
        if self.loading: return
        if getattr(self, 'editing', False): self.edit_touched.add(key)
        if key == 'projection_until':
            self.projection_override = self.edits[key].text()
            self.projection_draft_empty = not self.projection_override
        if key in OVERRIDEABLE_KEYS: self.overrides[key] = ungroup_number(self.edits[key].text())
        if key in SOURCE_KEYS:
            edit = self.edits[key]
            current = edit.toPlainText() if isinstance(edit, QPlainTextEdit) else edit.text()
            self.source_touched.add(key)
            if key in self.source_values and current == self.source_values[key]: self.source_overrides.discard(key)
            else: self.source_overrides.add(key)
        self.recalculate(); self.update_field_origins(); self.changed()

    def changed(self, *_):
        if not self.loading:
            self.dirty = any(value != self.saved_values.get(key) for key, value in self.values().items() if key not in CALCULATED_KEYS and key not in ATA_CALCULATED_KEYS and key not in ('ata_letter', 'projection_until', 'start_order')) or self.projection_override != self.saved_projection_override or self.projection_draft_empty or self.overrides != self.saved_overrides or self.source_overrides != self.saved_source_overrides or self.action_picker.currentData() != self.saved_action or (self.model_picker.currentData() or '') != self.saved_model or any(self.stored_values.get(key) != self.saved_stored_values.get(key) for key in self.stored_values if key not in self.edits and not key.startswith('_'))
            self.status.setText('Unsaved changes' if self.dirty else '')

    def set_editing(self, editing):
        if editing and not getattr(self, 'editing', False):
            self.edit_snapshot = {'values': self.values(), 'overrides': dict(self.overrides),
                                  'source_overrides': set(self.source_overrides), 'source_touched': set(self.source_touched),
                                  'source_keys': set(self.source_values), 'pending': set(self.legacy_source_pending),
                                  'model': self.model_picker.currentData() or '', 'projection_override': self.projection_override}
            self.edit_touched = set()
        self.editing = editing
        if not editing: self.edit_snapshot = None
        for key, edit in self.edits.items(): edit.setReadOnly(not editing or key in PLANT_KEYS or key in READ_ONLY_CALCULATED_KEYS or key in ATA_CALCULATED_KEYS or key in ('ata_letter', 'projection_until'))
        self.action_picker.setEnabled(True)
        self.edit_button.setVisible(not editing)
        self.cancel_button.setVisible(editing)
        self.reset_button.setVisible(editing)
        self.save_button.setVisible(editing)
        self.reset_button.setEnabled(editing)

    def cancel_editing(self):
        snapshot = getattr(self, 'edit_snapshot', None)
        if not self.editing or snapshot is None: return
        self.loading = True
        for key in self.edit_touched:
            if key not in snapshot['values']: continue
            value = snapshot['values'][key]
            if (key in SOURCE_KEYS and key not in snapshot['source_overrides'] and key not in snapshot['source_keys']
                    and key not in self.stored_values and key in self.source_values):
                value = self.source_values[key]
                self.saved_values[key] = value
            edit = self.edits[key]
            if isinstance(edit, QPlainTextEdit): edit.setPlainText(value)
            else: edit.setText(value)
            if key in SOURCE_KEYS:
                if key in snapshot['pending'] and key not in self.legacy_source_pending and value == self.saved_values.get(key):
                    overridden = key in self.saved_source_overrides
                else:
                    overridden = key in snapshot['source_overrides']
                if overridden: self.source_overrides.add(key)
                else: self.source_overrides.discard(key)
                if key in snapshot['source_touched']: self.source_touched.add(key)
                else: self.source_touched.discard(key)
        self.overrides = dict(snapshot['overrides'])
        self.projection_override = snapshot['projection_override']
        self.projection_draft_empty = False
        previous_model = snapshot['model']
        model_changed = (self.model_picker.currentData() or '') != previous_model
        if model_changed:
            self.model_picker.blockSignals(True)
            self.model_picker.setCurrentIndex(max(0, self.model_picker.findData(previous_model)))
            self.model_picker.blockSignals(False)
        self.loading = False
        if model_changed: self.select_model()
        else: self.recalculate()
        self.set_editing(False); self.update_field_origins(); self.changed(); self.edit_button.setFocus()

    def load(self, code, document=None, path=None, digest=None):
        self.source_token += 1; token = self.source_token
        self.code = code; medication = self.page.by_code.get(code)
        self.identity.setText(medication.name if medication else code)
        self.document_path = path; self.document_digest = digest
        self.document_history = list(document.get('_change_log', [])) if document else []
        self.document_extra = dict(document or {})
        self.filename.setText(str(path) if path else 'New request · choose a file when saving')
        try:
            data = dict(document) if document is not None else json.loads(self.page.settings.value(self.storage_key(code), '{}'))
            if not isinstance(data, dict): raise ValueError('Invalid request form')
        except (ValueError, TypeError):
            data = {}; self.status.setText('Saved form could not be read.')
        # Retain manual text from older documents while showing the calculated result.
        if data.get('ata_letter') and data.get('_ata_letter_override', True):
            data.setdefault('_ata_letter_previous_text', data['ata_letter'])
        if data.get('start_order') and not data.get('_start_order_calculated', False):
            data.setdefault('_start_order_previous_text', data['start_order'])
        self.saved_start_order = data.get('start_order', '')
        previous = data.get('_start_order_previous_text', '')
        self.content.start_order_previous.setText(f'Previous manual value: {previous}' if isinstance(previous, str) and previous else '')
        self.stored_values = data
        self.projection_draft_empty = False
        self.projection_override = data.get('projection_until', '') if isinstance(data.get('projection_until', ''), str) else ''
        self.saved_action = data.get('_contract_action') if data.get('_contract_action') in ('renewal', 'extension') else ('extension' if data else 'renewal')
        self.action_picker.blockSignals(True); self.action_picker.setCurrentIndex(self.action_picker.findData(self.saved_action)); self.action_picker.blockSignals(False)
        self.content.set_mode(self.saved_action)
        self.source_values = {}; self.source_issues = []; self.plant_values = {}
        source_metadata = data.get('_source_overrides')
        self.source_overrides = set(source_metadata) if isinstance(source_metadata, list) and all(isinstance(key, str) for key in source_metadata) else set()
        self.saved_source_overrides = set(self.source_overrides)
        pending_metadata = data.get('_source_origin_pending', [])
        self.legacy_source_pending = (SOURCE_KEYS & data.keys() & self.edits.keys()) if source_metadata is None else (set(pending_metadata) if isinstance(pending_metadata, list) and all(isinstance(key, str) for key in pending_metadata) else set())
        self.source_touched = set()
        metadata = data.get('_calculation_overrides')
        self.overrides = {key: ungroup_number(data[key]) for key in OVERRIDEABLE_KEYS if isinstance(data.get(key), str) and ((key in metadata) if isinstance(metadata, list) else bool(data[key]))}
        self.saved_overrides = dict(self.overrides)
        self.saved_projection_override = self.projection_override
        self.loading = True
        for key, edit in self.edits.items():
            value = '' if key in PLANT_KEYS else data.get(key, ''); value = value if isinstance(value, str) else ''
            if key in PLANT_KEYS: edit.setPlaceholderText('-'); edit.setToolTip('')
            if isinstance(edit, QPlainTextEdit): edit.setPlainText(value)
            else: edit.setText(value)
        self.loading = False; self.populate_models()
        selected_model = data.get('_forecast_model', self.model_picker.currentData() or '')
        if isinstance(selected_model, str):
            self.model_picker.blockSignals(True)
            if selected_model and self.model_picker.findData(selected_model) < 0: self.model_picker.addItem(f'{selected_model} · unavailable', selected_model)
            self.model_picker.setCurrentIndex(max(0, self.model_picker.findData(selected_model))); self.model_picker.blockSignals(False)
        self.saved_model = self.model_picker.currentData() or ''
        self.saved_stored_values = dict(data)
        self.recalculate(); self.saved_values = self.values(); self.dirty = False
        self.set_editing(False); self.update_field_origins()
        self.content.plant_status.setText('Loading MRP workbook values…')
        self.content.uom_status.setText('Loading workbook UOM…')
        saved = [f'{plant} · {FIELD_DEFINITIONS[f"{plant.lower()}_{key}"][0]}: {data[f"{plant.lower()}_{key}"] or "(empty)"}'
                 for plant in PLANTS for key in FIELDS if f'{plant.lower()}_{key}' in data]
        self.content.plant_saved.setText('Previously saved values: ' + ' · '.join(saved) if saved else '')
        self.content.set_plant_rows(None)
        matches = [values[2] for values, serial in self.page.validated_rows if f'{serial}-{values[1]}' == code]
        source_codes = list(dict.fromkeys(part.strip() for match in matches for part in str(match).split(';') if part.strip()))
        self.final_codes = list(data.get('final_code', source_codes)) if isinstance(data.get('final_code', source_codes), list) else [part.strip() for part in str(data['final_code']).split(';') if part.strip()]
        final_code = ';'.join(self.final_codes)
        self.recalculate(); self.saved_values = self.values()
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
        resolved_legacy = set()
        for key in self.legacy_source_pending & values.keys():
            if issues and not values[key] and self.saved_values.get(key, ''):
                continue
            resolved_legacy.add(key)
            saved_override = self.saved_values.get(key, '') != values[key]
            if saved_override: self.saved_source_overrides.add(key)
            else: self.saved_source_overrides.discard(key)
            if key not in self.source_touched:
                if saved_override: self.source_overrides.add(key)
                else: self.source_overrides.discard(key)
        self.legacy_source_pending.difference_update(resolved_legacy)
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
        self.update_field_origins(); self.changed()
        if self.dirty: self.status.setText('Unsaved changes')
        self.sources_updated.emit()

    def action_changed(self):
        self.content.set_mode(self.action_picker.currentData())
        self.recalculate()
        self.changed()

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

    def reset_projection(self):
        if not self.editing: return
        self.edit_touched.add('projection_until')
        self.projection_override = ''
        self.projection_draft_empty = False
        self.recalculate(); self.changed()

    def reset_calculation(self, key):
        if getattr(self, 'editing', False) and key in self.overrides: self.edit_touched.add(key)
        self.overrides.pop(key, None); self.recalculate(); self.update_field_origins(); self.changed()

    def reset_calculations(self):
        if getattr(self, 'editing', False): self.edit_touched.update(self.overrides)
        self.overrides.clear(); self.recalculate(); self.update_field_origins(); self.changed()

    def reset_form(self):
        if not self.editing: return
        self.edit_touched.update(self.overrides)
        self.overrides.clear(); self.loading = True
        for key, edit in self.edits.items():
            if key in SOURCE_KEYS or key in PLANT_KEYS or key in CALCULATED_KEYS or key in ATA_CALCULATED_KEYS or key in ('ata_letter', 'projection_until', 'start_order'): continue
            value = edit.toPlainText() if isinstance(edit, QPlainTextEdit) else edit.text()
            if not value: continue
            self.edit_touched.add(key)
            if isinstance(edit, QPlainTextEdit): edit.setPlainText('')
            else: edit.setText('')
        self.loading = False; self.recalculate(); self.update_field_origins(); self.changed()

    def update_field_origins(self):
        for key, edit in self.edits.items():
            automatic = key in ATA_CALCULATED_KEYS or key in ('ata_letter', 'start_order') or (key in CALCULATED_KEYS and key not in self.overrides) or (key in SOURCE_KEYS and key not in self.source_overrides)
            if edit.property('autoPopulated') != automatic:
                edit.setProperty('autoPopulated', automatic)
                edit.style().unpolish(edit); edit.style().polish(edit); edit.update()
            description = 'Mapped or calculated value.' if automatic else ''
            if key in READ_ONLY_CALCULATED_KEYS or key in ATA_CALCULATED_KEYS or key == 'ata_letter': description += ' Calculated automatically and read-only.'
            if key in CALCULATED_KEYS: description += ' ' + edit.toolTip()
            if key == 'start_order': description += ' ' + edit.toolTip()
            edit.setAccessibleDescription(description.strip())

    def recalculate(self):
        if self.loading or not hasattr(self, 'stored_values'): return
        try:
            self._recalculate()
        except DecimalException:
            # A failed formatting or calculation must not leave the form in its
            # loading state: the next edit needs to trigger a fresh calculation.
            self.loading = True
            try:
                for key in CALCULATED_KEYS:
                    if key not in self.overrides:
                        self.edits[key].clear()
                        self.edits[key].setPlaceholderText('Unavailable')
                for key in ATA_CALCULATED_KEYS:
                    self.edits[key].setText('Unavailable')
                self.edits['ata_letter'].clear()
                self.edits['ata_letter'].setPlaceholderText('Unavailable')
                self.content.reminder.setText('Unavailable')
                self.calculation_status.setText('Calculation unavailable: numeric value is out of range.')
                self.calculation_error.setText('Check the price, pack size and quantities for unusually large or very small numbers.')
                self.calculation_error.setVisible(True)
            finally:
                self.loading = False
            return
        self.calculation_error.setVisible(False)
        self.calculation_error.clear()

    def _recalculate(self):
        medication = self.page.by_code.get(self.code)
        model = choose_model(medication, self.model_picker.currentData() or '')
        matches = [values[2] for values, serial in self.page.validated_rows if f'{serial}-{values[1]}' == self.code]
        stock = stock_projection_values(self.stored_values, getattr(self.page, 'past_12_months_report', None),
                                        getattr(self.page, 'past_12_months_path', ''), matches[0] if len(matches) == 1 else '')
        projection_model = getattr(self.page, 'selected_model', lambda med: choose_model(med, self.model_picker.currentData() or ''))(medication) if medication else None
        projected, projection_issue = project_stockout(projection_model, stock['start_date'], stock['net_soh'])
        start = projected.isoformat() if projected else ''
        award = self.edits['latest_award'].toPlainText()
        legal = self.edits['legal_status'].toPlainText()
        effective, projection_status = effective_projection(award, legal, self.projection_override)
        if self.projection_draft_empty:
            effective, projection_status = None, 'Enter a complete projection date or use the automatic date.'
        end = effective.isoformat() if effective else ''
        self.loading = True
        self.edits['projection_until'].setText(display_projection_date(self.projection_override if self.projection_draft_empty else self.projection_override or end))
        self.edits['projection_until'].setPlaceholderText('Unavailable')
        self.loading = False
        self.content.projection_status.setText(projection_status if projection_status in ('Automatic', 'Manual override') else ('Manual override · ' if self.projection_override or self.projection_draft_empty else 'Automatic unavailable · ') + projection_status)
        action = self.action_picker.currentData()
        title = 'New SA period' if action == 'renewal' else 'Start order by'
        self.content.start_order_caption.setText(title + ' · calculated')
        self.edits['start_order'].setAccessibleName(title + ' · calculated')
        order, order_detail = order_period(action, projected, effective, getattr(self, 'final_codes', []), self.plant_values.get('TPHD', []))
        if not projected and projection_issue and 'stock-out' in order_detail:
            order_detail += ' ' + projection_issue
        self.loading = True
        self.edits['start_order'].setText(order or 'Unavailable')
        self.edits['start_order'].setToolTip(order_detail)
        self.loading = False
        self.content.start_order_status.setText(('Calculated · ' if order else 'Unavailable · ') + order_detail)
        rows = self.plant_values.get('TPHD', []) if len(getattr(self, 'final_codes', [])) <= 1 else []
        results, reasons = calculate(model, start, end, self.edits['pack_size'].text(), self.edits['price'].text(), [row[1] for row in rows], self.overrides, len(getattr(self, 'final_codes', [])) > 1)
        reminder, colour = sourcing_reminder(results['sa_value'])
        reminder_field = self.content.reminder
        reminder_field.setText(reminder)
        if reminder_field.property('reminderColour') != colour:
            reminder_field.setProperty('reminderColour', colour)
            reminder_field.style().unpolish(reminder_field); reminder_field.style().polish(reminder_field); reminder_field.update()
        model_text = f"{MODEL_LABELS.get(model.name, model.name)} · RMSE {model.rmse}" if model else 'Model unavailable'
        self.calculation_detail.setText(f'{projection_issue + " · " if projection_issue else ""}{model_text} · Period: {start or "?"} to {end or "?"} (inclusive days; monthly forecasts prorated by calendar days). Forecast and pack size must use the same units; quantity rounds up to whole packs.')
        self.calculation_status.setText(' · '.join(f'{title}: {"Override" if key in self.overrides else "Calculated" if results[key] is not None else "Unavailable"} ({reasons[key]})' for key, title in (('additional_qty', 'Quantity'), ('lots', 'Lots'), ('packs', 'Packs'), ('sa_value', 'SA value'))))
        self.loading = True
        for key in CALCULATED_KEYS:
            edit = self.edits[key]; value = results[key]
            if key not in self.overrides:
                if value is None:
                    text = ''
                elif key == 'packs':
                    text = format(value.to_integral_value(rounding=ROUND_HALF_UP), 'f')
                elif key == 'sa_value':
                    text = f'${value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):,.2f}'
                else:
                    text = format(value, 'f')
                edit.setText(text)
                edit.setPlaceholderText('Unavailable' if value is None else '')
            detail = ('Override · ' if key in self.overrides else 'Calculated · ') + reasons[key]
            if key == 'additional_qty':
                detail += f' Period: {start or "?"} to {end or "?"} (inclusive days; monthly forecasts prorated by calendar days). Forecast and pack size must use the same units; quantity rounds up to whole packs.'
            edit.setToolTip(detail)
        ata = calculate_ata(self.edits['original_qty'].text(), self.edits['previous_qty'].text(),
                            results['additional_qty'], self.edits['price'].text(), self.edits['pack_size'].text())
        for key, value in ata.items():
            self.edits[key].setText(value)
        letter = calculate_ata_letter(self.edits['original_qty'].text(), self.edits['previous_qty'].text(),
                                      results['additional_qty'], self.edits['price'].text(), self.edits['pack_size'].text())
        letter_edit = self.edits['ata_letter']
        letter_edit.setPlainText(letter or '')
        letter_edit.setPlaceholderText('Unavailable: enter valid ATA quantities, price and pack size.' if letter is None else '')
        warning = bool(letter and '\n' in letter)
        if letter_edit.property('ataWarning') != warning:
            letter_edit.setProperty('ataWarning', warning)
            letter_edit.style().unpolish(letter_edit); letter_edit.style().polish(letter_edit); letter_edit.update()
        letter_edit.fit_content()
        self.loading = False
        self.reset_button.setEnabled(getattr(self, 'editing', False))
        self.update_field_origins()

    def _legacy_values(self, current):
        data = dict(self.stored_values)
        data['_ata_letter_override'] = False
        data['_calculation_overrides'] = list(self.overrides)
        data['_source_overrides'] = sorted(self.source_overrides)
        data['_source_origin_pending'] = sorted(self.legacy_source_pending - self.source_touched)
        data['_contract_action'] = self.action_picker.currentData()
        data['_start_order_calculated'] = True
        for key in CALCULATED_KEYS:
            if key not in self.overrides: data.pop(key, None)
        for key, value in current.items():
            if key in CALCULATED_KEYS and key not in self.overrides: continue
            if key not in SOURCE_KEYS or key in data or value != self.saved_values.get(key, ''):
                data[key] = value
        return data

    def document_directory(self):
        if self.document_path is not None:
            return self.document_path.parent
        saved = self.page.settings.value('request_forms/last_directory', '')
        if isinstance(saved, str) and saved and Path(saved).is_dir():
            return Path(saved)
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        return Path(documents) if documents and Path(documents).is_dir() else Path.home()

    def save_as(self):
        safe_code = re.sub(r'[\s/\\:*?"<>|\x00-\x1f]+', '_', self.code.strip()).strip(' ._') or 'request'
        suggested = self.document_path or self.document_directory() / f'{safe_code}_{self.action_picker.currentData()}_{date.today().isoformat()}.json'
        path, _ = QFileDialog.getSaveFileName(self, 'Save request', str(suggested), 'JSON files (*.json *.JSON);;All files (*)')
        if not path: return False
        target = Path(path)
        if target.suffix.lower() != '.json':
            target = target.with_name(target.name + '.json')
            if target.exists():
                answer = QMessageBox.question(self, 'Replace request file?',
                    f'{target} already exists. Replace it?',
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes: return False
        return self._save_to(target, True)

    def save(self):
        return self.save_as()

    def _save_to(self, path, save_as):
        current = self.values()
        legacy = self._legacy_values(current)
        legacy['projection_until'] = self.projection_override
        data = dict(self.document_extra); data.update(legacy); data.update(current)
        data['projection_until'] = self.projection_override
        existing_snapshot = self.document_extra.get('stock_projection', data.get('stock_projection', {}))
        if not isinstance(existing_snapshot, dict):
            QMessageBox.warning(self, 'Could not save request', 'The existing stock_projection value is not an object. Preserve or rename it before saving.')
            self.status.setText('Save failed: invalid stock_projection value.'); return False
        matches = [values[2] for values, serial in self.page.validated_rows if f'{serial}-{values[1]}' == self.code]
        stock = stock_projection_values({**self.stored_values, **current},
                                        getattr(self.page, 'past_12_months_report', None),
                                        getattr(self.page, 'past_12_months_path', ''),
                                        matches[0] if len(matches) == 1 else '')
        medication = self.page.by_code.get(self.code)
        projected, _ = project_stockout(getattr(self.page, 'selected_model', lambda med: choose_model(med, self.model_picker.currentData() or ''))(medication) if medication else None, stock['start_date'], stock['net_soh'])
        stock['out_stock'] = projected.isoformat() if projected else ''
        effective, _ = effective_projection(self.edits['latest_award'].toPlainText(), self.edits['legal_status'].toPlainText(), self.projection_override)
        stock['projection_until'] = self.projection_override or (effective.isoformat() if effective else '')
        legacy['out_stock'] = stock['out_stock']
        data['out_stock'] = stock['out_stock']
        data.pop('stock_projection', None)
        data = {'stock_projection': {**existing_snapshot, **stock}, **data}
        for key in STOCK_KEYS:
            if key not in ('stock_balance', 'net_soh'):
                data.setdefault(key, '0' if key == 'ad_hoc_qty_adjustment' else '')
        for _, fields in SECTIONS:
            for key, _, _ in fields: data.setdefault(key, '')
        data.update(_document_type='request_form', _version=1, _medication_code=self.code,
                    _contract_action=self.action_picker.currentData(), _calculation_overrides=list(self.overrides),
                    _forecast_model=self.model_picker.currentData() or '', final_code=self.final_codes)
        changes = []
        for key, value in current.items():
            previous = self.saved_start_order if key == 'start_order' else self.saved_values.get(key, '')
            if value != previous:
                kind = 'calculated' if key in ATA_CALCULATED_KEYS or key in ('ata_letter', 'start_order') or (key in CALCULATED_KEYS and key not in self.overrides) else 'user'
                changes.append({'field': key, 'previous': previous, 'new': value, 'origin': kind})
        previous_stock = self.document_extra.get('stock_projection')
        for key, value in self.stored_values.items():
            if key not in self.edits and not key.startswith('_') and value != self.saved_stored_values.get(key):
                previous = previous_stock.get(key, self.saved_stored_values.get(key)) if key in STOCK_KEYS and isinstance(previous_stock, dict) else self.saved_stored_values.get(key)
                changes.append({'field': key, 'previous': previous, 'new': value, 'origin': 'user'})
        if isinstance(previous_stock, dict):
            changed_fields = {change['field'] for change in changes}
            for key, value in stock.items():
                if key in previous_stock and value != previous_stock[key] and key not in changed_fields:
                    origin = 'calculated' if key in ('net_soh', 'out_stock') else 'mapped' if key in ('stock_balance', 'outstanding_po_sa') else 'user'
                    changes.append({'field': f'stock_projection.{key}', 'previous': previous_stock[key], 'new': value, 'origin': origin})
        for key, previous, value in (('_contract_action', self.saved_action, data['_contract_action']),
                                     ('_calculation_overrides', list(self.saved_overrides), list(self.overrides)),
                                     ('_source_overrides', sorted(self.saved_source_overrides), sorted(self.source_overrides)),
                                     ('_forecast_model', self.saved_model, data['_forecast_model'])):
            if previous != value: changes.append({'field': key, 'previous': previous, 'new': value, 'origin': 'user'})
        data['_change_log'] = self.document_history + [{'timestamp': datetime.now(timezone.utc).isoformat(), 'changes': changes}]
        try:
            if not save_as or (self.document_path is not None and path.resolve() == self.document_path.resolve()):
                if hashlib.sha256(path.read_bytes()).hexdigest() != self.document_digest:
                    raise ValueError('The file has changed since it was opened. Choose a different filename to keep both versions.')
            payload = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
            fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(payload); stream.flush(); os.fsync(stream.fileno())
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
        except (OSError, ValueError, TypeError) as exc:
            self.status.setText('Save failed: ' + str(exc))
            QMessageBox.warning(self, 'Could not save request', str(exc)); return False
        self.page.settings.setValue(self.storage_key(self.code), json.dumps(legacy, ensure_ascii=False))
        self.page.settings.setValue('request_forms/last_directory', str(path.parent)); self.page.settings.sync()
        self.document_path = path; self.document_digest = hashlib.sha256(payload).hexdigest()
        self.document_extra = data; self.document_history = data['_change_log']; self.filename.setText(str(path))
        self.stored_values = legacy; self.saved_stored_values = dict(legacy); self.saved_values = current; self.saved_projection_override = self.projection_override; self.saved_overrides = dict(self.overrides); self.saved_source_overrides = set(self.source_overrides); self.saved_action = self.action_picker.currentData(); self.saved_model = self.model_picker.currentData() or ''; self.dirty = False
        self.saved_start_order = current['start_order']
        self.legacy_source_pending.difference_update(self.source_touched); self.source_touched.clear()
        self.status.setText('Request form saved.' if self.page.settings.status() == QSettings.Status.NoError else 'JSON saved; application settings could not be updated.')
        self.set_editing(False)
        self.document_completed.emit('Request saved', path.name)
        return True

    def load_request(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Load request', str(self.document_directory()), 'JSON files (*.json *.JSON);;All files (*)')
        if not path: return False
        try:
            raw = Path(path).read_bytes(); data = json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f'Invalid JSON number: {value}')))
            if not isinstance(data, dict) or not data: raise ValueError('Expected a non-empty JSON object containing request fields.')
            if '_version' in data and (data.get('_document_type') != 'request_form' or type(data['_version']) is not int or data['_version'] != 1):
                raise ValueError('Unsupported request document version or type.')
            if '_version' not in data and not any(key in data for key in self.edits):
                raise ValueError('This JSON does not contain recognized request fields.')
            if data.get('_medication_code', self.code) != self.code:
                raise ValueError('This request belongs to another medication. Open its forecast detail first.')
            if data.get('_contract_action', 'extension') not in ('renewal', 'extension'):
                raise ValueError('Invalid contract action.')
            for key in ('_source_overrides', '_source_origin_pending'):
                if key in data and (not isinstance(data[key], list) or not all(isinstance(value, str) for value in data[key])):
                    raise ValueError('Invalid mapped field override information.')
            if not isinstance(data.get('_change_log', []), list) or not isinstance(data.get('_calculation_overrides', []), list):
                raise ValueError('Invalid change history or calculation overrides.')
            if '_ata_letter_override' in data and not isinstance(data['_ata_letter_override'], bool):
                raise ValueError('Invalid ATA letter override information.')
            if 'final_code' in data and (not isinstance(data['final_code'], (str, list)) or (isinstance(data['final_code'], list) and not all(isinstance(code, str) for code in data['final_code']))):
                raise ValueError('Invalid final_code identifiers.')
            if any(key in data and not isinstance(data[key], str) for key in self.edits):
                raise ValueError('Request field values must be text.')
        except (OSError, ValueError, TypeError, UnicodeError) as exc:
            QMessageBox.warning(self, 'Could not load request', f'{exc}\nChoose a valid request JSON file.'); return False
        if not self.confirm_leave(): return False
        self.load(self.code, data, Path(path), hashlib.sha256(raw).hexdigest())
        self.page.settings.setValue('request_forms/last_directory', str(Path(path).parent))
        self.select_model()
        self.status.setText('Request loaded.')
        self.document_completed.emit('Request loaded', Path(path).name)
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
