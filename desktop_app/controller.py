"""UI state and the seam for a future asynchronous forecasting service."""
from PySide6.QtCore import QObject, QTimer, Signal, Slot
from .mock_data import DRUGS, VERSIONS, PERIODS

class ForecastController(QObject):
    state_changed = Signal(str)
    selection_changed = Signal()
    result_ready = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.drug_index = 0
        self.version_index = 0
        self.period_index = 12
        self.state = "idle"
        self.tagged_files = {"consumption_data": [], "model_parameters": [], "existing_contract": [], "forecast_results": []}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._finish)

    @property
    def drug(self):
        return DRUGS[self.drug_index]

    @property
    def months(self):
        return self.period_index

    def update_selection(self, *, drug=None, version=None, period=None):
        if self.state == "busy":
            return
        for value, attr, options in ((drug, "drug_index", DRUGS), (version, "version_index", VERSIONS), (period, "period_index", PERIODS)):
            if value is not None and 0 <= value < len(options):
                setattr(self, attr, value)
        self._set_state("idle")
        self.selection_changed.emit()

    def set_tagged_files(self, files):
        self.tagged_files = {key: list(files.get(key, [])) for key in ("consumption_data", "model_parameters", "existing_contract", "forecast_results")}
        if self.state != "busy": self._set_state("idle")
        self.selection_changed.emit()

    @Slot()
    def run(self):
        if self.state == "busy":
            return
        self._set_state("busy")
        # TODO: replace this timer with a QObject worker in a QThread; emit
        # progress/results/errors and clean up the worker and thread on completion.
        self._timer.start(950)

    @Slot()
    def _finish(self):
        if not self.drug.forecast or self.months == 0:
            self._set_state("empty")
            return
        self.result_ready.emit(self.drug)
        self._set_state("ready")

    def _set_state(self, state):
        self.state = state
        self.state_changed.emit(state)
