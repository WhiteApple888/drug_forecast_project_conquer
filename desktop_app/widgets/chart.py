"""Interactive example chart shared by the dashboard and comparison panels."""
from datetime import datetime
from types import SimpleNamespace

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.dates import date2num
from matplotlib.ticker import MaxNLocator
from PySide6.QtWidgets import QWidget, QVBoxLayout, QSizePolicy

from ..mock_data import HISTORY_MONTHS, FORECAST_MONTHS

HISTORY_COLOR = "#1685e5"
FORECAST_COLOR = "#00945d"


def _smooth(values, start):
    """Interpolate for display while staying within adjacent monthly values."""
    xs, ys = [], []
    for i, (a, b) in enumerate(zip(values, values[1:])):
        t = np.linspace(0, 1, 20, endpoint=False)
        xs.extend(start + i + t)
        ys.extend(a + (b - a) * (3 * t * t - 2 * t * t * t))
    xs.append(start + len(values) - 1)
    ys.append(values[-1])
    return np.asarray(xs), np.asarray(ys)


class ForecastChart(QWidget):
    """Show mock monthly values; hover always reports an actual sample point."""
    def __init__(self, parent=None, compact=False):
        super().__init__(parent)
        self.compact = compact
        self.figure = Figure(figsize=(7, 2.8), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumHeight(220)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        self.toolbar.setToolTip("Pan, zoom, or save the example chart")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.toolbar)
        self.dark = False
        self.drug = None
        self.months = 6
        self.forecast = ()
        self.point_dates = []
        self.point_x = []
        self.is_real = False
        self.ax = None
        self._hover_index = None
        self._annotation = None
        self._guide = None
        self._highlight = None
        self.canvas.mpl_connect("motion_notify_event", self._on_hover)
        self.canvas.mpl_connect("figure_leave_event", self._clear_hover)

    def set_data(self, drug, months, forecast=None):
        self.drug, self.months = drug, months
        self.forecast = tuple(drug.forecast[:months] if forecast is None else forecast)
        self.point_dates = [f"{month} 2025" for month in HISTORY_MONTHS] + list(FORECAST_MONTHS[:len(self.forecast)])
        self.is_real = False
        self.toolbar.setToolTip("Pan, zoom, or save the example chart")
        self.redraw()

    def set_series(self, history_dates, history, forecast_dates, values):
        self.drug = SimpleNamespace(history=tuple(history))
        self.forecast = tuple(values)
        self.months = len(values)
        self.point_dates = [*history_dates, *forecast_dates]
        self.is_real = True
        self.toolbar.setToolTip("Pan, zoom, or save the forecast chart")
        self.redraw()

    def set_theme(self, dark):
        self.dark = dark
        self.redraw()

    @staticmethod
    def _gradient(ax, xs, ys, baseline, color):
        """Fade from the line toward the baseline, clipped to the plotted area."""
        if len(xs) < 2 or xs[-1] == xs[0]:
            return
        polygon = ax.fill_between(xs, ys, baseline, facecolor="none", edgecolor="none")
        gradient = np.ones((256, 1, 4))
        gradient[:, :, :3] = to_rgba(color)[:3]
        gradient[:, :, 3] = np.linspace(0.0, 0.16, 256)[:, None]
        image = ax.imshow(gradient, origin="lower", aspect="auto", interpolation="bilinear",
                          extent=(xs[0], xs[-1], baseline, max(float(np.max(ys)), baseline + 1)),
                          zorder=1)
        image.set_clip_path(polygon.get_paths()[0], ax.transData)
        image.set_mouseover(False)

    def redraw(self):
        bg = "#1b1b1b" if self.dark else "#ffffff"
        text = "#a5b7b1" if self.dark else "#667587"
        guide = "#52605e" if self.dark else "#d2dada"
        self.figure.set_facecolor(bg)
        self.figure.clear()
        self.ax = ax = self.figure.add_subplot(111)
        self._hover_index = None
        self._annotation = self._guide = self._highlight = None
        ax.set_facecolor(bg)
        if self.drug and self.drug.history:
            history = self.drug.history
            future = self.forecast
            if self.is_real:
                self.point_x = [date2num(datetime.fromisoformat(date)) for date in self.point_dates]
                hx, hy = np.asarray(self.point_x[:len(history)]), np.asarray(history)
                fx, fy = np.asarray(self.point_x[len(history)-1:]), np.asarray((history[-1], *future))
            else:
                self.point_x = list(range(len(history) + len(future)))
                hx, hy = _smooth(history, 0)
                fx, fy = _smooth((history[-1], *future), len(history) - 1)
            all_values = (*history, *future)
            low, high = min(all_values), max(all_values)
            spread = max(high - low, high * 0.08, 1)
            baseline = min(0, low - spread * 0.22) if low < 0 else max(0, low - spread * 0.22)
            self._gradient(ax, hx, hy, baseline, HISTORY_COLOR)
            self._gradient(ax, fx, fy, baseline, FORECAST_COLOR)
            ax.plot(hx, hy, color=HISTORY_COLOR, linewidth=2, label="History" if self.compact else "Historical consumption", zorder=3)
            ax.scatter(self.point_x[:len(history)], history, color=HISTORY_COLOR, s=9, zorder=4)
            ax.plot(fx, fy, color=FORECAST_COLOR, linewidth=2, label="Forecast" if self.compact or self.is_real else "Example forecast", zorder=3)
            ax.scatter(self.point_x[len(history):], future, color=FORECAST_COLOR, s=9, zorder=4)
            ax.set_ylim(baseline, high + spread * 0.22)
            padding = 10 if self.is_real else 0.25
            ax.set_xlim(self.point_x[0] - padding, self.point_x[-1] + padding)
            dates = self.point_dates
            ticks = range(len(dates))
            tick_limit = 4 if self.compact else 12
            step = max(1, (len(dates) + tick_limit - 1) // tick_limit)
            shown = list(ticks)[::step]
            ax.set_xticks([self.point_x[i] for i in shown], [dates[i].replace(" 20", " ") if self.compact else dates[i] for i in shown])
            if self.compact:
                ax.yaxis.set_major_locator(MaxNLocator(nbins=3))
            legend = ax.legend(frameon=False, loc="upper left", fontsize=8, ncol=2)
            for item in legend.get_texts():
                item.set_color(text)
            self._guide = ax.axvline(0, color=guide, linewidth=0.9, visible=False, zorder=2)
            self._highlight, = ax.plot([], [], marker="o", markersize=6, markeredgecolor=bg,
                                       markeredgewidth=1.5, linestyle="none", visible=False, zorder=5)
            self._annotation = ax.annotate("", xy=(0, 0), xytext=(12, 12), textcoords="offset points",
                fontsize=9, color="#e8efec" if self.dark else "#293a3c",
                bbox={"boxstyle": "round,pad=0.6", "fc": "#263230" if self.dark else "#ffffff",
                      "ec": "#44514e" if self.dark else "#dce4e2", "lw": 0.8},
                zorder=6, visible=False, annotation_clip=False)
        if not self.compact:
            ax.set_ylabel("Units", color=text, fontsize=9)
        ax.tick_params(colors=text, labelsize=8, length=0, pad=8)
        ax.grid(False)
        for spine in ax.spines.values():
            spine.set_visible(False)
        self.canvas.draw_idle()

    def _on_hover(self, event):
        if (not self.drug or event.inaxes != self.ax or event.xdata is None
                or self.toolbar.mode):
            self._clear_hover()
            return
        values = (*self.drug.history, *self.forecast)
        index = int(np.argmin(np.abs(np.asarray(self.point_x) - event.xdata))) if self.is_real else int(round(event.xdata))
        tolerance = 16 if self.is_real else 0.5
        if index < 0 or index >= len(values) or abs(event.xdata - self.point_x[index]) > tolerance:
            self._clear_hover()
            return
        if self._hover_index == index:
            return
        self._hover_index = index
        is_history = index < len(self.drug.history)
        date = self.point_dates[index]
        kind = "Historical consumption" if is_history else "Forecast consumption"
        self._guide.set_xdata([self.point_x[index], self.point_x[index]]); self._guide.set_visible(True)
        self._highlight.set_data([self.point_x[index]], [values[index]])
        self._highlight.set_color(HISTORY_COLOR if is_history else FORECAST_COLOR)
        self._highlight.set_visible(True)
        self._annotation.xy = (self.point_x[index], values[index])
        on_right = index > len(values) * 0.65
        near_top = values[index] > self.ax.get_ylim()[0] + 0.7 * (self.ax.get_ylim()[1] - self.ax.get_ylim()[0])
        self._annotation.set_horizontalalignment("right" if on_right else "left")
        self._annotation.set_verticalalignment("top" if near_top else "bottom")
        self._annotation.set_position((-12 if on_right else 12, -12 if near_top else 12))
        self._annotation.set_text(f"{date}\n{kind}: {values[index]:,} units")
        self._annotation.set_color(("#70bdff" if self.dark else "#0066b2") if is_history
                                   else ("#72dfac" if self.dark else "#006b42"))
        self._annotation.set_visible(True)
        self.canvas.draw_idle()

    def _clear_hover(self, event=None):
        if self._hover_index is None:
            return
        self._hover_index = None
        for artist in (self._guide, self._highlight, self._annotation):
            if artist is not None:
                artist.set_visible(False)
        self.canvas.draw_idle()
