"""Two rows of independently scaled, interactive metric comparisons."""
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget

from ..models.metrics_table import METRIC_NAMES, format_metric
from .common import label


class MetricsChart(QWidget):
    """Keep six metrics side by side; scroll horizontally on narrow windows."""
    MODEL_LABELS = ("ES + ARIMA", "Willemain", "TSB", "Random Forest", "XGBoost", "LightGBM")
    METRIC_COLORS = ("#0c967c", "#327fc5", "#8b62c5", "#c17b23", "#c95674", "#5d859d")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.figure = Figure(figsize=(15, 4.5))
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumSize(1500, 390)
        self.canvas.setAccessibleName("Validation and training model metric bar charts")
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.canvas)
        self.scroll.setMinimumHeight(410)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label("Hover over a bar for details · Scroll horizontally to see all metrics", "muted", True))
        layout.addWidget(self.scroll)
        self.dark = False
        self.rows = ([], [])
        self.axes = []
        self.bars = []
        self.annotations = []
        self.hovered = None
        self.canvas.mpl_connect("motion_notify_event", self._on_hover)
        self.canvas.mpl_connect("figure_leave_event", self._clear_hover)

    def set_data(self, validation_rows, training_rows):
        rows = (list(validation_rows), list(training_rows))
        if self.rows != rows or not self.axes:
            self.rows = rows
            self.redraw()

    def set_theme(self, dark):
        if self.dark != dark or not self.axes:
            self.dark = dark
            self.redraw()

    def redraw(self):
        bg = "#1b1b1b" if self.dark else "#ffffff"
        text = "#b5c8c3" if self.dark else "#526a66"
        heading = "#e0ebe9" if self.dark else "#253337"
        self.figure.set_facecolor(bg)
        self.figure.clear()
        self.figure.subplots_adjust(left=0.035, right=0.99, top=0.91, bottom=0.18, hspace=1.25, wspace=0.55)
        self.figure.text(0.005, 0.975, "Validation", color=heading, fontsize=11, fontweight="bold", va="top")
        self.figure.text(0.005, 0.49, "Training", color=heading, fontsize=11, fontweight="bold", va="top")
        self.axes, self.bars, self.annotations = [], [], []
        self.hovered = None
        for split, rows in enumerate(self.rows):
            for metric_index, metric in enumerate(METRIC_NAMES):
                ax = self.figure.add_subplot(2, 6, split * 6 + metric_index + 1)
                self.axes.append(ax)
                ax.set_facecolor(bg)
                values = [values[metric_index] for _, values in rows]
                positions = [i for i, value in enumerate(values) if value is not None]
                bars = ax.bar(positions, [values[i] for i in positions], width=0.65,
                              color=self.METRIC_COLORS[metric_index])
                self.bars.append(bars)
                ax.set_title(metric + (" (%)" if metric in ("MAPE", "WMAPE") else ""),
                             color=heading, fontsize=9, fontweight="bold", pad=8)
                ax.set_xticks(range(len(values)), self.MODEL_LABELS[:len(values)], rotation=65, ha="right")
                ax.set_ylim(0, max((v for v in values if v is not None), default=1) * 1.22 or 1)
                ax.yaxis.set_major_locator(MaxNLocator(nbins=4))
                ax.tick_params(colors=text, labelsize=7, length=0, pad=4)
                ax.yaxis.grid(True, color="#343d3b" if self.dark else "#e9efed", linewidth=0.8)
                ax.set_axisbelow(True)
                for spine in ax.spines.values():
                    spine.set_visible(False)
                annotation = ax.annotate("", xy=(0, 0), xytext=(0, 10), textcoords="offset points",
                    ha="center", va="bottom", fontsize=9, color="#e8efec" if self.dark else "#293a3c",
                    bbox={"boxstyle": "round,pad=0.6", "fc": "#263230" if self.dark else "#ffffff",
                          "ec": "#44514e" if self.dark else "#dce4e2", "lw": 0.8},
                    zorder=10, visible=False, annotation_clip=False)
                self.annotations.append(annotation)
        self.canvas.draw_idle()

    def _on_hover(self, event):
        if event.inaxes not in self.axes:
            self._clear_hover()
            return
        chart_index = self.axes.index(event.inaxes)
        split, metric_index = divmod(chart_index, len(METRIC_NAMES))
        for bar in self.bars[chart_index]:
            if bar.contains(event)[0]:
                index = round(bar.get_x() + bar.get_width() / 2)
                key = (chart_index, index)
                if self.hovered == key:
                    return
                self._clear_hover()
                self.hovered = key
                name, values = self.rows[split][index]
                metric = METRIC_NAMES[metric_index]
                annotation = self.annotations[chart_index]
                annotation.xy = (bar.get_x() + bar.get_width() / 2, bar.get_height())
                annotation.set_horizontalalignment("left" if index < 3 else "right")
                annotation.set_text(f"{'Validation' if split == 0 else 'Training'} · {name}\n{metric}: {format_metric(metric, values[metric_index])}")
                annotation.set_visible(True)
                self.canvas.draw_idle()
                return
        self._clear_hover()

    def _clear_hover(self, event=None):
        if self.hovered is not None:
            self.annotations[self.hovered[0]].set_visible(False)
            self.hovered = None
            self.canvas.draw_idle()
