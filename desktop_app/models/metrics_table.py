"""Forecast metrics shared by the Metrics table and chart."""
import math

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

METRIC_NAMES = ("RMSE", "MAE", "MAPE", "WMAPE", "RMSSE", "MSSE")
MODELS = (
    ("weighted_arima_es", "ES + ARIMA", "ensemble"),
    ("willemain_bootstrap", "Willemain Bootstrapping", "willemain_bootstrap"),
    ("tsb", "TSB", "tsb"),
    ("random_forest", "Random Forest", "random_forest"),
    ("xgboost", "XGBoost", "xgboost"),
    ("lightgbm", "LightGBM", "lightgbm"),
)


def metric_rows(results, drug_key, split):
    """Extract only metrics for the requested model, medication and split."""
    rows = []
    for model_id, name, family in MODELS:
        result = results.get(model_id, {}).get(drug_key, {})
        metrics = result.get('metrics', {}).get(split, {}).get(family, {})
        values = []
        for metric in METRIC_NAMES:
            value = metrics.get(metric.lower())
            values.append(value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None)
        rows.append((name, tuple(values)))
    return rows


def format_metric(name, value):
    if value is None:
        return "—"
    if name in ("MAPE", "WMAPE"):
        return f"{value:.1f}%"
    if name == "MSSE":
        return f"{value:.4f}"
    return f"{value:.2f}" if name == "RMSSE" else f"{value:.1f}"


class MetricsTableModel(QAbstractTableModel):
    HEADERS = ("Forecast model", *METRIC_NAMES)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        model, values = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return model if index.column() == 0 else format_metric(METRIC_NAMES[index.column() - 1], values[index.column() - 1])
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column():
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None
